# 统筹解决器(场景驱动选型与执行)实现计划

> **端点变更（2026-11-17）**：统筹求解已并入 ⑤ 航线规划，路径改为 `POST /api/v1/paths/solve`；空域建模只落库，不对外暴露 HTTP 接口。下文涉及 `/tasks/solve` 的均为当时的实施记录。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增统筹解决器:AI Agent 传入场景参数,按规则表自动选型并执行管道(匈牙利 / CW→DE 热启动 / 能量层),返回最优方案与选型报告。

**Architecture:** 业务层 `services/strategy/` 实现规则表路由(router)+ 管道执行器(pipeline),经现有 registry 调用算法,不改求解器逻辑(hungarian 仅增加可选 cost_matrix 注入参数);新增 `POST /api/v1/tasks/solve` 供 Agent 调用,旧端点零改动。

**Tech Stack:** Python ≥ 3.12、pydantic v2、pytest(经 `uv run pytest`)。

**Spec:** `docs/superpowers/specs/2026-09-27-strategy-orchestrator-design.md`
**上游依据:** `docs/architecture/algorithms/task-allocation/算法选型思考.md`、`无人机分配场景全集.md`

## Global Constraints

- 工作目录:`apps/server/python-fastapi-backend`;所有命令先 `cd` 到此目录。
- 测试命令:`uv run pytest tests/<file>.py -v` / 全量 `uv run pytest tests/ -q`(当前基线 91 passed,不得回归)。
- 旧 `/tasks/allocate` 与所有既有测试零改动(除 Task 6 把 `_to_plan_out` 移到 schemas 后的 import 调整,行为不变)。
- 提交信息风格:`feat(python-api): …` / `fix(python-api): …` / `docs(python-api): …`。
- 常量:`BUDGET_DOWNGRADE_MS = 1000.0`,经 `params["budget_downgrade_ms"]` 覆盖。
- 拒绝语义:`cooperative=true` / `has_dependencies=true` → ValueError(→ 400);`return_mode=depot/nest` → 警告降级(200)。
- 降级语义:CW 阶段 ValueError → 400(带阶段上下文);DE 阶段 ValueError → 200 返回 CW 结果 + `pipeline_degraded=true`。
- 算法入口签名(经 registry 调用,勿改):`hungarian_allocate(uavs, tasks, cost_matrix=None, **kwargs)` 返回 2 元组;`clarke_wright_allocate` / `de_allocate` 返回 3 元组 `(allocations, unassigned, plans)`,均接受 `stations/sigma/energy_strategy`(de 另有 `warm_start`)。
- `scripts/`、`.postman/`、`postman/` 未跟踪,勿提交。

---

### Task 1: 场景与请求/响应 Schema

**Files:**
- Create: `src/schemas/strategy.py`
- Test: `tests/test_strategy.py`(新建)

**Interfaces:**
- Consumes:`src.domain.models`(UAV/Task/TaskAllocation/ChargingStation)、`src.schemas.task_allocation.UAVRechargePlanOut`
- Produces(后续任务依赖):
  - `ScenarioDescriptor(access_mode/return_mode/cooperative/has_dependencies/time_windows/priority_mix/heterogeneous/charging/time_budget_ms)` — 全部可缺省 None
  - `StageOut(algorithm, purpose, duration_ms)`;`StrategyReport(scenario, inferred_fields=[], rule={}, stages=[], warnings=[], pipeline_degraded=False, total_duration_ms=0.0)`
  - `SolveRequest(uavs≥1, tasks≥1, stations=[], scenario=None, params=None)`;`SolveResponse(allocations, unassigned_tasks, algorithm_used, recharge_plans=[], strategy_report)`

- [ ] **Step 1: 写失败测试** — `tests/test_strategy.py`:

```python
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
```

- [ ] **Step 2: 运行确认失败**

Run: `uv run pytest tests/test_strategy.py -v`
Expected: FAIL(ModuleNotFoundError)

- [ ] **Step 3: 写实现** — `src/schemas/strategy.py`:

