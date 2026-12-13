import sys, os, uuid, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from api.main import app
from auth import create_jwt_token
from database import create_user, create_new_session, save_message

client = TestClient(app)
def _mk(prefix):
    uid = f"{prefix}-{uuid.uuid4().hex[:10]}"; email = f"{uid}@example.com"
    create_user(uid, email, name=prefix); return uid, email

def test_ws_rejects_foreign_session():
    pid, pemail = _mk("pat"); cid, cemail = _mk("car")
    sid = f"s-{uuid.uuid4().hex[:10]}"
    create_new_session(sid, "private", pid)
    save_message(sid, "user", "secret history")
    token = create_jwt_token(cid, cemail)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/chat?token={token}") as ws:
            ws.send_json({"type": "chat", "session_id": sid, "message": "hi"})
            ws.receive_json()
    assert exc.value.code == 4003

def test_ws_owner_gets_key_error_not_crash():
    # owner without API key: connection stays open, gets "API key required"
    pid, pemail = _mk("pat")
    sid = f"s-{uuid.uuid4().hex[:10]}"
    create_new_session(sid, "mine", pid)
    token = create_jwt_token(pid, pemail)
    with client.websocket_connect(f"/ws/chat?token={token}") as ws:
        ws.send_json({"type": "chat", "session_id": sid, "message": "hello"})
        data = ws.receive_json()
        assert data["type"] == "error"
