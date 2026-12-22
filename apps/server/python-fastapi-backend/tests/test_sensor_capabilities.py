"""Capability constraints apply even when the client selects a legacy solver."""

import pytest
from fastapi.testclient import TestClient

from src.main import app

BASE = {
    "id": "u1",
    "position": {"x": 0, "y": 0},
    "speed": 15,
    "max_payload": 3,
    "battery": 300,
    "airframe_model": "Rescue",
}
TASK = {
    "id": "t",
    "position": {"x": 10, "y": 0},
    "payload_weight": 1,
    "required_sensors": {"thermal_width_px": 640, "rtk": True},
    "allowed_models": ["Rescue"],
}
GOOD = dict(BASE, id="u2", sensors={"thermal_width_px": 640, "rtk": True})


@pytest.fixture
def client():
    return TestClient(app)


@pytest.mark.parametrize(
    "algorithm", ["hungarian", "auction", "mpnn_hungarian", "mpnn_greedy"]
)
def test_only_qualified_uav_selected(client, algorithm):
    body = {
        "algorithm": algorithm,
        "tasks": [TASK],
        "uavs": [
            BASE,
            dict(GOOD, id="wrong", airframe_model="Scout"),
            GOOD,
        ],
    }
    response = client.post("/api/v1/tasks/allocate", json=body)
    assert response.status_code == 200
    assert [a["uav_id"] for a in response.json()["allocations"]] == ["u2"]
    body["uavs"].pop()
    assert client.post("/api/v1/tasks/allocate", json=body).json()[
        "unassigned_tasks"
    ] == ["t"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("thermal_width_px", 640),
        ("lidar_points_per_s", 300000),
        ("multispectral_bands", 6),
        ("rgb_mp", 20),
        ("rtk", True),
    ],
)
def test_sensor_threshold_and_reason(client, key, value):
    body = {
        "tasks": [dict(TASK, required_sensors={key: value})],
        "include_pairs": True,
        "uavs": [
            dict(BASE, sensors={key: False if key == "rtk" else value - 1}),
            dict(GOOD, sensors={key: value}),
        ],
    }
    result = client.post("/api/v1/mpnn/score-matrix", json=body).json()
    low, exact = result["pairs"]
    assert not low["capability_ok"] and not low["feasible"]
    assert "SENSOR_INSUFFICIENT_" + key.upper() in low["reasons"]
    assert exact["capability_ok"] and exact["feasible"]


@pytest.mark.parametrize("engine", ["rule", "mpnn"])
def test_single_and_batch_reject_missing_equipment(client, engine):
    body = {"uavId": "u1", "uav": BASE, "task": TASK, "engine": engine}
    result = client.post("/api/v1/adaptability/evaluate", json=body).json()
    assert not result["adaptable"] and not result["result"]["capability_ok"]
    batch = client.post(
        "/api/v1/adaptability/batch", json={"uavs": [BASE, GOOD], "task": TASK}
    )
    assert batch.json()["best_uav_id"] == "u2"


@pytest.mark.parametrize(
    "invalid", [{"rgb_mpp": 12}, {"rtk": "true"}, {"thermal_width_px": -1}]
)
def test_invalid_requirement_rejected(client, invalid):
    body = {"tasks": [dict(TASK, required_sensors=invalid)], "uavs": [GOOD]}
    assert client.post("/api/v1/tasks/allocate", json=body).status_code == 422


def test_registration_and_missing_model(client):
    body = dict(GOOD, x=0, y=0)
    del body["position"]
    registered = client.post("/api/v1/uavs", json=body).json()["uav"]
    assert registered["sensors"]["rtk"] and registered["airframe_model"] == "Rescue"
    payload = {
        "tasks": [TASK],
        "uavs": [dict(GOOD, airframe_model=None)],
        "include_pairs": True,
    }
    pair = client.post("/api/v1/mpnn/score-matrix", json=payload).json()["pairs"][0]
    assert "MODEL_NOT_ALLOWED" in pair["reasons"] and not pair["feasible"]


def test_sensor_headroom_affects_learned_score(client):
    body = {
        "tasks": [dict(TASK, required_sensors={"rgb_mp": 20})],
        "include_pairs": True,
        "uavs": [
            dict(BASE, sensors={"rgb_mp": 20}),
            dict(BASE, id="better", sensors={"rgb_mp": 48}),
        ],
    }
    a, b = client.post("/api/v1/mpnn/score-matrix", json=body).json()["pairs"]
    assert a["feasible"] and b["feasible"]
    assert b["success_prob"] > a["success_prob"]


def test_batch_and_matrix_share_graph(client):
    payload = {"uavs": [BASE, GOOD], "task": TASK, "engine": "mpnn"}
    batch = client.post("/api/v1/adaptability/batch", json=payload).json()
    matrix = client.post("/api/v1/adaptability/score-matrix",
                         json={"uavs": [BASE, GOOD], "tasks": [TASK], "include_pairs": True}).json()
    assert batch["engine"] == matrix["engine"] == "cost-aware-mpnn"
    assert batch["best_uav_id"] == "u2"
    assert batch["results"][0]["success_prob"] == matrix["pairs"][1]["success_prob"]
    assert batch["results"][0]["score"] == matrix["pairs"][1]["score"]
    assert client.post("/api/v1/adaptability/batch", json={**payload, "engine": "rule"}).json()["engine"] == "rule"
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/adaptability/model" in paths
    assert not any(path.startswith("/api/v1/mpnn") for path in paths)
