import pytest, sys, os, uuid
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from database import (
    create_user, create_invite, get_invites, delete_invite, get_incoming_invites,
    accept_invite, decline_invite, get_active_grants_for_caregiver,
    get_active_grant, recompute_user_role, get_user_by_id, save_lab_result,
    get_session_owner, update_invite_role, get_grant,
)

def _mk(prefix):
    uid = f"{prefix}-{uuid.uuid4().hex[:10]}"
    email = f"{uid}@example.com"
    create_user(uid, email, name=prefix)
    return uid, email

def test_invite_lifecycle():
    pid, pemail = _mk("pat")
    cid, cemail = _mk("car")
    invite = create_invite(pid, cemail)
    assert invite["status"] == "pending"
    with pytest.raises(ValueError):
        create_invite(pid, cemail)  # duplicate pending
    rows = get_incoming_invites(cemail)
    assert any(r["id"] == invite["id"] for r in rows)
    accepted = accept_invite(invite["id"], cemail)
    assert accepted["status"] == "accepted"
    assert get_user_by_id(cid)["role"] == "support"
    grants = get_active_grants_for_caregiver(cemail)
    assert grants and grants[0]["patient_id"] == pid
    assert get_active_grant(pid, cemail) is not None
    assert delete_invite(invite["id"], pid) is True
    assert get_active_grants_for_caregiver(cemail) == []

def test_decline_deletes_row():
    pid, _ = _mk("pat")
    cid, cemail = _mk("car")
    invite = create_invite(pid, cemail)
    assert decline_invite(invite["id"], cemail) is True
    assert get_incoming_invites(cemail) == []
    # re-invite starts fresh
    assert create_invite(pid, cemail)["status"] == "pending"

def test_self_invite_rejected():
    pid, pemail = _mk("pat")
    with pytest.raises(ValueError):
        create_invite(pid, pemail)

def test_invite_role_defaults_and_updates():
    pid, _ = _mk("pat")
    _, cemail = _mk("car")
    # default role is viewer
    invite = create_invite(pid, cemail)
    assert invite["role"] == "viewer"
    with pytest.raises(ValueError):
        create_invite(pid, cemail, role="admin")  # invalid role rejected
    # incoming invites expose the role
    assert any(r["id"] == invite["id"] and r["role"] == "viewer"
               for r in get_incoming_invites(cemail))
    # owner flips viewer <-> editor while pending
    assert update_invite_role(invite["id"], pid, "editor")["role"] == "editor"
    assert get_grant(invite["id"])["role"] == "editor"
    with pytest.raises(ValueError):
        update_invite_role(invite["id"], pid, "nurse")
    # scoped to the owning patient
    other_pid, _ = _mk("pat")
    assert update_invite_role(invite["id"], other_pid, "editor") is None
    # accepted grants update too
    accept_invite(invite["id"], cemail)
    assert update_invite_role(invite["id"], pid, "viewer")["role"] == "viewer"
    assert get_active_grant(pid, cemail)["role"] == "viewer"
    # revoked grants cannot change role
    delete_invite(invite["id"], pid)
    assert update_invite_role(invite["id"], pid, "editor") is None

def test_role_become_both_with_own_data():
    cid, cemail = _mk("car")
    save_lab_result(test_type="bcr_abl1", value="0.1", unit="%",
                    test_date="2026-01-01", user_id=cid)
    pid, _ = _mk("pat")
    invite = create_invite(pid, cemail)
    accept_invite(invite["id"], cemail)
    assert get_user_by_id(cid)["role"] == "both"
    # revoke last grant -> back to patient
    delete_invite(invite["id"], pid)
    assert get_user_by_id(cid)["role"] == "patient"

def test_touch_grant_and_session_owner():
    pid, _ = _mk("pat")
    cid, cemail = _mk("car")
    invite = create_invite(pid, cemail)
    accept_invite(invite["id"], cemail)
    from database import touch_grant, get_grant, create_new_session
    touch_grant(invite["id"], "last_viewed_at")
    assert get_grant(invite["id"])["last_viewed_at"] is not None
    sid = f"s-{uuid.uuid4().hex[:10]}"
    create_new_session(sid, "t", pid)
    assert get_session_owner(sid) == pid
    assert get_session_owner("missing") is None

def test_current_user_info_returns_email():
    from fastapi.testclient import TestClient
    from api.main import app
    from auth import create_jwt_token
    uid, email = _mk("tok")
    token = create_jwt_token(uid, email, "T")
    client = TestClient(app)
    r = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == email
    assert body["role"] == "patient"   # new field from Step 3
    assert body["intent"] == "patient" # login intent (default)

def test_login_intent_support_stays_readonly():
    uid = f"sup-{uuid.uuid4().hex[:10]}"
    email = f"{uid}@example.com"
    create_user(uid, email, name="sup", login_intent="support")
    assert get_user_by_id(uid)["login_intent"] == "support"
    # no grants yet -> recompute must still mark the account read-only
    assert recompute_user_role(uid) == "support"
    assert get_user_by_id(uid)["role"] == "support"
    # accepting an invite never upgrades a support-intent account
    pid, _ = _mk("pat")
    invite = create_invite(pid, email)
    accept_invite(invite["id"], email)
    assert get_user_by_id(uid)["role"] == "support"
    # re-login as patient flips the stored intent back
    create_user(uid, email, login_intent="patient")
    assert get_user_by_id(uid)["login_intent"] == "patient"
    # from here the old derivation applies again (grant, no own labs)
    assert recompute_user_role(uid) == "support"
    delete_invite(invite["id"], pid)
    assert recompute_user_role(uid) == "patient"

def test_invalid_login_intent_rejected():
    uid = f"bad-{uuid.uuid4().hex[:10]}"
    with pytest.raises(ValueError):
        create_user(uid, f"{uid}@example.com", login_intent="admin")
    create_user(uid, f"{uid}@example.com")
    assert get_user_by_id(uid)["login_intent"] == "patient"
