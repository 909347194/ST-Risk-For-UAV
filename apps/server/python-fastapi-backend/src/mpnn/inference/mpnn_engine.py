"""特征 → 张量 → 模型 → 预测矩阵。"""

from __future__ import annotations

import numpy as np

from src.mpnn.config import MPNNConfig
from src.mpnn.errors import MPNNModelUnavailableError, MPNNSchemaMismatchError
from src.mpnn.features.schema import FEATURE_SCHEMA_VERSION, feature_schema_hash
from src.mpnn.types import AdaptationPrediction, GraphSample


class MPNNEngine:
    """加载 checkpoint 的成本感知 MPNN 引擎。

    只在真正推理时才需要 torch —— 模块顶层不 import，
    这样服务在纯 CPU / 无 torch 环境仍可用基线引擎跑通。
    """

    name = "cost-aware-mpnn"

    def __init__(self, config: MPNNConfig) -> None:
        self.config = config
        self.available = False
        self._model = None
        self._torch = None
        self.load_error: str | None = None

    # ── 生命周期 ──────────────────────────────────────

    def load(self) -> None:
        if not self.config.model_path:
            self.load_error = "未配置 UAV_MPNN_MODEL_PATH"
            raise MPNNModelUnavailableError(self.load_error)

        try:
            import torch
        except ImportError as exc:  # pragma: no cover - 环境相关
            self.load_error = f"torch 未安装: {exc}"
            raise MPNNModelUnavailableError(self.load_error) from exc

        path = self.config.model_path
        try:
            bundle = torch.load(path, map_location=self.config.device, weights_only=False)
        except FileNotFoundError as exc:
            self.load_error = f"checkpoint 不存在: {path}"
            raise MPNNModelUnavailableError(self.load_error) from exc
        except Exception as exc:  # pragma: no cover - 反序列化异常
            self.load_error = f"checkpoint 加载失败: {exc}"
            raise MPNNModelUnavailableError(self.load_error) from exc

        expected = feature_schema_hash()
        actual = (bundle.get("meta") or {}).get("feature_schema_hash")
        if actual and actual != expected:
            raise MPNNSchemaMismatchError(
                f"checkpoint 特征 schema ({actual}) 与当前代码 ({expected}) 不一致，"
                "请用新 schema 重训或回滚代码"
            )

        from src.mpnn.model.network import CostAwareMPNN

        model = CostAwareMPNN(**bundle["model_kwargs"])
        model.load_state_dict(bundle["state_dict"])
        model.eval()
        self._model = model
        self._torch = torch
        self.available = True
        self.load_error = None

    # ── 推理 ──────────────────────────────────────────

    def predict(self, graph: GraphSample) -> AdaptationPrediction:
        if not self.available or self._model is None:
            raise MPNNModelUnavailableError(self.load_error or "模型尚未加载")

        torch = self._torch
        assert torch is not None

        refs = self.config.refs
        with torch.no_grad():
            outputs = self._model(
                uav_x=torch.as_tensor(graph.uav_x),
                task_x=torch.as_tensor(graph.task_x),
                edge_x=torch.as_tensor(graph.edge_x),
                cost_vec=torch.as_tensor(graph.costs.as_stack()),
            )

        # 头输出为归一化量纲，此处还原为物理量
        success = outputs["success_prob"].cpu().numpy().astype(np.float32)
        energy = (outputs["energy_norm"].cpu().numpy() * refs.energy_wh).astype(np.float32)
        duration = (outputs["duration_norm"].cpu().numpy() * refs.duration_s).astype(np.float32)
        risk = np.clip(outputs["risk"].cpu().numpy().astype(np.float32), 0.0, 1.0)

        utility, adaptability = self.compose_utility(graph, success, energy, duration, risk)

        return AdaptationPrediction(
            success_prob=success,
            energy_wh=energy,
            duration_s=duration,
            risk=risk,
            utility=utility,
            adaptability=adaptability,
            engine=self.name,
            feature_schema=f"{FEATURE_SCHEMA_VERSION}#{feature_schema_hash()}",
        )

    def compose_utility(
        self,
        graph: GraphSample,
        success: np.ndarray,
        energy: np.ndarray,
        duration: np.ndarray,
        risk: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """U_ij = V_j·p̂_ij − λE·Ê/E0 − λT·T̂/T0 − λR·R̂ − λG·gap。

        与基线引擎共用同一目标函数，保证"换模型不换评价口径"，
        否则消融实验会把目标函数差异误读成模型差异。
        """
        refs = self.config.refs
        w = self.config.weights
        gap = np.clip(graph.costs.capability_gap, 0.0, 1.0)

        utility = (
            graph.task_values[None, :] * success
            - w.energy * (energy / refs.energy_wh)
            - w.time * (duration / refs.duration_s)
            - w.risk * risk
            - w.capability_gap * gap
        )
        adaptability = 1.0 / (1.0 + np.exp(-2.0 * utility))
        return utility.astype(np.float32), adaptability.astype(np.float32)
