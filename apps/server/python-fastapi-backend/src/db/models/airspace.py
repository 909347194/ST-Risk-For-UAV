"""ORM 模型 — 空域模型（三维障碍空间）

表归属：**离线建模脚本写入**（`scripts/build_airspace_lhasa.py`），
Python/Node 后端只读。

三张表的分工：
  airspace_models    模型元数据：坐标系、局部原点、范围、统计量
  airspace_obstacles 逐栋障碍物：足迹（4326 + 局部米制）、高度、等效半径
  airspace_cells     规则格网高度场：局部 25 m 格，记录格内最大顶高与建筑覆盖率

设计说明：
- **坐标双存储**。`footprint` 用 EPSG:4326 便于与行政区/POI 空间连接；
  `footprint_utm` 用 EPSG:32646（UTM 46N，拉萨经度带）便于面积/半径/距离
  计算。规划用的 `cx/cy/radius_m` 是相对模型原点的局部米制坐标，直接落成
  普通数值列 —— Node 端用 postgres.js 读几何要解 WKB hex，这样完全绕开。
- **高度基准为地面 0**。本模型不含地形（`st_risk.dem` 为空且未装
  postgis_raster），`top_m` 是相对地面的顶高（AGL）。低空规划时按
  `height_m >= flight_altitude` 切片即可；含地形高程需另接入 DEM。
- **圆近似**。系统路径规划的障碍物模型只有「圆心 + 半径」，故每栋建筑
  压成一个等效圆：`radius_m = sqrt(面积/π)`（等面积），另存
  `radius_bbox_m`（外接矩形半对角线）作为保守包络。等效圆会漏掉狭长建筑
  的角部，规划结果的净空必须用真实足迹复核（见联调脚本）。
"""

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from src.db.base import Base


class AirspaceModelModel(Base):
    __tablename__ = "airspace_models"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    # 数据来源标识，如 osm_building_v2（不含高德补充）
    source = Column(String, nullable=False)
    source_files = Column(JSONB, nullable=False, default=list)

    # 局部米制坐标系：EPSG + 原点（经纬度与 UTM 坐标）
    srid = Column(Integer, nullable=False, default=32646)
    origin_lon = Column(Float, nullable=False)
    origin_lat = Column(Float, nullable=False)
    origin_x = Column(Float, nullable=False)
    origin_y = Column(Float, nullable=False)

    # 覆盖范围：经纬度包络 + 局部米制包络
    bbox_lon_min = Column(Float, nullable=False)
    bbox_lon_max = Column(Float, nullable=False)
    bbox_lat_min = Column(Float, nullable=False)
    bbox_lat_max = Column(Float, nullable=False)
    x_min = Column(Float, nullable=False)
    x_max = Column(Float, nullable=False)
    y_min = Column(Float, nullable=False)
    y_max = Column(Float, nullable=False)

    grid_res_m = Column(Float, nullable=False, default=25.0)

    obstacle_count = Column(Integer, nullable=False, default=0)
    footprint_area_m2 = Column(Float, nullable=False, default=0.0)
    max_height_m = Column(Float, nullable=True)
    p50_height_m = Column(Float, nullable=True)
    p95_height_m = Column(Float, nullable=True)
    built_cell_count = Column(Integer, nullable=False, default=0)

    # 各飞行高度切片下仍然构成障碍的建筑数，{"6": 1234, "12": 456}
    height_slices = Column(JSONB, nullable=False, default=dict)
    params = Column(JSONB, nullable=False, default=dict)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AirspaceObstacleModel(Base):
    __tablename__ = "airspace_obstacles"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    model_id = Column(
        String, ForeignKey("airspace_models.id", ondelete="CASCADE"), nullable=False, index=True
    )
    building_id = Column(String, nullable=True)
    name = Column(String, nullable=True)
    district = Column(String, nullable=True)
    btype = Column(String, nullable=True)

    height_m = Column(Float, nullable=False)
    height_lo_m = Column(Float, nullable=True)
    height_hi_m = Column(Float, nullable=True)
    height_conf = Column(String, nullable=True)
    height_src = Column(String, nullable=True)
    floors = Column(Integer, nullable=True)
    area_m2 = Column(Float, nullable=True)
    # 顶高（AGL）= 地面 0 + height_m
    top_m = Column(Float, nullable=False)

    # 局部米制：中心点与两种半径
    cx = Column(Float, nullable=False)
    cy = Column(Float, nullable=False)
    radius_m = Column(Float, nullable=False)
    radius_bbox_m = Column(Float, nullable=False)

    footprint = Column(Geometry(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False), nullable=False)
    footprint_utm = Column(Geometry(geometry_type="MULTIPOLYGON", srid=32646, spatial_index=False), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AirspaceCellModel(Base):
    __tablename__ = "airspace_cells"

    model_id = Column(
        String, ForeignKey("airspace_models.id", ondelete="CASCADE"), primary_key=True
    )
    ix = Column(Integer, primary_key=True)
    iy = Column(Integer, primary_key=True)
    cx = Column(Float, nullable=False)
    cy = Column(Float, nullable=False)
    h_max = Column(Float, nullable=False)
    cover_ratio = Column(Float, nullable=False)


class AirspaceCircleModel(Base):
    """建筑足迹的保守圆覆盖 —— 规划器真正的输入

    每栋建筑按与其足迹相交的规则格网拆成若干圆，半径取格对角线一半，
    圆的并集必然覆盖整块足迹。`radius_m`（单圆等面积近似）只用来做
    快速估算，不能用于出航线。
    """

    __tablename__ = "airspace_obstacle_circles"

    model_id = Column(
        String, ForeignKey("airspace_models.id", ondelete="CASCADE"), primary_key=True
    )
    obstacle_id = Column(
        BigInteger, ForeignKey("airspace_obstacles.id", ondelete="CASCADE"), primary_key=True
    )
    seq = Column(Integer, primary_key=True)
    cx = Column(Float, nullable=False)
    cy = Column(Float, nullable=False)
    r = Column(Float, nullable=False)
