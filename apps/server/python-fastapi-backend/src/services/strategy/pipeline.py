"""统筹执行 — 管道执行器"""

import time

from src.domain.models import UAV, Task, ChargingStation, TaskAllocation
from src.algorithms import get_algorithm, AlgorithmCategory
from src.algorithms.task_allocation._common import PRIORITY_WEIGHT
from src.algorithms.task_allocation.energy import RechargePlan
from src.schemas.strategy import ScenarioDescriptor, StageOut, StrategyReport
from src.utils.utils import distance

from . import router


def _feasibility_matrix(uavs: list[UAV], tasks: list[Task], params: dict) -> list[list[float]]:
    """异构能力预过滤代价矩阵 — 不可行对置 INF(距离 × 优先级权重,与 hungarian 目标一致)"""
    energy_per_meter = float(params.get("energy_per_meter", 0.1))
    matrix = []
    for u in uavs:
        row = []
        for t in tasks:
            d = distance(u.position, t.position)
            range_ok = True if energy_per_meter <= 0 else d <= u.battery / energy_per_meter
            feasible = t.payload_weight <= u.max_payload and range_ok
            if feasible:
                row.append(d * PRIORITY_WEIGHT.get(t.priority.value, 1.0))
            else:
                row.append(float("inf"))
        matrix.append(row)
    return matrix


def _drop_infeasible_tasks(
    uavs: list[UAV], tasks: list[Task], matrix: list[list[float]]
) -> tuple[list[UAV], list[Task], list[list[float]], list[str], list[str]]:
    """能力预过滤 — 剔除全部 UAV 均不可行的任务,以及无可服务任务的 UAV

    返回 (剩余 UAV, 剩余任务, 缩减矩阵, 被剔除任务 id, 被剔除 UAV id)。全 INF 的
    UAV 行一并剔除并闲置(不参与指派,也不传给 hungarian):否则 n_rows == n_cols
    时该行会使穷举指派为空,一个无用机挡住其余有用机。
    """
    keep_idx = [
        j for j in range(len(tasks))
        if not all(row[j] == float("inf") for row in matrix)
    ]
    dropped = [tasks[j].id for j in range(len(tasks)) if j not in keep_idx]
    keep_uav_idx = [
        i for i in range(len(uavs))
        if not all(matrix[i][j] == float("inf") for j in keep_idx)
    ]
    dropped_uavs = [uavs[i].id for i in range(len(uavs)) if i not in keep_uav_idx]
    remaining_uavs = [uavs[i] for i in keep_uav_idx]
    remaining = [tasks[j] for j in keep_idx]
    reduced = [[matrix[i][j] for j in keep_idx] for i in keep_uav_idx]
    return remaining_uavs, remaining, reduced, dropped, dropped_uavs


def _greedy_fallback(
    uavs: list[UAV], tasks: list[Task], matrix: list[list[float]]
) -> tuple[list[TaskAllocation], list[str]]:
    """贪心回退 — 匈牙利无完美匹配但存在可行对时,按任务顺序取最便宜且未使用的可行 UAV"""
    allocations: list[TaskAllocation] = []
    used_uavs: set[int] = set()
    assigned_tasks: set[int] = set()
    for j, task in enumerate(tasks):
        candidates = [
            (matrix[i][j], i)
            for i in range(len(uavs))
            if i not in used_uavs and matrix[i][j] != float("inf")
        ]
        if not candidates:
            continue
        cost, uav_idx = min(candidates)
        allocations.append(
            TaskAllocation(uav_id=uavs[uav_idx].id, task_id=task.id, estimated_cost=cost)
        )
        used_uavs.add(uav_idx)
        assigned_tasks.add(j)
    unassigned = [tasks[j].id for j in range(len(tasks)) if j not in assigned_tasks]
    return allocations, unassigned


def _allocations_to_individual(
    allocations: list[TaskAllocation], uavs: list[UAV], tasks: list[Task]
) -> list[int]:
    """CW 阶段 allocations → DE warm_start 个体: gene[tid] = uav_idx"""
    uav_idx = {u.id: i for i, u in enumerate(uavs)}
    task_idx = {t.id: j for j, t in enumerate(tasks)}
    gene = [0] * len(tasks)
    for a in allocations:
        gene[task_idx[a.task_id]] = uav_idx[a.uav_id]
    return gene


