"""特征编码：领域对象 → 定长数值向量。

本层是纯函数式的（不做 in-place 修改、不依赖 torch），
因此可以在 API 进程、训练进程、离线评测里复用同一份实现。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from src.domain.capabilities import sensor_margin
from src.domain.enums import TaskPriority, UAVStatus
from src.domain.models import UAV, Task
from src.mpnn.config import MPNNConfig
from src.mpnn.errors import MPNNRequestError
from src.mpnn.features.schema import (
    EDGE_FEATURE_DIM,
    TASK_FEATURE_DIM,
    UAV_FEATURE_DIM,
)
from src.mpnn.types import EdgeCosts, TaskAttributes, UavAttributes

# 任务优先级 → [0,1]，顺序与 TaskPriority 语义一致
_PRIORITY_ORD: dict[str, float] = {
    TaskPriority.LOW.value: 0.0,
    TaskPriority.MEDIUM.value: 1 / 3,
    TaskPriority.HIGH.value: 2 / 3,
    TaskPriority.URGENT.value: 1.0,
}

# 优先级 → 默认任务价值 V_j（可用 TaskAttributes.value 覆盖）
_PRIORITY_VALUE: dict[str, float] = {
    TaskPriority.LOW.value: 0.4,
    TaskPriority.MEDIUM.value: 0.6,
    TaskPriority.HIGH.value: 0.85,
    TaskPriority.URGENT.value: 1.0,
}

# 不可接受新任务的无人机状态
_UNAVAILABLE_STATUS = {
    UAVStatus.MAINTENANCE.value,
    UAVStatus.OFFLINE.value,
}


def _clip01(x: float) -> float:
    return float(min(1.0, max(0.0, x)))


def _as_float(x: object, default: float = 0.0) -> float:
    try:
        v = float(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if not np.isfinite(v):
        return default
    return v


class FeatureEncoder:
    """把 UAV / Task 编码为节点特征，把成本矩阵编码为边特征。"""

    def __init__(
        self,
        config: MPNNConfig,
        uav_attributes: Mapping[str, UavAttributes] | None = None,
        task_attributes: Mapping[str, TaskAttributes] | None = None,
    ) -> None:
        self.config = config
        self.refs = config.refs
        self.uav_attributes = dict(uav_attributes or {})
        self.task_attributes = dict(task_attributes or {})

    # ── 节点特征 ──────────────────────────────────────

    def encode_uavs(self, uavs: Sequence[UAV]) -> np.ndarray:
        if not uavs:
            return np.zeros((0, UAV_FEATURE_DIM), dtype=np.float32)
        out = np.zeros((len(uavs), UAV_FEATURE_DIM), dtype=np.float32)
        for i, uav in enumerate(uavs):
            out[i] = self._encode_uav(uav)
        return out

    def effective_energy_per_meter(self, uav: UAV) -> float:
        """每米能耗 (Wh/m)：UAV 扩展属性优先，否则用全局默认值。"""
        attrs = self.uav_attributes.get(uav.id)
        if attrs is not None and attrs.energy_per_meter_wh:
            return max(float(attrs.energy_per_meter_wh), 1e-6)
        return max(float(self.config.energy_per_meter_wh), 1e-6)

    def _encode_uav(self, uav: UAV) -> np.ndarray:
        refs = self.refs
        attrs = self.uav_attributes.get(uav.id, UavAttributes())
        epm = attrs.energy_per_meter_wh
        if epm is None or epm <= 0:
            epm = self.config.energy_per_meter_wh
        epm = max(epm, 1e-6)

        endurance_m = _as_float(uav.battery) / epm
        status = uav.status.value if hasattr(uav.status, "value") else str(uav.status)

        return np.asarray(
            [
                _as_float(uav.speed) / refs.speed_mps,
                _as_float(uav.max_payload) / refs.payload_kg,
                _as_float(uav.battery) / refs.battery_wh,
                endurance_m / refs.distance_m,
                # 每米能耗越小越好，取倒数并用默认值归一，避免量纲漂移
                self.config.energy_per_meter_wh / epm,
                1.0 if status == UAVStatus.IDLE.value else 0.0,
                0.0 if status in _UNAVAILABLE_STATUS else 1.0,
                _clip01(attrs.sensor_resolution_mp / 48.0),
                _clip01(attrs.comm_range_m / 10_000.0),
                _clip01(attrs.reliability),
                _as_float(uav.position.x) / refs.position_scale,
                _as_float(uav.position.y) / refs.position_scale,
                *uav.sensors.vector(),
            ],
            dtype=np.float32,
        )

    def encode_tasks(self, tasks: Sequence[Task]) -> np.ndarray:
        if not tasks:
            return np.zeros((0, TASK_FEATURE_DIM), dtype=np.float32)
        out = np.zeros((len(tasks), TASK_FEATURE_DIM), dtype=np.float32)
        for i, task in enumerate(tasks):
            out[i] = self._encode_task(task)
        return out

    def _encode_task(self, task: Task) -> np.ndarray:
        refs = self.refs
        attrs = self.task_attributes.get(task.id, TaskAttributes())
        priority = task.priority.value if hasattr(task.priority, "value") else str(task.priority)
        time_limit = task.time_limit

        return np.asarray(
            [
                _as_float(task.payload_weight) / refs.payload_kg,
                _as_float(time_limit) / refs.duration_s if time_limit else 0.0,
                1.0 if time_limit else 0.0,
                _PRIORITY_ORD.get(priority, 1 / 3),
                # 精度要求越小越严 → 取倒数后归一（0.1m 视为最严）
                _clip01(0.1 / max(_as_float(attrs.precision_requirement_m, 0.5), 0.1)),
                _clip01(_as_float(attrs.area_m2, 10_000.0) / 100_000.0),
                _as_float(task.position.x) / refs.position_scale,
                _as_float(task.position.y) / refs.position_scale,
                _as_float(task.position.z) / refs.position_scale,
                *task.required_sensors.vector(),
            ],
            dtype=np.float32,
        )

    def encode_edges(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        costs: EdgeCosts,
    ) -> np.ndarray:
        """边特征 = 归一化成本 + 能力差距 + 余量比 + 时间余量。"""
        if not uavs or not tasks:
            return np.zeros((len(uavs), len(tasks), EDGE_FEATURE_DIM), dtype=np.float32)

        refs = self.refs
        n, m = len(uavs), len(tasks)

        battery = np.asarray([_as_float(u.battery) for u in uavs], dtype=np.float32)
        reserve = self.config.min_battery_reserve
        usable = np.maximum(battery * (1.0 - reserve), 1e-6).reshape(n, 1)

        out = np.zeros((n, m, EDGE_FEATURE_DIM), dtype=np.float32)
        out[:, :, 0] = costs.distance_m / refs.distance_m
        out[:, :, 1] = costs.energy_wh / refs.energy_wh
        out[:, :, 2] = costs.duration_s / refs.duration_s
        out[:, :, 3] = np.clip(costs.risk, 0.0, 1.0)
        out[:, :, 4] = np.clip(costs.capability_gap, 0.0, 1.0)
        out[:, :, 5] = np.clip(costs.energy_wh / usable, 0.0, 5.0)

        limit = np.asarray(
            [_as_float(t.time_limit, 0.0) for t in tasks], dtype=np.float32
        ).reshape(1, m)
        with np.errstate(divide="ignore", invalid="ignore"):
            slack = np.where(limit > 0, (limit - costs.duration_s) / limit, 1.0)
        capacity = np.asarray([u.max_payload for u in uavs])[:, None]
        demand = np.asarray([t.payload_weight for t in tasks])[None, :]
        out[:, :, 6] = np.clip(demand / np.maximum(capacity, 1e-6), 0, 2)
        out[:, :, 7] = np.clip(slack, -1.0, 1.0)

        for i, uav in enumerate(uavs):
            for j, task in enumerate(tasks):
                out[i, j, 8] = sensor_margin(uav, task)
                out[i, j, 9] = float(not task.allowed_models or uav.airframe_model in task.allowed_models)
        if not np.all(np.isfinite(out)):
            raise MPNNRequestError("特征包含 NaN/Inf，请检查输入坐标、速度与载荷是否合法")
        return out

    # ── 任务价值 ──────────────────────────────────────

    def task_values(self, tasks: Sequence[Task]) -> np.ndarray:
        """V_j：缺省由优先级推导，可用 TaskAttributes.value 覆盖。"""
        values = np.zeros(len(tasks), dtype=np.float32)
        for i, task in enumerate(tasks):
            attrs = self.task_attributes.get(task.id)
            if attrs is not None and attrs.value is not None:
                values[i] = float(attrs.value)
                continue
            priority = (
                task.priority.value if hasattr(task.priority, "value") else str(task.priority)
            )
            values[i] = _PRIORITY_VALUE.get(priority, 0.6)
        return values
