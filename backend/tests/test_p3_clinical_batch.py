"""P3 clinical batch (audit H3/H4/H6/M4): chat context completeness,
prompt reconciliation, warning dedupe/data-quality, upload date handling."""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ.setdefault("JWT_SECRET", "test-secret-key-for-p3-tests-0123456789")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost:5432/never_used_in_these_tests")


def _d(days_ago):
    return (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def test_chat_context_includes_lost_milestones_and_warnings(monkeypatch):
    import database
    from api.websocket import get_patient_lab_data

    labs = [
        {"test_type": "bcr_abl1", "value": "0.05", "unit": "%", "test_date": _d(60)},
        {"test_type": "bcr_abl1", "value": "1.5", "unit": "%", "test_date": _d(30)},
    ]
    milestones = [
        {"milestone_type": "mmr", "achieved": True, "achieved_date": _d(60),
         "value_at_achievement": "0.05", "currently_achieved": False, "lost": True},
        {"milestone_type": "ccyr", "achieved": True, "achieved_date": _d(60),
         "value_at_achievement": "0.05", "currently_achieved": False, "lost": True},
    ]
    monkeypatch.setattr(database, "get_lab_results", lambda *a, **k: labs)
    monkeypatch.setattr(database, "get_treatments", lambda *a, **k: [])
    monkeypatch.setattr(database, "get_checkup_records", lambda *a, **k: [])
    monkeypatch.setattr(database, "compute_milestones", lambda *a, **k: milestones)

    data = get_patient_lab_data(user_id="u1")
    assert any(m["milestone_type"] == "mmr" and m["lost"] for m in data["milestones"]), data["milestones"]
    assert any(w["condition"] == "loss_of_ccyr" for w in data["warnings"]), data["warnings"]


def test_system_instruction_reconciled():
    from api.websocket import SYSTEM_INSTRUCTION

    assert "MR4.5" in SYSTEM_INSTRUCTION
    assert "below the detection limit" in SYSTEM_INSTRUCTION
    assert "unreadable" in SYSTEM_INSTRUCTION
    assert "computed warnings" in SYSTEM_INSTRUCTION.lower()
    assert "keep your next scheduled appointment" not in SYSTEM_INSTRUCTION
    assert "never change medication based on" in SYSTEM_INSTRUCTION.lower()


def test_loss_of_ccyr_suppresses_loss_of_mmr():
    from lab_warnings import check_trends

    rows = [
        {"test_type": "bcr_abl1", "value": "0.05", "test_date": "2024-01-01"},
        {"test_type": "bcr_abl1", "value": "1.5", "test_date": "2024-02-01"},
    ]
    conditions = [w["condition"] for w in check_trends(rows, [])]
    assert "loss_of_ccyr" in conditions
    assert "loss_of_mmr" not in conditions


def test_cbc_unparseable_latest_warns_and_low_wbc_condition():
    from lab_warnings import check_trends

    rows = [{"test_type": "cbc_wbc", "value": "[decryption error]", "test_date": "2026-12-01"}]
    conditions = [w["condition"] for w in check_trends(rows, [])]
    assert "unparseable_cbc_values" in conditions

    rows = [{"test_type": "cbc_wbc", "value": "0.5", "test_date": "2026-12-01"}]
    conditions = [w["condition"] for w in check_trends(rows, [])]
    assert "critically_low_wbc" in conditions
    assert "severe_neutropenia" not in conditions  # WBC total != neutrophil count


def test_upload_date_before_match_and_eu_format():
    from api.upload_parser import _date_before_match, _parse_report_date

    assert _parse_report_date("13/02/2024") == "2024-02-13"
    assert _parse_report_date("02/13/2024") == "2024-02-13"
    text = "Report date 01/15/2024\nWBC 6.2\nCollected 03/20/2024\nPlatelets 250\n"
    wbc_pos = text.index("WBC")
    plt_pos = text.index("Platelets")
    assert _date_before_match(text, wbc_pos) == "2024-01-15"
    assert _date_before_match(text, plt_pos) == "2024-03-20"


def test_summarize_patient_data_compacts_full_history():
    import json
    from api.websocket import summarize_patient_data

    labs = []
    for i in range(319):
        labs.append({
            "id": 10000 + i, "test_type": "bcr_abl1" if i % 3 else "cbc_wbc",
            "value": "0.05", "unit": "%", "reference_range": "<=0.1",
            "test_date": _d(319 - i), "notes": "n" * 50,
            "created_at": "2026-01-01 10:00",
        })
    data = {
        "lab_results": labs, "treatments": [], "milestones": [],
        "warnings": [{"condition": "x"}], "checkup_records": [],
    }
    summary = summarize_patient_data(data)
    blob = json.dumps(summary, default=str)
    # 319 raw rows (~57k chars) must collapse to a small summary
    assert len(blob) < 8000, len(blob)
    assert "created_at" not in blob
    total = sum(g["count"] for g in summary["lab_summary"])
    assert total == 319
    bcr = next(g for g in summary["lab_summary"] if g["test_type"] == "bcr_abl1")
    assert bcr["latest"]["value"] == "0.05"
    assert bcr["previous"], "trend context (previous values) must be kept"


def test_estimate_tokens_and_retry_delay_parsing():
    from api.websocket import estimate_tokens, parse_retry_delay

    assert estimate_tokens("abcd" * 25) == 25
    assert parse_retry_delay("retryDelay': '14s'") == 14.0
    assert parse_retry_delay("Please retry in 7.5s") == 7.5
    assert parse_retry_delay("no delay here", default=3.0) == 3.0


def test_chat_model_is_not_gemma_by_default(monkeypatch):
    # Env-driven: walk through reload with GEMINI_MODEL unset in-process.
    # (agent.py load_dotenv() may re-populate from a local .env, whose
    # shipped value is gemini-3.8-flash; either way it must not be gemma.)
    import importlib
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    import agent.agent as agent_module
    importlib.reload(agent_module)
    assert "gemma" not in agent_module.MODEL_NAME.lower()
