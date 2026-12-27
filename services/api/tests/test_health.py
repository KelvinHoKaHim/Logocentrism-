"""Smoke tests for the API health endpoint."""

from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint_returns_ok() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "audiobook-studio-api"
    assert "storage_mode" in payload
    assert "llm_mode" in payload
    assert "tts_provider" in payload
