"""任务分配算法

两族算法并存：
- 基线族：``hungarian`` / ``auction`` —— 只按距离×优先级算代价，不看适配性；
- MPNN 族：``mpnn_hungarian`` / ``mpnn_greedy`` —— 先由成本感知适配性模型
  给出得分矩阵与硬约束掩码，再做全局分配。

论文里的"对照实验"就是这两族之间比，因此命名必须能一眼区分。
"""

from src.algorithms.registry import AlgorithmCategory, register
from src.algorithms.task_allocation.auction import auction_allocate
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


def _mpnn_hungarian(uavs, tasks, **kwargs):
    return allocate_with_mpnn(uavs, tasks, algorithm="mpnn_hungarian", **kwargs)


def _mpnn_greedy(uavs, tasks, **kwargs):
    return allocate_with_mpnn(uavs, tasks, algorithm="mpnn_greedy", **kwargs)


def _register() -> None:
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
        "mpnn_hungarian",
        _mpnn_hungarian,
        {
            "name": "mpnn_hungarian",
            "description": "成本感知 MPNN 适配性评估 + 匈牙利全局分配（本研究主方案）",
            "params_schema": _MPNN_PARAMS_SCHEMA,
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
