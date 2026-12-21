from datetime import date
import os
import sys

from fastapi import APIRouter, Depends
from fastapi.responses import Response

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from api.access_guard import require_patient_access
from database import get_checkup_records, get_lab_results, get_treatments, get_user_by_id
from reporting import build_report_pdf, lab_overview_csv

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _attachment(filename: str) -> dict:
    return {"Content-Disposition": f'attachment; filename="{filename}"'}


@router.get("/lab-results.csv")
async def download_lab_results_csv(patient_id: str = Depends(require_patient_access)):
    """CSV mirror of the Lab results overview for the effective patient.

    Read access is enough (viewer-supporters included): the download button
    is intentionally not disabled in read-only mode.
    """
    lab_results = get_lab_results(None, patient_id)
    today = date.today().isoformat()
    return Response(
        content=lab_overview_csv(lab_results),
        media_type="text/csv",
        headers=_attachment(f"lab-results-{today}.csv"),
    )


@router.get("/full.pdf")
async def download_full_report(patient_id: str = Depends(require_patient_access)):
    """Patient report PDF: lab overview, treatment history, checkup records."""
    lab_results = get_lab_results(None, patient_id)
    treatments = get_treatments(patient_id)
    checkup_records = get_checkup_records(patient_id)
    user = get_user_by_id(patient_id) or {}
    today = date.today()
    pdf_bytes = build_report_pdf(
        user.get("name") or "Patient",
        today,
        lab_results,
        treatments,
        checkup_records,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers=_attachment(f"cml-report-{today.isoformat()}.pdf"),
    )
