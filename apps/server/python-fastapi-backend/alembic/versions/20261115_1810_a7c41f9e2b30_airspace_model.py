"""airspace model tables

Revision ID: a7c41f9e2b30
Revises: 36f6d2afa024
Create Date: 2026-11-15 18:10:00.000000

新增三维空域模型三张表（模型元数据 / 逐栋障碍物 / 格网高度场）+ 净空查询函数。
建模脚本 `scripts/build_airspace_lhasa.py` 写入，后端只读。
"""
from typing import Sequence, Union

import geoalchemy2
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'a7c41f9e2b30'
down_revision: Union[str, Sequence[str], None] = '36f6d2afa024'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'airspace_models',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('source', sa.String(), nullable=False),
        sa.Column('source_files', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('srid', sa.Integer(), nullable=False),
        sa.Column('origin_lon', sa.Float(), nullable=False),
        sa.Column('origin_lat', sa.Float(), nullable=False),
        sa.Column('origin_x', sa.Float(), nullable=False),
        sa.Column('origin_y', sa.Float(), nullable=False),
        sa.Column('bbox_lon_min', sa.Float(), nullable=False),
        sa.Column('bbox_lon_max', sa.Float(), nullable=False),
        sa.Column('bbox_lat_min', sa.Float(), nullable=False),
        sa.Column('bbox_lat_max', sa.Float(), nullable=False),
        sa.Column('x_min', sa.Float(), nullable=False),
        sa.Column('x_max', sa.Float(), nullable=False),
        sa.Column('y_min', sa.Float(), nullable=False),
        sa.Column('y_max', sa.Float(), nullable=False),
        sa.Column('grid_res_m', sa.Float(), nullable=False),
        sa.Column('obstacle_count', sa.Integer(), nullable=False),
        sa.Column('footprint_area_m2', sa.Float(), nullable=False),
        sa.Column('max_height_m', sa.Float(), nullable=True),
        sa.Column('p50_height_m', sa.Float(), nullable=True),
        sa.Column('p95_height_m', sa.Float(), nullable=True),
        sa.Column('built_cell_count', sa.Integer(), nullable=False),
        sa.Column('height_slices', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_table(
        'airspace_obstacles',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('model_id', sa.String(), nullable=False),
        sa.Column('building_id', sa.String(), nullable=True),
        sa.Column('name', sa.String(), nullable=True),
        sa.Column('district', sa.String(), nullable=True),
        sa.Column('btype', sa.String(), nullable=True),
        sa.Column('height_m', sa.Float(), nullable=False),
        sa.Column('height_lo_m', sa.Float(), nullable=True),
        sa.Column('height_hi_m', sa.Float(), nullable=True),
        sa.Column('height_conf', sa.String(), nullable=True),
        sa.Column('height_src', sa.String(), nullable=True),
        sa.Column('floors', sa.Integer(), nullable=True),
        sa.Column('area_m2', sa.Float(), nullable=True),
        sa.Column('top_m', sa.Float(), nullable=False),
        sa.Column('cx', sa.Float(), nullable=False),
        sa.Column('cy', sa.Float(), nullable=False),
        sa.Column('radius_m', sa.Float(), nullable=False),
        sa.Column('radius_bbox_m', sa.Float(), nullable=False),
        sa.Column('footprint', geoalchemy2.types.Geometry(
            geometry_type='MULTIPOLYGON', srid=4326, spatial_index=False,
            from_text='ST_GeomFromEWKT', name='geometry'), nullable=False),
        sa.Column('footprint_utm', geoalchemy2.types.Geometry(
            geometry_type='MULTIPOLYGON', srid=32646, spatial_index=False,
            from_text='ST_GeomFromEWKT', name='geometry'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['model_id'], ['airspace_models.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_airspace_obstacles_model_id', 'airspace_obstacles', ['model_id'])
    op.create_index('idx_airspace_obstacles_height', 'airspace_obstacles', ['model_id', 'height_m'])
    op.create_index('idx_airspace_obstacles_local', 'airspace_obstacles', ['model_id', 'cx', 'cy'])
    op.execute('CREATE INDEX idx_airspace_obstacles_footprint ON airspace_obstacles '
               'USING gist (footprint)')
    op.execute('CREATE INDEX idx_airspace_obstacles_footprint_utm ON airspace_obstacles '
               'USING gist (footprint_utm)')

    op.create_table(
        'airspace_cells',
        sa.Column('model_id', sa.String(), nullable=False),
        sa.Column('ix', sa.Integer(), nullable=False),
        sa.Column('iy', sa.Integer(), nullable=False),
        sa.Column('cx', sa.Float(), nullable=False),
        sa.Column('cy', sa.Float(), nullable=False),
        sa.Column('h_max', sa.Float(), nullable=False),
        sa.Column('cover_ratio', sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(['model_id'], ['airspace_models.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('model_id', 'ix', 'iy'),
    )
    op.create_index('idx_airspace_cells_height', 'airspace_cells', ['model_id', 'h_max'])

    # 点位净空查询：返回该经纬度处建筑顶高（无建筑返回 0）——
    # 供风险评估/任务点可行性快速查询，避免拉取整片障碍物。
    op.execute("""
    CREATE OR REPLACE FUNCTION airspace_clearance_m(
        p_model_id text, p_lon double precision, p_lat double precision
    ) RETURNS double precision
    LANGUAGE sql STABLE AS $$
        SELECT COALESCE(MAX(o.height_m), 0.0)::double precision
        FROM airspace_obstacles o
        WHERE o.model_id = p_model_id
          AND ST_Intersects(o.footprint, ST_SetSRID(ST_MakePoint(p_lon, p_lat), 4326))
    $$;
    """)


def downgrade() -> None:
    op.execute('DROP FUNCTION IF EXISTS airspace_clearance_m(text, double precision, double precision)')
    op.drop_index('idx_airspace_cells_height', table_name='airspace_cells')
    op.drop_table('airspace_cells')
    op.drop_index('idx_airspace_obstacles_footprint_utm', table_name='airspace_obstacles')
    op.drop_index('idx_airspace_obstacles_footprint', table_name='airspace_obstacles')
    op.drop_index('idx_airspace_obstacles_local', table_name='airspace_obstacles')
    op.drop_index('idx_airspace_obstacles_height', table_name='airspace_obstacles')
    op.drop_index('ix_airspace_obstacles_model_id', table_name='airspace_obstacles')
    op.drop_table('airspace_obstacles')
    op.drop_table('airspace_models')