def run_legacy(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list[ChargingStation],
    scenario: ScenarioDescriptor | None,
    params: dict | None,
) -> tuple[list[TaskAllocation], list[str], list[RechargePlan], StrategyReport, str]:
    """执行管道 — 返回 (allocations, unassigned, plans, report, algorithm_used)

    阶段执行经 registry;CW 阶段 ValueError → 400 语义(向上抛,附阶段名);
    DE 阶段 ValueError → 降级返回 CW 结果(§6.5)。
    """
    scenario_norm, inferred, norm_warnings = router.normalize(uavs, tasks, stations, scenario)
    pipeline = router.route_legacy(scenario_norm, stations, params)

    t0 = time.perf_counter()
    stages_out: list[StageOut] = []
    warnings: list[str] = list(norm_warnings)
    prev_result = None
    algorithm_used = ""

    for stage in pipeline.stages:
        algo = stage["algorithm"]
        fn = get_algorithm(AlgorithmCategory.TASK_ALLOCATION, algo)
        kwargs = dict(params or {})
        kwargs.pop("budget_downgrade_ms", None)
        stage_tasks = tasks
        stage_uavs = uavs
        extra_unassigned: list[str] = []

        if algo == "hungarian" and scenario_norm.heterogeneous:
            matrix = _feasibility_matrix(uavs, tasks, kwargs)
            stage_uavs, stage_tasks, reduced, extra_unassigned, dropped_uavs = (
                _drop_infeasible_tasks(uavs, tasks, matrix)
            )
            kwargs["cost_matrix"] = reduced
            if extra_unassigned:
                warnings.append(f"能力预过滤剔除 {len(extra_unassigned)} 个任务: {', '.join(extra_unassigned)}")
            if dropped_uavs:
                warnings.append(f"能力预过滤剔除 {len(dropped_uavs)} 架 UAV: {', '.join(dropped_uavs)}")
        elif algo == "cw":
            kwargs["stations"] = stations
            kwargs.setdefault("energy_strategy", "greedy")
        elif algo == "de":
            kwargs["stations"] = stations
            kwargs.setdefault("energy_strategy", "dp")
            if prev_result is not None:
                kwargs["warm_start"] = _allocations_to_individual(prev_result[0], uavs, tasks)

        t_stage = time.perf_counter()
        try:
            result = fn(stage_uavs, stage_tasks, **kwargs)
        except ValueError as e:
            if algo == "de" and prev_result is not None:
                warnings.append(f"de 阶段失败,已降级返回 cw 构造解: {e}")
                result = None
            else:
                raise ValueError(f"管道阶段 {algo} 执行失败: {e}") from e

        if (
            result is not None
            and algo == "hungarian"
            and scenario_norm.heterogeneous
            and not result[0]
            and any(c != float("inf") for row in reduced for c in row)
        ):
            # 无完美匹配但存在可行对(Hall 定理缺口) → 贪心回退,给出可行部分分配
            result = _greedy_fallback(stage_uavs, stage_tasks, reduced)

        if result is not None:
            stages_out.append(
                StageOut(
                    algorithm=algo,
                    purpose=stage["purpose"],
                    duration_ms=round((time.perf_counter() - t_stage) * 1000, 2),
                )
            )
            if len(result) == 3:
                allocs, unassigned, plans = result
            else:
                allocs, unassigned, plans = result[0], result[1], []
            if algo == "hungarian" and extra_unassigned:
                unassigned = list(unassigned) + extra_unassigned
            prev_result = (allocs, unassigned, plans)
            algorithm_used = algo

    if prev_result is None:
        raise ValueError("管道未产生任何结果")

    allocs, unassigned, plans = prev_result
    degraded = pipeline.downgraded or len(stages_out) < len(pipeline.stages)
    report = StrategyReport(
        scenario=scenario_norm,
        inferred_fields=inferred,
        rule={
            "id": pipeline.rule_id,
            "condition": pipeline.condition,
            "pipeline": [s["algorithm"] for s in pipeline.stages],
            "rationale": pipeline.rationale,
        },
        stages=stages_out,
        warnings=warnings,
        pipeline_degraded=degraded,
        total_duration_ms=round((time.perf_counter() - t0) * 1000, 2),
    )
    return allocs, unassigned, plans, report, algorithm_used


def run(uavs, tasks, stations, scenario, params):
    """Use the same allocation service as /tasks/allocate; keep legacy routing for comparisons."""
    from src.services.task_allocation.service import allocate_full

    started = time.perf_counter()
    mode = scenario.access_mode if scenario else None
    normalized, inferred, warnings = router.normalize(uavs, tasks, stations, scenario)
    if mode is None and any(t.required_uavs > 1 for t in tasks):
        normalized.access_mode = "multi"
    single = normalized.access_mode == "single"
    algorithm = "mpnn_hungarian" if single else "mpnn_multi"
    allocations, missing, plans, sorties, reasons = allocate_full(
        uavs, tasks, algorithm, params, stations, (params or {}).get("sigma")
    )
    for tid in missing:
        warnings.append(f"{tid} 未分配（能力预过滤与航线约束）：" + "；".join(reasons[tid]))
    if stations:
        # These routes are feasible on the initial charge including the return leg.
        warnings.append("MPNN 仅安排单次电量可往返的航线，未规划中途补电")
        plans = [
            RechargePlan(uav_id=s.uav_id, total_time=s.total_duration,
                         total_energy=s.total_energy, feasible=s.feasible)
            for s in sorties
        ]
    duration = round((time.perf_counter() - started) * 1000, 2)
    if normalized.time_budget_ms is not None and duration > normalized.time_budget_ms:
        warnings.append("实际分配耗时超过请求的时间预算")
    purpose = "MPNN 评分与一对一匹配" if single else "MPNN 评分、多机组队与多轮匹配"
    report = StrategyReport(
        scenario=normalized, inferred_fields=inferred, warnings=warnings,
        rule={"id": "R1" if single else ("R3" if stations else "R2"),
              "condition": f"access_mode={normalized.access_mode}",
              "pipeline": [algorithm], "rationale": purpose},
        stages=[StageOut(algorithm=algorithm, purpose=purpose, duration_ms=duration)],
        total_duration_ms=duration,
    )
    return allocations, missing, plans, report, algorithm
