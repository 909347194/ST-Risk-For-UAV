"""② 任务适配评估 — 请求/响应"""

from pydantic import BaseModel, Field, model_validator

from src.domain.models import UAV, Task, AdaptabilityResult


class AdaptabilityRequest(BaseModel):
    """适配评估请求

    `uav` 与 `uav_id` 至少提供一个：
    - `uav_id`：无人机已存在本服务（UAV_REPOSITORY_BACKEND=db 且已入库）时使用；
    - `uav`：内联整机参数。Node 侧的机型数据在自己的库里（见 NL Agent Q1 决策），
      不保证本服务已存该机，故支持直接带过来，避免只能 404。
    两者同时给且 id 不一致 → 400，避免"评估的机和请求的机不是一架"。
    """
    uav_id: str | None = Field(default=None, description="无人机 ID（单机评估）")
    uav: UAV | None = Field(default=None, description="内联无人机参数（与 uav_id 二选一）")
    task: Task
    min_battery_reserve: float = Field(default=0.2, ge=0, le=1, description="最低电量保留比例")

    @model_validator(mode="after")
    def _require_uav_source(self) -> "AdaptabilityRequest":
        if self.uav is None and not self.uav_id:
            raise ValueError("uav 与 uav_id 至少提供一个")
        return self


class BatchAdaptabilityRequest(BaseModel):
    """批量评估请求"""
    uavs: list[UAV] = Field(min_length=1)
    task: Task
    min_battery_reserve: float = Field(default=0.2, ge=0, le=1)


class AdaptabilityResponse(BaseModel):
    """适配评估结果"""
    result: AdaptabilityResult


class BatchAdaptabilityResponse(BaseModel):
    """批量评估结果"""
    results: list[AdaptabilityResult]
    best_uav_id: str | None = Field(description="最优无人机 ID")
