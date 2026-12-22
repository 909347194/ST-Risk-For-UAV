"""统筹求解测试 — 场景识别 / 路由 / 管道 / API"""

import pytest

from src.domain.models import UAV, Task, Position
from src.schemas.strategy import ScenarioDescriptor, SolveRequest, SolveResponse, StrategyReport, StageOut
from src.schemas.task_allocation import UAVRechargePlanOut


def test_scenario_descriptor_defaults():
    s = ScenarioDescriptor()
    assert s.access_mode is None and s.cooperative is None and s.time_budget_ms is None


def test_solve_request_requires_uavs_and_tasks():
    uav = UAV(id="uav-0", position=Position(x=0, y=0), speed=10.0, max_payload=5.0, battery=100.0)
    task = Task(id="task-0", position=Position(x=10, y=0), payload_weight=1.0)
    req = SolveRequest(uavs=[uav], tasks=[task])
    assert req.stations == [] and req.scenario is None
    with pytest.raises(Exception):
        SolveRequest(uavs=[], tasks=[task])


def test_strategy_report_defaults():
    r = StrategyReport(scenario=ScenarioDescriptor(), rule={"id": "R1"})
    assert r.inferred_fields == [] and r.stages == [] and r.pipeline_degraded is False


def test_solve_response_shape():
    r = SolveResponse(
        allocations=[], unassigned_tasks=["task-9"], algorithm_used="hungarian",
        strategy_report=StrategyReport(scenario=ScenarioDescriptor(), rule={"id": "R1"}),
    )
    assert r.recharge_plans == [] and r.unassigned_tasks == ["task-9"]


# ── 场景归一化与校验 ──

from src.services.strategy.router import normalize, BUDGET_DOWNGRADE_MS
from src.domain.models import ChargingStation
from src.domain.enums import TaskPriority


def _uav(x: float, uid: str = "uav-0", battery: float = 100.0, payload: float = 5.0) -> UAV:
    return UAV(id=uid, position=Position(x=x, y=0), speed=10.0, max_payload=payload, battery=battery)


def _task(x: float, tid: str = "task-0", pw: float = 1.0, priority: str = "medium") -> Task:
    return Task(id=tid, position=Position(x=x, y=10), payload_weight=pw, priority=TaskPriority(priority))


def test_normalize_infers_access_mode_and_charging():
    uavs = [_uav(0), _uav(100, "uav-1")]
    tasks = [_task(10), _task(90, "task-1"), _task(200, "task-2")]
    stations = [ChargingStation(id="S", position=Position(x=50, y=0), power=700.0)]
    s, inferred, warnings = normalize(uavs, tasks, stations, None)
    assert s.access_mode == "multi" and "access_mode" in inferred
    assert s.charging is True and "charging" in inferred
    assert s.return_mode == "open" and warnings == []


def test_normalize_rejects_cooperative_and_dependencies():
    uavs = [_uav(0)]
    tasks = [_task(10)]
    with pytest.raises(ValueError, match="协同"):
        normalize(uavs, tasks, [], ScenarioDescriptor(cooperative=True))
    with pytest.raises(ValueError, match="依赖"):
        normalize(uavs, tasks, [], ScenarioDescriptor(has_dependencies=True))
    with pytest.raises(ValueError, match="time_budget_ms"):
        normalize(uavs, tasks, [], ScenarioDescriptor(time_budget_ms=0.0))


def test_normalize_charging_mismatch_warns_and_uses_data():
    uavs = [_uav(0)]
    tasks = [_task(10)]
    s, inferred, warnings = normalize(uavs, tasks, [], ScenarioDescriptor(charging=True))
    assert s.charging is False and "charging" in inferred
    assert any("不一致" in w for w in warnings)


def test_normalize_return_mode_warns():
    uavs = [_uav(0)]
    tasks = [_task(10)]
    s, _, warnings = normalize(uavs, tasks, [], ScenarioDescriptor(return_mode="depot"))
    assert s.return_mode == "depot"
    assert any("回程预留电量" in w for w in warnings)


