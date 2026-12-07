# 统筹解决器(场景驱动算法选型与执行)— 设计文档

> **端点变更（2026-11-17）**：统筹求解已并入 ⑤ 航线规划，路径改为 `POST /api/v1/paths/solve`；空域建模只落库，不对外暴露 HTTP 接口。下文涉及 `/tasks/solve` 的均为当时的实施记录。

日期:2026-09-27
分支:feat/python-api-backend
上游依据:`docs/architecture/algorithms/task-allocation/算法选型思考.md`、`无人机分配场景全集.md`、`重规划设计.md`

## 1. 背景与目标

项目已有 4 个任务分配算法(hungarian / auction / de / cw,含能量层)与 2 个航迹算法(astar / rrt),
但调用方必须自己指定 `algorithm`。按《算法选型思考》的结论——"统一的是接口,不是算法;
Python 端根据场景参数自动路由"——本次实现**统筹解决器**:接收场景参数(由 AI Agent 推断后传入),
按场景特征自动选型并执行(必要时走管道),返回最优方案与选型理由。

**范围**:静态场景(场景全集 §1-4、§6)。动态重规划(§5)与航迹统筹不在本轮。

## 2. 已确认的决策

| 决策点 | 结论 |
|---|---|
| 范围 | 静态场景统筹(协同/依赖拒绝,返回策略降级警告) |
| 场景识别 | AI Agent 推断场景参数后显式传入;求解器对未传维度按数据推导并在报告中注明 inferred |
| 执行形态 | 管道式:多目标场景 CW(构造)→ DE(warm_start 热启动);一对一指派直接匈牙利 |
| 不支持维度 | `cooperative=true` / `has_dependencies=true` → 400 拒绝;`return_mode=depot/nest` → 按开放路线求解 + 策略报告警告"回程代价未计入" |
| 时间预算 | 支持 `time_budget_ms`:低于阈值时管道降级为 CW only;阈值默认 1000ms,可参数覆盖 |
| 架构 | 规则表路由(数据驱动)+ 管道执行器,位于业务层 `services/strategy/`;除 hungarian 增加可选 `cost_matrix` 注入参数外不改任何求解器逻辑 |
| 入口 | 新端点 `POST /api/v1/tasks/solve`;旧 `/tasks/allocate` 不动 |
| 异构指派 | access=single 且 heterogeneous 时先做能力预过滤(载荷/航程不可行的对置 INF),过滤后无可行机 → 任务 unassigned |

## 3. 文件布局

```
src/
├── schemas/strategy.py               # ScenarioDescriptor / SolveRequest / SolveResponse / 报告模型
├── services/strategy/
│   ├── __init__.py                   # 重导出 solve / ScenarioDescriptor 等
│   ├── router.py                     # 选型规则表 + 命中 + 时间预算降级 + 场景校验/归一化
│   └── pipeline.py                   # 管道执行器(经 registry.get_algorithm 调用各算法)
└── api/v1/endpoints/strategy.py      # POST /api/v1/tasks/solve
```

分层遵循现有约定:表现层(api)→ 业务层(services)→ 算法层(registry)。统筹器不 import 任何求解器内部实现,
只经 `src.algorithms` 的 `get_algorithm` / `AlgorithmCategory` 调用。

## 4. 场景描述与校验

### 4.1 ScenarioDescriptor(全部字段可缺省,None = 由数据推导)

| 字段 | 类型 | 缺省 | 说明 |
|---|---|---|---|
| `access_mode` | `"single" \| "multi" \| None` | None→按 N_uavs ≥ N_tasks ? single : multi 推导 | 访问模式 |
| `return_mode` | `"open" \| "depot" \| "nest" \| None` | None→open | 返回策略;depot/nest → 降级警告 |
| `cooperative` | `bool \| None` | False | true → 400 拒绝 |
| `has_dependencies` | `bool \| None` | False | true → 400 拒绝 |
| `time_windows` | `bool \| None` | False | 路由用(deadline 由 de 处理) |
| `priority_mix` | `bool \| None` | 推导:任务优先级 >1 种 | 路由用(权重已在代价矩阵内) |
| `heterogeneous` | `bool \| None` | 推导:UAV speed/max_payload/battery 存在差异 | 路由用(触发能力预过滤) |
| `charging` | `bool \| None` | None→按 stations 非空推导 | 与 stations 一致性检查 |
| `time_budget_ms` | `float \| None` | None | 预算降级触发条件 |

