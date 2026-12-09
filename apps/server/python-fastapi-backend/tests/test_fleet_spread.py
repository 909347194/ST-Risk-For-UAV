"""出勤均衡：说了"派 N 架"，N 架就都得出勤

cw/de 以总代价最小为目标，会把多个点串给同一架机、另一架闲置。用户看到的是
"只派了两架"，而这既不是 bug 也不是运力不足——是求解目标里根本没有"每架都要飞"
这一项。``spread_to_all_uavs`` 做一次最小修补，且只在能力判定允许时搬。
"""

import pytest

from src.domain.models import Position, Task, TaskAllocation, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation._common import spread_to_all_uavs


def _uav(*, uid, battery=1500.0, payload=8.0) -> UAV:
    return UAV(id=uid, position=Position(x=0, y=0, z=0),
               speed=10.0, max_payload=payload, battery=battery)


def _task(*, tid, x, payload=1.0) -> Task:
    return Task(id=tid, position=Position(x=x, y=0, z=0),
                priority=TaskPriority.MEDIUM, payload_weight=payload)


def _alloc(uav_id, task_id, seq, route_id=None) -> TaskAllocation:
    return TaskAllocation(
        uav_id=uav_id, task_id=task_id, estimated_cost=0.0,
        route_id=route_id or f"{uav_id}#0", route_seq=seq,
    )


def test_tasks_are_spread_to_idle_uavs():
    """一架机串了 3 个点、另两架闲置 → 修补后 3 架各有 1 趟"""
    uavs = [_uav(uid="a"), _uav(uid="b"), _uav(uid="c")]
    tasks = [_task(tid="t0", x=300.0), _task(tid="t1", x=600.0), _task(tid="t2", x=900.0)]
    allocs = [_alloc("a", "t0", 0), _alloc("a", "t1", 1), _alloc("a", "t2", 2)]

    spread_to_all_uavs(uavs, tasks, allocs, energy_per_meter=0.1, sigma_ratio=0.1)

    used = {a.uav_id for a in allocs}
    assert used == {"a", "b", "c"}
    # 每个任务仍然只被派一次，没有凭空多出来
    assert sorted(a.task_id for a in allocs) == ["t0", "t1", "t2"]
    # 原路线剩下的任务顺序必须是连续的
    for uav_id in used:
        seqs = sorted(a.route_seq for a in allocs if a.uav_id == uav_id)
        assert seqs == list(range(len(seqs)))


def test_infeasible_task_is_not_forced_onto_idle_uav():
    """超载任务不能为了"凑出勤"硬塞给飞不了的机——宁可少派一架"""
    uavs = [_uav(uid="light", payload=3.0), _uav(uid="heavy", payload=8.0)]
    # light 可用 2.7 kg，两个点都是重载，谁都接不了
    tasks = [_task(tid="t0", x=300.0, payload=6.0), _task(tid="t1", x=400.0, payload=7.0)]
    allocs = [_alloc("heavy", "t0", 0), _alloc("heavy", "t1", 1)]

    spread_to_all_uavs(uavs, tasks, allocs)

    assert {a.uav_id for a in allocs} == {"heavy"}      # 搬不动就保持原样


def test_whole_route_is_reassigned_before_splitting():
    """cw 把同机的两点拆成两条单点路线时，整条改派优先于拆分"""
    uavs = [_uav(uid="a"), _uav(uid="b")]
    tasks = [_task(tid="t0", x=300.0), _task(tid="t1", x=600.0)]
    allocs = [_alloc("a", "t0", 0, "a#0"), _alloc("a", "t1", 0, "a#1")]

    spread_to_all_uavs(uavs, tasks, allocs)

    by_uav = {a.uav_id: a for a in allocs}
    assert set(by_uav) == {"a", "b"}
    # 整条搬走：被搬的那条保持 route_seq 从 0 开始，不出现空洞
    for uav_id in ("a", "b"):
        seqs = sorted(a.route_seq for a in allocs if a.uav_id == uav_id)
        assert seqs == list(range(len(seqs)))


def test_single_uav_task_matrix_is_untouched():
    """每架机本来就各有一个点：不该有任何搬动"""
    uavs = [_uav(uid="a"), _uav(uid="b")]
    tasks = [_task(tid="t0", x=300.0), _task(tid="t1", x=600.0)]
    allocs = [_alloc("a", "t0", 0), _alloc("b", "t1", 0)]

    spread_to_all_uavs(uavs, tasks, allocs)

    assert [(a.uav_id, a.task_id, a.route_seq) for a in allocs] == [
        ("a", "t0", 0), ("b", "t1", 0)
    ]


def test_no_allocation_returns_early():
    assert spread_to_all_uavs([_uav(uid="a")], [_task(tid="t0", x=1.0)], []) == []
