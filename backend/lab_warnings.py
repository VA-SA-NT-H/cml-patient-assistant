from datetime import datetime, timedelta

from lab_values import parse_lab_date, parse_lab_numeric

# Backwards-compatible aliases (parsing lives in lab_values.py)
_parse_numeric = parse_lab_numeric
_parse_date = parse_lab_date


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

        # Loss of MMR (suppressed when CCyR loss also fires — it subsumes MMR loss)
        if was_below_mmr and latest_value > 0.1 and not (was_below_ccyr and latest_value > 1.0):
            warnings.append({
                "severity": "critical",
                "condition": "loss_of_mmr",
                "message": "Your BCR-ABL1 has risen above the MMR threshold (0.1%). Please contact your hematologist promptly to discuss this change.",
            })

        # Loss of CCyR
        if was_below_ccyr and latest_value > 1.0:
            warnings.append({
                "severity": "critical",
                "condition": "loss_of_ccyr",
                "message": "Your BCR-ABL1 has risen above the CCyR threshold (1%). Please contact your hematologist promptly to discuss this result.",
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
                "condition": "critically_low_wbc",
                "message": "Your WBC is critically low. Contact your care team promptly — very low white cell counts can increase infection risk.",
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
                "message": "Your platelet count is dangerously low. Please contact your care team promptly to discuss this result.",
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
                "message": "Your hemoglobin is severely low. Please contact your care team promptly to discuss this result.",
            })

    # Data-quality: latest CBC value unparseable (mirrors the BCR-ABL1 check)
    cbc_unparsed_latest = sum(
        1 for rows in (cbc_wbc, cbc_plt, cbc_hgb)
        if rows and _parse_numeric(rows[-1].get("value")) is None
    )
    if cbc_unparsed_latest:
        warnings.append({
            "severity": "medium",
            "condition": "unparseable_cbc_values",
            "message": f"{cbc_unparsed_latest} CBC result(s) could not be interpreted (e.g. non-numeric). Please review these entries.",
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