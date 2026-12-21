from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, JSONResponse
from pydantic import BaseModel
import os
from authlib.integrations.starlette_client import OAuth
from auth import (
    create_jwt_token,
    get_current_user,
    cookie_secure,
    cookie_samesite,
    create_oauth_code,
    consume_oauth_code,
)
from database import create_user, get_user_by_id, recompute_user_role
from api.rate_limit import rate_limit

router = APIRouter(prefix="/auth", tags=["auth"])

# Google OAuth configuration
oauth = OAuth()
oauth.register(
    name='google',
    client_id=os.getenv("GOOGLE_CLIENT_ID"),
    client_secret=os.getenv("GOOGLE_CLIENT_SECRET"),
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={'scope': 'openid email profile'}
)

VALID_INTENTS = ("patient", "support")


@router.get("/google")
async def google_login(
    request: Request,
    intent: str = "patient",
    _rl: None = Depends(rate_limit(30, 60.0, "oauth_start")),
):
    """Redirect to Google OAuth, remembering the chosen login intent."""
    if intent not in VALID_INTENTS:
        intent = "patient"
    request.session["login_intent"] = intent
    backend_url = os.getenv("BACKEND_URL", str(request.base_url).rstrip("/"))
    redirect_uri = f"{backend_url}/auth/google/callback"
    return await oauth.google.authorize_redirect(request, redirect_uri)

@router.get("/google/callback")
async def google_callback(
    request: Request,
    _rl: None = Depends(rate_limit(30, 60.0, "oauth_callback")),
):
    """Handle Google OAuth callback."""
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")

    def _error_redirect(message: str):
        from fastapi.responses import RedirectResponse as _RR
        return _RR(f"{frontend_url}/login?error={message}", status_code=302)

    try:
        token = await oauth.google.authorize_access_token(request)
    except Exception:
        import logging
        logging.getLogger(__name__).error("OAuth token exchange failed", exc_info=True)
        return _error_redirect("oauth_failed")

    user_info = token.get('userinfo')
    if not user_info:
        return _error_redirect("no_user_info")

    # Grants are keyed by email; refuse unverified email claims
    if user_info.get('email_verified') is False:
        return _error_redirect("email_not_verified")

    sub = user_info.get('sub')
    email = user_info.get('email')
    if not sub or not email:
        return _error_redirect("missing_identity")

    intent = request.session.pop("login_intent", "patient")
    if intent not in VALID_INTENTS:
        intent = "patient"

    # Create or update user in database, then sync role with the chosen intent
    try:
        user = create_user(
            user_id=sub,
            email=email,
            name=user_info.get('name'),
            picture_url=user_info.get('picture'),
            login_intent=intent
        )
        recompute_user_role(user['user_id'])
        user = get_user_by_id(user['user_id'])
    except Exception:
        import logging
        logging.getLogger(__name__).error("User create/refresh failed", exc_info=True)
        return _error_redirect("db_error")

    # Create JWT token (cookie) + short-lived single-use exchange code (for
    # cross-site frontends where third-party cookies are blocked by browsers).
    jwt_token = create_jwt_token(
        user_id=user['user_id'],
        email=user['email'],
        name=user['name']
    )
    oauth_code = create_oauth_code(user['user_id'])

    response = RedirectResponse(f"{frontend_url}/login?code={oauth_code}")
    response.set_cookie(
        key="auth_token",
        value=jwt_token,
        httponly=True,
        secure=cookie_secure(),
        samesite=cookie_samesite(),
        max_age=24 * 60 * 60,
        path="/",
    )
    return response


class ExchangeCodeRequest(BaseModel):
    code: str


@router.post("/exchange")
async def exchange_oauth_code(
    body: ExchangeCodeRequest,
    request: Request,
    _rl: None = Depends(rate_limit(30, 60.0, "oauth_exchange")),
):
    """Exchange a short-lived, single-use OAuth code for a session token."""
    user_id = consume_oauth_code(body.code)
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid or expired login code")
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    jwt_token = create_jwt_token(
        user_id=user["user_id"],
        email=user["email"],
        name=user["name"],
    )
    resp = JSONResponse({"access_token": jwt_token})
    resp.set_cookie(
        key="auth_token",
        value=jwt_token,
        httponly=True,
        secure=cookie_secure(),
        samesite=cookie_samesite(),
        max_age=24 * 60 * 60,
        path="/",
    )
    return resp


@router.post("/logout")
async def logout(request: Request):
    """Revoke the current JWT (by jti, if present) and clear the auth cookie."""
    token = request.cookies.get("auth_token")
    authz = request.headers.get("authorization", "")
    if not token and authz.lower().startswith("bearer "):
        token = authz[7:]
    if token:
        try:
            from auth import verify_jwt_token
            from database import revoke_token

            payload = verify_jwt_token(token)
            if payload and payload.get("jti"):
                revoke_token(payload["jti"], payload.get("exp"))
        except Exception:
            pass  # logout stays idempotent even if revocation storage is down
    response = {"message": "Logged out"}
    from fastapi.responses import JSONResponse
    resp = JSONResponse(response)
    resp.delete_cookie(
        key="auth_token",
        path="/",
        httponly=True,
        secure=cookie_secure(),
        samesite=cookie_samesite(),
    )
    return resp

@router.post("/ws-ticket")
async def ws_ticket(
    request: Request,
    _rl: None = Depends(rate_limit(30, 60.0, "ws_ticket")),
    user_id: str = Depends(get_current_user),
):
    """Mint a short-lived, single-purpose ticket for WebSocket authentication."""
    from auth import create_ws_ticket
    return {"ticket": create_ws_ticket(user_id), "expires_in": 120}


@router.get("/me")
async def get_me(user_id: str = Depends(get_current_user)):
    """Get current user profile."""
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    return {
        "user_id": user["user_id"],
        "email": user["email"],
        "name": user["name"],
        "picture_url": user["picture_url"],
        "role": user.get("role", "patient"),
        "intent": user.get("login_intent", "patient")
    }
