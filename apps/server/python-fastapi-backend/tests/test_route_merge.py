"""同一架机的多条路线并成一趟

cw 偶发不合并：同一架机挂着两三条单点路线，界面上就成了"3 架机出 4 条航线"。
单基站模型下先后飞两趟等价于串飞一趟——只要电量与载荷装得下。
"""

from src.domain.models import Position, Task, TaskAllocation, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation._common import merge_same_uav_routes


def _uav(*, battery=1500.0, payload=8.0) -> UAV:
    return UAV(id="a", position=Position(x=0, y=0, z=0),
               speed=10.0, max_payload=payload, battery=battery)


def _task(tid, x, *, payload=1.0) -> Task:
    return Task(id=tid, position=Position(x=x, y=0, z=0),
                priority=TaskPriority.MEDIUM, payload_weight=payload)


def _alloc(task_id, *, route_id, seq) -> TaskAllocation:
    return TaskAllocation(uav_id="a", task_id=task_id, estimated_cost=0.0,
                          route_id=route_id, route_seq=seq)


def test_two_single_routes_merge_when_energy_allows():
    tasks = [_task("t0", 300.0), _task("t1", 600.0)]
    allocs = [_alloc("t0", route_id="a#0", seq=0), _alloc("t1", route_id="a#1", seq=0)]

    merge_same_uav_routes([_uav()], tasks, allocs)

    assert len({a.route_id for a in allocs}) == 1        # 一架机只留一趟
    assert sorted(a.route_seq for a in allocs) == [0, 1]  # 顺序重排，不留空洞


def test_routes_stay_split_when_energy_is_short():
    """电量装不下两趟往返时保持分开——不能编一条飞不回来的航线"""
    tasks = [_task("t0", 1500.0), _task("t1", 3000.0)]
    allocs = [_alloc("t0", route_id="a#0", seq=0), _alloc("t1", route_id="a#1", seq=0)]

    # 300 Wh：(1500+1500) + (1500+3000+4500) 的单趟合并必然超
    merge_same_uav_routes([_uav(battery=300.0)], tasks, allocs)

    assert len({a.route_id for a in allocs}) == 2


def test_routes_stay_split_when_payload_is_short():
    tasks = [_task("t0", 300.0, payload=2.0), _task("t1", 600.0, payload=2.0)]
    allocs = [_alloc("t0", route_id="a#0", seq=0), _alloc("t1", route_id="a#1", seq=0)]

    # 3 kg 机留 10% 余量只有 2.7 kg，两个 2 kg 点合起来 4 kg 装不下
    merge_same_uav_routes([_uav(payload=3.0)], tasks, allocs)

    assert len({a.route_id for a in allocs}) == 2


def test_single_route_is_untouched():
    tasks = [_task("t0", 300.0)]
    allocs = [_alloc("t0", route_id="a#0", seq=0)]

    merge_same_uav_routes([_uav()], tasks, allocs)

    assert [(a.task_id, a.route_id, a.route_seq) for a in allocs] == [("t0", "a#0", 0)]
