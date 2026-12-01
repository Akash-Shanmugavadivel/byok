from byok_contracts import HealthStatus
from byok_control_api.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient


async def healthy_dependencies(app: FastAPI) -> dict[str, HealthStatus]:
    del app
    return {"postgres": HealthStatus.HEALTHY, "redis": HealthStatus.HEALTHY}


def test_liveness_and_readiness() -> None:
    with TestClient(create_app(readiness_check=healthy_dependencies)) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")

    assert live.status_code == 200
    assert live.json()["service"] == "control-api"
    assert ready.status_code == 200
    assert ready.json()["status"] == "healthy"