```python
"""⑦ 统筹求解 — 场景描述与请求/响应"""

from typing import Literal

from pydantic import BaseModel, Field

from src.domain.models import UAV, Task, TaskAllocation, ChargingStation
from src.schemas.task_allocation import UAVRechargePlanOut


class ScenarioDescriptor(BaseModel):
    """AI Agent 推断的场景参数 — 全部可缺省,None 由统筹器按数据推导"""

    access_mode: Literal["single", "multi"] | None = None
    return_mode: Literal["open", "depot", "nest"] | None = None
    cooperative: bool | None = None
    has_dependencies: bool | None = None
    time_windows: bool | None = None
    priority_mix: bool | None = None
    heterogeneous: bool | None = None
    charging: bool | None = None
    time_budget_ms: float | None = None


class StageOut(BaseModel):
    """管道单阶段结果"""

    algorithm: str
    purpose: str
    duration_ms: float


class StrategyReport(BaseModel):
    """选型与执行报告"""

    scenario: ScenarioDescriptor
    inferred_fields: list[str] = Field(default_factory=list)
    rule: dict
    stages: list[StageOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    pipeline_degraded: bool = False
    total_duration_ms: float = 0.0


class SolveRequest(BaseModel):
    """统筹求解请求"""

    uavs: list[UAV] = Field(min_length=1, description="可用无人机列表")
    tasks: list[Task] = Field(min_length=1, description="待分配任务列表")
    stations: list[ChargingStation] = Field(default_factory=list, description="充电站列表")
    scenario: ScenarioDescriptor | None = Field(default=None, description="Agent 推断的场景参数,可整体缺省")
    params: dict | None = Field(default=None, description="覆盖算法参数")


class SolveResponse(BaseModel):
    """统筹求解响应 — 分配字段与 /tasks/allocate 对齐"""

    allocations: list[TaskAllocation]
    unassigned_tasks: list[str] = Field(default_factory=list)
    algorithm_used: str
    recharge_plans: list[UAVRechargePlanOut] = Field(default_factory=list)
    strategy_report: StrategyReport
```

- [ ] **Step 4: 运行确认通过**

Run: `uv run pytest tests/test_strategy.py -v`
Expected: PASS(4 passed)

- [ ] **Step 5: 提交**

```bash
git add src/schemas/strategy.py tests/test_strategy.py
git commit -m "feat(python-api): 统筹求解场景与请求/响应 Schema"
```

---

### Task 2: hungarian 可选 cost_matrix 注入

**Files:**
- Modify: `src/algorithms/task_allocation/hungarian.py`(签名 + 一处条件)
- Test: `tests/test_task_allocation.py`(追加)

**Interfaces:**
- Consumes: 现有 `_build_cost_matrix` / `_hungarian_solve`
- Produces: `hungarian_allocate(uavs, tasks, cost_matrix: list[list[float]] | None = None, **kwargs)` — 缺省行为与现状完全一致;外部矩阵 `len(uavs) × len(tasks)`(INF 表示不可行)

- [ ] **Step 1: 写失败测试** — `tests/test_task_allocation.py` 末尾追加:

```python
# ── hungarian 外部代价矩阵注入(统筹器能力预过滤用) ──

def test_hungarian_accepts_injected_cost_matrix():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    matrix = [
        [1.0, 1000.0],   # uav-0 必须去 task-0
        [1000.0, 1.0],   # uav-1 必须去 task-1
    ]
    allocations, unassigned = hungarian_allocate(uavs, tasks, cost_matrix=matrix)
    by_task = {a.task_id: a.uav_id for a in allocations}
    assert by_task == {"task-0": "uav-0", "task-1": "uav-1"}
    assert unassigned == []


def test_hungarian_injected_matrix_inf_pair_avoided():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    matrix = [
        [10.0, float("inf")],  # uav-0 不可达 task-1
        [100.0, 10.0],
    ]
    allocations, unassigned = hungarian_allocate(uavs, tasks, cost_matrix=matrix)
    by_task = {a.task_id: a.uav_id for a in allocations}
    assert by_task == {"task-0": "uav-0", "task-1": "uav-1"}  # INF 对被避开(有限代价对必被指派)
```

- [ ] **Step 2: 运行确认失败**

Run: `uv run pytest tests/test_task_allocation.py -k hungarian_injected -v`
Expected: FAIL(`hungarian_allocate` 不接受 cost_matrix)

- [ ] **Step 3: 写实现** — `hungarian.py` 的 `hungarian_allocate` 签名与矩阵构造行改为:

```python
def hungarian_allocate(
    uavs: list[UAV],
    tasks: list[Task],
    cost_matrix: list[list[float]] | None = None,
    **kwargs,
) -> tuple[list[TaskAllocation], list[str]]:
    """使用匈牙利算法进行任务分配

    cost_matrix: 可选外部代价矩阵 (len(uavs) × len(tasks)),缺省自建
    (距离 × 优先级权重)。统筹器经此注入能力预过滤矩阵,INF 表示不可行。
    """
    if not uavs or not tasks:
        return [], [t.id for t in tasks]

    if cost_matrix is None:
        cost_matrix = _build_cost_matrix(uavs, tasks)
    assignment = _hungarian_solve(cost_matrix)
```

函数其余部分原样不动。

- [ ] **Step 4: 运行确认通过**

Run: `uv run pytest tests/test_task_allocation.py -k "hungarian" -v`
Expected: PASS(新增 2 + 既有 hungarian 用例)

- [ ] **Step 5: 提交**

```bash
git add src/algorithms/task_allocation/hungarian.py tests/test_task_allocation.py
git commit -m "feat(python-api): hungarian 支持外部代价矩阵注入"
```

---

### Task 3: 场景归一化与校验(router.normalize)

**Files:**
- Create: `src/services/strategy/__init__.py`(空导出占位,Task 6 补全)
- Create: `src/services/strategy/router.py`(本任务先只含 normalize + 常量)
- Test: `tests/test_strategy.py`(追加)

