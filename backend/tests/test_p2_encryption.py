"""P2-3 encryption-at-rest tests (fake DB connection, no Postgres).

Covers: Fernet helpers with legacy-plaintext dual-read, and that
database.py encrypts free-text health fields on write and decrypts
on read (both new ciphertext and legacy plaintext rows).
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


class FakeCursor:
    def __init__(self, rows=None, one=(1,), rowcount=1):
        self.rows = rows or []
        self.one = one
        self.rowcount = rowcount
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.one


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


# --- helpers ------------------------------------------------------------------

def test_encrypt_helpers_roundtrip_and_legacy_fallback():
    from encryption import decrypt_maybe, encrypt_optional, encrypt_value, is_encrypted_value

    token = encrypt_value("hello")
    assert is_encrypted_value(token)
    assert not is_encrypted_value("hello")
    assert decrypt_maybe(token) == "hello"
    assert decrypt_maybe("legacy plaintext") == "legacy plaintext"
    assert decrypt_maybe(None) is None
    assert decrypt_maybe("") == ""
    assert encrypt_optional(None) is None
    assert decrypt_maybe(encrypt_optional("x")) == "x"


# --- writes encrypt -----------------------------------------------------------

def test_save_message_stores_encrypted_content(monkeypatch):
    from encryption import decrypt_value

    cur = FakeCursor()
    db = _patched(monkeypatch, cur)
    db.save_message("s1", "user", "my private symptom diary")
    stored = cur.executed[0][1][2]
    assert stored != "my private symptom diary"
    assert decrypt_value(stored) == "my private symptom diary"


def test_update_message_encrypts(monkeypatch):
    from encryption import decrypt_value

    cur = FakeCursor()
    db = _patched(monkeypatch, cur)
    db.update_message(7, "edited text", "s1")
    stored = cur.executed[0][1][0]
    assert decrypt_value(stored) == "edited text"


def test_create_session_encrypts_title(monkeypatch):
    from encryption import decrypt_value

    cur = FakeCursor()
    db = _patched(monkeypatch, cur)
    db.create_new_session("s1", "BCR results chat", user_id="u1")
    stored = cur.executed[0][1][1]
    assert decrypt_value(stored) == "BCR results chat"


def test_save_lab_result_encrypts_notes(monkeypatch):
    from encryption import decrypt_value

    cur = FakeCursor(one=(42,))
    db = _patched(monkeypatch, cur)
    db.save_lab_result("bcr_abl1", "0.5", "%", "2024-01-01", notes="felt tired", user_id="u1")
    params = cur.executed[0][1]
    assert decrypt_value(params[1]) == "0.5"          # value (pre-existing)
    assert decrypt_value(params[5]) == "felt tired"   # notes (P2-3)


def test_save_treatment_and_checkup_encrypt_free_text(monkeypatch):
    from encryption import decrypt_value

    cur = FakeCursor(one=(3,))
    db = _patched(monkeypatch, cur)
    db.save_treatment("imatinib", 400, "2024-01-01", reason_for_change="side effects", user_id="u1")
    assert decrypt_value(cur.executed[0][1][4]) == "side effects"

    cur2 = FakeCursor(one=(4,))
    db = _patched(monkeypatch, cur2)
    db.save_checkup_record("2024-02-01", doctor_advice="rest", medications_bought="none",
                           medication_cost="0", user_id="u1")
    params = cur2.executed[0][1]
    assert decrypt_value(params[1]) == "rest"
    assert decrypt_value(params[2]) == "none"


def test_save_reminder_encrypts_bring_items(monkeypatch):
    from encryption import decrypt_value

    cur = FakeCursor(one=(9,))
    db = _patched(monkeypatch, cur)
    db.save_checkup_reminder("2024-03-01", "report + med list", "u1")
    assert decrypt_value(cur.executed[0][1][1]) == "report + med list"


# --- reads dual-decrypt (new + legacy) ----------------------------------------

def test_get_session_messages_decrypts_and_passes_legacy(monkeypatch):
    from encryption import encrypt_value

    rows = [
        (1, "user", encrypt_value("new encrypted")),
        (2, "assistant", "legacy plaintext"),
    ]
    cur = FakeCursor(rows=rows)
    db = _patched(monkeypatch, cur)
    msgs = db.get_session_messages("s1")
    assert [m["content"] for m in msgs] == ["new encrypted", "legacy plaintext"]


def test_get_all_sessions_decrypts_titles(monkeypatch):
    from encryption import encrypt_value

    rows = [("s1", encrypt_value("new title"), "2024-01-01"), ("s2", "old title", "2024-01-02")]
    cur = FakeCursor(rows=rows)
    db = _patched(monkeypatch, cur)
    sessions = db.get_all_sessions(user_id="u1")
    assert sessions == [("s1", "new title", "2024-01-01"), ("s2", "old title", "2024-01-02")]


def test_get_lab_results_decrypts_notes_both_forms(monkeypatch):
    from encryption import encrypt_value

    rows = [
        (1, "bcr_abl1", encrypt_value("0.5"), "%", None, "2024-01-01", encrypt_value("note A"), "2024-01-01 10:00"),
        (2, "bcr_abl1", encrypt_value("0.6"), "%", None, "2024-02-01", "legacy note", "2024-02-01 10:00"),
        (3, "bcr_abl1", encrypt_value("0.7"), "%", None, "2024-03-01", None, "2024-03-01 10:00"),
    ]
    cur = FakeCursor(rows=rows)
    db = _patched(monkeypatch, cur)
    labs = db.get_lab_results(user_id="u1")
    assert labs[0]["notes"] == "note A"
    assert labs[1]["notes"] == "legacy note"
    assert labs[2]["notes"] is None
    assert labs[0]["value"] == "0.5"


def test_get_lab_results_handles_plaintext_and_bad_token(monkeypatch):
    from encryption import encrypt_value

    rows = [
        (1, "cbc_hemoglobin", encrypt_value("10.4"), "g/dL", None, "2025-08-28", None, "2025-08-28 10:00"),
        (2, "cbc_hemoglobin", "10.6", "g/dL", None, "2025-09-01", None, "2025-09-01 10:00"),
        (3, "cbc_hemoglobin", "gAAAA_corrupted_or_wrong_key_token", "g/dL", None, "2025-09-08", None, "2025-09-08 10:00"),
    ]
    cur = FakeCursor(rows=rows)
    db = _patched(monkeypatch, cur)
    labs = db.get_lab_results(user_id="u1")
    assert [l["value"] for l in labs] == ["10.4", "10.6", "[decryption error]"]
