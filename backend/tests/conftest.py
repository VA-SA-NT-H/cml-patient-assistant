"""Test-wide safety harness.

Tests must NEVER touch the ambient DATABASE_URL (a repo-root .env may point
at production). DATABASE_URL is forced here — before any test module imports
database.py (which captures it at import time) — to TEST_DATABASE_URL when
set, else a bogus unreachable URL. DB-backed suites additionally skip unless
TEST_DATABASE_URL points at a disposable Postgres.

Usage:
    # no-DB suites only (access/integration tests skip):
    python -m pytest tests/
    # full suite against disposable Postgres:
    TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/cml_test python -m pytest tests/
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL or "postgresql://localhost:5432/never_used_in_these_tests"
os.environ.setdefault("JWT_SECRET", "test-secret-key-for-tests-0123456789abcd")
os.environ.setdefault(
    "ENCRYPTION_KEY",
    __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode(),
)

import pytest  # noqa: E402

DB_FILES = {
    "test_access_db.py",
    "test_access_routes.py",
    "test_access_ws.py",
    "test_access_guard.py",
}


def pytest_collection_modifyitems(items):
    if TEST_DATABASE_URL:
        return
    skip = pytest.mark.skip(reason="needs disposable Postgres: set TEST_DATABASE_URL")
    for item in items:
        if item.path.name in DB_FILES:
            item.add_marker(skip)


@pytest.fixture
def pg():
    """Gate for tests needing a real (disposable) Postgres."""
    if not TEST_DATABASE_URL:
        pytest.skip("set TEST_DATABASE_URL to a disposable Postgres")
    yield
