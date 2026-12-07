"""统筹求解 — 场景描述与请求/响应

挂在 ⑤ 航线规划栏下：`POST /api/v1/paths/solve`，不单独占栏目。
"""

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
