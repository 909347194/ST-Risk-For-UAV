"""MPNN 子系统的 HTTP 契约。

字段一律 snake_case，与 Node ``python-client.ts`` 的响应接口保持一致或为其超集
（只增不改：Node 侧 zod 会拦掉意外字段，所以新增字段必须同步告知）。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from src.domain.models import UAV, Task


class CostWeightsSchema(BaseModel):
    """综合效益的代价权重（λ）。"""

    energy: float = Field(default=0.35, ge=0, description="能耗代价权重")
    time: float = Field(default=0.25, ge=0, description="时间代价权重")
    risk: float = Field(default=0.20, ge=0, description="风险代价权重")
    capability_gap: float = Field(default=0.20, ge=0, description="能力缺口权重")


class ScoreMatrixRequest(BaseModel):
    """一次性拿到"适配性得分矩阵 + 可行掩码 + 推荐分配"。"""

    uavs: list[UAV] = Field(min_length=1, description="无人机列表（完整对象）")
    tasks: list[Task] = Field(min_length=1, description="任务列表（完整对象）")
    weights: CostWeightsSchema | None = Field(default=None, description="覆盖默认代价权重")
    solver: str = Field(default="hungarian", description="分配求解器: hungarian | greedy")
    min_battery_reserve: float | None = Field(
        default=None, ge=0, le=1, description="最低电量保留比例（覆盖全局配置）"
    )
    include_pairs: bool = Field(
        default=False, description="是否展开逐对明细（n×m 较大时建议关闭）"
    )


class PairScore(BaseModel):
    """单对 UAV × Task 的评估明细。"""

    uav_id: str
    task_id: str
    adaptable: bool = Field(description="可行且适配度达标")
    score: float = Field(description="归一化适配度 [0,1]")
    utility: float = Field(description="净效益（可为负，扣完成本后的值）")
    success_prob: float = Field(ge=0, le=1, description="任务成功概率预测")
    capability_ok: bool
    sensor_margin: float
    feasible: bool = Field(description="是否通过硬约束")
    energy_wh: float
    duration_s: float
    risk: float = Field(ge=0, le=1)
    capability_gap: float = Field(ge=0, le=1)
    reasons: list[str] = Field(default_factory=list, description="不可行原因码")


class AssignedPair(BaseModel):
    uav_id: str
    task_id: str
    utility: float
    cost: float


class ScoreMatrixResponse(BaseModel):
    engine: str = Field(description="实际使用的推理引擎")
    solver: str = Field(description="实际使用的求解器")
    feature_schema: str
    uav_ids: list[str]
    task_ids: list[str]
    adaptability: list[list[float]] = Field(description="(n, m) 适配度矩阵")
    utility: list[list[float]] = Field(description="(n, m) 净效益矩阵")
    feasible: list[list[bool]] = Field(description="(n, m) 硬约束掩码")
    assignments: list[AssignedPair]
    unassigned_tasks: list[str]
    pairs: list[PairScore] | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class ModelInfoResponse(BaseModel):
    """``GET /mpnn/model`` —— 排查"线上到底跑的是哪个引擎"。"""

    engine: str
    available: bool
    engine_mode: str = Field(description="配置项 UAV_MPNN_ENGINE 的取值")
    model_path: str | None
    torch_available: bool
    load_error: str | None = None
    weights: CostWeightsSchema
    feature_schema: dict[str, Any]
    config: dict[str, Any]