**Interfaces:**
- Consumes: Task 1 的 `ScenarioDescriptor`
- Produces:
  - `BUDGET_DOWNGRADE_MS = 1000.0`
  - `normalize(uavs, tasks, stations, scenario: ScenarioDescriptor | None) -> tuple[ScenarioDescriptor, list[str], list[str]]` — 返回 (归一化场景, 被推导字段名, 警告);`cooperative`/`has_dependencies` 为 true 或 `time_budget_ms <= 0` 抛 ValueError

- [ ] **Step 1: 写失败测试** — `tests/test_strategy.py` 追加:

```python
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
    assert any("回程代价未计入" in w for w in warnings)


def test_normalize_infers_heterogeneous_and_priority_mix():
    uavs = [_uav(0, battery=100.0), _uav(100, "uav-1", battery=50.0)]
    tasks = [_task(10, priority="low"), _task(90, "task-1", priority="high")]
    s, inferred, _ = normalize(uavs, tasks, [], None)
    assert s.heterogeneous is True and "heterogeneous" in inferred
    assert s.priority_mix is True and "priority_mix" in inferred


def test_budget_constant():
    assert BUDGET_DOWNGRADE_MS == 1000.0
```

- [ ] **Step 2: 运行确认失败**

Run: `uv run pytest tests/test_strategy.py -k normalize -v`
Expected: FAIL(ModuleNotFoundError)

- [ ] **Step 3: 写实现** — `src/services/strategy/router.py`:

```python
"""统筹选型 — 场景归一化/校验 + 规则表路由"""

from src.domain.models import UAV, Task, ChargingStation
from src.schemas.strategy import ScenarioDescriptor

BUDGET_DOWNGRADE_MS = 1000.0  # 时间预算降级阈值 (ms)


def normalize(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list[ChargingStation],
    scenario: ScenarioDescriptor | None,
) -> tuple[ScenarioDescriptor, list[str], list[str]]:
    """校验并归一化场景 — 返回 (归一化场景, 被推导字段, 警告)

    cooperative / has_dependencies = true → ValueError(统筹器不支持);
    time_budget_ms <= 0 → ValueError。
    """
    scenario = scenario or ScenarioDescriptor()
    warnings: list[str] = []
    inferred: list[str] = []

    if scenario.cooperative:
        raise ValueError("统筹器当前不支持协同(多机同目标)维度")
    if scenario.has_dependencies:
        raise ValueError("统筹器当前不支持任务依赖维度")
    if scenario.time_budget_ms is not None and scenario.time_budget_ms <= 0:
        raise ValueError(f"time_budget_ms 必须 > 0，当前: {scenario.time_budget_ms}")

    if scenario.access_mode is None:
        scenario.access_mode = "single" if len(uavs) >= len(tasks) else "multi"
        inferred.append("access_mode")
    if scenario.return_mode is None:
        scenario.return_mode = "open"
        inferred.append("return_mode")
    if scenario.cooperative is None:
        scenario.cooperative = False
    if scenario.has_dependencies is None:
        scenario.has_dependencies = False
    if scenario.time_windows is None:
        scenario.time_windows = False
    if scenario.priority_mix is None:
        scenario.priority_mix = len({t.priority for t in tasks}) > 1
        inferred.append("priority_mix")
    if scenario.heterogeneous is None:
        scenario.heterogeneous = len({(u.speed, u.max_payload, u.battery) for u in uavs}) > 1
        inferred.append("heterogeneous")

    data_charging = bool(stations)
    if scenario.charging is None:
        scenario.charging = data_charging
        inferred.append("charging")
    elif scenario.charging != data_charging:
        scenario.charging = data_charging
        inferred.append("charging")
        warnings.append("charging 声明与数据不一致,已按数据修正")

    if scenario.return_mode in ("depot", "nest"):
        warnings.append("回程代价未计入,按开放路线求解")
    return scenario, inferred, warnings
```

`src/services/strategy/__init__.py` 本任务先写占位(单行 docstring),Task 6 补导出。

- [ ] **Step 4: 运行确认通过**

Run: `uv run pytest tests/test_strategy.py -k normalize -v`
Expected: PASS(6 passed)

- [ ] **Step 5: 提交**

```bash
git add src/services/strategy/__init__.py src/services/strategy/router.py tests/test_strategy.py
git commit -m "feat(python-api): 统筹场景归一化与校验"
```

---

### Task 4: 规则表路由(router.route)

**Files:**
- Modify: `src/services/strategy/router.py`(追加 Pipeline 与 route)
- Test: `tests/test_strategy.py`(追加)

**Interfaces:**
- Consumes: Task 3 的 `normalize` / `BUDGET_DOWNGRADE_MS`
- Produces:
  - `Pipeline(rule_id, stages: list[dict], rationale, condition, downgraded=False)`(dataclass;stage dict 形如 `{"algorithm": "cw", "purpose": "..."}`)
  - `route(scenario: ScenarioDescriptor, stations, params: dict | None = None) -> Pipeline` — R1(single→hungarian)、R2(multi 无站→cw,de)、R3(multi 有站→cw,de)、R4(预算 < 阈值→仅 cw,downgraded=True)

