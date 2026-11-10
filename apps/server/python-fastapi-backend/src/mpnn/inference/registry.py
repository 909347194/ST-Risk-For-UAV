"""引擎装配与缓存。

``UAV_MPNN_ENGINE`` 三种取值：
- ``heuristic``：只用基线，不碰 torch（默认，开箱即用）
- ``mpnn``：强制加载 checkpoint，失败即 503（生产用，问题要暴露）
- ``auto``：有 checkpoint 且 torch 可用就用模型，否则回落基线（联调期用）
"""

from __future__ import annotations

from src.mpnn.config import MPNNConfig
from src.mpnn.inference.engine import AdaptabilityEngine, HeuristicUtilityEngine

_CACHE: dict[tuple[str, str | None], AdaptabilityEngine] = {}


def build_engine(config: MPNNConfig) -> AdaptabilityEngine:
    mode = (config.engine or "heuristic").lower()

    if mode == "heuristic":
        return HeuristicUtilityEngine(config)

    if mode == "mpnn":
        from src.mpnn.inference.mpnn_engine import MPNNEngine

        engine = MPNNEngine(config)
        engine.load()  # 失败抛 MPNNModelUnavailableError → 503
        return engine

    if mode == "auto":
        if config.model_path:
            try:
                from src.mpnn.inference.mpnn_engine import MPNNEngine

                engine = MPNNEngine(config)
                engine.load()
                return engine
            except Exception:
                import logging

                logging.getLogger(__name__).warning(
                    "MPNN 引擎加载失败，回落 heuristic 基线", exc_info=True
                )
        return HeuristicUtilityEngine(config)

    raise ValueError(f"未知 UAV_MPNN_ENGINE={config.engine!r}，可选 heuristic|mpnn|auto")


def get_engine(config: MPNNConfig | None = None) -> AdaptabilityEngine:
    """进程内复用引擎实例（避免每次请求重新 torch.load）。"""
    cfg = config or MPNNConfig.from_env()
    key = (cfg.engine.lower(), cfg.model_path)
    if key not in _CACHE:
        _CACHE[key] = build_engine(cfg)
    return _CACHE[key]


def reset_cache() -> None:
    """测试 / 热更新用。"""
    _CACHE.clear()
