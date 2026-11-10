"""成本感知 MPNN 适配性评估子系统。

分层（数据流单向，禁止反向依赖）::

    features   领域对象 → 定长向量（schema 在此冻结）
    graph      成本模型 + 二部图组装
    feasibility 硬约束掩码（可不依赖模型独立运行）
    model      torch 网络（仅在训练 / mpnn 模式下导入）
    inference  引擎（heuristic 基线 / mpnn），对外只暴露 predict
    assignment 得分矩阵 → 可行全局分配
    training   仿真数据、损失、指标、训练循环

对外入口：``MPNNPipeline``（API 层只用它）。
"""

from src.mpnn.config import CostWeights, MPNNConfig, NormalizationRefs
from src.mpnn.errors import (
    MPNNConfigError,
    MPNNError,
    MPNNModelUnavailableError,
    MPNNRequestError,
    MPNNSchemaMismatchError,
)
from src.mpnn.pipeline import (
    MPNNPipeline,
    PipelineOptions,
    allocate_with_mpnn,
)
from src.mpnn.types import (
    AdaptationPrediction,
    Assignment,
    AssignmentPlan,
    EdgeCosts,
    GraphSample,
    TaskAttributes,
    UavAttributes,
)

__all__ = [
    "AdaptationPrediction",
    "Assignment",
    "AssignmentPlan",
    "CostWeights",
    "EdgeCosts",
    "GraphSample",
    "MPNNConfig",
    "MPNNConfigError",
    "MPNNError",
    "MPNNModelUnavailableError",
    "MPNNPipeline",
    "MPNNRequestError",
    "MPNNSchemaMismatchError",
    "NormalizationRefs",
    "PipelineOptions",
    "TaskAttributes",
    "UavAttributes",
    "allocate_with_mpnn",
]
