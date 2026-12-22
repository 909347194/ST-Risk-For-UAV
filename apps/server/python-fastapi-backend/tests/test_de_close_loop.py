"""DE 闭环：返程计入代价值与航程，deadline 按往返总时长

与 CW 同一套口径，但 DE 多一层：`decode` 用加权矩阵排顺序，`fitness` 又拿它
当航程。这里要固定住"目标用加权、约束用纯距离"已经分开。
"""

import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation.differential_evolution import DiscreteDESolver


def _uav(*, battery=1000.0, payload=8.0, speed=10.0) -> UAV:
    return UAV(
        id="uav-0", position=Position(x=0, y=0, z=0),
        speed=speed, max_payload=payload, battery=battery,
    )


def _task(*, x, priority=TaskPriority.MEDIUM, time_limit=None, tid="t") -> Task:
    return Task(
        id=tid, position=Position(x=x, y=0, z=0),
        priority=priority, payload_weight=1.0, time_limit=time_limit,
    )


def test_compute_path_costs_adds_return_leg():
    uavs = [_uav()]
    tasks = [_task(x=100.0, tid="t0"), _task(x=300.0, tid="t1")]
    solver = DiscreteDESolver(uavs, tasks, seed=0, close_loop=True)
    costs = solver.compute_path_costs({0: [0, 1]})
    # 0→100 (100) → 300 (200)，再回 0 (300)
    assert len(costs[0]) == 3
    assert costs[0][-1] == pytest.approx(300.0)


def test_open_close_path_costs_differ_exactly_by_return_leg():
    uavs = [_uav()]
    tasks = [_task(x=100.0, tid="t0")]
    closed = DiscreteDESolver(uavs, tasks, seed=0, close_loop=True).compute_path_costs({0: [0]})[0]
    open_ = DiscreteDESolver(uavs, tasks, seed=0, close_loop=False).compute_path_costs({0: [0]})[0]
    assert len(closed) == len(open_) + 1
    assert closed[-1] == pytest.approx(100.0)
    assert sum(closed) - sum(open_) == pytest.approx(100.0)


def test_range_border_only_penalised_with_close_loop():
    """单程 600 m 在 1000 m 航程内，往返 1200 m 超出"""
    uav, task = _uav(battery=100.0), _task(x=600.0)   # 航程 = 100/0.1 = 1000 m
    open_solver = DiscreteDESolver([uav], [task], uav_max_ranges=[1000.0], seed=0, close_loop=False)
    closed_solver = DiscreteDESolver([uav], [task], uav_max_ranges=[1000.0], seed=0, close_loop=True)
    assert open_solver.evaluate_constrained([0]) < closed_solver.evaluate_constrained([0])


def test_urgent_range_check_uses_pure_distance():
    """urgent 权重 3.0：加权往返 2400 m，纯距离 1200 m，航程上限 2000 m

    修复前用加权矩阵判航程会误判超程；现在目标仍加权、约束用纯距离。
    """
    uav, task = _uav(battery=200.0), _task(x=600.0, priority=TaskPriority.URGENT)
    solver = DiscreteDESolver([uav], [task], uav_max_ranges=[2000.0], seed=0, close_loop=True)
    # 无航程/时限违反时，fitness 只由加权代价值与飞行时间构成
    base = solver.evaluate_constrained([0])
    assert base == pytest.approx(600.0 * 3 + 600.0 + 0.5 * (1200.0 / 10.0))


def test_deadline_is_round_trip_duration():
    """time_limit 按往返总时长判：600 m 单程 60 s，往返 120 s"""
    uav = _uav(speed=10.0)
    # 往返 120 s ≤ 130 s：不违反
    ok = DiscreteDESolver([uav], [_task(x=600.0, time_limit=130.0)], seed=0, close_loop=True)
    # 往返 120 s > 100 s：违反
    bad = DiscreteDESolver([uav], [_task(x=600.0, time_limit=100.0)], seed=0, close_loop=True)
    assert bad.evaluate_constrained([0]) - ok.evaluate_constrained([0]) == pytest.approx(500.0 * 0.5)


def test_single_task_cost_is_weighted_outbound():
    """闭环单任务代价 = 去程加权 + 回程纯距离"""
    uav, task = _uav(), _task(x=500.0)   # medium → 1.5
    solver = DiscreteDESolver([uav], [task], seed=0, close_loop=True)
    # 矩阵索引：0 为 UAV，n_uav + 0 = 1 为任务
    assert solver.cost_matrix[0][1] == pytest.approx(500.0 * 1.5)
    assert solver.dist_matrix[0][1] == pytest.approx(500.0)
