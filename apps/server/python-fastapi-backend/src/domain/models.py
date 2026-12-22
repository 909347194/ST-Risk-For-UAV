"""核心领域模型 — 零业务逻辑，纯数据定义"""

from pydantic import BaseModel, Field

from src.domain.capabilities import Equipment, ModelName, Sensors
from src.domain.enums import UAVStatus, TaskPriority, RiskLevel


# ── 基础 ──────────────────────────────────────────────

class Position(BaseModel):
    """三维坐标"""
    x: float
    y: float
    z: float = 0.0


# ── 基站 ──────────────────────────────────────────────

class BaseStation(BaseModel):
    """基站 — 无人机统一派出点

    单基站场景下所有机共用同一个 position；返航代价以它为终点。
    坐标口径：与 UAV.position 相同的局部米制平面坐标。
    """
    id: str
    name: str
    position: Position


# ── 无人机 ────────────────────────────────────────────

class UAV(Equipment):
    """无人机"""
    id: str
    position: Position
    speed: float = Field(gt=0, description="最大速度 (m/s)")
    max_payload: float = Field(ge=0, description="最大载荷 (kg)")
    battery: float = Field(gt=0, description="电池容量 (Wh)")
    status: UAVStatus = UAVStatus.IDLE
    #: 所属基站；None = 使用机队默认基站（单基站场景下等价）
    base_id: str | None = None
    #: 历史执行架次（调用方统计后传入）；用于同档位机之间的轮转，缺省 0
    sortie_count: int = Field(default=0, ge=0, description="历史架次")


class UAVHealthSnapshot(BaseModel):
    """无人机健康快照（飞行监控用）"""
    uav_id: str
    position: Position
    battery_remaining: float = Field(ge=0, description="剩余电量 (Wh)")
    speed: float = Field(ge=0, description="当前速度 (m/s)")
    heading: float = Field(ge=0, lt=360, description="航向角 (°)")
    timestamp: float = Field(ge=0, description="时间戳 (s)")
    is_anomaly: bool = False
    anomaly_reasons: list[str] = Field(default_factory=list)


# ── 任务 ──────────────────────────────────────────────

class Task(BaseModel):
    """任务"""
    id: str
    position: Position
    required_uavs: int = Field(default=1, ge=1, strict=True)
    allowed_models: list[ModelName] = Field(default_factory=list)
    required_sensors: Sensors = Field(default_factory=Sensors)
    priority: TaskPriority = TaskPriority.MEDIUM
    payload_weight: float = Field(ge=0, description="所需载荷 (kg)")
    time_limit: float | None = Field(default=None, gt=0, description="时间限制 (s)")


class TaskAllocation(BaseModel):
    """任务分配结果"""
    uav_id: str
    task_id: str
    estimated_cost: float = Field(ge=0, description="预估代价")
    #: 同一趟出航的路线标识（同机同批任务共享）；空串表示按 uav_id 归组
    route_id: str = Field(default="", description="架次/路线标识")
    #: 该任务在本趟路线中的访问顺序（0 起）
    route_seq: int = Field(default=0, ge=0, description="路线内顺序")


class SortiePlan(BaseModel):
    """一个架次 — 一次出航串飞若干任务后返回基地（单基站 + 必返航）

    与 TaskAllocation 的分工：allocations 是「谁飞哪个点」的平铺事实，
    SortiePlan 是「这趟怎么飞」——含顺序、去程/返程距离、总时长与能耗。
    """
    uav_id: str
    task_ids: list[str] = Field(default_factory=list, description="访问顺序")
    go_distance: float = Field(ge=0, description="基地 → 各任务（含任务间）")
    return_distance: float = Field(ge=0, description="最后一个任务 → 基地")
    total_distance: float = Field(ge=0)
    total_duration: float = Field(ge=0, description="秒，按该机速度")
    total_energy: float = Field(ge=0, description="Wh")
    feasible: bool = True


# ── 路径 ──────────────────────────────────────────────

class Waypoint(BaseModel):
    """航点"""
    position: Position
    arrival_time: float = Field(ge=0, description="预计到达时间 (s)")


class PathPlan(BaseModel):
    """路径规划结果"""
    uav_id: str
    task_id: str
    waypoints: list[Waypoint]
    total_distance: float = Field(ge=0, description="总距离 (m)")
    estimated_time: float = Field(ge=0, description="预计耗时 (s)")

    # ── 规划器回执（pp1 口径，文档要求显式区分"不可行 / 降级 / 正常"）──
    degraded: bool = Field(
        default=False,
        description="True = 只有几何折线、没有时间剖面；estimated_time 不可信",
    )
    failure_code: str | None = Field(
        default=None, description="库失败码；成功为 none，降级/不可行时用于排障",
    )
    metrics: dict | None = Field(
        default=None, description="规划器指标（length_m / duration_s / min_clearance_m 等）",
    )


class Obstacle(BaseModel):
    """障碍物（圆形）"""
    center: Position
    radius: float = Field(gt=0, description="半径 (m)")


class ChargingStation(BaseModel):
    """充电站"""
    id: str
    position: Position
    power: float = Field(gt=0, description="充电功率 (W)")
    slots: int = Field(default=1, ge=1, description="同时可服务无人机数")


# ── 评估 ──────────────────────────────────────────────

class RiskAssessment(BaseModel):
    """飞行风险评估结果"""
    uav_id: str
    task_id: str
    risk_level: RiskLevel
    collision_risk: float = Field(ge=0, le=1, description="碰撞风险 [0,1]")
    weather_risk: float = Field(ge=0, le=1, description="气象风险 [0,1]")
    battery_risk: float = Field(ge=0, le=1, description="电量风险 [0,1]")
    overall_score: float = Field(ge=0, le=1, description="综合风险分 [0,1]")
    details: list[str] = Field(default_factory=list)


class AdaptabilityResult(BaseModel):
    """任务适配评估结果"""
    uav_id: str
    task_id: str
    capable: bool
    capability_ok: bool = True
    success_prob: float | None = None
    utility: float | None = None
    payload_ok: bool
    battery_ok: bool
    range_ok: bool
    time_ok: bool
    score: float = Field(ge=0, le=1, description="适配分 [0,1]")
    reasons: list[str] = Field(default_factory=list)
