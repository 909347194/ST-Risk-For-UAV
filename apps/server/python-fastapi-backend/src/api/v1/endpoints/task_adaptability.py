"""② 任务适配评估 API。

两种引擎共用同一入口：
- ``mpnn``（默认）：成本感知 MPNN 适配性评估（含硬约束筛选）；
- ``rule``：原有规则法，保留下来作为论文对照与降级方案。
"""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, HTTPException

from src.domain.exceptions import InsufficientResourceError
from src.domain.models import UAV, AdaptabilityResult, Task
from src.mpnn import MPNNError, MPNNPipeline
from src.mpnn.compat import get_task_registry
from src.mpnn.config import ADAPTABLE_THRESHOLD, MPNNConfig
from src.mpnn.feasibility.mask import (
    REASON_ENERGY_INSUFFICIENT,
    REASON_PAYLOAD_EXCEEDED,
    REASON_RANGE_EXCEEDED,
    REASON_STATUS_UNAVAILABLE,
    REASON_TIME_LIMIT_EXCEEDED,
)
from src.mpnn.inference.registry import get_engine
from src.schemas.task_adaptability import (
    AdaptabilityRequest,
    AdaptabilityResponse,
    BatchAdaptabilityRequest,
    BatchAdaptabilityResponse,
)
from src.services import task_adaptability as service
from src.services import uav_resource
from src.utils.config import get_settings

router = APIRouter()

# 原因码 → 人话（Node 侧可直接展示给用户）
_REASON_TEXT = {
    REASON_STATUS_UNAVAILABLE: "状态不可用（维修中或离线）",
    REASON_PAYLOAD_EXCEEDED: "载荷不足",
    REASON_ENERGY_INSUFFICIENT: "电量不足以完成往返",
    REASON_TIME_LIMIT_EXCEEDED: "超出任务时限",
    REASON_RANGE_EXCEEDED: "超出单次航程",
}


def _resolve_uav(req: AdaptabilityRequest) -> UAV:
    if req.uav is not None:
        return req.uav
    try:
        return uav_resource.get_uav(req.uav_id)
    except InsufficientResourceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _resolve_task(req: AdaptabilityRequest) -> Task:
    if req.task is not None:
        get_task_registry().remember([req.task])
        return req.task
    if req.task_id:
        task = get_task_registry().get(req.task_id)
        if task is not None:
            return task
    raise HTTPException(
        status_code=422,
        detail={
            "code": "TASK_PAYLOAD_REQUIRED",
            "message": (
                "适配性评估需要任务完整特征，单凭 taskId 无法计算。"
                "请在请求体传 task 对象，或先调用 /tasks/allocate 让服务记住该任务。"
            ),
            "retryable": False,
        },
    )


def _evaluate_with_mpnn(
    uav: UAV, task: Task, min_battery_reserve: float
) -> AdaptabilityResponse:
    config = replace(MPNNConfig.from_env(), min_battery_reserve=min_battery_reserve)
    try:
        pipeline = MPNNPipeline(config=config, engine=get_engine(config))
        graph, prediction = pipeline.score([uav], [task])
    except MPNNError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": str(exc), "retryable": exc.retryable},
        ) from exc

    codes = graph.infeasible_reasons.get((0, 0), ())
    reasons = [_REASON_TEXT.get(code, code) for code in codes]
    feasible = bool(graph.feasible[0, 0])
    score = float(prediction.adaptability[0, 0])

    return AdaptabilityResponse(
        uav_id=uav.id,
        task_id=task.id,
        adaptable=feasible and score >= ADAPTABLE_THRESHOLD,
        score=round(max(0.0, min(1.0, score)), 6),
        reasons=reasons,
        engine=prediction.engine,
        feasible=feasible,
        success_prob=round(float(prediction.success_prob[0, 0]), 6),
        utility=round(float(prediction.utility[0, 0]), 6),
        result=AdaptabilityResult(
            uav_id=uav.id,
            task_id=task.id,
            capable=feasible,
            payload_ok=REASON_PAYLOAD_EXCEEDED not in codes,
            battery_ok=REASON_ENERGY_INSUFFICIENT not in codes,
            range_ok=REASON_RANGE_EXCEEDED not in codes,
            time_ok=REASON_TIME_LIMIT_EXCEEDED not in codes,
            score=round(max(0.0, min(1.0, score)), 6),
            reasons=reasons,
        ),
    )


@router.post("/evaluate", response_model=AdaptabilityResponse)
async def evaluate_adaptability(req: AdaptabilityRequest) -> AdaptabilityResponse:
    """评估单架 UAV 对任务的适配度。

    兼容 Node 现状：只传 ``uavId`` + ``taskId`` 即可（任务需已登记）。
    """
    uav = _resolve_uav(req)
    task = _resolve_task(req)

    engine = (req.engine or get_settings().adaptability_engine or "mpnn").lower()
    if engine == "rule":
        result = service.evaluate(uav, task, req.min_battery_reserve)
        return AdaptabilityResponse(
            uav_id=result.uav_id,
            task_id=result.task_id,
            adaptable=result.capable,
            score=result.score,
            reasons=result.reasons,
            engine="rule",
            feasible=result.capable,
            result=result,
        )

    return _evaluate_with_mpnn(uav, task, req.min_battery_reserve)


@router.post("/batch", response_model=BatchAdaptabilityResponse)
async def batch_evaluate(req: BatchAdaptabilityRequest) -> BatchAdaptabilityResponse:
    """批量评估多架 UAV 对同一任务的适配度（暂沿用规则法，便于横向对照）。"""
    results = service.evaluate_all(req.uavs, req.task, req.min_battery_reserve)
    best = results[0].uav_id if results and results[0].capable else None
    return BatchAdaptabilityResponse(results=results, best_uav_id=best)
