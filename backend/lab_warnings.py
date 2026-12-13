from datetime import datetime, timedelta
import re


def _parse_numeric(value) -> float | None:
    """Best-effort numeric parse for lab values.

    Handles censored forms ("<0.0032" -> 0.0032, "<0.01" -> 0.01, "ND" -> None)
    and returns None for anything else (empty, "[decryption error]", "1,200",
    unit-suffixed strings, etc.) so callers can skip rather than crash.
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    s = s.replace(",", "")
    body = s[1:] if s[0] in "<>" else s
    if body.upper() in ("ND", "NOT DETECTED", "UNDETECTABLE"):
        return None
    m = re.match(r"^(-?\d+(?:\.\d+)?)(?:[a-zA-Z/%]*)$", body)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _parse_date(value) -> datetime | None:
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d")
    except (ValueError, TypeError, AttributeError):
        return None


def check_trends(lab_results: list[dict], treatments: list[dict]) -> list[dict]:
    """Analyze lab results and return active warnings.

    Unparseable values (censored text, decryption errors, bad dates) are
    skipped with a data-quality warning instead of raising.
    """
    warnings = []

    # Filter BCR-ABL1 results sorted by date, keeping only parseable rows
    bcr_rows = sorted(
        [r for r in lab_results if r["test_type"] == "bcr_abl1"],
        key=lambda x: str(x["test_date"])
    )
    bcr_results = []
    bcr_unparsed = 0
    for r in bcr_rows:
        n = _parse_numeric(r.get("value"))
        d = _parse_date(r.get("test_date"))
        if n is None or d is None:
            bcr_unparsed += 1
            continue
        bcr_results.append({**r, "_num": n, "_date": d})
    bcr_results.sort(key=lambda x: x["_date"])

    if bcr_unparsed:
        warnings.append({
            "severity": "medium",
            "condition": "unparseable_bcr_values",
            "message": f"{bcr_unparsed} BCR-ABL1 result(s) could not be interpreted (e.g. non-numeric or missing date). Please review these entries.",
        })

    if bcr_results:
        latest_value = bcr_results[-1]["_num"]
        was_below_mmr = any(r["_num"] <= 0.1 for r in bcr_results[:-1])
        was_below_ccyr = any(r["_num"] <= 1.0 for r in bcr_results[:-1])

        # Rising BCR-ABL1 trend (last 2+ values increasing)
        if len(bcr_results) >= 2:
            last_values = [r["_num"] for r in bcr_results[-3:]]
            if len(last_values) >= 2 and all(
                last_values[i] < last_values[i + 1] for i in range(len(last_values) - 1)
            ):
                increase = last_values[-1] - last_values[0]
                if increase > 0.01:
                    warnings.append({
                        "severity": "high",
                        "condition": "rising_bcr_abl1",
                        "message": "Your BCR-ABL1 levels have been trending upward. Please discuss with your hematologist.",
                    })

        # Loss of MMR
        if was_below_mmr and latest_value > 0.1:
            warnings.append({
                "severity": "critical",
                "condition": "loss_of_mmr",
                "message": "Your BCR-ABL1 has risen above the MMR threshold (0.1%). Contact your hematologist urgently.",
            })

        # Loss of CCyR
        if was_below_ccyr and latest_value > 1.0:
            warnings.append({
                "severity": "critical",
                "condition": "loss_of_ccyr",
                "message": "Your BCR-ABL1 has risen above 1%. This requires immediate medical attention.",
            })

    # CBC warnings (skip rows whose values cannot be parsed)
    cbc_wbc = sorted(
        [r for r in lab_results if r["test_type"] == "cbc_wbc"],
        key=lambda x: str(x["test_date"])
    )
    if cbc_wbc:
        latest_wbc = _parse_numeric(cbc_wbc[-1].get("value"))
        if latest_wbc is not None and latest_wbc < 1.0:
            warnings.append({
                "severity": "critical",
                "condition": "severe_neutropenia",
                "message": "Your WBC is critically low. Seek immediate medical attention.",
            })

    cbc_plt = sorted(
        [r for r in lab_results if r["test_type"] == "cbc_platelets"],
        key=lambda x: str(x["test_date"])
    )
    if cbc_plt:
        latest_plt = _parse_numeric(cbc_plt[-1].get("value"))
        if latest_plt is not None and latest_plt < 50:
            warnings.append({
                "severity": "high",
                "condition": "severe_thrombocytopenia",
                "message": "Your platelet count is dangerously low. Contact your doctor.",
            })

    cbc_hgb = sorted(
        [r for r in lab_results if r["test_type"] == "cbc_hemoglobin"],
        key=lambda x: str(x["test_date"])
    )
    if cbc_hgb:
        latest_hgb = _parse_numeric(cbc_hgb[-1].get("value"))
        if latest_hgb is not None and latest_hgb < 7.0:
            warnings.append({
                "severity": "high",
                "condition": "severe_anemia",
                "message": "Your hemoglobin is severely low. Contact your doctor.",
            })

    # Stale data warning
    all_results = sorted(lab_results, key=lambda x: str(x["test_date"]))
    if all_results:
        last_date = _parse_date(all_results[-1].get("test_date"))
        if last_date is not None and datetime.now() - last_date > timedelta(days=180):
            warnings.append({
                "severity": "medium",
                "condition": "stale_data",
                "message": "It's been over 6 months since your last lab test. Please schedule a check-up.",
            })

    return warnings