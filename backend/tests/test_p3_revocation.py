"""P3 batch: JWT revocation + live-user checks + user-bound caregiver grants."""
import asyncio
import inspect
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("JWT_SECRET", "test-secret-key-for-p3-tests-0123456789")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")


def _info(token):
    import auth

    req = SimpleNamespace(cookies={"auth_token": token}, query_params={})
    return asyncio.run(auth.get_current_user_info(credentials=None, request=req))


def test_jwt_carries_unique_jti():
    from auth import create_jwt_token, verify_jwt_token

    a = verify_jwt_token(create_jwt_token("u1", "a@b.c"))
    b = verify_jwt_token(create_jwt_token("u1", "a@b.c"))
    assert a["jti"] and b["jti"] and a["jti"] != b["jti"]


def test_deleted_user_token_rejected(monkeypatch):
    import database
    from auth import create_jwt_token
    from fastapi import HTTPException

    monkeypatch.setattr(database, "get_user_by_id", lambda uid: None)
    monkeypatch.setattr(database, "is_token_revoked", lambda jti: False)
    try:
        _info(create_jwt_token("ghost", "g@b.c"))
        raised = False
    except HTTPException as e:
        raised = e.status_code == 401
    assert raised


def test_live_user_ok_and_revoked_jti_rejected(monkeypatch):
    import database
    from auth import create_jwt_token
    from fastapi import HTTPException

    monkeypatch.setattr(database, "get_user_by_id", lambda uid: {"user_id": uid})
    monkeypatch.setattr(database, "is_token_revoked", lambda jti: False)
    token = create_jwt_token("u1", "a@b.c")
    assert _info(token)["user_id"] == "u1"

    monkeypatch.setattr(database, "is_token_revoked", lambda jti: True)
    try:
        _info(token)
        raised = False
    except HTTPException as e:
        raised = e.status_code == 401
    assert raised


def test_init_db_creates_revocation_table_and_grant_binding_column():
    import database

    src = inspect.getsource(database.init_db)
    assert "revoked_tokens" in src
    assert "caregiver_user_id" in src


class _FakeCursor:
    def __init__(self, fetchone_seq=(), rows=()):
        self.executed = []
        self._seq = list(fetchone_seq)
        self._rows = list(rows)
        self.rowcount = 1

    def execute(self, q, p=None):
        self.executed.append((q, p))

    def fetchone(self):
        return self._seq.pop(0) if self._seq else None

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self, **kw):
        return self._cursor

    def commit(self):
        pass

    def close(self):
        pass


def test_revoke_and_check_token_fake_db(monkeypatch):
    import database

    cur = _FakeCursor(fetchone_seq=[(1,)])
    monkeypatch.setattr(database, "get_db_connection", lambda: _FakeConn(cur))
    database.revoke_token("jti-1", 9999999999)
    assert "revoked_tokens" in cur.executed[0][0]
    assert database.is_token_revoked("jti-1") is True


def test_consume_one_time_jti_atomic_fake_db(monkeypatch):
    import database

    cur = _FakeCursor(fetchone_seq=[("jti-once",), None])
    monkeypatch.setattr(database, "get_db_connection", lambda: _FakeConn(cur))
    assert database.consume_one_time_jti("jti-once", 9999999999) is True
    assert database.consume_one_time_jti("jti-once", 9999999999) is False
    assert "ON CONFLICT (jti) DO NOTHING RETURNING jti" in cur.executed[0][0]


def test_active_grants_prefer_user_id_binding(monkeypatch):
    import database

    cur = _FakeCursor(rows=[{"id": 1}])
    monkeypatch.setattr(database, "get_db_connection", lambda: _FakeConn(cur))
    grants = database.get_active_grants_for_caregiver("c@b.c", user_id="cu1")
    q, params = cur.executed[0]
    assert "caregiver_user_id" in q
    assert params == ("cu1", "c@b.c")
    assert grants == [{"id": 1}]


def test_accept_invite_binds_caregiver_user_id(monkeypatch):
    import database

    pending = {"id": 5, "status": "pending", "caregiver_email": "c@b.c"}
    updated = {**pending, "status": "accepted", "caregiver_user_id": "cu1"}
    cur = _FakeCursor(fetchone_seq=[updated])
    monkeypatch.setattr(database, "get_db_connection", lambda: _FakeConn(cur))
    monkeypatch.setattr(database, "get_grant", lambda iid: pending)
    monkeypatch.setattr(database, "get_user_by_email", lambda e: {"user_id": "cu1"})
    monkeypatch.setattr(database, "recompute_user_role", lambda uid: None)
    out = database.accept_invite(5, "c@b.c", caregiver_user_id="cu1")
    q, params = cur.executed[0]
    assert "caregiver_user_id" in q
    assert "cu1" in params
    assert out["status"] == "accepted"


def test_access_guard_passes_user_id(monkeypatch):
    import database
    from api.access_guard import resolve_effective_patient

    seen = {}

    def fake_grants(email, user_id=None):
        seen["user_id"] = user_id
        return [{"patient_id": "p1"}]

    monkeypatch.setattr(database, "get_active_grants_for_caregiver", fake_grants)
    # access_guard imported the name at module load; patch there too
    import api.access_guard as guard

    monkeypatch.setattr(guard, "get_active_grants_for_caregiver", fake_grants)
    assert resolve_effective_patient("cu1", "c@b.c") == "p1"
    assert seen["user_id"] == "cu1"
