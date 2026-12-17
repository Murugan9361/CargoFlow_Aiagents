from fastapi import FastAPI
from fastapi.testclient import TestClient

from cargoflow_shared.logging import CorrelationIdMiddleware, get_correlation_id

app = FastAPI()
app.add_middleware(CorrelationIdMiddleware)


@app.get("/id")
async def read_id() -> dict[str, str | None]:
    return {"id": get_correlation_id()}


def test_incoming_id_is_kept() -> None:
    r = TestClient(app).get("/id", headers={"X-Correlation-ID": "shipment-job-42"})
    assert r.json()["id"] == r.headers["x-correlation-id"] == "shipment-job-42"


def test_id_is_created_when_missing() -> None:
    r = TestClient(app).get("/id")
    assert r.json()["id"] and r.json()["id"] == r.headers["x-correlation-id"]


def test_unsafe_id_is_replaced() -> None:
    r = TestClient(app).get("/id", headers={"X-Correlation-ID": "bad id {}"})
    assert r.json()["id"] != "bad id {}"
