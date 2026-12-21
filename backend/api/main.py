from fastapi import FastAPI, WebSocket, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.sessions import SessionMiddleware
import os
import logging
from dotenv import load_dotenv
# Load .env before importing modules that read env vars at import time
# (auth.py JWT_SECRET check, database.py DATABASE_URL capture)
load_dotenv()

ENVIRONMENT = os.getenv("ENVIRONMENT", os.getenv("ENV", "development")).strip().lower()
# Production-like names ('prod', 'staging') must harden identically —
# exact-match on "production" would fail open on a naming variant.
IS_PRODUCTION = ENVIRONMENT in {"production", "prod", "staging"}

from api.routes import router
from api.lab_routes import router as lab_router
from api.auth_routes import router as auth_router
from api.access_routes import router as access_router
from api.report_routes import router as report_router
from api.supporter_chat_routes import router as supporter_chat_router
from api.websocket import chat_websocket
from database import init_db

logger = logging.getLogger(__name__)

# Initialize database on startup (non-fatal; /health reports DB status)
init_db()

app = FastAPI(
    title="CML Assistant API",
    description="""
    API for CML Patient Assistant
    
    ## Features
    - Session management (CRUD)
    - Real-time chat via WebSocket
    - Tool calling for medical information
    
    ## WebSocket
    Connect to `/ws/chat` for real-time streaming responses.
    
    ### Messages
    - `{"type": "chat", "session_id": "...", "message": "..."}` - Send chat message
    - `{"type": "token", "content": "..."}` - Receive streaming token
    - `{"type": "tool_call", "tool": "...", "args": {...}}` - Tool execution
    - `{"type": "complete", "full_response": "..."}` - Response complete
    """,
    version="1.0.0",
    # Interactive API docs are an unauthenticated attack surface in production
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)

# Session middleware for OAuth.
# Fail fast if unset instead of signing cookies with a public default.
_session_secret = os.getenv("JWT_SECRET")
if not _session_secret:
    raise RuntimeError("JWT_SECRET environment variable is required (no fallback secret opencode)")
app.add_middleware(SessionMiddleware, secret_key=_session_secret, https_only=IS_PRODUCTION)

# CORS for React frontend.
# Production: only explicitly configured origins — localhost is never allowed.
# Development: localhost dev servers are added for convenience.
FRONTEND_URL = (os.environ.get("FRONTEND_URL") or "").strip().rstrip("/")
_extra_origins = [
    o.strip().rstrip("/")
    for o in os.environ.get("ALLOWED_ORIGINS", "").split(",")
    if o.strip()
]

def _validate_prod_origins(candidates) -> list:
    """Production CORS origins: explicit only, wildcard rejected, localhost dropped."""
    if any(str(o).strip() == "*" for o in candidates):
        raise RuntimeError(
            "Wildcard '*' origin is not allowed in production with credentialed CORS; "
            "set FRONTEND_URL / ALLOWED_ORIGINS to the real frontend origin"
        )
    origins = list(dict.fromkeys(
        o.strip().rstrip("/")
        for o in candidates
        if o and str(o).strip() and not str(o).strip().startswith("http://localhost")
    ))
    if not origins:
        raise RuntimeError(
            "ENVIRONMENT=production requires FRONTEND_URL (or ALLOWED_ORIGINS) "
            "to be set to the real frontend origin"
        )
    return origins


if IS_PRODUCTION:
    _candidates = _extra_origins + ([FRONTEND_URL] if FRONTEND_URL else [])
    ALLOWED_ORIGINS = _validate_prod_origins(_candidates)
else:
    ALLOWED_ORIGINS = list(dict.fromkeys(
        ["http://localhost:3000", "http://localhost:5173"]
        + ([FRONTEND_URL] if FRONTEND_URL else [])
        + _extra_origins
    ))

logger.info("CORS allowed origins: %s (environment=%s)", ALLOWED_ORIGINS, ENVIRONMENT)

