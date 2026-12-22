"""② 任务适配评估 API。

两种引擎共用同一入口：
- ``mpnn``（默认）：成本感知 MPNN 适配性评估（含硬约束筛选）；
- ``rule``：原有规则法，保留下来作为论文对照与降级方案。
"""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, HTTPException

from src.api.v1.endpoints._persist import result_repo
from src.domain.capabilities import mismatches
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
    "MODEL_NOT_ALLOWED": "机型不在允许名单中",
    "SENSOR_INSUFFICIENT_RGB_MP": "可见光像素不足",
    "SENSOR_INSUFFICIENT_THERMAL_WIDTH_PX": "热成像分辨率不足",
    "SENSOR_INSUFFICIENT_LIDAR_POINTS_PER_S": "激光雷达采样率不足",
    "SENSOR_INSUFFICIENT_MULTISPECTRAL_BANDS": "多光谱波段不足",
    "SENSOR_INSUFFICIENT_RTK": "缺少 RTK",
    REASON_STATUS_UNAVAILABLE: "状态不可用（维修中或离线）",
    REASON_PAYLOAD_EXCEEDED: "载荷不足",
    REASON_ENERGY_INSUFFICIENT: "电量不足以完成往返",
    REASON_TIME_LIMIT_EXCEEDED: "超出任务时限",
    REASON_RANGE_EXCEEDED: "超出单次航程",
}


async def _resolve_uav(req: AdaptabilityRequest) -> UAV:
    if req.uav is not None:
        if req.uav_id and req.uav_id != req.uav.id:
            raise HTTPException(400, "uav_id 与 uav.id 不一致")
        return req.uav
    try:
        return await uav_resource.get_uav(req.uav_id)
    except InsufficientResourceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _resolve_task(req: AdaptabilityRequest) -> Task:
    if req.task is not None:
        if req.task_id and req.task_id != req.task.id:
            raise HTTPException(400, "task_id 与 task.id 不一致")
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


def _evaluate_fleet(
    uavs: list[UAV], task: Task, reserve: float, engine: str | None
) -> tuple[str, list[AdaptabilityResult]]:
    if (engine or get_settings().adaptability_engine).lower() == "rule":
        rows = service.evaluate_all(uavs, task, reserve)
        for row in rows:
            row.reasons = [_REASON_TEXT.get(code, code) for code in row.reasons]
        return "rule", rows
    config = replace(MPNNConfig.from_env(), min_battery_reserve=reserve)
    try:
        pipeline = MPNNPipeline(config=config, engine=get_engine(config))
        graph, prediction = pipeline.score(uavs, [task])
    except MPNNError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": str(exc), "retryable": exc.retryable},
        ) from exc

    results = []
    for i, uav in enumerate(uavs):
        codes = graph.infeasible_reasons.get((i, 0), ())
        results.append(AdaptabilityResult(
            uav_id=uav.id, task_id=task.id, capable=bool(graph.feasible[i, 0]),
            capability_ok=not mismatches(uav, task),
            payload_ok=REASON_PAYLOAD_EXCEEDED not in codes,
            battery_ok=REASON_ENERGY_INSUFFICIENT not in codes,
            range_ok=REASON_RANGE_EXCEEDED not in codes,
            time_ok=REASON_TIME_LIMIT_EXCEEDED not in codes,
            score=round(float(prediction.adaptability[i, 0]), 6),
            success_prob=round(float(prediction.success_prob[i, 0]), 6),
            utility=round(float(prediction.utility[i, 0]), 6),
            reasons=[_REASON_TEXT.get(code, code) for code in codes],
        ))
    results.sort(key=lambda r: (r.capable, r.utility), reverse=True)
    return prediction.engine, results


async def _save(results: list[AdaptabilityResult]) -> None:
    repo = result_repo("adaptability")
    if repo is not None:
        await repo.save_many(results)


@router.post("/evaluate", response_model=AdaptabilityResponse)
async def evaluate_adaptability(req: AdaptabilityRequest) -> AdaptabilityResponse:
    """单机评估，支持内联对象或已登记 ID。"""
    uav = await _resolve_uav(req)
    engine, results = _evaluate_fleet([uav], _resolve_task(req), req.min_battery_reserve, req.engine)
    await _save(results)
    result = results[0]
    return AdaptabilityResponse(
        uav_id=result.uav_id, task_id=result.task_id,
        adaptable=result.capable and (engine == "rule" or result.score >= ADAPTABLE_THRESHOLD),
        score=result.score, reasons=result.reasons, engine=engine,
        feasible=result.capable, success_prob=result.success_prob,
        utility=result.utility, result=result,
    )


@router.post("/batch", response_model=BatchAdaptabilityResponse)
async def batch_evaluate(req: BatchAdaptabilityRequest) -> BatchAdaptabilityResponse:
    """全机队对同一任务评分。MPNN 在一张图中同时评估所有候选机。"""
    engine, results = _evaluate_fleet(req.uavs, req.task, req.min_battery_reserve, req.engine)
    await _save(results)
    best = results[0].uav_id if results and results[0].capable else None
    return BatchAdaptabilityResponse(engine=engine, results=results, best_uav_id=best)
