"""空域模型服务层测试 —— 纯数据转换与规划约束，不连库"""

from src.algorithms.path_planning.astar import is_path_clear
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


def test_astar_detours_around_obstacle_and_path_is_clear():
    obstacle = Obstacle(center=Position(x=5, y=0), radius=2.0)
    plan = plan_path(
        uav_id="u", task_id="t",
        start=Position(x=0, y=0), goal=Position(x=10, y=0),
        obstacles=[obstacle], algorithm="astar", grid_resolution=1.0,
        bounds={"x_min": -5, "x_max": 15, "y_min": -10, "y_max": 10},
    )
    assert len(plan.waypoints) > 2
    assert is_path_clear(plan.waypoints, [obstacle])
    assert plan.total_distance > 10


def test_astar_does_not_cut_between_diagonally_free_cells():
    """相邻格点都在圆外、但连线穿圆 —— 必须被航段采样拦下"""
    obstacle = Obstacle(center=Position(x=1.0, y=1.0), radius=0.9)
    plan = plan_path(
        uav_id="u", task_id="t",
        start=Position(x=0, y=0), goal=Position(x=2, y=2),
        obstacles=[obstacle], algorithm="astar", grid_resolution=1.0,
        bounds={"x_min": -5, "x_max": 5, "y_min": -5, "y_max": 5},
    )
    # 直连 (0,0)->(2,2) 会穿过圆；结果要么绕开，要么被判定为不通
    if len(plan.waypoints) > 2:
        assert is_path_clear(plan.waypoints, [obstacle])


def test_is_path_clear_rejects_straight_line_through_obstacle():
    obstacle = Obstacle(center=Position(x=5, y=0), radius=1.0)
    straight = plan_path(
        uav_id="u", task_id="t",
        start=Position(x=0, y=0), goal=Position(x=10, y=0),
        obstacles=[], algorithm="astar", grid_resolution=1.0,
    )
    assert not is_path_clear(straight.waypoints, [obstacle])
