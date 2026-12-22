"""编排层：UAV/Task 列表 → 图 → 预测 → 约束分配 → 结果。

这是 MPNN 子系统对外的唯一入口，API / 训练评估 / 离线实验都走这里，
保证"线上跑的"和"论文里评的"是同一条链路。
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from src.domain.models import UAV, Task, TaskAllocation
from src.mpnn.assignment.hungarian import get_solver
from src.mpnn.config import CostWeights, MPNNConfig
from src.mpnn.graph.builder import BipartiteGraphBuilder
from src.mpnn.inference.engine import AdaptabilityEngine
from src.mpnn.inference.registry import get_engine
from src.mpnn.types import (
    AdaptationPrediction,
    Assignment,
    AssignmentPlan,
    GraphSample,
    TaskAttributes,
    UavAttributes,
)


@dataclass(slots=True)
class PipelineOptions:
    """单次请求级覆盖项（不污染全局配置）。"""

    solver: str = "hungarian"
    engine: str | None = None
    weights: CostWeights | None = None
    uav_attributes: dict[str, UavAttributes] = field(default_factory=dict)
    task_attributes: dict[str, TaskAttributes] = field(default_factory=dict)

    @classmethod
    def from_params(
        cls, params: dict[str, Any] | None, solver_hint: str | None = None
    ) -> PipelineOptions:
        params = dict(params or {})
        opts = cls(solver=params.pop("solver", solver_hint or "hungarian"))
        opts.engine = params.pop("engine", None)

        raw_weights = params.pop("weights", None)
        if isinstance(raw_weights, dict):
            base = CostWeights()
            opts.weights = CostWeights(
                energy=float(raw_weights.get("energy", base.energy)),
                time=float(raw_weights.get("time", base.time)),
                risk=float(raw_weights.get("risk", base.risk)),
                capability_gap=float(
                    raw_weights.get("capability_gap", base.capability_gap)
                ),
            )
        return opts


class MPNNPipeline:
    """成本感知 MPNN 的推理编排。"""

    def __init__(
        self,
        config: MPNNConfig | None = None,
        engine: AdaptabilityEngine | None = None,
        options: PipelineOptions | None = None,
    ) -> None:
        self.options = options or PipelineOptions()
        self.config = self._derive_config(config, self.options)
        self.builder = BipartiteGraphBuilder(
            self.config,
            uav_attributes=self.options.uav_attributes,
            task_attributes=self.options.task_attributes,
        )
        self.engine = engine or self._resolve_engine()

    # ── 对外能力 ──────────────────────────────────────

    def score(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        *,
        risk_override: np.ndarray | None = None,
    ) -> tuple[GraphSample, AdaptationPrediction]:
        graph = self.builder.build(uavs, tasks, risk_override=risk_override)
        prediction = self.engine.predict(graph)
        # The network may tighten resource limits, never relax physical limits.
        conservative = replace(
            graph.costs,
            energy_wh=np.maximum(graph.costs.energy_wh, prediction.energy_wh),
            duration_s=np.maximum(graph.costs.duration_s, prediction.duration_s),
        )
        allowed, reasons = self.builder.masker.evaluate(uavs, tasks, conservative)
        graph.feasible &= allowed
        graph.infeasible_reasons = {**graph.infeasible_reasons, **reasons}
        graph.meta["feasible_pairs"] = int(graph.feasible.sum())
        prediction.adaptability[~graph.feasible] = 0
        return graph, prediction

    def plan(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        *,
        risk_override: np.ndarray | None = None,
    ) -> AssignmentPlan:
        graph, prediction = self.score(uavs, tasks, risk_override=risk_override)
        return self.plan_from(graph, prediction)

    def plan_from(
        self, graph: GraphSample, prediction: AdaptationPrediction
    ) -> AssignmentPlan:
        """在已算好的图上求分配 —— 避免 API 层为拿矩阵+分配算两遍。"""
        solver = self._resolve_solver()
        pairs, solver_note = solver.solve(prediction.utility, graph.feasible)

        assignments: list[Assignment] = []
        assigned_tasks: set[int] = set()
        for i, j in pairs:
            assigned_tasks.add(j)
            assignments.append(
                Assignment(
                    uav_index=i,
                    task_index=j,
                    uav_id=graph.uav_ids[i],
                    task_id=graph.task_ids[j],
                    utility=float(prediction.utility[i, j]),
                    cost=self._pair_cost(graph, prediction, i, j),
                )
            )

        unassigned = [
            graph.task_ids[j] for j in range(graph.num_tasks) if j not in assigned_tasks
        ]

        return AssignmentPlan(
            assignments=assignments,
            unassigned_task_ids=unassigned,
            engine=prediction.engine,
            solver=solver_note,
            meta={
                "feature_schema": prediction.feature_schema,
                "cost_model": graph.meta.get("cost_model"),
                "feasible_pairs": int(graph.feasible.sum()),
                "total_pairs": graph.num_uavs * graph.num_tasks,
                "total_utility": round(float(sum(a.utility for a in assignments)), 6),
                "weights": {
                    "energy": self.config.weights.energy,
                    "time": self.config.weights.time,
                    "risk": self.config.weights.risk,
                    "capability_gap": self.config.weights.capability_gap,
                },
            },
        )

    # ── 内部 ──────────────────────────────────────────

    def _derive_config(
        self, config: MPNNConfig | None, options: PipelineOptions
    ) -> MPNNConfig:
        cfg = deepcopy(config) or MPNNConfig.from_env()
        if options.engine:
            cfg.engine = options.engine
        if options.weights:
            cfg.weights = options.weights
        return cfg

    def _resolve_engine(self) -> AdaptabilityEngine:
        return get_engine(self.config)

    def _resolve_solver(self):
        try:
            return get_solver(self.options.solver)
        except KeyError as exc:
            from src.mpnn.errors import MPNNRequestError

            raise MPNNRequestError(f"未知求解器: {self.options.solver}") from exc

    def _pair_cost(self, graph: GraphSample, prediction: AdaptationPrediction, i: int, j: int) -> float:
        """estimated_cost 对外语义 = 综合代价（非负），与 utility 分开汇报。"""
        refs = self.config.refs
        w = self.config.weights
        c = prediction
        value = (
            w.energy * float(c.energy_wh[i, j]) / refs.energy_wh
            + w.time * float(c.duration_s[i, j]) / refs.duration_s
            + w.risk * float(c.risk[i, j])
            + w.capability_gap * float(graph.costs.capability_gap[i, j])
        )
        return round(max(0.0, value), 6)


# ── 注册表适配（供 src/algorithms 调用） ────────────────

def allocate_with_mpnn(
    uavs: list[UAV],
    tasks: list[Task],
    *,
    algorithm: str = "mpnn_hungarian",
    params: dict[str, Any] | None = None,
    **_: Any,
) -> tuple[list[TaskAllocation], list[str]]:
    """``src.algorithms`` 注册表签名适配：返回 Node 契约要求的二元组。"""
    solver_hint = "greedy" if "greedy" in algorithm else "hungarian"
    options = PipelineOptions.from_params(params, solver_hint=solver_hint)
    plan = MPNNPipeline(options=options).plan(uavs, tasks)
    allocations = [
        TaskAllocation(
            uav_id=a.uav_id,
            task_id=a.task_id,
            estimated_cost=a.cost,
        )
        for a in plan.assignments
    ]
    return allocations, plan.unassigned_task_ids