- [ ] **Step 1: 写失败测试** — `tests/test_strategy.py` 追加:

```python
# ── 规则表路由 ──

from src.services.strategy.router import route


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
```

- [ ] **Step 2: 运行确认失败**

Run: `uv run pytest tests/test_strategy.py -k route -v`
Expected: FAIL(`route` 不存在)

- [ ] **Step 3: 写实现** — `router.py` 追加:

```python
from dataclasses import dataclass, field


@dataclass
class Pipeline:
    """选型结果 — 管道定义"""

    rule_id: str
    stages: list[dict]          # [{algorithm, purpose}]
    rationale: str
    condition: str              # 报告用条件快照
    downgraded: bool = False


def route(
    scenario: ScenarioDescriptor,
    stations: list[ChargingStation],
    params: dict | None = None,
) -> Pipeline:
    """规则表路由 — 命中顺序即优先级(R1 → R2/R3 → R4 降级)"""
    params = params or {}
    downgrade_ms = float(params.get("budget_downgrade_ms", BUDGET_DOWNGRADE_MS))
    budget = scenario.time_budget_ms
    has_stations = bool(stations)

    if scenario.access_mode == "single":
        purpose = "指派精确解" + ("(异构能力预过滤)" if scenario.heterogeneous else "")
        return Pipeline(
            rule_id="R1",
            stages=[{"algorithm": "hungarian", "purpose": purpose}],
            rationale="指派问题有精确解,无需近似",
            condition=f"access_mode=single, heterogeneous={scenario.heterogeneous}",
        )

    cw_stage = {"algorithm": "cw", "purpose": "构造初始解" + ("(greedy 内层充电)" if has_stations else "")}
    de_stage = {"algorithm": "de", "purpose": "热启动优化" + ("(dp 内层充电)" if has_stations else "")}
    if budget is not None and budget < downgrade_ms:
        return Pipeline(
            rule_id="R4",
            stages=[cw_stage],
            rationale=f"时间预算 {budget}ms < 阈值 {downgrade_ms}ms,跳过进化优化",
            condition=f"access_mode=multi, time_budget_ms={budget} < {downgrade_ms}",
            downgraded=True,
        )
    rule_id = "R2" if not has_stations else "R3"
    rationale = "CW 秒级构造初始解,DE 热启动优化 deadline/负载均衡" + (
        ";含充电站,挂能量层" if has_stations else ""
    )
    return Pipeline(
        rule_id=rule_id,
        stages=[cw_stage, de_stage],
        rationale=rationale,
        condition=f"access_mode=multi, charging={has_stations}",
    )
```

- [ ] **Step 4: 运行确认通过**

Run: `uv run pytest tests/test_strategy.py -k route -v`
Expected: PASS(6 passed)

- [ ] **Step 5: 提交**

```bash
git add src/services/strategy/router.py tests/test_strategy.py
git commit -m "feat(python-api): 统筹规则表路由与时间预算降级"
```

---

### Task 5: 管道执行器(pipeline.run)

**Files:**
- Create: `src/services/strategy/pipeline.py`
- Test: `tests/test_strategy.py`(追加)

**Interfaces:**
- Consumes: Task 1 的 `ScenarioDescriptor/StageOut/StrategyReport`;Task 3/4 的 `normalize`/`route`/`Pipeline`;registry `get_algorithm(AlgorithmCategory.TASK_ALLOCATION, name)`;`_common.PRIORITY_WEIGHT`;`utils.distance`
- Produces:
  - `run(uavs, tasks, stations, scenario: ScenarioDescriptor | None, params: dict | None) -> tuple[list[TaskAllocation], list[str], list[RechargePlan], StrategyReport, str]` — (allocations, unassigned, plans, report, algorithm_used)
  - 内部助手 `_feasibility_matrix(uavs, tasks, params)`、`_drop_infeasible_tasks(tasks, matrix)`、`_allocations_to_individual(allocations, uavs, tasks)`

- [ ] **Step 1: 写失败测试** — `tests/test_strategy.py` 追加:

