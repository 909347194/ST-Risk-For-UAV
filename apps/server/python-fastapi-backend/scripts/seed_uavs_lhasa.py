"""拉萨无人机机队灌库 — 10 个停放点 → st_risk.uavs

给自然语言指令（"派三架无人机去大昭寺"）准备一个真实可调的候选池。要点：

**坐标口径**：`uavs.position` 列声明是 geometry(PointZ,4326)，但全系统算法吃的
都是**局部米制平面坐标**（原点 91.13E/29.65N → EPSG:32646 平移，与空域模型
`airspace_*` 同源）。Node 的 `resource.repo.ts` 直接取 `ST_X/ST_Y` 原样透传，
不做 ST_Transform。所以本脚本把经纬度换算成局部米制再写入，**不能直接存经纬度**。

**停放点不能落在建筑里**：脚本会用空域模型的保守圆覆盖做一次净空检查，
落在建筑轮廓内的点按 5→80 m 半径螺旋搜索最近的空地点。

用法：
    python scripts/seed_uavs_lhasa.py                 # 幂等 upsert（按 id）
    python scripts/seed_uavs_lhasa.py --dry-run       # 只打印选中位置，不写库
    python scripts/seed_uavs_lhasa.py --status in_flight   # 换状态
"""

from __future__ import annotations

import argparse
import asyncio
import math
import sys
from pathlib import Path

import asyncpg

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from src.utils.config import get_settings

MODEL_ID = "lhasa_osm_v2"

#: (id, 停放点, 经度, 纬度, 速度 m/s, 最大载荷 kg, 电池 Wh)
#:
#: 机型按拉萨（3650 m）实用口径配：高原空气稀薄，载荷与航时都留余量。
#: 位置都落在城区地标附近的空地/广场，不是建筑顶上。
FLEET: list[tuple[str, str, float, float, float, float, float]] = [
    ("uav-lh-01", "布达拉宫广场西侧", 91.1140, 29.6572, 12.0, 2.5, 480.0),
    ("uav-lh-02", "八廓街南口",       91.1345, 29.6502, 12.0, 2.5, 480.0),
    ("uav-lh-03", "罗布林卡东门",     91.1015, 29.6568, 15.0, 6.0, 900.0),
    ("uav-lh-04", "色拉寺停车场",     91.1310, 29.6950, 15.0, 6.0, 900.0),
    ("uav-lh-05", "哲蚌寺山脚",       91.0530, 29.6740, 18.0, 4.0, 1500.0),
    ("uav-lh-06", "拉萨站北广场",     91.0700, 29.6290, 18.0, 4.0, 1500.0),
    ("uav-lh-07", "柳梧新区",         91.0800, 29.6350, 20.0, 8.0, 1200.0),
    ("uav-lh-08", "纳金东路",         91.1600, 29.6500, 20.0, 8.0, 1200.0),
    ("uav-lh-09", "堆龙德庆区政府",   91.0200, 29.6520, 15.0, 3.0, 700.0),
    ("uav-lh-10", "北郊娘热路",       91.1180, 29.6800, 15.0, 3.0, 700.0),
]

#: 停放点与最近建筑至少留这么多米
CLEARANCE_MARGIN_M = 5.0


async def local_xy(conn: asyncpg.Connection, lon: float, lat: float) -> tuple[float, float]:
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
        lon, lat, MODEL_ID,
    )
    if row is None:
        raise RuntimeError(f"空域模型 {MODEL_ID} 不在库里，先跑 build_airspace_lhasa.py")
    return float(row["x"]), float(row["y"])


async def is_clear(conn: asyncpg.Connection, x: float, y: float, margin: float = CLEARANCE_MARGIN_M) -> bool:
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


async def nudge_to_open_ground(
    conn: asyncpg.Connection, x0: float, y0: float
) -> tuple[float, float, bool]:
    """从 (x0,y0) 向外螺旋找第一个空地点；返回 (x, y, 是否移动过)"""
    if await is_clear(conn, x0, y0):
        return x0, y0, False

    for radius in range(5, 81, 5):
        for deg in range(0, 360, 15):
            rad = math.radians(deg)
            x = x0 + radius * math.cos(rad)
            y = y0 + radius * math.sin(rad)
            if await is_clear(conn, x, y):
                return x, y, True
    return x0, y0, False  # 80 m 内找不到空地 —— 保留原点并在调用处告警


async def upsert_uav(
    conn: asyncpg.Connection, uav_id: str, x: float, y: float, z: float,
    speed: float, payload: float, battery: float, status: str,
) -> None:
    await conn.execute(
        """
        INSERT INTO uavs (id, position, speed, max_payload, battery, status)
        VALUES ($1, ST_SetSRID(ST_MakePoint($2, $3, $4), 4326), $5, $6, $7, $8)
        ON CONFLICT (id) DO UPDATE
           SET position    = EXCLUDED.position,
               speed       = EXCLUDED.speed,
               max_payload = EXCLUDED.max_payload,
               battery     = EXCLUDED.battery,
               status      = EXCLUDED.status,
               updated_at  = now()
        """,
        uav_id, x, y, z, speed, payload, battery, status,
    )


async def main() -> int:
    ap = argparse.ArgumentParser(description="往 st_risk.uavs 写 10 架拉萨无人机")
    ap.add_argument("--dry-run", action="store_true", help="只打印位置，不写库")
    ap.add_argument("--status", default="idle",
                    help="写入的状态（idle|assigned|in_flight|returning|maintenance|offline），默认 idle")
    ap.add_argument("--altitude", type=float, default=0.0,
                    help="停放高度 z（m），默认 0 = 地面停机")
    args = ap.parse_args()

    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        print(f"目标库: {dsn.rsplit('@', 1)[-1]}   模型: {MODEL_ID}   状态: {args.status}")
        print(f"{'id':<12}{'停放点':<18}{'局部x':>9}{'局部y':>9}  净空  机型")
        print("-" * 78)

        moved = blocked = 0
        rows_written = 0
        for uav_id, name, lon, lat, speed, payload, battery in FLEET:
            x0, y0 = await local_xy(conn, lon, lat)
            x, y, shifted = await nudge_to_open_ground(conn, x0, y0)
            if shifted:
                moved += 1
            if not await is_clear(conn, x, y):
                blocked += 1
                print(f"  !! {uav_id} {name} 80 m 内无空地，仍按原点写入")
            flag = "移动" if shifted else "空"
            print(f"{uav_id:<12}{name:<18}{x:>9.1f}{y:>9.1f}  {flag:<4}  "
                  f"{speed:.0f} m/s / {payload:.1f} kg / {battery:.0f} Wh")

            if not args.dry_run:
                await upsert_uav(conn, uav_id, x, y, args.altitude,
                                 speed, payload, battery, args.status)
                rows_written += 1

        print("-" * 78)
        if args.dry_run:
            print(f"dry-run：选中 {len(FLEET)} 个停放点（{moved} 个因落在建筑内被外移），未写库")
        else:
            print(f"写入 {rows_written} 架（{moved} 个停放点因落在建筑内被外移 {CLEARANCE_MARGIN_M:.0f} m 净空外移）")
            if blocked:
                print(f"警告：{blocked} 个点 80 m 内找不到空地，请人工核对")

        total = await conn.fetchval("SELECT count(*) FROM uavs")
        idle = await conn.fetchval("SELECT count(*) FROM uavs WHERE status = 'idle'")
        print(f"uavs 总数 {total}（idle {idle}）")
        if not args.dry_run and idle == 0:
            print("警告：没有任何 idle 机，自然语言分配会返回空候选池")
    finally:
        await conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
