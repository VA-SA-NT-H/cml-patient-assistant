"""P1 hardening regression tests (no database required).

Covers: response security headers, per-endpoint rate limiting (429),
WebSocket connection throttling, and frame-size guards.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ.setdefault("JWT_SECRET", "test-secret-key")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")


def _client():
    from fastapi.testclient import TestClient
    import api.main as m
    return TestClient(m.app)


# --- security headers ----------------------------------------------------------

def test_security_headers_present():
    resp = _client().get("/health")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "no-referrer"
    assert "camera=()" in resp.headers.get("Permissions-Policy", "")
    # Must stay cross-origin or the separately-hosted SPA cannot fetch the API
    assert resp.headers.get("Cross-Origin-Resource-Policy") == "cross-origin"


def test_security_headers_on_api_responses():
    resp = _client().get("/api/sessions")  # 401 path must still be hardened
    assert resp.status_code == 401
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"


# --- rate limiting -------------------------------------------------------------

def test_rate_limit_unit_window():
    from api.rate_limit import check, _buckets
    from fastapi import HTTPException

    key = "unit-test-window"
    _buckets[key].clear()
    for _ in range(3):
        check(key, 3, 60.0)  # within limit: no raise
    try:
        check(key, 3, 60.0)
        raised = False
    except HTTPException as e:
        raised = e.status_code == 429
    assert raised, "4th call inside the window must 429"
    _buckets[key].clear()


def test_rate_limit_scopes_are_independent():
    from api.rate_limit import check, _buckets
    from fastapi import HTTPException

    _buckets["scope-a"].clear()
    _buckets["scope-b"].clear()

    # Exhaust scope-a only (limit=1 → first call passes, second 429s)
    check("scope-a", 1, 60.0)
    try:
        check("scope-a", 1, 60.0)
        a_blocked = False
    except HTTPException:
        a_blocked = True

    # scope-b must be unaffected
    check("scope-b", 1, 60.0)
    assert a_blocked
    _buckets["scope-a"].clear()
    _buckets["scope-b"].clear()


def test_validate_key_endpoint_is_rate_limited():
    """Unauthenticated traffic still consumes the limiter, then 429s."""
    client = _client()
    statuses = set()
    saw_429 = False
    for _ in range(14):
        resp = client.post("/api/settings/validate-key", json={"value": "sk-test"})
        statuses.add(resp.status_code)
        if resp.status_code == 429:
            saw_429 = True
            break
    assert statuses <= {401, 429}, f"unexpected statuses: {statuses}"
    assert saw_429, "validate-key must return 429 once the window is exhausted"


# --- WebSocket throttling ------------------------------------------------------

def test_connection_limiter_min_interval():
    import time
    from api.rate_limit import ConnectionLimiter

    limiter = ConnectionLimiter(max_per_window=100, window_seconds=60.0,
                                min_interval_seconds=5.0)
    allowed, _ = limiter.allow()
    assert allowed
    allowed, retry_after = limiter.allow()
    assert not allowed
    assert retry_after > 0


def test_connection_limiter_max_per_window():
    from api.rate_limit import ConnectionLimiter

    limiter = ConnectionLimiter(max_per_window=3, window_seconds=60.0,
                                min_interval_seconds=0.0)
    results = [limiter.allow()[0] for _ in range(5)]
    assert results == [True, True, True, False, False]


def test_websocket_frame_limits_defined():
    import api.websocket as ws
    assert ws.MAX_FRAME_CHARS > 0
    assert ws.MAX_CHAT_CHARS > 0
    assert ws.MAX_CHAT_CHARS <= ws.MAX_FRAME_CHARS
