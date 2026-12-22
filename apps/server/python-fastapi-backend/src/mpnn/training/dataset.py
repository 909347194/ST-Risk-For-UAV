"""数据集封装（依赖 torch）。

样本 = 一张二部图 + 一组标签，形状不定长（每次场景规模不同），
因此 ``batch_size`` 必须为 1，或自行实现图批处理（``GraphBatch``）。

TODO(batch): 实现按节点/边拼接的批处理，把 n 张小图打包成一张大不连通图，
性能提升主要来自这里；骨架阶段先用单图训练保证正确性。
"""

from __future__ import annotations

from typing import Any

import torch
from torch.utils.data import Dataset

from src.mpnn.config import MPNNConfig
from src.mpnn.graph.builder import BipartiteGraphBuilder
from src.mpnn.training.simulator import PhysicalLabeler, ScenarioGenerator


class GraphDataset(Dataset[dict[str, torch.Tensor]]):
    """按需（且可复现地）生成场景的惰性数据集。

    同一 ``index`` 永远得到同一张图：seed = ``base_seed + index``，
    这样训练/验证切分不需要把全部图存内存。
    """

    def __init__(
        self,
        size: int,
        config: MPNNConfig,
        *,
        profile: str = "default",
        base_seed: int = 0,
        noise: float = 0.0,
    ) -> None:
        self.size = size
        self.config = config
        self.profile = profile
        self.base_seed = base_seed
        self.noise = noise
        self._builder = BipartiteGraphBuilder(config)
        self._cache: dict[int, dict[str, torch.Tensor]] = {}

    def __len__(self) -> int:
        return self.size

    def __getitem__(self, index: int) -> dict[str, torch.Tensor]:
        if not 0 <= index < self.size:
            raise IndexError(index)
        if index in self._cache:
            return self._cache[index]

        seed = self.base_seed + index
        scenario = ScenarioGenerator(seed).sample(self.profile)
        graph = self._builder.build(scenario.uavs, scenario.tasks)
        targets = PhysicalLabeler(self.config, noise=self.noise, seed=seed).label(graph)

        sample: dict[str, Any] = {
            "uav_x": torch.as_tensor(graph.uav_x, dtype=torch.float32),
            "task_x": torch.as_tensor(graph.task_x, dtype=torch.float32),
            "edge_x": torch.as_tensor(graph.edge_x, dtype=torch.float32),
            "cost_vec": torch.as_tensor(graph.edge_x[..., 1:5], dtype=torch.float32),
            "success": torch.as_tensor(targets.success, dtype=torch.float32),
            "energy_norm": torch.as_tensor(targets.energy_norm, dtype=torch.float32),
            "duration_norm": torch.as_tensor(targets.duration_norm, dtype=torch.float32),
            "risk": torch.as_tensor(targets.risk, dtype=torch.float32),
            "mask": torch.as_tensor(targets.mask, dtype=torch.bool),
        }
        self._cache[index] = sample
        return sample
