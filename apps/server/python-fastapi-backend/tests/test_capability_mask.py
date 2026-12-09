"""能力过滤与往返距离 — L1 单任务可行性

判据口径（与 Phase 1 设计一致）：
  * 载荷：payload ≤ max_payload
  * 电量：往返能耗 + 10% 电池 ≤ 电池
  * 时限：往返时长 ≤ time_limit

数值都取在**边界上**，确认 `≤` 是可行、`>` 才不可行——差 1 个单位就翻转，
这类边界最容易在实现里写成 `<`。
"""

import numpy as np
import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation._common import (
    BIG_COST,
    build_cost_matrix,
    build_distance_matrix,
    capability_mask,
    route_total_distance,
)

#: 单程 900 m：往返 1800 m，能耗 180 Wh（epm=0.1），15 m/s 下往返 120 s
DIST = 900.0


def _uav(*, payload=3.0, battery=200.0, speed=15.0, uid="uav-a", x=0.0) -> UAV:
    return UAV(
        id=uid, position=Position(x=x, y=0, z=0),
        speed=speed, max_payload=payload, battery=battery,
    )


def _task(*, payload=1.0, time_limit=None, tid="task-a", x=DIST) -> Task:
    return Task(
        id=tid, position=Position(x=x, y=0, z=0),
        priority=TaskPriority.MEDIUM, payload_weight=payload, time_limit=time_limit,
    )


def test_payload_boundary():
    # 默认留 10% 余量：3.0 kg 机可用 2.7 kg，不允许刚好卡边
    assert capability_mask([_uav(payload=3.0)], [_task(payload=2.7)])[0, 0]
    assert not capability_mask([_uav(payload=3.0)], [_task(payload=2.71)])[0, 0]
    # 只有显式关掉余量（margin=0）才允许装到满
    assert capability_mask(
        [_uav(payload=3.0)], [_task(payload=3.0)], payload_margin_ratio=0.0
    )[0, 0]


def test_energy_boundary():
    # 往返 180 Wh + 10%×200 = 20 Wh → 恰好 200 Wh，可行
    assert capability_mask([_uav(battery=200.0)], [_task()])[0, 0]
    # 电池少 1 Wh → 199.9 > 199，不可行
    assert not capability_mask([_uav(battery=199.0)], [_task()])[0, 0]


def test_time_limit_boundary():
    # 往返 1800 m / 15 m/s = 120 s
    assert capability_mask([_uav()], [_task(time_limit=120.0)])[0, 0]
    assert not capability_mask([_uav()], [_task(time_limit=119.0)])[0, 0]
    # 没给时限不判
    assert capability_mask([_uav()], [_task(time_limit=None)])[0, 0]


def test_close_loop_is_stricter():
    # 电池 150 Wh：单程 90 + 15 = 105 可行；往返 180 + 15 = 195 不可行
    uav, task = _uav(battery=150.0), _task()
    assert capability_mask([uav], [task], close_loop=False)[0, 0]
    assert not capability_mask([uav], [task], close_loop=True)[0, 0]


def test_same_base_same_model_rows_identical():
    """同坐标同参数的机，mask 行必须一样——退化要如实反映，不能靠 mask 掩盖"""
    tasks = [_task(tid="t1"), _task(tid="t2", x=300.0)]
    mask = capability_mask([_uav(uid="a"), _uav(uid="b")], tasks)
    assert np.array_equal(mask[0], mask[1])


def test_mask_shape_and_dtype():
    mask = capability_mask([_uav(), _uav(uid="b")], [_task()])
    assert mask.shape == (2, 1)
    assert mask.dtype == bool


def test_route_total_distance_single_task_is_round_trip():
    # 航程判定必须用**纯距离**矩阵：build_cost_matrix 对任务列乘了优先级权重，
    # 拿它算航程会把 urgent 任务的距离放大 3 倍（既有实现的坑，见函数文档）
    uavs, tasks = [_uav()], [_task()]
    matrix = build_distance_matrix(uavs, tasks)
    n_uav = len(uavs)
    assert route_total_distance(matrix, n_uav, len(tasks), 0, [0], close_loop=True) == pytest.approx(2 * DIST)
    assert route_total_distance(matrix, n_uav, len(tasks), 0, [0], close_loop=False) == pytest.approx(DIST)


def test_weighted_matrix_inflates_distance():
    """留证：加权矩阵只对"指向任务"的列乘权重，往返因此变成 (w+1)d 而不是 2d

    去程 uav→task 加权、回程 task→uav 不加权，两边不对称——这种偏差比统一放大
    更难被发现，所以航程/能量判定必须换纯距离矩阵。
    """
    uavs, tasks = [_uav()], [_task()]   # medium → 权重 1.5
    weighted = build_cost_matrix(uavs, tasks)
    assert route_total_distance(weighted, 1, 1, 0, [0]) == pytest.approx(DIST * 1.5 + DIST)


def test_route_total_distance_multi_stop_closes_loop():
    """0 → 900 → 300 → 回 0：去程 900+600，回程 300"""
    uavs = [_uav()]
    tasks = [_task(tid="t0", x=DIST), _task(tid="t1", x=300.0)]
    matrix = build_distance_matrix(uavs, tasks)
    closed = route_total_distance(matrix, 1, 2, 0, [0, 1], close_loop=True)
    open_ = route_total_distance(matrix, 1, 2, 0, [0, 1], close_loop=False)
    assert open_ == pytest.approx(900.0 + 600.0)
    assert closed - open_ == pytest.approx(300.0)


def test_route_total_distance_empty_route():
    matrix = build_distance_matrix([_uav()], [_task()])
    assert route_total_distance(matrix, 1, 1, 0, []) == 0.0


def test_big_cost_is_far_above_any_real_distance():
    assert BIG_COST > 1e6
