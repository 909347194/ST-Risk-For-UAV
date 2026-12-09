"""架次聚合与未分配原因

allocations 只回答"谁飞哪个点"，sorties 回答"这趟怎么飞"：顺序、去程、
返程、总时长与能耗。这里固定住三件事：
1. 单任务架次 = 往返，去程/返程各算一次；
2. 串飞架次保留访问顺序，route_seq 连续；
3. unassigned 要能区分"硬约束不可行"与"运力不足"。
"""

import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.services.task_allocation import allocate_full


def _uav(*, battery=1000.0, payload=8.0, speed=10.0, uid="uav-0") -> UAV:
    return UAV(
        id=uid, position=Position(x=0, y=0, z=0),
        speed=speed, max_payload=payload, battery=battery,
    )


def _task(*, x, payload=1.0, tid="t", priority=TaskPriority.MEDIUM) -> Task:
    return Task(
        id=tid, position=Position(x=x, y=0, z=0),
        priority=priority, payload_weight=payload,
    )


def test_single_task_sortie_is_round_trip():
    allocations, unassigned, _, sorties, reasons = allocate_full(
        [_uav()], [_task(x=500.0)], "hungarian",
    )
    assert unassigned == [] and reasons == {}
    assert len(allocations) == 1
    assert allocations[0].route_id == "uav-0#0"
    assert allocations[0].route_seq == 0

    assert len(sorties) == 1
    s = sorties[0]
    assert s.uav_id == "uav-0"
    assert s.task_ids == ["t"]
    assert s.go_distance == pytest.approx(500.0)
    assert s.return_distance == pytest.approx(500.0)
    assert s.total_distance == pytest.approx(1000.0)
    assert s.total_duration == pytest.approx(100.0)   # 1000 m / 10 m/s
    assert s.total_energy == pytest.approx(100.0)     # 1000 m × 0.1 Wh/m
    assert s.feasible is True


def test_multi_stop_sortie_keeps_order_and_closes_loop():
    uavs = [_uav()]
    tasks = [_task(x=100.0, tid="t0"), _task(x=300.0, tid="t1")]
    allocations, _, _, sorties, _ = allocate_full(
        uavs, tasks, "de", {"seed": 0, "pop_size": 10, "generations": 5},
    )
    seq = sorted(
        (a.route_seq, a.task_id) for a in allocations
    )
    assert [tid for _, tid in seq] == ["t0", "t1"]     # 最近邻顺序

    assert len(sorties) == 1
    s = sorties[0]
    assert s.task_ids == ["t0", "t1"]
    assert s.go_distance == pytest.approx(100.0 + 200.0)   # 0→100→300
    assert s.return_distance == pytest.approx(300.0)       # 300→0
    assert s.total_distance == pytest.approx(600.0)


def test_route_seq_is_contiguous_per_route():
    uavs = [_uav(), _uav(uid="uav-1")]
    tasks = [_task(x=100.0, tid="t0"), _task(x=200.0, tid="t1"), _task(x=300.0, tid="t2")]
    allocations, _, _, _, _ = allocate_full(
        uavs, tasks, "de", {"seed": 0, "pop_size": 10, "generations": 10},
    )
    by_route: dict[str, list[int]] = {}
    for a in allocations:
        by_route.setdefault(a.route_id, []).append(a.route_seq)
    for route_id, seqs in by_route.items():
        assert sorted(seqs) == list(range(len(seqs))), f"{route_id} 的 route_seq 不连续"


def test_unassigned_reason_is_hard_constraint():
    _, unassigned, _, sorties, reasons = allocate_full(
        [_uav(payload=3.0)], [_task(x=500.0, payload=5.0)], "hungarian",
    )
    assert unassigned == ["t"]
    assert sorties == []
    assert "载荷余量不足" in reasons["t"][0]


def test_unassigned_reason_is_capacity_shortage():
    """3 架可行机 + 4 个任务 → 匈牙利只能配 3 个，剩下的是运力不足"""
    uavs = [_uav(uid=f"uav-{i}") for i in range(3)]
    tasks = [_task(x=10.0 * (i + 1), tid=f"t{i}") for i in range(4)]
    _, unassigned, _, sorties, reasons = allocate_full(uavs, tasks, "hungarian")
    assert len(sorties) == 3
    assert len(unassigned) == 1
    assert "运力不足" in reasons[unassigned[0]][0]


def test_energy_shortfall_reason_mentions_battery():
    # 往返 2000 m → 200 Wh + 10%×210 = 221 > 210
    _, unassigned, _, _, reasons = allocate_full(
        [_uav(battery=210.0)], [_task(x=1000.0)], "hungarian",
    )
    assert unassigned == ["t"]
    assert "电量不足" in reasons["t"][0]
