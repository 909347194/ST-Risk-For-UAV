"""模型层（依赖 torch）。

只在训练与 ``UAV_MPNN_ENGINE=mpnn`` 时被导入；
服务默认走 heuristic 基线，因此没装 torch 也能起。
"""

from src.mpnn.model.layers import CostAwareMessagePassing
from src.mpnn.model.losses import MultiTaskLoss
from src.mpnn.model.network import CostAwareMPNN

__all__ = ["CostAwareMPNN", "CostAwareMessagePassing", "MultiTaskLoss"]
