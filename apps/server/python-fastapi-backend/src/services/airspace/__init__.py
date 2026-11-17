"""空域模型 — 内部模块（不对外暴露 API）

空域建模结果落在 `airspace_*` 表里，只服务两处：
1. Python 端运算：`POST /paths/plan` 带 `model_id` 时由本模块把库行转成障碍物；
2. 前端展示：Node 直读 PostGIS（`node-backend/src/modules/airspace`）。

本包没有任何 HTTP 路由 —— 不要在这里加 router。
"""
from src.services.airspace.service import (  # noqa: F401
    circles_to_obstacles,
    envelope_from_points,
    obstacles_from_rows,
    plan_is_clear,
)
