import csv
import io
import os
import re
import logging
from datetime import datetime
from PyPDF2 import PdfReader

from lab_values import canonicalize_lab_value, normalize_test_type, parse_lab_numeric

logger = logging.getLogger(__name__)

_DATE_RE = re.compile(r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})")
_DATE_FORMATS = ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y", "%m-%d-%y",
                 "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y")


def _parse_report_date(raw: str) -> str:
    """Parse a report date (US formats first; EU only when US fails, e.g. day>12)."""
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def _date_before_match(text: str, pos: int) -> str:
    """Date of the report section containing `pos`: last date at/before pos,
    else the first date in the document, else ""."""
    prior = list(_DATE_RE.finditer(text[:pos])) if pos else []
    if prior:
        return _parse_report_date(prior[-1].group(1))
    m = _DATE_RE.search(text)
    return _parse_report_date(m.group(1)) if m else ""


_CSV_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m-%d-%Y", "%m/%d/%Y")
_VALUE_NOTE_RE = re.compile(r"^(<?\d+(?:\.\d+)?)\s*\(([^)]+)\)$")


def _parse_csv_date(raw: str) -> str:
    """Parse ISO or DD-MM-YYYY / MM-DD-YYYY CSV dates into YYYY-MM-DD."""
    s = (raw or "").strip()
    for fmt in _CSV_DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def parse_csv(file_content: str, max_rows: int = 1000) -> list[dict]:
    """Parse a CSV file and return preview rows with validation."""
    results = []
    reader = csv.DictReader(io.StringIO(file_content))

    for i, row in enumerate(reader):
        if i >= max_rows:
            results.append({
                "test_type": "other", "value": "", "unit": "", "reference_range": None,
                "test_date": "", "notes": f"CSV truncated: only the first {max_rows} rows were processed",
                "valid": False, "error": f"Too many rows (limit {max_rows})",
            })
            break
        test_type = normalize_test_type(row.get("test_type") or "")
        value = (row.get("value") or "").strip()
        unit = (row.get("unit") or "").strip()
        reference_range = (row.get("reference_range") or "").strip() or None
        raw_date = (row.get("test_date") or row.get("date") or "").strip()
        test_date = _parse_csv_date(raw_date)
        notes = (row.get("notes") or "").strip()

        # Split inline parenthetical annotations like "67 (Manual: 60)" into notes
        m = _VALUE_NOTE_RE.match(value)
        if m:
            value = m.group(1)
            extra_note = m.group(2).strip()
            notes = f"{notes}; {extra_note}" if notes else extra_note

        valid = True
        error = None

        if not test_type:
            valid = False
            error = "Missing test_type"
        elif not value or value in ("-", "–", "—"):
            valid = False
            error = "No numeric value (skipped)"
        elif not _is_numeric(value):
            valid = False
            error = f"Value is not numeric: '{value}'"
        elif not test_date:
            valid = False
            error = f"Invalid date format: '{raw_date}' (use YYYY-MM-DD or DD-MM-YYYY)"

        if valid:
            try:
                value, unit = canonicalize_lab_value(test_type, value, unit)
            except ValueError as e:
                valid = False
                error = str(e)

        results.append({
            "test_type": test_type,
            "value": value,
            "unit": unit,
            "reference_range": reference_range,
            "test_date": test_date,
            "notes": notes,
            "valid": valid,
            "error": error,
        })

    return results


def parse_pdf(file_content: bytes) -> list[dict]:
    """Parse a PDF lab report and extract values via pattern matching."""
    results = []
    if not file_content:
        results.append({
            "test_type": "other", "value": "", "unit": "", "test_date": "",
            "notes": "Empty PDF file", "valid": False, "error": "Empty PDF file",
        })
        return results

    try:
        reader = PdfReader(io.BytesIO(file_content))
    except Exception:
        results.append({
            "test_type": "other", "value": "", "unit": "", "test_date": "",
            "notes": "Could not read PDF file", "valid": False, "error": "Invalid PDF file",
        })
        return results

    pages = reader.pages[:50]  # cap pages to avoid decompression/parse DoS
    text = "\n".join(page.extract_text() or "" for page in pages)
    text = text[:200_000]  # cap extracted text length

    patterns = {
        "bcr_abl1": r"BCR[-\s]*ABL1?\s*[:\s]*(<?\d+\.?\d*)\s*(%IS|%)?",
        "cbc_wbc": r"WBC\s*[:\s]*(<?\d+\.?\d*)\s*(x10\^?9/L|K/µL|K/uL|/µL|/mm3)?",
        "cbc_platelets": r"Plate(?:lets|s)?\s*[:\s]*(<?\d+\.?\d*)\s*(x10\^?9/L|K/µL|K/uL|/µL|/mm3)?",
        "cbc_hemoglobin": r"(?:Hgb|Hemoglobin|Hb)\s*[:\s]*(<?\d+\.?\d*)\s*(g/L|g/dL)?",
    }

    # Doc-level fallback date (per-match dates are resolved inside the loop)
    test_date = _date_before_match(text, 0)

    for test_type, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                value, unit = canonicalize_lab_value(
                    test_type, match.group(1), match.group(2) or _default_unit(test_type)
                )
            except ValueError:
                value, unit = match.group(1), _default_unit(test_type)
            row_date = _date_before_match(text, match.start())
            results.append({
                "test_type": test_type,
                "value": value,
                "unit": unit,
                "test_date": row_date,
                "notes": "",
                "valid": bool(row_date),
                "error": None if row_date else "No result date found — set the date manually before importing",
            })

    if not results:
        results.append({
            "test_type": "other",
            "value": "",
            "unit": "",
            "test_date": test_date,
            "notes": "Could not parse PDF — please enter values manually",
            "valid": False,
            "error": "No recognized lab values found in PDF",
        })

    return results


