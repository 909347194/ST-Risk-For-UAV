"""任务分配测试"""

import numpy as np
import pytest

from src.domain.models import UAV, Task, Position, ChargingStation
from src.domain.enums import TaskPriority
from src.services.task_allocation import allocate, allocate_with_plans
from src.algorithms.task_allocation.differential_evolution import DiscreteDESolver, de_allocate
from src.algorithms.task_allocation._common import derive_uav_ranges
from src.algorithms.task_allocation.clarke_wright import ClarkeWrightSolver, clarke_wright_allocate
from src.algorithms.task_allocation.hungarian import hungarian_allocate


def _make_uavs(n: int) -> list[UAV]:
    return [
        UAV(id=f"uav-{i}", position=Position(x=i * 10, y=0, z=0), speed=10.0, max_payload=5.0, battery=100.0)
        for i in range(n)
    ]


def _make_tasks(n: int) -> list[Task]:
    return [
        Task(id=f"task-{i}", position=Position(x=i * 10 + 5, y=20, z=0), payload_weight=1.0)
        for i in range(n)
    ]


def test_hungarian_basic():
    uavs = _make_uavs(3)
    tasks = _make_tasks(3)
    allocations, unassigned = allocate(uavs, tasks, algorithm="hungarian")
    assert len(allocations) == 3
    assert len(unassigned) == 0


def test_auction_basic():
    uavs = _make_uavs(3)
    tasks = _make_tasks(2)
    allocations, unassigned = allocate(uavs, tasks, algorithm="auction")
    assert len(allocations) == 2


def test_more_tasks_than_uavs():
    uavs = _make_uavs(2)
    tasks = _make_tasks(5)
    allocations, unassigned = allocate(uavs, tasks, algorithm="hungarian")
    assert len(allocations) == 2
    assert len(unassigned) == 3


def test_unknown_algorithm():
    from src.domain.exceptions import AlgorithmNotFoundError

    uavs = _make_uavs(1)
    tasks = _make_tasks(1)
    try:
        allocate(uavs, tasks, algorithm="nonexistent")
        assert False, "Should have raised AlgorithmNotFoundError"
    except AlgorithmNotFoundError:
        pass


# ── 差分进化 (DE) ──

def _de_uav(x: float, y: float, uid: str, battery: float = 1000.0, speed: float = 10.0) -> UAV:
    return UAV(id=uid, position=Position(x=x, y=y, z=0), speed=speed, max_payload=5.0, battery=battery)


def _de_task(x: float, y: float, tid: str, time_limit: float | None = None, priority: str = "low") -> Task:
    return Task(id=tid, position=Position(x=x, y=y, z=0), payload_weight=1.0, time_limit=time_limit, priority=TaskPriority(priority))


def test_de_cost_matrix():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(30, 0, "task-0", priority="low"), _de_task(60, 0, "task-1", priority="high")]
    solver = DiscreteDESolver(uavs, tasks, seed=0)
    assert solver.cost_matrix[0, 2] == pytest.approx(30.0)    # uav0→task0: 30 × 1.0
    assert solver.cost_matrix[0, 3] == pytest.approx(120.0)   # uav0→task1: 60 × 2.0
    assert solver.cost_matrix[1, 2] == pytest.approx(70.0)    # uav1→task0: 70 × 1.0


def test_de_decode_nearest_neighbor():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(50, 0, "task-0"), _de_task(90, 0, "task-1")]
    solver = DiscreteDESolver(uavs, tasks, seed=0)
    decoded = solver.decode([1, 1])  # 两个任务都给 uav1
    assert decoded[0] == []
    assert decoded[1] == [1, 0]  # 从 (100,0) 出发先到 90 再到 50


def test_de_compute_path_costs():
    uavs = [_de_uav(0, 0, "uav-0")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(30, 0, "task-1")]
    # 开环口径对照：闭环会多一段返程，闭环行为见 test_de_close_loop.py
    solver = DiscreteDESolver(uavs, tasks, seed=0, close_loop=False)
    costs = solver.compute_path_costs({0: [0, 1]})
    assert costs[0] == pytest.approx([10.0, 20.0])


def test_de_init_population():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    solver = DiscreteDESolver(uavs, tasks, pop_size=20, seed=0)
    pop = solver._init_population()
    assert pop.shape == (20, 3)
    assert ((pop >= 0) & (pop < 2)).all()


def test_de_adaptive_params():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0")]
    solver = DiscreteDESolver(uavs, tasks, generations=10, seed=0)
    F0, CR0 = solver._adaptive_params(0)
    assert F0 == pytest.approx(0.9)
    assert CR0 == pytest.approx(0.5)
    F9, CR9 = solver._adaptive_params(9)
    assert F9 == pytest.approx(0.36)
    assert CR9 == pytest.approx(0.9)


