"""⑤ 航线规划 — 请求/响应"""

from pydantic import BaseModel, Field

from src.domain.models import Obstacle, PathPlan, Position


class PlanRequest(BaseModel):
    """航线规划请求

    障碍物两种来源：调用方直接传 `obstacles`（Node 走的这条），
    或传 `model_id` 让本服务从库里的空域模型取（Python 内部运算）。
    """
    uav_id: str
    task_id: str
    start: Position
    goal: Position
    obstacles: list[Obstacle] = Field(default_factory=list, description="障碍物列表")
    speed: float = Field(default=10.0, gt=0, description="UAV 速度 (m/s)")
    algorithm: str = Field(default="pp1", description="规划算法（pp1；astar/rrt 为兼容别名）")
    params: dict | None = Field(
        default=None,
        description=(
            "规划参数。既接受 pp1 原生参数（roi / spacing_m / agl_min_m / agl_max_m / "
            "seed / vehicle.* / planner.*），也接受旧名 grid_resolution / search_margin / "
            "max_iterations / step_size；未知键回 400"
        ),
    )
    grid_resolution: float | None = Field(
        default=None,
        gt=0,
        description="栅格分辨率 (m)，等价 spacing_m；不传则用库默认 4/4/2 m",
    )
    bounds: dict | None = Field(
        default=None,
        description="规划区域边界 {x_min, x_max, y_min, y_max}",
    )

    # ── 空域模型模式（给了 model_id 就忽略 obstacles / bounds）──
    model_id: str | None = Field(
        default=None,
        description="空域模型 id；给定时从库取障碍圆覆盖并自动定包络",
    )
    flight_altitude: float | None = Field(
        default=None, gt=0, description="飞行高度 AGL；只把高于它的建筑当障碍"
    )
    radius_scale: float = Field(
        default=1.0, gt=0, le=3, description="障碍圆半径放大系数（库里的圆已保守）"
    )
    search_margin: float = Field(
        default=100.0, gt=0, description="model_id 模式下起终点包络外扩（米）"
    )


class PlanResponse(BaseModel):
    """航线规划结果"""
    plan: PathPlan
    algorithm_used: str
