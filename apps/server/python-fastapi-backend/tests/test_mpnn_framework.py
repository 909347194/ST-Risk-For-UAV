"""MPNN 框架骨架测试。

覆盖三件事：
1. **契约**：Node 现有报文（含 camelCase）能被接收，响应顶层字段可被 zod 校验；
2. **正确性**：匈牙利求解与暴力枚举等价、硬约束不被绕过；
3. **可复现**：特征维度 / schema 指纹 / 仿真场景在固定种子下稳定。

不覆盖：torch 网络前向（环境未装 torch，见文件末尾 skip）。
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.domain.enums import TaskPriority, UAVStatus
from src.domain.models import UAV, Position, Task
from src.main import app
from src.mpnn import MPNNPipeline
from src.mpnn.assignment.hungarian import HungarianSolver
from src.mpnn.compat import get_task_registry
from src.mpnn.config import MPNNConfig
from src.mpnn.features.schema import (
    EDGE_FEATURE_DIM,
    EDGE_FEATURES,
    TASK_FEATURE_DIM,
    TASK_FEATURES,
    UAV_FEATURE_DIM,
    UAV_FEATURES,
    feature_schema_hash,
)
from src.mpnn.training.metrics import roc_auc, spearman
from src.mpnn.training.simulator import ScenarioGenerator

# ── 夹具 ──────────────────────────────────────────────

def make_uav(
    uid: str,
    x: float = 0.0,
    y: float = 0.0,
    *,
    speed: float = 15.0,
    max_payload: float = 5.0,
    battery: float = 300.0,
    status: UAVStatus = UAVStatus.IDLE,
) -> UAV:
    return UAV(
        id=uid,
        position=Position(x=x, y=y),
        speed=speed,
        max_payload=max_payload,
        battery=battery,
        status=status,
    )


def make_task(
    tid: str,
    x: float = 100.0,
    y: float = 100.0,
    *,
    payload_weight: float = 1.0,
    time_limit: float | None = None,
    priority: TaskPriority = TaskPriority.MEDIUM,
) -> Task:
    return Task(
        id=tid,
        position=Position(x=x, y=y),
        priority=priority,
        payload_weight=payload_weight,
        time_limit=time_limit,
    )


@pytest.fixture()
def client() -> TestClient:
    get_task_registry().clear()
    return TestClient(app)


# ── 1. 特征 schema ────────────────────────────────────

def test_feature_dims_match_schema() -> None:
    assert len(UAV_FEATURES) == UAV_FEATURE_DIM
    assert len(TASK_FEATURES) == TASK_FEATURE_DIM
    assert len(EDGE_FEATURES) == EDGE_FEATURE_DIM


def test_schema_hash_is_stable() -> None:
    assert feature_schema_hash() == feature_schema_hash()
    assert len(feature_schema_hash()) == 16


# ── 2. 图构建 & 硬约束 ────────────────────────────────

def test_graph_shapes() -> None:
    uavs = [make_uav(f"u{i}", i * 10) for i in range(3)]
    tasks = [make_task(f"t{j}", j * 20, 50) for j in range(4)]
    graph = MPNNPipeline().builder.build(uavs, tasks)

    assert graph.uav_x.shape == (3, UAV_FEATURE_DIM)
    assert graph.task_x.shape == (4, TASK_FEATURE_DIM)
    assert graph.edge_x.shape == (3, 4, EDGE_FEATURE_DIM)
    assert graph.feasible.shape == (3, 4)
    assert np.all(np.isfinite(graph.edge_x))


def test_overweight_task_is_infeasible() -> None:
    light = make_uav("light", max_payload=1.0)
    heavy_task = make_task("heavy", payload_weight=10.0)
    graph = MPNNPipeline().builder.build([light], [heavy_task])

    assert not bool(graph.feasible[0, 0])
    assert "PAYLOAD_EXCEEDED" in graph.infeasible_reasons[(0, 0)]


def test_offline_uav_is_infeasible() -> None:
    offline = make_uav("off", status=UAVStatus.OFFLINE)
    graph = MPNNPipeline().builder.build([offline], [make_task("t")])
    assert not bool(graph.feasible[0, 0])
    assert "STATUS_UNAVAILABLE" in graph.infeasible_reasons[(0, 0)]


# ── 3. 匈牙利求解正确性 ───────────────────────────────

def _brute_force_max(score: np.ndarray) -> float:
    n, m = score.shape
    best = -np.inf
    for cols in itertools.permutations(range(m), n):
        total = sum(score[i, cols[i]] for i in range(n))
        best = max(best, total)
    return float(best)


@pytest.mark.parametrize("seed", range(6))
def test_hungarian_matches_brute_force(seed: int) -> None:
    rng = np.random.default_rng(seed)
    n, m = 3, int(rng.integers(3, 5))
    score = rng.random((n, m))
    feasible = np.ones((n, m), dtype=bool)

    pairs, _ = HungarianSolver().solve(score, feasible)
    assert len(pairs) == n
    got = sum(score[i, j] for i, j in pairs)
    assert got == pytest.approx(_brute_force_max(score), abs=1e-9)


def test_hungarian_skips_infeasible_pairs() -> None:
    score = np.array([[0.9, 0.1], [0.8, 0.2]])
    feasible = np.array([[False, True], [True, True]])

    pairs, _ = HungarianSolver().solve(score, feasible)
    assert (0, 0) not in pairs
    assert len(pairs) == 2


# ── 4. 端到端分配 ─────────────────────────────────────

def test_pipeline_assigns_all_when_feasible() -> None:
    uavs = [make_uav("u0", 0, 0), make_uav("u1", 500, 500)]
    tasks = [make_task("t0", 100, 0), make_task("t1", 600, 500)]
    plan = MPNNPipeline().plan(uavs, tasks)

    assert len(plan.assignments) == 2
    assert plan.unassigned_task_ids == []
    assert all(a.cost >= 0 for a in plan.assignments)
    # 就近原则：u0 应拿到更近的 t0
    mapping = {a.uav_id: a.task_id for a in plan.assignments}
    assert mapping["u0"] == "t0"


def test_pipeline_reports_unassigned_when_no_uav_fits() -> None:
    weak = make_uav("weak", max_payload=0.5)
    tasks = [make_task("ok", payload_weight=0.2), make_task("too_heavy", payload_weight=3.0)]
    plan = MPNNPipeline().plan([weak], tasks)

    assert len(plan.assignments) == 1
    assert plan.unassigned_task_ids == ["too_heavy"]


def test_pipeline_handles_more_uavs_than_tasks() -> None:
    uavs = [make_uav(f"u{i}", i * 50) for i in range(4)]
    tasks = [make_task("t0", 10, 10)]
    plan = MPNNPipeline().plan(uavs, tasks)
    assert len(plan.assignments) == 1


# ── 5. 与 Node 的契约 ─────────────────────────────────

NODE_ALLOCATE_BODY = {
    "uavs": [
        {
            "id": "uav-1",
            "position": {"x": 0, "y": 0, "z": 0},
            "speed": 15,
            "max_payload": 2,
            "battery": 200,
            "status": "idle",
        },
        {
            "id": "uav-2",
            "position": {"x": 100, "y": 0, "z": 0},
            "speed": 12,
            "max_payload": 3,
            "battery": 300,
            "status": "idle",
        },
    ],
    "tasks": [
        {
            "id": "task-1",
            "position": {"x": 10, "y": 10, "z": 0},
            "priority": "high",
            "payload_weight": 1.2,
            "time_limit": 600,
        },
        {
            "id": "task-2",
            "position": {"x": 90, "y": 20, "z": 0},
            "priority": "medium",
            "payload_weight": 2.0,
        },
    ],
}


def test_node_allocate_payload_with_mpnn_algorithm(client: TestClient) -> None:
    body = {**NODE_ALLOCATE_BODY, "algorithm": "mpnn_hungarian"}
    resp = client.post("/api/v1/tasks/allocate", json=body)

    assert resp.status_code == 200
    data = resp.json()
    assert {"allocations", "unassigned_tasks", "algorithm_used", "sorties"} <= set(data)
    assert data["algorithm_used"] == "mpnn_hungarian"
    for item in data["allocations"]:
        assert {"uav_id", "task_id", "estimated_cost"} <= set(item)
        assert item["estimated_cost"] >= 0


def test_node_allocate_payload_with_legacy_algorithm(client: TestClient) -> None:
    """旧算法不能因为新增 MPNN 而回归。"""
    resp = client.post("/api/v1/tasks/allocate", json={**NODE_ALLOCATE_BODY, "algorithm": "hungarian"})
    assert resp.status_code == 200
    assert resp.json()["algorithm_used"] == "hungarian"


def test_adaptability_accepts_camel_case_ids(client: TestClient) -> None:
    """Node 现状：只发 {uavId, taskId}。任务经 /tasks/allocate 登记后应可评估。"""
    client.post("/api/v1/tasks/allocate", json=NODE_ALLOCATE_BODY)
    client.post(
        "/api/v1/uavs",
        json={"id": "uav-1", "x": 0, "y": 0, "speed": 15, "max_payload": 2, "battery": 200},
    )

    resp = client.post(
        "/api/v1/adaptability/evaluate", json={"uavId": "uav-1", "taskId": "task-1"}
    )
    assert resp.status_code == 200
    data = resp.json()
    for key in ("uav_id", "task_id", "adaptable", "score", "reasons", "engine"):
        assert key in data
    assert 0.0 <= data["score"] <= 1.0


def test_adaptability_requires_task_features(client: TestClient) -> None:
    client.post(
        "/api/v1/uavs",
        json={"id": "uav-9", "x": 0, "y": 0, "speed": 15, "max_payload": 2, "battery": 200},
    )
    resp = client.post(
        "/api/v1/adaptability/evaluate", json={"uavId": "uav-9", "taskId": "ghost"}
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "TASK_PAYLOAD_REQUIRED"


def test_rule_engine_still_available(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/adaptability/evaluate",
        json={
            "uavId": "uav-1",
            "engine": "rule",
            "uav": NODE_ALLOCATE_BODY["uavs"][0],
            "task": NODE_ALLOCATE_BODY["tasks"][0],
        },
    )
    assert resp.status_code == 200
    assert resp.json()["engine"] == "rule"


def test_score_matrix_endpoint(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/mpnn/score-matrix",
        json={**NODE_ALLOCATE_BODY, "include_pairs": True},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["uav_ids"]) == 2
    assert len(data["adaptability"]) == 2
    assert len(data["adaptability"][0]) == 2
    assert data["pairs"] is not None and len(data["pairs"]) == 4
    assert data["engine"]


def test_model_info_endpoint(client: TestClient) -> None:
    resp = client.get("/api/v1/mpnn/model")
    assert resp.status_code == 200
    data = resp.json()
    assert data["feature_schema"]["dims"]["edge"] == EDGE_FEATURE_DIM
    assert "torch_available" in data


def test_unknown_algorithm_returns_400(client: TestClient) -> None:
    body = {**NODE_ALLOCATE_BODY, "algorithm": "does-not-exist"}
    assert client.post("/api/v1/tasks/allocate", json=body).status_code == 400


# ── 6. 指标 & 仿真 ────────────────────────────────────

def test_spearman_perfect_correlation() -> None:
    x = np.array([0.1, 0.2, 0.3, 0.4])
    assert spearman(x, x * 2) == pytest.approx(1.0)


def test_roc_auc_perfect_separation() -> None:
    prob = np.array([0.1, 0.2, 0.8, 0.9])
    target = np.array([0.0, 0.0, 1.0, 1.0])
    assert roc_auc(prob, target) == pytest.approx(1.0)


def test_scenario_generator_is_reproducible() -> None:
    a = ScenarioGenerator(seed=7).sample()
    b = ScenarioGenerator(seed=7).sample()
    assert [u.id for u in a.uavs] == [u.id for u in b.uavs]
    assert [t.id for t in a.tasks] == [t.id for t in b.tasks]


def test_config_defaults_are_sane() -> None:
    cfg = MPNNConfig()
    assert cfg.weights.energy >= 0
    assert cfg.min_battery_reserve == pytest.approx(0.2)
    assert cfg.max_uavs >= 1


# ── 7. torch 相关（环境未装则跳过） ────────────────────

def test_network_forward_shapes() -> None:
    torch = pytest.importorskip("torch")
    from src.mpnn.model.network import CostAwareMPNN

    model = CostAwareMPNN(hidden_dim=16, num_layers=2)
    out = model(
        uav_x=torch.randn(3, UAV_FEATURE_DIM),
        task_x=torch.randn(4, TASK_FEATURE_DIM),
        edge_x=torch.randn(3, 4, EDGE_FEATURE_DIM),
        cost_vec=torch.rand(3, 4, 4),
    )
    assert out["success_prob"].shape == (3, 4)
    assert out["energy_norm"].shape == (3, 4)
    assert bool((out["energy_norm"] >= 0).all())


def test_bundled_model_and_cost_consistency(client: TestClient, monkeypatch) -> None:
    monkeypatch.delenv("UAV_MPNN_ENGINE", raising=False)
    monkeypatch.delenv("UAV_MPNN_MODEL_PATH", raising=False)
    data = client.post(
        "/api/v1/mpnn/score-matrix", json={**NODE_ALLOCATE_BODY, "include_pairs": True}
    ).json()
    assert data["engine"] == "cost-aware-mpnn"
    assert len(data["assignments"]) == 2
    for a in data["assignments"]:
        pair = next(p for p in data["pairs"]
                    if p["uav_id"] == a["uav_id"] and p["task_id"] == a["task_id"])
        expected = 0.35 * pair["energy_wh"] / 100 + 0.25 * pair["duration_s"] / 600
        expected += 0.2 * (pair["risk"] + pair["capability_gap"])
        assert a["cost"] == pytest.approx(expected, abs=5e-6)


def test_predicted_energy_guard_and_masked_messages() -> None:
    pipe = MPNNPipeline(MPNNConfig())
    uavs = [make_uav("u", max_payload=2, battery=250)]
    tasks = [make_task("heavy", 950, 0, payload_weight=2)]
    graph, pred = pipe.score(uavs, tasks)
    assert graph.costs.energy_wh[0, 0] < 200 < pred.energy_wh[0, 0]
    assert not graph.feasible[0, 0]
    assert not pipe.plan_from(graph, pred).assignments
    _, extra = pipe.score(uavs, [*tasks, make_task("overload", payload_weight=9)])
    assert extra.success_prob[0, 0] == pytest.approx(pred.success_prob[0, 0], abs=1e-6)


def test_weights_are_request_local() -> None:
    from src.mpnn import PipelineOptions

    cfg = MPNNConfig()
    uavs, tasks = [make_uav("u")], [make_task("t")]
    original = MPNNPipeline(cfg).score(uavs, tasks)[1].utility
    opts = PipelineOptions.from_params({"weights": {"energy": 0}})
    assert MPNNPipeline(cfg, options=opts).score(uavs, tasks)[1].utility > original
    assert cfg.weights.energy == 0.35
