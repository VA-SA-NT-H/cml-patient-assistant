from typing import Optional
from fastapi import Depends, HTTPException, Query
from auth import get_current_user_info
from database import (
    get_active_grants_for_caregiver, get_active_grant, get_user_by_id, touch_grant,
)


def resolve_effective_patient(user_id: str, email: str,
                              requested_patient_id: Optional[str] = None) -> str:
    """Resolve which patient's data a request may read.

    Explicit ?patient_id= wins (must be self or an active grant, else 403);
    with no explicit id, a caregiver with exactly one active grant gets that
    patient, everyone else gets their own data.
    """
    if requested_patient_id:
        if requested_patient_id == user_id:
            return user_id
        if not get_active_grant(requested_patient_id, email, user_id=user_id):
            raise HTTPException(status_code=403, detail="No access to this patient")
        return requested_patient_id
    grants = get_active_grants_for_caregiver(email, user_id=user_id)
    if len(grants) == 1:
        return grants[0]["patient_id"]
    return user_id


async def require_patient_access(
    info: dict = Depends(get_current_user_info),
    patient_id: Optional[str] = Query(None),
) -> str:
    """FastAPI dependency: returns the effective patient_id for a read request.

    Raises 403 when an explicit patient_id is not accessible, and records
    last_viewed_at on the grant when reading someone else's data.
    """
    effective = resolve_effective_patient(info["user_id"], info["email"], patient_id)
    if effective != info["user_id"]:
        grant = get_active_grant(effective, info["email"], user_id=info["user_id"])
        if not grant:
            raise HTTPException(status_code=403, detail="Access revoked")
        touch_grant(grant["id"], "last_viewed_at")
    return effective


async def require_patient_role(info: dict = Depends(get_current_user_info)) -> str:
    """FastAPI dependency for mutations: 403 for pure-support (read-only) accounts.

    Mutations stay self-scoped (they operate on the caller's own rows);
    this only blocks accounts whose role is 'support'.
    """
    user = get_user_by_id(info["user_id"])
    if user and user.get("role") == "support":
        raise HTTPException(status_code=403, detail="Read-only access")
    return info["user_id"]


async def require_edit_access(
    info: dict = Depends(get_current_user_info),
    patient_id: Optional[str] = Query(None),
) -> str:
    """FastAPI dependency for mutations: returns the patient id to write to.

    - No patient_id (or patient_id == self): same rule as
      require_patient_role — pure-support accounts are blocked, everyone
      else mutates their own rows.
    - patient_id of another patient: requires an accepted grant with
      role='editor'; viewers and third parties get 403.
    """
    target = patient_id or info["user_id"]
    if target == info["user_id"]:
        return await require_patient_role(info=info)
    grant = get_active_grant(target, info["email"], user_id=info["user_id"])
    if not grant:
        raise HTTPException(status_code=403, detail="No access to this patient")
    if grant.get("role") != "editor":
        raise HTTPException(status_code=403, detail="Read-only access")
    return target
