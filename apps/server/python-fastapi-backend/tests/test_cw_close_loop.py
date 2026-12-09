"""CW 闭环：返程计入航程/能量，且不被优先级权重虚增

三个要固定住的性质：
1. 闭环比开环多出的距离恰好是"最后一点 → 起点"；
2. 航程卡在返程上的任务，开环判可行、闭环判不可行（证明返程真的算进去了）；
3. urgent 任务在加权矩阵下会被虚增，但闭环用纯距离判定，不能因此误拒。
"""

import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation._common import (
    build_distance_matrix,
    route_total_distance,
)
from src.algorithms.task_allocation.clarke_wright import ClarkeWrightSolver
from src.algorithms.task_allocation.clarke_wright.encoding import route_segment_costs


def _uav(*, battery=1000.0, payload=8.0, x=0.0) -> UAV:
    return UAV(
        id="uav-0", position=Position(x=x, y=0, z=0),
        speed=10.0, max_payload=payload, battery=battery,
    )


def _task(*, x, priority=TaskPriority.MEDIUM, payload=1.0, tid="t") -> Task:
    return Task(
        id=tid, position=Position(x=x, y=0, z=0),
        priority=priority, payload_weight=payload,
    )


def test_close_loop_segment_is_return_leg():
    uavs = [_uav()]
    tasks = [_task(x=600.0, tid="t0"), _task(x=200.0, tid="t1")]
    matrix = build_distance_matrix(uavs, tasks)

    open_ = route_segment_costs(matrix, 1, 2, 0, [0, 1], close_loop=False)
    closed = route_segment_costs(matrix, 1, 2, 0, [0, 1], close_loop=True)

    # 0→600 (600) → 200 (400)
    assert open_ == pytest.approx([600.0, 400.0])
    # 末尾多一段 200→0
    assert len(closed) == len(open_) + 1
    assert closed[-1] == pytest.approx(200.0)
    assert sum(closed) - sum(open_) == pytest.approx(200.0)


def test_range_border_only_rejected_by_close_loop():
    """单程 1100 m 在 2000 m 航程内，往返 2200 m 超出——只有闭环能拦住"""
    uav, task = _uav(battery=200.0), _task(x=1100.0)   # 航程 = 200/0.1 = 2000 m
    open_solver = ClarkeWrightSolver([uav], [task], close_loop=False)
    closed_solver = ClarkeWrightSolver([uav], [task], close_loop=True)

    assert open_solver._feasible(0, [[0]]) is True
    assert closed_solver._feasible(0, [[0]]) is False


def test_urgent_task_not_inflated_by_priority_weight():
    """urgent 权重 3.0：加权矩阵算往返会虚增到 4800 m，纯距离只有 2400 m

    航程上限 3000 m（battery 300 Wh / 0.1）。修复前用加权矩阵会把这条本来
    可行的任务判成飞不到。
    """
    uav, task = _uav(battery=300.0), _task(x=1200.0, priority=TaskPriority.URGENT)
    solver = ClarkeWrightSolver([uav], [task], close_loop=True)

    assert route_total_distance(solver.cost_matrix, 1, 1, 0, [0]) == pytest.approx(1200.0 * 3 + 1200.0)
    assert route_total_distance(solver.dist_matrix, 1, 1, 0, [0]) == pytest.approx(2400.0)
    assert solver._feasible(0, [[0]]) is True


def test_close_loop_keeps_single_task_assignable_within_range():
    """往返在航程内的任务，闭环也必须能分配（不能一刀切全拒）"""
    uav, task = _uav(battery=300.0), _task(x=1200.0)
    solver = ClarkeWrightSolver([uav], [task], close_loop=True)
    assert solver.solve()[0] == [[0]]
