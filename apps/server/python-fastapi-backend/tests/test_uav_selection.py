"""同基站选机：同价时按电量裕度、载荷匹配、使用次数打破僵局

单基站下同一任务对每架机距离相同，代价矩阵列全等，匈牙利的选择完全由内部
扫描顺序决定。这里用极小附加项把它们区分开，但必须保证：
不同价时不影响真实最优，只有同价时才起作用。
"""

import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation._common import selection_penalty
from src.algorithms.task_allocation.hungarian import hungarian_allocate


def _uav(*, uid, battery=1000.0, payload=8.0, x=0.0) -> UAV:
    return UAV(
        id=uid, position=Position(x=x, y=0, z=0),
        speed=10.0, max_payload=payload, battery=battery,
    )


def _task(*, x=500.0, payload=1.0, tid="t") -> Task:
    return Task(
        id=tid, position=Position(x=x, y=0, z=0),
        priority=TaskPriority.MEDIUM, payload_weight=payload,
    )


def test_energy_only_affects_feasibility_not_ranking():
    """电量不参与排序：两架都够用时按 id（同档），不够用时被 mask 直接排除"""
    enough = [_uav(uid="a", battery=500.0), _uav(uid="b", battery=1000.0)]
    allocs, _ = hungarian_allocate(enough, [_task(x=500.0)])
    assert len(allocs) == 1                       # 两架都可行，谁上由档位+id 定

    # 电池 60 Wh 跑 500 m 往返（100 Wh）直接不可行 → 只剩大电池那架
    allocs, unassigned = hungarian_allocate(
        [_uav(uid="weak", battery=60.0), _uav(uid="strong", battery=1000.0)],
        [_task(x=500.0)],
    )
    assert unassigned == []
    assert allocs[0].uav_id == "strong"


def test_prefers_capable_but_not_oversized():
    """1 kg 任务：2.5 kg 机（刚好够用）优于 8 kg 机（大机小用）"""
    uavs = [_uav(uid="small", payload=2.5), _uav(uid="heavy", payload=8.0)]
    allocs, _ = hungarian_allocate(uavs, [_task()])
    assert allocs[0].uav_id == "small"


def test_prefers_less_used_uav():
    """同参数两架：飞得少的优先，避免固定几架被反复派"""
    uavs = [_uav(uid="busy"), _uav(uid="fresh")]
    allocs, _ = hungarian_allocate(
        uavs, [_task()], usage={"busy": 3, "fresh": 0},
    )
    assert allocs[0].uav_id == "fresh"


def test_weight_zero_falls_back_to_scan_order():
    """关掉附加项时同价配对回到扫描顺序，证明差异只来自 selection_weight"""
    uavs = [_uav(uid="heavy", payload=8.0), _uav(uid="small", payload=2.5)]
    with_selection, _ = hungarian_allocate(uavs, [_task()])
    without, _ = hungarian_allocate(uavs, [_task()], selection_weight=0.0)
    assert with_selection[0].uav_id == "small"          # 档位匹配生效
    # 关掉后两架同价，具体哪架由内部扫描顺序决定，不作承诺
    assert without[0].uav_id in ("heavy", "small")


def test_penalty_does_not_override_real_cost_difference():
    """距离差远大于附加项时，仍然选近的那架（不改变真实最优）"""
    near = _uav(uid="near", battery=400.0, x=0.0)
    far = _uav(uid="far", battery=1000.0, x=5000.0)
    allocs, _ = hungarian_allocate([near, far], [_task(x=100.0)])
    assert allocs[0].uav_id == "near"


def test_penalty_range_is_bounded():
    """打分必须落在 [0,1]，否则乘进代价矩阵会改变真实最优"""
    uav = _uav(uid="u", battery=1000.0, payload=8.0)
    for payload in (0.0, 1.0, 7.0, 7.2):
        value = selection_penalty(uav, _task(payload=payload))
        assert 0.0 <= value <= 1.0


def test_rotation_between_same_tier_uavs():
    """连续派单应在同档位的机之间轮转，而不是永远派同一架"""
    uavs = [
        _uav(uid="u1", payload=2.5),
        _uav(uid="u2", payload=2.5),
        _uav(uid="heavy", payload=8.0),
    ]
    usage: dict[str, int] = {}
    picked: list[str] = []
    for _ in range(4):
        allocs, _ = hungarian_allocate(uavs, [_task(payload=1.0)], usage=usage)
        uid = allocs[0].uav_id
        picked.append(uid)
        usage[uid] = usage.get(uid, 0) + 1
    assert set(picked) == {"u1", "u2"}     # 只在小机档位内轮转
    assert "heavy" not in picked           # 8 kg 机不被派 1 kg 件


def test_sortie_count_on_uav_is_used_as_usage():
    """机队自带的历史架次也要参与轮转（Node 查询 allocation_items 后填入）"""
    busy = _uav(uid="busy", payload=2.5, battery=480.0)
    fresh = _uav(uid="fresh", payload=2.5, battery=480.0)
    busy.sortie_count = 5
    allocs, _ = hungarian_allocate([busy, fresh], [_task(payload=1.0)])
    assert allocs[0].uav_id == "fresh"
