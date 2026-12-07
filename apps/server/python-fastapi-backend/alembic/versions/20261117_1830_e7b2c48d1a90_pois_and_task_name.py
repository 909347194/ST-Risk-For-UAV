"""poi gazetteer + tasks.name

Revision ID: e7b2c48d1a90
Revises: c4e9a1b7d520
Create Date: 2026-11-17 18:30:00.000000

自然语言里的"巡检点"不能凭空编坐标，必须先落到真实地名，再由地名查坐标。
本迁移做两件事：

1. 建 `pois` 地名库（拉萨范围）。数据由 `scripts/seed_pois_lhasa.py` 从
   OSM GeoPackage + 百度 POI 落库，只读不写。
   - `name_norm` 是去掉空白/括号后缀/全半角差异后的归一化名，供精确命中；
   - `aliases` 存别名（alt_name、name:zh、括号前的核心名），供次优命中；
   - `lon/lat` 是 WGS84 真实经纬度，局部米制由查询时 ST_Transform 换算。
2. `tasks` 加 `name`：NL 解析出的任务名（"色拉寺"）要能带回前端，
   也能让 `allocation_items.task_id` 对得上一条有名字的记录。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql

revision: str = 'e7b2c48d1a90'
down_revision: Union[str, Sequence[str], None] = 'c4e9a1b7d520'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'pois',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('name_norm', sa.Text(), nullable=False),
        sa.Column('aliases', postgresql.ARRAY(sa.Text()),
                  nullable=False, server_default=sa.text("'{}'::text[]")),
        sa.Column('category', sa.String(), nullable=True),
        sa.Column('lon', sa.Double(), nullable=False),
        sa.Column('lat', sa.Double(), nullable=False),
        sa.Column('geom', Geometry('POINTZ', srid=4326), nullable=False),
        sa.Column('source', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_pois_name_norm', 'pois', ['name_norm'])
    op.create_index('idx_pois_aliases', 'pois', ['aliases'], postgresql_using='gin')
    op.create_index('idx_pois_lonlat', 'pois', ['lon', 'lat'])

    op.add_column('tasks', sa.Column('name', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('tasks', 'name')
    op.drop_index('idx_pois_lonlat', table_name='pois')
    op.drop_index('idx_pois_aliases', table_name='pois')
    op.drop_index('idx_pois_name_norm', table_name='pois')
    op.drop_table('pois')
