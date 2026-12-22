"""统筹选型 — 场景归一化/校验 + 规则表路由"""

from src.domain.models import UAV, Task, ChargingStation
from src.schemas.strategy import ScenarioDescriptor

BUDGET_DOWNGRADE_MS = 1000.0  # 时间预算降级阈值 (ms)


def normalize(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list[ChargingStation],
    scenario: ScenarioDescriptor | None,
) -> tuple[ScenarioDescriptor, list[str], list[str]]:
    """校验并归一化场景 — 返回 (归一化场景, 被推导字段, 警告)

    cooperative / has_dependencies = true → ValueError(统筹器不支持);
    time_budget_ms <= 0 → ValueError。
    """
    scenario = scenario or ScenarioDescriptor()
    warnings: list[str] = []
    inferred: list[str] = []

    if scenario.cooperative:
        raise ValueError("统筹器当前不支持协同(多机同目标)维度")
    if scenario.has_dependencies:
        raise ValueError("统筹器当前不支持任务依赖维度")
    if scenario.time_budget_ms is not None and scenario.time_budget_ms <= 0:
        raise ValueError(f"time_budget_ms 必须 > 0，当前: {scenario.time_budget_ms}")

    if scenario.access_mode is None:
        scenario.access_mode = "single" if len(uavs) >= len(tasks) else "multi"
        inferred.append("access_mode")
    if scenario.return_mode is None:
        scenario.return_mode = "open"
        inferred.append("return_mode")
    if scenario.cooperative is None:
        scenario.cooperative = False
    if scenario.has_dependencies is None:
        scenario.has_dependencies = False
    if scenario.time_windows is None:
        scenario.time_windows = False
    if scenario.priority_mix is None:
        scenario.priority_mix = len({t.priority for t in tasks}) > 1
        inferred.append("priority_mix")
    if scenario.heterogeneous is None:
        scenario.heterogeneous = len({(u.speed, u.max_payload, u.battery) for u in uavs}) > 1
        inferred.append("heterogeneous")

    data_charging = bool(stations)
    if scenario.charging is None:
        scenario.charging = data_charging
        inferred.append("charging")
    elif scenario.charging != data_charging:
        scenario.charging = data_charging
        inferred.append("charging")
        warnings.append("charging 声明与数据不一致,已按数据修正")

    if scenario.return_mode in ("depot", "nest"):
        warnings.append("分配已按回程预留电量，具体返航路径仍需规划")
    return scenario, inferred, warnings


from dataclasses import dataclass


@dataclass
class Pipeline:
    """选型结果 — 管道定义"""

    rule_id: str
    stages: list[dict]          # [{algorithm, purpose}]
    rationale: str
    condition: str              # 报告用条件快照
    downgraded: bool = False


def route_legacy(
    scenario: ScenarioDescriptor,
    stations: list[ChargingStation],
    params: dict | None = None,
) -> Pipeline:
    """规则表路由 — 命中顺序即优先级(R1 → R2/R3 → R4 降级)"""
    params = params or {}
    downgrade_ms = float(params.get("budget_downgrade_ms", BUDGET_DOWNGRADE_MS))
    budget = scenario.time_budget_ms
    has_stations = bool(stations)

    if scenario.access_mode == "single":
        purpose = "指派精确解" + ("(异构能力预过滤)" if scenario.heterogeneous else "")
        return Pipeline(
            rule_id="R1",
            stages=[{"algorithm": "hungarian", "purpose": purpose}],
            rationale="指派问题有精确解,无需近似",
            condition=f"access_mode=single, heterogeneous={scenario.heterogeneous}",
        )

    cw_stage = {"algorithm": "cw", "purpose": "构造初始解" + ("(greedy 内层充电)" if has_stations else "")}
    de_stage = {"algorithm": "de", "purpose": "热启动优化" + ("(dp 内层充电)" if has_stations else "")}
    if budget is not None and budget < downgrade_ms:
        return Pipeline(
            rule_id="R4",
            stages=[cw_stage],
            rationale=f"时间预算 {budget}ms < 阈值 {downgrade_ms}ms,跳过进化优化",
            condition=f"access_mode=multi, time_budget_ms={budget} < {downgrade_ms}",
            downgraded=True,
        )
    rule_id = "R2" if not has_stations else "R3"
    rationale = "CW 秒级构造初始解,DE 热启动优化 deadline/负载均衡" + (
        ";含充电站,挂能量层" if has_stations else ""
    )
    return Pipeline(
        rule_id=rule_id,
        stages=[cw_stage, de_stage],
        rationale=rationale,
        condition=f"access_mode=multi, charging={has_stations}",
    )
