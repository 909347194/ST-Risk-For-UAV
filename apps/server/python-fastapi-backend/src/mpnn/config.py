"""MPNN 适配性评估 — 配置与权重。

设计原则：
- 所有权重 / 参考值集中在此，禁止散落到算法实现里。
- 可通过环境变量覆盖（前缀 ``UAV_MPNN_``），便于线上调参与灰度。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# 适配度达到该阈值才判定"适合"（可行但性价比不足的一律不算 adaptable）
ADAPTABLE_THRESHOLD = 0.5


@dataclass(slots=True)
class NormalizationRefs:
    """归一化参考量（把物理单位映射到 O(1) 量纲）。

    这些值决定特征尺度，训练与推理必须使用同一份；改动等价于特征 schema 变更，
    老 checkpoint 会失效（见 ``features.schema.feature_schema_hash``）。
    """

    distance_m: float = 5_000.0
    duration_s: float = 600.0
    energy_wh: float = 100.0
    speed_mps: float = 20.0
    payload_kg: float = 5.0
    battery_wh: float = 500.0
    position_scale: float = 1_000.0


@dataclass(slots=True)
class CostWeights:
    """综合效益 U_ij = V_j·p̂_ij − λE·Ê/E0 − λT·T̂/T0 − λR·R̂ 中的 λ。

    ⚠️ 这不是"重要性排序"，而是代价的边际替代率，需要与任务价值量纲一起标定。
    """

    energy: float = 0.35
    time: float = 0.25
    risk: float = 0.20
    capability_gap: float = 0.20

    def as_vector(self) -> tuple[float, float, float, float]:
        """顺序必须与 ``features.schema.COST_VECTOR_NAMES`` 一致。"""
        return (self.energy, self.time, self.risk, self.capability_gap)


@dataclass(slots=True)
class MPNNConfig:
    """MPNN 子系统的全部可调项。"""

    # ── 运行模式 ──
    # heuristic：不依赖 torch 的确定性基线引擎（用于 Node 联调 / 回归对照）
    # mpnn：加载 checkpoint 走神经网络
    # auto：权重和对应依赖可用则 mpnn，否则回落 heuristic
    engine: str = "mpnn"
    model_path: str | None = str(Path(__file__).with_name("model_v3.npz"))
    device: str = "cpu"
    # 单次请求允许的图上界，超出直接 400（避免 O(n³) 打爆进程）
    max_uavs: int = 200
    max_tasks: int = 200
    # 分配求解器兜底上界（无 scipy 时）
    max_exact_assignment_pairs: int = 12

    # ── 物理成本模型 ──
    energy_per_meter_wh: float = 0.1
    min_battery_reserve: float = 0.2
    round_trip: bool = True  # 是否计入返航距离

    # ── 归一化与权重 ──
    refs: NormalizationRefs = field(default_factory=NormalizationRefs)
    weights: CostWeights = field(default_factory=CostWeights)

    # ── 训练（训练器见 training/trainer.py）──
    hidden_dim: int = 32
    num_layers: int = 2
    dropout: float = 0.1
    lambda_cost_gate: float = 1.0

    @classmethod
    def from_env(cls) -> MPNNConfig:
        """从 ``UAV_MPNN_*`` 环境变量构造，未设置则用默认值。"""
        cfg = cls()
        cfg.engine = os.getenv("UAV_MPNN_ENGINE", cfg.engine).lower()
        cfg.model_path = os.getenv("UAV_MPNN_MODEL_PATH") or cfg.model_path
        cfg.device = os.getenv("UAV_MPNN_DEVICE", cfg.device)
        cfg.energy_per_meter_wh = float(
            os.getenv("UAV_MPNN_ENERGY_PER_METER_WH", cfg.energy_per_meter_wh)
        )
        cfg.min_battery_reserve = float(
            os.getenv("UAV_MPNN_MIN_BATTERY_RESERVE", cfg.min_battery_reserve)
        )
        cfg.hidden_dim = int(os.getenv("UAV_MPNN_HIDDEN_DIM", cfg.hidden_dim))
        cfg.num_layers = int(os.getenv("UAV_MPNN_LAYERS", cfg.num_layers))
        return cfg
