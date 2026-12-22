"""Node ↔ Python 对接契约测试

真值来源是 Node 分支（`feat/node-backend`）：
- `node-backend/README.md` 里 `POST /api/v1/nl/parse` 的 `request` 字段 —— 声明为
  「可直接 POST 给 Python /api/v1/paths/solve 的请求体（全 snake_case）」；
- `node-backend/src/clients/python-backend/client.ts` 里写死的 4 条路径。

这里的 payload 一律照抄 Node 的形状（含 `status` / `time_limit: null` / `params: null`
等 Node 一定会带的键），用来锁住"Node 发的东西 Python 必须能收"。
"""

import pytest
from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app, raise_server_exceptions=False)

SOLVE_URL = "/api/v1/paths/solve"
ALLOCATE_URL = "/api/v1/tasks/allocate"
EVALUATE_URL = "/api/v1/adaptability/evaluate"
PLAN_URL = "/api/v1/paths/plan"
RISK_URL = "/api/v1/risk/assess"


# ── Node 侧 payload 构造：字段与 node ResourceRepo / NlIntentService 输出一致 ──

def _uav(i: int, x: float, *, speed: float = 10.0, battery: float = 1000.0,
         max_payload: float = 5.0) -> dict:
    return {
        "id": f"uav-{i}",
        "position": {"x": x, "y": 0.0, "z": 0.0},
        "speed": speed,
        "max_payload": max_payload,
        "battery": battery,
        "status": "idle",
    }


def _task(i: int, x: float, *, priority: str = "medium",
          payload_weight: float = 1.0, time_limit: float | None = None) -> dict:
    return {
        "id": f"task-{i}",
        "position": {"x": x, "y": 0.0, "z": 0.0},
        "priority": priority,
        "payload_weight": payload_weight,
        "time_limit": time_limit,
    }


def _station(i: int, x: float) -> dict:
    return {"id": f"st-{i}", "position": {"x": x, "y": 0.0, "z": 0.0},
            "power": 5000.0, "slots": 1}


def _scenario(**over) -> dict:
    """Node 的 ScenarioDescriptor —— 9 个键全在，未识别的是 null"""
    base = {
        "access_mode": None,
        "return_mode": None,
        "cooperative": None,
        "has_dependencies": None,
        "time_windows": None,
        "priority_mix": None,
        "heterogeneous": None,
        "charging": None,
        "time_budget_ms": None,
    }
    base.update(over)
    return base


def _solve_payload(uavs, tasks, stations=None, scenario=None, params=None) -> dict:
    return {
        "uavs": uavs,
        "tasks": tasks,
        "stations": stations or [],
        "scenario": scenario if scenario is not None else _scenario(),
        "params": params,
    }


# ── /paths/solve ────────────────────────────────────────────────

def test_solve_accepts_node_payload_single_mode():
    """Node README 示例：5 个巡检点、就近机巢、2 秒预算 → 一对一指派走 R1"""
    payload = _solve_payload(
        uavs=[_uav(i, 0.0) for i in range(5)],
        tasks=[_task(i, 10.0 + i) for i in range(5)],
        scenario=_scenario(access_mode="single", return_mode="nest",
                           cooperative=False, has_dependencies=False,
                           time_budget_ms=2000.0),
    )

    resp = client.post(SOLVE_URL, json=payload)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["algorithm_used"] == "hungarian"
    assert len(body["allocations"]) == 5
    assert body["unassigned_tasks"] == []
    assert body["strategy_report"]["rule"]["id"] == "R1"
    # 回程代价未计入须显式告知调用方
    assert any("回程" in w for w in body["strategy_report"]["warnings"])


def test_solve_derives_scenario_when_all_null():
    """全部 null（Node 未识别）时由 Python normalize() 推导，而不是报错"""
    payload = _solve_payload(
        uavs=[_uav(0, 0.0), _uav(1, 50.0)],
        tasks=[_task(0, 10.0), _task(1, 20.0), _task(2, 30.0)],
    )

    resp = client.post(SOLVE_URL, json=payload)

    assert resp.status_code == 200, resp.text
    report = resp.json()["strategy_report"]
    # 2 机 3 任务 → 一机多目标
    assert report["scenario"]["access_mode"] == "multi"
    assert "access_mode" in report["inferred_fields"]
    assert report["scenario"]["return_mode"] == "open"


def test_solve_multi_mode_with_stations_returns_recharge_plans():
    """charging=true + stations 非空 → R3，CW/DE 挂能量层并回补给计划"""
    payload = _solve_payload(
        uavs=[_uav(0, 0.0, battery=120.0), _uav(1, 100.0, battery=120.0)],
        tasks=[_task(0, 300.0), _task(1, 400.0), _task(2, 500.0)],
        stations=[_station(0, 200.0), _station(1, 450.0)],
        scenario=_scenario(access_mode="multi", charging=True),
        params={"energy_per_meter": 0.1, "seed": 0, "pop_size": 8, "generations": 5},
    )

    resp = client.post(SOLVE_URL, json=payload)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["strategy_report"]["rule"]["id"] == "R3"
    assert body["recharge_plans"], "含充电站时必须回补给计划"
    assert body["strategy_report"]["scenario"]["charging"] is True


