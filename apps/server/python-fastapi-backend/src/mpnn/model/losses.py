"""多任务损失。

    L = α·L_success + β·L_cost + γ·L_utility

- ``L_success``：二元交叉熵（标签来自仿真是否完成 / 历史记录）
- ``L_cost``：Huber（对能耗、耗时、风险的少量异常值不敏感）
- ``L_utility``：可选，直接对齐"参考分配方案的总效益"（需自监督或优化目标驱动）

注意：不能只优化 L_success。成功率高但能耗爆炸的方案，分配层会直接排掉，
导致训练目标与最终指标脱节。
"""

from __future__ import annotations

from collections.abc import Mapping

import torch
from torch import nn
from torch.nn import functional as F


class MultiTaskLoss(nn.Module):
    def __init__(
        self,
        alpha: float = 1.0,
        beta: float = 1.0,
        gamma: float = 0.0,
        huber_delta: float = 1.0,
    ) -> None:
        super().__init__()
        self.alpha = alpha
        self.beta = beta
        self.gamma = gamma
        self.huber = nn.HuberLoss(delta=huber_delta, reduction="none")

    def forward(
        self,
        outputs: Mapping[str, torch.Tensor],
        targets: Mapping[str, torch.Tensor],
        mask: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, dict[str, torch.Tensor]]:
        """``mask`` 为 (n, m) bool，用于跳过不可行/未标注的边。"""
        weights = None
        if mask is not None:
            weights = mask.to(outputs["success_prob"].dtype)

        def _reduce(loss: torch.Tensor) -> torch.Tensor:
            if weights is None:
                return loss.mean()
            denom = weights.sum().clamp_min(1.0)
            return (loss * weights).sum() / denom

        l_success = _reduce(
            F.binary_cross_entropy(outputs["success_prob"].clamp(1e-6, 1 - 1e-6), targets["success"], reduction="none")
        )
        l_energy = _reduce(self.huber(outputs["energy_norm"], targets["energy_norm"]))
        l_duration = _reduce(self.huber(outputs["duration_norm"], targets["duration_norm"]))
        l_risk = _reduce(self.huber(outputs["risk"], targets["risk"]))
        l_cost = l_energy + l_duration + l_risk

        total = self.alpha * l_success + self.beta * l_cost

        l_utility = torch.zeros((), device=l_success.device)
        if self.gamma > 0 and "utility" in targets and "utility" in outputs:
            l_utility = _reduce(self.huber(outputs["utility"], targets["utility"]))
            total = total + self.gamma * l_utility

        parts = {
            "loss": total.detach(),
            "success": l_success.detach(),
            "energy": l_energy.detach(),
            "duration": l_duration.detach(),
            "risk": l_risk.detach(),
            "utility": l_utility.detach(),
        }
        return total, parts
