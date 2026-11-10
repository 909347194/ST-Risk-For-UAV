"""推理引擎契约 + 不依赖 torch 的基线实现。

为什么要有基线引擎：
1. Node 侧今天就要联调，不能等模型训完；
2. 论文要求「普通 MPNN / 成本感知 MPNN / 传统方法」对照，基线本身就是对照组；
3. torch 缺失、checkpoint 未就绪时，服务不能整体挂掉。
"""

from __future__ import annotations

from typing import Protocol

import numpy as np

from src.mpnn.config import MPNNConfig
from src.mpnn.features.schema import FEATURE_SCHEMA_VERSION, feature_schema_hash
from src.mpnn.types import AdaptationPrediction, GraphSample


class AdaptabilityEngine(Protocol):
    """引擎契约：输入一张图，输出分数矩阵。"""

    name: str
    available: bool

    def predict(self, graph: GraphSample) -> AdaptationPrediction: ...


class HeuristicUtilityEngine:
    """解析式基线：适配度由"能力缺口 + 资源压力"给出，效益扣成本。

    它不学习任何东西，价值在于给出**同一目标函数下的可对照下界**。
    """

    name = "heuristic-baseline"
    available = True

    def __init__(self, config: MPNNConfig) -> None:
        self.config = config

    def predict(self, graph: GraphSample) -> AdaptationPrediction:
        refs = self.config.refs
        w = self.config.weights
        costs = graph.costs

        energy_n = costs.energy_wh / refs.energy_wh
        time_n = costs.duration_s / refs.duration_s
        risk = np.clip(costs.risk, 0.0, 1.0)
        gap = np.clip(costs.capability_gap, 0.0, 1.0)

        # 能耗占可用电量的比例（edge_x 第 6 列）
        energy_ratio = graph.edge_x[:, :, 5].astype(np.float64)

        # 成功概率：能力缺口与资源压力共同压低
        pressure = np.clip((energy_ratio - 0.6) / 0.4, 0.0, 1.0)
        success = np.clip(1.0 - 0.6 * gap - 0.4 * pressure, 0.0, 1.0)

        cost_term = (
            w.energy * energy_n
            + w.time * time_n
            + w.risk * risk
            + w.capability_gap * gap
        )
        utility = graph.task_values[None, :] * success - cost_term

        # 适配度：效用经 logistic 映射到 [0,1]，与"净效益"区分开
        adaptability = 1.0 / (1.0 + np.exp(-2.0 * utility))

        return AdaptationPrediction(
            success_prob=success.astype(np.float32),
            energy_wh=costs.energy_wh.astype(np.float32),
            duration_s=costs.duration_s.astype(np.float32),
            risk=risk.astype(np.float32),
            utility=utility.astype(np.float32),
            adaptability=adaptability.astype(np.float32),
            engine=self.name,
            feature_schema=f"{FEATURE_SCHEMA_VERSION}#{feature_schema_hash()}",
        )