def test_normalize_infers_heterogeneous_and_priority_mix():
    uavs = [_uav(0, battery=100.0), _uav(100, "uav-1", battery=50.0)]
    tasks = [_task(10, priority="low"), _task(90, "task-1", priority="high")]
    s, inferred, _ = normalize(uavs, tasks, [], None)
    assert s.heterogeneous is True and "heterogeneous" in inferred
    assert s.priority_mix is True and "priority_mix" in inferred


def test_budget_constant():
    assert BUDGET_DOWNGRADE_MS == 1000.0


# ── 规则表路由 ──

from src.services.strategy.router import route_legacy as route


def test_route_r1_single_access():
    s = ScenarioDescriptor(access_mode="single")
    p = route(s, [])
    assert p.rule_id == "R1"
    assert [st["algorithm"] for st in p.stages] == ["hungarian"]
    assert p.downgraded is False


def test_route_r1_heterogeneous_purpose():
    s = ScenarioDescriptor(access_mode="single", heterogeneous=True)
    p = route(s, [])
    assert "预过滤" in p.stages[0]["purpose"]


def test_route_r2_multi_without_stations():
    s = ScenarioDescriptor(access_mode="multi")
    p = route(s, [])
    assert p.rule_id == "R2"
    assert [st["algorithm"] for st in p.stages] == ["cw", "de"]


def test_route_r3_multi_with_stations():
    s = ScenarioDescriptor(access_mode="multi", charging=True)
    station = ChargingStation(id="S", position=Position(x=50, y=0), power=700.0)
    p = route(s, [station])
    assert p.rule_id == "R3"
    assert [st["algorithm"] for st in p.stages] == ["cw", "de"]
    assert any("充电" in st["purpose"] for st in p.stages)


def test_route_r4_budget_downgrade():
    s = ScenarioDescriptor(access_mode="multi", time_budget_ms=1.0)
    p = route(s, [])
    assert p.rule_id == "R4"
    assert [st["algorithm"] for st in p.stages] == ["cw"]
    assert p.downgraded is True


def test_route_budget_threshold_override():
    s = ScenarioDescriptor(access_mode="multi", time_budget_ms=500.0)
    p = route(s, [], params={"budget_downgrade_ms": 400.0})
    assert p.rule_id == "R2"  # 500 >= 400 → 不降级
    p2 = route(s, [], params={"budget_downgrade_ms": 600.0})
    assert p2.rule_id == "R4"  # 500 < 600 → 降级


# ── 管道执行 ──

import src.services.strategy.pipeline as pipeline_mod


