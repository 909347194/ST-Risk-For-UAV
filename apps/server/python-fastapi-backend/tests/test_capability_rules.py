"""能力规则列表 — 判定与原因共用一套规则

重构的目的：`capability_mask` 与 `capability_reasons` 不再各写一遍判据，
避免"判定拦住了但原因没写"或反之。这里要固定住：
1. 规则可单独使用、也可注入自定义规则；
2. mask 与 reasons 对每一对 (机, 任务) 的结论必须一致；
3. 默认规则集就是载荷 / 电量 / 时限 / 设备四条。
"""

import pytest

from src.domain.models import Position, Task, UAV
from src.domain.enums import TaskPriority
from src.algorithms.task_allocation._common import (
    CAPABILITY_RULES,
    CapabilityContext,
    capability_mask,
    capability_reasons,
    check_energy,
    check_equipment,
    check_payload,
    check_time,
)


def _uav(*, battery=1000.0, payload=8.0, speed=15.0, uid="uav-a") -> UAV:
    return UAV(
        id=uid, position=Position(x=0, y=0, z=0),
        speed=speed, max_payload=payload, battery=battery,
    )


def _task(*, x=1000.0, payload=1.0, time_limit=None, tid="t") -> Task:
    return Task(
        id=tid, position=Position(x=x, y=0, z=0),
        priority=TaskPriority.MEDIUM, payload_weight=payload, time_limit=time_limit,
    )


def test_default_rules_include_equipment():
    assert CAPABILITY_RULES == (check_payload, check_energy, check_time, check_equipment)


def test_single_rule_only_checks_its_own_criterion():
    """只跑载荷规则时，电量不足不该拦——证明规则彼此独立"""
    uav, task = _uav(battery=210.0), _task()      # 电量 221 > 210，往返不够
    only_payload = capability_mask([uav], [task], rules=(check_payload,))
    all_rules = capability_mask([uav], [task])
    assert only_payload[0, 0]
    assert not all_rules[0, 0]


def test_custom_rule_can_be_injected():
    """未来加「红外/摄像」只需注入一条规则，不改 mask 实现"""
    def require_fast(uav: UAV, task: Task, ctx: CapabilityContext) -> str | None:
        return "速度不足：需 ≥20 m/s" if uav.speed < 20 else None

    slow, fast = _uav(speed=12.0), _uav(speed=25.0, uid="uav-b")
    rules = CAPABILITY_RULES + (require_fast,)
    mask = capability_mask([slow, fast], [_task()], rules=rules)
    assert not mask[0, 0]
    assert mask[1, 0]
    assert "速度不足" in capability_reasons(slow, _task(), rules=rules)[0]


def test_mask_and_reasons_never_disagree():
    """同一对 (机, 任务)：mask 说不可行 ⇔ reasons 非空"""
    uavs = [
        _uav(uid="healthy"),
        _uav(uid="weak-battery", battery=210.0),
        _uav(uid="small", payload=3.0),
        _uav(uid="slow", speed=1.0),
    ]
    tasks = [
        _task(tid="t1", payload=1.0),
        _task(tid="t2", payload=5.0),
        _task(tid="t3", time_limit=10.0),
    ]
    mask = capability_mask(uavs, tasks)
    for i, uav in enumerate(uavs):
        for j, task in enumerate(tasks):
            reasons = capability_reasons(uav, task)
            assert bool(mask[i, j]) == (len(reasons) == 0), (
                f"{uav.id} × {task.id}: mask={mask[i, j]} reasons={reasons}"
            )


def test_reasons_list_all_violations_not_just_first():
    """原因要把所有违反项都列出来，方便现场一次改到位"""
    uav, task = _uav(payload=3.0, battery=60.0), _task(payload=5.0)
    reasons = capability_reasons(uav, task)
    assert len(reasons) >= 2
    assert any("载荷" in r for r in reasons)
    assert any("电量" in r for r in reasons)


def test_context_is_shared_across_rules():
    """close_loop=False 时只算单程，四条规则的上下文必须一致"""
    uav, task = _uav(battery=150.0), _task(x=500.0)   # 单程 50 Wh，往返 100 Wh
    assert capability_mask([uav], [task], close_loop=False)[0, 0]
    assert capability_mask([uav], [task], close_loop=True)[0, 0]
    # 电池 60 Wh：单程 50+6=56 可行，往返 100+6=106 不可行
    tight = _uav(battery=60.0)
    assert capability_mask([tight], [task], close_loop=False)[0, 0]
    assert not capability_mask([tight], [task], close_loop=True)[0, 0]
