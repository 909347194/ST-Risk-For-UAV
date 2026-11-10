"""特征层：schema 定义 + 编码实现。

对外只暴露这两个东西；新增特征请改 ``schema.py`` 并升版本号。
"""

from src.mpnn.features.encoder import FeatureEncoder
from src.mpnn.features.schema import (
    COST_VECTOR_NAMES,
    EDGE_FEATURE_DIM,
    EDGE_FEATURES,
    FEATURE_SCHEMA_VERSION,
    OUTPUT_HEADS,
    TASK_FEATURE_DIM,
    TASK_FEATURES,
    UAV_FEATURE_DIM,
    UAV_FEATURES,
    describe,
    feature_schema_hash,
)

__all__ = [
    "COST_VECTOR_NAMES",
    "EDGE_FEATURES",
    "EDGE_FEATURE_DIM",
    "FEATURE_SCHEMA_VERSION",
    "OUTPUT_HEADS",
    "TASK_FEATURES",
    "TASK_FEATURE_DIM",
    "UAV_FEATURES",
    "UAV_FEATURE_DIM",
    "FeatureEncoder",
    "describe",
    "feature_schema_hash",
]
