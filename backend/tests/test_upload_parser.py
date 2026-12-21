import pytest
import sys
import os

# Add backend to path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from api.upload_parser import parse_image

def test_parse_image_empty():
    result = parse_image(b"")
    assert len(result) == 1
    assert result[0]["valid"] is False
    assert "Empty" in result[0]["error"]

def test_parse_image_invalid():
    result = parse_image(b"not an image")
    assert len(result) == 1
    assert result[0]["valid"] is False
    assert "Invalid" in result[0]["error"] or "Could not read" in result[0]["error"]

def test_parse_image_returns_list():
    result = parse_image(b"")
    assert isinstance(result, list)

def test_parse_image_structure():
    result = parse_image(b"")
    assert "test_type" in result[0]
    assert "value" in result[0]
    assert "unit" in result[0]
    assert "test_date" in result[0]
    assert "notes" in result[0]
    assert "valid" in result[0]
    assert "error" in result[0]

def test_parse_image_uses_supplied_user_key_over_env(monkeypatch):
    import io
    pytest.importorskip("PIL")
    pytest.importorskip("google.genai")
    from PIL import Image as PILImage
    import google.genai as genai_module

    captured = {}
    class _FakeModels:
        def generate_content(self, model=None, contents=None):
            captured["model"] = model
            class _R: text = "WBC 6.2 K/uL\nReport date 01/15/2024"
            return _R()
    class _FakeClient:
        def __init__(self, api_key=None):
            captured["api_key"] = api_key
            self.models = _FakeModels()
    monkeypatch.setattr(genai_module, "Client", _FakeClient)
    monkeypatch.setenv("GEMINI_API_KEY", "env-server-key")

    buf = io.BytesIO()
    PILImage.new("RGB", (8, 8), "white").save(buf, format="PNG")
    result = parse_image(buf.getvalue(), api_key="user-uploaded-key")
    assert captured["api_key"] == "user-uploaded-key"
    assert isinstance(result, list)