def test_de_repair():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0")]
    solver = DiscreteDESolver(uavs, tasks, seed=0)
    ind = np.array([-0.4, 0.4, 1.6, 2.9])
    assert solver._repair(ind).tolist() == [0, 0, 1, 1]


def test_de_crossover_copies_at_least_one_gene():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    solver = DiscreteDESolver(uavs, tasks, seed=0)
    target = solver._init_population()[0]
    mutant = target.astype(float) + 100.0  # 任何被复制的位都必然不同于 target
    trial = solver._crossover(target, mutant, 0)
    assert not np.array_equal(trial, target)


def test_de_crossover_preserves_fractional_genes():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    solver = DiscreteDESolver(uavs, tasks, seed=0)
    target = np.array([0, 0, 0])
    mutant = target.astype(float) + 0.6  # |mutant−target| < 1：旧实现会截断退化为 target
    trial = solver._crossover(target, mutant, 0)
    assert trial.dtype == float
    assert not np.array_equal(trial, target)  # j_rand 保证在连续空间成立


def test_de_evaluate_constrained_no_violation():
    uav = _de_uav(0, 0, "uav-0", battery=1000.0, speed=10.0)  # 默认航程 = 1000/0.1 = 10000
    task = _de_task(10, 0, "task-0")  # 无 time_limit
    solver = DiscreteDESolver([uav], [task], seed=0, close_loop=False)  # 开环对照
    fitness = solver.evaluate_constrained([0])
    # path_cost=10, flight_time=1.0, 违反量=0（单机 var=0）
    assert fitness == pytest.approx(10.0 + 0.5 * 1.0)  # 10.5


def test_de_evaluate_range_violation():
    uav = _de_uav(0, 0, "uav-0", battery=1000.0, speed=10.0)
    task = _de_task(10, 0, "task-0")
    solver = DiscreteDESolver([uav], [task], uav_max_ranges=[5.0], seed=0, close_loop=False)
    fitness = solver.evaluate_constrained([0])
    # 违反量 = (10-5)/5 = 1.0
    assert fitness == pytest.approx(10.0 + 0.5 + 500.0 * 1.0)  # 510.5


def test_de_evaluate_deadline_violation():
    uav = _de_uav(0, 0, "uav-0", battery=1000.0, speed=10.0)
    task = _de_task(10, 0, "task-0", time_limit=0.5)
    solver = DiscreteDESolver([uav], [task], seed=0, close_loop=False)  # 开环对照
    fitness = solver.evaluate_constrained([0])
    # flight_time=1.0 > 0.5 → 违反量 0.5
    assert fitness == pytest.approx(10.0 + 0.5 + 500.0 * 0.5)  # 260.5


def test_de_evaluate_basic_prefers_shorter_path():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(5, 0, "task-0"), _de_task(105, 0, "task-1")]
    solver = DiscreteDESolver(uavs, tasks, seed=0)
    optimal = solver.evaluate([0, 1])   # 各自就近
    crossed = solver.evaluate([1, 0])   # 交叉远飞
    assert optimal < crossed


def test_de_find_convergence():
    assert DiscreteDESolver._find_convergence([1.0, 1.0, 1.0, 1.0, 1.0, 1.0]) == 0
    assert DiscreteDESolver._find_convergence([0.0, 0.1, 0.2, 0.3, 0.4, 0.5]) == 5


def test_de_solve_covers_tasks_and_stats():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    solver = DiscreteDESolver(uavs, tasks, pop_size=20, generations=30, seed=0)
    allocation, stats = solver.solve()
    assigned = sorted(t for seq in allocation.values() for t in seq)
    assert assigned == [0, 1, 2]
    assert set(allocation.keys()) == {0, 1}
    assert stats["algorithm"] == "de"
    assert stats["convergence_gen"] <= stats["total_generations"]
    assert len(stats["history_min"]) == stats["total_generations"] + 1
    assert stats["time_seconds"] >= 0
    assert stats["best_cost"] > 0


def test_de_solve_seed_reproducible():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    s1 = DiscreteDESolver(uavs, tasks, seed=42)
    s2 = DiscreteDESolver(uavs, tasks, seed=42)
    a1, _ = s1.solve()
    a2, _ = s2.solve()
    assert a1 == a2


def test_de_basic():
    uavs = _make_uavs(2)
    tasks = _make_tasks(3)
    allocations, unassigned, _plans = de_allocate(uavs, tasks, seed=42, pop_size=20, generations=30)
    assert unassigned == []
    pairs = {(a.uav_id, a.task_id) for a in allocations}
    assert len(pairs) == 3  # 全分配、无重复对
    assert all(a.estimated_cost >= 0 for a in allocations)


def test_de_empty_inputs():
    uavs = [_de_uav(0, 0, "uav-0")]
    task = _de_task(10, 0, "task-0")
    allocations, unassigned, _plans = de_allocate([], [task])
    assert allocations == [] and unassigned == ["task-0"]
    allocations, unassigned, _plans = de_allocate(uavs, [])
    assert allocations == [] and unassigned == []


