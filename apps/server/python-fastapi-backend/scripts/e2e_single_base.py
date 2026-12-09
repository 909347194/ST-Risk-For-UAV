"""单基站验收 — 基站/机队自检 + 从基站出发的空域规划

不复用 Node HTTP 链路（那需要同时起 Node/Python 两个服务），而是按 Node 的
**同一套取数口径**直接调用 Python 规划器，验证 Phase 0 的核心命题：
"10 架机停在同一坐标后，从这一点起飞还能不能规划出航线"。

口径对齐 `airspace.service.plan`：
  searchMargin=150、radiusScale=1.2、flightAltitude=80、
  障碍 = 包络内 + height_m >= minHeight 的保守圆、圆的 z 取 height_m、
  终点高度按「楼内 → 楼顶+10 / 空地 → 周边最高+10」判定。

用法：
    python scripts/e2e_single_base.py
退出码 0 = 自检与全部航段通过。
"""

from __future__ import annotations

import asyncio
import math
import sys
from pathlib import Path

import asyncpg

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from src.utils.config import get_settings  # noqa: E402
from src.domain.models import Obstacle, Position  # noqa: E402
from src.algorithms.path_planning.pp1_adapter import pp1_plan  # noqa: E402
from src.domain.exceptions import PathPlanningInfeasible  # noqa: E402

MODEL_ID = "lhasa_osm_v2"
BASE_ID = "base-lhasa-police"
MARGIN = 150.0
RADIUS_SCALE = 1.2
FLIGHT_ALT = 80.0
CIRCLE_LIMIT = 40000

TARGETS: list[tuple[str, float, float]] = [
    ("大昭寺", 91.1317544, 29.6529043),
    ("布达拉宫", 91.1171, 29.6578),
    ("罗布林卡", 91.0921, 29.6561),
]


async def local_xy(conn: asyncpg.Connection, lon: float, lat: float) -> tuple[float, float]:
    row = await conn.fetchrow(
        """
        WITH m AS (SELECT origin_lon, origin_lat FROM airspace_models WHERE id = $3)
        SELECT ST_X(ST_Transform(ST_SetSRID(ST_MakePoint($1, $2), 4326), 32646))
                 - ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(m.origin_lon, m.origin_lat), 4326), 32646)) AS x,
               ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint($1, $2), 4326), 32646))
                 - ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(m.origin_lon, m.origin_lat), 4326), 32646)) AS y
        FROM m
        """,
        lon, lat, MODEL_ID,
    )
    return float(row["x"]), float(row["y"])


async def clearance(conn: asyncpg.Connection, lon: float, lat: float) -> tuple[float, float]:
    """(footprint 内楼顶高, 周边 8 m 内最高楼) —— 与 Node repo.clearance 同口径"""
    row = await conn.fetchrow(
        """
        SELECT airspace_clearance_m($1, $2, $3)::float8 AS clearance_m,
               COALESCE((
                 SELECT MAX(o.height_m)
                 FROM airspace_obstacle_circles c
                 JOIN airspace_obstacles o ON o.id = c.obstacle_id
                 WHERE c.model_id = $1
                   AND sqrt((c.cx - $4::float8) ^ 2 + (c.cy - $5::float8) ^ 2) <= c.r + 8
               ), 0)::float8 AS nearby_max_m
        """,
        MODEL_ID, lon, lat, *await local_xy(conn, lon, lat),
    )
    return float(row["clearance_m"] or 0.0), float(row["nearby_max_m"] or 0.0)


async def main() -> int:
    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    ok = True
    try:
        print("== 1. 基站与机队自检 ==")
        base = await conn.fetchrow(
            "SELECT id, name, ST_X(position) AS x, ST_Y(position) AS y, "
            "COALESCE(ST_Z(position), 0) AS z FROM bases WHERE id = $1", BASE_ID,
        )
        if base is None:
            print(f"  FAIL 基站 {BASE_ID} 不存在")
            return 1
        bx, by, bz = float(base["x"]), float(base["y"]), float(base["z"])
        print(f"  基站 {base['id']} {base['name']}  x={bx:.1f} y={by:.1f} z={bz:.1f}")

        total, at_base, distinct = await conn.fetchrow(
            """
            SELECT count(*),
                   count(*) FILTER (WHERE base_id = $1),
                   count(DISTINCT (ST_X(position), ST_Y(position)))
            FROM uavs
            """, BASE_ID,
        )
        print(f"  机队: 共 {total} 架，挂基站 {at_base} 架，不同坐标 {distinct} 个")
        ok &= at_base == total and distinct == 1
        ok &= bz == 0.0

        print("\n== 2. 从基站出发的空域规划 ==")
        for name, lon, lat in TARGETS:
            gx, gy = await local_xy(conn, lon, lat)
            roof, nearby = await clearance(conn, lon, lat)
            goal_alt = roof + 10 if roof > 0 else max(10, math.ceil(nearby) + 10)
            min_height = max(0.0, min(FLIGHT_ALT, goal_alt) - 5)

            bounds = {
                "x_min": min(bx, gx) - MARGIN, "x_max": max(bx, gx) + MARGIN,
                "y_min": min(by, gy) - MARGIN, "y_max": max(by, gy) + MARGIN,
            }
            rows = await conn.fetch(
                """
                SELECT o.height_m, c.cx, c.cy, c.r
                FROM airspace_obstacle_circles c
                JOIN airspace_obstacles o ON o.id = c.obstacle_id
                WHERE c.model_id = $1
                  AND c.cx BETWEEN $2 AND $3 AND c.cy BETWEEN $4 AND $5
                  AND o.height_m >= $6
                LIMIT $7
                """,
                MODEL_ID, bounds["x_min"], bounds["x_max"],
                bounds["y_min"], bounds["y_max"], min_height, CIRCLE_LIMIT,
            )
            obstacles = [
                Obstacle(
                    center=Position(x=float(r["cx"]), y=float(r["cy"]), z=float(r["height_m"] or 0.0)),
                    radius=float(r["r"]) * RADIUS_SCALE,
                )
                for r in rows
            ]
            dist = math.hypot(gx - bx, gy - by)
            try:
                wps = pp1_plan(
                    start=Position(x=bx, y=by, z=0.0),
                    goal=Position(x=gx, y=gy, z=0.0),
                    obstacles=obstacles,
                    bounds=bounds,
                    params={},
                )
                meta = getattr(wps, "meta", {})
                length = meta.get("length_m") or 0.0
                duration = meta.get("duration_s")
                first = wps[0].position if wps else None
                start_gap = (
                    math.hypot(first.x - bx, first.y - by) if first else float("nan")
                )
                print(f"  {name:<6} 直线 {dist:6.0f} m  航程 {length:6.0f} m  "
                      f"航点 {len(wps):3d}  时长 {duration if duration is not None else '-':>7}  "
                      f"降级 {meta.get('degraded')}  起点偏差 {start_gap:.1f} m  圆 {len(obstacles)}")
            except PathPlanningInfeasible as err:
                ok = False
                print(f"  {name:<6} 失败: {err.code} {err}")

        print("\n结果:", "通过" if ok else "有失败项")
        return 0 if ok else 1
    finally:
        await conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
