"""Report generation helpers shared by the PDF report and the lab CSV export.

The lab-overview grouping, column order and Good/Watch/Concern status rules
mirror `frontend/src/components/LabSummaryTable.tsx` so exports match the
on-screen table exactly.
"""
import csv
import io

CORE_TYPES = [
    {"key": "bcr_abl1", "label": "BCR-ABL1", "unit": "%"},
    {"key": "cbc_wbc", "label": "WBC", "unit": "K/µL"},
    {"key": "cbc_platelets", "label": "Platelets", "unit": "K/µL"},
    {"key": "cbc_hemoglobin", "label": "Hemoglobin", "unit": "g/dL"},
    {"key": "blast_percentage", "label": "Blast %", "unit": "%"},
    {"key": "cbc_rbc", "label": "RBC", "unit": "M/µL"},
    {"key": "basophils", "label": "Basophils", "unit": "%"},
    {"key": "eosinophils", "label": "Eosinophils", "unit": "%"},
]

_STATUS_ORDER = {"Good": 0, "Watch": 1, "Concern": 2}


def column_types(lab_results):
    """Core columns first, then any extra test types in first-seen order."""
    seen = []
    for r in lab_results:
        if r["test_type"] not in seen:
            seen.append(r["test_type"])
    core_keys = {c["key"] for c in CORE_TYPES}
    extras = [
        {
            "key": t,
            "label": " ".join(w.capitalize() for w in t.replace("_", " ").split()),
            "unit": "",
        }
        for t in seen
        if t not in core_keys
    ]
    return list(CORE_TYPES) + extras


def status_for_test(test_type: str, value: str):
    """Per-test Good/Watch/Concern, mirroring LabSummaryTable.getStatusForTest."""
    try:
        val = float(str(value).replace("%", "").strip())
    except (TypeError, ValueError):
        return None

    if test_type == "bcr_abl1":
        if val <= 0.1:
            return "Good"
        if val <= 1:
            return "Watch"
        return "Concern"
    if test_type == "cbc_wbc":
        if 4.5 <= val <= 11.0:
            return "Good"
        if 3.0 <= val <= 15.0:
            return "Watch"
        return "Concern"
    if test_type == "cbc_platelets":
        if 150 <= val <= 400:
            return "Good"
        if 100 <= val <= 500:
            return "Watch"
        return "Concern"
    if test_type == "cbc_hemoglobin":
        if 12.0 <= val <= 17.0:
            return "Good"
        if 10.0 <= val <= 19.0:
            return "Watch"
        return "Concern"
    return None


def overall_status(results: dict):
    """Worst status across a date's results (mirror getOverallStatus)."""
    worst = None
    for test_type, r in results.items():
        status = status_for_test(test_type, r["value"])
        if status is None:
            continue
        if worst is None or _STATUS_ORDER[status] > _STATUS_ORDER[worst]:
            worst = status
    return worst


def build_lab_overview(lab_results):
    """Group results by test_date. Returns (columns, rows) with rows newest
    first; each row is (date, {test_type: {"value", "unit"}}, status|None)."""
    columns = column_types(lab_results)
    date_map = {}
    for r in lab_results:
        date_map.setdefault(r["test_date"], {})[r["test_type"]] = {
            "value": r["value"],
            "unit": r.get("unit", ""),
        }
    rows = [
        (date, results, overall_status(results))
        for date, results in sorted(date_map.items(), reverse=True)
    ]
    return columns, rows


def lab_overview_csv(lab_results) -> str:
    """CSV mirror of the on-screen Lab results overview table."""
    columns, rows = build_lab_overview(lab_results)
    if not lab_results:
        return "Date,Status\r\n"
    output = io.StringIO()
    writer = csv.writer(output)
    header = ["Date"] + [
        f'{c["label"]} ({c["unit"]})' if c["unit"] else c["label"] for c in columns
    ] + ["Status"]
    writer.writerow(header)
    for date, results, status in rows:
        row = [date]
        for c in columns:
            r = results.get(c["key"])
            row.append(r["value"] if r else "")
        row.append(status or "")
        writer.writerow(row)
    return output.getvalue()


DISCLAIMER = (
    "This tool provides informational support only and does not replace professional "
    "medical advice. Always consult your healthcare provider before making changes "
    "to your treatment."
)


