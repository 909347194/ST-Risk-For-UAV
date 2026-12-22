"""二部图构建：领域对象 → ``GraphSample``。

顺序固定为 **成本 → 硬约束 → 特征 → 图**，不可颠倒：
边特征里含"能耗/可用电量"这类比值，必须先有成本矩阵才能算。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from src.domain.models import UAV, Task
from src.mpnn.config import MPNNConfig
from src.mpnn.errors import MPNNRequestError
from src.mpnn.feasibility.mask import FeasibilityMasker
from src.mpnn.features.encoder import FeatureEncoder
from src.mpnn.features.schema import FEATURE_SCHEMA_VERSION, feature_schema_hash
from src.mpnn.graph.costs import CostModel, PhysicalCostModel
from src.mpnn.types import GraphSample, TaskAttributes, UavAttributes


class BipartiteGraphBuilder:
    """把一次决策涉及的全部 UAV / Task 组装成一张二部图。

    骨架阶段的边是**全连接候选集**（每架 UAV × 每项任务都建边），
    可行性由掩码表达。任务规模上千时应改为 kNN / 距离阈值剪枝，
    否则 n×m 会先撑爆显存——这是 scale 阶段的明确 TODO。
    """

    def __init__(
        self,
        config: MPNNConfig,
        uav_attributes: Mapping[str, UavAttributes] | None = None,
        task_attributes: Mapping[str, TaskAttributes] | None = None,
        cost_model: CostModel | None = None,
    ) -> None:
        self.config = config
        self.encoder = FeatureEncoder(config, uav_attributes, task_attributes)
        self.cost_model = cost_model or PhysicalCostModel(config, self.encoder)
        self.masker = FeasibilityMasker(config)

    def build(
        self,
        uavs: Sequence[UAV],
        tasks: Sequence[Task],
        *,
        risk_override: np.ndarray | None = None,
    ) -> GraphSample:
        n, m = len(uavs), len(tasks)
        if n == 0 or m == 0:
            raise MPNNRequestError("构图需要至少 1 架 UAV 与 1 项任务")
        if n > self.config.max_uavs or m > self.config.max_tasks:
            raise MPNNRequestError(
                f"规模超限: uavs={n} (max {self.config.max_uavs}), "
                f"tasks={m} (max {self.config.max_tasks})"
            )

        costs = self.cost_model.estimate(uavs, tasks, risk_override=risk_override)
        feasible, reasons = self.masker.evaluate(uavs, tasks, costs)

        # Distances already encode relative geometry. Remove dependence
        # on the arbitrary origin of local metric coordinates.
        ux = self.encoder.encode_uavs(uavs)
        tx = self.encoder.encode_tasks(tasks)
        ux[:, 10:12] = 0
        tx[:, 6:9] = 0
        return GraphSample(
            uav_ids=[u.id for u in uavs],
            task_ids=[t.id for t in tasks],
            uav_x=ux,
            task_x=tx,
            edge_x=self.encoder.encode_edges(uavs, tasks, costs),
            feasible=feasible,
            costs=costs,
            task_values=self.encoder.task_values(tasks),
            feature_schema=FEATURE_SCHEMA_VERSION,
            infeasible_reasons=reasons,
            meta={
                "cost_model": getattr(self.cost_model, "name", "unknown"),
                "feature_schema_hash": feature_schema_hash(),
                "feasible_pairs": int(feasible.sum()),
                "total_pairs": n * m,
            },
        )
