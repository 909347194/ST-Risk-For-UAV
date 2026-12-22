"""规模三态：任务数 = / < / > 无人机数

单基站下三种规模的行为各不相同，而且"说几架就几架"这条规则只在任务数 ≥ 机数
时才有意义。这里把三态的**期望语义**钉住：

* 相等：每架各一趟，无未分配；
* 任务少：只派够用的架数，其余闲置——不能硬凑出空架次；
* 任务多：一架一趟的算法（hungarian）必然留下未分配并给原因；
  支持串飞的算法（de）应覆盖全部，且 require_all_uavs 时每架都出一趟。
"""

import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.services.task_allocation.service import allocate_full

EPM = 0.1


def _uav(uid: str, *, battery: float = 1500.0, payload: float = 8.0) -> UAV:
    """所有机同坐标——单基站模型的前提"""
    return UAV(
        id=uid,
        position=Position(x=0.0, y=0.0, z=0.0),
        speed=15.0,
        max_payload=payload,
        battery=battery,
    )


def _task(tid: str, x: float, *, payload: float = 0.0) -> Task:
    return Task(
        id=tid,
        position=Position(x=x, y=0.0, z=0.0),
        priority=TaskPriority.MEDIUM,
        payload_weight=payload,
    )


def _run(uavs, tasks, algorithm="hungarian", *, require_all_uavs=True, **params):
    """hungarian 不认 seed / 其它算法参数，统一用 kwargs 兜住"""
    allocations, unassigned, _plans, sorties, reasons = allocate_full(
        uavs,
        tasks,
        algorithm,
        params=params or None,
        energy_strategy="none",
        require_all_uavs=require_all_uavs,
    )
    return allocations, unassigned, sorties, reasons


def _flight_uavs(sorties) -> set[str]:
    return {s.uav_id for s in sorties}


def _covered_tasks(sorties) -> set[str]:
    return {tid for s in sorties for tid in s.task_ids}


# ── 任务数 == 机数 ───────────────────────────────────────────────

def test_equal_counts_every_uav_flies_once():
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task("t0", 600.0), _task("t1", 1200.0), _task("t2", 1800.0)]

    allocations, unassigned, sorties, _ = _run(uavs, tasks, "hungarian")

    assert unassigned == []
    assert len(sorties) == 3
    assert _flight_uavs(sorties) == {"a", "b", "c"}
    assert _covered_tasks(sorties) == {"t0", "t1", "t2"}
    assert all(len(s.task_ids) == 1 for s in sorties)      # 一架一趟，不串飞
    assert all(s.feasible for s in sorties)


def test_equal_counts_de_also_uses_every_uav():
    """de 默认会为省代价把多点串给同一架；require_all_uavs 后必须三架都出勤"""
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task("t0", 600.0), _task("t1", 1200.0), _task("t2", 1800.0)]

    _, unassigned, sorties, _ = _run(uavs, tasks, "de", seed=0)

    assert unassigned == []
    assert len(sorties) == 3
    assert _flight_uavs(sorties) == {"a", "b", "c"}
    assert _covered_tasks(sorties) == {"t0", "t1", "t2"}


# ── 任务数 < 机数 ───────────────────────────────────────────────

def test_fewer_tasks_than_uavs_only_needed_ones_fly():
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task("t0", 600.0), _task("t1", 1200.0)]

    _, unassigned, sorties, _ = _run(uavs, tasks, "hungarian")

    assert unassigned == []
    assert len(sorties) == 2                  # 任务只有两个，不能凭空多出架次
    assert len(_flight_uavs(sorties)) == 2
    assert _covered_tasks(sorties) == {"t0", "t1"}


def test_fewer_tasks_never_produces_empty_sortie():
    """require_all_uavs 在任务不足时不得制造"无任务架次" """
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task("t0", 600.0)]

    for algorithm in ("hungarian", "cw", "de"):
        _, unassigned, sorties, _ = _run(uavs, tasks, algorithm, seed=0)
        assert unassigned == []
        assert len(sorties) == 1, f"{algorithm} 应只出 1 趟"
        assert all(s.task_ids for s in sorties), f"{algorithm} 出现空架次"
        assert _covered_tasks(sorties) == {"t0"}


# ── 任务数 > 机数 ───────────────────────────────────────────────

def test_more_tasks_than_uavs_hungarian_leaves_rest_unassigned():
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task(f"t{i}", 300.0 * (i + 1)) for i in range(5)]

    _, unassigned, sorties, reasons = _run(uavs, tasks, "hungarian")

    assert len(sorties) == 3                    # 一架一趟，上限就是机数
    assert _flight_uavs(sorties) == {"a", "b", "c"}
    assert len(unassigned) == 2
    assert set(unassigned).isdisjoint(_covered_tasks(sorties))
    for tid in unassigned:
        assert reasons[tid], f"{tid} 缺原因说明"


def test_more_tasks_than_uavs_de_covers_all_and_everyone_flies():
    """能串飞时应当全覆盖，同时仍满足"每架都出一趟" """
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task(f"t{i}", 300.0 * (i + 1)) for i in range(5)]

    _, unassigned, sorties, _ = _run(uavs, tasks, "de", seed=0)

    assert unassigned == []
    assert len(sorties) == 3
    assert _flight_uavs(sorties) == {"a", "b", "c"}
    assert _covered_tasks(sorties) == {f"t{i}" for i in range(5)}
    assert all(s.feasible for s in sorties)


def test_more_tasks_than_uavs_but_too_far_stays_unassigned():
    """远到改派也飞不了时，多出来的任务如实进未分配，不硬塞"""
    uavs = [_uav("a", battery=300.0), _uav("b", battery=300.0)]
    tasks = [_task("near", 300.0), _task("mid", 600.0), _task("far", 9000.0)]

    _, unassigned, sorties, reasons = _run(uavs, tasks, "hungarian")

    assert "far" in unassigned                     # 9000 m 往返 1800 Wh > 300 Wh
    assert reasons["far"]
    assert "far" not in _covered_tasks(sorties)
    # 剩下两个点仍应被正常派出去
    assert len(sorties) == 2
    assert all(s.feasible for s in sorties)
