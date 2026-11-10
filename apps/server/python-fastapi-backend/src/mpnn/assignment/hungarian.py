"""全局分配：在"适配性得分矩阵"之上求可行的一对一匹配。

⚠️ 分工必须清楚：模型只给 **分数**，求解器负责 **约束与全局最优**。
绝不能"每架 UAV 各自挑最高分"——那是局部贪心，不是分配。
"""

from __future__ import annotations

import numpy as np

# 不可行边的惩罚，必须大于任何可能的效益差
BIG_M = 1e6
_INFEASIBLE = BIG_M / 2


def _min_cost_assignment(cost: np.ndarray) -> list[tuple[int, int]]:
    """经典匈牙利算法（最短增广路，O(n²m)），要求 n <= m。

    实现取自 potentials + augmenting path 的标准形式；
    ``tests/test_mpnn_assignment.py`` 会用暴力枚举对小规模做等价性验证。
    """
    n, m = cost.shape
    if n == 0 or m == 0:
        return []

    inf = float("inf")
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)   # p[j] = 匹配到列 j 的行（1-based），0 表示未匹配
    way = [0] * (m + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)

        while True:
            used[j0] = True
            i0 = p[j0]
            delta = inf
            j1 = -1
            for j in range(1, m + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1, j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j] = cur
                    way[j] = j0
                if minv[j] < delta:
                    delta = minv[j]
                    j1 = j
            for j in range(m + 1):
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

    return [(p[j] - 1, j - 1) for j in range(1, m + 1) if p[j] != 0]


class HungarianSolver:
    """最大化总效益的一对一分配（矩形矩阵自动转置）。"""

    name = "hungarian"

    def solve(
        self,
        score: np.ndarray,
        feasible: np.ndarray,
    ) -> tuple[list[tuple[int, int]], str]:
        n, m = score.shape
        if n == 0 or m == 0:
            return [], "empty"

        cost = np.where(feasible, -score.astype(np.float64), BIG_M)
        transposed = n > m
        if transposed:
            cost = cost.T
        pairs = _min_cost_assignment(cost)
        if transposed:
            pairs = [(j, i) for (i, j) in pairs]

        valid = [(i, j) for (i, j) in pairs if feasible[i, j]]
        note = "hungarian" if not transposed else "hungarian(transposed)"
        return valid, note


class GreedySolver:
    """按效用降序贪心。规模大、时限紧时使用，结果劣于匈牙利但可解释。"""

    name = "greedy"

    def solve(
        self,
        score: np.ndarray,
        feasible: np.ndarray,
    ) -> tuple[list[tuple[int, int]], str]:
        n, m = score.shape
        used_u: set[int] = set()
        used_t: set[int] = set()
        pairs: list[tuple[int, int]] = []

        order = np.dstack(np.unravel_index(np.argsort(-score, axis=None), score.shape))[0]
        for i, j in order:
            i, j = int(i), int(j)
            if not feasible[i, j] or i in used_u or j in used_t:
                continue
            used_u.add(i)
            used_t.add(j)
            pairs.append((i, j))
            if len(pairs) == min(n, m):
                break
        return pairs, "greedy"


def get_solver(name: str):
    key = (name or "hungarian").lower()
    if key in {"hungarian", "mpnn_hungarian", "optimal"}:
        return HungarianSolver()
    if key in {"greedy", "mpnn_greedy"}:
        return GreedySolver()
    # 未知求解器不静默降级——交给 API 层报 400
    raise KeyError(name)
