"""仿真场景生成与标签构造（不依赖 torch）。

研究上最大的卡点是"适配性没有天然标签"。这里的定位是：
- 场景：随机异构 UAV / 任务，覆盖不同规模、载荷、时限；
- 标签：由物理模型给出的**可复现**目标值（能耗、耗时、风险、是否可行），
  可叠加噪声模拟观测误差；专家评分 / 历史数据通过 ``LabelSource`` 替换。

⚠️ 仿真样本高度同源，随机切分不能证明泛化能力。
   跨场景测试必须改变分布（规模、载荷区间、天气/风险水平），见 ``sample(profile=...)``。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

import numpy as np

from src.domain.enums import TaskPriority, UAVStatus
from src.domain.models import UAV, Position, Task
from src.mpnn.config import MPNNConfig
from src.mpnn.types import GraphSample


@dataclass(slots=True)
class Scenario:
    """一次随机场景。"""

    uavs: list[UAV]
    tasks: list[Task]
    profile: str = "default"


class ScenarioGenerator:
    """按 profile 生成分布不同的场景，便于做跨场景泛化测试。"""

    PROFILES: ClassVar[dict[str, dict[str, object]]] = {
        "default": {"uavs": (3, 8), "tasks": (3, 10), "area": 2_000.0, "payload": (0.5, 3.0)},
        "large": {"uavs": (10, 30), "tasks": (15, 40), "area": 8_000.0, "payload": (0.5, 4.0)},
        "scarce_battery": {"uavs": (3, 8), "tasks": (5, 12), "area": 6_000.0, "payload": (0.5, 3.0)},
        "dense": {"uavs": (4, 10), "tasks": (10, 25), "area": 800.0, "payload": (0.2, 2.0)},
    }

    def __init__(self, seed: int = 0) -> None:
        self.rng = np.random.default_rng(seed)

    def sample(self, profile: str = "default") -> Scenario:
        cfg = self.PROFILES.get(profile, self.PROFILES["default"])
        n = int(self.rng.integers(*cfg["uavs"]))
        m = int(self.rng.integers(*cfg["tasks"]))
        area = float(cfg["area"])

        low_battery_factor = 0.35 if profile == "scarce_battery" else 1.0
        uavs = [
            UAV(
                id=f"uav-{i + 1}",
                position=Position(
                    x=float(self.rng.uniform(0, area)),
                    y=float(self.rng.uniform(0, area)),
                ),
                speed=float(self.rng.uniform(8, 22)),
                max_payload=round(float(self.rng.uniform(*cfg["payload"])), 2),
                battery=float(self.rng.uniform(150, 500) * low_battery_factor),
                status=UAVStatus.IDLE,
            )
            for i in range(n)
        ]

        tasks = [
            Task(
                id=f"task-{j + 1}",
                position=Position(
                    x=float(self.rng.uniform(0, area)),
                    y=float(self.rng.uniform(0, area)),
                ),
                priority=TaskPriority(self.rng.choice([p.value for p in TaskPriority])),
                payload_weight=round(float(self.rng.uniform(0.2, 2.5)), 2),
                time_limit=float(self.rng.uniform(120, 1800))
                if self.rng.random() > 0.4
                else None,
            )
            for j in range(m)
        ]
        return Scenario(uavs=uavs, tasks=tasks, profile=profile)

    def batch(self, size: int, profile: str = "default") -> list[Scenario]:
        return [self.sample(profile) for _ in range(size)]


@dataclass(slots=True)
class SampleTargets:
    """监督信号。全部为 (n, m) 数组，量纲与模型头保持一致（归一化）。"""

    success: np.ndarray
    energy_norm: np.ndarray
    duration_norm: np.ndarray
    risk: np.ndarray
    mask: np.ndarray


class PhysicalLabeler:
    """用物理成本 + 可行性生成标签，可注入噪声模拟观测误差。

    真正的科研阶段应替换为「仿真执行结果」或「历史任务记录」；
    这里保证 pipeline 端到端可跑，且标签与成本模型自洽（不会出现标签与特征打架）。
    """

    def __init__(self, config: MPNNConfig, noise: float = 0.0, seed: int = 0) -> None:
        self.config = config
        self.noise = noise
        self.rng = np.random.default_rng(seed)

    def label(self, graph: GraphSample) -> SampleTargets:
        refs = self.config.refs
        c = graph.costs

        energy_norm = (c.energy_wh / refs.energy_wh).astype(np.float32)
        duration_norm = (c.duration_s / refs.duration_s).astype(np.float32)
        risk = np.clip(c.risk, 0.0, 1.0).astype(np.float32)

        # "成功"= 可行且资源有余量；余量越紧成功率越低（软标签）
        gap = np.clip(c.capability_gap, 0.0, 1.0)
        energy_ratio = graph.edge_x[:, :, 5].astype(np.float32)
        pressure = np.clip((energy_ratio - 0.6) / 0.4, 0.0, 1.0)
        success = np.clip(1.0 - 0.6 * gap - 0.4 * pressure, 0.0, 1.0) * graph.feasible

        if self.noise > 0:
            success = np.clip(success + self.rng.normal(0, self.noise, success.shape), 0.0, 1.0)
            energy_norm = np.maximum(
                energy_norm + self.rng.normal(0, self.noise, energy_norm.shape), 0.0
            )
            duration_norm = np.maximum(
                duration_norm + self.rng.normal(0, self.noise, duration_norm.shape), 0.0
            )
            risk = np.clip(risk + self.rng.normal(0, self.noise, risk.shape), 0.0, 1.0)

        return SampleTargets(
            success=success.astype(np.float32),
            energy_norm=energy_norm,
            duration_norm=duration_norm,
            risk=risk,
            mask=graph.feasible.astype(bool),
        )

    def label_batch(
        self, graphs: Sequence[GraphSample]
    ) -> list[SampleTargets]:
        return [self.label(g) for g in graphs]