```python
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
    allocations, unassigned, plans, report, algo = pipeline_mod.run(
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
    allocations, unassigned, plans, report, algo = pipeline_mod.run(
        uavs, tasks, [], ScenarioDescriptor(access_mode="single", heterogeneous=True), None
    )
    assert algo == "hungarian"
    assert "task-0" in unassigned
    hungarian_kwargs = calls[0]["kwargs"]
    matrix = hungarian_kwargs["cost_matrix"]
    # task-0 已在调用前剔除 → 注入矩阵只剩 task-1 一列且代价有限
    assert len(matrix) == 2 and len(matrix[0]) == 1
    assert all(row[0] != float("inf") for row in matrix)


def test_pipeline_budget_downgrades_to_cw_only(monkeypatch):
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [_uav(0), _uav(100, "uav-1")]
    tasks = [_task(10), _task(90, "task-1"), _task(200, "task-2")]
    allocations, unassigned, plans, report, algo = pipeline_mod.run(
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
    allocations, unassigned, plans, report, algo = pipeline_mod.run(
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
        pipeline_mod.run(uavs, tasks, [], ScenarioDescriptor(access_mode="multi"), None)


def test_pipeline_multi_with_stations_returns_plans(monkeypatch):
    calls = _spy_get_algorithm(monkeypatch)
    uavs = [_uav(0)]
    tasks = [_task(400, "task-0")]
    stations = [ChargingStation(id="S", position=Position(x=200, y=0), power=700.0)]
    allocations, unassigned, plans, report, algo = pipeline_mod.run(
        uavs, tasks, stations, ScenarioDescriptor(access_mode="multi", charging=True), None
    )
    assert report.rule["id"] == "R3"
    assert plans != [] and plans[0].feasible is True
    assert [c["name"] for c in calls] == ["cw", "de"]
```

- [ ] **Step 2: 运行确认失败**

Run: `uv run pytest tests/test_strategy.py -k pipeline -v`
Expected: FAIL(ModuleNotFoundError)

- [ ] **Step 3: 写实现** — `src/services/strategy/pipeline.py`:

```python
"""统筹执行 — 管道执行器"""

import time

from src.domain.models import UAV, Task, ChargingStation, TaskAllocation
from src.algorithms import get_algorithm, AlgorithmCategory
from src.algorithms.task_allocation._common import PRIORITY_WEIGHT
from src.algorithms.task_allocation.energy import RechargePlan
from src.schemas.strategy import ScenarioDescriptor, StageOut, StrategyReport
from src.utils.utils import distance

from . import router
from .router import Pipeline


def _feasibility_matrix(uavs: list[UAV], tasks: list[Task], params: dict) -> list[list[float]]:
    """异构能力预过滤代价矩阵 — 不可行对置 INF(距离 × 优先级权重,与 hungarian 目标一致)"""
    energy_per_meter = float(params.get("energy_per_meter", 0.1))
    matrix = []
    for u in uavs:
        row = []
        for t in tasks:
            d = distance(u.position, t.position)
            range_ok = True if energy_per_meter <= 0 else d <= u.battery / energy_per_meter
            feasible = t.payload_weight <= u.max_payload and range_ok
            if feasible:
                row.append(d * PRIORITY_WEIGHT.get(t.priority.value, 1.0))
            else:
                row.append(float("inf"))
        matrix.append(row)
    return matrix


def _drop_infeasible_tasks(
    tasks: list[Task], matrix: list[list[float]]
) -> tuple[list[Task], list[list[float]], list[str]]:
    """剔除全部 UAV 均不可行的任务 — 返回 (剩余任务, 剩余矩阵列, 被剔除任务 id)"""
    keep_idx = [
        j for j in range(len(tasks))
        if not all(row[j] == float("inf") for row in matrix)
    ]
    dropped = [tasks[j].id for j in range(len(tasks)) if j not in keep_idx]
    remaining = [tasks[j] for j in keep_idx]
    reduced = [[row[j] for j in keep_idx] for row in matrix]
    return remaining, reduced, dropped


def _allocations_to_individual(
    allocations: list[TaskAllocation], uavs: list[UAV], tasks: list[Task]
) -> list[int]:
    """CW 阶段 allocations → DE warm_start 个体: gene[tid] = uav_idx"""
    uav_idx = {u.id: i for i, u in enumerate(uavs)}
    task_idx = {t.id: j for j, t in enumerate(tasks)}
    gene = [0] * len(tasks)
    for a in allocations:
        gene[task_idx[a.task_id]] = uav_idx[a.uav_id]
    return gene


def run(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list[ChargingStation],
    scenario: ScenarioDescriptor | None,
    params: dict | None,
) -> tuple[list[TaskAllocation], list[str], list[RechargePlan], StrategyReport, str]:
    """执行管道 — 返回 (allocations, unassigned, plans, report, algorithm_used)

    阶段执行经 registry;CW 阶段 ValueError → 400 语义(向上抛,附阶段名);
    DE 阶段 ValueError → 降级返回 CW 结果(§6.5)。
    """
    scenario_norm, inferred, norm_warnings = router.normalize(uavs, tasks, stations, scenario)
    pipeline = router.route(scenario_norm, stations, params)

    t0 = time.perf_counter()
    stages_out: list[StageOut] = []
    warnings: list[str] = list(norm_warnings)
    prev_result = None
    algorithm_used = ""

    for stage in pipeline.stages:
        algo = stage["algorithm"]
        fn = get_algorithm(AlgorithmCategory.TASK_ALLOCATION, algo)
        kwargs = dict(params or {})
        kwargs.pop("budget_downgrade_ms", None)
        stage_tasks = tasks
        extra_unassigned: list[str] = []

        if algo == "hungarian" and scenario_norm.heterogeneous:
            matrix = _feasibility_matrix(uavs, tasks, kwargs)
            stage_tasks, reduced, extra_unassigned = _drop_infeasible_tasks(tasks, matrix)
            kwargs["cost_matrix"] = reduced
        elif algo == "cw":
            kwargs["stations"] = stations
            kwargs.setdefault("energy_strategy", "greedy")
        elif algo == "de":
            kwargs["stations"] = stations
            kwargs.setdefault("energy_strategy", "dp")
            if prev_result is not None:
                kwargs["warm_start"] = _allocations_to_individual(prev_result[0], uavs, tasks)

        t_stage = time.perf_counter()
        try:
            result = fn(uavs, stage_tasks, **kwargs)
        except ValueError as e:
            if algo == "de" and prev_result is not None:
                warnings.append(f"de 阶段失败,已降级返回 cw 构造解: {e}")
                result = None
            else:
                raise ValueError(f"管道阶段 {algo} 执行失败: {e}") from e

        if result is not None:
            stages_out.append(
                StageOut(
                    algorithm=algo,
                    purpose=stage["purpose"],
                    duration_ms=round((time.perf_counter() - t_stage) * 1000, 2),
                )
            )
            if len(result) == 3:
                allocs, unassigned, plans = result
            else:
                allocs, unassigned, plans = result[0], result[1], []
            if algo == "hungarian" and extra_unassigned:
                unassigned = list(unassigned) + extra_unassigned
            prev_result = (allocs, unassigned, plans)
            algorithm_used = algo

    if prev_result is None:
        raise ValueError("管道未产生任何结果")

    allocs, unassigned, plans = prev_result
    degraded = pipeline.downgraded or len(stages_out) < len(pipeline.stages)
    report = StrategyReport(
        scenario=scenario_norm,
        inferred_fields=inferred,
        rule={
            "id": pipeline.rule_id,
            "condition": pipeline.condition,
            "pipeline": [s["algorithm"] for s in pipeline.stages],
            "rationale": pipeline.rationale,
        },
        stages=stages_out,
        warnings=warnings,
        pipeline_degraded=degraded,
        total_duration_ms=round((time.perf_counter() - t0) * 1000, 2),
    )
    return allocs, unassigned, plans, report, algorithm_used
```

