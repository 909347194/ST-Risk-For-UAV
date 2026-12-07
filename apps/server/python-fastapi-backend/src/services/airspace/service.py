"""空域模型 — 业务层

把库里的障碍物行（局部米制普通数值列）转成规划器要的 `Obstacle` 列表，
并按起终点生成规划包络。几何运算全部在 SQL 里做，这里只做纯数据转换。
"""

from src.algorithms.path_planning.clearance import is_path_clear
from src.domain.models import Obstacle, PathPlan, Position


def envelope_from_points(
    start: Position, goal: Position, margin: float
) -> dict[str, float]:
    """起终点包络外扩 margin —— 与 astar 未给 bounds 时的默认口径一致"""
    return {
        "x_min": min(start.x, goal.x) - margin,
        "x_max": max(start.x, goal.x) + margin,
        "y_min": min(start.y, goal.y) - margin,
        "y_max": max(start.y, goal.y) + margin,
    }


def obstacles_from_rows(rows: list[dict], radius_scale: float = 1.0) -> list[Obstacle]:
    """库行 → 圆形障碍物

    半径用等面积圆 `radius_m`，乘 radius_scale 做保守膨胀。
    `z` 填建筑顶高：规划器当前是二维切片，z 仅作记录，不参与判定。
    """
    out: list[Obstacle] = []
    for r in rows:
        radius = float(r["radius_scaled"]) if "radius_scaled" in r else float(r["radius_m"]) * radius_scale
        if radius <= 0:
            continue
        out.append(Obstacle(
            center=Position(x=float(r["cx"]), y=float(r["cy"]), z=float(r.get("top_m") or 0.0)),
            radius=radius,
        ))
    return out


def plan_is_clear(plan: PathPlan, obstacles: list[Obstacle]) -> bool:
    """规划结果是否真的绕开了障碍物

    A* 无解时退化为两点直连，必须复核，否则「穿楼直线」会被当成有效航线。
    """
    return is_path_clear(plan.waypoints, obstacles)


def circles_to_obstacles(rows: list[dict]) -> list[Obstacle]:
    """圆覆盖行 → 规划器障碍物（半径已在 SQL 里乘过放大系数）"""
    return [
        Obstacle(
            center=Position(x=float(r["cx"]), y=float(r["cy"]), z=float(r["top_m"] or 0.0)),
            radius=float(r["r"]),
        )
        for r in rows
        if float(r["r"]) > 0
    ]
