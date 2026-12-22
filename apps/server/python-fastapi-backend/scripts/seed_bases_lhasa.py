"""拉萨基站灌库 — 拉萨市公安局 → st_risk.bases

全机队从**一个基站**派出（不再分散停放）。本脚本只负责把基站这个事实写进库：

1. 公安局 POI 经纬度 → 局部米制（与 `uavs.position` 同源，见 `_lhasa_geo`）；
2. 净空校验：停机坪若落在建筑保守圆内，规划器会以 `start_or_goal_blocked`
   拒绝起飞，所以先查覆盖圆，被覆盖才螺旋外移到最近空地（保留通用能力，
   换城市/换点位时仍然有效）；
3. 打印到主要目标的**往返**距离与能耗，确认可行域（单基站 + 必返航会显著
   收窄可达范围，这个表就是量化依据）；
4. 按 id 幂等 upsert 进 `bases`。

用法：
    python scripts/seed_bases_lhasa.py --dry-run   # 只打印，不写库
    python scripts/seed_bases_lhasa.py             # 写入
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
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.utils.config import get_settings  # noqa: E402
import _lhasa_geo as geo  # noqa: E402

#: 基站标识与点位（拉萨市公安局 POI，OSM 点）
BASE_ID = "base-lhasa-police"
BASE_NAME = "拉萨市公安局基站"
BASE_LON = 91.1332117
BASE_LAT = 29.6609991
#: 地面停机坪。z=0 在规划器口径里表示"未指定高度"，会被补成 30 m 真高
BASE_Z = 0.0

#: 报告用：主要目标经纬度（拉萨城区）
TARGETS: list[tuple[str, float, float]] = [
    ("大昭寺", 91.1317544, 29.6529043),
    ("八廓街", 91.1313483, 29.6516869),
    ("布达拉宫", 91.1171, 29.6578),
    ("纳金", 91.16, 29.65),
    ("罗布林卡", 91.0921, 29.6561),
    ("色拉寺", 91.1329, 29.6975),
    ("拉萨站", 91.07, 29.629),
    ("哲蚌寺", 91.05, 29.674),
    ("堆龙德庆", 90.9950513, 29.6488862),
]

#: 报告用：能耗率与安全余量（与 Python 分配器默认值一致）
ENERGY_PER_METER = 0.1
SAFETY_RATIO = 0.1
#: 报告用：机队里的三档电池（Wh）
BATTERIES = (480.0, 900.0, 1500.0)


async def main() -> int:
    ap = argparse.ArgumentParser(description="往 st_risk.bases 写拉萨基站")
    ap.add_argument("--dry-run", action="store_true", help="只打印选中位置与可行域，不写库")
    args = ap.parse_args()

    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        print(f"目标库: {dsn.rsplit('@', 1)[-1]}   模型: {geo.MODEL_ID}")
        print(f"基站: {BASE_ID}  {BASE_NAME}")
        print(f"经纬度: {BASE_LON:.7f}, {BASE_LAT:.7f}")

        x0, y0 = await geo.local_xy(conn, BASE_LON, BASE_LAT)
        x, y, shifted = await geo.nudge_to_open_ground(conn, x0, y0)
        clear = await geo.is_clear(conn, x, y)
        near = await geo.nearest_building(conn, x, y)

        print(f"局部坐标: x={x:.1f} y={y:.1f} z={BASE_Z:.1f}")
        if near:
            print(f"净空: {'空' if clear else '被建筑覆盖'}  "
                  f"最近建筑 {near[0]:.1f} m / 高 {near[1]:.1f} m / {near[2]}")
        if shifted:
            print(f"外移: 原点被建筑覆盖，已外移到最近空地（偏移 {math.hypot(x - x0, y - y0):.1f} m）")
        else:
            print("外移: 无（原点净空）")
        if not clear:
            print("  !! 警告：80 m 内未找到空地，请人工核对基站落点")

        print()
        print("单基站往返可行域（能耗率 %.2f Wh/m，安全余量 %.0f%%）"
              % (ENERGY_PER_METER, SAFETY_RATIO * 100))
        header = f"{'目标':<10}{'单程':>8}{'往返':>8}{'能耗Wh':>9}"
        header += "".join(f"{int(b)}Wh".rjust(9) for b in BATTERIES)
        print(header)
        print("-" * len(header.encode("gbk")))
        for name, lon, lat in TARGETS:
            tx, ty = await geo.local_xy(conn, lon, lat)
            one_way = math.hypot(tx - x, ty - y)
            round_trip = 2 * one_way
            need = round_trip * ENERGY_PER_METER
            marks = "".join(
                ("可行" if need <= b * (1 - SAFETY_RATIO) else "不可行").rjust(9)
                for b in BATTERIES
            )
            print(f"{name:<10}{one_way:>7.0f}m{round_trip:>7.0f}m{need:>9.0f}{marks}")

        print()
        print("注意：可行性按电量扣除全程往返 + 安全余量判定，未计载荷、风、悬停。")

        if args.dry_run:
            print("\ndry-run：未写库")
            return 0

        await geo.upsert_base(conn, BASE_ID, BASE_NAME, x, y, BASE_Z)
        row = await conn.fetchrow(
            "SELECT id, name, ST_X(position) AS x, ST_Y(position) AS y, "
            "COALESCE(ST_Z(position), 0) AS z FROM bases WHERE id = $1",
            BASE_ID,
        )
        print(f"\n已写入: {row['id']} {row['name']} "
              f"x={row['x']:.1f} y={row['y']:.1f} z={row['z']:.1f}")
        print(f"bases 总数 {await conn.fetchval('SELECT count(*) FROM bases')}")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
