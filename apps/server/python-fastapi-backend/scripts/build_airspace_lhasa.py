"""拉萨空域建模 — OSM 轮廓 + v2 高度 → st_risk 库

数据源（**不含高德补充**，即纯 OSM 轮廓 9468 栋）：
    D:/西藏/输出_v3/geojson/拉萨市_建筑高度v2.geojson

产物（三张表，见 alembic a7c41f9e2b30）：
    airspace_models     1 行：坐标系/原点/范围/统计量/高度切片
    airspace_obstacles  逐栋：足迹 4326 + UTM46N、顶高、等效圆（cx/cy/radius）
    airspace_cells      25 m 规则格网高度场（只存被建筑覆盖的格）

设计取舍：
- **局部米制坐标系 EPSG:32646（UTM 46N）**，坐标系原点取拉萨主城中心
  (91.13, 29.65)。不存 3857：29.6°N 处面积放大 1.32 倍，半径会系统性偏大。
- 每栋建筑压成**等面积圆**给规划器（系统障碍物模型只有圆心+半径），
  另存 `radius_bbox_m` 作保守包络。等面积圆会切掉狭长建筑的角部，
  因此规划结果必须用真实足迹 `ST_Intersects` 复核。
- 高度基准 = 地面 0（`st_risk.dem` 为空且未装 postgis_raster，无地形）。
- 幂等：同一 model_id 重跑先级联删除旧数据。

用法：
    python scripts/build_airspace_lhasa.py                 # 全量入库
    python scripts/build_airspace_lhasa.py --geojson X --model-id Y --grid-res 25
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from pathlib import Path

import asyncpg

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from src.utils.config import get_settings

DEFAULT_GEOJSON = Path("D:/西藏/输出_v3/geojson/拉萨市_建筑高度v2.geojson")
DEFAULT_MODEL_ID = "lhasa_osm_v2"
ORIGIN_LON, ORIGIN_LAT = 91.13, 29.65
SRID = 32646
SLICE_HEIGHTS = (6, 9, 12, 15, 20, 25, 30)


def dsn() -> str:
    """asyncpg 用的纯 DSN（去掉 SQLAlchemy 的 +asyncpg 前缀）"""
    return get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")


def log(msg: str) -> None:
    print(f"  [{time.strftime('%H:%M:%S')}] {msg}", flush=True)


async def main(args: argparse.Namespace) -> int:
    src = Path(args.geojson)
    if not src.exists():
        print(f"[ERR] 找不到数据源: {src}")
        return 2

    log(f"读取 {src.name} ...")
    data = json.loads(src.read_text(encoding="utf-8"))
    feats = data["features"]
    log(f"要素 {len(feats)} 栋")

    rows = []
    for f in feats:
        p = f.get("properties") or {}
        geom = f.get("geometry")
        if not geom:
            continue
        rows.append((
            str(p.get("osm_id")) if p.get("osm_id") is not None else None,
            p.get("name"),
            p.get("district"),
            p.get("btype"),
            float(p["h_new"]) if p.get("h_new") is not None else None,
            float(p["h_lo"]) if p.get("h_lo") is not None else None,
            float(p["h_hi"]) if p.get("h_hi") is not None else None,
            p.get("h_conf"),
            p.get("h_src"),
            int(p["floors"]) if p.get("floors") is not None else None,
            json.dumps(geom),
        ))
    rows = [r for r in rows if r[4] is not None]
    log(f"有效高度 {len(rows)} 栋")

    conn = await asyncpg.connect(dsn())
    try:
        # ── 原点投影 ──────────────────────────────────────────────
        ox, oy = await conn.fetchrow(
            "SELECT ST_X(ST_Transform(ST_SetSRID(ST_MakePoint($1,$2),4326),32646)),"
            "       ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint($1,$2),4326),32646))",
            ORIGIN_LON, ORIGIN_LAT,
        )
        log(f"原点 ({ORIGIN_LON},{ORIGIN_LAT}) → UTM46N ({ox:.2f},{oy:.2f})")

        async with conn.transaction():
            # ── 幂等清理 ──────────────────────────────────────────
            await conn.execute("DELETE FROM airspace_models WHERE id=$1", args.model_id)

            await conn.execute(
                """
                INSERT INTO airspace_models (
                    id, name, source, source_files, srid,
                    origin_lon, origin_lat, origin_x, origin_y,
                    bbox_lon_min, bbox_lon_max, bbox_lat_min, bbox_lat_max,
                    x_min, x_max, y_min, y_max, grid_res_m,
                    obstacle_count, footprint_area_m2, built_cell_count,
                    height_slices, params, notes
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,
                          0,0,0,0, 0,0,0,0, $10, 0,0,0, '{}'::jsonb, $11::jsonb, $12)
                """,
                args.model_id,
                args.name,
                "osm_building_v2 (no amap supplement)",
                json.dumps([str(src)]),
                SRID,
                ORIGIN_LON, ORIGIN_LAT, ox, oy,
                args.grid_res,
                json.dumps({"origin_frame": "local meters = UTM46N - origin",
                            "height_datum": "ground=0 (AGL), no DEM",
                            "obstacle_shape": "equal-area circle"}),
                "纯 OSM 轮廓（无高德瓦片补充）。轮廓完整性有限，勿当实测空域边界。",
            )

            # ── 暂存表 ────────────────────────────────────────────
            await conn.execute("""
                CREATE TEMP TABLE _stage (
                    building_id text, name text, district text, btype text,
                    height_m double precision, height_lo_m double precision,
                    height_hi_m double precision, height_conf text, height_src text,
                    floors int, geom text
                ) ON COMMIT DROP
            """)
            await conn.copy_records_to_table(
                "_stage",
                records=rows,
                columns=["building_id", "name", "district", "btype", "height_m",
                         "height_lo_m", "height_hi_m", "height_conf", "height_src",
                         "floors", "geom"],
            )
            log(f"暂存 {len(rows)} 行")

            # ── 障碍物：几何投影 + 半径 + 局部坐标 ────────────────
            inserted = await conn.fetchval(
                """
                WITH src AS (
                    SELECT s.*, ST_SetSRID(ST_GeomFromGeoJSON(s.geom), 4326) AS g
                    FROM _stage s
                ), valid AS (
                    SELECT *, ST_Multi(ST_Transform(g, $4::int)) AS gu
                    FROM src
                    WHERE ST_IsValid(g) AND NOT ST_IsEmpty(g)
                ), ins AS (
                    INSERT INTO airspace_obstacles (
                        model_id, building_id, name, district, btype,
                        height_m, height_lo_m, height_hi_m, height_conf, height_src,
                        floors, area_m2, top_m, cx, cy, radius_m, radius_bbox_m,
                        footprint, footprint_utm
                    )
                    SELECT $1, building_id, name, district, btype,
                           height_m, height_lo_m, height_hi_m, height_conf, height_src,
                           floors,
                           ST_Area(gu),
                           height_m,
                           ST_X(ST_Centroid(gu)) - $2,
                           ST_Y(ST_Centroid(gu)) - $3,
                           SQRT(GREATEST(ST_Area(gu), 1.0) / PI()),
                           0.5 * SQRT(POWER(ST_XMax(gu) - ST_XMin(gu), 2)
                                    + POWER(ST_YMax(gu) - ST_YMin(gu), 2)),
                           ST_Multi(g),
                           gu
                    FROM valid
                    RETURNING 1
                )
                SELECT count(*) FROM ins
                """,
                args.model_id, ox, oy, SRID,
            )
            log(f"障碍物写入 {inserted} 栋（无效/空几何已跳过 {len(rows) - inserted} 栋）")

            # ── 格网高度场 ────────────────────────────────────────
            env = await conn.fetchrow(
                """SELECT MIN(cx - radius_bbox_m) AS x0, MAX(cx + radius_bbox_m) AS x1,
                          MIN(cy - radius_bbox_m) AS y0, MAX(cy + radius_bbox_m) AS y1
                   FROM airspace_obstacles WHERE model_id=$1""",
                args.model_id,
            )
            res = args.grid_res
            gx0 = math.floor(env["x0"] / res) * res
            gy0 = math.floor(env["y0"] / res) * res

            # 栅格索引按「局部米制」算，包络几何必须回到 UTM 绝对坐标
            cells = await conn.fetchval(
                """
                WITH ins AS (
                    INSERT INTO airspace_cells (model_id, ix, iy, cx, cy, h_max, cover_ratio)
                    SELECT $1::varchar, c.ix, c.iy,
                           $2 + (c.ix + 0.5) * $4,
                           $3 + (c.iy + 0.5) * $4,
                           MAX(o.height_m),
                           LEAST(1.0, SUM(ST_Area(ST_Intersection(o.footprint_utm, c.geom)))
                                 / ($4 * $4))
                    FROM airspace_obstacles o
                    CROSS JOIN LATERAL (
                        SELECT gx AS ix, gy AS iy,
                               ST_MakeEnvelope($6 + gx * $4, $7 + gy * $4,
                                               $6 + (gx + 1) * $4, $7 + (gy + 1) * $4,
                                               $5::int) AS geom
                        FROM generate_series(
                                 floor((o.cx - o.radius_bbox_m - $2) / $4)::int,
                                 floor((o.cx + o.radius_bbox_m - $2) / $4)::int) gx,
                             generate_series(
                                 floor((o.cy - o.radius_bbox_m - $3) / $4)::int,
                                 floor((o.cy + o.radius_bbox_m - $3) / $4)::int) gy
                    ) c
                    WHERE o.model_id = $1::varchar AND ST_Intersects(o.footprint_utm, c.geom)
                    GROUP BY c.ix, c.iy
                    RETURNING 1
                )
                SELECT count(*) FROM ins
                """,
                args.model_id, gx0, gy0, res, SRID, ox + gx0, oy + gy0,
            )
            log(f"格网 {cells} 格 @ {res} m")

            # ── 规划用圆覆盖 ──────────────────────────────────────
            # 单圆等面积近似覆盖不了狭长建筑（实测航线会擦过建筑端部）。
            # 这里按「与足迹相交的规则格网」拆成若干圆，半径取格对角线一半，
            # 圆的并集必然包含整块足迹 —— 代价是每栋建筑向外膨胀约半格。
            circles = await conn.fetchval(
                """
                WITH gen AS (
                    SELECT o.id,
                           (gx.ix + 0.5) * s.sp - $2 AS cx,
                           (gy.iy + 0.5) * s.sp - $3 AS cy,
                           s.sp * 0.7071067811865476 AS r,
                           gx.ix, gy.iy
                    FROM airspace_obstacles o
                    CROSS JOIN LATERAL (
                        SELECT GREATEST(10.0, LEAST(25.0,
                               SQRT(ST_Area(o.footprint_utm)) / 2.0)) AS sp
                    ) s
                    CROSS JOIN LATERAL generate_series(
                        FLOOR(ST_XMin(o.footprint_utm) / s.sp)::int,
                        FLOOR(ST_XMax(o.footprint_utm) / s.sp)::int) gx(ix)
                    CROSS JOIN LATERAL generate_series(
                        FLOOR(ST_YMin(o.footprint_utm) / s.sp)::int,
                        FLOOR(ST_YMax(o.footprint_utm) / s.sp)::int) gy(iy)
                    WHERE o.model_id = $1::varchar
                      AND ST_Intersects(
                            o.footprint_utm,
                            ST_MakeEnvelope(gx.ix * s.sp, gy.iy * s.sp,
                                            (gx.ix + 1) * s.sp, (gy.iy + 1) * s.sp, $4::int))
                ), numbered AS (
                    SELECT id, cx, cy, r,
                           ROW_NUMBER() OVER (PARTITION BY id ORDER BY ix, iy) AS seq
                    FROM gen
                ), ins AS (
                    INSERT INTO airspace_obstacle_circles (model_id, obstacle_id, seq, cx, cy, r)
                    SELECT $1::varchar, id, seq::int, cx, cy, r FROM numbered
                    RETURNING 1
                )
                SELECT count(*) FROM ins
                """,
                args.model_id, ox, oy, SRID,
            )
            log(f"规划圆覆盖 {circles} 个（平均 {circles / max(int(inserted), 1):.1f} 圆/栋）")

            # ── 统计量回填 ────────────────────────────────────────
            stat = await conn.fetchrow(
                """
                SELECT count(*) AS n,
                       COALESCE(SUM(area_m2), 0) AS area,
                       MAX(height_m) AS h_max,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY height_m) AS h_p50,
                       percentile_cont(0.95) WITHIN GROUP (ORDER BY height_m) AS h_p95,
                       MIN(cx) AS x_min, MAX(cx) AS x_max,
                       MIN(cy) AS y_min, MAX(cy) AS y_max
                FROM airspace_obstacles WHERE model_id=$1
                """,
                args.model_id,
            )
            slices: dict[str, int] = {}
            for h in SLICE_HEIGHTS:
                slices[str(int(h))] = await conn.fetchval(
                    "SELECT count(*) FROM airspace_obstacles WHERE model_id=$1 AND height_m >= $2",
                    args.model_id, h,
                )

            bbox = await conn.fetchrow(
                """SELECT MIN(ST_XMin(footprint)) AS lon_min, MAX(ST_XMax(footprint)) AS lon_max,
                          MIN(ST_YMin(footprint)) AS lat_min, MAX(ST_YMax(footprint)) AS lat_max
                   FROM airspace_obstacles WHERE model_id=$1""",
                args.model_id,
            )

            await conn.execute(
                """
                UPDATE airspace_models SET
                    obstacle_count=$2, footprint_area_m2=$3,
                    max_height_m=$4, p50_height_m=$5, p95_height_m=$6,
                    built_cell_count=$7,
                    x_min=$8, x_max=$9, y_min=$10, y_max=$11,
                    bbox_lon_min=$12, bbox_lon_max=$13,
                    bbox_lat_min=$14, bbox_lat_max=$15,
                    height_slices=$16::jsonb,
                    params = params || jsonb_build_object('circle_count', $17::int)
                WHERE id=$1
                """,
                args.model_id, stat["n"], stat["area"], stat["h_max"],
                stat["h_p50"], stat["h_p95"], cells,
                stat["x_min"], stat["x_max"], stat["y_min"], stat["y_max"],
                bbox["lon_min"], bbox["lon_max"], bbox["lat_min"], bbox["lat_max"],
                json.dumps({k: int(v) for k, v in slices.items()}),
                circles,
            )

        # ── 汇报 ──────────────────────────────────────────────────
        m = await conn.fetchrow("SELECT * FROM airspace_models WHERE id=$1", args.model_id)
        log("=" * 62)
        log(f"模型 {m['id']}  {m['name']}")
        log(f"  障碍物 {m['obstacle_count']} 栋 / 足迹 {m['footprint_area_m2'] / 1e6:.2f} km²")
        log(f"  高度 max {m['max_height_m']:.1f} m / p50 {m['p50_height_m']:.1f} / "
            f"p95 {m['p95_height_m']:.1f}")
        log(f"  格网 {m['built_cell_count']} 格 @ {m['grid_res_m']} m")
        model_params = m["params"] if isinstance(m["params"], dict) else json.loads(m["params"])
        log(f"  规划圆 {model_params.get('circle_count')} 个")
        log(f"  局部范围 x[{m['x_min']:.0f},{m['x_max']:.0f}] y[{m['y_min']:.0f},{m['y_max']:.0f}]")
        log(f"  高度切片 {m['height_slices']}")
        log("=" * 62)
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="拉萨空域建模入库（OSM-only）")
    ap.add_argument("--geojson", default=str(DEFAULT_GEOJSON))
    ap.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    ap.add_argument("--name", default="拉萨主城空域模型 v2（OSM 轮廓，无高德补充）")
    ap.add_argument("--grid-res", type=float, default=25.0)
    raise SystemExit(asyncio.run(main(ap.parse_args())))
