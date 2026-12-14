"""P3 batch: request-size limits (422, not unbounded storage) and
disclaimer coverage on every user-facing frontend surface (source contract)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ.setdefault("JWT_SECRET", "test-secret-key-for-p3-tests-0123456789")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _expect_validation_error(fn):
    from pydantic import ValidationError

    try:
        fn()
        raised = False
    except ValidationError:
        raised = True
    assert raised


def test_bulk_create_caps_result_count():
    from api.lab_routes import BulkCreate

    rows = [{"test_type": "bcr_abl1", "value": "0.5", "unit": "%", "test_date": "2024-01-01"}] * 1001
    _expect_validation_error(lambda: BulkCreate(results=rows))
    ok = BulkCreate(results=rows[:1000])
    assert len(ok.results) == 1000


def test_lab_string_limits():
    from api.lab_routes import LabResultCreate

    base = {"test_type": "bcr_abl1", "value": "0.5", "unit": "%", "test_date": "2024-01-01"}
    _expect_validation_error(lambda: LabResultCreate(**{**base, "notes": "x" * 5001}))
    _expect_validation_error(lambda: LabResultCreate(**{**base, "value": "1" * 60}))
    _expect_validation_error(lambda: LabResultCreate(**{**base, "unit": "%" * 31}))
    assert LabResultCreate(**{**base, "notes": "x" * 5000}).notes == "x" * 5000


def test_checkup_and_settings_limits():
    from api.lab_routes import CheckupRecordCreate, SettingsSave

    _expect_validation_error(
        lambda: CheckupRecordCreate(checkup_date="2024-01-01", doctor_advice="x" * 5001)
    )
    _expect_validation_error(lambda: SettingsSave(key="k" * 101, value="v"))
    _expect_validation_error(lambda: SettingsSave(key="theme", value="v" * 10001))


def test_disclaimer_present_on_all_surfaces():
    for rel in (
        "frontend/src/pages/Settings.tsx",
        "frontend/src/pages/Sharing.tsx",
        "frontend/src/pages/LoginPage.tsx",
        "frontend/src/pages/Dashboard.tsx",
        "frontend/src/components/WaitingForInvite.tsx",
        "frontend/src/components/ApiKeySetup.tsx",
        "frontend/src/components/ChatInput.tsx",
    ):
        src = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        assert "MedicalDisclaimer" in src, f"missing disclaimer in {rel}"


def test_waiting_for_invite_shows_actual_role():
    src = open(os.path.join(ROOT, "frontend/src/components/WaitingForInvite.tsx"), encoding="utf-8").read()
    assert "role" in src
    assert "editor" in src
