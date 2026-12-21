"""Report generation: lab overview grouping/status/CSV + PDF (no DB)."""
import csv
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LAB = [
    {"id": 1, "test_type": "bcr_abl1", "value": "0.05", "unit": "%", "test_date": "2026-01-01"},
    {"id": 2, "test_type": "cbc_wbc", "value": "10", "unit": "K/µL", "test_date": "2026-01-01"},
    {"id": 3, "test_type": "bcr_abl1", "value": "2.0", "unit": "%", "test_date": "2026-02-01"},
    {"id": 4, "test_type": "extra_test", "value": "1,5", "unit": "mg", "test_date": "2026-02-01"},
]


def test_column_types_core_then_extras_in_first_seen_order():
    from reporting import column_types

    cols = column_types(LAB)
    keys = [c["key"] for c in cols]
    assert keys[:8] == [
        "bcr_abl1", "cbc_wbc", "cbc_platelets", "cbc_hemoglobin",
        "blast_percentage", "cbc_rbc", "basophils", "eosinophils",
    ]
    assert keys[-1] == "extra_test"
    assert cols[-1]["label"] == "Extra Test"


def test_build_lab_overview_groups_by_date_newest_first():
    from reporting import build_lab_overview

    _cols, rows = build_lab_overview(LAB)
    assert [r[0] for r in rows] == ["2026-02-01", "2026-01-01"]
    assert rows[0][1]["bcr_abl1"]["value"] == "2.0"
    assert rows[0][1]["extra_test"]["value"] == "1,5"
    assert rows[1][1]["cbc_wbc"]["value"] == "10"
    assert "cbc_platelets" not in rows[0][1]


def test_status_thresholds_and_overall_worst_wins():
    from reporting import build_lab_overview, status_for_test

    assert status_for_test("bcr_abl1", "0.05") == "Good"
    assert status_for_test("bcr_abl1", "0.5") == "Watch"
    assert status_for_test("bcr_abl1", "2") == "Concern"
    assert status_for_test("cbc_wbc", "11") == "Good"
    assert status_for_test("cbc_wbc", "20") == "Concern"
    assert status_for_test("cbc_platelets", "400") == "Good"
    assert status_for_test("cbc_platelets", "90") == "Concern"
    assert status_for_test("cbc_rbc", "5") is None  # unrated type, mirrors UI
    assert status_for_test("bcr_abl1", "n/a") is None

    _cols, rows = build_lab_overview(LAB)
    assert rows[0][2] == "Concern"  # 2026-02-01: bcr 2.0
    assert rows[1][2] == "Good"     # 2026-01-01: bcr 0.05 + wbc 10


def test_lab_overview_csv_header_rows_and_quoting():
    from reporting import lab_overview_csv

    text = lab_overview_csv(LAB)
    parsed = list(csv.reader(io.StringIO(text)))
    header = parsed[0]
    assert header[0] == "Date"
    assert header[1] == "BCR-ABL1 (%)"
    assert header[-1] == "Status"
    feb, jan = parsed[1], parsed[2]
    assert feb[0] == "2026-02-01" and feb[-1] == "Concern"
    assert jan[-1] == "Good"
    # value containing a comma survives CSV quoting round-trip
    extra_idx = header.index("Extra Test")
    assert feb[extra_idx] == "1,5"
    # missing test -> blank cell (platelets absent on both dates)
    assert feb[header.index("Platelets (K/µL)")] == ""


def test_lab_overview_csv_empty():
    from reporting import lab_overview_csv

    parsed = list(csv.reader(io.StringIO(lab_overview_csv([]))))
    assert parsed == [["Date", "Status"]]


TREATMENTS = [
    {"id": 1, "drug_name": "Imatinib", "dosage_mg": 400,
     "start_date": "2025-01-15", "end_date": None, "reason_for_change": "First line"},
]
CHECKUPS = [
    {"id": 1, "checkup_date": "2026-01-05", "doctor_advice": "Continue current dose",
     "medications_bought": '[{"name": "Imatinib 400mg", "cost": "500"}]',
     "medication_cost": None},
]


def _pdf_text(pdf_bytes):
    from PyPDF2 import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def test_pdf_contains_sections_in_order_with_data():
    from datetime import date

    from reporting import build_report_pdf

    pdf = build_report_pdf("Jane Doe", date(2026, 12, 21), LAB, TREATMENTS, CHECKUPS)
    assert pdf[:4] == b"%PDF"
    text = _pdf_text(pdf)
    order = [text.index(s) for s in (
        "Lab results overview", "Treatment history", "Checkup records")]
    assert order == sorted(order), "sections must appear in spec order"
    assert "Jane Doe" in text
    assert "Imatinib" in text and "400 mg" in text
    assert "Continue current dose" in text
    assert "Imatinib 400mg" in text  # medication from JSON list rendered


def test_pdf_empty_sections_still_valid():
    from datetime import date

    from reporting import build_report_pdf

    pdf = build_report_pdf("Jane Doe", date(2026, 12, 21), [], [], [])
    assert pdf[:4] == b"%PDF"
    text = _pdf_text(pdf)
    assert "No lab results recorded yet" in text
    assert "No treatment history recorded yet" in text
    assert "No checkup records recorded yet" in text


def test_parse_medications_json_legacy_and_empty():
    from reporting import parse_medications

    assert parse_medications('[{"name": "A", "cost": "10"}]') == [{"name": "A", "cost": "10"}]
    assert parse_medications("Aspirin") == [{"name": "Aspirin", "cost": ""}]
    assert parse_medications(None) == []
    assert parse_medications("") == []


def test_report_endpoints_viewer_allowed_third_party_denied(monkeypatch):
    from fastapi.testclient import TestClient

    import api.access_guard as guard
    import api.report_routes as rr
    from api.main import app
    from auth import create_jwt_token, get_current_user_info

    patient_id = "patient-1"
    supporter_id = "supporter-1"
    token = create_jwt_token(supporter_id, "supporter@example.com")

    monkeypatch.setattr(guard, "touch_grant", lambda *a, **k: None)

    def fake_grant(pid, email, user_id=None):
        if pid == patient_id:
            return {"id": 7, "patient_id": pid, "role": "viewer", "status": "accepted"}
        return None

    monkeypatch.setattr(guard, "get_active_grant", fake_grant)
    monkeypatch.setattr(rr, "get_lab_results", lambda *a, **k: LAB)
    monkeypatch.setattr(rr, "get_treatments", lambda *a, **k: TREATMENTS)
    monkeypatch.setattr(rr, "get_checkup_records", lambda *a, **k: CHECKUPS)
    monkeypatch.setattr(rr, "get_user_by_id", lambda uid: {"name": "Jane Doe"})

    async def fake_info():
        return {"user_id": supporter_id, "email": "supporter@example.com"}

    app.dependency_overrides[get_current_user_info] = fake_info
    try:
        client = TestClient(app, raise_server_exceptions=False)
        headers = {"Authorization": f"Bearer {token}"}

        r = client.get(f"/api/reports/lab-results.csv?patient_id={patient_id}", headers=headers)
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/csv")
        assert "lab-results-" in r.headers.get("content-disposition", "")
        assert "BCR-ABL1" in r.text

        r = client.get(f"/api/reports/full.pdf?patient_id={patient_id}", headers=headers)
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("application/pdf")
        assert r.content[:4] == b"%PDF"

        # third party: no grant for this patient
        r = client.get("/api/reports/lab-results.csv?patient_id=someone-else", headers=headers)
        assert r.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user_info, None)
