"""无人机机队集成测试 —— 需要真实 PostgreSQL + 已跑过 scripts/seed_uavs_lhasa.py

    pytest tests/test_uavs_db.py -q -m integration

锁住两件事：
1. 拉萨机队确实在库里，且位置在城区局部米制范围内（不是经纬度误存、也不是原点堆积）；
2. 停放点落在建筑之外 —— 空域模型的保守圆覆盖查不到压盖。
"""

import asyncpg
import pytest

from src.utils.config import get_settings

pytestmark = pytest.mark.integration

MODEL_ID = "lhasa_osm_v2"
FLEET_PREFIX = "uav-lh-"


@pytest.fixture
async def conn():
    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    try:
        c = await asyncpg.connect(dsn)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"连不上库: {exc}")
    try:
        rows = await c.fetchval(
            "SELECT count(*) FROM uavs WHERE id LIKE $1", FLEET_PREFIX + "%"
        )
        if not rows:
            pytest.skip("拉萨机队为空：先 python scripts/seed_uavs_lhasa.py")
        yield c
    finally:
        await c.close()


async def test_fleet_is_seeded_in_lhasa_frame(conn):
    rows = await conn.fetch(
        "SELECT id, ST_X(position) AS x, ST_Y(position) AS y FROM uavs WHERE id LIKE $1",
        FLEET_PREFIX + "%",
    )
    assert len(rows) >= 10, f"机队只有 {len(rows)} 架"

    for r in rows:
        # 经纬度误存会落在 91/29 这种量级；城区局部米制是千米量级
        assert abs(r["x"]) < 20_000, f"{r['id']} 的 x={r['x']} 不像局部米制（是不是存了经纬度？）"
        assert abs(r["y"]) < 10_000, f"{r['id']} 的 y={r['y']} 不像局部米制"

    # 不能全部挤在原点：否则分配代价恒为 0，看起来成功其实全是假数据
    distinct = {(round(r["x"], 1), round(r["y"], 1)) for r in rows}
    assert len(distinct) == len(rows), "存在停放点重叠"


async def test_fleet_is_outside_buildings(conn):
    exists = await conn.fetchval(
        "SELECT to_regclass('public.airspace_obstacle_circles') IS NOT NULL"
    )
    if not exists:
        pytest.skip("空域模型不在库里，跳过净空检查")

    blocked = await conn.fetch(
        """
        SELECT u.id,
               (SELECT count(*) FROM airspace_obstacle_circles c
                 WHERE c.model_id = $1
                   AND (c.cx - ST_X(u.position)) * (c.cx - ST_X(u.position))
                     + (c.cy - ST_Y(u.position)) * (c.cy - ST_Y(u.position)) <= c.r * c.r
               ) AS hits
        FROM uavs u WHERE u.id LIKE $2
        """,
        MODEL_ID, FLEET_PREFIX + "%",
    )
    inside = [r["id"] for r in blocked if r["hits"]]
    assert not inside, f"这些停放点压在建筑轮廓内（脚本的净空外移没生效）：{inside}"
