"""任务分配算法公共模块 — 常量与代价/航程工具（DE / CW 共用）"""

import numpy as np

from src.domain.models import UAV, Task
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


def capability_mask(
    uavs: list[UAV],
    tasks: list[Task],
    *,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
    payload_margin_ratio: float = 0.1,
    close_loop: bool = True,
) -> np.ndarray:
    """(N_uav, N_task) 布尔矩阵：True = 这架机单独执行这个任务可行

    三条**硬约束**（任何一条不满足即 False）：

    * 载荷：``payload ≤ max_payload × (1 − payload_margin_ratio)`` —— 默认留 10%
      余量，不允许"刚好卡边"。高原风、悬停、爬升都会吃余量，卡边等于把风险
      留给现场；
    * 电量：``往返能耗 + σ ≤ battery``，σ = ``sigma_ratio × battery``
    * 时限：``往返时长 ≤ task.time_limit``（未给时限不判）

    这一层只管"单任务单独往返"；串飞后的总能耗/总时长由
    ``clarke_wright.capacity.feasible`` 与 DE 适应度按**整条路线**再判。
    两层不能合并：只做本层会放过超航程的串飞，只做路线层会让匈牙利
    把不可行对当正常代价去匹配。
    """
    mask = np.ones((len(uavs), len(tasks)), dtype=bool)
    tol = 1e-9
    for i, uav in enumerate(uavs):
        sigma = sigma_ratio * uav.battery
        payload_limit = uav.max_payload * (1.0 - payload_margin_ratio)
        for j, task in enumerate(tasks):
            d = distance(uav.position, task.position)
            if close_loop:
                d *= 2.0
            if task.payload_weight > payload_limit + tol:
                mask[i, j] = False
            elif d * energy_per_meter + sigma > uav.battery + tol:
                mask[i, j] = False
            elif task.time_limit is not None and d / uav.speed > task.time_limit + tol:
                mask[i, j] = False
    return mask


def capability_reasons(
    uav: UAV,
    task: Task,
    *,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
    payload_margin_ratio: float = 0.1,
    close_loop: bool = True,
) -> list[str]:
    """逐条说明为什么这架机执行不了这个任务；空列表 = 可行

    与 ``capability_mask`` 同口径，只用于给 unassigned 任务写原因，
    不参与判定（判定走掩码，避免逐对构造字符串拖慢求解）。
    """
    reasons: list[str] = []
    d = distance(uav.position, task.position)
    if close_loop:
        d *= 2.0
    payload_limit = uav.max_payload * (1.0 - payload_margin_ratio)
    if task.payload_weight > payload_limit + 1e-9:
        reasons.append(
            f"载荷余量不足：需 {task.payload_weight:.1f} kg > 可用 {payload_limit:.2f} kg"
            f"（{uav.max_payload:.1f} kg 留 {payload_margin_ratio:.0%}）"
        )
    need = d * energy_per_meter + sigma_ratio * uav.battery
    if need > uav.battery + 1e-9:
        reasons.append(f"电量不足：往返+余量需 {need:.0f} Wh > 电池 {uav.battery:.0f} Wh")
    if task.time_limit is not None and d / uav.speed > task.time_limit + 1e-9:
        reasons.append(f"超时：往返需 {d / uav.speed:.0f} s > 时限 {task.time_limit:.0f} s")
    return reasons
