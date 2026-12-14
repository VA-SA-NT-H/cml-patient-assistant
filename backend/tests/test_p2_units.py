"""P2-2 unit canonicalization tests (no database required for most).

Policy: convert KNOWN units to the canonical scale per test_type,
reject unknown units for known test_types, pass custom types through.
Prod audit (2026) found 0 lab rows, so no legacy conversion is needed.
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


def test_hemoglobin_g_per_l_converts_to_g_dl():
    from lab_values import canonicalize_lab_value

    assert canonicalize_lab_value("cbc_hemoglobin", "135", "g/L") == ("13.5", "g/dL")
    assert canonicalize_lab_value("cbc_hemoglobin", "13.5", "g/dL") == ("13.5", "g/dL")
    assert canonicalize_lab_value("cbc_hemoglobin", "<70", "g/L") == ("<7", "g/dL")


def test_counts_per_ul_convert_to_k_per_ul():
    from lab_values import canonicalize_lab_value

    assert canonicalize_lab_value("cbc_wbc", "6200", "/µL") == ("6.2", "K/µL")
    assert canonicalize_lab_value("cbc_platelets", "250000", "/µL") == ("250", "K/µL")
    # Same-scale aliases change label only, value untouched
    assert canonicalize_lab_value("cbc_wbc", "6.2", "x10^9/L") == ("6.2", "K/µL")
    assert canonicalize_lab_value("cbc_wbc", "6.2", "K/µL") == ("6.2", "K/µL")


def test_bcr_percent_is_alias_and_empty_unit():
    from lab_values import canonicalize_lab_value

    assert canonicalize_lab_value("bcr_abl1", "0.05", "%IS") == ("0.05", "%")
    assert canonicalize_lab_value("bcr_abl1", "<0.0032", "%") == ("<0.0032", "%")
    assert canonicalize_lab_value("bcr_abl1", "0.05", "") == ("0.05", "%")


def test_nd_passes_through_with_canonical_unit():
    from lab_values import canonicalize_lab_value

    assert canonicalize_lab_value("bcr_abl1", "ND", "%") == ("ND", "%")


def test_unknown_unit_rejected_for_known_types():
    import pytest
    from lab_values import canonicalize_lab_value

    with pytest.raises(ValueError):
        canonicalize_lab_value("cbc_hemoglobin", "8.0", "mmol/L")  # convention-dependent factor
    with pytest.raises(ValueError):
        canonicalize_lab_value("cbc_wbc", "6.2", "mg/dL")


def test_custom_test_type_passes_through():
    from lab_values import canonicalize_lab_value

    assert canonicalize_lab_value("custom_thing", "5", "furlong") == ("5", "furlong")


def test_lab_create_model_canonicalizes_and_rejects():
    from pydantic import ValidationError
    from api.lab_routes import LabResultCreate

    row = LabResultCreate(test_type="cbc_hemoglobin", value="135", unit="g/L", test_date="2024-01-01")
    assert (row.value, row.unit) == ("13.5", "g/dL")

    try:
        LabResultCreate(test_type="cbc_hemoglobin", value="8.0", unit="mmol/L", test_date="2024-01-01")
        raised = False
    except ValidationError:
        raised = True
    assert raised, "unknown unit must fail validation (422)"


def test_save_lab_result_stores_canonical(monkeypatch):
    import database
    from encryption import decrypt_value

    executed = []

    class FakeCursor:
        rowcount = 1

        def execute(self, q, p=None):
            executed.append((q, p))

        def fetchone(self):
            return (1,)

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(database, "get_db_connection", lambda: FakeConn())
    database.save_lab_result("cbc_hemoglobin", "135", "g/L", "2024-01-01", user_id="u1")
    params = executed[0][1]
    assert decrypt_value(params[1]) == "13.5"
    assert params[2] == "g/dL"


def test_upload_defaults_and_csv_censored():
    from api.upload_parser import _default_unit, parse_csv

    assert _default_unit("cbc_wbc") == "K/µL"
    assert _default_unit("cbc_platelets") == "K/µL"
    assert _default_unit("cbc_hemoglobin") == "g/dL"

    rows = parse_csv("test_type,value,unit,date,notes\nbcr_abl1,<0.0032,%,2024-01-01,\n")
    assert rows[0]["valid"] is True, rows[0]


def test_rbc_superscript_six_and_csv_aliases():
    from lab_values import canonicalize_lab_value
    from api.upload_parser import parse_csv

    assert canonicalize_lab_value("cbc_rbc", "3.24", "×10⁶/µL") == ("3.24", "M/µL")

    csv_text = (
        "test_type,value,unit,reference_range,test_date,notes\n"
        "HGB,10.4,g/dL,13.2–17.3,28-08-2025,\n"
        "Platelets,67 (Manual: 60),×10³/µL,150–450,16-06-2026,\n"
        "RBC,3.24,×10⁶/µL,4.3–5.7,28-08-2025,\n"
        "HCT,32,%,38–50,28-08-2025,\n"
        "AEC,–,×10³/µL,0.05–0.45,28-08-2025,\n"
        "HGB,,g/dL,13.2–17.3,09-02-2026,\n"
    )
    rows = parse_csv(csv_text)
    assert len(rows) == 6
    assert (rows[0]["test_type"], rows[0]["value"], rows[0]["unit"], rows[0]["test_date"], rows[0]["valid"]) == (
        "cbc_hemoglobin", "10.4", "g/dL", "2025-08-28", True
    )
    assert rows[0]["reference_range"] == "13.2–17.3"
    assert (rows[1]["test_type"], rows[1]["value"], rows[1]["unit"], rows[1]["notes"], rows[1]["valid"]) == (
        "cbc_platelets", "67", "K/µL", "Manual: 60", True
    )
    assert (rows[2]["test_type"], rows[2]["value"], rows[2]["unit"], rows[2]["valid"]) == (
        "cbc_rbc", "3.24", "M/µL", True
    )
    assert (rows[3]["test_type"], rows[3]["value"], rows[3]["valid"]) == ("HCT", "32", True)
    assert rows[4]["valid"] is False
    assert rows[5]["valid"] is False
