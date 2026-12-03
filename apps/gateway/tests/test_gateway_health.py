from byok_contracts import HealthStatus
from byok_gateway.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient


async def healthy_dependencies(app: FastAPI) -> dict[str, HealthStatus]:
    del app
    return {"postgres": HealthStatus.HEALTHY, "redis": HealthStatus.HEALTHY}


async def unhealthy_dependencies(app: FastAPI) -> dict[str, HealthStatus]:
    del app
    return {"postgres": HealthStatus.UNHEALTHY, "redis": HealthStatus.HEALTHY}


def test_liveness() -> None:
    with TestClient(create_app(readiness_check=healthy_dependencies)) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["service"] == "gateway"


def test_readiness_reports_dependency_failure() -> None:
    with TestClient(create_app(readiness_check=unhealthy_dependencies)) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["components"]["postgres"] == "unhealthy"
