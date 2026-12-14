"""P2-1 regression tests (no database required).

Covers: shared lab-value parser (lab_values) and compute_milestones()
history semantics — first-achieved date is retained after a later rise,
censored values ("<0.0032") count, and unparseable rows never crash.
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


# --- shared parser ------------------------------------------------------------

def test_shared_parser_matches_lab_warnings_behavior():
    from lab_values import parse_lab_numeric
    from lab_warnings import _parse_numeric

    cases = ["0.5%", "<0.0032", ">1.0", "1,200", "[decryption error]", "ND", "", None, "bad"]
    for c in cases:
        assert parse_lab_numeric(c) == _parse_numeric(c) or parse_lab_numeric(c) is None, c
    assert parse_lab_numeric("0.5%") == 0.5
    assert parse_lab_numeric("<0.0032") == 0.0032
    assert parse_lab_numeric("[decryption error]") is None
    assert parse_lab_numeric("ND") is None


# --- milestone history --------------------------------------------------------

def _milestones(monkeypatch, rows):
    import database

    monkeypatch.setattr(database, "get_lab_results", lambda test_type=None, user_id=None: rows)
    return {m["milestone_type"]: m for m in database.compute_milestones(user_id="u1")}


def _row(value, date):
    return {"test_type": "bcr_abl1", "value": value, "unit": "%", "test_date": date}


def test_milestone_censored_value_achieves_mr45(monkeypatch):
    ms = _milestones(monkeypatch, [_row("<0.0032", "2024-03-01")])
    assert ms["mr4_5"]["achieved"] is True
    assert ms["mr4_5"]["currently_achieved"] is True
    assert ms["mr4_5"]["lost"] is False
    assert ms["mr4_5"]["achieved_date"] == "2024-03-01"


def test_milestone_achieved_then_lost_keeps_first_date(monkeypatch):
    ms = _milestones(monkeypatch, [
        _row("0.05", "2024-01-01"),   # MMR achieved
        _row("0.5", "2024-06-01"),    # risen above MMR, still CCyR
    ])
    assert ms["mmr"]["achieved"] is True
    assert ms["mmr"]["currently_achieved"] is False
    assert ms["mmr"]["lost"] is True
    assert ms["mmr"]["achieved_date"] == "2024-01-01"
    assert ms["mmr"]["value_at_achievement"] == "0.05"
    assert ms["ccyr"]["currently_achieved"] is True
    assert ms["ccyr"]["lost"] is False


def test_milestone_never_achieved(monkeypatch):
    ms = _milestones(monkeypatch, [_row("2.5", "2024-01-01")])
    for m in ms.values():
        assert m["achieved"] is False
        assert m["currently_achieved"] is False
        assert m["lost"] is False
        assert m["achieved_date"] is None


def test_milestone_first_achievement_ignores_row_order(monkeypatch):
    ms = _milestones(monkeypatch, [
        _row("0.005", "2024-05-01"),   # MR4.5 territory, later
        _row("0.08", "2024-02-01"),    # MMR first achieved earlier
    ])
    assert ms["mmr"]["achieved_date"] == "2024-02-01"
    assert ms["mr4"]["achieved_date"] == "2024-05-01"
    assert ms["mr4_5"]["achieved"] is False


def test_greater_than_censored_is_not_treated_as_bound(monkeypatch):
    # ">1.0" means ABOVE 1.0 — using the bare bound would falsely grant CCyR.
    from lab_values import parse_lab_numeric

    assert parse_lab_numeric(">1.0") is None
    assert parse_lab_numeric("<0.0032") == 0.0032
    ms = _milestones(monkeypatch, [_row(">1.0", "2024-01-01")])
    assert ms["ccyr"]["achieved"] is False
    assert ms["ccyr"]["currently_achieved"] is False


def test_milestone_unparseable_rows_do_not_crash(monkeypatch):
    ms = _milestones(monkeypatch, [
        _row("[decryption error]", "2024-01-01"),
        _row("ND", "2024-02-01"),
    ])
    for m in ms.values():
        assert m["achieved"] is False
        assert m["lost"] is False