def test_de_ignores_unknown_kwargs():
    uavs = _make_uavs(2)
    tasks = _make_tasks(2)
    allocations, _, _ = de_allocate(uavs, tasks, seed=0, unknown_thing=123)
    assert len(allocations) == 2


def test_de_cluster_reasonable():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [
        _de_task(5, 5, "task-0"),
        _de_task(-5, 5, "task-1"),
        _de_task(105, 5, "task-2"),
        _de_task(95, 5, "task-3"),
    ]
    allocations, unassigned, _plans = de_allocate(uavs, tasks, pop_size=40, generations=100, seed=0)
    assert unassigned == []
    by_task = {a.task_id: a.uav_id for a in allocations}
    assert by_task["task-0"] == "uav-0"
    assert by_task["task-1"] == "uav-0"
    assert by_task["task-2"] == "uav-1"
    assert by_task["task-3"] == "uav-1"


def test_de_seed_reproducible():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    a1, _, _ = de_allocate(uavs, tasks, seed=42)
    a2, _, _ = de_allocate(uavs, tasks, seed=42)
    key = lambda a: sorted((x.uav_id, x.task_id, x.estimated_cost) for x in a)
    assert key(a1) == key(a2)


def test_de_via_service():
    uavs = _make_uavs(2)
    tasks = _make_tasks(3)
    allocations, unassigned = allocate(uavs, tasks, algorithm="de", params={"seed": 0, "pop_size": 10, "generations": 10})
    assert len(allocations) == 3
    assert unassigned == []


def test_de_listed_in_algorithms():
    from src.services import task_allocation as service
    names = [a["name"] for a in service.list_available_algorithms()]
    assert "de" in names


def test_de_invalid_params_raise():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0")]
    with pytest.raises(ValueError):
        DiscreteDESolver(uavs, tasks, pop_size=3)
    with pytest.raises(ValueError):
        DiscreteDESolver(uavs, tasks, uav_max_ranges=[100.0])  # 长度 1 ≠ N_uav 2
    with pytest.raises(ValueError):
        DiscreteDESolver(uavs, tasks, uav_max_ranges=[0.0, 100.0])
    with pytest.raises(ValueError):
        DiscreteDESolver(uavs, tasks, heuristic_ratio=1.5)


def test_common_derive_uav_ranges():
    uavs = [_de_uav(0, 0, "uav-0", battery=1000.0)]
    assert derive_uav_ranges(uavs) == pytest.approx([10000.0])
    assert derive_uav_ranges(uavs, uav_max_ranges=[5.0]) == pytest.approx([5.0])
    assert derive_uav_ranges(uavs, energy_per_meter=0.0) == [float("inf")]
    with pytest.raises(ValueError):
        derive_uav_ranges(uavs, uav_max_ranges=[1.0, 2.0])
    with pytest.raises(ValueError):
        derive_uav_ranges(uavs, uav_max_ranges=[0.0])


# ── Clarke-Wright (CW) ──

def test_cw_basic():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    solver = ClarkeWrightSolver(uavs, tasks)
    routes = solver.solve()
    assigned = sorted(t for route_list in routes.values() for route in route_list for t in route)
    assert assigned == [0, 1, 2]  # 全部分配且无重复


def test_cw_savings_merge():
    uavs = [_de_uav(0, 0, "uav-0")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(20, 0, "task-1")]
    # 共线同向: 节约值 10+20-10=20 > 0，合并为 [0, 1]
    solver = ClarkeWrightSolver(uavs, tasks)
    routes = solver.solve()
    assert routes[0] == [[0, 1]]


def test_cw_payload_capacity():
    uav = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0, max_payload=5.0, battery=1000.0)
    t0 = Task(id="task-0", position=Position(x=10, y=0, z=0), payload_weight=3.0)
    t1 = Task(id="task-1", position=Position(x=20, y=0, z=0), payload_weight=3.0)
    solver = ClarkeWrightSolver([uav], [t0, t1])
    routes = solver.solve()
    assert len(routes[0]) == 2  # 载荷 3+3 > 5 阻止合并，保持两条独立路线


def test_cw_range_capacity():
    uav = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0, max_payload=5.0, battery=1000.0)
    t0 = Task(id="task-0", position=Position(x=100, y=0, z=0), payload_weight=1.0)
    t1 = Task(id="task-1", position=Position(x=200, y=0, z=0), payload_weight=1.0)
    solver = ClarkeWrightSolver([uav], [t0, t1], uav_max_ranges=[150.0])
    routes = solver.solve()
    assert len(routes[0]) == 2  # 合并后航程 200 > 150 阻止合并


