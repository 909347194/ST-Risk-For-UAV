"""空域模型服务层测试 —— 纯数据转换与规划约束，不连库"""

from src.algorithms.path_planning.clearance import is_path_clear
from src.domain.models import Obstacle, Position
from src.services import airspace
from src.services.route_planning import plan_path


def test_envelope_from_points_uses_margin():
    env = airspace.envelope_from_points(Position(x=0, y=0), Position(x=100, y=40), 10)
    assert env == {"x_min": -10, "x_max": 110, "y_min": -10, "y_max": 50}


def test_circles_to_obstacles_keeps_radius_and_top():
    rows = [
        {"cx": 1.0, "cy": 2.0, "r": 3.0, "top_m": 9.0},
        {"cx": 5.0, "cy": 6.0, "r": 0.0, "top_m": 6.0},  # 半径为 0 应被丢弃
    ]
    obstacles = airspace.circles_to_obstacles(rows)
    assert len(obstacles) == 1
    assert obstacles[0].radius == 3.0
    assert obstacles[0].center == Position(x=1.0, y=2.0, z=9.0)


def test_planner_detours_around_obstacle_and_path_is_clear():
    """pp1 引擎：绕开障碍后的航段必须通过独立净空复核

    库的净空闸是 5 m（vehicle.clearance_m）+ 栅格容差，所以障碍到起终点
    至少留出这段距离——旧 A* 只判"点是否在圆内"，几何可以贴得更近。
    """
    obstacle = Obstacle(center=Position(x=20, y=0), radius=3.0)
    plan = plan_path(
        uav_id="u", task_id="t",
        start=Position(x=0, y=0), goal=Position(x=40, y=0),
        obstacles=[obstacle], algorithm="pp1", grid_resolution=1.0,
        bounds={"x_min": -10, "x_max": 50, "y_min": -40, "y_max": 40},
    )
    assert len(plan.waypoints) > 2
    assert is_path_clear(plan.waypoints, [obstacle])
    assert plan.total_distance > 40


def test_planner_returns_altitude_inside_flight_band():
    """请求 z=0，但库的飞行带是真高 10–120 m：输出航点应被抬进带内"""
    plan = plan_path(
        uav_id="u", task_id="t",
        start=Position(x=0, y=0), goal=Position(x=60, y=0),
        obstacles=[], algorithm="pp1",
    )
    zs = [wp.position.z for wp in plan.waypoints]

    assert zs and all(10.0 - 1e-6 <= z <= 120.0 + 1e-6 for z in zs)


def test_is_path_clear_rejects_straight_line_through_obstacle():
    obstacle = Obstacle(center=Position(x=30, y=0), radius=1.0)
    straight = plan_path(
        uav_id="u", task_id="t",
        start=Position(x=0, y=0), goal=Position(x=60, y=0),
        obstacles=[], algorithm="pp1",
    )
    assert not is_path_clear(straight.waypoints, [obstacle])
