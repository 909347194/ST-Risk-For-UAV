"""single base station + uavs.base_id

Revision ID: b1a4c9d2f307
Revises: e7b2c48d1a90
Create Date: 2026-12-09 18:50:00.000000

无人机不再分散停放，统一从**一个基站**（拉萨市公安局）派出。本迁移只建立
"集中"这个事实，不改任何算法：

1. 建 `bases` 表：一个基站一行，`position` 是 **局部米制** 坐标（与
   `uavs.position` 完全同源，原点 = 空域模型 origin，91.13E/29.65N 平移
   EPSG:32646）。不存经纬度，避免双份真相；经纬度由展示层按 frame 换算。
2. `uavs.base_id` 指向所属基站。可空 + ON DELETE SET NULL，历史数据不会因
   删基站而丢失；算法层把 `base_id IS NULL` 视为"使用机队默认基站"。

基站落点由 `scripts/seed_bases_lhasa.py` 做净空外移后写入：停机坪若落在
建筑轮廓内，规划器会以 `start_or_goal_blocked` 拒绝起飞，所以写库前必须先
确认该点不在任何保守圆覆盖内。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry

revision: str = 'b1a4c9d2f307'
down_revision: Union[str, Sequence[str], None] = 'e7b2c48d1a90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'bases',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        # 口径同 uavs.position：geometry 类型但存局部米制，不存经纬度
        sa.Column('position', Geometry('POINTZ', srid=4326), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )

    op.add_column('uavs', sa.Column('base_id', sa.String(), nullable=True))
    op.create_foreign_key(
        'fk_uavs_base_id', 'uavs', 'bases',
        ['base_id'], ['id'], ondelete='SET NULL',
    )
    op.create_index('idx_uavs_base_id', 'uavs', ['base_id'])


def downgrade() -> None:
    op.drop_index('idx_uavs_base_id', table_name='uavs')
    op.drop_constraint('fk_uavs_base_id', 'uavs', type_='foreignkey')
    op.drop_column('uavs', 'base_id')
    op.drop_table('bases')
