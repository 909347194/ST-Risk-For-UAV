"""特征 → 张量 → 模型 → 预测矩阵。"""

from __future__ import annotations

import numpy as np

from src.mpnn.config import MPNNConfig
from src.mpnn.errors import MPNNModelUnavailableError, MPNNSchemaMismatchError
from src.mpnn.features.schema import FEATURE_SCHEMA_VERSION, feature_schema_hash
from src.mpnn.types import AdaptationPrediction, GraphSample


class MPNNEngine:
    """加载 checkpoint 的成本感知 MPNN 引擎。

    默认 .npz 走 NumPy CPU 推理，只有加载 .pt 权重时导入 torch。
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

        if str(self.config.model_path).endswith(".npz"):
            from src.mpnn.inference.portable import PortableModel

            try:
                self._model = PortableModel(self.config.model_path)
            except (OSError, ValueError, KeyError) as exc:
                self.load_error = str(exc)
                raise MPNNModelUnavailableError(str(exc)) from exc
            self.available = True
            return

        try:
            import torch
        except ImportError as exc:  # pragma: no cover - 环境相关
            self.load_error = f"torch 未安装: {exc}"
            raise MPNNModelUnavailableError(self.load_error) from exc

        path = self.config.model_path
        try:
            bundle = torch.load(path, map_location=self.config.device, weights_only=True)
        except FileNotFoundError as exc:
            self.load_error = f"checkpoint 不存在: {path}"
            raise MPNNModelUnavailableError(self.load_error) from exc
        except Exception as exc:  # pragma: no cover - 反序列化异常
            self.load_error = f"checkpoint 加载失败: {exc}"
            raise MPNNModelUnavailableError(self.load_error) from exc

        expected = feature_schema_hash()
        actual = (bundle.get("meta") or {}).get("feature_schema_hash")
        if actual != expected:
            raise MPNNSchemaMismatchError(
                f"checkpoint 特征 schema ({actual}) 与当前代码 ({expected}) 不一致，"
                "请用新 schema 重训或回滚代码"
            )

        from src.mpnn.model.network import CostAwareMPNN

        model = CostAwareMPNN(**bundle["model_kwargs"])
        model.load_state_dict(bundle["state_dict"])
        model.to(self.config.device).eval()
        self._model = model
        self._torch = torch
        self.available = True
        self.load_error = None

    # ── 推理 ──────────────────────────────────────────

    def predict(self, graph: GraphSample) -> AdaptationPrediction:
        if not self.available or self._model is None:
            raise MPNNModelUnavailableError(self.load_error or "模型尚未加载")

        refs = self.config.refs
        torch = self._torch
        if torch is None:
            outputs = self._model(graph)
        else:
            with torch.no_grad():
                inputs = (graph.uav_x, graph.task_x, graph.edge_x, graph.edge_x[..., 1:5], graph.feasible)
                raw = self._model(*(torch.as_tensor(x, device=self.config.device) for x in inputs))
                outputs = {k: v.cpu().numpy() for k, v in raw.items()}

        success = np.where(graph.feasible, outputs["success_prob"], 0).astype(np.float32)
        energy = (outputs["energy_norm"] * refs.energy_wh).astype(np.float32)
        duration = (outputs["duration_norm"] * refs.duration_s).astype(np.float32)
        risk = outputs["risk"].astype(np.float32)

        utility, adaptability = self.compose_utility(graph, success, energy, duration, risk)

        adaptability[~graph.feasible] = 0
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
        adaptability = 1.0 / (1.0 + np.exp(np.clip(-2.0 * utility, -80, 80)))
        return utility.astype(np.float32), adaptability.astype(np.float32)