def test_cw_to_individual():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    solver = ClarkeWrightSolver(uavs, tasks)
    ind = solver.to_individual()
    assert len(ind) == 3
    assert ind[0] == 0  # task-0 距 uav-0 最近
    assert ind[1] == 1  # task-1 距 uav-1 最近
    assert ind[2] == 0  # task-2 与两机等距，取 argmin 第一个


def test_cw_order_preserved():
    uavs = [_de_uav(0, 0, "uav-0")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(20, 0, "task-1")]
    allocations, unassigned, _plans = clarke_wright_allocate(uavs, tasks)
    assert [a.task_id for a in allocations] == ["task-0", "task-1"]  # CW 访问顺序保留
    assert unassigned == []


def test_cw_empty_inputs():
    uavs = [_de_uav(0, 0, "uav-0")]
    task = _de_task(10, 0, "task-0")
    allocations, unassigned, _plans = clarke_wright_allocate([], [task])
    assert allocations == [] and unassigned == ["task-0"]
    allocations, unassigned, _plans = clarke_wright_allocate(uavs, [])
    assert allocations == [] and unassigned == []


def test_cw_via_service():
    uavs = _make_uavs(2)
    tasks = _make_tasks(3)
    allocations, unassigned = allocate(uavs, tasks, algorithm="cw")
    assert len(allocations) == 3
    assert unassigned == []


def test_cw_listed_in_algorithms():
    from src.services import task_allocation as service
    names = [a["name"] for a in service.list_available_algorithms()]
    assert "cw" in names


def test_de_warm_start_seeds_population():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    ws = [0, 1, 1]
    solver = DiscreteDESolver(uavs, tasks, warm_start=ws, seed=0)
    pop = solver._init_population()
    assert pop[0].tolist() == ws
    assert pop.shape == (solver.pop_size, 3)


def test_de_warm_start_best_not_worse():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    ws = [0, 1, 1]
    solver = DiscreteDESolver(uavs, tasks, warm_start=ws, pop_size=20, generations=30, seed=0)
    _, stats = solver.solve()
    ws_fitness = solver.evaluate_constrained(ws)
    assert stats["best_cost"] <= ws_fitness + 1e-9  # 精英保留: 历史最优 ≤ 初始个体适应度


def test_de_warm_start_invalid():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1"), _de_task(50, 0, "task-2")]
    with pytest.raises(ValueError):
        DiscreteDESolver(uavs, tasks, warm_start=[0, 1])  # 长度错
    with pytest.raises(ValueError):
        DiscreteDESolver(uavs, tasks, warm_start=[0, 5, 1])  # 值域错


def test_de_allocate_accepts_warm_start():
    uavs = _make_uavs(2)
    tasks = _make_tasks(3)
    ws = [0, 1, 0]
    allocations, unassigned, _plans = de_allocate(
        uavs, tasks, warm_start=ws, pop_size=10, generations=10, seed=0
    )
    assert len(allocations) == 3
    assert unassigned == []


def test_cw_rebalance_range():
    uavs = [
        _de_uav(0, 0, "uav-0"),
        _de_uav(100, 0, "uav-1"),
        _de_uav(0, 100, "uav-2"),
    ]
    tasks = [
        _de_task(30, 0, "task-0", priority="low"),
        _de_task(45, 0, "task-1", priority="low"),
    ]
    # 两任务都最近 uav-0（30<70、45<55）；uav-0 航程 40：
    # 合并 [0,1] 总航程 45 > 40 被拒；修复把 t1（单点 45 > 40 也超）移交给
    # 代价增量最小的 uav-1（55）而非 uav-2（≈110）
    # 开环口径对照：闭环后往返翻倍，uav-0（航程 40）连单点 30 m 都回不来，
    # 两个任务都会移交。闭环行为见 test_cw_close_loop.py
    solver = ClarkeWrightSolver(uavs, tasks, uav_max_ranges=[40.0, 1000.0, 1000.0], close_loop=False)
    routes = solver.solve()
    flat0 = [t for route in routes[0] for t in route]
    flat1 = [t for route in routes[1] for t in route]
    assert flat0 == [0]
    assert flat1 == [1]


def test_cw_rebalance_payload():
    uav0 = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0, max_payload=5.0, battery=1000.0)
    uav1 = UAV(id="uav-1", position=Position(x=100, y=0, z=0), speed=10.0, max_payload=10.0, battery=1000.0)
    t0 = Task(id="task-0", position=Position(x=10, y=0, z=0), payload_weight=3.0)
    t1 = Task(id="task-1", position=Position(x=20, y=0, z=0), payload_weight=3.0)
    # 两任务都最近 uav-0；总载荷 6 > 5 超容 → t1 移交给 uav-1
    solver = ClarkeWrightSolver([uav0, uav1], [t0, t1])
    routes = solver.solve()
    flat0 = [t for route in routes[0] for t in route]
    flat1 = [t for route in routes[1] for t in route]
    assert flat0 == [0]
    assert flat1 == [1]


