"""Authenticated image-upload integration (disposable Postgres only).

Rewritten from the stale unauthenticated-200 version. Needs
TEST_DATABASE_URL (see conftest.py) to create a user and mint a token;
Gemini is disabled so parsing uses the local fallback.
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


def _image_bytes(fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (400, 200), "white").save(buf, format=fmt)
    return buf.getvalue()


def _auth_headers():
    import database
    from auth import create_jwt_token

    user = database.create_user(
        user_id=f"test-{uuid.uuid4()}", email=f"img-{uuid.uuid4()}@example.com", name="Img Test"
    )
    return {"Authorization": f"Bearer {create_jwt_token(user['user_id'], user['email'], user['name'])}"}


def test_upload_image_unauthenticated_401():
    resp = client.post("/api/upload-image", files={"file": ("lab.png", _image_bytes(), "image/png")})
    assert resp.status_code == 401


def test_upload_image_blank_returns_invalid_row(pg, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    resp = client.post(
        "/api/upload-image",
        files={"file": ("lab_report.png", _image_bytes("PNG"), "image/png")},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list) and len(data) >= 1
    row = data[0]
    for field in ("test_type", "value", "unit", "test_date", "notes", "valid", "error"):
        assert field in row
    assert row["valid"] is False


def test_upload_image_formats(pg, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    headers = _auth_headers()
    for filename, ctype, fmt in [
        ("test.png", "image/png", "PNG"),
        ("test.jpg", "image/jpeg", "JPEG"),
        ("test.jpeg", "image/jpeg", "JPEG"),
    ]:
        resp = client.post(
            "/api/upload-image",
            files={"file": (filename, _image_bytes(fmt), ctype)},
            headers=headers,
        )
        assert resp.status_code == 200, f"failed for {fmt}: {resp.text[:200]}"
