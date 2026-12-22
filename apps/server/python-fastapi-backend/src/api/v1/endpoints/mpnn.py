"""② MPNN 适配性评估 —— 显式的矩阵级接口。

与 ``/adaptability/evaluate`` 的分工：
- 单对问答（Node 现有调用）走 ``/adaptability/evaluate``；
- 需要整张图、做对比分析或前端热力图时走本模块的 ``/score-matrix``。
两者共用同一个 ``MPNNPipeline``，不存在两套算法。
"""

from __future__ import annotations

import importlib.util
from dataclasses import replace

from fastapi import APIRouter, HTTPException

from src.domain.capabilities import mismatches
from src.mpnn import MPNNError, MPNNPipeline, PipelineOptions
from src.mpnn.config import CostWeights, MPNNConfig
from src.mpnn.features.schema import describe as describe_schema
from src.mpnn.inference.registry import get_engine, reset_cache
from src.schemas.mpnn import (
    AssignedPair,
    CostWeightsSchema,
    ModelInfoResponse,
    PairScore,
    ScoreMatrixRequest,
    ScoreMatrixResponse,
)

router = APIRouter()

# 适配度达到该阈值才认为"适合"，低于阈值仍可行但性价比不足
ADAPTABLE_THRESHOLD = 0.5


def _http_error(exc: MPNNError) -> HTTPException:
    return HTTPException(
        status_code=exc.http_status,
        detail={"code": exc.code, "message": str(exc), "retryable": exc.retryable},
    )


def _build_pipeline(req: ScoreMatrixRequest) -> MPNNPipeline:
    config = MPNNConfig.from_env()
    if req.min_battery_reserve is not None:
        config = replace(config, min_battery_reserve=req.min_battery_reserve)
    options = PipelineOptions(solver=req.solver)
    if req.weights is not None:
        options.weights = CostWeights(
            energy=req.weights.energy,
            time=req.weights.time,
            risk=req.weights.risk,
            capability_gap=req.weights.capability_gap,
        )
    return MPNNPipeline(config=config, engine=get_engine(config), options=options)


@router.post("/score-matrix", response_model=ScoreMatrixResponse)
async def score_matrix(req: ScoreMatrixRequest) -> ScoreMatrixResponse:
    """返回 (n, m) 适配度 / 净效益 / 可行掩码，并附一份推荐分配。"""
    try:
        pipeline = _build_pipeline(req)
        graph, prediction = pipeline.score(req.uavs, req.tasks)
        plan = pipeline.plan_from(graph, prediction)
    except MPNNError as exc:
        raise _http_error(exc) from exc

    pairs: list[PairScore] | None = None
    if req.include_pairs:
        pairs = []
        for i, uav_id in enumerate(graph.uav_ids):
            for j, task_id in enumerate(graph.task_ids):
                feasible = bool(graph.feasible[i, j])
                score = float(prediction.adaptability[i, j])
                pairs.append(
                    PairScore(
                        uav_id=uav_id,
                        task_id=task_id,
                        adaptable=feasible and score >= ADAPTABLE_THRESHOLD,
                        score=round(score, 6),
                        utility=round(float(prediction.utility[i, j]), 6),
                        success_prob=round(float(prediction.success_prob[i, j]), 6),
                        feasible=feasible,
                        capability_ok=not mismatches(req.uavs[i], req.tasks[j]),
                        sensor_margin=round(float(graph.edge_x[i, j, 8]), 6),
                        energy_wh=round(float(prediction.energy_wh[i, j]), 3),
                        duration_s=round(float(prediction.duration_s[i, j]), 3),
                        risk=round(float(prediction.risk[i, j]), 6),
                        capability_gap=round(float(graph.costs.capability_gap[i, j]), 6),
                        reasons=list(graph.infeasible_reasons.get((i, j), ())),
                    )
                )

    return ScoreMatrixResponse(
        engine=prediction.engine,
        solver=plan.solver,
        feature_schema=prediction.feature_schema,
        uav_ids=graph.uav_ids,
        task_ids=graph.task_ids,
        adaptability=prediction.adaptability.round(6).tolist(),
        utility=prediction.utility.round(6).tolist(),
        feasible=graph.feasible.tolist(),
        assignments=[
            AssignedPair(
                uav_id=a.uav_id,
                task_id=a.task_id,
                utility=round(a.utility, 6),
                cost=a.cost,
            )
            for a in plan.assignments
        ],
        unassigned_tasks=plan.unassigned_task_ids,
        pairs=pairs,
        meta=plan.meta,
    )


@router.get("/model", response_model=ModelInfoResponse)
async def model_info() -> ModelInfoResponse:
    """模型 / 引擎自检：confirm 线上跑的是 heuristic 还是真模型。"""
    config = MPNNConfig.from_env()
    torch_available = importlib.util.find_spec("torch") is not None

    engine_name: str = "unknown"
    available = False
    load_error: str | None = None
    try:
        engine = get_engine(config)
        engine_name = getattr(engine, "name", type(engine).__name__)
        available = bool(getattr(engine, "available", True))
        load_error = getattr(engine, "load_error", None)
    except MPNNError as exc:
        engine_name = config.engine
        load_error = str(exc)

    return ModelInfoResponse(
        engine=engine_name,
        available=available,
        engine_mode=config.engine,
        model_path=config.model_path,
        torch_available=torch_available,
        load_error=load_error,
        weights=CostWeightsSchema(
            energy=config.weights.energy,
            time=config.weights.time,
            risk=config.weights.risk,
            capability_gap=config.weights.capability_gap,
        ),
        feature_schema=describe_schema(),
        config={
            "hidden_dim": config.hidden_dim,
            "num_layers": config.num_layers,
            "min_battery_reserve": config.min_battery_reserve,
            "energy_per_meter_wh": config.energy_per_meter_wh,
            "max_uavs": config.max_uavs,
            "max_tasks": config.max_tasks,
        },
    )


@router.post("/cache/reset")
async def reset_engine_cache() -> dict[str, str]:
    """热更新 checkpoint 后调用，丢弃进程内引擎缓存。"""
    reset_cache()
    return {"status": "reset"}