def test_cw_rebalance_no_target():
    uav = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0, max_payload=5.0, battery=1000.0)
    t0 = Task(id="task-0", position=Position(x=10, y=0, z=0), payload_weight=3.0)
    t1 = Task(id="task-1", position=Position(x=20, y=0, z=0), payload_weight=3.0)
    # 单机、无人可接 → 保持原位、正常返回（无死循环）
    solver = ClarkeWrightSolver([uav], [t0, t1])
    routes = solver.solve()
    assigned = sorted(t for route_list in routes.values() for route in route_list for t in route)
    assert assigned == [0, 1]
    assert len(routes[0]) == 2


# ── 距离 / 能耗矩阵 ──

def test_build_distance_matrix_includes_stations():
    from src.algorithms.task_allocation._common import (
        build_distance_matrix,
        build_energy_matrix,
    )

    uavs = [_de_uav(0, 0, "uav-0")]
    tasks = [_de_task(3, 4, "task-0")]
    stations = [ChargingStation(id="S", position=Position(x=0, y=4, z=0), power=700.0)]
    d = build_distance_matrix(uavs, tasks, stations)
    assert d.shape == (3, 3)
    assert d[0, 1] == pytest.approx(5.0)     # uav→task
    assert d[0, 2] == pytest.approx(4.0)     # uav→station
    assert d[1, 2] == pytest.approx(3.0)     # task→station
    assert d[1, 0] == pytest.approx(5.0)     # 对称
    e = build_energy_matrix(uavs, tasks, stations, energy_per_meter=0.1)
    assert e[0, 1] == pytest.approx(0.5)
    # 不带站时与旧行为一致(不含权重)
    d2 = build_distance_matrix(uavs, tasks)
    assert d2.shape == (2, 2) and d2[0, 1] == pytest.approx(5.0)


# ── CW 能量嵌入 ──

def _cw_station(x: float, y: float, sid: str = "S") -> ChargingStation:
    return ChargingStation(id=sid, position=Position(x=x, y=y, z=0), power=700.0)


def test_cw_with_stations_merges_and_charges():
    # 1 机 B=100, T1(400,0)、T2(1000,0): 直飞 T2 后电量 0 < σ;
    # 站 S(450,0) 使合并可行: T1→S→T2, 充 45, 总时间 ≈ 331.43s
    uav = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0,
              max_payload=5.0, battery=100.0)
    t0 = Task(id="task-0", position=Position(x=400, y=0, z=0), payload_weight=1.0, priority="low")
    t1 = Task(id="task-1", position=Position(x=1000, y=0, z=0), payload_weight=1.0, priority="low")
    allocations, unassigned, plans = clarke_wright_allocate(
        [uav], [t0, t1], stations=[_cw_station(450, 0)], sigma=10.0,
        close_loop=False,   # 开环口径对照：B=100 跑不完 T1(400)→T2(1000)→回程 2000 m
    )
    assert unassigned == []
    assert len(allocations) == 2
    assert len(plans) == 1
    p = plans[0]
    assert p.uav_id == "uav-0" and p.feasible is True
    assert len(p.charges) == 1
    assert p.charges[0].station_id == "S"
    assert p.charges[0].charge_wh == pytest.approx(45.0)
    assert p.total_time == pytest.approx(331.4286, rel=1e-3)


def test_cw_energy_repair_hands_off_unreachable():
    # uav-0 电池 50 够不到 T(800,0), 站也够不到 → 移交给能量余量大的 uav-1
    uav0 = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0,
               max_payload=5.0, battery=50.0)
    uav1 = UAV(id="uav-1", position=Position(x=2000, y=0, z=0), speed=10.0,
               max_payload=5.0, battery=1000.0)
    t0 = Task(id="task-0", position=Position(x=800, y=0, z=0), payload_weight=1.0)
    # uav_max_ranges 显式放宽, 避免 capacity.rebalance 抢在能量修复前移走任务
    solver = ClarkeWrightSolver(
        [uav0, uav1], [t0], stations=[_cw_station(0, 1000)], sigma=10.0,
        uav_max_ranges=[5000.0, 100000.0],
    )
    routes = solver.solve()
    plans = solver.build_recharge_plans(routes)
    assert routes[0] == []            # 任务已移出 uav-0
    assert routes[1] == [[0]]         # 移交给 uav-1
    assert len(plans) == 1
    assert plans[0].uav_id == "uav-1" and plans[0].feasible is True


def test_cw_energy_infeasible_marked_in_plan():
    # 单机、站不可达 → 任务保留, plan.feasible=False
    uav = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0,
              max_payload=5.0, battery=50.0)
    t0 = Task(id="task-0", position=Position(x=800, y=0, z=0), payload_weight=1.0)
    allocations, unassigned, plans = clarke_wright_allocate(
        [uav], [t0], stations=[_cw_station(0, 1000)], sigma=10.0
    )
    assert unassigned == [] and len(allocations) == 1  # 任务保留
    assert len(plans) == 1
    assert plans[0].feasible is False


