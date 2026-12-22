"""匈牙利算法 — 最优一对一任务分配"""

import itertools

from src.domain.models import UAV, Task, TaskAllocation
from src.utils.utils import distance
from src.algorithms.task_allocation._common import (
    BIG_COST,
    capability_mask,
    selection_penalty,
)

PRIORITY_WEIGHT = {"low": 1.0, "medium": 1.5, "high": 2.0, "urgent": 3.0}


def _build_cost_matrix(
    uavs: list[UAV], tasks: list[Task], round_trip: bool = True
) -> list[list[float]]:
    """代价 = 距离 × 优先级权重；round_trip=True 按往返（2d）计

    单基站下每架机到同一任务的距离相同，矩阵列会完全相等——这是真实的，
    不在这里人为打散；选机差异要靠能力过滤（capability_mask）与后续的
    使用计数/机型匹配来体现。
    """
    matrix = []
    for uav in uavs:
        row = []
        for task in tasks:
            d = distance(uav.position, task.position)
            if round_trip:
                d *= 2.0
            w = PRIORITY_WEIGHT.get(task.priority, 1.0)
            row.append(d * w)
        matrix.append(row)
    return matrix


def _hungarian_solve(cost_matrix: list[list[float]]) -> list[tuple[int, int]]:
    """最小代价指派：小规模穷举，大规模走 O(n³) 最短增广路。

    原实现只做穷举，n=11 时 11! ≈ 4000 万次排列，单次分配要 30 秒以上。
    n ≤ 7 保留穷举（5040 次，行为与历史版本完全一致），更大规模改用
    带势函数的最短增广路算法，结果同样是全局最优。
    """
    n_rows = len(cost_matrix)
    n_cols = len(cost_matrix[0])
    n = max(n_rows, n_cols)

    if n <= 7:
        padded = [[0.0] * n for _ in range(n)]
        for i in range(n_rows):
            for j in range(n_cols):
                padded[i][j] = cost_matrix[i][j]

        best_cost = float("inf")
        best_assignment: list[tuple[int, int]] = []

        for perm in itertools.permutations(range(n)):
            cost = sum(padded[i][perm[i]] for i in range(n_rows))
            if cost < best_cost:
                best_cost = cost
                best_assignment = [(i, perm[i]) for i in range(n_rows) if perm[i] < n_cols]

        return best_assignment

    # 补齐成方阵，空行/空列代价 0（等价于“未匹配不收费”）
    BIG = 1e12
    a = [[0.0] * (n + 1) for _ in range(n + 1)]
    for i in range(n_rows):
        for j in range(n_cols):
            value = cost_matrix[i][j]
            a[i + 1][j + 1] = value if value < BIG else BIG

    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)  # p[j] = 占据第 j 列的行号
    way = [0] * (n + 1)
    inf = float("inf")

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = inf
            j1 = 0
            for j in range(1, n + 1):
                if used[j]:
                    continue
                cur = a[i0][j] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j] = cur
                    way[j] = j0
                if minv[j] < delta:
                    delta = minv[j]
                    j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    return sorted(
        (p[j] - 1, j - 1)
        for j in range(1, n + 1)
        if p[j] != 0 and p[j] <= n_rows and j <= n_cols
    )