# Cookies ride on cross-origin fetches, so CORS must allow credentials
# (allow_credentials=True set below).
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

# Conservative CSP: bundled JS only, no inline/eval, no framing.
# Overridable with CSP_POLICY; disable entirely with SECURITY_CSP=false.
_DEFAULT_CSP = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "font-src 'self' data:; "
    "connect-src 'self' ws: wss: https:"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Defense-in-depth response headers for the API and any served SPA."""
    # CSRF/Origin guard for cookie-authenticated mutations: browsers always
    # send Origin on cross-origin POSTs; non-browser clients omit it and
    # Bearer-authenticated calls (no ambient cookie credential) are exempt.
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and "auth_token" in request.cookies
        and "authorization" not in request.headers
    ):
        _origin = request.headers.get("origin")
        if _origin and _origin.rstrip("/") not in ALLOWED_ORIGINS:
            return JSONResponse({"detail": "Forbidden origin"}, status_code=403)

    response = await call_next(request)

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    )
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    # MUST stay cross-origin: the API is consumed by a separately-hosted SPA
    # (Vercel -> backend), and `same-origin` here makes the browser reject
    # those cross-origin fetch() calls.
    response.headers.setdefault("Cross-Origin-Resource-Policy", "cross-origin")

    # CSP only in production: Vite's dev server injects an inline preamble
    # script that script-src 'self' would block.
    if IS_PRODUCTION and os.getenv("SECURITY_CSP", "true").lower() != "false":
        response.headers.setdefault(
            "Content-Security-Policy",
            os.getenv("CSP_POLICY", _DEFAULT_CSP),
        )

    _hsts = IS_PRODUCTION or os.getenv("COOKIE_SECURE", "false").lower() == "true"
    if IS_PRODUCTION and (request.url.scheme == "https" or _hsts):
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )

    return response

# Include API routes
app.include_router(router)
app.include_router(lab_router)
app.include_router(auth_router)
app.include_router(access_router)
app.include_router(report_router)
app.include_router(supporter_chat_router)

# Serve frontend static files
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
_assets_dir = os.path.join(STATIC_DIR, "assets")
if os.path.isdir(_assets_dir):
    app.mount("/assets", StaticFiles(directory=_assets_dir), name="assets")

# Prefixes owned by API routers; unknown paths under these must 404 (not 200)
_API_PREFIXES = ("api/", "ws/", "auth/")


def _safe_static_path(full_path: str) -> str | None:
    """Resolve full_path inside STATIC_DIR; return absolute path or None if outside/missing."""
    from pathlib import Path
    base = Path(STATIC_DIR).resolve()
    target = (base / full_path).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    if target.is_file():
        return str(target)
    return None

@app.get("/health")
async def health():
    try:
        from database import get_db_connection
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            cursor.fetchone()
        finally:
            conn.close()
        db_ok = True
    except Exception:
        logger.error("Database health check failed", exc_info=True)
        db_ok = False
    return {"status": "healthy" if db_ok else "degraded", "database": "ok" if db_ok else "down"}

@app.get("/{full_path:path}")
async def serve_frontend(request: Request, full_path: str):
    """Serve frontend for all non-API routes."""
    # API routes are handled by the routers above; unknown ones must 404
    if full_path.startswith(_API_PREFIXES):
        return JSONResponse({"detail": "Not found"}, status_code=404)

    # Try to serve the static file (containment-checked)
    file_path = _safe_static_path(full_path)
    if file_path:
        return FileResponse(file_path)

    # Default: serve index.html for SPA routing
    index_path = _safe_static_path("index.html")
    if index_path:
        return FileResponse(index_path)

    return {"message": "CML Assistant API"}

@app.websocket("/ws/chat")
async def websocket_endpoint(websocket: WebSocket, token: str = None,
                             ticket: str = None, patient_id: str = None):
    # Origin guard (CSWSH): browsers send Origin on WS handshakes; reject
    # origins outside the CORS allowlist before any credential is honored.
    _ws_origin = websocket.headers.get("origin")
    if _ws_origin and _ws_origin.rstrip("/") not in ALLOWED_ORIGINS:
        await websocket.close(code=4403, reason="Forbidden origin")
        return

    # Resolve identity: short-lived ticket (preferred) > legacy JWT query param
    # > HttpOnly auth_token cookie (same-site setups).
    user_id = None
    email = ""

    if ticket:
        from auth import verify_ws_ticket
        user_id = verify_ws_ticket(ticket)
        if not user_id:
            await websocket.close(code=4001, reason="Invalid or expired ticket")
            return
    elif token:
        from auth import verify_jwt_token
        payload = verify_jwt_token(token)
        if not payload or not payload.get("sub"):
            await websocket.close(code=4001, reason="Invalid token")
            return
        user_id = payload.get("sub")
        email = (payload.get("email") or "").strip().lower()
    else:
        cookie_token = websocket.cookies.get("auth_token")
        if cookie_token:
            from auth import verify_jwt_token
            payload = verify_jwt_token(cookie_token)
            if payload and payload.get("sub"):
                user_id = payload.get("sub")
                email = (payload.get("email") or "").strip().lower()

    if not user_id:
        await websocket.close(code=4001, reason="Missing credentials")
        return

    if not email:
        # Ticket/cookie carry no email; look it up so grant checks still work
        from database import get_user_by_id
        user = get_user_by_id(user_id)
        email = (user.get("email") if user else "") or ""

    await chat_websocket(websocket, user_id, email, patient_id)


async def _resolve_ws_identity(websocket: WebSocket, token: str = None, ticket: str = None):
    """Resolve (user_id, email) from ticket > legacy token > cookie.

    Mirrors the /ws/chat resolution so both endpoints share one credential
    policy (the existing endpoint keeps its inline copy untouched).
    """
    user_id = None
    email = ""
    if ticket:
        from auth import verify_ws_ticket

        user_id = verify_ws_ticket(ticket)
    elif token:
        from auth import verify_jwt_token

        payload = verify_jwt_token(token)
        if payload and payload.get("sub"):
            user_id = payload.get("sub")
            email = (payload.get("email") or "").strip().lower()
    else:
        cookie_token = websocket.cookies.get("auth_token")
        if cookie_token:
            from auth import verify_jwt_token

            payload = verify_jwt_token(cookie_token)
            if payload and payload.get("sub"):
                user_id = payload.get("sub")
                email = (payload.get("email") or "").strip().lower()
    if user_id and not email:
        from database import get_user_by_id

        user = get_user_by_id(user_id)
        email = (user.get("email") if user else "") or ""
    return user_id, email


@app.websocket("/ws/supporter-chat")
async def supporter_websocket_endpoint(websocket: WebSocket, token: str = None,
                                       ticket: str = None, patient_id: str = None,
                                       grant_id: int = None):
    """Patient<->supporter direct chat (separate from the AI /ws/chat loop)."""
    _ws_origin = websocket.headers.get("origin")
    if _ws_origin and _ws_origin.rstrip("/") not in ALLOWED_ORIGINS:
        await websocket.close(code=4403, reason="Forbidden origin")
        return

    user_id, email = await _resolve_ws_identity(websocket, token=token, ticket=ticket)
    if not user_id:
        await websocket.close(code=4001, reason="Missing credentials")
        return

    from api.supporter_websocket import supporter_chat_websocket

    await supporter_chat_websocket(websocket, user_id, email, patient_id, grant_id)


@app.on_event("startup")
async def startup_event():
    """Pre-download embedding model and ingest PDF on server start."""
    from agent.tools.rag_search import warm_up_embedding_model, ensure_pdf_ingested
    import threading

    def _startup_work():
        try:
            ensure_pdf_ingested()
            warm_up_embedding_model()
        except Exception as e:
            logger.warning(f"Startup RAG initialization failed: {e}")

    # Run in background thread so server starts immediately
    threading.Thread(target=_startup_work, daemon=True).start()