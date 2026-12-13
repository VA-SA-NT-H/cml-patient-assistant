import sys, os, uuid, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient
from api.main import app
from auth import create_jwt_token
from database import create_user, save_lab_result, get_user_by_id

client = TestClient(app)
def H(tok): return {"Authorization": f"Bearer {tok}"}
def _mk(prefix):
    uid = f"{prefix}-{uuid.uuid4().hex[:10]}"; email = f"{uid}@example.com"
    create_user(uid, email, name=prefix); return uid, email

def test_full_invite_flow_and_scoping():
    pid, pemail = _mk("pat"); cid, cemail = _mk("car")
    pt, ct = create_jwt_token(pid, pemail), create_jwt_token(cid, cemail)

    # invite (lowercased input)
    r = client.post("/api/access/invites", json={"email": cemail.upper()}, headers=H(pt))
    assert r.status_code == 200
    gid = r.json()["id"]
    # duplicate -> 409
    assert client.post("/api/access/invites", json={"email": cemail}, headers=H(pt)).status_code == 409
    # self-invite -> 400
    assert client.post("/api/access/invites", json={"email": pemail}, headers=H(pt)).status_code == 400
    # wrong user cannot delete
    assert client.delete(f"/api/access/invites/{gid}", headers=H(ct)).status_code == 403

    # caregiver sees incoming
    inc = client.get("/api/access/incoming", headers=H(ct)).json()
    mine = [i for i in inc if i["id"] == gid]
    assert mine and mine[0]["patient_name"] == "pat"
    # accept
    assert client.post(f"/api/access/incoming/{gid}/accept", headers=H(ct)).status_code == 200
    assert get_user_by_id(cid)["role"] == "support"
    # patients list for caregiver
    pats = client.get("/api/access/patients", headers=H(ct)).json()
    assert pats[0]["patient_id"] == pid

    # data scoping: caregiver reads patient's data (this also records last_viewed_at)
    save_lab_result(test_type="bcr_abl1", value="0.05", unit="%", test_date="2026-05-01", user_id=pid)
    dash = client.get(f"/api/dashboard/full?patient_id={pid}", headers=H(ct))
    assert dash.status_code == 200
    assert dash.json()["total_results"] >= 1
    # patient's activity view shows the caregiver's last view
    act = client.get("/api/access/activity", headers=H(pt)).json()
    assert any(a["patient_id"] == pid and a["last_viewed_at"] for a in act)
    # caregiver cannot read a third party
    other, oemail = _mk("oth")
    assert client.get(f"/api/dashboard/full?patient_id={other}", headers=H(ct)).status_code == 403
    # caregiver mutations 403 (read-only role)
    assert client.post("/api/lab-results", json={"test_type": "x", "value": "1", "unit": "mg",
                       "test_date": "2026-01-01"}, headers=H(ct)).status_code == 403
    # caregiver can set their OWN key (own settings row)
    assert client.post("/api/settings", json={"key": "gemini_api_key", "value": "k"},
                       headers=H(ct)).status_code in (200, 201)
    # caregiver reset 403
    assert client.delete("/api/reset", headers=H(ct)).status_code == 403
    # patient still mutates own data fine
    assert client.post("/api/lab-results", json={"test_type": "x", "value": "2", "unit": "mg",
                       "test_date": "2026-01-02"}, headers=H(pt)).status_code == 200

def test_decline_and_revoke_flow():
    pid, pemail = _mk("pat"); cid, cemail = _mk("car")
    pt, ct = create_jwt_token(pid, pemail), create_jwt_token(cid, cemail)
    gid = client.post("/api/access/invites", json={"email": cemail}, headers=H(pt)).json()["id"]
    assert client.post(f"/api/access/incoming/{gid}/decline", headers=H(ct)).status_code == 200
    assert client.get("/api/access/patients", headers=H(ct)).json() == []
    # patient withdraws after re-invite
    gid2 = client.post("/api/access/invites", json={"email": cemail}, headers=H(pt)).json()["id"]
    assert client.delete(f"/api/access/invites/{gid2}", headers=H(pt)).status_code == 200
    assert client.get("/api/access/patients", headers=H(ct)).json() == []

def test_viewer_editor_role_flow():
    pid, pemail = _mk("pat"); cid, cemail = _mk("car")
    pt, ct = create_jwt_token(pid, pemail), create_jwt_token(cid, cemail)

    # invalid role -> 422
    assert client.post("/api/access/invites", json={"email": cemail, "role": "admin"},
                       headers=H(pt)).status_code == 422
    # invite as editor
    r = client.post("/api/access/invites", json={"email": cemail, "role": "editor"}, headers=H(pt))
    assert r.status_code == 200 and r.json()["role"] == "editor"
    gid = r.json()["id"]
    # incoming invite carries the role
    inc = [i for i in client.get("/api/access/incoming", headers=H(ct)).json() if i["id"] == gid]
    assert inc and inc[0]["role"] == "editor"
    assert client.post(f"/api/access/incoming/{gid}/accept", headers=H(ct)).status_code == 200

    # patients list reflects the role
    pats = client.get("/api/access/patients", headers=H(ct)).json()
    assert pats and pats[0]["role"] == "editor"

    # editor may create a record for the patient (owned by the patient)
    r = client.post(f"/api/lab-results?patient_id={pid}",
                    json={"test_type": "x", "value": "1", "unit": "mg", "test_date": "2026-01-01"},
                    headers=H(ct))
    assert r.status_code == 200
    rid = r.json()["id"]
    # editor may update and delete it
    assert client.put(f"/api/lab-results/{rid}?patient_id={pid}", json={"value": "2"},
                      headers=H(ct)).status_code == 200
    # editor still cannot touch a third party
    other, oemail = _mk("oth")
    assert client.post(f"/api/lab-results?patient_id={other}",
                       json={"test_type": "x", "value": "1", "unit": "mg", "test_date": "2026-01-01"},
                       headers=H(ct)).status_code == 403

    # patient downgrades the grant to viewer
    r = client.patch(f"/api/access/invites/{gid}", json={"role": "viewer"}, headers=H(pt))
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    # a third party cannot change someone's grant role
    other_tok = create_jwt_token(other, oemail)
    assert client.patch(f"/api/access/invites/{gid}", json={"role": "editor"},
                        headers=H(other_tok)).status_code == 403

    # viewer can read but not write
    assert client.get(f"/api/lab-results?patient_id={pid}", headers=H(ct)).status_code == 200
    assert client.post(f"/api/lab-results?patient_id={pid}",
                       json={"test_type": "x", "value": "3", "unit": "mg", "test_date": "2026-01-03"},
                       headers=H(ct)).status_code == 403
    assert client.put(f"/api/lab-results/{rid}?patient_id={pid}", json={"value": "4"},
                      headers=H(ct)).status_code == 403
    assert client.delete(f"/api/lab-results/{rid}?patient_id={pid}",
                         headers=H(ct)).status_code == 403
    # viewer can never reset the patient's dashboard
    assert client.delete(f"/api/reset?patient_id={pid}", headers=H(ct)).status_code == 403

    # owner still manages everything
    assert client.delete(f"/api/lab-results/{rid}?patient_id={pid}",
                         headers=H(pt)).status_code == 200
    assert client.delete(f"/api/access/invites/{gid}", headers=H(pt)).status_code == 200
    # role update on a revoked grant -> 409
    assert client.patch(f"/api/access/invites/{gid}", json={"role": "editor"},
                        headers=H(pt)).status_code == 409
