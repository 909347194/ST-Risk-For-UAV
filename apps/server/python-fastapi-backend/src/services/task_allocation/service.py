"""④ 任务分配 — 分配编排"""

from src.domain.models import UAV, Task, TaskAllocation, SortiePlan
from src.algorithms import get_algorithm, list_algorithms, AlgorithmCategory
from src.algorithms.task_allocation._common import (
    capability_mask,
    capability_reasons,
    merge_same_uav_routes,
    spread_to_all_uavs,
)
from src.algorithms.task_allocation.energy import RechargePlan
from src.utils.utils import distance


def _resolve_strategy(algorithm: str, strategy: str) -> str:
    """energy_strategy 解析: auto → 算法默认;非法值抛 ValueError"""
    if strategy == "auto":
        strategy = {"cw": "greedy", "de": "dp"}.get(algorithm, "none")
    if strategy not in ("greedy", "dp", "none"):
        raise ValueError(f"energy_strategy 必须为 greedy|dp|none|auto，当前: {strategy}")
    return strategy


def _run(
    uavs: list[UAV],
    tasks: list[Task],
    algorithm: str,
    params: dict | None,
    stations: list | None,
    sigma: float | None,
    energy_strategy: str,
) -> tuple[list[TaskAllocation], list[str], list[RechargePlan]]:
    """执行任务分配,返回 (分配结果, 未分配任务 ID, 补给计划)

    stations / sigma / energy_strategy 透传给所有算法;
    hungarian/auction 通过 **kwargs 吸收忽略。
    """
    algo_fn = get_algorithm(AlgorithmCategory.TASK_ALLOCATION, algorithm)
    kwargs = dict(params or {})
    kwargs["stations"] = stations or []
    # params 与顶层参数优先级合并: 显式顶层值覆盖 params, 否则 params 值透传
    # (params_schema 广告了 sigma / energy_strategy, 不得被默认值静默丢弃)
    if sigma is not None:
        kwargs["sigma"] = sigma
    if energy_strategy != "auto":
        kwargs["energy_strategy"] = _resolve_strategy(algorithm, energy_strategy)
    elif "energy_strategy" in kwargs:
        kwargs["energy_strategy"] = _resolve_strategy(algorithm, kwargs["energy_strategy"])
    else:
        kwargs["energy_strategy"] = _resolve_strategy(algorithm, "auto")
    result = algo_fn(uavs, tasks, **kwargs)
    if len(result) == 3:
        return result
    return result[0], result[1], []


def allocate(
    uavs: list[UAV],
    tasks: list[Task],
    algorithm: str = "hungarian",
    params: dict | None = None,
) -> tuple[list[TaskAllocation], list[str]]:
    """执行任务分配,返回 (分配结果, 未分配任务 ID)。签名与行为保持向后兼容。"""
    allocations, unassigned, _ = _run(uavs, tasks, algorithm, params, None, None, "auto")
    return allocations, unassigned


def allocate_with_plans(
    uavs: list[UAV],
    tasks: list[Task],
    algorithm: str = "hungarian",
    params: dict | None = None,
    stations: list | None = None,
    sigma: float | None = None,
    energy_strategy: str = "auto",
) -> tuple[list[TaskAllocation], list[str], list[RechargePlan]]:
    """执行任务分配,返回 (分配结果, 未分配任务 ID, 补给计划)。供 API 端点使用。"""
    return _run(uavs, tasks, algorithm, params, stations, sigma, energy_strategy)


def list_available_algorithms() -> list[dict]:
    """列出可用的任务分配算法"""
    return list_algorithms(AlgorithmCategory.TASK_ALLOCATION)


# ── 架次结构：allocations（谁飞哪个点）→ sorties（这趟怎么飞）──────────

def build_sorties(
    uavs: list[UAV],
    tasks: list[Task],
    allocations: list[TaskAllocation],
    energy_per_meter: float = 0.1,
) -> list[SortiePlan]:
    """按 route_id 聚合出架次，补上去程/返程距离、总时长与能耗

    allocations 是平铺的 uav→task 事实，顺序信息只在 route_seq 里；
    没有 route_id 时按 uav_id 归组（兼容旧算法输出）。
    """
    uav_by_id = {u.id: u for u in uavs}
    task_by_id = {t.id: t for t in tasks}
    groups: dict[str, list[TaskAllocation]] = {}
    for alloc in allocations:
        key = alloc.route_id or f"{alloc.uav_id}#0"
        groups.setdefault(key, []).append(alloc)

    sorties: list[SortiePlan] = []
    for items in groups.values():
        items.sort(key=lambda a: a.route_seq)
        uav = uav_by_id.get(items[0].uav_id)
        if uav is None:
            continue
        points = [uav.position] + [
            task_by_id[a.task_id].position for a in items if a.task_id in task_by_id
        ]
        legs = [distance(points[i], points[i + 1]) for i in range(len(points) - 1)]
        go = sum(legs)
        back = distance(points[-1], uav.position) if len(points) > 1 else 0.0
        total = go + back
        sigma = 0.1 * uav.battery
        max_range = uav.battery / energy_per_meter if energy_per_meter > 0 else float("inf")
        sorties.append(
            SortiePlan(
                uav_id=uav.id,
                task_ids=[a.task_id for a in items],
                go_distance=go,
                return_distance=back,
                total_distance=total,
                total_duration=total / uav.speed if uav.speed > 0 else 0.0,
                total_energy=total * energy_per_meter,
                feasible=total <= max_range and total * energy_per_meter + sigma <= uav.battery,
            )
        )
    return sorties


