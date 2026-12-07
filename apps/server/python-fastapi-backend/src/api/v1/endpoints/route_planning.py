"""⑤ 航线规划 API —— 航线规划 + 统筹求解（同一栏）

空域模型（`airspace_*` 表）不单独开接口：它是本模块的**内部输入源**。
`POST /paths/plan` 带 `model_id` 时自动从库里取障碍圆、按起终点定包络，
不带就吃调用方（Node）传进来的 `obstacles`。空域建模结果因此只存在库里，
供本服务运算、由 Node 读库给前端展示。
"""

import asyncio
import time

from fastapi import APIRouter, HTTPException

from src.algorithms.path_planning._common import GOAL_ROOF_CLEARANCE_M
from src.api.v1.endpoints._persist import result_repo
from src.domain.exceptions import AlgorithmNotFoundError, PathPlanningInfeasible
from src.domain.models import Obstacle
from src.repositories.factory import get_airspace_repository
from src.schemas.route_planning import PlanRequest, PlanResponse
from src.schemas.strategy import SolveRequest, SolveResponse
from src.services import airspace as airspace_service
from src.services import route_planning as service
from src.services import strategy as strategy_service

router = APIRouter()

_NEED_DB = (
    "空域模型需要数据库后端：请设 UAV_REPOSITORY_BACKEND=db，"
    "并执行 alembic upgrade head + scripts/build_airspace_lhasa.py"
)

# 包络内圆覆盖上限：2.4 km 航线实测 ~2 万，留一倍余量
_CIRCLE_LIMIT = 40000


async def _obstacles_from_model(req: PlanRequest) -> tuple[list[Obstacle], dict[str, float]]:
    """空域模型 → 规划器障碍物 + 规划包络（几何运算全在 SQL 里）"""
    repo = get_airspace_repository()
    if repo is None:
        raise HTTPException(status_code=503, detail=_NEED_DB)
    if await repo.get_model(req.model_id) is None:
        raise HTTPException(status_code=404, detail=f"空域模型不存在: {req.model_id}")

    bounds = airspace_service.envelope_from_points(req.start, req.goal, req.search_margin)
    rows = await repo.query_circles(
        req.model_id,
        bounds["x_min"], bounds["x_max"], bounds["y_min"], bounds["y_max"],
        req.flight_altitude, req.radius_scale, _CIRCLE_LIMIT,
    )
    if len(rows) >= _CIRCLE_LIMIT:
        raise HTTPException(
            status_code=400,
            detail=f"包络内障碍圆超过 {_CIRCLE_LIMIT} 个，请缩小 search_margin 或提高 flight_altitude",
        )
    return airspace_service.circles_to_obstacles(rows), bounds


async def _goal_roof_from_model(req: PlanRequest) -> float:
    """终点处的建筑顶高（米，0 = 空地）

    按**真实足迹**查，不走规划用的障碍圆：圆按 `flight_altitude` 切过高度，
    低于巡航高度的楼根本不在圆表里，用圆判会把"终点在楼内"误判成空地。
    """
    repo = get_airspace_repository()
    if repo is None:
        return 0.0
    return await repo.roof_at_local(req.model_id, req.goal.x, req.goal.y)


@router.post("/plan", response_model=PlanResponse)
async def plan_path(req: PlanRequest) -> PlanResponse:
    """提交航线规划请求

    带 `model_id` 时读库里的空域模型（保守圆覆盖 + 高度切片）：
    低于 `flight_altitude` 的建筑不构成障碍。终点落在建筑内时抬到楼顶 + 10 m。
    """
    obstacles = req.obstacles
    bounds = req.bounds
    goal = req.goal
    if req.model_id:
        obstacles, bounds = await _obstacles_from_model(req)
        roof = await _goal_roof_from_model(req)
        if roof > 0.0:
            goal = req.goal.model_copy(
                update={"z": max(req.goal.z, roof + GOAL_ROOF_CLEARANCE_M)}
            )

    started = time.perf_counter()
    try:
        # pp1（RRT + NLP）是同步重计算（0.5–3.5 s），丢线程池，别堵事件循环
        plan = await asyncio.to_thread(
            service.plan_path,
            uav_id=req.uav_id,
            task_id=req.task_id,
            start=req.start,
            goal=goal,
            obstacles=obstacles,
            speed=req.speed,
            algorithm=req.algorithm,
            params=req.params,
            grid_resolution=req.grid_resolution,
            bounds=bounds,
        )
    # 算法不存在、参数非法 → 400；几何不可行按库的失败码分流（端点 400 / 走廊 422 / 求解器缺陷 500）
    except PathPlanningInfeasible as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except (AlgorithmNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    # 库模式再独立复核一遍：调用方的"能不能飞"结论不依赖规划器内部状态
    if req.model_id and not airspace_service.plan_is_clear(plan, obstacles):
        raise HTTPException(
            status_code=422,
            detail=(
                f"规划失败：在 {len(obstacles)} 个障碍物（飞行高度 "
                f"{req.flight_altitude} m）下找不到无碰撞通路。"
                "常见原因：起点落在建筑内，或包络被建筑完全隔断。"
                "终点在建筑内会自动抬到楼顶上方，仍报就先把起点移到净空为 0 的位置，"
                "或提高 flight_altitude。"
            ),
        )

    repo = result_repo("path_plan")
    if repo is not None:
        await repo.save(plan, algorithm=req.algorithm,
                        duration_ms=(time.perf_counter() - started) * 1000)

    return PlanResponse(plan=plan, algorithm_used=req.algorithm)


@router.get("/algorithms")
async def list_algorithms() -> list[dict]:
    """列出可用的路径规划算法"""
    return service.list_available_algorithms()


@router.post("/solve", response_model=SolveResponse)
async def solve(req: SolveRequest) -> SolveResponse:
    """统筹求解：按场景自动选型并执行（选型 + 任务分配 + 补给计划）

    落库口径与 `/tasks/allocate` 一致，选型过程在 `strategy_report` 里回给调用方。
    """
    started = time.perf_counter()
    try:
        result = strategy_service.solve(
            uavs=req.uavs,
            tasks=req.tasks,
            stations=req.stations,
            scenario=req.scenario,
            params=req.params,
        )
    # 场景不支持（协同/任务依赖）、时间预算非法、算法参数非法 — 均为客户端错误
    except (AlgorithmNotFoundError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))

    repo = result_repo("allocation")
    if repo is not None:
        await repo.save_run(
            algorithm=result.algorithm_used,
            params=req.params,
            uav_count=len(req.uavs),
            task_count=len(req.tasks),
            allocations=result.allocations,
            unassigned_task_ids=result.unassigned_tasks,
            duration_ms=(time.perf_counter() - started) * 1000,
        )

    return result
