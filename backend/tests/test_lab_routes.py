"""Upload endpoint contract tests.

Unauthenticated requests must 401 (no DB needed). Authenticated upload
parsing runs only against a disposable Postgres (TEST_DATABASE_URL, see
conftest.py) with Gemini disabled so OCR falls back to local parsing.
"""
import io
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from api.main import app  # noqa: E402

client = TestClient(app, raise_server_exceptions=False)


def _png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buf, format="PNG")
    return buf.getvalue()


def test_upload_image_requires_auth():
    resp = client.post("/api/upload-image", files={"file": ("test.png", _png_bytes(), "image/png")})
    assert resp.status_code == 401


def test_upload_pdf_requires_auth():
    resp = client.post("/api/upload-pdf", files={"file": ("report.pdf", b"%PDF-1.4", "application/pdf")})
    assert resp.status_code == 401


def test_upload_csv_requires_auth():
    resp = client.post("/api/upload-csv", files={"file": ("labs.csv", b"a,b\n1,2\n", "text/csv")})
    assert resp.status_code == 401


def test_upload_image_empty_with_auth(pg, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    import database
    from auth import create_jwt_token

    user = database.create_user(
        user_id=f"test-{uuid.uuid4()}", email=f"upload-{uuid.uuid4()}@example.com", name="Upload Test"
    )
    token = create_jwt_token(user["user_id"], user["email"], user["name"])
    resp = client.post(
        "/api/upload-image",
        files={"file": ("test.png", _png_bytes(), "image/png")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list) and len(data) >= 1
    assert data[0]["valid"] is False  # blank image: no recognized values (local fallback)
