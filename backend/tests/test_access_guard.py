import sys, os, uuid, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from database import create_user, create_invite, accept_invite
from api.access_guard import resolve_effective_patient
from fastapi import HTTPException

def _mk(prefix):
    uid = f"{prefix}-{uuid.uuid4().hex[:10]}"; email = f"{uid}@example.com"
    create_user(uid, email, name=prefix); return uid, email

def test_resolver_rules():
    pid, _ = _mk("pat"); cid, cemail = _mk("car")
    # no grants -> self
    assert resolve_effective_patient(cid, cemail, None) == cid
    invite = create_invite(pid, cemail); accept_invite(invite["id"], cemail)
    # single active grant -> that patient
    assert resolve_effective_patient(cid, cemail, None) == pid
    # explicit self allowed (owner/dual-role)
    assert resolve_effective_patient(pid, _mk("pat")[1], None) == pid
    # explicit granted patient allowed
    assert resolve_effective_patient(cid, cemail, pid) == pid
    # explicit non-granted third party -> 403
    other, oemail = _mk("oth")
    with pytest.raises(HTTPException) as e:
        resolve_effective_patient(cid, cemail, other)
    assert e.value.status_code == 403
    # revoke -> back to self
    from database import delete_invite
    delete_invite(invite["id"], pid)
    assert resolve_effective_patient(cid, cemail, None) == cid
