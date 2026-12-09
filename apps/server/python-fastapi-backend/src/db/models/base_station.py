"""ORM 模型 — 基站表（无人机统一派出点）

表归属：**Node 后端写入，Python 只读**。

坐标口径与 `uavs.position` 完全一致：列类型是 geometry(PointZ,4326)，但存的
是**局部米制**数值（原点 = 空域模型 origin 的 EPSG:32646 平移），不是经纬度。
不要在这里做 ST_Transform —— 全系统算法吃的都是同一套局部平面坐标。
"""

from sqlalchemy import Column, String, Text, DateTime, func
from geoalchemy2 import Geometry

from src.db.base import Base


class BaseStationModel(Base):
    __tablename__ = 'bases'

    id = Column(String, primary_key=True)
    name = Column(Text, nullable=False)
    position = Column(Geometry('POINTZ', srid=4326), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