def test_cw_without_stations_returns_empty_plans():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    allocations, unassigned, plans = clarke_wright_allocate(uavs, tasks)
    assert len(allocations) == 2 and unassigned == []
    assert plans == []


def test_cw_invalid_energy_strategy_raises():
    uavs = [_de_uav(0, 0, "uav-0")]
    tasks = [_de_task(10, 0, "task-0")]
    with pytest.raises(ValueError):
        ClarkeWrightSolver(uavs, tasks, stations=[_cw_station(50, 0)], energy_strategy="bogus")


def test_cw_energy_repair_respects_payload_capacity():
    # uav-0 电池 50 够不到 T_a(800,0), 站也够不到; uav-1 能量有余,
    # 但载荷 3+3=6 > 5 → 容量检查拒绝移交, 任务各自保留
    uav0 = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0,
               max_payload=5.0, battery=50.0)
    uav1 = UAV(id="uav-1", position=Position(x=2000, y=0, z=0), speed=10.0,
               max_payload=5.0, battery=1000.0)
    t_a = Task(id="task-a", position=Position(x=800, y=0, z=0), payload_weight=3.0)
    t_b = Task(id="task-b", position=Position(x=2100, y=0, z=0), payload_weight=3.0)
    solver = ClarkeWrightSolver(
        [uav0, uav1], [t_a, t_b], stations=[_cw_station(0, 1000)], sigma=10.0,
        uav_max_ranges=[5000.0, 100000.0],
    )
    routes = solver.solve()
    plans = solver.build_recharge_plans(routes)
    assert routes[0] == [[0]] and routes[1] == [[1]]  # 无移交
    assert plans[0].feasible is False and plans[0].uav_id == "uav-0"
    assert plans[1].feasible is True and plans[1].uav_id == "uav-1"


def test_cw_allocate_plans_match_allocations_after_handoff():
    # 移交场景经 clarke_wright_allocate: 分配与计划归属一致 (均为 uav-1)
    uav0 = UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0,
               max_payload=5.0, battery=50.0)
    uav1 = UAV(id="uav-1", position=Position(x=2000, y=0, z=0), speed=10.0,
               max_payload=5.0, battery=1000.0)
    t0 = Task(id="task-0", position=Position(x=800, y=0, z=0), payload_weight=1.0)
    allocations, unassigned, plans = clarke_wright_allocate(
        [uav0, uav1], [t0], stations=[_cw_station(0, 1000)], sigma=10.0,
        uav_max_ranges=[5000.0, 100000.0],
    )
    assert unassigned == [] and len(allocations) == 1
    assert allocations[0].uav_id == "uav-1" == plans[0].uav_id
    assert len(plans) == 1 and plans[0].feasible is True


# ── DE 能量嵌入 ──

def test_de_with_stations_returns_plans():
    uavs = [
        _de_uav(0, 0, "uav-0", battery=100.0),
        _de_uav(100, 0, "uav-1", battery=100.0),
    ]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    stations = [ChargingStation(id="S", position=Position(x=50, y=0, z=0), power=700.0)]
    allocations, unassigned, plans = de_allocate(
        uavs, tasks, stations=stations, sigma=10.0,
        pop_size=10, generations=5, seed=0,
    )
    assert unassigned == [] and len(allocations) == 2
    assert len(plans) == 2  # 每机一条
    for p in plans:
        assert p.uav_id in ("uav-0", "uav-1")
        assert p.feasible is True
        assert p.total_time > 0


def test_de_fitness_with_energy_uses_real_time():
    # 1 机 1 任务, 距离 10m → 能耗 1Wh; 直飞到达电量 99 ≥ σ=10 → DP 取直飞
    # (绕站 S 需充 5Wh, 耗时 5+25.71+4=34.71s > 直飞 10m/10m/s=1s)
    # fitness = α·Σt + β·max_t + γ·500·violations = 1×1.0 + 0.5×1.0 + 0 = 1.5
    uavs = [_de_uav(0, 0, "uav-0", battery=100.0)]
    tasks = [_de_task(10, 0, "task-0")]
    stations = [ChargingStation(id="S", position=Position(x=50, y=0, z=0), power=700.0)]
    solver = DiscreteDESolver(uavs, tasks, stations=stations, sigma=10.0, seed=0, close_loop=False)
    f = solver.evaluate_constrained([0])
    assert f == pytest.approx(1.5)


def test_de_without_stations_returns_empty_plans():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    allocations, unassigned, plans = de_allocate(uavs, tasks, seed=0, pop_size=10, generations=5)
    assert len(allocations) == 2 and unassigned == []
    assert plans == []


