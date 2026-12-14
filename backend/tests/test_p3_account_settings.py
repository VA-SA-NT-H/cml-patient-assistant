"""P2-5 account erasure + settings-encryption hardening (fake DB, no Postgres).

delete_all_lab_data is a dashboard RESET (users row survives, session stays
usable) but must revoke access grants; delete_account is full erasure.
Gemini keys must be encrypted at the DB layer exactly once.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ.setdefault("JWT_SECRET", "test-secret-key-for-p3-tests-0123456789")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")


class FakeCursor:
    def __init__(self, email="patient@example.com", session_rows=(("s1",),)):
        self.email = email
        self.session_rows = list(session_rows)
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def fetchone(self):
        return (self.email,),  # placeholder replaced below

    def fetchall(self):
        return self.session_rows


def _cursor(email="patient@example.com"):
    cur = FakeCursor(email=email)

    def fetchone():
        return (cur.email,)

    cur.fetchone = fetchone
    return cur


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def commit(self):
        pass

    def close(self):
        pass


def _patched(monkeypatch, cursor):
    import database

    monkeypatch.setattr(database, "get_db_connection", lambda: FakeConn(cursor))
    return database


def _queries(cursor):
    return [q for q, _ in cursor.executed]


def test_reset_revokes_grants_both_directions_but_keeps_user(monkeypatch):
    cur = _cursor()
    db = _patched(monkeypatch, cur)
    db.delete_all_lab_data(user_id="u1")
    qs = _queries(cur)
    grant_qs = [q for q in qs if "access_grants" in q]
    assert any("patient_id" in q for q in grant_qs), "outgoing grants must be revoked on reset"
    assert any("caregiver_email" in q for q in grant_qs), "incoming grants must be revoked on reset"
    assert not any(q.startswith("DELETE FROM users") for q in qs), "reset must keep the user row"


def test_delete_all_lab_data_refuses_unscoped_wipe(monkeypatch):
    import pytest

    cur = _cursor()
    db = _patched(monkeypatch, cur)
    with pytest.raises(ValueError):
        db.delete_all_lab_data(user_id=None)
    assert cur.executed == []


def test_delete_account_erases_everything_users_last(monkeypatch):
    cur = _cursor()
    db = _patched(monkeypatch, cur)
    db.delete_account(user_id="u1")
    qs = _queries(cur)
    joined = "\n".join(qs)
    for table in ("access_grants", "messages", "sessions", "lab_results", "treatments",
                  "checkup_records", "checkup_reminders", "user_settings", "users"):
        assert f"DELETE FROM {table}" in joined, table
    grant_idx = next(i for i, q in enumerate(qs) if "DELETE FROM access_grants" in q)
    users_idx = next(i for i, q in enumerate(qs) if q.startswith("DELETE FROM users"))
    assert grant_idx < users_idx, "grants (FK refs) must go before users"
    # caregiver_email params carry the resolved patient email
    assert any(p and "patient@example.com" in str(p) for _, p in cur.executed)


def test_save_setting_encrypts_only_gemini_key_at_db_layer(monkeypatch):
    from encryption import decrypt_value, is_encrypted_value

    cur = _cursor()
    db = _patched(monkeypatch, cur)
    db.save_setting("gemini_api_key", "AIza-secret", user_id="u1")
    stored = cur.executed[0][1][1]
    assert is_encrypted_value(stored)
    assert decrypt_value(stored) == "AIza-secret"

    cur2 = _cursor()
    db = _patched(monkeypatch, cur2)
    db.save_setting("theme", "dark", user_id="u1")
    assert cur2.executed[0][1][1] == "dark"  # non-sensitive keys untouched


def test_route_no_longer_double_encrypts_gemini_key():
    import inspect
    from api.lab_routes import save_user_setting

    src = inspect.getsource(save_user_setting)
    assert "encrypt_value" not in src, "encryption belongs in database.save_setting now"


def test_migration_writes_no_marker_row(monkeypatch):
    """user_settings.user_id is PK/NOT NULL + FK: no global marker row can
    exist there ('system' breaks FK, NULL breaks NOT NULL). The migration
    is idempotent (deletes source rows), so it needs no marker at all."""
    cur = _cursor(email=None)
    cur.fetchone = lambda: None
    cur.fetchall = lambda: []
    db = _patched(monkeypatch, cur)
    db.migrate_checkup_settings()
    assert not any("INSERT INTO user_settings" in q for q, _ in cur.executed)
    assert not any("'system'" in q for q, _ in cur.executed)


def test_websocket_uses_dual_read_for_api_key():
    import inspect
    from api import websocket

    src = inspect.getsource(websocket)
    assert "decrypt_maybe(api_key)" in src
