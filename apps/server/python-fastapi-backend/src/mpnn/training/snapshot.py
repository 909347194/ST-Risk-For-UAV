"""Export v3 graph tensors and the independent JSONL API test cases."""

import json
from pathlib import Path

import numpy as np

from src.mpnn.config import MPNNConfig
from src.mpnn.features.schema import feature_schema_hash
from src.mpnn.graph.builder import BipartiteGraphBuilder
from src.mpnn.training.simulator import PhysicalLabeler, ScenarioGenerator

OUT = Path("artifacts/v3")
PROFILES = ("default", "dense", "scarce_battery", "large")


def generate(start, count, profile, test=False):
    cfg = MPNNConfig()
    builder = BipartiteGraphBuilder(cfg)
    for seed in range(start, start + count):
        scene = ScenarioGenerator(seed).sample(profile)
        g = builder.build(scene.uavs, scene.tasks)
        y = PhysicalLabeler(cfg, seed=seed + (1000000 if test else 0)).label(g)
        yield (
            scene,
            {
                "uav_x": g.uav_x,
                "task_x": g.task_x,
                "edge_x": g.edge_x,
                "cost_vec": g.edge_x[..., 1:5],
                "mask": y.mask,
                "success": y.success,
                "energy_norm": y.energy_norm,
                "duration_norm": y.duration_norm,
                "risk": y.risk,
            },
        )


def save(name, start, count, profile):
    samples = [g for _, g in generate(start, count, profile)]
    sizes = np.array([g["mask"].shape for g in samples])
    arrays = {}
    for key in samples[0]:
        if key in ("uav_x", "task_x"):
            arrays[key] = np.concatenate([g[key] for g in samples])
        else:
            arrays[key] = np.concatenate(
                [g[key].reshape(-1, *g[key].shape[2:]) for g in samples]
            )
    np.savez_compressed(
        OUT / f"{name}.npz",
        schema=feature_schema_hash(),
        sizes=sizes,
        seed=np.arange(start, start + count),
        **arrays,
    )
    print(name, count, len(arrays["mask"]), arrays["mask"].sum(), flush=True)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    save("train", 0, 1280, "default")
    save("validation", 10000, 128, "dense")
    with (OUT / "test.jsonl").open("w", encoding="utf8") as f:
        for i, profile in enumerate(PROFILES):
            start = 20000 + 1000 * i
            for seed, (scene, data) in enumerate(
                generate(start, 128, profile, True), start
            ):
                record = {
                    "seed": seed,
                    "profile": profile,
                    "uavs": [u.model_dump(mode="json") for u in scene.uavs],
                    "tasks": [t.model_dump(mode="json") for t in scene.tasks],
                    "targets": {
                        k: data[k].tolist()
                        for k in (
                            "mask",
                            "success",
                            "energy_norm",
                            "duration_norm",
                            "risk",
                        )
                    },
                }
                f.write(json.dumps(record, separators=(",", ":")) + "\n")
