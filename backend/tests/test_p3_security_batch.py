"""P1 security batch (audit items 1-5): env fail-open, cookie-secure
defaults, proxy-header trust, bucket eviction, wildcard CORS, Origin guard."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ.setdefault("JWT_SECRET", "test-secret-key-for-p3-tests-0123456789")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")


def test_production_like_env_names_are_hardened(monkeypatch):
    import auth

    for value in ("production", "prod", "staging", " Production "):
        monkeypatch.setenv("ENVIRONMENT", value)
        monkeypatch.delenv("ENV", raising=False)
        assert auth.is_production_environment() is True, value
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert auth.is_production_environment() is False


def test_cookie_secure_defaults_on_in_production(monkeypatch):
    import auth

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    assert auth.cookie_secure() is True
    # Explicit opt-out still honored (e.g. local TLS-less staging)
    monkeypatch.setenv("COOKIE_SECURE", "false")
    assert auth.cookie_secure() is False
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    assert auth.cookie_secure() is False


def test_cookie_samesite_follows_secure_and_allows_override(monkeypatch):
    import auth

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.delenv("COOKIE_SAMESITE", raising=False)
    assert auth.cookie_samesite() == "none"

    monkeypatch.setenv("ENVIRONMENT", "development")
    assert auth.cookie_samesite() == "lax"

    monkeypatch.setenv("COOKIE_SAMESITE", "strict")
    assert auth.cookie_samesite() == "strict"

    monkeypatch.setenv("COOKIE_SAMESITE", "invalid")
    assert auth.cookie_samesite() == "lax"


def test_auth_cookies_use_samesite_none_in_production_and_lax_in_dev(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from api import auth_routes

    async def fake_authorize_access_token(req):
        return {
            "userinfo": {
                "sub": "user-123",
                "email": "user@example.com",
                "email_verified": True,
                "name": "Test User",
                "picture": None,
            }
        }

    monkeypatch.setattr(auth_routes.oauth.google, "authorize_access_token", fake_authorize_access_token)
    monkeypatch.setattr(auth_routes, "create_user", lambda **kw: {"user_id": "user-123"})
    monkeypatch.setattr(auth_routes, "recompute_user_role", lambda uid: None)
    monkeypatch.setattr(
        auth_routes,
        "get_user_by_id",
        lambda uid: {"user_id": "user-123", "email": "user@example.com", "name": "Test User"},
    )
    monkeypatch.setenv("FRONTEND_URL", "https://app.example.com")

    def _run_for_env(env_name: str):
        monkeypatch.setenv("ENVIRONMENT", env_name)
        monkeypatch.delenv("COOKIE_SECURE", raising=False)
        monkeypatch.delenv("COOKIE_SAMESITE", raising=False)
        req = SimpleNamespace(session={"login_intent": "patient"}, cookies={}, headers={})
        login_resp = asyncio.run(auth_routes.google_callback(request=req, _rl=None))
        logout_resp = asyncio.run(auth_routes.logout(request=req))
        login_cookies = [v.decode() for k, v in login_resp.raw_headers if k == b"set-cookie"]
        logout_cookies = [v.decode() for k, v in logout_resp.raw_headers if k == b"set-cookie"]
        return login_cookies[0].lower(), logout_cookies[0].lower()

    prod_login, prod_logout = _run_for_env("production")
    assert "samesite=none" in prod_login and "secure" in prod_login
    assert "samesite=none" in prod_logout and "secure" in prod_logout

    dev_login, dev_logout = _run_for_env("development")
    assert "samesite=lax" in dev_login and "; secure" not in dev_login
    assert "samesite=lax" in dev_logout and "; secure" not in dev_logout


def test_oauth_exchange_code_is_single_use_and_returns_jwt(monkeypatch):
    import asyncio
    import json
    from urllib.parse import urlparse, parse_qs
    from types import SimpleNamespace
    import auth
    import database
    from fastapi import HTTPException
    from api import auth_routes

    used_jtis = set()

    def fake_consume_jti(jti, expires_at):
        if jti in used_jtis:
            return False
        used_jtis.add(jti)
        return True

    async def fake_authorize_access_token(req):
        return {
            "userinfo": {
                "sub": "user-123",
                "email": "user@example.com",
                "email_verified": True,
                "name": "Test User",
                "picture": None,
            }
        }

    monkeypatch.setattr(database, "consume_one_time_jti", fake_consume_jti)
    monkeypatch.setattr(auth_routes.oauth.google, "authorize_access_token", fake_authorize_access_token)
    monkeypatch.setattr(auth_routes, "create_user", lambda **kw: {"user_id": "user-123"})
    monkeypatch.setattr(auth_routes, "recompute_user_role", lambda uid: None)
    monkeypatch.setattr(
        auth_routes,
        "get_user_by_id",
        lambda uid: {"user_id": "user-123", "email": "user@example.com", "name": "Test User"},
    )
    monkeypatch.setenv("FRONTEND_URL", "https://app.example.com")

    req = SimpleNamespace(session={"login_intent": "patient"}, cookies={}, headers={})
    redirect = asyncio.run(auth_routes.google_callback(request=req, _rl=None))
    location = redirect.headers["location"]
    parsed = urlparse(location)
    code = parse_qs(parsed.query)["code"][0]
    # Long-lived JWT must never appear in the redirect URL
    assert auth.verify_jwt_token(code) is None

    body = auth_routes.ExchangeCodeRequest(code=code)
    resp = asyncio.run(auth_routes.exchange_oauth_code(body=body, request=req, _rl=None))
    payload = json.loads(resp.body.decode())
    claims = auth.verify_jwt_token(payload["access_token"])
    assert claims["sub"] == "user-123"

    # Replaying the same code must fail
    try:
        asyncio.run(auth_routes.exchange_oauth_code(body=body, request=req, _rl=None))
        assert False, "Expected second exchange to fail"
    except HTTPException as exc:
        assert exc.status_code == 401


class _FakeClient:
    host = "10.0.0.9"


class _FakeRequest:
    def __init__(self, headers):
        self.headers = headers
        self.client = _FakeClient()


def test_spoofed_xff_ignored_unless_proxy_trusted(monkeypatch):
    from api.rate_limit import client_key

    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    a = client_key(_FakeRequest({"x-forwarded-for": "1.2.3.4"}), "s")
    b = client_key(_FakeRequest({"x-forwarded-for": "5.6.7.8"}), "s")
    assert a == b == "s:10.0.0.9"  # spoofed header ignored, peer IP used

    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    # Last hop is appended by the nearest (trusted) proxy; first is client-supplied
    c = client_key(_FakeRequest({"x-forwarded-for": "1.2.3.4, 203.0.113.7"}), "s")
    assert c == "s:203.0.113.7"


def test_rate_limit_buckets_are_evicted(monkeypatch):
    import time
    from api.rate_limit import _buckets, check

    _buckets.clear()
    try:
        old = time.monotonic() - 4000  # older than the 3600s sweep horizon
        for i in range(10001):
            _buckets[f"sweep:{i}"].append(old)
        check("sweep:fresh", 10, 60.0)  # triggers sweep when over capacity
        assert "sweep:0" not in _buckets
        assert "sweep:fresh" in _buckets
    finally:
        _buckets.clear()


def test_prod_origins_reject_wildcard():
    import pytest
    import api.main as m

    assert m._validate_prod_origins(["https://app.example.com"]) == ["https://app.example.com"]
    with pytest.raises(RuntimeError):
        m._validate_prod_origins(["*"])
    with pytest.raises(RuntimeError):
        m._validate_prod_origins([])


def test_cookie_mutation_with_bad_origin_is_403():
    from fastapi.testclient import TestClient
    import api.main as m

    client = TestClient(m.app, raise_server_exceptions=False)
    bad = client.post(
        "/auth/logout",
        headers={"Origin": "https://evil.example"},
        cookies={"auth_token": "anything"},
    )
    assert bad.status_code == 403

    good = client.post(
        "/auth/logout",
        headers={"Origin": "http://localhost:5173"},
        cookies={"auth_token": "anything"},
    )
    assert good.status_code == 200

    # No Origin (non-browser client) and Bearer-authenticated calls are unaffected
    assert client.post("/auth/logout", cookies={"auth_token": "anything"}).status_code == 200
    bearer = client.post(
        "/auth/logout",
        headers={"Origin": "https://evil.example", "Authorization": "Bearer x"},
        cookies={"auth_token": "anything"},
    )
    assert bearer.status_code == 200


def test_websocket_bad_origin_closed_4403():
    import pytest
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    import api.main as m

    client = TestClient(m.app, raise_server_exceptions=False)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/chat", headers={"origin": "https://evil.example"}):
            pass
    assert exc.value.code == 4403

    with pytest.raises(WebSocketDisconnect) as exc2:
        with client.websocket_connect("/ws/chat", headers={"origin": "http://localhost:5173"}):
            pass
    assert exc2.value.code == 4001  # allowed origin, falls through to auth
