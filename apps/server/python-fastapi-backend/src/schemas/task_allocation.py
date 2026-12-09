"""④ 任务分配 — 请求/响应"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from src.domain.models import UAV, Task, TaskAllocation, ChargingStation


class AllocateRequest(BaseModel):
    """任务分配请求"""
    uavs: list[UAV] = Field(min_length=1, description="可用无人机列表")
    tasks: list[Task] = Field(min_length=1, description="待分配任务列表")
    algorithm: str = Field(default="hungarian", description="分配算法")
    params: dict | None = Field(default=None, description="算法参数")
    stations: list[ChargingStation] = Field(default_factory=list, description="充电站列表（仅 cw/de 使用）")
    sigma: float | None = Field(default=None, gt=0, description="安全余量 (Wh)，缺省 0.1×电池")
    energy_strategy: str = Field(default="auto", description="充电策略 greedy|dp|none|auto")
    require_all_uavs: bool = Field(
        default=False,
        description="点名的每架机都必须出一趟（cw/de 会把多点串给同机、让其它机闲置）",
    )


class ChargeEventOut(BaseModel):
    """一次充电事件"""
    station_id: str
    charge_wh: float = Field(ge=0, description="充电量 (Wh)")
    arrive_time: float = Field(ge=0, description="到站时刻 (s)")
    leave_time: float = Field(ge=0, description="离站时刻 (s)")


class UAVRechargePlanOut(BaseModel):
    """一条路线的补给计划"""
    uav_id: str
    feasible: bool
    total_time: float = Field(ge=0, description="飞行 + 充电总时间 (s)")
    total_energy: float = Field(ge=0, description="总飞行能耗 (Wh)")
    charges: list[ChargeEventOut] = Field(default_factory=list)


class SortiePlanOut(BaseModel):
    """一个架次：一次出航串飞若干任务后返回基地"""
    uav_id: str
    task_ids: list[str] = Field(description="访问顺序")
    go_distance: float = Field(ge=0, description="基地 → 各任务（含任务间）")
    return_distance: float = Field(ge=0, description="最后一个任务 → 基地")
    total_distance: float = Field(ge=0)
    total_duration: float = Field(ge=0, description="秒")
    total_energy: float = Field(ge=0, description="Wh")
    feasible: bool


class AllocateResponse(BaseModel):
    """任务分配结果"""
    allocations: list[TaskAllocation]
    unassigned_tasks: list[str] = Field(description="未能分配的任务 ID")
    unassigned_reasons: dict[str, list[str]] = Field(
        default_factory=dict,
        description="每个未分配任务的原因：硬约束不可行，或运力不足",
    )
    algorithm_used: str
    sorties: list[SortiePlanOut] = Field(
        default_factory=list, description="架次：每趟出航的任务顺序与去/返程距离"
    )
    recharge_plans: list[UAVRechargePlanOut] = Field(default_factory=list, description="补给计划（每条路线一条）")


def to_recharge_plan_out(plan) -> UAVRechargePlanOut:
    """RechargePlan(鸭子类型)→ 响应 schema；task_allocation 与 strategy 端点共用"""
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


# ── 历史运行查询（本分支的持久化特性，node 分支无此部分）──────

class AllocationRunSummary(BaseModel):
    """一次分配运行的摘要"""
    id: UUID
    algorithm: str
    params: dict | None = None
    uav_count: int
    task_count: int
    assigned_count: int
    unassigned_count: int
    unassigned_task_ids: list[str] = Field(default_factory=list)
    duration_ms: float | None = None
    created_at: datetime


class AllocationRunListResponse(BaseModel):
    runs: list[AllocationRunSummary]
    total: int


class AllocationRunDetailResponse(AllocationRunSummary):
    """明细：含该次运行的 uav→task 配对"""
    allocations: list[TaskAllocation]