### 4.2 校验与归一化(router.normalize)

1. `cooperative=true` 或 `has_dependencies=true` → `ValueError("统筹器当前不支持协同/任务依赖维度")` → 端点 400。
2. `charging` 与 `stations` 存在性不一致 → 以 stations 为准,报告警告 "charging 声明与数据不一致,已按数据修正"。
3. 未传字段按上表推导;推导结果记入报告 `inferred_fields`。
4. `return_mode in (depot, nest)` → 报告警告 "回程代价未计入,按开放路线求解"。
5. `time_budget_ms <= 0` → ValueError → 400。

## 5. 选型路由表(router)

规则表为数据驱动列表,命中顺序即优先级:

| # | 条件 | 管道 | 理由(报告用) |
|---|---|---|---|
| R1 | access=single | `hungarian`(heterogeneous 时前置能力预过滤) | 指派问题有精确解,无需近似 |
| R2 | access=multi 且无充电站 | `cw → de(warm_start)` | CW 秒级构造初始解,DE 热启动优化 deadline/负载均衡 |
| R3 | access=multi 且有充电站 | `cw(greedy) → de(dp, warm_start)` | 同上,内层充电策略按求解器默认 |
| R4 | R2/R3 且 `time_budget_ms < BUDGET_DOWNGRADE_MS` | 降级为 `cw`(或 `cw(greedy)`)only | 时间预算紧张,放弃进化优化 |

- `BUDGET_DOWNGRADE_MS = 1000.0`,可经 `params["budget_downgrade_ms"]` 覆盖。
- 能力预过滤:统筹器构造 `uavs × tasks` 代价矩阵(距离 × 优先级权重,与 hungarian 自身目标一致),把
  `payload_weight > max_payload` 或 `distance > battery / energy_per_meter`
  (`energy_per_meter` 取 params 或默认 0.1)的 (uav, task) 对置为 `INF`;
  **全部 INF 的任务在调用前从任务列表剔除并直接 unassigned**;
  hungarian 经新增的可选参数 `cost_matrix`(缺省 None = 自建,行为不变)注入该矩阵。
- 规则命中信息(规则号、条件快照、降级原因)记入报告 `rule`。

## 6. 管道执行器(pipeline)

`pipeline.run(uavs, tasks, stations, scenario_norm, params) -> SolveResult`:

1. 逐阶段执行管道:
   - 阶段 1 `cw`:调用 `clarke_wright_allocate(uavs, tasks, stations=..., sigma=..., energy_strategy=...)`
     (multi 场景;单阶段管道同构)。
   - 阶段 2 `de`:调用 `de_allocate(..., warm_start=..., stations/sigma/energy_strategy=dp)`;
     warm_start 个体由 CW 阶段输出的 allocations 推导:`gene[tid] = uav_idx`,
     即按 `allocations` 的 uav_id/task_id 映射回下标(不 import CW 求解器内部)。
2. 每阶段计时(perf_counter),异常按 §8 处理。
3. 汇总:`allocations` / `unassigned_tasks` / `recharge_plans` 取**末段结果**;
   `algorithm_used` 置末段算法名(兼容旧字段)。
4. 产出 `StrategyReport`(见 §7)。
5. DE 阶段失败但 CW 成功 → 返回 CW 结果,报告 `pipeline_degraded=true`(标注原因),不报错。

## 7. API 与数据模型

### 7.1 请求 `POST /api/v1/tasks/solve`

