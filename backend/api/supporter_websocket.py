"""Real-time patient<->supporter chat over WebSocket.

Protocol (JSON frames):
  client -> server: {"type": "send", "content": str, "temp_id": str}
                    {"type": "typing", "typing": bool}
  server -> client: {"type": "presence", "grant_id": int, "online": bool}
                    {"type": "message", "message": {...}}
                    {"type": "ack", "temp_id": ..., "message": {...}}
                    {"type": "typing", "grant_id": int, "typing": bool}
                    {"type": "read", "grant_id": int, "by_role": ..., "at": ...}
                    {"type": "deleted", "grant_id": int, "message_ids": list[int]}
                    {"type": "error", "message": str}

Messages are persisted (encrypted) BEFORE broadcast. The grant is
re-resolved and re-checked on connect AND on every send, so revoking
access cuts a live chat immediately.
"""
import os
import sys

from starlette.websockets import WebSocketDisconnect

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from api.supporter_chat_routes import MAX_MESSAGE_LENGTH, other_role, party_role
from api.supporter_registry import supporter_registry
from database import (
    create_supporter_message,
    get_active_grant,
    get_grant,
    touch_grant,
)


def resolve_party(user_id: str, email: str, patient_id: str = None, grant_id: int = None):
    """Resolve (grant, my_role) server-side; client-supplied ids are hints
    that must match a real accepted grant binding this user. (None, None)
    when unauthorized."""
    grant = None
    if grant_id:
        grant = get_grant(grant_id)
        if patient_id and grant and grant.get("patient_id") != patient_id:
            return None, None
    elif patient_id and patient_id != user_id:
        grant = get_active_grant(patient_id, email, user_id=user_id)
    if not grant or grant.get("status") != "accepted":
        return None, None
    role = party_role(grant, user_id)
    if role is None and patient_id and patient_id != user_id:
        # Legacy unbound grant matched by email inside get_active_grant:
        # the supporter side is still this user.
        if get_active_grant(patient_id, email, user_id=user_id):
            role = "supporter"
    if role is None:
        return None, None
    return grant, role


async def supporter_chat_websocket(websocket, user_id: str, email: str,
                                   patient_id: str = None, grant_id: int = None):
    grant, role = resolve_party(user_id, email, patient_id, grant_id)
    if not grant:
        await websocket.close(code=4403, reason="No access to this conversation")
        return

    grant_id = grant["id"]
    peer_role = other_role(role)
    await websocket.accept()
    first_for_role = supporter_registry.register(grant_id, role, websocket)
    try:
        await websocket.send_json({
            "type": "presence",
            "grant_id": grant_id,
            "online": supporter_registry.is_online(grant_id, peer_role),
        })
        if first_for_role:
            await supporter_registry.send_to(
                grant_id, peer_role,
                {"type": "presence", "grant_id": grant_id, "online": True},
            )

        while True:
            data = await websocket.receive_json()
            frame_type = data.get("type") if isinstance(data, dict) else None

            if frame_type == "send":
                content = str(data.get("content") or "").strip()
                if not content:
                    await websocket.send_json({"type": "error", "message": "Message is empty"})
                    continue
                if len(content) > MAX_MESSAGE_LENGTH:
                    await websocket.send_json({
                        "type": "error",
                        "message": f"Message is too long (max {MAX_MESSAGE_LENGTH} characters)",
                    })
                    continue

                # Re-check the grant per send: revocation must cut live chats.
                current = get_grant(grant_id)
                if (not current or current.get("status") != "accepted"
                        or party_role(current, user_id) != role):
                    await websocket.send_json({
                        "type": "error",
                        "message": "This conversation is no longer available",
                    })
                    await websocket.close(code=4403, reason="Conversation revoked")
                    return

                message = create_supporter_message(
                    grant_id=grant_id,
                    patient_id=current["patient_id"],
                    caregiver_user_id=current.get("caregiver_user_id") or user_id,
                    sender_user_id=user_id,
                    sender_role=role,
                    content=content,
                )
                try:
                    touch_grant(grant_id, "last_chated_at")
                except Exception:
                    pass  # activity stamp is best-effort

                await websocket.send_json({
                    "type": "ack",
                    "temp_id": data.get("temp_id"),
                    "message": message,
                })
                await supporter_registry.send_to(
                    grant_id, peer_role, {"type": "message", "message": message}
                )

            elif frame_type == "typing":
                await supporter_registry.send_to(
                    grant_id, peer_role,
                    {"type": "typing", "grant_id": grant_id,
                     "typing": bool(data.get("typing"))},
                )

            else:
                await websocket.send_json({
                    "type": "error", "message": "Unknown message type",
                })
    except WebSocketDisconnect:
        pass
    finally:
        if supporter_registry.unregister(grant_id, role, websocket):
            await supporter_registry.send_to(
                grant_id, peer_role,
                {"type": "presence", "grant_id": grant_id, "online": False},
            )
