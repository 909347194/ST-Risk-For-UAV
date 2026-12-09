"""拉萨局部坐标与净空工具 — seed 脚本共用

坐标口径（全项目唯一口径）：算法吃的是**局部米制**平面坐标，原点 = 空域模型
origin（EPSG:32646 平移）。`uavs.position` / `bases.position` 虽然列类型是
geometry(PointZ,4326)，存的就是这套局部值，**不是经纬度**。本模块只做换算与
净空判断，不含任何业务语义，供 `seed_bases_lhasa.py` / `seed_uavs_lhasa.py` 共用。
"""

from __future__ import annotations

import math

import asyncpg

MODEL_ID = "lhasa_osm_v2"

#: 停放点/起降点与最近建筑至少留这么多米
CLEARANCE_MARGIN_M = 5.0


async def local_xy(
    conn: asyncpg.Connection, lon: float, lat: float, model_id: str = MODEL_ID
) -> tuple[float, float]:
    """经纬度 → 局部米制（减去空域模型原点）"""
    row = await conn.fetchrow(
        """
        WITH o AS (
            SELECT ST_Transform(
                       ST_SetSRID(ST_MakePoint(m.origin_lon, m.origin_lat), 4326), 32646
                   ) AS g
            FROM airspace_models m WHERE m.id = $3
        )
        SELECT ST_X(ST_Transform(ST_SetSRID(ST_MakePoint($1, $2), 4326), 32646)) - ST_X(o.g) AS x,
               ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint($1, $2), 4326), 32646)) - ST_Y(o.g) AS y
        FROM o
        """,
        lon, lat, model_id,
    )
    if row is None:
        raise RuntimeError(f"空域模型 {model_id} 不在库里，先跑 build_airspace_lhasa.py")
    return float(row["x"]), float(row["y"])


async def is_clear(
    conn: asyncpg.Connection, x: float, y: float, margin: float = CLEARANCE_MARGIN_M
) -> bool:
    """该点是否落在任何保守圆覆盖之外（留 margin）"""
    row = await conn.fetchrow(
        """
        SELECT 1 AS hit
        FROM airspace_obstacle_circles
        WHERE model_id = $1
          AND (cx - $2) * (cx - $2) + (cy - $3) * (cy - $3) <= (r + $4) * (r + $4)
        LIMIT 1
        """,
        MODEL_ID, x, y, margin,
    )
    return row is None


async def nearest_building(
    conn: asyncpg.Connection, x: float, y: float
) -> tuple[float, float, str] | None:
    """最近建筑 (距离 m, 楼高 m, 类型)；无建筑返回 None"""
    row = await conn.fetchrow(
        """
        SELECT sqrt((cx - $1) * (cx - $1) + (cy - $2) * (cy - $2)) AS dist,
               COALESCE(height_m, 0) AS height_m,
               COALESCE(btype, '') AS btype
        FROM airspace_obstacles
        WHERE model_id = $3
        ORDER BY dist
        LIMIT 1
        """,
        x, y, MODEL_ID,
    )
    if row is None:
        return None
    return float(row["dist"]), float(row["height_m"]), str(row["btype"])


async def nudge_to_open_ground(
    conn: asyncpg.Connection, x0: float, y0: float
) -> tuple[float, float, bool]:
    """从 (x0,y0) 向外螺旋找第一个空地点；返回 (x, y, 是否移动过)

    起点本身净空时原样返回。80 m 内找不到空地才返回原点（由调用处告警）。
    """
    if await is_clear(conn, x0, y0):
        return x0, y0, False

    for radius in range(5, 81, 5):
        for deg in range(0, 360, 15):
            rad = math.radians(deg)
            x = x0 + radius * math.cos(rad)
            y = y0 + radius * math.sin(rad)
            if await is_clear(conn, x, y):
                return x, y, True
    return x0, y0, False


async def upsert_base(
    conn: asyncpg.Connection,
    base_id: str,
    name: str,
    x: float,
    y: float,
    z: float = 0.0,
) -> None:
    """写基站（按 id 幂等）。position 存局部米制，与 uavs.position 同源。"""
    await conn.execute(
        """
        INSERT INTO bases (id, name, position)
        VALUES ($1, $2, ST_SetSRID(ST_MakePoint($3, $4, $5), 4326))
        ON CONFLICT (id) DO UPDATE
           SET name     = EXCLUDED.name,
               position = EXCLUDED.position
        """,
        base_id, name, x, y, z,
    )
