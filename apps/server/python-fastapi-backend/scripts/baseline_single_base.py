"""Phase 0 退化基线 — 单基站改造前的分配行为（只读）

从库读 10 架同坐标的机，配 3 个真实目标，调 Python 分配器，记录"改之前
长什么样"。要留证的三条退化现象：

1. **代价矩阵列全等**：全部从同一点出发，同一任务对每架机的 `距离×优先级`
   完全相同 → 匈牙利选谁在数学上等价，实际由求解器内部扫描顺序决定
   （实测派出的是 id **最大**的那几架，不是最小的，业务上无从解释）；
2. **选机不可复现于业务语义**：同样三架机每次都一样，但没有一条理由能说明
   为什么是它们；
3. **不看载荷/电量**：`hungarian` 的代价里没有能力项，2.5 kg 的机可以被派去
   执行 7 kg 任务，480 Wh 的机可以被派去飞它回不来的距离。

这三条是 Phase 1（返航 + 能力过滤）与 Phase 2（选机规则）要消灭的目标。
本脚本不写库、不改数据。

用法：
    python scripts/baseline_single_base.py
    python scripts/baseline_single_base.py --repeat 2   # 验证结果可复现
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

from src.utils.config import get_settings  # noqa: E402
from src.domain.models import Position, Task, UAV  # noqa: E402
from src.domain.enums import TaskPriority  # noqa: E402
from src.services.task_allocation.service import allocate, allocate_full  # noqa: E402
# 诊断脚本：要直接检查分配器内部的代价矩阵，确认"行是否相同"
from src.algorithms.task_allocation.hungarian import _build_cost_matrix  # noqa: E402

BASE_ID = "base-lhasa-police"
MODEL_ID = "lhasa_osm_v2"
#: 与分配器默认值一致：能耗率 Wh/m、安全余量比例
ENERGY_PER_METER = 0.1
SAFETY_RATIO = 0.1

#: (名称, 经度, 纬度, 载荷 kg, 优先级)
TASKS: list[tuple[str, float, float, float, TaskPriority]] = [
    ("大昭寺",   91.1317544, 29.6529043, 1.0, TaskPriority.MEDIUM),
    ("布达拉宫", 91.1171,    29.6578,    5.0, TaskPriority.HIGH),
    ("罗布林卡", 91.0921,    29.6561,    7.0, TaskPriority.URGENT),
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


async def main() -> int:
    ap = argparse.ArgumentParser(description="记录单基站分配退化基线")
    ap.add_argument("--repeat", type=int, default=1, help="重复次数，用于验证可复现")
    ap.add_argument("--sorties", action="store_true",
                    help="同时打印架次（去/返程距离、能耗、时长）与未分配原因")
    ap.add_argument("--unreachable", action="store_true",
                    help="追加一个往返电量不足的远端任务（哲蚌寺），验证如实返回不可达")
    args = ap.parse_args()

    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        base = await conn.fetchrow(
            "SELECT ST_X(position) AS x, ST_Y(position) AS y FROM bases WHERE id = $1",
            BASE_ID,
        )
        if base is None:
            print(f"基站 {BASE_ID} 不存在，先跑 seed_bases_lhasa.py")
            return 1
        bx, by = float(base["x"]), float(base["y"])

        rows = await conn.fetch(
            """
            SELECT id, ST_X(position) AS x, ST_Y(position) AS y,
                   COALESCE(ST_Z(position), 0) AS z,
                   speed, max_payload, battery, status
            FROM uavs ORDER BY id
            """
        )
        uavs = [
            UAV(
                id=str(r["id"]),
                position=Position(x=float(r["x"]), y=float(r["y"]), z=float(r["z"])),
                speed=float(r["speed"]),
                max_payload=float(r["max_payload"]),
                battery=float(r["battery"]),
            )
            for r in rows
        ]

        task_specs = list(TASKS)
        if args.unreachable:
            task_specs.append(("哲蚌寺", 91.05, 29.674, 7.0, TaskPriority.URGENT))

        tasks: list[Task] = []
        print(f"== 基线：{len(uavs)} 架同基站 + {len(task_specs)} 个任务，算法 hungarian ==\n")
        print(f"{'任务':<8}{'载荷':>7}{'优先级':>9}{'往返':>8}{'能耗Wh':>9}")
        for name, lon, lat, payload, prio in task_specs:
            tx, ty = await local_xy(conn, lon, lat)
            round_trip = 2 * math.hypot(tx - bx, ty - by)
            tasks.append(Task(
                id=f"baseline-{name}", position=Position(x=tx, y=ty),
                priority=prio, payload_weight=payload,
            ))
            print(f"{name:<8}{payload:>6.1f}kg{prio.value:>9}"
                  f"{round_trip:>7.0f}m{round_trip * ENERGY_PER_METER:>9.0f}")

        by_id = {u.id: u for u in uavs}
        round_trip = {}
        for t in tasks:
            round_trip[t.id] = 2 * math.hypot(t.position.x - bx, t.position.y - by)

        # 退化检测：同一任务在每一架机上的代价是否完全相同（矩阵"行相同"）。
        # 同基站下每架机到同一任务的距离一样，所以这一列必然只有一个值，
        # 匈牙利选谁就完全取决于求解器的扫描顺序，而不是业务代价。
        matrix = _build_cost_matrix(uavs, tasks)
        flat_cols = sum(
            1 for j in range(len(tasks))
            if len({round(matrix[i][j], 6) for i in range(len(uavs))}) == 1
        )
        print(f"\n代价矩阵列全等的任务: {flat_cols}/{len(tasks)}"
              f"（同基站下每架机到同一任务同价，选机纯靠内部扫描顺序）")

        first = None
        for run in range(1, args.repeat + 1):
            if args.sorties:
                allocations, unassigned, _plans, sorties, reasons = allocate_full(
                    uavs, tasks, "hungarian"
                )
            else:
                allocations, unassigned = allocate(uavs, tasks, "hungarian")
                sorties, reasons = [], {}
            pairs = sorted((a.uav_id, a.task_id, a.estimated_cost) for a in allocations)
            print(f"\n-- 第 {run} 次 --")
            print(f"{'无人机':<12}{'载荷':>7}{'电池':>8}  ->  {'任务':<8}{'代价':>10}  校验")
            for uav_id, task_id, cost in pairs:
                u = by_id[uav_id]
                t = next(x for x in tasks if x.id == task_id)
                need = round_trip[task_id] * ENERGY_PER_METER
                payload_ok = t.payload_weight <= u.max_payload
                battery_ok = need <= u.battery * (1 - SAFETY_RATIO)
                flags = []
                if not payload_ok:
                    flags.append(f"超载(需{t.payload_weight:.1f}>载{u.max_payload:.1f})")
                if not battery_ok:
                    flags.append(f"电量不足(需{need:.0f}>可用{u.battery * (1 - SAFETY_RATIO):.0f})")
                print(f"{uav_id:<12}{u.max_payload:>6.1f}kg{u.battery:>7.0f}Wh  ->  "
                      f"{t.id.removeprefix('baseline-'):<8}{cost:>10.1f}  "
                      f"{'通过' if not flags else '、'.join(flags)}")

            costs = [c for _, _, c in pairs]
            print(f"\n本次配对代价: {'、'.join(f'{c:.1f}' for c in costs)}")
            print(f"未分配任务: {unassigned or '无'}")
            print(f"被派的机: {'、'.join(u for u, _, _ in pairs)}")

            if args.sorties:
                print("\n架次:")
                for s in sorties:
                    print(f"  {s.uav_id:<12} {' → '.join(s.task_ids):<30}"
                          f"去 {s.go_distance:6.0f} m  回 {s.return_distance:6.0f} m  "
                          f"总 {s.total_distance:6.0f} m  {s.total_energy:5.0f} Wh  "
                          f"{s.total_duration:6.0f} s  {'可行' if s.feasible else '不可行'}")
                if reasons:
                    print("\n未分配原因:")
                    for tid, why in reasons.items():
                        for line in why:
                            print(f"  {tid.replace('baseline-', '')}: {line}")

            if first is None:
                first = pairs
            elif pairs != first:
                print("  !! 两次结果不一致，分配不可复现")

        print("\n说明：能力过滤与往返代价已在 Phase 1 落地（不可行配对不会出现，"
              "架次距离 = 往返）；「多架可行时选谁」仍由内部扫描顺序决定，属 Phase 2。")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
