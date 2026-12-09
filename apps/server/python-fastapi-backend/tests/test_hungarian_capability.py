"""匈牙利：能力过滤与往返代价

要固定住两个性质：
1. 不可行配对**不能被派**，任务必须进 unassigned（而不是解出来又静默丢掉）；
2. 往返代价 ×2 是全局常数，**不改变最优指派**——真正改变选机的是能力过滤。
"""

import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation.hungarian import hungarian_allocate

#: 单程 1000 m → 往返 2000 m → 200 Wh（epm=0.1），15 m/s 下往返 133.3 s
DIST = 1000.0


def _uav(*, payload=8.0, battery=1000.0, speed=15.0, uid="uav-a", x=0.0) -> UAV:
    return UAV(
        id=uid, position=Position(x=x, y=0, z=0),
        speed=speed, max_payload=payload, battery=battery,
    )


def _task(*, payload=1.0, x=DIST, time_limit=None, tid="t1") -> Task:
    return Task(
        id=tid, position=Position(x=x, y=0, z=0),
        priority=TaskPriority.MEDIUM, payload_weight=payload, time_limit=time_limit,
    )


def test_overload_is_rejected_not_assigned():
    """3 kg 机 + 5 kg 任务：解出来也不能派，必须进 unassigned"""
    allocs, unassigned = hungarian_allocate([_uav(payload=3.0)], [_task(payload=5.0)])
    assert allocs == []
    assert unassigned == ["t1"]


def test_capability_off_reproduces_old_behaviour():
    """开关关掉时必须能复现改造前的超载派单，证明差异只来自 capability"""
    allocs, unassigned = hungarian_allocate(
        [_uav(payload=3.0)], [_task(payload=5.0)], capability=False,
    )
    assert len(allocs) == 1
    assert unassigned == []
    assert allocs[0].uav_id == "uav-a"


def test_energy_shortfall_is_rejected():
    # 200 Wh 需求 + 10%×210 = 21 → 221 > 210，不够
    allocs, unassigned = hungarian_allocate([_uav(battery=210.0)], [_task()])
    assert allocs == [] and unassigned == ["t1"]
    # 230 Wh：200 + 23 = 223 ≤ 230
    allocs, _ = hungarian_allocate([_uav(battery=230.0)], [_task()])
    assert len(allocs) == 1


def test_time_limit_is_round_trip():
    # 往返 2000 m / 15 m/s = 133.3 s；只算单程 66.7 s 会误判为可行
    allocs, unassigned = hungarian_allocate([_uav(speed=15.0)], [_task(time_limit=130.0)])
    assert allocs == [] and unassigned == ["t1"]
    allocs, _ = hungarian_allocate([_uav(speed=15.0)], [_task(time_limit=140.0)])
    assert len(allocs) == 1


def test_round_trip_doubles_cost_without_changing_assignment():
    uavs = [_uav(uid="a"), _uav(uid="b", x=50.0)]
    tasks = [_task(tid="t1", x=1000.0), _task(tid="t2", x=200.0)]
    # 关掉选机附加项：本例只验证 ×2 的纯比例性质，附加项会破坏精确倍数
    on, _ = hungarian_allocate(uavs, tasks, capability=False, round_trip=True, selection_weight=0.0)
    off, _ = hungarian_allocate(uavs, tasks, capability=False, round_trip=False, selection_weight=0.0)

    pairs_on = sorted((a.uav_id, a.task_id) for a in on)
    pairs_off = sorted((a.uav_id, a.task_id) for a in off)
    assert pairs_on == pairs_off, "×2 是全局常数，不应改变指派"

    cost_on = {(a.uav_id, a.task_id): a.estimated_cost for a in on}
    cost_off = {(a.uav_id, a.task_id): a.estimated_cost for a in off}
    for key in cost_on:
        assert cost_on[key] == pytest.approx(cost_off[key] * 2)


def test_heavy_task_goes_to_capable_uav():
    """一架装不下、一架装得下：必须落到装得下的那架"""
    uavs = [_uav(uid="small", payload=3.0), _uav(uid="big", payload=8.0)]
    tasks = [_task(tid="light", payload=1.0, x=500.0), _task(tid="heavy", payload=5.0, x=800.0)]
    allocs, unassigned = hungarian_allocate(uavs, tasks)
    assert unassigned == []
    mapping = {a.task_id: a.uav_id for a in allocs}
    assert mapping["heavy"] == "big"
    assert len(allocs) == 2


def test_all_pairs_infeasible_leaves_tasks_unassigned():
    allocs, unassigned = hungarian_allocate(
        [_uav(payload=3.0)],
        [_task(tid="t1", payload=5.0), _task(tid="t2", payload=6.0, x=600.0)],
    )
    assert allocs == []
    assert unassigned == ["t1", "t2"]


def test_external_cost_matrix_still_gets_capability_filter():
    """外部注入代价矩阵（统筹器预过滤）仍然叠加能力过滤，不能绕过"""
    allocs, unassigned = hungarian_allocate(
        [_uav(payload=3.0)], [_task(payload=5.0)], cost_matrix=[[1.0]],
    )
    assert allocs == [] and unassigned == ["t1"]
