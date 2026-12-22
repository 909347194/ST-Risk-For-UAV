"""硬约束筛选：先判"能不能做"，再谈"值不值得做"。

这一步不能交给神经网络——模型输出高分也只是"看起来像能做"，
能量不足、载荷不够、状态不可用必须在此被机械地排除。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from src.domain.capabilities import mismatches
from src.domain.enums import UAVStatus
from src.domain.models import UAV, Task
from src.mpnn.config import MPNNConfig
from src.mpnn.features.encoder import _as_float
from src.mpnn.types import EdgeCosts

_UNAVAILABLE_STATUS = {
    UAVStatus.MAINTENANCE.value,
    UAVStatus.OFFLINE.value,
}

# 不可行原因码（对外可读，Node 侧可用于解释 / 展示）
REASON_STATUS_UNAVAILABLE = "STATUS_UNAVAILABLE"
REASON_PAYLOAD_EXCEEDED = "PAYLOAD_EXCEEDED"
REASON_ENERGY_INSUFFICIENT = "ENERGY_INSUFFICIENT"
REASON_TIME_LIMIT_EXCEEDED = "TIME_LIMIT_EXCEEDED"
REASON_RANGE_EXCEEDED = "RANGE_EXCEEDED"


class FeasibilityMasker:
    """产出 (n, m) 布尔掩码 + 逐对原因，不修改任何输入。"""

    def __init__(self, config: MPNNConfig) -> None:
        self.config = config

    def evaluate(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        costs: EdgeCosts,
        *,
        max_range_m: float | None = None,
    ) -> tuple[np.ndarray, dict[tuple[int, int], tuple[str, ...]]]:
        n, m = len(uavs), len(tasks)
        mask = np.ones((n, m), dtype=bool)
        reasons: dict[tuple[int, int], tuple[str, ...]] = {}
        if n == 0 or m == 0:
            return mask, reasons

        reserve = self.config.min_battery_reserve
        range_limit = max_range_m if max_range_m is not None else self.config.refs.distance_m * 4

        for i, uav in enumerate(uavs):
            status = uav.status.value if hasattr(uav.status, "value") else str(uav.status)
            if status in _UNAVAILABLE_STATUS:
                mask[i, :] = False
                for j in range(m):
                    reasons[(i, j)] = (REASON_STATUS_UNAVAILABLE,)
                continue

            usable_energy = _as_float(uav.battery) * (1.0 - reserve)
            for j, task in enumerate(tasks):
                codes = mismatches(uav, task)

                if _as_float(uav.max_payload) + 1e-9 < _as_float(task.payload_weight):
                    codes.append(REASON_PAYLOAD_EXCEEDED)

                if costs.energy_wh[i, j] > usable_energy + 1e-9:
                    codes.append(REASON_ENERGY_INSUFFICIENT)

                if costs.distance_m[i, j] > range_limit + 1e-9:
                    codes.append(REASON_RANGE_EXCEEDED)

                if task.time_limit is not None and costs.duration_s[i, j] > float(task.time_limit) + 1e-9:
                    codes.append(REASON_TIME_LIMIT_EXCEEDED)

                if codes:
                    mask[i, j] = False
                    reasons[(i, j)] = tuple(codes)

        return mask, reasons
