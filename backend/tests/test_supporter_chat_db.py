"""Supporter-chat DB layer (fake DB, no Postgres).

Covers: schema creation, encrypted storage + decrypt-on-read, mark-read,
thread summaries, and erasure ordering (messages deleted before grants,
since they FK-reference access_grants).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("JWT_SECRET", "test-secret-key-for-tests-0123456789abcd")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")

from encryption import encrypt_value, is_encrypted_value  # noqa: E402


class FakeCursor:
    def __init__(self):
        self.executed = []
        self.rowcount = 0
        self._fetchone = lambda: ("patient@example.com",)
        self._fetchall = lambda: [("s1",)]

    def execute(self, query, params=None):
        self.executed.append((str(query), params))

    def fetchone(self):
        return self._fetchone()

    def fetchall(self):
        return self._fetchall()


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self, *args, **kwargs):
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


def test_init_db_creates_supporter_messages_table(monkeypatch):
    cur = FakeCursor()
    cur._fetchall = lambda: []
    db = _patched(monkeypatch, cur)
    db.init_db()
    assert any(
        "CREATE TABLE IF NOT EXISTS supporter_messages" in q for q in _queries(cur)
    ), "init_db must create the supporter_messages table"


def test_create_supporter_message_encrypts_and_returns_decrypted(monkeypatch):
    cur = FakeCursor()

    def fake_fetchone():
        _q, params = cur.executed[-1]
        return {
            "id": 9, "grant_id": params[0], "patient_id": params[1],
            "caregiver_user_id": params[2], "sender_user_id": params[3],
            "sender_role": params[4], "content": params[5],
            "created_at": "2026-12-21T10:00:00+00:00", "read_at": None,
        }

    cur._fetchone = fake_fetchone
    db = _patched(monkeypatch, cur)

    msg = db.create_supporter_message(
        grant_id=3, patient_id="p1", caregiver_user_id="c1",
        sender_user_id="c1", sender_role="supporter", content="hello patient",
    )
    stored = cur.executed[-1][1][5]
    assert stored != "hello patient"
    assert is_encrypted_value(stored)
    assert msg["content"] == "hello patient"
    assert msg["id"] == 9 and msg["sender_role"] == "supporter"


def test_list_supporter_messages_decrypts_and_orders(monkeypatch):
    cur = FakeCursor()
    cur._fetchall = lambda: [
        {"id": 1, "grant_id": 3, "content": encrypt_value("first"),
         "sender_user_id": "p1", "sender_role": "patient",
         "created_at": "2026-12-21T09:00:00+00:00", "read_at": "2026-12-21T09:05:00+00:00"},
        {"id": 2, "grant_id": 3, "content": encrypt_value("second"),
         "sender_user_id": "c1", "sender_role": "supporter",
         "created_at": "2026-12-21T09:10:00+00:00", "read_at": None},
    ]
    db = _patched(monkeypatch, cur)
    msgs = db.list_supporter_messages(3)
    assert [m["content"] for m in msgs] == ["first", "second"]
    q, params = cur.executed[-1]
    assert "ORDER BY id ASC" in q and params[0] == 3


def test_mark_supporter_messages_read_only_others(monkeypatch):
    cur = FakeCursor()
    cur.rowcount = 4
    db = _patched(monkeypatch, cur)
    n = db.mark_supporter_messages_read(3, reader_user_id="p1")
    assert n == 4
    q, params = cur.executed[-1]
    assert "sender_user_id <>" in q and "read_at IS NULL" in q
    assert params == (3, "p1")


def test_get_supporter_threads_shape(monkeypatch):
    cur = FakeCursor()
    cur._fetchall = lambda: [
        {
            "grant_id": 3, "patient_id": "p1", "caregiver_user_id": "c1",
            "counterpart_user_id": "c1", "counterpart_name": "Carol Carer",
            "counterpart_picture_url": None, "counterpart_email": "c@example.com",
            "last_message_encrypted": encrypt_value("see you Tuesday"),
            "last_at": "2026-12-21T09:10:00+00:00", "last_message_id": 2,
            "unread_count": 5,
        }
    ]
    db = _patched(monkeypatch, cur)
    threads = db.get_supporter_threads("p1")
    assert threads[0]["counterpart_name"] == "Carol Carer"
    assert threads[0]["last_message"] == "see you Tuesday"
    assert threads[0]["unread_count"] == 5
    q = cur.executed[-1][0]
    assert "status='accepted'" in q.replace(" ", "") or "status = 'accepted'" in q


def test_erasure_deletes_supporter_messages_before_grants(monkeypatch):
    for fn_name in ("delete_all_lab_data", "delete_account"):
        cur = FakeCursor()
        db = _patched(monkeypatch, cur)
        getattr(db, fn_name)(user_id="u1")
        qs = _queries(cur)
        msg_idx = next(i for i, q in enumerate(qs) if "DELETE FROM supporter_messages" in q)
        grant_idx = next(i for i, q in enumerate(qs) if "DELETE FROM access_grants" in q)
        assert msg_idx < grant_idx, f"{fn_name}: messages (FK) must be deleted before grants"
        q = qs[msg_idx]
        assert "patient_id" in q and "sender_user_id" in q


def test_delete_supporter_messages_scopes_sender_and_deduplicates(monkeypatch):
    cur = FakeCursor()
    cur._fetchall = lambda: [(2,), (5,)]
    db = _patched(monkeypatch, cur)
    deleted = db.delete_supporter_messages(3, sender_user_id="p1", message_ids=[5, 2, 5])
    assert deleted == [2, 5]
    q, params = cur.executed[-1]
    assert "DELETE FROM supporter_messages" in q
    assert "grant_id = %s" in q and "sender_user_id = %s" in q and "ANY(%s)" in q
    assert params == (3, "p1", [2, 5])


def test_delete_supporter_messages_empty_list_noop(monkeypatch):
    cur = FakeCursor()
    db = _patched(monkeypatch, cur)
    assert db.delete_supporter_messages(3, sender_user_id="p1", message_ids=[]) == []
    assert cur.executed == []
