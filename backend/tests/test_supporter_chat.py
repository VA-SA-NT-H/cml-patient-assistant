"""Patient<->supporter chat: REST authorization + WebSocket relay (fake DB)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from api.main import app  # noqa: E402
from auth import create_jwt_token, get_current_user_info  # noqa: E402

GRANT = {
    "id": 3, "patient_id": "p1", "caregiver_user_id": "c1",
    "caregiver_email": "c@example.com", "status": "accepted", "role": "viewer",
}
THREAD_ROW = {
    "grant_id": 3, "patient_id": "p1", "caregiver_user_id": "c1",
    "counterpart_user_id": "c1", "counterpart_name": "Carol Carer",
    "counterpart_picture_url": None, "counterpart_email": "c@example.com",
    "last_message": "hello", "last_at": "2026-12-21T09:10:00+00:00",
    "last_message_id": 1, "unread_count": 1,
}
MSG = {
    "id": 1, "grant_id": 3, "patient_id": "p1", "caregiver_user_id": "c1",
    "sender_user_id": "c1", "sender_role": "supporter", "content": "hello",
    "created_at": "2026-12-21T09:10:00+00:00", "read_at": None,
}


@pytest.fixture
def chat(monkeypatch):
    import api.supporter_chat_routes as routes
    import api.supporter_websocket as wsmod

    grant = dict(GRANT)
    monkeypatch.setattr(routes, "get_grant", lambda gid: dict(grant) if gid == 3 else None)
    monkeypatch.setattr(routes, "get_supporter_threads", lambda uid: [dict(THREAD_ROW)])
    monkeypatch.setattr(routes, "list_supporter_messages", lambda gid, after_id=None, limit=100: [dict(MSG)])
    monkeypatch.setattr(routes, "mark_supporter_messages_read", lambda gid, reader: 1)

    monkeypatch.setattr(wsmod, "get_grant", lambda gid: dict(grant) if gid == 3 else None)

    def fake_active_grant(patient_id, email, user_id=None):
        # Emulates the real binding check: only the grant's supporter matches.
        if patient_id == "p1" and grant["status"] == "accepted" and user_id == "c1":
            return dict(grant)
        return None

    monkeypatch.setattr(wsmod, "get_active_grant", fake_active_grant)
    monkeypatch.setattr(
        wsmod, "create_supporter_message",
        lambda **kw: {**MSG, "content": kw["content"], "sender_user_id": kw["sender_user_id"],
                      "sender_role": kw["sender_role"]},
    )
    monkeypatch.setattr(wsmod, "touch_grant", lambda *a, **k: None)
    yield grant
    app.dependency_overrides.pop(get_current_user_info, None)


def _as(user_id, email):
    async def fake_info():
        return {"user_id": user_id, "email": email}
    app.dependency_overrides[get_current_user_info] = fake_info


def _client():
    return TestClient(app, raise_server_exceptions=False)


def test_rest_threads_history_read_both_parties(chat):
    client = _client()
    # patient side
    _as("p1", "p@example.com")
    threads = client.get("/api/supporter-messages/threads")
    assert threads.status_code == 200, threads.text
    assert threads.json()[0]["my_role"] == "patient"
    assert threads.json()[0]["unread_count"] == 1
    hist = client.get("/api/supporter-messages/3")
    assert hist.status_code == 200 and hist.json()[0]["content"] == "hello"
    assert client.post("/api/supporter-messages/3/read").json() == {"marked": 1}
    # supporter side (viewer grant can still chat)
    _as("c1", "c@example.com")
    threads = client.get("/api/supporter-messages/threads")
    assert threads.json()[0]["my_role"] == "supporter"
    assert client.get("/api/supporter-messages/3").status_code == 200


def test_rest_third_party_pending_revoked_denied(chat):
    client = _client()
    _as("intruder", "x@example.com")
    assert client.get("/api/supporter-messages/3").status_code == 403
    assert client.post("/api/supporter-messages/3/read").status_code == 403

    _as("p1", "p@example.com")
    chat["status"] = "pending"
    assert client.get("/api/supporter-messages/3").status_code == 403
    chat["status"] = "revoked"
    assert client.get("/api/supporter-messages/3").status_code == 403


def test_ws_relay_presence_typing_and_revoke(chat):
    client = _client()
    ptok = create_jwt_token("p1", "p@example.com")
    ctok = create_jwt_token("c1", "c@example.com")
    purl = f"/ws/supporter-chat?token={ptok}&patient_id=p1&grant_id=3"
    surl = f"/ws/supporter-chat?token={ctok}&patient_id=p1"

    with client.websocket_connect(purl) as pws:
        first = pws.receive_json()
        assert first["type"] == "presence" and first["online"] is False  # supporter offline yet

        with client.websocket_connect(surl) as sws:
            s_first = sws.receive_json()
            assert s_first["type"] == "presence" and s_first["online"] is True  # patient online
            p_notice = pws.receive_json()
            assert p_notice["type"] == "presence" and p_notice["online"] is True

            sws.send_json({"type": "send", "content": "hi there", "temp_id": "t1"})
            ack = sws.receive_json()
            assert ack["type"] == "ack" and ack["temp_id"] == "t1"
            assert ack["message"]["content"] == "hi there"
            delivered = pws.receive_json()
            assert delivered["type"] == "message"
            assert delivered["message"]["sender_user_id"] == "c1"
            assert delivered["message"]["content"] == "hi there"

            sws.send_json({"type": "typing", "typing": True})
            typing = pws.receive_json()
            assert typing["type"] == "typing" and typing["typing"] is True

            # revoking the grant cuts the live chat on the next send
            chat["status"] = "revoked"
            sws.send_json({"type": "send", "content": "still there?", "temp_id": "t2"})
            err = sws.receive_json()
            assert err["type"] == "error"
            with pytest.raises(WebSocketDisconnect):
                sws.receive_json()


def test_ws_rejects_third_party(chat):
    client = _client()
    tok = create_jwt_token("intruder", "x@example.com")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/supporter-chat?token={tok}&patient_id=p1&grant_id=3") as ws:
            ws.receive_json()
