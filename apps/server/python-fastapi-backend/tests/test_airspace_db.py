"""空域仓储集成测试 —— 需要真实 PostgreSQL + 已建好空域模型

默认被 pyproject 的 addopts 跳过。显式运行：
    pytest tests/test_airspace_db.py -q -m integration

锁住两件事：
1. `query_circles` 的高度切片参数能正常绑定（历史 bug：`:min_height::double`
   被 SQLAlchemy 当成非法绑定名原样留下，asyncpg 报「语法错误 在 ':' 附近」）；
2. 圆覆盖按包络裁剪，且半径已乘过放大系数。
"""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.repositories.db import AirspaceDbRepository
from src.utils.config import get_settings

pytestmark = pytest.mark.integration


@pytest.fixture
async def repo():
    engine = create_async_engine(get_settings().database_url, poolclass=None)
    yield AirspaceDbRepository(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


async def _model_id(repo: AirspaceDbRepository) -> str:
    models = await repo.list_models()
    if not models:
        pytest.skip("库里没有空域模型：先跑 scripts/build_airspace_lhasa.py")
    return models[0]["id"]


async def test_query_circles_with_height_slice(repo):
    """高度切片要真的进 WHERE —— 不传和传，行数必须不一样"""
    mid = await _model_id(repo)
    model = await repo.get_model(mid)
    b = model["bounds"]

    all_rows = await repo.query_circles(mid, b["x_min"], b["x_max"], b["y_min"], b["y_max"])
    tall = await repo.query_circles(
        mid, b["x_min"], b["x_max"], b["y_min"], b["y_max"], min_height=8.0
    )

    assert all_rows, "全包络下应该有圆"
    assert 0 < len(tall) <= len(all_rows)
    # 低层城市：8 m 切片后剩下的建筑明显更少
    assert len(tall) < len(all_rows)


async def test_query_circles_scales_radius(repo):
    """radius_scale 在 SQL 里乘到 r 上，圆心不动"""
    mid = await _model_id(repo)
    model = await repo.get_model(mid)
    b = model["bounds"]
    args = (mid, b["x_min"], b["x_max"], b["y_min"], b["y_max"], 8.0)

    once = await repo.query_circles(*args, radius_scale=1.0, limit=20)
    twice = await repo.query_circles(*args, radius_scale=2.0, limit=20)

    assert once and len(once) == len(twice)
    for a, c in zip(once, twice):
        assert (a["cx"], a["cy"]) == (c["cx"], c["cy"])
        assert c["r"] == pytest.approx(a["r"] * 2.0)