def test_solve_downgrades_on_small_time_budget():
    """time_budget_ms < 1000 → R4 只跑 CW，报告标记降级"""
    payload = _solve_payload(
        uavs=[_uav(0, 0.0)],
        tasks=[_task(0, 10.0), _task(1, 20.0)],
        scenario=_scenario(access_mode="multi", time_budget_ms=500.0),
    )

    resp = client.post(SOLVE_URL, json=payload)

    assert resp.status_code == 200, resp.text
    report = resp.json()["strategy_report"]
    assert report["rule"]["id"] == "R4"
    assert report["pipeline_degraded"] is True
    assert [s["algorithm"] for s in report["stages"]] == ["cw"]


@pytest.mark.parametrize(
    ("over", "fragment"),
    [
        ({"cooperative": True}, "协同"),
        ({"has_dependencies": True}, "依赖"),
        ({"time_budget_ms": -1}, "time_budget_ms"),
    ],
    ids=["cooperative", "dependencies", "negative-budget"],
)
def test_solve_rejects_unsupported_scenario_with_400(over: dict, fragment: str):
    """Node 侧会前置拦截，但 Python 也必须是 400 而不是 500"""
    payload = _solve_payload(
        uavs=[_uav(0, 0.0)],
        tasks=[_task(0, 10.0)],
        scenario=_scenario(**over),
    )

    resp = client.post(SOLVE_URL, json=payload)

    assert resp.status_code == 400
    assert fragment in resp.json()["detail"]


def test_solve_rejects_empty_uavs():
    """Node README 记录的约束：uavs 为空转发过来必须被拒（422），不能当成无解"""
    payload = _solve_payload(uavs=[], tasks=[_task(0, 10.0)])

    resp = client.post(SOLVE_URL, json=payload)

    assert resp.status_code == 422


def test_solve_heterogeneous_prunes_infeasible_payload():
    """异构场景下超载任务被预过滤进 unassigned，而不是塞给装不下的机"""
    payload = _solve_payload(
        uavs=[_uav(0, 0.0, max_payload=1.0), _uav(1, 10.0, max_payload=1.0)],
        tasks=[_task(0, 20.0, payload_weight=1.0), _task(1, 30.0, payload_weight=5.0)],
        scenario=_scenario(heterogeneous=True),
    )

    resp = client.post(SOLVE_URL, json=payload)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["unassigned_tasks"] == ["task-1"]
    assert any("预过滤" in w for w in body["strategy_report"]["warnings"])


# ── 落库路径（本分支特有：Node 分支的 /solve 不落库）────────────────

def test_solve_persists_run_like_allocate(monkeypatch):
    """UAV_REPOSITORY_BACKEND=db 时 /solve 与 /allocate 口径一致地写 allocation_runs"""

    class _FakeRepo:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def save_run(self, **kwargs) -> str:
            self.calls.append(kwargs)
            return "fake-run-id"

    repo = _FakeRepo()
    monkeypatch.setattr("src.api.v1.endpoints.route_planning.result_repo", lambda _name: repo)

    resp = client.post(SOLVE_URL, json=_solve_payload(
        uavs=[_uav(0, 0.0)],
        tasks=[_task(0, 10.0), _task(1, 20.0)],
    ))

    assert resp.status_code == 200, resp.text
    assert len(repo.calls) == 1
    saved = repo.calls[0]
    assert saved["algorithm"] == resp.json()["algorithm_used"]
    assert saved["uav_count"] == 1
    assert saved["task_count"] == 2
    assert len(saved["allocations"]) == 2
    assert saved["duration_ms"] > 0


# ── /tasks/allocate（Node client.allocateTasks 的路径）─────────────

def test_allocate_accepts_stations_and_energy_params():
    payload = {
        "uavs": [_uav(0, 0.0, battery=120.0), _uav(1, 100.0, battery=120.0)],
        "tasks": [_task(0, 300.0), _task(1, 400.0)],
        "algorithm": "cw",
        "params": {"seed": 0},
        "stations": [_station(0, 200.0), _station(1, 350.0)],
        "sigma": 10.0,
        "energy_strategy": "greedy",
    }

    resp = client.post(ALLOCATE_URL, json=payload)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["algorithm_used"] == "cw"
    assert body["recharge_plans"]


def test_allocate_rejects_bad_energy_strategy():
    payload = {
        "uavs": [_uav(0, 0.0)],
        "tasks": [_task(0, 10.0)],
        "algorithm": "cw",
        "stations": [_station(0, 5.0)],
        "energy_strategy": "magic",
    }

    resp = client.post(ALLOCATE_URL, json=payload)

    assert resp.status_code == 400
    assert "energy_strategy" in resp.json()["detail"]


# ── /adaptability/evaluate（Node client.evaluateAdaptability 的路径）──

def test_evaluate_accepts_inline_uav_without_server_side_record():
    """Node 的机型在自己的库里，Python 内存后端必然查不到 —— 内联 uav 必须可用"""
    payload = {
        "uav": _uav(0, 0.0),
        "task": _task(0, 100.0),
        "min_battery_reserve": 0.2,
    }

    resp = client.post(EVALUATE_URL, json=payload)

    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["uav_id"] == "uav-0"
    assert result["task_id"] == "task-0"
    assert result["capable"] is True


