from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import Literal
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from auth import get_current_user_info
from database import (
    create_invite, get_invites, delete_invite, get_incoming_invites,
    accept_invite, decline_invite, get_active_grants_for_caregiver,
    get_grant, get_user_by_id, update_invite_role,
)

router = APIRouter(prefix="/api/access", tags=["access"])


class InviteCreate(BaseModel):
    email: str
    role: Literal["viewer", "editor"] = "viewer"


class InviteRoleUpdate(BaseModel):
    role: Literal["viewer", "editor"]


def _norm(email: str) -> str:
    return email.strip().lower()


@router.post("/invites")
async def post_invite(body: InviteCreate, info: dict = Depends(get_current_user_info)):
    """Patient invites a caregiver email (pending until accepted)."""
    email = _norm(body.email)
    if not email or "@" not in email or " " in email:
        raise HTTPException(400, "Invalid email")
    if email == _norm(info["email"]):
        raise HTTPException(400, "Cannot invite your own email")
    try:
        return create_invite(info["user_id"], email, role=body.role)
    except ValueError:
        raise HTTPException(409, "Invite already pending or active")


@router.get("/invites")
async def list_invites(info: dict = Depends(get_current_user_info)):
    """A patient's outgoing invites (pending + accepted)."""
    return get_invites(info["user_id"])


@router.delete("/invites/{invite_id}")
async def revoke_invite(invite_id: int, info: dict = Depends(get_current_user_info)):
    """Patient revokes/withdraws an invite. Scoped to the owning patient."""
    grant = get_grant(invite_id)
    if not grant:
        raise HTTPException(404, "Invite not found")
    if grant["patient_id"] != info["user_id"]:
        raise HTTPException(403, "Not your invite")
    # delete_invite also recomputes the caregiver's role
    delete_invite(invite_id, info["user_id"])
    return {"revoked": True}


@router.patch("/invites/{invite_id}")
async def patch_invite_role(invite_id: int, body: InviteRoleUpdate,
                            info: dict = Depends(get_current_user_info)):
    """Patient changes a grant's access role (viewer <-> editor)."""
    grant = get_grant(invite_id)
    if not grant:
        raise HTTPException(404, "Invite not found")
    if grant["patient_id"] != info["user_id"]:
        raise HTTPException(403, "Not your invite")
    updated = update_invite_role(invite_id, info["user_id"], body.role)
    if not updated:
        raise HTTPException(409, "Invite is no longer active")
    return updated


@router.get("/incoming")
async def list_incoming(info: dict = Depends(get_current_user_info)):
    """Pending invites addressed to the current user's email."""
    return get_incoming_invites(_norm(info["email"]))


@router.post("/incoming/{invite_id}/accept")
async def accept(invite_id: int, info: dict = Depends(get_current_user_info)):
    try:
        return accept_invite(invite_id, _norm(info["email"]), caregiver_user_id=info["user_id"])
    except ValueError:
        raise HTTPException(404, "Invite not found")


@router.post("/incoming/{invite_id}/decline")
async def decline(invite_id: int, info: dict = Depends(get_current_user_info)):
    if not decline_invite(invite_id, _norm(info["email"])):
        raise HTTPException(404, "Invite not found")
    return {"declined": True}


@router.get("/patients")
async def list_patients(info: dict = Depends(get_current_user_info)):
    """Active grants for the current caregiver (drives the patient switcher)."""
    grants = get_active_grants_for_caregiver(_norm(info["email"]), user_id=info["user_id"])
    out = []
    for g in grants:
        p = get_user_by_id(g["patient_id"]) or {}
        out.append({"patient_id": g["patient_id"], "name": p.get("name"),
                    "picture_url": p.get("picture_url"), "role": g.get("role", "viewer")})
    return out


@router.get("/activity")
async def list_activity(info: dict = Depends(get_current_user_info)):
    """A patient's grants (pending + accepted) with caregiver last activity."""
    rows = get_invites(info["user_id"])
    out = []
    for g in rows:
        out.append({"grant_id": g["id"], "patient_id": g["patient_id"],
                    "caregiver_email": g["caregiver_email"],
                    "caregiver_name": g.get("caregiver_name"),
                    "status": g["status"],
                    "role": g.get("role", "viewer"),
                    "last_viewed_at": g.get("last_viewed_at"),
                    "last_chated_at": g.get("last_chated_at")})
    return out
