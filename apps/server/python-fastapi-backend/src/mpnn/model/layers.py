"""成本感知消息传递层。

标准 MPNN：``m_{j→i} = φ(h_i, h_j)``，聚合后更新节点。
本层的差异只有一处 —— 消息被**成本门控**加权::

    g_ij = σ( f_θ(h_i, h_j, e_ij) − λᵀ c̃_ij )
    m_{j→i} = g_ij · φ(h_i, h_j, e_ij)

λ ≥ 0 保证"其它条件相同时，成本越高门控越弱"，即成本在聚合阶段就被感知，
而不是等最后减一个惩罚项。这就是方案 B 相对方案 A 的全部差别，
消融实验必须能分别关掉两者（见 ``ablation`` 参数）。
"""

from __future__ import annotations

import torch
from torch import nn


class CostAwareMessagePassing(nn.Module):
    def __init__(
        self,
        hidden_dim: int,
        edge_dim: int,
        cost_dim: int = 4,
        dropout: float = 0.1,
        lambda_cost: float = 1.0,
        ablation: str = "cost_gate",
    ) -> None:
        super().__init__()
        # ablation 取值：
        #   full          —— 成本进消息 + 输出端成本项（默认，方案 B）
        #   output_only   —— 成本只进输出端（方案 A）
        #   no_cost       —— 完全去掉成本感知（普通 MPNN）
        #   no_gate       —— 保留边特征但不做门控加权
        self.ablation = ablation
        self.lambda_cost = lambda_cost

        self.message = nn.Sequential(
            nn.Linear(2 * hidden_dim + edge_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim),
        )
        self.gate = nn.Sequential(
            nn.Linear(2 * hidden_dim + cost_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, 1),
        )
        self.u_norm = nn.LayerNorm(hidden_dim)
        self.t_norm = nn.LayerNorm(hidden_dim)
        self.dropout = nn.Dropout(dropout)

    def forward(
        self,
        h_u: torch.Tensor,       # (n, H)
        h_t: torch.Tensor,       # (m, H)
        edge_x: torch.Tensor,    # (n, m, E)
        cost_vec: torch.Tensor,  # (n, m, C) 归一化成本向量 c̃
        feasible: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        n, m = h_u.size(0), h_t.size(0)
        hu = h_u.unsqueeze(1).expand(n, m, -1)
        ht = h_t.unsqueeze(0).expand(n, m, -1)

        messages = self.message(torch.cat([hu, ht, edge_x], dim=-1))

        if self.ablation == "full":
            gate = torch.sigmoid(
                self.gate(torch.cat([hu, ht, cost_vec], dim=-1))
                - self.lambda_cost * cost_vec.sum(dim=-1, keepdim=True)
            )
            messages = messages * gate

        if feasible is None:
            feasible = torch.ones_like(edge_x[..., 0], dtype=torch.bool)
        mask = feasible.unsqueeze(-1)
        messages = messages.masked_fill(~mask, 0)
        agg_u = messages.sum(dim=1) / mask.sum(dim=1).clamp_min(1)
        agg_t = messages.sum(dim=0) / mask.sum(dim=0).clamp_min(1)

        h_u = self.u_norm(h_u + self.dropout(agg_u))
        h_t = self.t_norm(h_t + self.dropout(agg_t))
        return h_u, h_t
