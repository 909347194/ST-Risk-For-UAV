"""allocation_items 增加架次字段（route_id / route_seq）

Revision ID: c7d2e4a91b58
Revises: b1a4c9d2f307
Create Date: 2026-12-09 19:35:00.000000

单基站 + 必返航后，一次分配不再是「平铺的 uav→task」，而是若干**架次**：
一架机一次出航可能串飞多个点，最后飞回基地。只存 uav_id/task_id 会丢掉
「先飞哪个、后飞哪个、哪几段属于同一趟」，前端无法画闭合航线。

- `route_id`：同一趟出航的路线标识（`<uav_id>#<序号>`）；
- `route_seq`：该任务在本趟路线中的访问顺序（0 起）。

两列都可空，兼容历史数据；新写入一定会填。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c7d2e4a91b58'
down_revision: Union[str, Sequence[str], None] = 'b1a4c9d2f307'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('allocation_items', sa.Column('route_id', sa.String(), nullable=True))
    op.add_column('allocation_items', sa.Column('route_seq', sa.Integer(), nullable=True))
    op.create_index('idx_allocation_items_route', 'allocation_items', ['route_id', 'route_seq'])


def downgrade() -> None:
    op.drop_index('idx_allocation_items_route', table_name='allocation_items')
    op.drop_column('allocation_items', 'route_seq')
    op.drop_column('allocation_items', 'route_id')
