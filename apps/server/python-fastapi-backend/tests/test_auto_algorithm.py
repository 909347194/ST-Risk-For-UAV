"""Automatic MPNN dispatch uses additional rounds only for feasible stops."""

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

    assert algorithm == "mpnn_hungarian"        # 不需要串飞就不该上串飞
    assert unassigned == []
    assert len(sorties) == 3
    assert {s.uav_id for s in sorties} == {"a", "b", "c"}


def test_fewer_tasks_picks_one_task_per_uav():
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task("t0", 600.0), _task("t1", 1200.0)]

    algorithm, _, unassigned, sorties, _ = _auto(uavs, tasks)

    assert algorithm == "mpnn_hungarian"
    assert unassigned == []
    assert len(sorties) == 2               # 任务不够就不该多派


def test_more_tasks_switches_to_route_merging():
    """5 个点 3 架机：一架一趟装不下，自动改用串飞并全覆盖"""
    uavs = [_uav("a"), _uav("b"), _uav("c")]
    tasks = [_task(f"t{i}", 300.0 * (i + 1)) for i in range(5)]

    algorithm, allocations, unassigned, sorties, _ = _auto(uavs, tasks)

    assert algorithm == "mpnn_multi"               # 后续轮次完成串飞
    assert unassigned == []
    assert {tid for s in sorties for tid in s.task_ids} == {f"t{i}" for i in range(5)}
    assert {s.uav_id for s in sorties} == {"a", "b", "c"}


def test_hard_constraints_do_not_trigger_route_merging():
    """7 kg 的任务谁都装不下：串飞也救不了，不应继续匹配"""
    uavs = [_uav("a", payload=3.0), _uav("b", payload=3.0), _uav("c", payload=3.0)]
    tasks = [_task("t0", 300.0), _task("t1", 600.0), _task("heavy", 900.0, payload=7.0)]

    algorithm, _, unassigned, sorties, reasons = _auto(uavs, tasks)

    assert algorithm == "mpnn_hungarian"        # 硬约束不换算法，结论一样
    assert unassigned == ["heavy"]
    assert reasons["heavy"]
    assert "载荷" in reasons["heavy"][0]
    assert len(sorties) == 2


def test_shared_tasks_have_distinct_complete_crews_and_ordered_routes():
    fleet = [_uav("A"), _uav("B"), _uav("C")]
    fleet[2].status = type(fleet[2].status).IN_FLIGHT
    jobs = [_task("x", 50), _task("y", 100)]
    for t in jobs:
        t.required_uavs = 2
    algorithm, allocations, missing, sorties, _ = _auto(fleet, jobs)
    assert algorithm == "mpnn_multi"
    assert not missing and len(allocations) == 4
    assert {(a.uav_id, a.task_id) for a in allocations} == {
        (u, t) for u in ("A", "B") for t in ("x", "y")
    }
    for s in sorties:
        assert s.feasible
        assert [a.route_seq for a in allocations if a.uav_id == s.uav_id] == [0, 1]
    jobs[0].required_uavs = 3
    _, allocations, missing, _, reasons = _auto(fleet, jobs)
    assert missing == ["x"] and reasons["x"]
    assert [a.task_id for a in allocations] == ["y", "y"]


def test_route_checks_cumulative_payload_and_return_energy():
    for fleet, jobs in [
        ([_uav("A", payload=3)], [_task("x", 50, payload=2), _task("y", 60, payload=2)]),
        ([_uav("A", battery=300)], [_task("x", 800), _task("y", -800)]),
    ]:
        _, allocations, missing, sorties, _ = _auto(fleet, jobs)
        assert len(allocations) == len(missing) == 1
        assert sorties[0].feasible


def test_single_round_never_reuses_aircraft():
    from src.services.task_allocation.service import allocate_full
    result = allocate_full([_uav("A")], [_task("x", 50), _task("y", 100)], "mpnn_hungarian")
    assert len(result[0]) == len(result[1]) == 1


def test_three_requested_with_overlapping_capabilities_use_distinct_aircraft():
    from src.domain.capabilities import Sensors
    fleet = [_uav(str(i)) for i in range(10)]
    fleet[0].sensors = Sensors(rgb_mp=100, thermal_width_px=800, rtk=True)
    fleet[1].sensors = Sensors(rtk=True)
    fleet[7].sensors = Sensors(rgb_mp=48)
    jobs = [_task("photo", 1400), _task("thermal", 910), _task("survey", 1048)]
    jobs[0].required_sensors = Sensors(rgb_mp=48)
    jobs[1].required_sensors = Sensors(thermal_width_px=640)
    jobs[2].required_sensors = Sensors(rtk=True)
    # The preselected three can only cover these jobs with two aircraft.
    assert len(_auto(fleet[:3], jobs)[3]) == 2
    _, pairs, missing, sorties, _ = _auto(fleet, jobs, params={"fleet_size": 3})
    assert not missing and len(sorties) == 3
    assert {a.task_id: a.uav_id for a in pairs} == {"photo": "7", "thermal": "0", "survey": "1"}


def test_fleet_size_limits_new_aircraft_but_allows_further_stops():
    fleet = [_uav(str(i)) for i in range(10)]
    jobs = [_task(str(i), 100 * (i+1)) for i in range(5)]
    for count in (1, 2, 3):
        _, pairs, missing, sorties, _ = _auto(fleet, jobs, params={"fleet_size": count})
        assert not missing and len(pairs) == 5 and len(sorties) == count
    jobs[0].required_uavs = 2
    _, pairs, missing, sorties, _ = _auto(fleet, jobs, params={"fleet_size": 3})
    assert not missing and len(pairs) == 6 and len(sorties) == 3