def _spy_get_algorithm(monkeypatch):
    """替换 pipeline 模块内的 get_algorithm,记录调用并委托真实实现"""
    from src.algorithms import get_algorithm as real_get, AlgorithmCategory

    calls = []

    def spy(category, name):
        fn = real_get(category, name)

        def wrapped(*args, **kwargs):
            calls.append({"name": name, "args": args, "kwargs": kwargs})
            return fn(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(pipeline_mod, "get_algorithm", spy)
    return calls


def test_pipeline_multi_runs_cw_then_de_with_warm_start(monkeypatch):
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [_uav(0), _uav(100, "uav-1")]
    tasks = [_task(10), _task(90, "task-1"), _task(200, "task-2"), _task(300, "task-3")]
    allocations, unassigned, plans, report, algo = pipeline_mod.run_legacy(
        uavs, tasks, [], ScenarioDescriptor(access_mode="multi"), None
    )
    assert algo == "de"
    assert [c["name"] for c in calls] == ["cw", "de"]
    assert report.rule["id"] == "R2"
    assert [s.algorithm for s in report.stages] == ["cw", "de"]
    assert len(allocations) == 4 and unassigned == []
    de_kwargs = calls[1]["kwargs"]
    assert "warm_start" in de_kwargs
    assert len(de_kwargs["warm_start"]) == 4
    assert set(de_kwargs["warm_start"]) <= {0, 1}
    assert de_kwargs["stations"] == []


def test_pipeline_single_heterogeneous_prefilters(monkeypatch):
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [_uav(0, payload=5.0), _uav(100, "uav-1", payload=5.0)]
    tasks = [_task(10, pw=10.0), _task(90, "task-1", pw=1.0)]  # task-0 载荷超限,两机均不可行
    allocations, unassigned, plans, report, algo = pipeline_mod.run_legacy(
        uavs, tasks, [], ScenarioDescriptor(access_mode="single", heterogeneous=True), None
    )
    assert algo == "hungarian"
    assert "task-0" in unassigned
    hungarian_kwargs = calls[0]["kwargs"]
    matrix = hungarian_kwargs["cost_matrix"]
    # task-0 已在调用前剔除 → 注入矩阵只剩 task-1 一列且代价有限
    assert len(matrix) == 2 and len(matrix[0]) == 1
    assert all(row[0] != float("inf") for row in matrix)


def test_pipeline_single_heterogeneous_drops_useless_uav(monkeypatch):
    """全 INF 的 UAV 行被预过滤剔除(不传给 hungarian),避免空指派"""
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [_uav(0, payload=0.5), _uav(100, "uav-1", payload=5.0)]
    tasks = [_task(10, pw=3.0), _task(90, "task-1", pw=3.0)]  # uav-0 载荷不足,两任务均不可行
    allocations, unassigned, plans, report, algo = pipeline_mod.run_legacy(
        uavs, tasks, [], ScenarioDescriptor(access_mode="single", heterogeneous=True), None
    )
    assert algo == "hungarian"
    # 无用机整行剔除:仅 uav-1 参与指派,注入矩阵 1×2
    hungarian_call = calls[0]
    assert len(hungarian_call["args"][0]) == 1
    assert hungarian_call["args"][0][0].id == "uav-1"
    matrix = hungarian_call["kwargs"]["cost_matrix"]
    assert len(matrix) == 1 and len(matrix[0]) == 2
    # uav-0 不出现在任何指派中;有用机正常获得指派
    assert allocations
    assert all(a.uav_id == "uav-1" for a in allocations)
    # 一对一匹配:1 机只能取 1 任务,另一任务如实进入 unassigned
    assert len(unassigned) == 1


def test_pipeline_single_heterogeneous_partial_matching(monkeypatch):
    """无完美匹配但存在可行对(Hall 缺口)→ 贪心回退给出部分分配而非空结果"""
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [
        _uav(0, payload=3.0),
        _uav(100, "uav-1", payload=1.5),
        _uav(200, "uav-2", payload=1.5),
    ]
    tasks = [
        _task(10, pw=2.0, priority="low"),      # 仅 uav-0 可行
        _task(20, "task-1", pw=2.0, priority="low"),  # 仅 uav-0 可行
        _task(110, "task-2", pw=1.0, priority="low"),  # 全部可行
    ]
    allocations, unassigned, plans, report, algo = pipeline_mod.run_legacy(
        uavs, tasks, [], ScenarioDescriptor(access_mode="single", heterogeneous=True), None
    )
    assert algo == "hungarian"
    assert [c["name"] for c in calls] == ["hungarian"]  # hungarian 确被调用
    assert allocations  # 非空: 回退给出可行部分分配
    assert {a.task_id for a in allocations} == {"task-0", "task-2"}
    assert {a.uav_id for a in allocations} <= {"uav-0", "uav-1", "uav-2"}
    assert "task-1" in unassigned  # 唯一可行 UAV 已被占用 → 如实未分配
    by_task = {a.task_id: a.uav_id for a in allocations}
    assert by_task == {"task-0": "uav-0", "task-2": "uav-1"}  # 贪心取最便宜未用可行机


def test_pipeline_budget_downgrades_to_cw_only(monkeypatch):
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [_uav(0), _uav(100, "uav-1")]
    tasks = [_task(10), _task(90, "task-1"), _task(200, "task-2")]
    allocations, unassigned, plans, report, algo = pipeline_mod.run_legacy(
        uavs, tasks, [],
        ScenarioDescriptor(access_mode="multi", time_budget_ms=1.0), None,
    )
    assert [c["name"] for c in calls] == ["cw"]
    assert report.pipeline_degraded is True and report.rule["id"] == "R4"
    assert algo == "cw"


def test_pipeline_de_failure_degrades_to_cw(monkeypatch):
    from src.algorithms import get_algorithm as real_get, AlgorithmCategory

    def spy(category, name):
        fn = real_get(category, name)

        def wrapped(*args, **kwargs):
            if name == "de":
                raise ValueError("模拟 DE 失败")
            return fn(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(pipeline_mod, "get_algorithm", spy)
    uavs = [_uav(0), _uav(100, "uav-1")]
    tasks = [_task(10), _task(90, "task-1"), _task(200, "task-2")]
    allocations, unassigned, plans, report, algo = pipeline_mod.run_legacy(
        uavs, tasks, [], ScenarioDescriptor(access_mode="multi"), None
    )
    assert algo == "cw"
    assert report.pipeline_degraded is True
    assert any("降级" in w for w in report.warnings)
    assert len(allocations) == 3


def test_pipeline_cw_failure_raises(monkeypatch):
    from src.algorithms import get_algorithm as real_get

    def spy(category, name):
        fn = real_get(category, name)

        def wrapped(*args, **kwargs):
            if name == "cw":
                raise ValueError("模拟 CW 失败")
            return fn(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(pipeline_mod, "get_algorithm", spy)
    uavs = [_uav(0), _uav(100, "uav-1")]
    tasks = [_task(10), _task(90, "task-1")]
    with pytest.raises(ValueError, match="cw"):
        pipeline_mod.run_legacy(uavs, tasks, [], ScenarioDescriptor(access_mode="multi"), None)


def test_pipeline_multi_with_stations_returns_plans(monkeypatch):
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [_uav(0)]
    tasks = [_task(400, "task-0")]
    stations = [ChargingStation(id="S", position=Position(x=200, y=0), power=700.0)]
    allocations, unassigned, plans, report, algo = pipeline_mod.run_legacy(
        uavs, tasks, stations, ScenarioDescriptor(access_mode="multi", charging=True), None
    )
    assert report.rule["id"] == "R3"
    assert plans != [] and plans[0].feasible is True
    assert [c["name"] for c in calls] == ["cw", "de"]


# ── API 级 ──

import asyncio

from httpx import ASGITransport, AsyncClient
from src.main import app
from src.services.strategy import solve


def _api(payload: dict):
    async def _call():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/api/v1/paths/solve", json=payload)
    return asyncio.run(_call())


def _solve_payload() -> dict:
    return {
        "uavs": [
            {"id": "uav-1", "position": {"x": 0, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
            {"id": "uav-2", "position": {"x": 100, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
        ],
        "tasks": [
            {"id": "task-1", "position": {"x": 400, "y": 0, "z": 0},
             "priority": "low", "payload_weight": 1.0},
            {"id": "task-2", "position": {"x": 900, "y": 0, "z": 0},
             "priority": "low", "payload_weight": 1.0},
            {"id": "task-3", "position": {"x": 1400, "y": 0, "z": 0},
             "priority": "low", "payload_weight": 1.0},
        ],
        "stations": [
            {"id": "S", "position": {"x": 650, "y": 0, "z": 0}, "power": 700.0},
        ],
        "scenario": {"access_mode": "multi", "charging": True},
    }


def test_solve_service_returns_full_response():
    from src.domain.models import UAV as U, Task as T, ChargingStation as CS
    uavs = [U(id="uav-1", position=Position(x=0, y=0), speed=10.0, max_payload=5.0, battery=200.0)]
    tasks = [T(id="task-1", position=Position(x=400, y=0), payload_weight=1.0, priority=TaskPriority("low"))]
    stations = [CS(id="S", position=Position(x=200, y=0), power=700.0)]
    resp = solve(uavs, tasks, stations=stations, scenario={"access_mode": "multi"})
    assert resp.strategy_report.rule["id"] == "R3"
    assert resp.algorithm_used == "mpnn_multi"
    assert resp.recharge_plans != []


def test_solve_api_multi_with_stations():
    r = _api(_solve_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["strategy_report"]["rule"]["id"] == "R3"
    assert len(body["strategy_report"]["stages"]) == 1
    assert body["recharge_plans"] != []


def test_solve_api_rejects_cooperative():
    payload = _solve_payload()
    payload["scenario"] = {"access_mode": "multi", "cooperative": True}
    r = _api(payload)
    assert r.status_code == 400, r.text
    assert "协同" in r.json()["detail"]


def test_solve_api_budget_keeps_mpnn():
    payload = _solve_payload()
    payload["scenario"] = {"access_mode": "multi", "time_budget_ms": 1.0}
    r = _api(payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["strategy_report"]["pipeline_degraded"] is False
    assert len(body["strategy_report"]["stages"]) == 1
