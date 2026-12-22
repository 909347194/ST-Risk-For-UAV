"""① 无人机资源管理 — 请求/响应"""

from pydantic import BaseModel, Field, model_validator

from src.domain.capabilities import Equipment
from src.domain.models import UAV, Position, UAVHealthSnapshot


class UAVCreateRequest(Equipment):
    """注册无人机请求

    坐标支持两种写法，与 Node 侧 `UavRow` 对齐：
    - `position: {x, y, z}` —— Node 的 `ResourceRepo.findCandidateUavs()` 输出的形状，
      也是本服务 `UAV` 模型/响应里的形状，推荐使用；
    - 平铺 `x` / `y` / `z` —— 旧写法，保留兼容。
    两者都不给 → 422。
    """
    id: str
    base_id: str | None = None
    position: Position | None = Field(default=None, description="三维坐标（推荐，与 Node 一致）")
    x: float | None = Field(default=None, description="平铺坐标 x（旧写法）")
    y: float | None = Field(default=None, description="平铺坐标 y（旧写法）")
    z: float = Field(default=0.0, description="平铺坐标 z（旧写法）")
    speed: float = Field(gt=0, description="最大速度 (m/s)")
    max_payload: float = Field(ge=0, description="最大载荷 (kg)")
    battery: float = Field(gt=0, description="电池容量 (Wh)")

    @model_validator(mode="after")
    def _require_position(self) -> "UAVCreateRequest":
        if self.position is None and (self.x is None or self.y is None):
            raise ValueError("坐标缺失：请提供 position{x,y,z} 或平铺 x/y")
        return self

    def to_position(self) -> Position:
        """归一化坐标 —— position 优先，否则用平铺 x/y/z"""
        if self.position is not None:
            return self.position
        return Position(x=self.x, y=self.y, z=self.z)  # type: ignore[arg-type]


class UAVStatusUpdateRequest(BaseModel):
    """更新状态请求"""
    status: str = Field(description="目标状态: idle|assigned|in_flight|returning|maintenance|offline")


class UAVResponse(BaseModel):
    """无人机信息"""
    uav: UAV


class UAVListResponse(BaseModel):
    """无人机列表"""
    uavs: list[UAV]
    total: int


class UAVSnapshotResponse(BaseModel):
    """健康快照"""
    snapshot: UAVHealthSnapshot
