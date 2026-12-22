"""④ 任务分配模块"""
from src.services.task_allocation.service import (  # noqa: F401
    allocate,
    allocate_auto,
    allocate_full,
    allocate_with_plans,
    build_sorties,
    build_unassigned_reasons,
    list_available_algorithms,
)
