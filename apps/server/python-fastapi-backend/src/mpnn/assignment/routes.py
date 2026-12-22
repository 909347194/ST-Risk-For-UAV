"""Score a fleet once, then match one additional stop per aircraft per round."""

from math import isfinite

import numpy as np

from src.domain.models import TaskAllocation
from src.mpnn.assignment.hungarian import HungarianSolver
from src.mpnn.pipeline import MPNNPipeline, PipelineOptions
from src.utils.utils import distance


def _limited_pairs(solver, scores, mask, limit):
    """Maximum-cardinality, then maximum-utility matching with at most limit pairs."""
    n, m = mask.shape
    if not limit or not mask.any():
        return []
    if limit >= min(n, m):
        return solver.solve(scores, mask)[0]
    # On the shorter side, reserve min(n,m)-limit matches for dummy columns.
    # Real scores are scaled to [-1,1] so discarding a dummy can never pay off.
    if n > m:
        return [(i, j) for j, i in _limited_pairs(solver, scores.T, mask.T, limit)]
    scale = max(1.0, float(np.max(np.abs(scores[mask]))))
    padded = np.pad(
        scores.astype(float) / scale,
        ((0, 0), (0, n - limit)),
        constant_values=2 * n + 1,
    )
    valid = np.pad(mask, ((0, 0), (0, n - limit)), constant_values=True)
    return [(i, j) for i, j in solver.solve(padded, valid)[0] if j < m]


