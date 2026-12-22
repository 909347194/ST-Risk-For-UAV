"""① 无人机资源管理 API"""

from fastapi import APIRouter, HTTPException

from src.domain.enums import UAVStatus
from src.domain.exceptions import InsufficientResourceError
from src.domain.models import UAV
from src.schemas.uav_resource import (
    UAVCreateRequest,
    UAVListResponse,
    UAVResponse,
    UAVSnapshotResponse,
    UAVStatusUpdateRequest,
)
from src.services import uav_resource as service

router = APIRouter()


@router.post("", response_model=UAVResponse)
async def register_uav(req: UAVCreateRequest) -> UAVResponse:
    """注册一架无人机"""
    uav = UAV(
        id=req.id,
        position=req.to_position(),
        sensors=req.sensors,
        base_id=req.base_id,
        airframe_model=req.airframe_model,
        speed=req.speed,
        max_payload=req.max_payload,
        battery=req.battery,
    )
    return UAVResponse(uav=await service.register_uav(uav))


@router.get("", response_model=UAVListResponse)
async def list_uavs(status: str | None = None) -> UAVListResponse:
    """列出无人机"""
    try:
        uav_status = UAVStatus(status) if status else None
    except ValueError as e:  # 非法枚举值 — 客户端错误
        raise HTTPException(status_code=400, detail=str(e))

    uavs = await service.list_uavs(uav_status)
    return UAVListResponse(uavs=uavs, total=len(uavs))


@router.get("/{uav_id}", response_model=UAVResponse)
async def get_uav(uav_id: str) -> UAVResponse:
    """查询单架无人机"""
    try:
        return UAVResponse(uav=await service.get_uav(uav_id))
    except InsufficientResourceError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.patch("/{uav_id}/status", response_model=UAVResponse)
async def update_status(uav_id: str, req: UAVStatusUpdateRequest) -> UAVResponse:
    """更新无人机状态"""
    try:
        status = UAVStatus(req.status)
        return UAVResponse(uav=await service.update_uav_status(uav_id, status))
    except (InsufficientResourceError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{uav_id}", status_code=204)
async def remove_uav(uav_id: str) -> None:
    """移除无人机"""
    try:
        await service.remove_uav(uav_id)
    except InsufficientResourceError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{uav_id}/snapshot", response_model=UAVSnapshotResponse)
async def get_snapshot(uav_id: str) -> UAVSnapshotResponse:
    """获取健康快照"""
    try:
        return UAVSnapshotResponse(snapshot=await service.get_snapshot(uav_id))
    except InsufficientResourceError as e:
        raise HTTPException(status_code=404, detail=str(e))
