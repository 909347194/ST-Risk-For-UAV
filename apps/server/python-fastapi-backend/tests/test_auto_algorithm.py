"""自动选算法：用户不选算法，系统按场景决定

规则按**结果**判断而不是按名字猜：

1. 先一架机一趟（hungarian）；
2. 剩下的点若"谁都飞不了"（载荷/电量硬约束），串飞只会更糟，如实报原因；
3. 只有"有机能飞、只是机不够分"才换 cw 串飞，且串飞后未分配更少才采纳。
"""

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.services.task_allocation.service import allocate_auto


def _uav(uid: str, *, battery: float = 1500.0, payload: float = 8.0) -> UAV:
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


def _auto(uavs, tasks, **kwargs):
    algorithm, allocations, unassigned, _plans, sorties, reasons = allocate_auto(
        uavs, tasks, energy_strategy="none", **kwargs
    )
    return algorithm, allocations, unassigned, sorties, reasons


def test_equal_counts_picks_one_task_per_uav():
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task(f"t{i}", 600.0 * (i + 1)) for i in range(3)]

    algorithm, _, unassigned, sorties, _ = _auto(uavs, tasks)

    assert algorithm == "hungarian"        # 不需要串飞就不该上串飞
    assert unassigned == []
    assert len(sorties) == 3
    assert {s.uav_id for s in sorties} == {"a", "b", "c"}


def test_fewer_tasks_picks_one_task_per_uav():
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task("t0", 600.0), _task("t1", 1200.0)]

    algorithm, _, unassigned, sorties, _ = _auto(uavs, tasks)

    assert algorithm == "hungarian"
    assert unassigned == []
    assert len(sorties) == 2               # 任务不够就不该多派


def test_more_tasks_switches_to_route_merging():
    """5 个点 3 架机：一架一趟装不下，自动改用串飞并全覆盖"""
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task(f"t{i}", 300.0 * (i + 1)) for i in range(5)]

    algorithm, allocations, unassigned, sorties, _ = _auto(uavs, tasks)

    assert algorithm == "cw"               # 换算法的唯一理由：运力不足
    assert unassigned == []
    assert {tid for s in sorties for tid in s.task_ids} == {f"t{i}" for i in range(5)}
    assert {s.uav_id for s in sorties} == {"a", "b", "c"}


def test_hard_constraints_do_not_trigger_route_merging():
    """7 kg 的任务谁都装不下：串飞也救不了，不该白跑一遍 cw"""
    uavs = [_uav("a", payload=3.0), _uav("b", payload=3.0), _uav("c", payload=3.0)]
    tasks = [_task("t0", 300.0), _task("t1", 600.0), _task("heavy", 900.0, payload=7.0)]

    algorithm, _, unassigned, sorties, reasons = _auto(uavs, tasks)

    assert algorithm == "hungarian"        # 硬约束不换算法，结论一样
    assert unassigned == ["heavy"]
    assert reasons["heavy"]
    assert "载荷" in reasons["heavy"][0]
    assert len(sorties) == 2
