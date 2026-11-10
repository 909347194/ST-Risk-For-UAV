"""MPNN 子系统的数据契约（纯数据，零业务逻辑）。

这里的结构是"特征层 → 图 → 预测"三段之间的唯一交界，
外部（API / 训练 / 离线评测）一律通过这些类型传递数据。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

# ── 可选属性扩展 ──────────────────────────────────────
# 领域模型 UAV / Task 只带最小字段（Node 契约只有那些）。研究需要的传感器、
# 通信、可靠性等特征通过这两个扩展结构注入，缺省用中性值，不阻塞主链路。

@dataclass(slots=True)
class UavAttributes:
    """UAV 扩展属性。缺省值 = 中性（不偏向任何一侧）。"""

    sensor_resolution_mp: float = 12.0
    comm_range_m: float = 5_000.0
    reliability: float = 0.95
    energy_per_meter_wh: float | None = None  # 覆盖全局默认值


@dataclass(slots=True)
class TaskAttributes:
    """任务扩展属性。"""

    precision_requirement_m: float = 0.5
    area_m2: float = 10_000.0
    value: float | None = None  # 任务价值 V_j，缺省按优先级推导


# ── 成本（边级） ──────────────────────────────────────

@dataclass(slots=True)
class EdgeCosts:
    """无人机 i × 任务 j 的物理成本矩阵，形状均为 (n, m)。"""

    distance_m: np.ndarray
    energy_wh: np.ndarray
    duration_s: np.ndarray
    risk: np.ndarray
    capability_gap: np.ndarray

    def __post_init__(self) -> None:
        shapes = {
            "distance_m": self.distance_m.shape,
            "energy_wh": self.energy_wh.shape,
            "duration_s": self.duration_s.shape,
            "risk": self.risk.shape,
            "capability_gap": self.capability_gap.shape,
        }
        if len(set(shapes.values())) != 1:
            raise ValueError(f"EdgeCosts 各矩阵形状必须一致，实际: {shapes}")

    @property
    def shape(self) -> tuple[int, int]:
        return self.distance_m.shape  # type: ignore[return-value]

    def as_stack(self) -> np.ndarray:
        """按 COST_VECTOR_NAMES 顺序堆叠为 (n, m, 4)，供门控与损失使用。"""
        return np.stack(
            [self.energy_wh, self.duration_s, self.risk, self.capability_gap],
            axis=-1,
        )


# ── 图样本 ────────────────────────────────────────────

@dataclass(slots=True)
class GraphSample:
    """一张无人机—任务二部图（单次决策的全部输入）。"""

    uav_ids: list[str]
    task_ids: list[str]
    uav_x: np.ndarray          # (n, D_U) 节点特征
    task_x: np.ndarray         # (m, D_T) 节点特征
    edge_x: np.ndarray         # (n, m, D_E) 边特征
    feasible: np.ndarray       # (n, m) bool 硬约束掩码
    costs: EdgeCosts
    task_values: np.ndarray    # (m,) 任务价值 V_j
    feature_schema: str = ""   # schema 版本，用于 checkpoint 校验
    infeasible_reasons: Mapping[tuple[int, int], tuple[str, ...]] = field(
        default_factory=dict
    )
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def num_uavs(self) -> int:
        return len(self.uav_ids)

    @property
    def num_tasks(self) -> int:
        return len(self.task_ids)


# ── 预测结果 ──────────────────────────────────────────

@dataclass(slots=True)
class AdaptationPrediction:
    """模型输出：多任务头 + 综合效益。

    ``success_prob`` 是"能不能完成"，``cost`` 是"要付多大代价"，
    ``utility`` 是扣成本后的净效益（可为负）。三者语义不得混用。
    """

    success_prob: np.ndarray   # (n, m) ∈ [0,1]
    energy_wh: np.ndarray      # (n, m) 预测能耗
    duration_s: np.ndarray     # (n, m) 预测耗时
    risk: np.ndarray           # (n, m) ∈ [0,1]
    utility: np.ndarray        # (n, m) 净效益，可为负
    adaptability: np.ndarray   # (n, m) ∈ [0,1] 归一化适配度（对外分数）
    engine: str = "heuristic"
    feature_schema: str = ""

    def __post_init__(self) -> None:
        n, m = self.utility.shape  # type: ignore[misc]
        for name, arr in (
            ("success_prob", self.success_prob),
            ("energy_wh", self.energy_wh),
            ("duration_s", self.duration_s),
            ("risk", self.risk),
            ("adaptability", self.adaptability),
        ):
            if arr.shape != (n, m):
                raise ValueError(f"{name} 形状应为 {(n, m)}，实际 {arr.shape}")


# ── 分配结果 ──────────────────────────────────────────

@dataclass(slots=True)
class Assignment:
    """一条"无人机 ↔ 任务"分配。cost 与 utility 同时保留，便于审计。"""

    uav_index: int
    task_index: int
    uav_id: str
    task_id: str
    utility: float
    cost: float


@dataclass(slots=True)
class AssignmentPlan:
    assignments: list[Assignment]
    unassigned_task_ids: list[str]
    engine: str
    solver: str
    meta: dict[str, Any] = field(default_factory=dict)
