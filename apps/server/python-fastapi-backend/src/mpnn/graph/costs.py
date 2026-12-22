"""成本模型：把"无人机 i 执行任务 j"折算成可计算的代价矩阵。

研究上这一步是**物理模型 / 路径规划 / 历史观测**的产物，不是神经网络凭空生成的。
因此这里定义 Protocol，生产实现可以替换成：

- ``PathAwareCostModel``：先调 ``/paths/plan`` 拿真实航迹，再累积距离、能耗、风险；
- ``ObservedCostModel``：用历史执行记录回归；
- ``PhysicalCostModel``：当前骨架自带的解析估算（同一套公式在训练与推理中保持）。

⚠️ 骨架实现是**基线**，只保证量纲正确、单调性合理，精度不构成研究结论。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

import numpy as np

from src.domain.capabilities import sensor_margin
from src.domain.models import UAV, Task
from src.mpnn.config import MPNNConfig
from src.mpnn.features.encoder import FeatureEncoder, _as_float
from src.mpnn.types import EdgeCosts


class CostModel(Protocol):
    """成本模型契约。返回的每个矩阵形状都必须是 (len(uavs), len(tasks))。"""

    name: str

    def estimate(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        *,
        risk_override: np.ndarray | None = None,
    ) -> EdgeCosts: ...


class PhysicalCostModel:
    """解析式基线成本模型。

    公式（均可被替换，不做任何"调参即结论"的假设）::

        d_ij  = ‖p_uav − p_task‖₂                       （round_trip 时 ×2）
        t_ij  = d_ij / v_i
        E_ij  = e_i · d_ij                              （e_i = 每米能耗 Wh/m）
        gap   = 0.6·载荷缺口 + 0.4·时限缺口
        r_ij  = clip(0.5·能耗占比 + 0.3·能力缺口 + 0.2·距离超阈, 0, 1)
    """

    name = "physical-baseline"

    def __init__(
        self,
        config: MPNNConfig,
        encoder: FeatureEncoder,
    ) -> None:
        self.config = config
        self.encoder = encoder

    def estimate(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        *,
        risk_override: np.ndarray | None = None,
    ) -> EdgeCosts:
        n, m = len(uavs), len(tasks)
        if n == 0 or m == 0:
            empty = np.zeros((n, m), dtype=np.float32)
            return EdgeCosts(empty, empty.copy(), empty.copy(), empty.copy(), empty.copy())

        uav_pos = np.asarray(
            [[_as_float(u.position.x), _as_float(u.position.y), _as_float(u.position.z)]
             for u in uavs],
            dtype=np.float64,
        ).reshape(n, 3)
        task_pos = np.asarray(
            [[_as_float(t.position.x), _as_float(t.position.y), _as_float(t.position.z)]
             for t in tasks],
            dtype=np.float64,
        ).reshape(m, 3)

        delta = uav_pos[:, None, :] - task_pos[None, :, :]
        distance = np.linalg.norm(delta, axis=-1)
        distance = distance * (2.0 if self.config.round_trip else 1.0)

        speed = np.asarray([max(_as_float(u.speed, 1.0), 1e-3) for u in uavs])[:, None]
        duration = distance / speed

        epm = np.asarray(
            [self.encoder.effective_energy_per_meter(u) for u in uavs]
        ).reshape(n, 1)
        energy = epm * distance

        gap = self._capability_gap(uavs, tasks, duration)
        risk = (
            self._risk_from_resources(uavs, energy)
            if risk_override is None
            else np.clip(np.asarray(risk_override, dtype=np.float64), 0.0, 1.0)
        )
        risk = np.clip(0.5 * risk + 0.3 * gap + 0.2 * self._distance_pressure(distance), 0.0, 1.0)

        return EdgeCosts(
            distance_m=distance.astype(np.float32),
            energy_wh=energy.astype(np.float32),
            duration_s=duration.astype(np.float32),
            risk=risk.astype(np.float32),
            capability_gap=gap.astype(np.float32),
        )

    # ── 内部构件 ──────────────────────────────────────

    def _capability_gap(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        duration: np.ndarray,
    ) -> np.ndarray:
        demand = np.asarray([_as_float(t.payload_weight) for t in tasks], dtype=np.float64)
        cap = np.asarray([_as_float(u.max_payload) for u in uavs], dtype=np.float64)
        with np.errstate(divide="ignore", invalid="ignore"):
            gap_payload = np.clip((demand[None, :] - cap[:, None]) / np.maximum(demand[None, :], 1e-6), 0.0, 1.0)
            limit = np.asarray(
                [_as_float(t.time_limit, 0.0) for t in tasks], dtype=np.float64
            )[None, :]
            gap_time = np.where(
                limit > 0,
                np.clip((duration - limit) / np.maximum(limit, 1e-6), 0.0, 1.0),
                0.0,
            )
        sensor_gap = np.asarray([
            [max(0.0, -sensor_margin(u, t)) for t in tasks] for u in uavs
        ])
        return np.maximum(sensor_gap, np.clip(0.6 * gap_payload + 0.4 * gap_time, 0.0, 1.0))

    def _risk_from_resources(self, uavs: Sequence[UAV], energy: np.ndarray) -> np.ndarray:
        battery = np.asarray([_as_float(u.battery, 1.0) for u in uavs], dtype=np.float64)
        usable = np.maximum(battery * (1.0 - self.config.min_battery_reserve), 1e-6)[:, None]
        return np.clip(energy / usable, 0.0, 1.0)

    def _distance_pressure(self, distance: np.ndarray) -> np.ndarray:
        # 超过参考距离一半后线性上升，满 1 表示接近航程极限
        return np.clip(distance / (self.config.refs.distance_m * 2.0), 0.0, 1.0)
