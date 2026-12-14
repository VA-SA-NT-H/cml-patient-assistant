"""P2-4 clinical wording guards (no database required).

Warning messages must stay informational: no directive/absolute medical
language, thresholds preserved, care-team discussion encouraged.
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

DIRECTIVE_PHRASES = ("immediate medical attention", "seek immediate", "urgently", "requires immediate")


def _warning_messages():
    from lab_warnings import check_trends

    rows = [
        {"test_type": "bcr_abl1", "value": "0.05", "test_date": "2024-01-01"},
        {"test_type": "bcr_abl1", "value": "1.5", "test_date": "2024-02-01"},
        {"test_type": "cbc_wbc", "value": "0.5", "test_date": "2024-02-01"},
        {"test_type": "cbc_platelets", "value": "20", "test_date": "2024-02-01"},
        {"test_type": "cbc_hemoglobin", "value": "5.0", "test_date": "2024-02-01"},
    ]
    return {w["condition"]: w["message"] for w in check_trends(rows, [])}


def test_warnings_avoid_directive_language():
    for condition, message in _warning_messages().items():
        lowered = message.lower()
        for phrase in DIRECTIVE_PHRASES:
            assert phrase not in lowered, f"{condition} uses directive phrasing: {message!r}"


def test_warnings_keep_thresholds_and_discussion_action():
    msgs = _warning_messages()
    assert "loss_of_mmr" not in msgs  # deduped: CCyR loss subsumes MMR loss
    assert "1%" in msgs["loss_of_ccyr"]
    for condition in ("loss_of_ccyr", "critically_low_wbc",
                      "severe_thrombocytopenia", "severe_anemia"):
        assert "hematologist" in msgs[condition] or "care team" in msgs[condition], condition


def test_cli_agent_prompt_has_safety_rules():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "agent", "agent.py")
    src = open(path, encoding="utf-8").read()
    assert "Never provide diagnostic opinions" in src
    assert "Never recommend changing medication dose" in src
