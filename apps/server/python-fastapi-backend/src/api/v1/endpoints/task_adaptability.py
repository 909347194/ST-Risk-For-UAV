"""② 任务适配评估 API"""

from fastapi import APIRouter, HTTPException

from src.api.v1.endpoints._persist import result_repo
from src.domain.exceptions import InsufficientResourceError
from src.schemas.task_adaptability import (
    AdaptabilityRequest,
    AdaptabilityResponse,
    BatchAdaptabilityRequest,
    BatchAdaptabilityResponse,
)
from src.services import task_adaptability as service
from src.services import uav_resource

router = APIRouter()


@router.post("/evaluate", response_model=AdaptabilityResponse)
async def evaluate_adaptability(req: AdaptabilityRequest) -> AdaptabilityResponse:
    """评估单架 UAV 对任务的适配度

    内联 `uav` 优先于 `uav_id` 查库：Node 侧的机型数据在自己的库里，
    不保证本服务已存该机（默认内存后端更是必然查不到）。
    """
    if req.uav is not None:
        if req.uav_id and req.uav_id != req.uav.id:
            raise HTTPException(
                status_code=400,
                detail=f"uav_id={req.uav_id} 与 uav.id={req.uav.id} 不一致",
            )
        uav = req.uav
    else:
        try:
            uav = await uav_resource.get_uav(req.uav_id)  # type: ignore[arg-type]
        except InsufficientResourceError as e:
            raise HTTPException(status_code=404, detail=str(e))

    result = service.evaluate(uav, req.task, req.min_battery_reserve)

    repo = result_repo("adaptability")
    if repo is not None:
        await repo.save_many([result])

    return AdaptabilityResponse(result=result)


@router.post("/batch", response_model=BatchAdaptabilityResponse)
async def batch_evaluate(req: BatchAdaptabilityRequest) -> BatchAdaptabilityResponse:
    """批量评估多架 UAV 对同一任务的适配度"""
    results = service.evaluate_all(req.uavs, req.task, req.min_battery_reserve)

    repo = result_repo("adaptability")
    if repo is not None:
        await repo.save_many(results)

    best = results[0].uav_id if results and results[0].capable else None
    return BatchAdaptabilityResponse(results=results, best_uav_id=best)
