"""特征 schema —— 定义向量各维的含义与顺序。

**这是全子系统最需要冻结的东西**：训练侧与推理侧、checkpoint 与代码，
只要这份定义变了，老模型就不再适用。因此：
- 只允许在末尾追加维度（``*_V2`` 式破坏性变更必须升 ``FEATURE_SCHEMA_VERSION``）；
- ``feature_schema_hash()`` 会写进 checkpoint，加载时逐字比对。
"""

from __future__ import annotations

import hashlib
from typing import Final

from src.domain.capabilities import SCALES

FEATURE_SCHEMA_VERSION: Final[str] = "uav-task-bipartite-v3"

# 无人机节点特征，长度 = UAV_FEATURE_DIM
UAV_FEATURES: Final[tuple[str, ...]] = (
    "speed_norm",              # 最大速度 / refs.speed_mps
    "payload_norm",            # 最大载荷 / refs.payload_kg
    "battery_norm",            # 电池容量 / refs.battery_wh
    "endurance_norm",          # 满电可飞距离 / refs.distance_m
    "energy_per_meter_norm",   # 每米能耗（越小越省） / 默认值
    "status_is_idle",          # 处于 idle
    "status_is_available",     # idle 或 assigned（可接新任务）
    "sensor_norm",             # 成像分辨率（扩展属性）
    "comm_norm",               # 通信距离（扩展属性）
    "reliability",             # 历史可靠性（扩展属性）
    "position_x_norm",         # 绝对位置 x / refs.position_scale
    "position_y_norm",         # 绝对位置 y / refs.position_scale
    *SCALES,
)

# 任务节点特征
TASK_FEATURES: Final[tuple[str, ...]] = (
    "payload_demand_norm",     # 需求载荷 / refs.payload_kg
    "time_limit_norm",         # 时限 / refs.duration_s
    "has_time_limit",          # 是否有时限（区分"无限制"与"限 0 秒"）
    "priority_ord",            # 优先级归一化到 [0,1]
    "precision_norm",          # 精度要求（扩展属性，越小越严）
    "area_norm",               # 作业面积（扩展属性）
    "position_x_norm",
    "position_y_norm",
    "position_z_norm",
    *("required_" + key for key in SCALES),
)

# 边特征（成本感知设计的重点）
EDGE_FEATURES: Final[tuple[str, ...]] = (
    "distance_norm",           # 往返距离 / refs.distance_m
    "energy_norm",             # 预计能耗 / refs.energy_wh
    "duration_norm",           # 预计耗时 / refs.duration_s
    "risk",                    # 执行风险 ∈ [0,1]
    "capability_gap",          # 能力差距 ∈ [0,1]，0 = 完全匹配
    "energy_reserve_ratio",    # 能耗 / 可用电量，>1 即不可行
    "payload_ratio",
    "time_slack_norm",         # (时限 − 耗时)/时限，无时限记 1
    "sensor_margin",
    "model_allowed",
)

# 成本向量顺序（门控与损失共用，必须与 EdgeCosts.as_stack 一致）
COST_VECTOR_NAMES: Final[tuple[str, ...]] = (
    "energy",
    "duration",
    "risk",
    "capability_gap",
)

# 模型输出头名称
OUTPUT_HEADS: Final[tuple[str, ...]] = (
    "success_prob",
    "energy_wh",
    "duration_s",
    "risk",
)

UAV_FEATURE_DIM: Final[int] = len(UAV_FEATURES)
TASK_FEATURE_DIM: Final[int] = len(TASK_FEATURES)
EDGE_FEATURE_DIM: Final[int] = len(EDGE_FEATURES)


def feature_schema_hash() -> str:
    """schema 指纹：版本号 + 三组特征名 + 成本顺序，任一变更都会改变哈希。"""
    payload = "|".join(
        [
            FEATURE_SCHEMA_VERSION,
            ",".join(UAV_FEATURES),
            ",".join(TASK_FEATURES),
            ",".join(EDGE_FEATURES),
            ",".join(COST_VECTOR_NAMES),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def describe() -> dict[str, object]:
    """给 ``GET /mpnn/model`` 用的可读描述。"""
    return {
        "feature_schema": FEATURE_SCHEMA_VERSION,
        "feature_schema_hash": feature_schema_hash(),
        "uav_features": list(UAV_FEATURES),
        "task_features": list(TASK_FEATURES),
        "edge_features": list(EDGE_FEATURES),
        "output_heads": list(OUTPUT_HEADS),
        "dims": {
            "uav": UAV_FEATURE_DIM,
            "task": TASK_FEATURE_DIM,
            "edge": EDGE_FEATURE_DIM,
        },
    }