> 注意:hungarian 分支里 `matrix` 变量只用于剔除后取 `reduced`;`_drop_infeasible_tasks` 内部已重建列,故直接传 `reduced`。若剔除后 `stage_tasks` 为空,hungarian 自身返回 `[], [t.id for t in tasks]` 空转(全部任务进入 unassigned,由 `extra_unassigned` 汇总),行为正确。

- [ ] **Step 4: 运行确认通过**

Run: `uv run pytest tests/test_strategy.py -k pipeline -v`
Expected: PASS(6 passed)

- [ ] **Step 5: 提交**

```bash
git add src/services/strategy/pipeline.py tests/test_strategy.py
git commit -m "feat(python-api): 统筹管道执行器(CW→DE 热启动/能力预过滤/降级)"
```

---

### Task 6: 服务层 + API 端点 + 路由注册

**Files:**
- Modify: `src/services/strategy/__init__.py`(补 solve 导出)
- Modify: `src/schemas/task_allocation.py`(把端点里的 `_to_plan_out` 上移为模块函数 `to_recharge_plan_out`)
- Modify: `src/api/v1/endpoints/task_allocation.py`(改用 schemas 里的映射函数,行为不变)
- Create: `src/api/v1/endpoints/strategy.py`
- Modify: `src/api/v1/api.py`(注册 strategy 路由)
- Test: `tests/test_strategy.py`(追加 API 级用例)

**Interfaces:**
- Consumes: Task 5 的 `pipeline.run`;Task 1 的 schemas
- Produces:
  - `services.strategy.solve(uavs, tasks, stations=None, scenario=None, params=None) -> SolveResponse`
  - `schemas.task_allocation.to_recharge_plan_out(plan) -> UAVRechargePlanOut`(鸭子类型,不 import RechargePlan 运行时类型)
  - 端点 `POST /api/v1/tasks/solve`

- [ ] **Step 1: 写失败测试** — `tests/test_strategy.py` 末尾追加:

