"""评价指标（纯 numpy，不依赖 torch / sklearn）。

分两层评价，不要只看模型误差：
- **模型层**：MAE / RMSE / Spearman / Brier / AUC —— 适配性预测准不准
- **分配层**：见 ``assignment_metrics`` —— 最终分配好不好

只报模型层指标是常见的论证漏洞：预测更准不一定分配更好。
"""

from __future__ import annotations

import numpy as np


def _flat(mask: np.ndarray | None, *arrays: np.ndarray) -> list[np.ndarray]:
    if mask is None:
        return [a.reshape(-1) for a in arrays]
    m = mask.reshape(-1).astype(bool)
    return [a.reshape(-1)[m] for a in arrays]


def mae(pred: np.ndarray, target: np.ndarray, mask: np.ndarray | None = None) -> float:
    p, t = _flat(mask, pred, target)
    return float(np.mean(np.abs(p - t))) if p.size else float("nan")


def rmse(pred: np.ndarray, target: np.ndarray, mask: np.ndarray | None = None) -> float:
    p, t = _flat(mask, pred, target)
    return float(np.sqrt(np.mean((p - t) ** 2))) if p.size else float("nan")


def _rankdata(x: np.ndarray) -> np.ndarray:
    """平均秩（与 scipy.stats.rankdata 的 'average' 行为一致）。"""
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(len(x), dtype=np.float64)
    ranks[order] = np.arange(1, len(x) + 1, dtype=np.float64)
    # 处理并列
    sorted_x = x[order]
    i = 0
    while i < len(sorted_x):
        j = i
        while j + 1 < len(sorted_x) and sorted_x[j + 1] == sorted_x[i]:
            j += 1
        if j > i:
            ranks[order[i : j + 1]] = (i + j + 2) / 2.0
        i = j + 1
    return ranks


def spearman(pred: np.ndarray, target: np.ndarray, mask: np.ndarray | None = None) -> float:
    """排序一致性 —— 分配只看相对大小，比绝对值更重要。"""
    p, t = _flat(mask, pred, target)
    if p.size < 3:
        return float("nan")
    rp, rt = _rankdata(p), _rankdata(t)
    rp = rp - rp.mean()
    rt = rt - rt.mean()
    denom = np.sqrt((rp**2).sum() * (rt**2).sum())
    return float((rp * rt).sum() / denom) if denom > 0 else float("nan")


def brier(prob: np.ndarray, target: np.ndarray, mask: np.ndarray | None = None) -> float:
    """概率校准：预测 0.8 的样本，应约有 80% 成功。"""
    p, t = _flat(mask, prob, target)
    return float(np.mean((p - t) ** 2)) if p.size else float("nan")


def roc_auc(prob: np.ndarray, target: np.ndarray, mask: np.ndarray | None = None) -> float:
    """按秩统计的 AUC，天然处理并列。"""
    p, t = _flat(mask, prob, target)
    pos = p[t >= 0.5]
    neg = p[t < 0.5]
    if pos.size == 0 or neg.size == 0:
        return float("nan")
    ranks = _rankdata(p)
    pos_rank_sum = ranks[t >= 0.5].sum()
    return float(
        (pos_rank_sum - pos.size * (pos.size + 1) / 2) / (pos.size * neg.size)
    )


def assignment_metrics(
    utility: np.ndarray,
    chosen: list[tuple[int, int]],
    feasible: np.ndarray,
) -> dict[str, float]:
    """分配层指标：总效益、平均适配、可行率、覆盖率。"""
    n, m = feasible.shape
    total = float(sum(float(utility[i, j]) for i, j in chosen))
    feasible_count = int(feasible.sum())
    return {
        "total_utility": total,
        "mean_utility": total / len(chosen) if chosen else 0.0,
        "assignment_rate": len(chosen) / min(n, m) if min(n, m) else 0.0,
        "feasible_pair_rate": feasible_count / (n * m) if n * m else 0.0,
        "constraint_violations": float(
            sum(1 for i, j in chosen if not feasible[i, j])
        ),
    }
