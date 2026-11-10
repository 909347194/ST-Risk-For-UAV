"""训练子系统。

只导出**不依赖 torch** 的部分（场景生成、指标）；数据集与训练器需要显式导入::

    from src.mpnn.training.dataset import GraphDataset
    from src.mpnn.training.trainer import Trainer
"""

from src.mpnn.training.metrics import (
    assignment_metrics,
    brier,
    mae,
    rmse,
    roc_auc,
    spearman,
)
from src.mpnn.training.simulator import (
    PhysicalLabeler,
    SampleTargets,
    Scenario,
    ScenarioGenerator,
)

__all__ = [
    "PhysicalLabeler",
    "SampleTargets",
    "Scenario",
    "ScenarioGenerator",
    "assignment_metrics",
    "brier",
    "mae",
    "rmse",
    "roc_auc",
    "spearman",
]
