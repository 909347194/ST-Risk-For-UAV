"""路径规划算法

算法实现已统一到 ``path_planning1``（uav-path-planning1 库）：RRT 初始化 +
连续轨迹优化（最短飞行时间），带净空与真高带约束。

``astar`` / ``rrt`` 是**兼容别名**——旧调用的算法名保留，执行体都换成库的引擎；
``pp1`` 是规范名，新代码请用它。
"""

from src.algorithms.path_planning.pp1_adapter import pp1_plan
from src.algorithms.registry import AlgorithmCategory, register

_PP1_SCHEMA = {
    "roi.width_ratio": {
        "type": "number", "default": 0.2,
        "description": "走廊总宽 = ratio × 水平距离；显式给了它就不再自动推半宽",
    },
    "roi.half_width_m": {
        "type": "number", "default": None,
        "description": "走廊半宽 (m)；缺省按离基线最远的障碍 + 余量自动算，优先级高于 width_ratio",
    },
    "roi.margin_m": {
        "type": "number", "default": 50.0,
        "description": "栅格窗口两端留白 (m)；旧名 search_margin 等价",
    },
    "spacing_m": {
        "type": "array", "default": [4.0, 4.0, 2.0],
        "description": "三轴栅格间距 (m)；传数字等价三轴同值，旧名 grid_resolution 亦等价",
    },
    "agl_min_m": {"type": "number", "default": 10.0, "description": "真高带下界 (m)"},
    "agl_max_m": {"type": "number", "default": 120.0, "description": "真高带上界 (m)"},
    "seed": {"type": "integer", "default": 0, "description": "RRT 随机种子"},
    "vehicle.v_max_mps": {"type": "number", "default": 20.0, "description": "最大地速 (m/s)"},
    "vehicle.a_max_mps2": {"type": "number", "default": 3.0, "description": "最大加速度 (m/s²)"},
    "vehicle.clearance_m": {"type": "number", "default": 5.0, "description": "交付净空 (m)"},
    "planner.rrt_max_iters": {
        "type": "integer", "default": 3000,
        "description": "RRT 迭代上限；旧名 max_iterations 等价",
    },
}


def _register() -> None:
    register(
        AlgorithmCategory.PATH_PLANNING,
        "pp1",
        pp1_plan,
        {
            "name": "pp1",
            "description": "RRT 初始化 + 连续轨迹优化（最短飞行时间），含净空与真高带约束",
            "params_schema": _PP1_SCHEMA,
        },
    )
    for legacy in ("astar", "rrt"):
        register(
            AlgorithmCategory.PATH_PLANNING,
            legacy,
            pp1_plan,
            {
                "name": legacy,
                "description": f"{legacy}：兼容别名，实际由 pp1 引擎执行（旧实现已移除）",
                "params_schema": _PP1_SCHEMA,
                "deprecated": True,
            },
        )