def parse_image(file_content: bytes, api_key: str = None) -> list[dict]:
    """Parse a lab report image, OCR via Gemini.

    ``api_key`` is the requesting user's own uploaded key (BYOK, same key as
    chat); falls back to the server env key when not supplied.
    """
    """Parse a lab report image and extract values via OCR."""
    results = []
    if not file_content:
        results.append({
            "test_type": "other", "value": "", "unit": "", "test_date": "",
            "notes": "Empty image file", "valid": False, "error": "Empty image file",
        })
        return results

    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 50_000_000  # ~50 MP decompression-bomb cap
        image = Image.open(io.BytesIO(file_content))
        # Ensure image is valid
        image.verify()
        # Re-open after verify as verify closes/invalidates the image object
        image = Image.open(io.BytesIO(file_content))
    except Exception:
        results.append({
            "test_type": "other", "value": "", "unit": "", "test_date": "",
            "notes": "Could not read image file", "valid": False, "error": "Invalid image file",
        })
        return results

    text = ""
    # Use Gemini Vision for OCR (user's uploaded key first, env as fallback)
    api_key = api_key or os.environ.get("GEMINI_API_KEY")
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            prompt = (
                "Extract all text from this medical lab report image verbatim. "
                "Include all test names (e.g. BCR-ABL1, WBC, Platelets, Hemoglobin), "
                "numerical values, units, and dates."
            )
            # Determine mime type
            img_format = (image.format or "PNG").lower()
            mime_type = f"image/{img_format}" if img_format in ["png", "jpeg", "jpg", "webp"] else "image/png"
            
            response = client.models.generate_content(
                model=os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"),
                contents=[
                    types.Part.from_bytes(data=file_content, mime_type=mime_type),
                    prompt
                ]
            )
            if response and response.text:
                text = response.text
        except Exception as e:
            logger.warning(f"Gemini OCR extraction failed, falling back: {e}")
            text = ""

    patterns = {
        "bcr_abl1": r"BCR[-\s]*ABL1?\s*[:\s]*(<?\d+\.?\d*)\s*(%IS|%)?",
        "cbc_wbc": r"WBC\s*[:\s]*(<?\d+\.?\d*)\s*(x10\^?9/L|K/µL|K/uL|/µL|/mm3)?",
        "cbc_platelets": r"Plate(?:lets|s)?\s*[:\s]*(<?\d+\.?\d*)\s*(x10\^?9/L|K/µL|K/uL|/µL|/mm3)?",
        "cbc_hemoglobin": r"(?:Hgb|Hemoglobin|Hb)\s*[:\s]*(<?\d+\.?\d*)\s*(g/L|g/dL)?",
    }

    date_match = re.search(r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})", text)
    test_date = ""
    if date_match:
        raw = date_match.group(1)
        for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y", "%m-%d-%y"):
            try:
                test_date = datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

    for test_type, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                value, unit = canonicalize_lab_value(
                    test_type, match.group(1), match.group(2) or _default_unit(test_type)
                )
            except ValueError:
                value, unit = match.group(1), _default_unit(test_type)
            row_date = _date_before_match(text, match.start())
            results.append({
                "test_type": test_type,
                "value": value,
                "unit": unit,
                "test_date": row_date,
                "notes": "",
                "valid": bool(row_date),
                "error": None if row_date else "No result date found — set the date manually before importing",
            })

    if not results:
        results.append({
            "test_type": "other",
            "value": "",
            "unit": "",
            "test_date": test_date,
            "notes": "Could not parse image — please enter values manually",
            "valid": False,
            "error": "No recognized lab values found in image",
        })

    return results


def _is_numeric(value: str) -> bool:
    # Accept plain numerics and censored forms ("<0.0032", "ND") like manual entry
    if str(value).strip().upper() in ("ND", "NOT DETECTED", "UNDETECTABLE"):
        return True
    return parse_lab_numeric(value) is not None


def _is_valid_date(date_str: str) -> bool:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False


def _default_unit(test_type: str) -> str:
    units = {
        "bcr_abl1": "%",
        "cbc_wbc": "K/µL",
        "cbc_platelets": "K/µL",
        "cbc_hemoglobin": "g/dL",
    }
    return units.get(test_type, "")