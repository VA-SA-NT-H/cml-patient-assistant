import os
import logging
import uuid
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

# Load .env before reading JWT_SECRET at import time (env must win if already exported)
load_dotenv()

from jose import JWTError, jwt
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

logger = logging.getLogger(__name__)

# Configuration
JWT_SECRET = os.getenv("JWT_SECRET")
JWT_ALGORITHM = "HS256"
JWT_EXPIRATION_HOURS = 24
WS_TICKET_TTL_SECONDS = 120
OAUTH_CODE_TTL_SECONDS = 60

# Values that are obviously unconfigured (copied straight from .env.example)
_PLACEHOLDER_SECRETS = {
    "your_jwt_secret_here_make_it_long_and_random",
    "your_jwt_secret_here",
    "changeme",
    "change_me",
    "dev-secret",
    "secret",
    "password",
}


def _environment() -> str:
    return os.getenv("ENVIRONMENT", os.getenv("ENV", "development")).strip().lower()


_PRODUCTION_ENVS = {"production", "prod", "staging"}


def is_production_environment() -> bool:
    """True for production-like env names.

    Hardening must not fail open on a typo/variant ('prod', 'staging'):
    anything production-like gets production treatment (fail-fast secrets,
    secure cookies, docs off, env-only CORS).
    """
    return _environment() in _PRODUCTION_ENVS


def cookie_secure() -> bool:
    """Secure cookie flag: explicit COOKIE_SECURE wins; default follows env."""
    explicit = os.getenv("COOKIE_SECURE")
    if explicit is not None:
        return explicit.strip().lower() == "true"
    return is_production_environment()


_VALID_SAMESITE = {"lax", "strict", "none"}


def cookie_samesite() -> str:
    """SameSite cookie policy: explicit COOKIE_SAMESITE wins; else 'none' when
    Secure (required for cross-site SPA -> API fetches) and 'lax' on HTTP.
    """
    explicit = os.getenv("COOKIE_SAMESITE")
    if explicit is not None:
        val = explicit.strip().lower()
        if val in _VALID_SAMESITE:
            return val
        logger.warning("Invalid COOKIE_SAMESITE=%r; falling back to default", explicit)
    return "none" if cookie_secure() else "lax"


def _validate_jwt_secret(secret: str) -> None:
    """Reject obviously-unconfigured secrets; warn on weak ones.

    Production fails fast on placeholders (that value is public in the repo).
    Weak-but-unique secrets only warn, so an existing deployment is not
    bricked by a length policy change.
    """
    if not secret:
        raise RuntimeError("JWT_SECRET environment variable is required")

    lowered = secret.strip().lower()
    is_placeholder = (
        lowered in _PLACEHOLDER_SECRETS
        or lowered.startswith("your_")
        or "replace_me" in lowered
    )
    production = is_production_environment()

    if is_placeholder:
        message = (
            "JWT_SECRET is a placeholder value. Generate a real one with: "
            "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
        if production:
            raise RuntimeError(message)
        logger.warning(message)
    elif len(secret) < 32:
        message = (
            f"JWT_SECRET is only {len(secret)} characters long; "
            "use at least 32 random characters."
        )
        if production:
            raise RuntimeError(message)
        logger.warning(message)


_validate_jwt_secret(JWT_SECRET)

security = HTTPBearer(auto_error=False)  # auto_error=False so we can fall back to cookie auth

# Single-purpose, short-lived ticket for WebSocket auth (kept out of URLs/logs
# as a full JWT; the browser fetches one right before connecting).
_ws_ticket_serializer = URLSafeTimedSerializer(JWT_SECRET, salt="ws-ticket")


def create_ws_ticket(user_id: str) -> str:
    return _ws_ticket_serializer.dumps({"sub": user_id})


def verify_ws_ticket(ticket: str) -> str | None:
    """Return user_id if the ticket is valid and unexpired, else None."""
    try:
        data = _ws_ticket_serializer.loads(ticket, max_age=WS_TICKET_TTL_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    sub = data.get("sub") if isinstance(data, dict) else None
    return sub or None


# Short-lived, single-use OAuth exchange code so cross-site SPAs (where
# third-party cookies are blocked by browsers) can exchange ?code= over
# POST /auth/exchange without putting the 24h JWT in the redirect URL.
_oauth_code_serializer = URLSafeTimedSerializer(JWT_SECRET, salt="oauth-exchange")


def create_oauth_code(user_id: str) -> str:
    """Mint a short-lived, single-use OAuth exchange code."""
    return _oauth_code_serializer.dumps({"sub": user_id, "jti": uuid.uuid4().hex})


def consume_oauth_code(code: str) -> str | None:
    """Verify signature/expiry and atomically consume a one-time OAuth code."""
    try:
        data = _oauth_code_serializer.loads(code, max_age=OAUTH_CODE_TTL_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    sub = data.get("sub")
    jti = data.get("jti")
    if not sub or not jti:
        return None
    try:
        from database import consume_one_time_jti

        expires_at = datetime.now(timezone.utc) + timedelta(seconds=OAUTH_CODE_TTL_SECONDS)
        if not consume_one_time_jti(jti, expires_at):
            return None
    except Exception:
        logger.exception("OAuth exchange code consumption failed")
        return None
    return sub

def create_jwt_token(user_id: str, email: str, name: str = None) -> str:
    """Create a JWT token for authenticated user."""
    payload = {
        "sub": user_id,
        "email": email,
        "name": name,
        "jti": uuid.uuid4().hex,
        "exp": datetime.utcnow() + timedelta(hours=JWT_EXPIRATION_HOURS)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def verify_jwt_token(token: str) -> dict:
    """Verify JWT token and return payload."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except JWTError:
        return None


def _require_live_session(payload: dict) -> None:
    """Fail closed unless the token is unrevoked and its user still exists.

    Legacy tokens without a jti cannot be revoked individually; they are
    accepted until expiry (24h transition), but the user-existence check
    still applies. DB errors also fail closed (401) rather than letting a
    possibly-deleted/revoked session through during an outage.
    """
    try:
        from database import get_user_by_id, is_token_revoked

        jti = payload.get("jti")
        if jti and is_token_revoked(jti):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token revoked")
        if get_user_by_id(payload.get("sub")) is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    except HTTPException:
        raise
    except Exception:
        logger.exception("live-session check failed")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")


def _extract_token(request: Request,
                   credentials: HTTPAuthorizationCredentials | None) -> str | None:
    """Token extraction order: Authorization Bearer > HttpOnly cookie > (WS) query param."""
    if credentials and credentials.credentials:
        return credentials.credentials
    if request is not None:
        cookie_token = request.cookies.get("auth_token")
        if cookie_token:
            return cookie_token
        query_token = request.query_params.get("token")
        if query_token:
            return query_token
    return None


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    request: Request = None,
) -> str:
    """FastAPI dependency to extract user_id from JWT (Bearer header or HttpOnly cookie)."""
    token = _extract_token(request, credentials)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"}
        )
    payload = verify_jwt_token(token)

    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload"
        )

    _require_live_session(payload)
    return user_id


async def get_current_user_info(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    request: Request = None,
) -> dict:
    """Return user_id and email from the JWT for access-control decisions."""
    token = _extract_token(request, credentials)
    payload = verify_jwt_token(token) if token else None
    if not payload or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"}
        )
    _require_live_session(payload)
    return {"user_id": payload["sub"], "email": (payload.get("email") or "").strip().lower()}