def test_de_fitness_energy_with_charging_stop():
    # 直飞不可行(15−10=5 < σ=10) → DP 插站 S 充 5 → 总时间 10 + 5×3600/700 = 35.714…
    # fitness = α·t + β·t = 1.5 × 35.714285714285715
    uavs = [UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0,
                max_payload=5.0, battery=15.0)]
    tasks = [_de_task(100, 0, "task-0")]
    stations = [ChargingStation(id="S", position=Position(x=50, y=0, z=0), power=700.0)]
    solver = DiscreteDESolver(uavs, tasks, stations=stations, sigma=10.0, seed=0, close_loop=False)
    f = solver.evaluate_constrained([0])
    assert f == pytest.approx(53.57142857142857)


def test_de_fitness_energy_deadline_uses_real_arrival_time():
    # 同上场景, 任务 time_limit=30 < 真实到达时刻 35.714… → deadline 违反 +0.5
    # fitness = 53.571… + γ·penalty_weight·0.5 = 53.571… + 250 = 303.571…
    uavs = [UAV(id="uav-0", position=Position(x=0, y=0, z=0), speed=10.0,
                max_payload=5.0, battery=15.0)]
    tasks = [_de_task(100, 0, "task-0", time_limit=30.0)]
    stations = [ChargingStation(id="S", position=Position(x=50, y=0, z=0), power=700.0)]
    solver = DiscreteDESolver(uavs, tasks, stations=stations, sigma=10.0, seed=0, close_loop=False)
    f = solver.evaluate_constrained([0])
    assert f == pytest.approx(303.5714285714286)


def test_de_invalid_energy_strategy_raises():
    uavs = [_de_uav(0, 0, "uav-0")]
    tasks = [_de_task(10, 0, "task-0")]
    with pytest.raises(ValueError):
        DiscreteDESolver(
            uavs, tasks,
            stations=[ChargingStation(id="S", position=Position(x=5, y=0, z=0), power=700.0)],
            energy_strategy="bogus",
        )


# ── 服务级参数透传 ──

def test_service_params_sigma_flows_through():
    # 判别几何: 电池 115Wh, 任务在 (1000,0) → 直飞能耗 100Wh, 到达电量 15Wh。
    # params sigma=20 → 15 < 20 触发充电: 绕站 S(500,0)(uav→S 50Wh)充 50 至满,
    # 离站段 50Wh, 到站 65 ≥ 20 → 可行且带 1 次充电;
    # 旧实现 params sigma 被顶层 None 覆盖 → σ 退化 0.1×115=11.5, 15 ≥ 11.5 不充电。
    # 断言充电事件存在即证明 params["sigma"]=20 真正到达求解器。
    uav = _de_uav(0, 0, "uav-0", battery=115.0)
    task = _de_task(1000, 0, "task-0")
    allocations, unassigned, plans = allocate_with_plans(
        [uav], [task], algorithm="cw",
        params={"sigma": 20.0, "close_loop": False},   # 开环对照：B=115 跑不完往返 2000 m
        stations=[ChargingStation(id="S", position=Position(x=500, y=0, z=0), power=700.0)],
    )
    assert unassigned == [] and len(allocations) == 1
    assert len(plans) == 1
    p = plans[0]
    assert p.feasible is True
    assert len(p.charges) == 1
    assert p.charges[0].station_id == "S"
    assert p.charges[0].charge_wh == pytest.approx(50.0)


# ── API 级:stations / recharge_plans / 400 ──

import asyncio

from httpx import ASGITransport, AsyncClient
from src.main import app


def _api_allocate(payload: dict):
    async def _call():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/api/v1/tasks/allocate", json=payload)
    return asyncio.run(_call())


