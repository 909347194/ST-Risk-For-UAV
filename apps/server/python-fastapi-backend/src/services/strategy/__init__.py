"""统筹求解服务 — 场景驱动选型与执行"""

from src.domain.models import UAV, Task, ChargingStation
from src.schemas.strategy import ScenarioDescriptor, SolveResponse
from src.schemas.task_allocation import to_recharge_plan_out

from . import pipeline


def solve(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list[ChargingStation] | None = None,
    scenario: ScenarioDescriptor | dict | None = None,
    params: dict | None = None,
) -> SolveResponse:
    """统筹求解:按场景自动选型并执行,返回完整 SolveResponse"""
    stations = stations or []
    if isinstance(scenario, dict):
        scenario = ScenarioDescriptor.model_validate(scenario)
    allocations, unassigned, plans, report, algorithm_used = pipeline.run(
        uavs, tasks, stations, scenario, params
    )
    return SolveResponse(
        allocations=allocations,
        unassigned_tasks=unassigned,
        algorithm_used=algorithm_used,
        recharge_plans=[to_recharge_plan_out(p) for p in plans],
        strategy_report=report,
    )