```python
# ── API 级 ──

import asyncio

from httpx import ASGITransport, AsyncClient
from src.main import app
from src.services.strategy import solve


def _api(payload: dict):
    async def _call():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/api/v1/tasks/solve", json=payload)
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
    uavs = [U(id="uav-1", position=Position(x=0, y=0), speed=10.0, max_payload=5.0, battery=100.0)]
    tasks = [T(id="task-1", position=Position(x=400, y=0), payload_weight=1.0, priority=TaskPriority("low"))]
    stations = [CS(id="S", position=Position(x=200, y=0), power=700.0)]
    resp = solve(uavs, tasks, stations=stations, scenario={"access_mode": "multi"})
    assert resp.strategy_report.rule["id"] == "R3"
    assert resp.algorithm_used in ("cw", "de")
    assert resp.recharge_plans != []


def test_solve_api_multi_with_stations():
    r = _api(_solve_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["strategy_report"]["rule"]["id"] == "R3"
    assert len(body["strategy_report"]["stages"]) == 2
    assert body["recharge_plans"] != []


def test_solve_api_rejects_cooperative():
    payload = _solve_payload()
    payload["scenario"] = {"access_mode": "multi", "cooperative": True}
    r = _api(payload)
    assert r.status_code == 400, r.text
    assert "协同" in r.json()["detail"]


def test_solve_api_budget_downgrades():
    payload = _solve_payload()
    payload["scenario"] = {"access_mode": "multi", "time_budget_ms": 1.0}
    r = _api(payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["strategy_report"]["pipeline_degraded"] is True
    assert len(body["strategy_report"]["stages"]) == 1
```

> `test_solve_service_returns_full_response` 中 `scenario` 传 dict — `solve` 内部用 `ScenarioDescriptor.model_validate(scenario)` 兼容 dict 输入。

- [ ] **Step 2: 运行确认失败**

Run: `uv run pytest tests/test_strategy.py -k "solve or api" -v`
Expected: FAIL(404 或 solve 不存在)

- [ ] **Step 3: 实现 schemas 映射函数上移** — `src/schemas/task_allocation.py` 末尾追加:

```python
def to_recharge_plan_out(plan) -> UAVRechargePlanOut:
    """RechargePlan(鸭子类型)→ 响应 schema;task_allocation 与 strategy 端点共用"""
    return UAVRechargePlanOut(
        uav_id=plan.uav_id,
        feasible=plan.feasible,
        total_time=plan.total_time,
        total_energy=plan.total_energy,
        charges=[
            ChargeEventOut(
                station_id=c.station_id,
                charge_wh=c.charge_wh,
                arrive_time=c.arrive_time,
                leave_time=c.leave_time,
            )
            for c in plan.charges
        ],
    )
```

`src/api/v1/endpoints/task_allocation.py` 删除局部 `_to_plan_out`(含 `ChargeEventOut/UAVRechargePlanOut/RechargePlan` 不再使用的 import),改用:

```python
from src.schemas.task_allocation import to_recharge_plan_out
# 原调用处: recharge_plans=[to_recharge_plan_out(p) for p in plans],
```

- [ ] **Step 4: 实现服务层** — `src/services/strategy/__init__.py` 替换为:

```python
"""统筹求解服务 — 场景驱动选型与执行"""

from src.domain.models import UAV, Task, ChargingStation
from src.schemas.strategy import ScenarioDescriptor, SolveResponse
from src.schemas.task_allocation import to_recharge_plan_out

from . import pipeline


def solve(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list[ChargingStation] | None = None,
    scenario: ScenarioDescriptor | dict | None = None,
    params: dict | None = None,
) -> SolveResponse:
    """统筹求解:按场景自动选型并执行,返回完整 SolveResponse"""
    stations = stations or []
    if isinstance(scenario, dict):
        scenario = ScenarioDescriptor.model_validate(scenario)
    allocations, unassigned, plans, report, algorithm_used = pipeline.run(
        uavs, tasks, stations, scenario, params
    )
    return SolveResponse(
        allocations=allocations,
        unassigned_tasks=unassigned,
        algorithm_used=algorithm_used,
        recharge_plans=[to_recharge_plan_out(p) for p in plans],
        strategy_report=report,
    )
```

- [ ] **Step 5: 实现端点** — `src/api/v1/endpoints/strategy.py`:

```python
"""⑦ 统筹求解 API — 场景驱动选型与执行(供 AI Agent 调用)"""

from fastapi import APIRouter, HTTPException

from src.domain.exceptions import AlgorithmNotFoundError
from src.schemas.strategy import SolveRequest, SolveResponse
from src.services import strategy as service

router = APIRouter()


@router.post("/solve", response_model=SolveResponse)
async def solve(req: SolveRequest) -> SolveResponse:
    """统筹求解:Agent 传入场景参数,自动选型并执行最优策略"""
    try:
        return service.solve(
            uavs=req.uavs,
            tasks=req.tasks,
            stations=req.stations,
            scenario=req.scenario,
            params=req.params,
        )
    except AlgorithmNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
```

`src/api/v1/api.py` 增加:

```python
from src.api.v1.endpoints.strategy import router as strategy_router
...
api_v1_router.include_router(strategy_router, prefix="/tasks", tags=["⑦ 统筹求解"])
```

- [ ] **Step 6: 运行确认通过**

Run: `uv run pytest tests/test_strategy.py -v` 然后 `uv run pytest tests/test_task_allocation.py -k api -v`(端点映射重构后旧 API 用例须原样通过)
Expected: 全 PASS

- [ ] **Step 7: 提交**