def test_allocate_api_with_stations_returns_recharge_plans():
    payload = {
        "uavs": [
            {"id": "uav-1", "position": {"x": 0, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
        ],
        "tasks": [
            {"id": "task-1", "position": {"x": 400, "y": 0, "z": 0},
             "priority": "high", "payload_weight": 1.0},
        ],
        "algorithm": "cw",
        "stations": [
            {"id": "S", "position": {"x": 200, "y": 0, "z": 0}, "power": 700.0},
        ],
        "sigma": 10.0,
    }
    r = _api_allocate(payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["algorithm_used"] == "cw"
    assert len(body["recharge_plans"]) >= 1
    p = body["recharge_plans"][0]
    assert p["uav_id"] == "uav-1" and p["feasible"] is True
    assert "charges" in p and "total_time" in p and "total_energy" in p


def test_allocate_api_without_stations_backward_compatible():
    payload = {
        "uavs": [
            {"id": "uav-1", "position": {"x": 0, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
        ],
        "tasks": [
            {"id": "task-1", "position": {"x": 400, "y": 0, "z": 0},
             "priority": "high", "payload_weight": 1.0},
        ],
        "algorithm": "cw",
    }
    r = _api_allocate(payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["recharge_plans"] == []


def test_allocate_api_invalid_param_returns_400():
    payload = {
        "uavs": [
            {"id": "uav-1", "position": {"x": 0, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
        ],
        "tasks": [
            {"id": "task-1", "position": {"x": 400, "y": 0, "z": 0},
             "priority": "high", "payload_weight": 1.0},
        ],
        "algorithm": "cw",
        "params": {"uav_max_ranges": [60.0, 60.0]},  # 长度 ≠ UAV 数
    }
    r = _api_allocate(payload)
    assert r.status_code == 400, r.text


def test_allocate_api_invalid_energy_strategy_returns_400():
    # 非法 energy_strategy 经服务层 _resolve_strategy 抛 ValueError → 端点映射 400
    payload = {
        "uavs": [
            {"id": "uav-1", "position": {"x": 0, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
        ],
        "tasks": [
            {"id": "task-1", "position": {"x": 400, "y": 0, "z": 0},
             "priority": "high", "payload_weight": 1.0},
        ],
        "algorithm": "cw",
        "energy_strategy": "bogus",
    }
    r = _api_allocate(payload)
    assert r.status_code == 400, r.text


# ── hungarian 外部代价矩阵注入(统筹器能力预过滤用) ──

def test_hungarian_accepts_injected_cost_matrix():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    matrix = [
        [1.0, 1000.0],   # uav-0 必须去 task-0
        [1000.0, 1.0],   # uav-1 必须去 task-1
    ]
    allocations, unassigned = hungarian_allocate(uavs, tasks, cost_matrix=matrix)
    by_task = {a.task_id: a.uav_id for a in allocations}
    assert by_task == {"task-0": "uav-0", "task-1": "uav-1"}
    assert unassigned == []


def test_hungarian_injected_matrix_inf_pair_avoided():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    matrix = [
        [10.0, float("inf")],  # uav-0 不可达 task-1
        [100.0, 10.0],
    ]
    allocations, unassigned = hungarian_allocate(uavs, tasks, cost_matrix=matrix)
    by_task = {a.task_id: a.uav_id for a in allocations}
    assert by_task == {"task-0": "uav-0", "task-1": "uav-1"}  # INF 对(uav-0,task-1)被避开


def test_hungarian_injected_matrix_overrides_distance_optimum():
    # 位置上距离最优是 uav-0→task-1 / uav-1→task-0(代价 20 优于对角线 180),
    # 注入矩阵强制对角线(反对角线 INF)→ 结果必须来自注入矩阵而非自建矩阵
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(90, 0, "task-0"), _de_task(10, 0, "task-1")]
    matrix = [
        [10.0, float("inf")],  # uav-0 只能去 task-0
        [float("inf"), 10.0],  # uav-1 只能去 task-1
    ]
    allocations, unassigned = hungarian_allocate(uavs, tasks, cost_matrix=matrix)
    by_task = {a.task_id: a.uav_id for a in allocations}
    assert by_task == {"task-0": "uav-0", "task-1": "uav-1"}
    assert unassigned == []


def test_hungarian_injected_matrix_invalid_shape_raises():
    uavs = [_de_uav(0, 0, "uav-0"), _de_uav(100, 0, "uav-1")]
    tasks = [_de_task(10, 0, "task-0"), _de_task(90, 0, "task-1")]
    with pytest.raises(ValueError, match="cost_matrix"):
        hungarian_allocate(uavs, tasks, cost_matrix=[[1.0, 2.0]])  # 行数 1 ≠ UAV 数 2
    with pytest.raises(ValueError, match="cost_matrix"):
        hungarian_allocate(uavs, tasks, cost_matrix=[[1.0], [2.0]])  # 列数 1 ≠ 任务数 2
    with pytest.raises(ValueError, match="cost_matrix"):
        hungarian_allocate(uavs, tasks, cost_matrix=[[1.0, "a"], [2.0, 3.0]])  # 非数值元素


def test_allocate_api_invalid_cost_matrix_returns_400():
    payload = {
        "uavs": [
            {"id": "uav-1", "position": {"x": 0, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
            {"id": "uav-2", "position": {"x": 100, "y": 0, "z": 0}, "speed": 10.0,
             "max_payload": 5.0, "battery": 100.0, "status": "idle"},
        ],
        "tasks": [
            {"id": "task-1", "position": {"x": 400, "y": 0, "z": 0},
             "priority": "high", "payload_weight": 1.0},
            {"id": "task-2", "position": {"x": 900, "y": 0, "z": 0},
             "priority": "low", "payload_weight": 1.0},
        ],
        "algorithm": "hungarian",
        "params": {"cost_matrix": [[1.0, 2.0]]},  # 1 行,2 UAV → 形状非法
    }
    r = _api_allocate(payload)
    assert r.status_code == 400, r.text