def build_unassigned_reasons(
    uavs: list[UAV],
    tasks: list[Task],
    unassigned_task_ids: list[str],
    *,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
) -> dict[str, list[str]]:
    """给每个未分配任务写明原因：没有可行机，还是运力不足

    区分这两类很重要——前者是硬约束（换算法也没用），后者是机少任务多
    （加机或分批就能解决）。
    """
    task_by_id = {t.id: t for t in tasks}
    reasons: dict[str, list[str]] = {}
    for tid in unassigned_task_ids:
        task = task_by_id.get(tid)
        if task is None:
            reasons[tid] = ["任务不存在于本次请求"]
            continue
        details: list[str] = []
        feasible_uavs: list[str] = []
        for uav in uavs:
            why = capability_reasons(
                uav, task,
                energy_per_meter=energy_per_meter,
                sigma_ratio=sigma_ratio,
            )
            if why:
                details.append(f"{uav.id}: {'；'.join(why)}")
            else:
                feasible_uavs.append(uav.id)
        if feasible_uavs:
            reasons[tid] = [
                f"运力不足：{len(feasible_uavs)} 架可行但已被占用或机数少于任务数"
                f"（可行机：{'、'.join(feasible_uavs)}）"
            ]
        else:
            reasons[tid] = details or ["无可用无人机"]
    return reasons


def allocate_full(
    uavs: list[UAV],
    tasks: list[Task],
    algorithm: str = "hungarian",
    params: dict | None = None,
    stations: list | None = None,
    sigma: float | None = None,
    energy_strategy: str = "auto",
    require_all_uavs: bool = False,
    merge_routes: bool = False,
) -> tuple[list[TaskAllocation], list[str], list[RechargePlan], list[SortiePlan], dict[str, list[str]]]:
    """分配 + 架次 + 未分配原因，一次返回（端点与前端用这个）

    ``require_all_uavs``: 用户点名了架数时置 True。cw/de 会为省代价把多个点串给
    同一架机、让另一架闲置，而"派三架"是**出勤要求**不是上限——此时把串飞里
    多出来的任务匀给闲置机（``spread_to_all_uavs``），搬不动就保持原样。

    ``merge_routes``: 把同一架机的多条路线并成一趟（电量/载荷允许时），
    避免出现"3 架机出 4 条航线"。
    """
    allocations, unassigned, plans = _run(
        uavs, tasks, algorithm, params, stations, sigma, energy_strategy
    )
    epm = float((params or {}).get("energy_per_meter", 0.1))
    if require_all_uavs:
        spread_to_all_uavs(uavs, tasks, allocations, energy_per_meter=epm)
    if merge_routes:
        merge_same_uav_routes(uavs, tasks, allocations, energy_per_meter=epm)
    sorties = build_sorties(uavs, tasks, allocations, energy_per_meter=epm)
    reasons = build_unassigned_reasons(
        uavs, tasks, unassigned, energy_per_meter=epm
    )
    return allocations, unassigned, plans, sorties, reasons


# ── 自动选算法：算法是手段，不该让用户选 ─────────────────────────────

def allocate_auto(
    uavs: list[UAV],
    tasks: list[Task],
    params: dict | None = None,
    stations: list | None = None,
    sigma: float | None = None,
    energy_strategy: str = "auto",
    require_all_uavs: bool = True,
) -> tuple[str, list[TaskAllocation], list[str], list[RechargePlan], list[SortiePlan], dict[str, list[str]]]:
    """按场景自动挑算法，返回 (实际用的算法, 分配, 未分配, 补给, 架次, 原因)

    规则只有一条，但按**结果**判断而不是按名字猜：

    1. 先用 ``hungarian``（一架机一趟，最快也最可解释）；
    2. 如果剩下任务，先看它们是不是**谁都飞不了**——那是载荷/电量/时限的硬约束，
       串飞只会更糟，直接保留 hungarian 的结论并如实报原因；
    3. 只有"有机能飞、只是机不够分"（运力不足）时，才换 ``cw`` 串飞；
       串飞后未分配更少才采纳，否则仍用 hungarian。

    这样用户不需要理解"差分进化"是什么，也不必为选错算法负责：能派满就派满，
    派不满就给出逐机原因。
    """
    epm = float((params or {}).get("energy_per_meter", 0.1))

    def run(algorithm: str):
        return allocate_full(
            uavs, tasks, algorithm, params, stations, sigma,
            energy_strategy, require_all_uavs, merge_routes=True,
        )

    allocations, unassigned, plans, sorties, reasons = run("hungarian")
    if not unassigned:
        return "hungarian", allocations, unassigned, plans, sorties, reasons

    # 剩下的是不是硬约束不可行？只要有一个点"有机能飞"，就值得试串飞
    task_idx = {t.id: j for j, t in enumerate(tasks)}
    mask = capability_mask(
        uavs, tasks,
        energy_per_meter=epm,
        payload_margin_ratio=params.get("payload_margin_ratio", 0.1) if params else 0.1,
    )
    capacity_bound = any(
        mask[:, task_idx[tid]].any()
        for tid in unassigned
        if tid in task_idx
    )
    if not capacity_bound:
        return "hungarian", allocations, unassigned, plans, sorties, reasons

    cw_alloc, cw_unassigned, cw_plans, cw_sorties, cw_reasons = run("cw")
    if len(cw_unassigned) < len(unassigned):
        return "cw", cw_alloc, cw_unassigned, cw_plans, cw_sorties, cw_reasons
    return "hungarian", allocations, unassigned, plans, sorties, reasons
