"""任务分配算法公共模块 — 常量与代价/航程工具（DE / CW 共用）"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from src.domain.capabilities import mismatches
from src.domain.models import UAV, Task, TaskAllocation
from src.utils.utils import distance

PRIORITY_WEIGHT = {"low": 1.0, "medium": 1.5, "high": 2.0, "urgent": 3.0}


def build_cost_matrix(uavs: list[UAV], tasks: list[Task]) -> np.ndarray:
    """(N_uav+N_task)×(N_uav+N_task) 代价矩阵 — 距离 × 任务优先级权重，对角 0

    索引约定: 行/列 0..N_uav-1 为 UAV，N_uav..N_uav+N_task-1 为任务。
    """
    points = [u.position for u in uavs] + [t.position for t in tasks]
    n = len(points)
    matrix = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            d = distance(points[i], points[j])
            if j >= len(uavs):
                task = tasks[j - len(uavs)]
                d *= PRIORITY_WEIGHT.get(task.priority.value, 1.0)
            matrix[i, j] = d
    return matrix


def derive_uav_ranges(
    uavs: list[UAV],
    uav_max_ranges: list[float] | None = None,
    energy_per_meter: float = 0.1,
) -> list[float]:
    """推导每机最大航程：显式参数优先（校验长度与正值），缺省按电池/能耗率推算"""
    if uav_max_ranges is not None:
        if len(uav_max_ranges) != len(uavs):
            raise ValueError(
                f"uav_max_ranges 长度必须等于 UAV 数 ({len(uavs)})，当前: {len(uav_max_ranges)}"
            )
        if any(r <= 0 for r in uav_max_ranges):
            raise ValueError(f"uav_max_ranges 各项必须 > 0，当前: {uav_max_ranges}")
        return list(uav_max_ranges)
    return [
        u.battery / energy_per_meter if energy_per_meter > 0 else float("inf")
        for u in uavs
    ]


def build_distance_matrix(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list | None = None,
) -> np.ndarray:
    """(N_uav+N_task+N_s)×同尺寸 纯物理距离矩阵(无优先级权重)

    索引约定: 0..N_uav-1 为 UAV，N_uav..N_uav+N_task-1 为任务，其后为充电站。
    """
    stations = stations or []
    points = [u.position for u in uavs] + [t.position for t in tasks] + [s.position for s in stations]
    n = len(points)
    matrix = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            matrix[i, j] = distance(points[i], points[j])
    return matrix


def build_energy_matrix(
    uavs: list[UAV],
    tasks: list[Task],
    stations: list | None = None,
    energy_per_meter: float = 0.1,
) -> np.ndarray:
    """能耗矩阵 (Wh) = 纯距离 × energy_per_meter，供能量层使用"""
    return build_distance_matrix(uavs, tasks, stations) * energy_per_meter


#: 不可行配对的代价。必须远大于任何真实距离，又不能大到让匈牙利求和溢出。
BIG_COST = 1e9


def route_total_distance(
    cost_matrix: np.ndarray,
    n_uav: int,
    n_task: int,
    uav_idx: int,
    route: list[int],
    close_loop: bool = True,
) -> float:
    """一条路线的飞行距离；``close_loop=True`` 时含返程回到该机所在位置

    矩阵索引约定同 ``build_cost_matrix``：0..N_uav-1 为 UAV，其后为任务。
    单任务（k=1）且 close_loop=True 时退化为往返 ``2d``，与"一定要飞回来"一致。

    ``close_loop=False`` 保留旧的开环口径，仅供既有调用与回归测试对照。

    **矩阵口径**：做航程/能量判定必须传 ``build_distance_matrix``（纯距离）的结果。
    ``build_cost_matrix`` 对指向任务的列乘了优先级权重，拿它算航程会把 urgent
    任务的距离放大 3 倍，把本来可行的任务误判成飞不到。
    """
    if not route:
        return 0.0
    total = 0.0
    current = uav_idx
    for tid in route:
        total += float(cost_matrix[current, n_uav + tid])
        current = n_uav + tid
    if close_loop:
        total += float(cost_matrix[current, uav_idx])
    return total


@dataclass(frozen=True)
class CapabilityContext:
    """能力判定共用参数 — 规则之间共享，避免每条规则重复拆参数"""
    energy_per_meter: float = 0.1
    sigma_ratio: float = 0.1
    payload_margin_ratio: float = 0.1
    close_loop: bool = True


#: 单条能力规则：返回 None 表示通过，返回字符串表示不可行的原因
CapabilityRule = Callable[[UAV, Task, CapabilityContext], str | None]


def _round_trip_distance(uav: UAV, task: Task, ctx: CapabilityContext) -> float:
    d = distance(uav.position, task.position)
    return d * 2.0 if ctx.close_loop else d


def check_payload(uav: UAV, task: Task, ctx: CapabilityContext) -> str | None:
    """载荷：留余量，不允许刚好卡边"""
    limit = uav.max_payload * (1.0 - ctx.payload_margin_ratio)
    if task.payload_weight > limit + 1e-9:
        return (
            f"载荷余量不足：需 {task.payload_weight:.1f} kg > 可用 {limit:.2f} kg"
            f"（{uav.max_payload:.1f} kg 留 {ctx.payload_margin_ratio:.0%}）"
        )
    return None


def check_energy(uav: UAV, task: Task, ctx: CapabilityContext) -> str | None:
    """电量：往返能耗 + σ ≤ 电池"""
    need = _round_trip_distance(uav, task, ctx) * ctx.energy_per_meter + ctx.sigma_ratio * uav.battery
    if need > uav.battery + 1e-9:
        return f"电量不足：往返+余量需 {need:.0f} Wh > 电池 {uav.battery:.0f} Wh"
    return None


def check_time(uav: UAV, task: Task, ctx: CapabilityContext) -> str | None:
    """时限：往返总时长 ≤ time_limit（未给时限不判）"""
    if task.time_limit is None:
        return None
    seconds = _round_trip_distance(uav, task, ctx) / uav.speed
    if seconds > task.time_limit + 1e-9:
        return f"超时：往返需 {seconds:.0f} s > 时限 {task.time_limit:.0f} s"
    return None


#: 默认规则集。新增能力（摄像/红外/喷灌）时在这里追加一条 check_*，
#: `capability_mask` 与 `capability_reasons` 自动共用，不会出现判定与原因漂移。
def check_equipment(uav: UAV, task: Task, ctx: CapabilityContext) -> str | None:
    return ", ".join(mismatches(uav, task)) or None


CAPABILITY_RULES: tuple[CapabilityRule, ...] = (check_payload, check_energy, check_time, check_equipment)


def capability_mask(
    uavs: list[UAV],
    tasks: list[Task],
    *,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
    payload_margin_ratio: float = 0.1,
    close_loop: bool = True,
    rules: Sequence[CapabilityRule] = CAPABILITY_RULES,
) -> np.ndarray:
    """(N_uav, N_task) 布尔矩阵：True = 这架机单独执行这个任务可行

    逐条跑 ``rules``（默认载荷 / 电量 / 时限），任一不通过即不可行。
    这一层只管"单任务单独往返"；串飞后的总能耗/总时长由
    ``clarke_wright.capacity.feasible`` 与 DE 适应度按**整条路线**再判。
    两层不能合并：只做本层会放过超航程的串飞，只做路线层会让匈牙利
    把不可行对当正常代价去匹配。
    """
    ctx = CapabilityContext(
        energy_per_meter=energy_per_meter,
        sigma_ratio=sigma_ratio,
        payload_margin_ratio=payload_margin_ratio,
        close_loop=close_loop,
    )
    mask = np.ones((len(uavs), len(tasks)), dtype=bool)
    for i, uav in enumerate(uavs):
        for j, task in enumerate(tasks):
            for rule in rules:
                if rule(uav, task, ctx) is not None:
                    mask[i, j] = False
                    break
    return mask


def capability_reasons(
    uav: UAV,
    task: Task,
    *,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
    payload_margin_ratio: float = 0.1,
    close_loop: bool = True,
    rules: Sequence[CapabilityRule] = CAPABILITY_RULES,
) -> list[str]:
    """逐条说明为什么这架机执行不了这个任务；空列表 = 可行

    与 ``capability_mask`` 共用同一套规则，只用于给 unassigned 任务写原因。
    """
    ctx = CapabilityContext(
        energy_per_meter=energy_per_meter,
        sigma_ratio=sigma_ratio,
        payload_margin_ratio=payload_margin_ratio,
        close_loop=close_loop,
    )
    return [reason for rule in rules if (reason := rule(uav, task, ctx)) is not None]


# ── 选机打分：只在可行集内打破"同价"僵局，不改变真实最优 ──────────
#: 载荷档位权重与使用次数权重（和 = 1）
SELECTION_PAYLOAD_W = 0.7
SELECTION_USAGE_W = 0.3
#: 载荷档位边界：可用载荷 / 任务载荷
#:  ≤1.3 刚好够用 / ≤2.5 明显富余 / >2.5 大机小用
PAYLOAD_TIER_1 = 1.3
PAYLOAD_TIER_2 = 2.5


def selection_penalty(
    uav: UAV,
    task: Task,
    *,
    payload_margin_ratio: float = 0.1,
    usage: int = 0,
    max_usage: int = 1,
) -> float:
    """一架机执行一个任务的"合适度惩罚"，[0,1]，越小越合适

    单基站下同一任务对每架机的距离相同，匈牙利会退化成"由扫描顺序决定"。
    这个函数据此换成有业务含义的判据：

    * **载荷档位**：按 ``可用载荷 / 任务载荷`` 分三档，优先"刚好够用"，
      避免 8 kg 机去送 1 kg 件。电量安全已经由 10% 余量与往返能耗判定兜住，
      不再二次加权——否则会变成"电池越大越优先"，反而把 1500 Wh 的长航时机
      浪费在 1 kg 的活上；
    * **使用次数**：飞得少的优先，避免固定几架被反复派。

    它只应作为**极小的附加项**乘进代价矩阵（见 ``selection_weight``），
    量级必须远小于最小真实代价差——不同价时不影响最优，同价时才决定胜负。
    """
    payload_limit = uav.max_payload * (1.0 - payload_margin_ratio)
    ratio = payload_limit / max(task.payload_weight, 1e-6)
    if ratio <= PAYLOAD_TIER_1:
        payload_tier = 0
    elif ratio <= PAYLOAD_TIER_2:
        payload_tier = 1
    else:
        payload_tier = 2

    usage_pressure = min(1.0, usage / max(max_usage, 1))
    return (
        SELECTION_PAYLOAD_W * (payload_tier / 2.0)
        + SELECTION_USAGE_W * usage_pressure
    )


# ── 出勤均衡：点名的每架机都要有一趟 ────────────────────────────────

def _route_distance(uav: UAV, items: list[TaskAllocation], task_by_id: dict[str, Task]) -> float:
    """基地 → 各点（按 route_seq）→ 基地 的总距离"""
    points = [uav.position]
    for alloc in items:
        task = task_by_id.get(alloc.task_id)
        if task is not None:
            points.append(task.position)
    total = 0.0
    for i in range(len(points) - 1):
        total += distance(points[i], points[i + 1])
    return total + (distance(points[-1], uav.position) if len(points) > 1 else 0.0)


def merge_same_uav_routes(
    uavs: list[UAV],
    tasks: list[Task],
    allocations: list[TaskAllocation],
    *,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
    payload_margin_ratio: float = 0.1,
) -> list[TaskAllocation]:
    """把同一架机的多条路线并成一趟（电量与载荷允许时）

    cw 偶发不合并：同一架机挂着两三条单点路线，界面上就成了"3 架机出 4 条航线"。
    单基站模型下一架机先后飞两趟，等价于串飞一趟——只要总能耗与载荷装得下。

    装不下就不合并，保持原样（宁可多一趟，也不编出一条飞不回来的航线）。
    """
    if not allocations:
        return allocations

    uav_by_id = {u.id: u for u in uavs}
    task_by_id = {t.id: t for t in tasks}

    routes: dict[tuple[str, str], list[TaskAllocation]] = {}
    for alloc in allocations:
        key = (alloc.uav_id, alloc.route_id or f"{alloc.uav_id}#0")
        routes.setdefault(key, []).append(alloc)
    for items in routes.values():
        items.sort(key=lambda a: a.route_seq)

    by_uav: dict[str, list[tuple[str, str]]] = {}
    for key in routes:
        by_uav.setdefault(key[0], []).append(key)

    for uav_id, keys in by_uav.items():
        uav = uav_by_id.get(uav_id)
        if uav is None or len(keys) < 2:
            continue
        payload_limit = uav.max_payload * (1.0 - payload_margin_ratio)
        sigma = sigma_ratio * uav.battery
        merged_any = True
        while merged_any and len(keys) > 1:
            merged_any = False
            for i in range(len(keys)):
                for j in range(i + 1, len(keys)):
                    first, second = routes[keys[i]], routes[keys[j]]
                    merged = sorted(first + second, key=lambda a: a.route_seq)
                    payload = sum(
                        task_by_id[a.task_id].payload_weight
                        for a in merged
                        if a.task_id in task_by_id
                    )
                    if payload > payload_limit + 1e-9:
                        continue
                    need = _route_distance(uav, merged, task_by_id) * energy_per_meter + sigma
                    if need > uav.battery + 1e-9:
                        continue
                    keep = keys[i]
                    routes.pop(keys[j])
                    for k, alloc in enumerate(merged):
                        alloc.route_id = keep[1]
                        alloc.route_seq = k
                        alloc.uav_id = uav_id
                    routes[keep] = merged
                    keys.pop(j)
                    merged_any = True
                    break
                if merged_any:
                    break
    return allocations


def spread_to_all_uavs(
    uavs: list[UAV],
    tasks: list[Task],
    allocations: list[TaskAllocation],
    *,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
    payload_margin_ratio: float = 0.1,
) -> list[TaskAllocation]:
    """把串飞里多出来的任务匀给闲置机，让点名的每架机都出一趟

    ``cw`` / ``de`` 以总代价最小为目标，会把多个点串给同一架机、让另一架闲置。
    用户说"派三架"，看到的是"只飞了两架"——语义上不对：点名架数是**出勤要求**，
    不是"最多用几架"。

    这里只做一次最小修补：从"一架机串了 ≥2 个点"的路线里搬一个点给闲置机，
    前提是 ``capability_mask`` 判定这架机单独飞这个点可行（载荷/电量/时限）。
    搬不动就保持原样——宁可如实少派一架，也不派飞不了的架次。

    原地修改并返回同一个列表；只重算被搬任务的 ``estimated_cost``（单点往返
    距离 × 优先级权重），其它任务的顺序与代价不变。
    """
    if not allocations or not uavs:
        return allocations

    mask = capability_mask(
        uavs, tasks,
        energy_per_meter=energy_per_meter,
        sigma_ratio=sigma_ratio,
        payload_margin_ratio=payload_margin_ratio,
    )
    uav_idx = {u.id: i for i, u in enumerate(uavs)}
    task_idx = {t.id: j for j, t in enumerate(tasks)}
    task_by_id = {t.id: t for t in tasks}

    routes: dict[tuple[str, str], list[TaskAllocation]] = {}
    for alloc in allocations:
        key = (alloc.uav_id, alloc.route_id or f"{alloc.uav_id}#0")
        routes.setdefault(key, []).append(alloc)
    for items in routes.values():
        items.sort(key=lambda a: a.route_seq)

    def reassign(key: tuple[str, str], uav: UAV, *, keep_only: TaskAllocation | None = None) -> None:
        """把一条路线（或其中被分出来的单个任务）改派给另一架机

        ``keep_only`` 不为空时只搬这一个任务，其余留在原路线。
        """
        items = routes[key]
        if keep_only is not None:
            items.remove(keep_only)
            moved = [keep_only]
            if not items:                       # 原路线被搬空，直接删键
                routes.pop(key, None)
        else:
            moved = routes.pop(key)
        serial = sum(1 for k in routes if k[0] == uav.id)
        route_id = f"{uav.id}#{serial}"
        for k, alloc in enumerate(moved):
            alloc.uav_id = uav.id
            alloc.route_id = route_id
            alloc.route_seq = k
            task = task_by_id.get(alloc.task_id)
            if task is not None:
                alloc.estimated_cost = (
                    2.0 * distance(uav.position, task.position)
                    * PRIORITY_WEIGHT.get(task.priority.value, 1.0)
                )
        routes[(uav.id, route_id)] = moved

    def idle_uavs() -> list[UAV]:
        used = {key[0] for key in routes}
        return [u for u in uavs if u.id not in used]

    def feasible_for(uav: UAV, items: list[TaskAllocation]) -> bool:
        i = uav_idx[uav.id]
        for alloc in items:
            j = task_idx.get(alloc.task_id)
            if j is None or not mask[i, j]:
                return False
        return True

    # 阶段一：整条路线改派。cw 会把同一架机的多个点拆成多条单点路线，
    # 而另一架完全闲置——整条改派不动路线内部的访问顺序，最安全。
    changed = True
    while changed:
        changed = False
        owners: dict[str, list[tuple[str, str]]] = {}
        for key in routes:
            owners.setdefault(key[0], []).append(key)
        for uav in idle_uavs():
            target = next(
                (
                    key
                    for owner, keys in owners.items() if len(keys) >= 2
                    for key in keys
                    if feasible_for(uav, routes[key])
                ),
                None,
            )
            if target is not None:
                reassign(target, uav)
                changed = True
                break

    # 阶段二：从"串了 ≥2 个点"的路线里匀一个点给闲置机。
    for uav in idle_uavs():
        donor = next(
            ((key, items) for key, items in routes.items() if len(items) >= 2),
            None,
        )
        if donor is None:
            break
        key, items = donor
        pick = next(
            (a for a in reversed(items) if feasible_for(uav, [a])),
            None,
        )
        if pick is not None:
            reassign(key, uav, keep_only=pick)

    # 搬动后顺序要重新编号，否则 route_seq 会出现空洞
    for items in routes.values():
        for k, alloc in enumerate(items):
            alloc.route_seq = k
    return allocations
