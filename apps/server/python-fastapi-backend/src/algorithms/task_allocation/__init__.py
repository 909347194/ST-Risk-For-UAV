"""任务分配算法

两族算法并存：
- 基线族：``hungarian`` / ``auction`` —— 只按距离×优先级算代价，不看适配性；
- MPNN 族：``mpnn_multi`` / ``mpnn_hungarian`` / ``mpnn_greedy`` —— 先由成本感知适配性模型
  给出得分矩阵与硬约束掩码，再做全局分配。

论文里的"对照实验"就是这两族之间比，因此命名必须能一眼区分。
"""

from src.algorithms.registry import AlgorithmCategory, register
from src.algorithms.task_allocation.auction import auction_allocate
from src.algorithms.task_allocation.differential_evolution import de_allocate
from src.algorithms.task_allocation.clarke_wright import clarke_wright_allocate


from src.algorithms.task_allocation.hungarian import hungarian_allocate
from src.mpnn.pipeline import allocate_with_mpnn

_MPNN_PARAMS_SCHEMA = {
    "solver": {"type": "string", "default": "hungarian", "description": "hungarian | greedy"},
    "weights": {
        "type": "object",
        "description": "代价权重 {energy,time,risk,capability_gap}，缺省用全局配置",
    },
    "engine": {"type": "string", "description": "覆盖引擎: heuristic | mpnn | auto"},
}


def _mpnn_routes(uavs, tasks, multi=False, **kwargs):
    from src.mpnn.assignment.routes import dispatch
    return dispatch(uavs, tasks, multi=multi, params=kwargs, sigma=kwargs.get("sigma"))[:2]


def _mpnn_greedy(uavs, tasks, **kwargs):
    return allocate_with_mpnn(uavs, tasks, algorithm="mpnn_greedy", params=kwargs)


def _register() -> None:
    register(
        AlgorithmCategory.TASK_ALLOCATION, "mpnn_multi",
        lambda uavs, tasks, **kw: _mpnn_routes(uavs, tasks, multi=True, **kw),
        {"name": "mpnn_multi", "description": "MPNN 多轮匹配与受约束串飞",
         "params_schema": {"weights": _MPNN_PARAMS_SCHEMA["weights"]}},
    )
    register(
        AlgorithmCategory.TASK_ALLOCATION,
        "hungarian",
        hungarian_allocate,
        {
            "name": "hungarian",
            "description": "匈牙利算法 — 最优一对一匹配，适合任务数≈无人机数的场景",
            "params_schema": None,
        },
    )
    register(
        AlgorithmCategory.TASK_ALLOCATION,
        "auction",
        auction_allocate,
        {
            "name": "auction",
            "description": "拍卖算法 — 分布式竞价，适合大规模动态场景",
            "params_schema": {
                "max_iterations": {"type": "integer", "default": 100, "description": "最大迭代轮数"},
            },
        },
    )
    register(
        AlgorithmCategory.TASK_ALLOCATION,
        "de",
        de_allocate,
        {
            "name": "de",
            "description": "离散差分进化 — 多机多任务分配，约束感知适应度，自适应 F/CR",
            "params_schema": {
                "pop_size": {"type": "integer", "default": 50, "description": "种群规模"},
                "generations": {"type": "integer", "default": 100, "description": "进化代数"},
                "F_init": {"type": "number", "default": 0.9, "description": "差分权重初值"},
                "CR_init": {"type": "number", "default": 0.5, "description": "交叉率初值"},
                "elite_guide_prob": {"type": "number", "default": 0.3, "description": "精英引导变异概率"},
                "heuristic_ratio": {"type": "number", "default": 0.2, "description": "启发式初始化占比"},
                "uav_max_ranges": {"type": "array", "default": None, "description": "每机最大航程 (m)，缺省按电池推算"},
                "energy_per_meter": {"type": "number", "default": 0.1, "description": "能耗率 (Wh/m)"},
                "seed": {"type": "integer", "default": None, "description": "随机种子"},
                "warm_start": {"type": "array", "default": None, "description": "DE 热启动个体（整数编码，长度 = 任务数）"},
                "sigma": {"type": "number", "default": None, "description": "安全余量 (Wh)，缺省 0.1×电池"},
                "energy_strategy": {"type": "string", "default": "auto", "description": "充电策略 greedy|dp|none，auto=算法默认"},
            },
        },
    )
    register(
        AlgorithmCategory.TASK_ALLOCATION,
        "cw",
        clarke_wright_allocate,
        {
            "name": "cw",
            "description": "Clarke-Wright 节约算法 — 构造启发式，多机多任务初始解 / DE 热启动",
            "params_schema": {
                "uav_max_ranges": {"type": "array", "default": None, "description": "每机最大航程 (m)，缺省按电池推算"},
                "energy_per_meter": {"type": "number", "default": 0.1, "description": "能耗率 (Wh/m)"},
                "sigma": {"type": "number", "default": None, "description": "安全余量 (Wh)，缺省 0.1×电池"},
                "energy_strategy": {"type": "string", "default": "auto", "description": "充电策略 greedy|dp|none，auto=算法默认"},
            },
        },
    )
    register(
        AlgorithmCategory.TASK_ALLOCATION,
        "mpnn_hungarian",
        _mpnn_routes,
        {
            "name": "mpnn_hungarian",
            "description": "成本感知 MPNN 适配性评估 + 匈牙利全局分配（本研究主方案）",
            "params_schema": {"weights": _MPNN_PARAMS_SCHEMA["weights"]},
        },
    )
    register(
        AlgorithmCategory.TASK_ALLOCATION,
        "mpnn_greedy",
        _mpnn_greedy,
        {
            "name": "mpnn_greedy",
            "description": "成本感知 MPNN 适配性评估 + 贪心分配（大规模/低时延对照）",
            "params_schema": _MPNN_PARAMS_SCHEMA,
        },
    )