```bash
git add src/services/strategy/__init__.py src/schemas/task_allocation.py src/api/v1/endpoints/task_allocation.py src/api/v1/endpoints/strategy.py src/api/v1/api.py tests/test_strategy.py
git commit -m "feat(python-api): 统筹求解服务与 /tasks/solve 端点"
```

---

### Task 7: 全量回归 + 真实服务冒烟

**Files:**
- 无代码改动(如有修复,随修复提交 `fix(python-api): …`)

- [ ] **Step 1: 全量测试**

Run: `uv run pytest tests/ -q`
Expected: 全部 PASS(91 基线 + 新增 ≈ 26,预计 117 左右;精确数以实际为准,必须全绿)

- [ ] **Step 2: 真实服务冒烟**

```bash
uv run uvicorn src.main:app --host 127.0.0.1 --port 8000
```

(后台运行;就绪后执行,冒烟后停止服务:)

```bash
# 1) 多目标带充电站 → R3 管道,两阶段,recharge_plans 非空
curl -s -X POST http://localhost:8000/api/v1/tasks/solve -H "Content-Type: application/json" -d '{
  "uavs": [
    {"id":"uav-1","position":{"x":0,"y":0,"z":0},"speed":10.0,"max_payload":5.0,"battery":100.0,"status":"idle"},
    {"id":"uav-2","position":{"x":100,"y":0,"z":0},"speed":10.0,"max_payload":5.0,"battery":100.0,"status":"idle"}
  ],
  "tasks": [
    {"id":"task-1","position":{"x":400,"y":0,"z":0},"priority":"low","payload_weight":1.0},
    {"id":"task-2","position":{"x":900,"y":0,"z":0},"priority":"low","payload_weight":1.0},
    {"id":"task-3","position":{"x":1400,"y":0,"z":0},"priority":"low","payload_weight":1.0}
  ],
  "stations": [{"id":"S","position":{"x":650,"y":0,"z":0},"power":700.0}],
  "scenario": {"access_mode":"multi","charging":true}
}'

# 2) 一对一指派 → R1 hungarian
curl -s -X POST http://localhost:8000/api/v1/tasks/solve -H "Content-Type: application/json" -d '{
  "uavs": [{"id":"uav-1","position":{"x":0,"y":0,"z":0},"speed":10.0,"max_payload":5.0,"battery":100.0,"status":"idle"}],
  "tasks": [{"id":"task-1","position":{"x":400,"y":0,"z":0},"priority":"low","payload_weight":1.0}]
}'

# 3) 协同拒绝 → 400
curl -s -o /dev/null -w "%{http_code}" -X POST http://localhost:8000/api/v1/tasks/solve -H "Content-Type: application/json" -d '{
  "uavs": [{"id":"uav-1","position":{"x":0,"y":0,"z":0},"speed":10.0,"max_payload":5.0,"battery":100.0,"status":"idle"}],
  "tasks": [{"id":"task-1","position":{"x":400,"y":0,"z":0},"priority":"low","payload_weight":1.0}],
  "scenario": {"cooperative": true}
}'

# 4) 旧端点不受影响
curl -s -X POST http://localhost:8000/api/v1/tasks/allocate -H "Content-Type: application/json" -d '{
  "uavs": [{"id":"uav-1","position":{"x":0,"y":0,"z":0},"speed":10.0,"max_payload":5.0,"battery":100.0,"status":"idle"}],
  "tasks": [{"id":"task-1","position":{"x":400,"y":0,"z":0},"priority":"low","payload_weight":1.0}],
  "algorithm": "cw"
}'
```

Expected:① 200 且 `strategy_report.rule.id == "R3"`、stages 长度 2、recharge_plans 非空;② 200 且 rule R1;③ 400;④ 200 且 `algorithm_used == "cw"`(响应无 strategy_report,旧结构)。

- [ ] **Step 3: 收尾确认**

Run: `git status --short`
Expected:仅剩未跟踪的 `scripts/`、`.postman/`、`postman/`;无残留改动。

---

## 附:任务依赖图

```
Task 1 (schemas) ─┬─> Task 3 (normalize) ─> Task 4 (route) ─┐
Task 2 (hungarian 注入) ────────────────────────────────────┼─> Task 5 (pipeline) ─> Task 6 (service+API) ─> Task 7
```

## 附:与 spec 的关键对应

| spec 要求 | 计划落点 |
|---|---|
| §3 文件布局(schemas/services/api) | Task 1/3/5/6 |
| §4 场景描述与校验 | Task 1(schema)、Task 3(normalize) |
| §5 选型路由表 R1-R4 + 预算降级 + 能力预过滤 | Task 4(route)、Task 5(预过滤矩阵 + 剔除)、Task 2(注入点) |
| §6 管道执行(warm_start 推导、计时、降级) | Task 5 |
| §7 API 与数据模型(/tasks/solve、StrategyReport) | Task 1、Task 6 |
| §8 错误处理(拒绝 400、DE 降级 200) | Task 3、Task 5、Task 6 |
| §9 测试计划(路由/管道/API/回归) | Task 1-7 各测试步骤 |