def dispatch(uavs, tasks, *, multi, params=None, sigma=None, require_all_uavs=False):
    if len({u.id for u in uavs}) != len(uavs) or len({t.id for t in tasks}) != len(
        tasks
    ):
        raise ValueError("无人机和任务 ID 必须各自唯一")
    requested = (params or {}).get("fleet_size")
    if requested is not None and (type(requested) is not int or requested < 1):
        raise ValueError("fleet_size 必须是正整数")
    limit = min(len(uavs), requested or len(uavs))
    spread = requested is not None or require_all_uavs
    options = PipelineOptions.from_params(dict(params or {}))
    options.engine = "mpnn"
    pipeline = MPNNPipeline(options=options)
    cfg = pipeline.config
    epm = float((params or {}).get("energy_per_meter", cfg.energy_per_meter_wh))
    if not isfinite(epm) or epm <= 0:
        raise ValueError("energy_per_meter 必须为正数")
    graph, pred = pipeline.score(uavs, tasks)
    mask = graph.feasible.copy()
    for i, u in enumerate(uavs):
        if u.status.value != "idle":
            mask[i, :] = False
            for j in range(len(tasks)):
                graph.infeasible_reasons[i, j] = ("STATUS_UNAVAILABLE",)
    routes = [[] for _ in uavs]
    pending = set(range(len(tasks)))
    solver = HungarianSolver()

    def insertion(i, j):
        u, t = uavs[i], tasks[j]
        route = routes[i]
        if (
            sum(tasks[k].payload_weight for k in route) + t.payload_weight
            > u.max_payload + 1e-9
        ):
            return None
        # Keep the model's pairwise safety margin on top of physical route costs.
        stops = [*route, j]
        extra_wh = max(
            0.0,
            max(
                float(pred.energy_wh[i, k] - graph.costs.energy_wh[i, k]) for k in stops
            ),
        )
        budget = u.battery - max(sigma or 0.0, cfg.min_battery_reserve * u.battery)
        points = [u.position, *(tasks[k].position for k in route), u.position]
        legs = [distance(a, b) for a, b in zip(points, points[1:])]
        length = sum(legs)
        best = None
        for pos, leg in enumerate(legs):
            delta = (
                distance(points[pos], t.position)
                + distance(t.position, points[pos + 1])
                - leg
            )
            total = length + delta
            if total * epm + extra_wh > budget or total > cfg.refs.distance_m * 4:
                continue
            # time_limit in this model includes the return to base.
            if any(
                tasks[k].time_limit is not None
                and total / u.speed
                + max(0.0, float(pred.duration_s[i, k] - graph.costs.duration_s[i, k]))
                > tasks[k].time_limit
                for k in stops
            ):
                continue
            if best is None or delta < best[0]:
                best = (delta, pos)
        return best

    # Reserve complete crews before ordinary matches. Never publish partial crews.
    shared = [j for j in pending if tasks[j].required_uavs > 1]
    if shared and not multi:
        raise ValueError("required_uavs > 1 需要 auto 或 mpnn_multi")
    for j in sorted(
        shared, key=lambda j: (int(mask[:, j].sum()) - tasks[j].required_uavs, j)
    ):
        choices = []
        for i, route in enumerate(routes):
            if mask[i, j]:
                choice = insertion(i, j)
                if choice is not None:
                    delta, pos = choice
                    utility = (
                        float(pred.utility[i, j])
                        - cfg.weights.energy * delta * epm / cfg.refs.energy_wh
                    )
                    choices.append((-utility, i, pos))
        needed = tasks[j].required_uavs
        spare = limit - sum(bool(route) for route in routes)
        crew = []
        choices.sort(key=lambda c: (spread and bool(routes[c[1]]), c[0], c[1]))
        for choice in choices:
            if not routes[choice[1]]:
                if spare == 0:
                    continue
                spare -= 1
            crew.append(choice)
            if len(crew) == needed:
                break
        if len(crew) == needed:
            for _, i, pos in crew:
                routes[i].insert(pos, j)
            pending.remove(j)
        mask[:, j] = False

    while pending:
        choices = {}
        scores = pred.utility.copy()
        for i in range(len(uavs)):
            for j in pending:
                if not mask[i, j]:
                    continue
                choice = insertion(i, j)
                if choice is None:
                    mask[i, j] = False
                    continue
                delta, choices[i, j] = choice
                if routes[i]:
                    scores[i, j] -= (
                        cfg.weights.energy * delta * epm / cfg.refs.energy_wh
                    )
        active = np.array([bool(route) for route in routes], dtype=bool)
        spare = limit - int(active.sum())
        # Fill unused aircraft slots before extending an existing sortie.
        if spread or limit < len(uavs):
            pairs = _limited_pairs(solver, scores, mask & ~active[:, None], spare)
            if not pairs and multi:
                pairs = solver.solve(scores, mask & active[:, None])[0]
        else:
            pairs = solver.solve(scores, mask)[0]
        if not pairs:
            break
        for i, j in pairs:
            routes[i].insert(choices[i, j], j)
            pending.remove(j)
            mask[:, j] = False
        if not multi:
            break

    allocations = [
        TaskAllocation(
            uav_id=uavs[i].id,
            task_id=tasks[j].id,
            estimated_cost=pipeline.pair_cost(graph, pred, i, j),
            route_id=f"{uavs[i].id}#0",
            route_seq=seq,
        )
        for i, route in enumerate(routes)
        for seq, j in enumerate(route)
    ]
    labels = {
        "PAYLOAD_EXCEEDED": "载荷不足",
        "ENERGY_INSUFFICIENT": "电量不足",
        "TIME_LIMIT_EXCEEDED": "超时",
        "RANGE_EXCEEDED": "超出航程",
        "STATUS_UNAVAILABLE": "无人机忙碌或不可用",
        "MODEL_NOT_ALLOWED": "机型不符",
    }
    reasons = {}
    for j in sorted(pending):
        if j in shared:
            reasons[tasks[j].id] = [
                f"需要 {tasks[j].required_uavs} 架不同的可行无人机，未凑齐，整组未分配"
            ]
            continue
        reasons[tasks[j].id] = [
            f"{u.id}: "
            + "、".join(
                labels.get(code, code)
                for code in (
                    graph.infeasible_reasons.get((i, j))
                    or (
                        ("运力不足",)
                        if mask[i, j] and (not multi or not routes[i])
                        else ("累计载荷、电量、航程或时限不足",)
                    )
                )
            )
            for i, u in enumerate(uavs)
        ]
    return allocations, list(reasons), reasons, epm
