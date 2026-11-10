"""分配求解器导出。"""

from src.mpnn.assignment.hungarian import (
    GreedySolver,
    HungarianSolver,
    get_solver,
)

__all__ = ["GreedySolver", "HungarianSolver", "get_solver"]
