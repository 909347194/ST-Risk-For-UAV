"""拉萨无人机机队灌库 — 10 架机统一停放在拉萨市公安局基站 → st_risk.uavs

给自然语言指令（"派三架无人机去大昭寺"）准备一个真实可调的候选池。

**单基站口径**：无人机不再分散停放，全部从 `bases` 表的基站派出。本脚本：

1. 从 `bases` 读基站坐标（必须先跑 `seed_bases_lhasa.py`）；
2. 10 架机共用同一坐标与 `base_id`，只保留机型差异（速度 / 载荷 / 电池）；
3. **不做逐架净空外移** —— 基站点位已在 seed_bases 里校验过，逐架外移会把
   机队重新散开，正好破坏"集中"这个前提。

**坐标口径**：`uavs.position` 列声明是 geometry(PointZ,4326)，但全系统算法吃的
都是**局部米制平面坐标**（与 `bases.position` 同源）。所以直接写从 bases 读出的
局部值，不做经纬度换算、也不做 ST_Transform。

用法：
    python scripts/seed_uavs_lhasa.py --dry-run         # 只打印，不写库
    python scripts/seed_uavs_lhasa.py                   # 幂等 upsert（按 id）
    python scripts/seed_uavs_lhasa.py --status in_flight # 换状态
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import asyncpg

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from src.utils.config import get_settings  # noqa: E402

#: 机队全部停放在这个基站
BASE_ID = "base-lhasa-police"

#: (id, 机型说明, 速度 m/s, 最大载荷 kg, 电池 Wh)
#:
#: 机型按拉萨（3650 m）实用口径配：高原空气稀薄，载荷与航时都留余量。
#: 位置不再逐架指定 —— 全部取基站坐标。
FLEET: list[tuple[str, str, float, float, float]] = [
    ("uav-lh-01", "轻型巡检",   12.0, 2.5,  480.0),
    ("uav-lh-02", "轻型巡检",   12.0, 2.5,  480.0),
    ("uav-lh-03", "中型多用途", 15.0, 6.0,  900.0),
    ("uav-lh-04", "中型多用途", 15.0, 6.0,  900.0),
    ("uav-lh-05", "长航时机",   18.0, 4.0, 1500.0),
    ("uav-lh-06", "长航时机",   18.0, 4.0, 1500.0),
    ("uav-lh-07", "重载机",     20.0, 8.0, 1200.0),
    ("uav-lh-08", "重载机",     20.0, 8.0, 1200.0),
    ("uav-lh-09", "小型巡检",   15.0, 3.0,  700.0),
    ("uav-lh-10", "小型巡检",   15.0, 3.0,  700.0),
]


async def load_base(conn: asyncpg.Connection) -> tuple[str, float, float, float]:
    """读基站坐标（局部米制）；缺失时报明确错误，不静默用 (0,0)"""
    row = await conn.fetchrow(
        """
        SELECT name,
               ST_X(position) AS x,
               ST_Y(position) AS y,
               COALESCE(ST_Z(position), 0) AS z
        FROM bases WHERE id = $1
        """,
        BASE_ID,
    )
    if row is None:
        raise RuntimeError(
            f"基站 {BASE_ID} 不在库里：先跑 python scripts/seed_bases_lhasa.py"
        )
    return str(row["name"]), float(row["x"]), float(row["y"]), float(row["z"])


async def upsert_uav(
    conn: asyncpg.Connection, uav_id: str, x: float, y: float, z: float,
    speed: float, payload: float, battery: float, status: str, base_id: str,
) -> None:
    await conn.execute(
        """
        INSERT INTO uavs (id, position, speed, max_payload, battery, status, base_id)
        VALUES ($1, ST_SetSRID(ST_MakePoint($2, $3, $4), 4326), $5, $6, $7, $8, $9)
        ON CONFLICT (id) DO UPDATE
           SET position    = EXCLUDED.position,
               speed       = EXCLUDED.speed,
               max_payload = EXCLUDED.max_payload,
               battery     = EXCLUDED.battery,
               status      = EXCLUDED.status,
               base_id     = EXCLUDED.base_id,
               updated_at  = now()
        """,
        uav_id, x, y, z, speed, payload, battery, status, base_id,
    )


async def main() -> int:
    ap = argparse.ArgumentParser(description="往 st_risk.uavs 写 10 架拉萨无人机（单基站）")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写库")
    ap.add_argument("--status", default="idle",
                    help="写入的状态（idle|assigned|in_flight|returning|maintenance|offline），默认 idle")
    ap.add_argument("--altitude", type=float, default=0.0,
                    help="停放高度 z（m），叠加在基站高度上，默认 0 = 地面停机")
    args = ap.parse_args()

    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        name, bx, by, bz = await load_base(conn)
        z = bz + args.altitude

        print(f"目标库: {dsn.rsplit('@', 1)[-1]}")
        print(f"基站: {BASE_ID}  {name}")
        print(f"基站局部坐标: x={bx:.1f} y={by:.1f} z={bz:.1f}   机队停放 z={z:.1f}")
        print(f"状态: {args.status}")
        print()
        print(f"{'id':<12}{'机型':<12}{'速度':>8}{'载荷':>9}{'电池':>9}")
        print("-" * 52)
        for uav_id, kind, speed, payload, battery in FLEET:
            print(f"{uav_id:<12}{kind:<12}{speed:>5.0f} m/s{payload:>5.1f} kg{battery:>6.0f} Wh")
            if not args.dry_run:
                await upsert_uav(conn, uav_id, bx, by, z, speed, payload, battery,
                                 args.status, BASE_ID)

        print("-" * 52)
        if args.dry_run:
            print(f"dry-run：{len(FLEET)} 架机将共用基站坐标（未写库）")
            return 0

        total = await conn.fetchval("SELECT count(*) FROM uavs")
        idle = await conn.fetchval("SELECT count(*) FROM uavs WHERE status = 'idle'")
        at_base = await conn.fetchval(
            "SELECT count(*) FROM uavs WHERE base_id = $1", BASE_ID
        )
        distinct_pos = await conn.fetchval(
            "SELECT count(DISTINCT (ST_X(position), ST_Y(position))) FROM uavs WHERE base_id = $1",
            BASE_ID,
        )
        print(f"写入 {len(FLEET)} 架；uavs 总数 {total}（idle {idle}，挂在基站 {at_base}）")
        print(f"基站下不同坐标数: {distinct_pos}（应为 1，>1 说明有机被改到了别处）")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
