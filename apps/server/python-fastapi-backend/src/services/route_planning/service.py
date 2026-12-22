"""⑤ 航线规划 — 路径计算"""

from src.algorithms import AlgorithmCategory, get_algorithm, list_algorithms
from src.domain.models import Obstacle, PathPlan, Position
from src.utils.utils import distance


def plan_path(
    uav_id: str,
    task_id: str,
    start: Position,
    goal: Position,
    obstacles: list[Obstacle],
    speed: float = 10.0,
    algorithm: str = "pp1",
    params: dict | None = None,
    **kwargs,
) -> PathPlan:
    """执行路径规划，返回完整路径方案

    pp1 引擎会把库的权威指标（``length_m`` / ``duration_s``）挂在返回列表的
    ``meta`` 上：距离与时长优先用它——文档明确 ``duration_s`` 只能由规划器给，
    不能拿 ``length/speed`` 重算（短航段的爬升会被低估）。
    """
    algo_fn = get_algorithm(AlgorithmCategory.PATH_PLANNING, algorithm)

    # params 与顶层显式字段（grid_resolution / bounds）可能同名：
    # 直接两次展开会 TypeError（duplicate keyword）→ 500。合并后让顶层字段优先。
    algo_kwargs = dict(params or {})
    algo_kwargs.update(kwargs)

    waypoints = algo_fn(start=start, goal=goal, obstacles=obstacles, **algo_kwargs)
    meta: dict = getattr(waypoints, "meta", None) or {}

    measured = meta.get("length_m")
    if measured is None:
        measured = sum(
            distance(waypoints[i - 1].position, waypoints[i].position)
            for i in range(1, len(waypoints))
        )
    total_distance = float(measured)

    duration = meta.get("duration_s")
    if duration is None:
        # 降级（无时间剖面）或非 pp1 算法：只能按速度估，由 degraded 标记不可信
        duration = total_distance / speed if speed > 0 else 0.0
    estimated_time = float(duration)

    return PathPlan(
        uav_id=uav_id,
        task_id=task_id,
        waypoints=list(waypoints),
        total_distance=total_distance,
        estimated_time=estimated_time,
        degraded=bool(meta.get("degraded", False)),
        failure_code=meta.get("failure_code"),
        metrics=meta or None,
    )


def list_available_algorithms() -> list[dict]:
    """列出可用的路径规划算法"""
    return list_algorithms(AlgorithmCategory.PATH_PLANNING)
