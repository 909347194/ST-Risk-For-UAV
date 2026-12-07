"""airspace obstacle circles

Revision ID: c4e9a1b7d520
Revises: a7c41f9e2b30
Create Date: 2026-11-15 18:35:00.000000

规划器只认「圆心 + 半径」，而一栋狭长建筑用一个等面积圆覆盖不住
（实测航段会擦过 5 处建筑的端部）。本表按建筑足迹作**保守圆覆盖**：
以与足迹相交的规则格网为单元，每格一个「半径 = 格对角线一半」的圆，
圆的并集必然包含整块足迹，规划出的航段就不会压到建筑。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c4e9a1b7d520'
down_revision: Union[str, Sequence[str], None] = 'a7c41f9e2b30'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'airspace_obstacle_circles',
        sa.Column('model_id', sa.String(), nullable=False),
        sa.Column('obstacle_id', sa.BigInteger(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('cx', sa.Float(), nullable=False),
        sa.Column('cy', sa.Float(), nullable=False),
        sa.Column('r', sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(['model_id'], ['airspace_models.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['obstacle_id'], ['airspace_obstacles.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('model_id', 'obstacle_id', 'seq'),
    )
    op.create_index('idx_airspace_circles_local', 'airspace_obstacle_circles',
                    ['model_id', 'cx', 'cy'])


def downgrade() -> None:
    op.drop_index('idx_airspace_circles_local', table_name='airspace_obstacle_circles')
    op.drop_table('airspace_obstacle_circles')