```python
class SolveRequest(BaseModel):
    uavs: list[UAV] = Field(min_length=1)
    tasks: list[Task] = Field(min_length=1)
    stations: list[ChargingStation] = Field(default_factory=list)
    scenario: ScenarioDescriptor | None = None   # Agent 推断的场景参数,可整体缺省
    params: dict | None = None                   # 覆盖算法参数(含 budget_downgrade_ms)
```

### 7.2 响应

```python
class StrategyReport(BaseModel):
    scenario: ScenarioDescriptor           # 归一化后的场景快照
    inferred_fields: list[str] = []        # 被数据推导的字段名
    rule: dict                             # {id, condition, pipeline, rationale}
    stages: list[StageOut]                 # [{algorithm, purpose, duration_ms}]
    warnings: list[str] = []               # 降级警告等
    pipeline_degraded: bool = False
    total_duration_ms: float

class StageOut(BaseModel):
    algorithm: str
    purpose: str
    duration_ms: float

class SolveResponse(BaseModel):
    allocations: list[TaskAllocation]
    unassigned_tasks: list[str]
    algorithm_used: str                    # 兼容字段 = 末段算法
    recharge_plans: list[UAVRechargePlanOut]
    strategy_report: StrategyReport
```

`UAVRechargePlanOut` 复用现有 schemas/task_allocation.py 定义。

### 7.3 端点行为

- 调用 `service.strategy.solve(...)`;`ValueError` / `AlgorithmNotFoundError` → 400(带详情);
- 请求体校验错误 → 422(pydantic);其余异常 → 500(现状)。
- 旧 `/tasks/allocate` 与其余端点零改动。

## 8. 错误处理汇总

| 情形 | 行为 |
|---|---|
| cooperative / has_dependencies = true | 400 "统筹器当前不支持协同/任务依赖维度" |
| time_budget_ms ≤ 0 | 400 |
| 场景字段非法值 | 422 |
| 管道内 CW 阶段 ValueError(非法参数等) | 400,detail 附阶段与算法名 |
| 管道内 DE 阶段 ValueError | 按 §6.5 降级:返回 CW 结果 + pipeline_degraded=true(DE 专属参数错误不掩盖已得构造解) |
| return_mode=depot/nest | 200 + 警告(不拒绝) |
| DE 阶段失败、CW 成功 | 200 + pipeline_degraded=true |

## 9. 测试计划

- `tests/test_strategy.py`(新):
  - 路由表逐规则命中:R1 单目标(N≥M)→ 仅 hungarian;R1+heterogeneous → 预过滤生效(载荷超限 UAV 不被指派、全 INF 任务 unassigned);R2 多目标无站 → 两阶段且 de 收到 warm_start(seed 固定、断言管道 stage 序列);R3 多目标有站 → 两阶段 + recharge_plans 非空;R4 时间预算 1ms → 仅 cw。
  - 场景归一化:未传字段推导正确(access_mode/charging/heterogeneous);charging 与 stations 不一致 → 警告 + 以数据为准。
  - 拒绝/降级:cooperative/dependencies → ValueError;depot → warnings 含"回程代价未计入";DE 失败降级路径。
- `tests/test_task_allocation.py` 增补 API 级:httpx 走 `/api/v1/tasks/solve`(多目标带站全流程 200 + strategy_report 结构完整);协同拒绝 400;旧 `/tasks/allocate` 不受影响(既有用例原样通过)。
- 全量回归:`uv run pytest tests/ -q` 全绿(当前 91 个 + 新增)。

## 10. 范围外(明确不做)

- 动态重规划(新任务插入/UAV 故障/气象变化等,场景全集 §5)——`/replan`、`/reschedule` 后续单独设计;
- 航迹统筹(astar/rrt 选型、多机避碰)——本轮只覆盖任务分配;
- 协同/依赖/闭合返回的求解能力(需 ALNS 或新编码,上游文档 §四 的长期项);
- 多目标帕累托、学习式选型。
