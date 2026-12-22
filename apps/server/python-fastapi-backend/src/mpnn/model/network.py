"""完整网络：节点编码 → L 层成本感知消息传递 → 多任务输出头。

多任务头的意义在于把"能不能做"（成功概率）与"代价多大"（能耗/耗时/风险）分开，
避免把两者压成一个不可解释的适配性分数。
"""

from __future__ import annotations

import torch
from torch import nn

from src.mpnn.features.schema import (
    EDGE_FEATURE_DIM,
    TASK_FEATURE_DIM,
    UAV_FEATURE_DIM,
)
from src.mpnn.model.layers import CostAwareMessagePassing


class CostAwareMPNN(nn.Module):
    def __init__(
        self,
        uav_dim: int = UAV_FEATURE_DIM,
        task_dim: int = TASK_FEATURE_DIM,
        edge_dim: int = EDGE_FEATURE_DIM,
        cost_dim: int = 4,
        hidden_dim: int = 64,
        num_layers: int = 3,
        dropout: float = 0.1,
        lambda_cost: float = 1.0,
        ablation: str = "full",
    ) -> None:
        super().__init__()
        self.model_kwargs = {
            "uav_dim": uav_dim,
            "task_dim": task_dim,
            "edge_dim": edge_dim,
            "cost_dim": cost_dim,
            "hidden_dim": hidden_dim,
            "num_layers": num_layers,
            "dropout": dropout,
            "lambda_cost": lambda_cost,
            "ablation": ablation,
        }

        self.uav_encoder = nn.Sequential(
            nn.Linear(uav_dim, hidden_dim), nn.ReLU(), nn.Linear(hidden_dim, hidden_dim)
        )
        self.task_encoder = nn.Sequential(
            nn.Linear(task_dim, hidden_dim), nn.ReLU(), nn.Linear(hidden_dim, hidden_dim)
        )
        self.layers = nn.ModuleList(
            CostAwareMessagePassing(
                hidden_dim=hidden_dim,
                edge_dim=edge_dim,
                cost_dim=cost_dim,
                dropout=dropout,
                lambda_cost=lambda_cost,
                ablation=ablation,
            )
            for _ in range(num_layers)
        )

        # 成对表征：两端节点 + 边特征 + 成本向量
        pair_dim = 2 * hidden_dim + edge_dim + cost_dim
        self.pair_trunk = nn.Sequential(
            nn.Linear(pair_dim, hidden_dim), nn.ReLU(), nn.Dropout(dropout)
        )
        self.head_success = nn.Linear(hidden_dim, 1)
        self.head_energy = nn.Linear(hidden_dim, 1)
        self.head_duration = nn.Linear(hidden_dim, 1)
        self.head_risk = nn.Linear(hidden_dim, 1)

    def forward(
        self,
        uav_x: torch.Tensor,     # (n, D_U)
        task_x: torch.Tensor,    # (m, D_T)
        edge_x: torch.Tensor,    # (n, m, D_E)
        cost_vec: torch.Tensor,  # (n, m, C)
        feasible: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        h_u = self.uav_encoder(uav_x)
        h_t = self.task_encoder(task_x)

        for layer in self.layers:
            h_u, h_t = layer(h_u, h_t, edge_x, cost_vec, feasible)

        n, m = h_u.size(0), h_t.size(0)
        pair = torch.cat(
            [
                h_u.unsqueeze(1).expand(n, m, -1),
                h_t.unsqueeze(0).expand(n, m, -1),
                edge_x,
                cost_vec,
            ],
            dim=-1,
        )
        z = self.pair_trunk(pair)

        # 能耗 / 耗时用 ±50% 残差修正保证非负；风险与成功概率走 sigmoid
        return {
            "success_prob": torch.sigmoid(self.head_success(z)).squeeze(-1),
            "energy_norm": cost_vec[..., 0] * (1 + 0.5 * self.head_energy(z).squeeze(-1).tanh()),
            "duration_norm": cost_vec[..., 1] * (1 + 0.5 * self.head_duration(z).squeeze(-1).tanh()),
            "risk": torch.sigmoid(self.head_risk(z)).squeeze(-1),
            "embedding": z,
        }
