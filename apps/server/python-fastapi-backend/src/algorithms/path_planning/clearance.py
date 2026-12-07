"""航段净空校验 —— 圆形障碍的几何复核

规划器（``pp1_adapter``）自己有净空闸，这里是**调用方口径**的独立复核：
拿返回航点再沿航段采样，确认没有穿过任何一个圆形障碍。空域服务用它给
"这条航线能不能飞"下结论，不复用规划器内部状态。
"""

import math
from itertools import pairwise

from src.domain.models import Obstacle, Waypoint

#: 障碍物空间索引的桶边长（米）。航段复核动辄上千个障碍物，逐点遍历全表会把
#: 采样拖成 O(采样点 × 障碍物)；按桶预筛后每个点只看同一桶里的少数几个。
_INDEX_CELL = 32.0


class _ObstacleIndex:
    """圆形障碍物的均匀网格索引

    每个障碍物按其外接正方形登记到覆盖到的所有桶；查询点只需检查
    所在桶 —— 点被圆覆盖 ⇒ 点必在该圆外接正方形内 ⇒ 桶必被登记。
    """

    __slots__ = ("buckets", "cell")

    def __init__(self, obstacles: list[Obstacle]) -> None:
        self.cell = _INDEX_CELL
        self.buckets: dict[tuple[int, int], list[Obstacle]] = {}
        if not obstacles:
            return
        cell = self.cell
        for obs in obstacles:
            cx, cy, r = obs.center.x, obs.center.y, obs.radius
            i0, i1 = math.floor((cx - r) / cell), math.floor((cx + r) / cell)
            j0, j1 = math.floor((cy - r) / cell), math.floor((cy + r) / cell)
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    self.buckets.setdefault((i, j), []).append(obs)

    def blocked(self, x: float, y: float, z: float | None = None) -> bool:
        """该点是否被障碍占据

        ``center.z`` 有值（建筑顶高）时按 3D 判：高于楼顶的点是从楼上飞过，
        不算穿楼；没有顶高（``z<=0``）的障碍按"无限高"处理，维持 2D 阻挡语义。
        """
        bucket = self.buckets.get((math.floor(x / self.cell), math.floor(y / self.cell)))
        if not bucket:
            return False
        for obs in bucket:
            if z is not None:
                top = float(obs.center.z or 0.0)
                if top > 0.0 and z > top:
                    continue
            dx = x - obs.center.x
            dy = y - obs.center.y
            if dx * dx + dy * dy <= obs.radius**2:
                return True
        return False


def is_path_clear(waypoints: list[Waypoint], obstacles: list[Obstacle],
                  step: float = 1.0) -> bool:
    """沿航段按 ``step`` 采样校验是否穿过障碍圆

    规划器可能给出"两点直连"的兜底或退化解，调用方若不复核就会把一条穿楼
    直线当成规划结果。采样密度 1 m 对米级障碍物足够。

    竖直方向按航段线性插值一并采样：障碍带顶高时可以飞越（3D），
    不带顶高的按无限高处理（2D 阻挡）。
    """
    if len(waypoints) < 2:
        return False
    index = _ObstacleIndex(obstacles)
    for a, b in pairwise(waypoints):
        ax, ay, az = a.position.x, a.position.y, a.position.z
        bx, by, bz = b.position.x, b.position.y, b.position.z
        span = math.hypot(bx - ax, by - ay)
        n = max(1, int(span / step) + 1)
        for i in range(n + 1):
            t = i / n
            if index.blocked(ax + (bx - ax) * t, ay + (by - ay) * t, az + (bz - az) * t):
                return False
    return True