def parse_medications(raw):
    """Parse checkup medications_bought (JSON list, or legacy plain text).

    Mirrors `parseMedications` in frontend CheckupRecords.tsx.
    """
    import json

    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return [{"name": raw, "cost": ""}]
    if isinstance(parsed, list):
        out = []
        for m in parsed:
            if isinstance(m, dict):
                out.append({"name": str(m.get("name", "")), "cost": str(m.get("cost", "") or "")})
            elif m:
                out.append({"name": str(m), "cost": ""})
        return out
    return [{"name": str(raw), "cost": ""}]


def _fmt_date(value) -> str:
    from datetime import datetime

    if not value:
        return "—"
    text = str(value)
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return text


def build_report_pdf(patient_name, generated_on, lab_results, treatments, checkup_records) -> bytes:
    """Build the full patient report PDF (landscape A4).

    Sections in order: Lab results overview, Treatment history,
    Checkup records. Raises ImportError if reportlab is unavailable.
    """
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    buffer = io.BytesIO()
    page_size = landscape(A4)
    styles = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=styles["BodyText"], fontSize=8, leading=10.5)
    cell = ParagraphStyle("cell", parent=styles["BodyText"], fontSize=8, leading=10)
    header_cell = ParagraphStyle(
        "header_cell", parent=cell, fontName="Helvetica-Bold", textColor=colors.whitesmoke
    )

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.grey)
        canvas.drawString(15 * mm, 12 * mm, DISCLAIMER)
        canvas.drawRightString(
            page_size[0] - 15 * mm, 12 * mm, f"Page {canvas.getPageNumber()}"
        )
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=14 * mm,
        bottomMargin=16 * mm,
        title="CML Patient Report",
        author="CML Patient Assistant",
    )

    def styled_table(data, widths=None):
        table = Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4A5568")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E0")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7FAFC")]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    story = [
        Paragraph("CML Patient Report", styles["Title"]),
        Paragraph(f"Patient: {escape(str(patient_name or 'Patient'))}", styles["BodyText"]),
        Paragraph(f"Generated: {_fmt_date(generated_on.isoformat())}", small),
        Spacer(1, 5 * mm),
    ]

    # 1) Lab results overview
    story.append(Paragraph("Lab results overview", styles["Heading2"]))
    columns, rows = build_lab_overview(lab_results)
    if rows:
        header = [Paragraph("Date", header_cell)] + [
            Paragraph(
                escape(f'{c["label"]} ({c["unit"]})' if c["unit"] else c["label"]),
                header_cell,
            )
            for c in columns
        ] + [Paragraph("Status", header_cell)]
        data = [header]
        for date_value, results, status in rows:
            cells = [_fmt_date(date_value)]
            for c in columns:
                r = results.get(c["key"])
                if r:
                    cells.append(f'{r["value"]} {r["unit"]}'.strip())
                else:
                    cells.append("—")
            cells.append(status or "—")
            data.append(cells)
        story.append(styled_table(data))
    else:
        story.append(Paragraph("No lab results recorded yet.", small))
    story.append(Spacer(1, 6 * mm))

    # 2) Treatment history
    story.append(Paragraph("Treatment history", styles["Heading2"]))
    if treatments:
        data = [
            [
                Paragraph(h, header_cell)
                for h in ("Drug", "Dosage", "Start", "End", "Reason for change")
            ]
        ]
        for t in treatments:
            data.append(
                [
                    str(t.get("drug_name", "")),
                    f'{t.get("dosage_mg", "")} mg'.strip(),
                    _fmt_date(t.get("start_date")),
                    _fmt_date(t.get("end_date")) if t.get("end_date") else "present",
                    Paragraph(escape(str(t.get("reason_for_change") or "")), cell),
                ]
            )
        story.append(styled_table(data))
    else:
        story.append(Paragraph("No treatment history recorded yet.", small))
    story.append(Spacer(1, 6 * mm))

    # 3) Checkup records
    story.append(Paragraph("Checkup records", styles["Heading2"]))
    if checkup_records:
        data = [
            [
                Paragraph(h, header_cell)
                for h in ("Date", "Doctor's advice", "Medications bought")
            ]
        ]
        for rec in checkup_records:
            meds = parse_medications(rec.get("medications_bought"))
            meds_text = "<br/>".join(
                escape(m["name"] + (f' — {m["cost"]}' if m.get("cost") else ""))
                for m in meds
            )
            data.append(
                [
                    _fmt_date(rec.get("checkup_date")),
                    Paragraph(escape(str(rec.get("doctor_advice") or "")), cell),
                    Paragraph(meds_text, cell),
                ]
            )
        story.append(styled_table(data))
    else:
        story.append(Paragraph("No checkup records recorded yet.", small))

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
