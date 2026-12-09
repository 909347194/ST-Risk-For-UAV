"""适应度评估 — 路径代价与航程 / deadline / 负载均衡约束"""

from __future__ import annotations

import numpy as np

from src.domain.models import UAV, Task
from src.algorithms.task_allocation._common import route_total_distance

from .config import (
    RANGE_PENALTY,
    DEADLINE_VIOLATION_PENALTY,
    LOAD_BALANCE_WEIGHT,
    ENERGY_INFEASIBLE_VIOLATION,
)
from .encoding import decode, compute_path_costs


def evaluate(
    cost_matrix: np.ndarray,
    n_uav: int,
    n_task: int,
    uav_max_ranges: list[float],
    individual: list[int],
    *,
    distance_matrix: np.ndarray | None = None,
    close_loop: bool = True,
) -> float:
    """基础适应度 = 总路径代价 + 超航程固定惩罚

    目标项用 ``cost_matrix``（含优先级权重），航程约束用 ``distance_matrix``
    （纯距离）——拿加权矩阵判航程会把 urgent 任务虚增 3 倍，误判成飞不到。
    """
    dm = distance_matrix if distance_matrix is not None else cost_matrix
    uav_task_dict = decode(cost_matrix, n_uav, n_task, individual)
    costs_dict = compute_path_costs(
        cost_matrix, n_uav, n_task, uav_task_dict, close_loop=close_loop
    )
    total_cost = 0.0
    for uav_id, seq in uav_task_dict.items():
        if not seq:
            continue
        seg_cost = sum(costs_dict[uav_id])
        route_dist = route_total_distance(dm, n_uav, n_task, uav_id, seq, close_loop=close_loop)
        if route_dist > uav_max_ranges[uav_id]:
            total_cost += seg_cost + RANGE_PENALTY  # 超航程惩罚
        else:
            total_cost += seg_cost
    return total_cost


def evaluate_constrained(
    cost_matrix: np.ndarray,
    n_uav: int,
    n_task: int,
    uavs: list[UAV],
    tasks: list[Task],
    uav_max_ranges: list[float],
    individual: list[int],
    alpha: float = 1.0,
    beta: float = 0.5,
    gamma: float = 1.0,
    penalty_weight: float = 500.0,
    *,
    plan_fn=None,            # Callable[[uav_idx, seq], RechargePlan | None] — 内部带缓存
    energy_enabled: bool = False,
    energy_per_meter: float = 0.1,
    distance_matrix: np.ndarray | None = None,
    close_loop: bool = True,
    payload_margin_ratio: float = 0.1,
) -> float:
    """约束感知适应度 (Zhao et al. 2012, Eq. 23)

    fitness = alpha·Σ(path_cost) + beta·max_flight_time
              + gamma·penalty_weight·Σ(constraint_violations)

    约束:
      1. 最大航程约束
      2. 任务 deadline 约束 (Task.time_limit)
      3. 负载均衡约束
    """
    dm = distance_matrix if distance_matrix is not None else cost_matrix
    uav_task_dict = decode(cost_matrix, n_uav, n_task, individual)
    costs_dict = compute_path_costs(
        cost_matrix, n_uav, n_task, uav_task_dict, close_loop=close_loop
    )
    total_path_cost = 0.0
    max_flight_time = 0.0
    violations = 0.0

    for uav_id, seq in uav_task_dict.items():
        if not seq:
            continue
        route_dist = route_total_distance(dm, n_uav, n_task, uav_id, seq, close_loop=close_loop)
        speed = uavs[uav_id].speed

        # 约束 4: 载荷（含余量）—— 两种分支都要判，否则 DE 会派超载/卡边
        total_payload = sum(tasks[tid].payload_weight for tid in seq)
        payload_limit = uavs[uav_id].max_payload * (1.0 - payload_margin_ratio)
        if total_payload > payload_limit:
            violations += (total_payload - payload_limit) / payload_limit

        if energy_enabled and plan_fn is not None:
            plan = plan_fn(uav_id, seq)
            if plan is not None:
                # 用真实时间(含充电)替换路径代价项(秒)
                total_path_cost += plan.total_time
                max_flight_time = max(max_flight_time, plan.total_time)
                # 时限口径 = 往返总时长（含返程与充电），路线内所有任务共用
                for tid in seq:
                    task = tasks[tid]
                    if task.time_limit is not None and plan.total_time > task.time_limit:
                        violations += DEADLINE_VIOLATION_PENALTY
            else:
                # 插站也修不好: 退回飞行时间 + 能量违反惩罚
                fallback = route_dist / speed if speed > 0 else 0.0
                total_path_cost += fallback
                max_flight_time = max(max_flight_time, fallback)
                violations += ENERGY_INFEASIBLE_VIOLATION
            continue
        total_path_cost += sum(costs_dict[uav_id])

        flight_time = route_dist / speed if speed > 0 else 0.0
        max_flight_time = max(max_flight_time, flight_time)

        # 约束 1: 最大航程（纯距离，含返程）
        max_range = uav_max_ranges[uav_id]
        if route_dist > max_range:
            violations += (route_dist - max_range) / max_range

    # 约束 2: 任务 deadline（往返总时长口径，energy 关闭时也要判）
    if not energy_enabled:
        for uav_id, seq in uav_task_dict.items():
            if not seq:
                continue
            route_dist = route_total_distance(dm, n_uav, n_task, uav_id, seq, close_loop=close_loop)
            speed = uavs[uav_id].speed
            flight_time = route_dist / speed if speed > 0 else 0.0
            for tid in seq:
                task = tasks[tid]
                if task.time_limit is not None and flight_time > task.time_limit:
                    violations += DEADLINE_VIOLATION_PENALTY

    # 约束 3: 负载均衡
    task_counts = [len(seq) for seq in uav_task_dict.values()]
    if task_counts:
        violations += float(np.var(task_counts)) * LOAD_BALANCE_WEIGHT

    fitness = (
        alpha * total_path_cost
        + beta * max_flight_time
        + gamma * penalty_weight * violations
    )
    return fitness