def test_evaluate_still_resolves_uav_id_when_registered():
    """向后兼容：只给 uav_id 时仍走查库（先注册，坐标用 Node 的 position 形状）"""
    reg = client.post("/api/v1/uavs", json={**_uav(99, 0.0)})
    assert reg.status_code in (200, 201), reg.text

    resp = client.post(
        EVALUATE_URL,
        json={"uav_id": "uav-99", "task": _task(0, 50.0)},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["uav_id"] == "uav-99"


def test_register_uav_accepts_both_position_shapes():
    """Node 传 position{x,y,z}；旧的平铺 x/y 写法不能被打破"""
    nested = client.post("/api/v1/uavs", json=_uav(90, 5.0))
    flat = client.post("/api/v1/uavs", json={
        "id": "uav-91", "x": 5.0, "y": 0.0, "z": 0.0,
        "speed": 10.0, "max_payload": 5.0, "battery": 1000.0,
    })

    assert nested.status_code == 200, nested.text
    assert nested.json()["uav"]["position"] == {"x": 5.0, "y": 0.0, "z": 0.0}
    assert flat.status_code == 200, flat.text


def test_evaluate_rejects_id_conflict():
    payload = {
        "uav_id": "uav-other",
        "uav": _uav(0, 0.0),
        "task": _task(0, 10.0),
    }

    resp = client.post(EVALUATE_URL, json=payload)

    assert resp.status_code == 400
    assert "不一致" in resp.json()["detail"]


def test_evaluate_requires_some_uav_source():
    resp = client.post(EVALUATE_URL, json={"task": _task(0, 10.0)})

    assert resp.status_code == 422


# ── /paths/plan、/risk/assess（Node client 的另两条路径）────────────

def test_plan_path_accepts_node_shaped_payload():
    payload = {
        "uav_id": "uav-0",
        "task_id": "task-0",
        "start": {"x": 0.0, "y": 0.0, "z": 0.0},
        "goal": {"x": 20.0, "y": 20.0, "z": 0.0},
        "obstacles": [],
        "speed": 10.0,
        "algorithm": "astar",
        "params": None,
    }

    resp = client.post(PLAN_URL, json=payload)

    assert resp.status_code == 200, resp.text
    assert resp.json()["plan"]["waypoints"]


def test_plan_path_tolerates_duplicate_kwargs_between_params_and_top_level():
    """params 里带同名键（grid_resolution/bounds）时不能 500

    Node client.planPath 转发的是一份自由 dict，很容易把 grid_resolution
    同时写进顶层和 params —— 旧实现会 ** 展开两次触 TypeError → 500。
    """
    payload = {
        "uav_id": "uav-0",
        "task_id": "task-0",
        "start": {"x": 0.0, "y": 0.0, "z": 0.0},
        "goal": {"x": 20.0, "y": 20.0, "z": 0.0},
        "obstacles": [],
        "algorithm": "astar",
        "grid_resolution": 2.0,
        "params": {"grid_resolution": 5.0, "search_margin": 20.0},
    }

    resp = client.post(PLAN_URL, json=payload)

    assert resp.status_code == 200, resp.text
    assert resp.json()["plan"]["waypoints"]


def test_assess_risk_accepts_node_shaped_payload():
    payload = {
        "uav": _uav(0, 0.0),
        "task": _task(0, 100.0),
        "obstacles": [],
        "weather_factor": 0.3,
    }

    resp = client.post(RISK_URL, json=payload)

    assert resp.status_code == 200, resp.text
    assert 0.0 <= resp.json()["assessment"]["overall_score"] <= 1.0


def test_health_matches_node_expectation():
    resp = client.get("/api/v1/health")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# ── 路由面：只暴露 6 大业务模块 ─────────────────────────────────

def test_only_six_business_modules_are_exposed():
    """空域建模与统筹求解不单独占栏目

    - 空域建模结果只落库（`airspace_*`），不对外开 HTTP 接口；
    - 统筹求解并入 ⑤ 航线规划，路径是 `/paths/solve` 而不是 `/tasks/solve`。
    """
    paths = set(app.openapi()["paths"])

    assert "/api/v1/paths/solve" in paths
    assert "/api/v1/tasks/solve" not in paths
    assert not [p for p in paths if p.startswith("/api/v1/airspace")]


def test_plan_with_model_id_needs_db_backend():
    """带 model_id 走库里的空域模型；内存后端必须 503 说明原因，而不是空结果"""
    payload = {
        "uav_id": "uav-0",
        "task_id": "task-0",
        "start": {"x": 0.0, "y": 0.0, "z": 8.0},
        "goal": {"x": 100.0, "y": 0.0, "z": 8.0},
        "model_id": "lhasa_osm_v2",
        "flight_altitude": 8.0,
    }

    resp = client.post(PLAN_URL, json=payload)

    assert resp.status_code == 503, resp.text
    assert "空域模型需要数据库后端" in resp.json()["detail"]
