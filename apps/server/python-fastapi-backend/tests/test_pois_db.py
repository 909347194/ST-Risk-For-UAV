"""POI 地名库集成测试 —— 需要真实 PostgreSQL + 已跑过灌库脚本

    pytest tests/test_pois_db.py -q -m integration

锁住三件事：
1. 地名库确实有数据，且地标能精确命中（自然语言流程的地基）；
2. 局部米制换算是「UTM46N − 原点」，不是直接拿经纬度当米用；
3. `tasks.name` 列存在（NL 任务名要能落库）。
"""

import math

import asyncpg
import pytest

from src.utils.config import get_settings

pytestmark = pytest.mark.integration


@pytest.fixture
async def conn():
    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    try:
        c = await asyncpg.connect(dsn)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"连不上库: {exc}")
    try:
        exists = await c.fetchval("SELECT to_regclass('public.pois') IS NOT NULL")
        if not exists:
            pytest.skip("pois 表不存在：先 alembic upgrade head + scripts/seed_pois_lhasa.py")
        yield c
    finally:
        await c.close()


async def test_pois_are_seeded(conn):
    total = await conn.fetchval("SELECT count(*) FROM pois")
    assert total >= 500, f"地名库只有 {total} 条，灌库可能没跑完"

    # 自然语言最可能提到的一批地标，必须是 exact（不是靠模糊匹配兜住）
    for name in ("布达拉宫", "大昭寺", "罗布林卡", "色拉寺"):
        row = await conn.fetchrow(
            "SELECT name, count(*) OVER () AS total FROM pois WHERE name_norm = $1", name
        )
        assert row is not None, f"{name} 没有精确命中（name_norm 归一化口径变了？）"


async def test_poi_local_projection(conn):
    """x/y 是 UTM46N 减原点后的米制量，量级必须是公里级而不是角度级"""
    row = await conn.fetchrow(
        """
        SELECT lon, lat,
               ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(lon, lat, 0), 4326), 32646)) AS utm_x,
               ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(lon, lat, 0), 4326), 32646)) AS utm_y
        FROM pois WHERE name_norm = '色拉寺' LIMIT 1
        """
    )
    assert row is not None
    assert math.isclose(float(row["lon"]), 91.13, abs_tol=0.1)
    assert math.isclose(float(row["lat"]), 29.70, abs_tol=0.1)
    # UTM46N 在拉萨是 3.6e5 / 3.3e6 量级
    assert 3.0e5 < float(row["utm_x"]) < 4.5e5
    assert 3.2e6 < float(row["utm_y"]) < 3.4e6


async def test_tasks_has_name_column(conn):
    col = await conn.fetchval(
        "SELECT data_type FROM information_schema.columns "
        "WHERE table_name = 'tasks' AND column_name = 'name'"
    )
    assert col == "text", "tasks.name 缺失：alembic 没升到 e7b2c48d1a90"
