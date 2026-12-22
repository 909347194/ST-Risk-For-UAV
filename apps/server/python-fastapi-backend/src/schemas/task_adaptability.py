"""② 任务适配评估 — 请求/响应。

请求体同时接受两种形态（Node 现状 + 本研究所需）：
- 精简：``{"uavId": ..., "taskId": ...}``（Node ``AdaptabilityRequest``）
- 完整：``{"uav": {...}, "task": {...}}``（推荐，特征工程需要全部字段）

响应在保留旧 ``result`` 结构的同时扁平化出 ``adaptable / score / reasons``，
因为 Node ``AdaptabilityResponse`` 读的是这三个顶层字段。
"""

from __future__ import annotations

from typing import Literal
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from src.domain.models import UAV, AdaptabilityResult, Task


class AdaptabilityRequest(BaseModel):
    """适配评估请求（兼容 camelCase 别名）。"""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    uav_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("uav_id", "uavId"),
        description="无人机 ID",
    )
    task_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("task_id", "taskId"),
        description="任务 ID（若未提供 task 对象，则从登记表解析）",
    )
    uav: UAV | None = Field(
        default=None, description="无人机完整对象；缺省时按 ID 从资源库查询"
    )
    task: Task | None = Field(
        default=None, description="任务完整对象；缺省时按 ID 从任务登记表解析"
    )
    min_battery_reserve: float = Field(default=0.2, ge=0, le=1, description="最低电量保留比例")
    engine: Literal["rule", "mpnn"] | None = Field(
        default=None,
        description="评估引擎: mpnn（默认，成本感知适配性）| rule（原规则法，用于对照）",
    )

    @model_validator(mode="after")
    def _require_uav_source(self) -> "AdaptabilityRequest":
        if self.uav is None and not self.uav_id:
            raise ValueError("uav 与 uav_id 至少提供一个")
        return self


class BatchAdaptabilityRequest(BaseModel):
    """批量评估请求"""

    engine: Literal["rule", "mpnn"] | None = None
    uavs: list[UAV] = Field(min_length=1)
    task: Task
    min_battery_reserve: float = Field(default=0.2, ge=0, le=1)


class AdaptabilityResponse(BaseModel):
    """适配评估结果（扁平字段供 Node 消费，result 保留旧结构）。"""

    uav_id: str
    task_id: str
    adaptable: bool = Field(description="是否可行且适配度达标")
    score: float = Field(ge=0, le=1, description="适配度 [0,1]")
    reasons: list[str] = Field(default_factory=list, description="不可行原因 / 说明")
    engine: str = Field(default="rule", description="实际使用的评估引擎")
    feasible: bool | None = Field(default=None, description="是否通过硬约束")
    success_prob: float | None = Field(default=None, description="任务成功概率预测")
    utility: float | None = Field(default=None, description="净效益（可为负）")
    result: AdaptabilityResult | None = Field(default=None, description="兼容旧结构")


class BatchAdaptabilityResponse(BaseModel):
    """批量评估结果"""

    engine: str
    results: list[AdaptabilityResult]
    best_uav_id: str | None = Field(description="最优无人机 ID")