def hungarian_allocate(
    uavs: list[UAV],
    tasks: list[Task],
    cost_matrix: list[list[float]] | None = None,
    *,
    capability: bool = True,
    round_trip: bool = True,
    energy_per_meter: float = 0.1,
    sigma_ratio: float = 0.1,
    payload_margin_ratio: float = 0.1,
    usage: dict[str, int] | None = None,
    selection_weight: float = 1e-3,
    **kwargs,
) -> tuple[list[TaskAllocation], list[str]]:
    """使用匈牙利算法进行任务分配

    cost_matrix: 可选外部代价矩阵 (len(uavs) × len(tasks)),缺省自建
    (往返距离 × 优先级权重)。统筹器经此注入能力预过滤矩阵,INF 表示不可行。

    capability: True 时先按 ``capability_mask`` 把不可行配对置 BIG_COST，
        solve 后丢弃这些配对（任务进 unassigned）。载荷/电量/时限任一不满足
        即不可行 —— 这是"不派飞不回来或装不下的机"的最后一道闸。
    round_trip: 代价按往返计。×2 是全局常数，**不改变最优指派**，
        只让 estimated_cost 反映真实往返距离；真正改变选机的是 capability。
    """
    if cost_matrix is not None:
        if not isinstance(cost_matrix, list) or len(cost_matrix) != len(uavs):
            raise ValueError(
                f"cost_matrix 必须为 {len(uavs)}×{len(tasks)} 矩阵，当前行数: {len(cost_matrix) if isinstance(cost_matrix, list) else '非列表'}"
            )
        for i, row in enumerate(cost_matrix):
            if not isinstance(row, list) or len(row) != len(tasks):
                raise ValueError(
                    f"cost_matrix 第 {i} 行必须为长度 {len(tasks)} 的列表，当前: {len(row) if isinstance(row, list) else '非列表'}"
                )
            for v in row:
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    # 端点契约要求 ValueError(映射 400),非 TypeError(500)
                    raise ValueError(f"cost_matrix 元素必须为数值，当前: {v!r}")  # noqa: TRY004

    if not uavs or not tasks:
        return [], [t.id for t in tasks]

    if cost_matrix is None:
        cost_matrix = _build_cost_matrix(uavs, tasks, round_trip=round_trip)
        if selection_weight > 0:
            # 同基站下代价常完全相同：加一个远小于最小真实代价差的附加项，
            # 只在"同价"时决定胜负，不同价时不影响真实最优
            usage_map = {u.id: int(getattr(u, "sortie_count", 0) or 0) for u in uavs}
            if usage:
                usage_map.update(usage)      # 显式传入优先于机队自带计数
            max_usage = max(usage_map.values(), default=0) or 1
            cost_matrix = [
                [
                    c + selection_weight * selection_penalty(
                        uavs[i], tasks[j],
                        payload_margin_ratio=payload_margin_ratio,
                        usage=usage_map.get(uavs[i].id, 0),
                        max_usage=max_usage,
                    )
                    for j, c in enumerate(row)
                ]
                for i, row in enumerate(cost_matrix)
            ]

    if capability:
        mask = capability_mask(
            uavs, tasks,
            energy_per_meter=energy_per_meter,
            sigma_ratio=sigma_ratio,
            payload_margin_ratio=payload_margin_ratio,
        )
        # 新建矩阵，不改调用方传入的对象
        cost_matrix = [
            [BIG_COST if not mask[i][j] else cost_matrix[i][j] for j in range(len(tasks))]
            for i in range(len(uavs))
        ]

    else:
        from src.domain.capabilities import mismatches
        cost_matrix = [
            [BIG_COST if mismatches(u, t) else cost_matrix[i][j] for j, t in enumerate(tasks)]
            for i, u in enumerate(uavs)
        ]
    assignment = _hungarian_solve(cost_matrix)

    allocations = []
    assigned_task_indices = set()
    for uav_idx, task_idx in assignment:
        cost = cost_matrix[uav_idx][task_idx]
        if cost >= BIG_COST:
            # 不可行配对：匈牙利仍会给出配对，必须在这里丢掉，否则等于
            # "解出来了却派不出去"，任务会静默消失
            continue
        allocations.append(
            TaskAllocation(
                uav_id=uavs[uav_idx].id,
                task_id=tasks[task_idx].id,
                estimated_cost=cost,
                route_id=f"{uavs[uav_idx].id}#0",   # 匈牙利每机最多一个任务
                route_seq=0,
            )
        )
        assigned_task_indices.add(task_idx)

    unassigned = [tasks[i].id for i in range(len(tasks)) if i not in assigned_task_indices]
    return allocations, unassigned
