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
