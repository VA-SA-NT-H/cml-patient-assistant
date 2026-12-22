from datetime import datetime, timezone
import os
import sys

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from api.supporter_registry import supporter_registry
from auth import get_current_user_info
from database import (
    delete_supporter_messages,
    get_grant,
    get_supporter_threads,
    list_supporter_messages,
    mark_supporter_messages_read,
)

router = APIRouter(prefix="/api/supporter-messages", tags=["supporter-messages"])

MAX_MESSAGE_LENGTH = 2000
MAX_BULK_DELETE = 500


class DeleteMessagesRequest(BaseModel):
    message_ids: list[int]


def other_role(role: str) -> str:
    return "supporter" if role == "patient" else "patient"


def party_role(grant: dict, user_id: str):
    """'patient' | 'supporter' if user_id is a party to this grant, else None."""
    if not grant:
        return None
    if grant.get("patient_id") == user_id:
        return "patient"
    if grant.get("caregiver_user_id") == user_id:
        return "supporter"
    return None


def authorized_grant(grant: dict, user_id: str):
    """Return (grant, my_role) if the grant is accepted and user is a party.

    Raises 403 otherwise (uniform, so grant existence/party membership is
    not enumerable by third parties).
    """
    role = party_role(grant, user_id)
    if role is None or grant.get("status") != "accepted":
        raise HTTPException(status_code=403, detail="No access to this conversation")
    return grant, role


@router.get("/threads")
async def list_threads(info: dict = Depends(get_current_user_info)):
    """My supporter-chat threads (accepted grants only)."""
    threads = get_supporter_threads(info["user_id"])
    for t in threads:
        t["my_role"] = "patient" if t.get("patient_id") == info["user_id"] else "supporter"
    return threads


@router.get("/{grant_id}")
async def get_thread_messages(grant_id: int, after_id: int = None, limit: int = 100,
                              info: dict = Depends(get_current_user_info)):
    """History for one thread, ascending; `after_id` replays after reconnect."""
    grant, _role = authorized_grant(get_grant(grant_id), info["user_id"])
    return list_supporter_messages(grant["id"], after_id=after_id, limit=limit)


@router.post("/{grant_id}/read")
async def mark_thread_read(grant_id: int, info: dict = Depends(get_current_user_info)):
    """Mark the counterpart's messages read; notify them live if connected."""
    grant, role = authorized_grant(get_grant(grant_id), info["user_id"])
    marked = mark_supporter_messages_read(grant["id"], info["user_id"])
    if marked:
        await supporter_registry.send_to(
            grant["id"],
            other_role(role),
            {
                "type": "read",
                "grant_id": grant["id"],
                "by_role": role,
                "at": datetime.now(timezone.utc).isoformat(),
            },
        )
    return {"marked": marked}


@router.post("/{grant_id}/delete")
async def delete_thread_messages(
    grant_id: int,
    body: DeleteMessagesRequest,
    info: dict = Depends(get_current_user_info),
):
    """Delete one or more of the caller's own messages in this thread."""
    grant, role = authorized_grant(get_grant(grant_id), info["user_id"])
    if not body.message_ids:
        raise HTTPException(status_code=400, detail="No messages specified")
    if len(body.message_ids) > MAX_BULK_DELETE:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete more than {MAX_BULK_DELETE} messages at once",
        )
    deleted_ids = delete_supporter_messages(
        grant["id"], info["user_id"], body.message_ids
    )
    if deleted_ids:
        payload = {
            "type": "deleted",
            "grant_id": grant["id"],
            "message_ids": deleted_ids,
        }
        await supporter_registry.send_to(grant["id"], other_role(role), payload)
        await supporter_registry.send_to(grant["id"], role, payload)
    return {"deleted_ids": deleted_ids, "deleted_count": len(deleted_ids)}
