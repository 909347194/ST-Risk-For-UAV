"""ORM 模型 — POI 地名库

自然语言 → 地名 → 坐标的唯一出处。表由 `scripts/seed_pois_lhasa.py` 灌入，
运行期只读；Node 的 NL 模块按名字查它拿经纬度。

坐标口径：`lon/lat` 是 WGS84；算法要的局部米制不落库，查询时用
`ST_Transform(...,32646)` 减原点算出来（与 airspace_models 同源）。
"""

from sqlalchemy import Column, String, Text, Float, DateTime, func
from sqlalchemy.dialects.postgresql import ARRAY
from geoalchemy2 import Geometry

from src.db.base import Base


class PoiModel(Base):
    __tablename__ = 'pois'

    id = Column(String, primary_key=True)
    name = Column(Text, nullable=False)
    #: 归一化名（去空白/括号后缀/全半角差异），精确命中用
    name_norm = Column(Text, nullable=False, index=True)
    #: 别名（alt_name / name:zh / 括号前的核心名），次优命中用
    aliases = Column(ARRAY(Text), nullable=False, default=list)
    category = Column(String, nullable=True)
    lon = Column(Float, nullable=False)
    lat = Column(Float, nullable=False)
    geom = Column(Geometry('POINTZ', srid=4326), nullable=False)
    source = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
