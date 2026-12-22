"""Held-out assignment benchmark under common simulated execution costs."""

import json
from collections import Counter

import numpy as np

from src.mpnn.assignment.hungarian import HungarianSolver
from src.mpnn.config import MPNNConfig
from src.mpnn.inference.engine import HeuristicUtilityEngine
from src.mpnn.pipeline import MPNNPipeline
from src.mpnn.training.simulator import PhysicalLabeler, ScenarioGenerator


def evaluate(profile: str, start: int, count: int = 128):
    cfg = MPNNConfig()
    pipeline = MPNNPipeline(cfg)
    baseline = HeuristicUtilityEngine(cfg)
    solver = HungarianSolver()
    w = cfg.weights
    totals = {name: Counter() for name in ("heuristic", "mpnn")}
    feasible = pairs = 0
    required = rejected = 0
    optimum = 0.0
    deployed = Counter()
    for seed in range(start, start + count):
        s = ScenarioGenerator(seed).sample(profile)
        g = pipeline.builder.build(s.uavs, s.tasks)
        pred = pipeline.engine.predict(g)
        guarded_graph, guarded_pred = pipeline.score(s.uavs, s.tasks)
        y = PhysicalLabeler(cfg, seed=seed + 1000000).label(g)
        pairs += g.feasible.size
        feasible += int(g.feasible.sum())
        needs = np.asarray(
            [
                bool(t.allowed_models or any(t.required_sensors.vector()))
                for t in s.tasks
            ]
        )
        constrained = g.feasible & needs[None, :]
        required += int(constrained.sum())
        rejected += sum(
            any(code.startswith(("MODEL_", "SENSOR_")) for code in codes)
            for codes in g.infeasible_reasons.values()
        )
        truth = (
            g.task_values[None, :] * y.success
            - w.energy * y.energy_norm
            - w.time * y.duration_norm
            - w.risk * y.risk
            - w.capability_gap * g.costs.capability_gap
        )
        assignments = pipeline.plan_from(guarded_graph, guarded_pred).assignments
        deployed["assigned"] += len(assignments)
        for a in assignments:
            i, j = a.uav_index, a.task_index
            deployed["utility"] += float(truth[i, j])
            deployed["expected_successes"] += float(y.success[i, j])
            deployed["violations"] += int(not g.feasible[i, j])
        oracle, _ = solver.solve(truth, g.feasible)
        optimum += sum(float(truth[i, j]) for i, j in oracle)
        for name, prediction in (("heuristic", baseline.predict(g)), ("mpnn", pred)):
            stats = totals[name]
            stats["req_error"] += float(
                np.abs(prediction.success_prob - y.success)[constrained].sum()
            )
            stats["abs_error"] += float(
                np.abs(prediction.success_prob - y.success)[g.feasible].sum()
            )
            plan = pipeline.plan_from(g, prediction)
            stats["assigned"] += len(plan.assignments)
            for a in plan.assignments:
                i, j = a.uav_index, a.task_index
                stats["violations"] += int(not g.feasible[i, j])
                stats["utility"] += float(truth[i, j])
                stats["expected_successes"] += float(y.success[i, j])
    for stats in totals.values():
        stats["required_mae"] = stats.pop("req_error") / required if required else None
        stats["success_mae"] = stats.pop("abs_error") / feasible if feasible else None
        stats["regret"] = optimum - stats["utility"]
    return dict(
        required=required,
        rejected=rejected,
        start=start,
        scenes=count,
        pairs=pairs,
        feasible=feasible,
        oracle=optimum,
        deployed=deployed,
        **totals,
    )


if __name__ == "__main__":
    results = {
        p: evaluate(p, 20000 + 1000 * i)
        for i, p in enumerate(("default", "dense", "scarce_battery", "large"))
    }
    print(json.dumps(results, indent=2, allow_nan=False))
