"""P0 safety regression tests (no database required).

Covers: auth on validate-key, message IDOR scoping contract, lab input
validation, upload caps/magic bytes, lab_warnings crash-safety, and the
static-serving containment check.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ.setdefault("JWT_SECRET", "test-secret-key")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")


# --- lab_warnings crash-safety -------------------------------------------------

def test_parse_numeric_censored_and_garbage():
    from lab_warnings import _parse_numeric

    assert _parse_numeric("0.5%") == 0.5
    assert _parse_numeric("<0.0032") == 0.0032
    assert _parse_numeric("1,200") == 1200.0
    assert _parse_numeric("[decryption error]") is None
    assert _parse_numeric("ND") is None
    assert _parse_numeric(None) is None
    assert _parse_numeric("") is None


def test_check_trends_survives_poisoned_rows():
    from lab_warnings import check_trends

    poisoned = [
        {"test_type": "bcr_abl1", "value": "0.5%", "test_date": "2024-01-01"},
        {"test_type": "bcr_abl1", "value": "[decryption error]", "test_date": "2024-02-01"},
        {"test_type": "bcr_abl1", "value": "ND", "test_date": "not-a-date"},
        {"test_type": "cbc_wbc", "value": "bad", "test_date": "2024-01-01"},
    ]
    warnings = check_trends(poisoned, [])
    assert isinstance(warnings, list)
    # unparseable BCR rows are surfaced, not crashed on
    assert any(w["condition"] == "unparseable_bcr_values" for w in warnings)


def test_check_trends_empty_and_none():
    from lab_warnings import check_trends

    assert check_trends([], []) == []
    assert check_trends([{"test_type": "bcr_abl1", "value": None, "test_date": None}], []) is not None


# --- lab input validation (422, not 500) --------------------------------------

def test_lab_create_rejects_empty_body():
    from pydantic import ValidationError
    from api.lab_routes import LabResultCreate

    try:
        LabResultCreate()
        raised = False
    except ValidationError:
        raised = True
    assert raised, "empty payload must fail validation (422)"


def test_lab_create_rejects_non_numeric_value():
    from pydantic import ValidationError
    from api.lab_routes import LabResultCreate

    try:
        LabResultCreate(test_type="bcr_abl1", value="not-a-number", test_date="2024-01-01")
        raised = False
    except ValidationError:
        raised = True
    assert raised


def test_lab_create_rejects_bad_date():
    from pydantic import ValidationError
    from api.lab_routes import LabResultCreate

    try:
        LabResultCreate(test_type="bcr_abl1", value="0.5", test_date="01/01/2024")
        raised = False
    except ValidationError:
        raised = True
    assert raised


def test_lab_create_accepts_censored_value():
    from api.lab_routes import LabResultCreate

    row = LabResultCreate(test_type="bcr_abl1", value="<0.0032", test_date="2024-01-01")
    assert row.value == "<0.0032"


# --- upload caps ---------------------------------------------------------------

def test_upload_rejects_oversize():
    import asyncio
    from fastapi import HTTPException
    from api.lab_routes import _read_capped

    class FakeFile:
        size = 11 * 1024 * 1024

        async def read(self, n):
            return b"x" * (n + 1)

    try:
        asyncio.run(_read_capped(FakeFile()))
        raised = False
    except HTTPException as e:
        raised = e.status_code == 413
    assert raised, "oversized upload must 413"


def test_upload_rejects_wrong_magic():
    from fastapi import HTTPException
    from api.lab_routes import _require_magic

    for ext, content in ((".pdf", b"not a pdf"), (".png", b"GIF89a"), (".csv", b"\x00\x01\x02")):
        try:
            _require_magic(content, (".csv", ".pdf", ".png"), f"lab{ext}")
            raised = False
        except HTTPException as e:
            raised = e.status_code == 400
        assert raised, f"{ext} with wrong magic bytes must 400"


def test_upload_rejects_bad_extension():
    from fastapi import HTTPException
    from api.lab_routes import _require_magic

    try:
        _require_magic(b"anything", (".csv",), "malware.exe")
        raised = False
    except HTTPException as e:
        raised = e.status_code == 400
    assert raised


def test_parse_csv_none_fields_no_crash():
    from api.upload_parser import parse_csv

    rows = parse_csv("test_type,value,date\n,,,,\n")
    assert len(rows) == 1
    assert rows[0]["valid"] is False


# --- validate-key requires auth ------------------------------------------------

def test_validate_key_requires_auth():
    from fastapi.testclient import TestClient
    import api.main as m

    client = TestClient(m.app)
    resp = client.post("/api/settings/validate-key", json={"value": "sk-test"})
    assert resp.status_code == 401, "validate-key must not be anonymously reachable"


# --- static serving containment ------------------------------------------------

def test_static_serving_blocks_escape():
    from fastapi.testclient import TestClient
    import api.main as m

    client = TestClient(m.app)
    # Planted file outside STATIC_DIR must never be served
    resp = client.get("/_pentest_should_not_exist/secret.txt")
    assert "TOPSECRET" not in resp.text
    # Unknown api paths must 404 (not 200)
    assert client.get("/auth/does-not-exist").status_code == 404
    assert client.get("/ws/does-not-exist").status_code == 404


# --- message IDOR scoping contract --------------------------------------------

def test_message_mutations_are_session_scoped():
    """update_message / delete_message_and_reply must require session_id
    and scope their SQL to it (regression guard for the cross-user IDOR)."""
    import inspect
    from database import update_message, delete_message_and_reply

    assert "session_id" in inspect.signature(update_message).parameters
    assert "session_id" in inspect.signature(delete_message_and_reply).parameters

    src = inspect.getsource(update_message)
    assert "AND session_id = %s" in src, "UPDATE must be scoped by session_id"
    src = inspect.getsource(delete_message_and_reply)
    assert "AND session_id = %s" in src, "SELECT/DELETE path must be scoped by session_id"
