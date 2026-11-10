"""④ 任务分配 API。

契约（Node ``AlgorithmClient.allocateTasks``）：
请求 ``{uavs, tasks, algorithm?, params?}`` → 响应
``{allocations[].{uav_id,task_id,estimated_cost}, unassigned_tasks, algorithm_used}``。

新增的 ``mpnn_hungarian`` / ``mpnn_greedy`` 与既有 ``hungarian`` / ``auction``
并存：前者是"成本感知适配性 + 约束优化"，后者是纯距离/拍卖基线，
正好构成论文需要的对照组。
"""

from fastapi import APIRouter, HTTPException

from src.domain.exceptions import AlgorithmNotFoundError
from src.mpnn import MPNNError
from src.mpnn.compat import get_task_registry
from src.schemas.task_allocation import AllocateRequest, AllocateResponse
from src.services import task_allocation as service

router = APIRouter()


@router.post("/allocate", response_model=AllocateResponse)
async def allocate_tasks(req: AllocateRequest) -> AllocateResponse:
    """提交任务分配请求（无解不是错误：返回 200 + 全量 unassigned_tasks）。"""
    # 顺手登记任务对象，供后续仅带 taskId 的适配评估复用（见 mpnn/compat.py）
    get_task_registry().remember(req.tasks)

    try:
        allocations, unassigned = service.allocate(
            uavs=req.uavs,
            tasks=req.tasks,
            algorithm=req.algorithm,
            params=req.params,
        )
    except AlgorithmNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except MPNNError as e:
        raise HTTPException(
            status_code=e.http_status,
            detail={"code": e.code, "message": str(e), "retryable": e.retryable},
        ) from e

    return AllocateResponse(
        allocations=allocations,
        unassigned_tasks=unassigned,
        algorithm_used=req.algorithm,
    )


@router.get("/algorithms")
async def list_algorithms() -> list[dict]:
    """列出可用的任务分配算法"""
    return service.list_available_algorithms()
