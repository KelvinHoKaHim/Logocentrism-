"""Public privacy and terms pages must be served as static HTML, not the SPA shell."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[3]
PUBLIC_DIR = REPO_ROOT / "apps" / "mobile" / "public"


def test_approved_legal_pages_live_in_expo_public() -> None:
    privacy = (PUBLIC_DIR / "privacy.html").read_text("utf-8")
    terms = (PUBLIC_DIR / "terms.html").read_text("utf-8")
    assert "<h1>Privacy Policy</h1>" in privacy
    assert "j1015323kelvin@gmail.com" in privacy
    assert "<h1>Terms of Service</h1>" in terms
    assert "j1015323kelvin@gmail.com" in terms


def test_legal_pages_are_served_from_web_dist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        "<html><body>SPA shell</body></html>",
        encoding="utf-8",
    )
    privacy_html = (PUBLIC_DIR / "privacy.html").read_text("utf-8")
    terms_html = (PUBLIC_DIR / "terms.html").read_text("utf-8")
    (dist / "privacy.html").write_text(privacy_html, encoding="utf-8")
    (dist / "terms.html").write_text(terms_html, encoding="utf-8")

    monkeypatch.setenv("WEB_DIST_PATH", str(dist))
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        for path, marker in (
            ("/privacy.html", "<h1>Privacy Policy</h1>"),
            ("/privacy", "<h1>Privacy Policy</h1>"),
            ("/terms.html", "<h1>Terms of Service</h1>"),
            ("/terms", "<h1>Terms of Service</h1>"),
        ):
            response = client.get(path)
            assert response.status_code == 200
            assert marker in response.text
            assert "SPA shell" not in response.text
            assert "text/html" in response.headers["content-type"]

        spa = client.get("/library")
        assert spa.status_code == 200
        assert "SPA shell" in spa.text
    finally:
        get_settings.cache_clear()
