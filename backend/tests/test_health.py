import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import health


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(health, "check_postgres", lambda: None)
    monkeypatch.setattr(health, "check_minio", lambda: None)
    with TestClient(app) as client:
        yield client


def test_healthy_response_structure(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "dependencies": {"postgresql": "healthy", "minio": "healthy"},
    }


@pytest.mark.parametrize(
    "failed_check,dependency",
    [("check_postgres", "postgresql"), ("check_minio", "minio")],
)
def test_unavailable_dependency_is_sanitized(client, monkeypatch, failed_check, dependency):
    secret = "postgresql://user:secret@db/private access-key secret-key"

    def fail():
        raise RuntimeError(secret)

    monkeypatch.setattr(health, failed_check, fail)
    response = client.get("/api/v1/health")
    assert response.status_code == 503
    expected = {"postgresql": "healthy", "minio": "healthy"}
    expected[dependency] = "unhealthy"
    assert response.json() == {"status": "unhealthy", "dependencies": expected}
    for sensitive in (secret, "secret", "access-key", "RuntimeError", "Traceback"):
        assert sensitive not in response.text


def test_both_dependencies_are_checked_when_unavailable(client, monkeypatch):
    called = []

    def fail(name):
        called.append(name)
        raise ConnectionError("private detail")

    monkeypatch.setattr(health, "check_postgres", lambda: fail("postgresql"))
    monkeypatch.setattr(health, "check_minio", lambda: fail("minio"))
    response = client.get("/api/v1/health")
    assert called == ["postgresql", "minio"]
    assert response.status_code == 503
    assert response.json() == {
        "status": "unhealthy",
        "dependencies": {"postgresql": "unhealthy", "minio": "unhealthy"},
    }
