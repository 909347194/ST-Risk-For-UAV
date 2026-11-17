"""A* 栅格路径搜索算法"""

import heapq
import math
from itertools import pairwise

from src.algorithms.path_planning._common import validate_bounds
from src.domain.models import Obstacle, Position, Waypoint

# 障碍物空间索引的桶边长（米）。城市空域模型动辄上千个障碍物，
# 逐点遍历全表会把 A* 拖成 O(节点 × 障碍物)；按桶预筛后每个节点只看
# 落在同一桶里的少数几个，判定语义完全不变。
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

    def blocked(self, x: float, y: float) -> bool:
        bucket = self.buckets.get((math.floor(x / self.cell), math.floor(y / self.cell)))
        if not bucket:
            return False
        for obs in bucket:
            dx = x - obs.center.x
            dy = y - obs.center.y
            if dx * dx + dy * dy <= obs.radius**2:
                return True
        return False


def _segment_free(index: _ObstacleIndex, x0: float, y0: float,
                  x1: float, y1: float, samples: int = 4) -> bool:
    """航段采样：两端点已在圆外，只需查中间点

    采样密度按 1/4 均分（3 m 栅格即 0.75 m 间隔），与障碍物半径量级相比足够。
    """
    for i in range(1, samples):
        t = i / samples
        if index.blocked(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t):
            return False
    return True


def _is_blocked(x: float, y: float, obstacles: list[Obstacle]) -> bool:
    for obs in obstacles:
        dx = x - obs.center.x
        dy = y - obs.center.y
        if dx * dx + dy * dy <= obs.radius**2:
            return True
    return False


def _heuristic(ax: float, ay: float, gx: float, gy: float) -> float:
    return math.sqrt((ax - gx) ** 2 + (ay - gy) ** 2)


def astar_plan(
    start: Position,
    goal: Position,
    obstacles: list[Obstacle],
    grid_resolution: float = 1.0,
    bounds: dict | None = None,
    **kwargs,
) -> list[Waypoint]:
    """A* 栅格搜索，返回航点列表"""
    if bounds:
        validate_bounds(bounds)
        x_min, x_max = bounds["x_min"], bounds["x_max"]
        y_min, y_max = bounds["y_min"], bounds["y_max"]
    else:
        margin = 50.0
        x_min = min(start.x, goal.x) - margin
        x_max = max(start.x, goal.x) + margin
        y_min = min(start.y, goal.y) - margin
        y_max = max(start.y, goal.y) + margin

    res = grid_resolution
    gx_goal, gy_goal = goal.x, goal.y
    index = _ObstacleIndex(obstacles)

    start_node = (round(start.x / res), round(start.y / res))
    goal_node = (round(goal.x / res), round(goal.y / res))

    neighbors = [(-1, 0), (1, 0), (0, -1), (0, 1),
                 (-1, -1), (-1, 1), (1, -1), (1, 1)]

    open_set: list[tuple[float, tuple[int, int]]] = []
    heapq.heappush(open_set, (0.0, start_node))

    came_from: dict[tuple[int, int], tuple[int, int]] = {}
    g_score: dict[tuple[int, int], float] = {start_node: 0.0}

    while open_set:
        _, current = heapq.heappop(open_set)

        if current == goal_node:
            path = []
            node = current
            while node in came_from:
                path.append(Waypoint(
                    position=Position(x=node[0] * res, y=node[1] * res),
                    arrival_time=0.0,
                ))
                node = came_from[node]
            path.append(Waypoint(position=Position(x=start.x, y=start.y), arrival_time=0.0))
            path.reverse()
            return path

        cx, cy = current
        for dx, dy in neighbors:
            nx, ny = cx + dx, cy + dy
            wx, wy = nx * res, ny * res

            if not (x_min <= wx <= x_max and y_min <= wy <= y_max):
                continue
            if index.blocked(wx, wy):
                continue
            # 只查格点会「擦着圆的角」穿过去：相邻格点都在圆外，但中间连线段
            # 可能穿过圆。对斜移与长边补采样，保证输出的航段本身不穿障碍。
            if not _segment_free(index, cx * res, cy * res, wx, wy):
                continue

            move_cost = res * (math.sqrt(2) if dx != 0 and dy != 0 else 1.0)
            tentative_g = g_score[current] + move_cost

            neighbor = (nx, ny)
            if tentative_g < g_score.get(neighbor, float("inf")):
                came_from[neighbor] = current
                g_score[neighbor] = tentative_g
                f = tentative_g + _heuristic(wx, wy, gx_goal, gy_goal)
                heapq.heappush(open_set, (f, neighbor))

    return [
        Waypoint(position=Position(x=start.x, y=start.y), arrival_time=0.0),
        Waypoint(position=Position(x=goal.x, y=goal.y), arrival_time=0.0),
    ]


def is_path_clear(waypoints, obstacles: list[Obstacle], step: float = 1.0) -> bool:
    """沿航段按 step 采样校验是否穿过障碍圆

    A* 找不到通路时会退化成「起点→终点」两点直连，调用方若不复核就会
    把一条穿楼直线当成规划结果。采样密度 1 m 对米级障碍物足够。
    """
    if len(waypoints) < 2:
        return False
    index = _ObstacleIndex(obstacles)
    for a, b in pairwise(waypoints):
        ax, ay = a.position.x, a.position.y
        bx, by = b.position.x, b.position.y
        span = math.hypot(bx - ax, by - ay)
        n = max(1, int(span / step) + 1)
        for i in range(n + 1):
            t = i / n
            if index.blocked(ax + (bx - ax) * t, ay + (by - ay) * t):
                return False
    return True
