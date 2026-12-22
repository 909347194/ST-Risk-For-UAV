"""CPU inference for the full v2 architecture, using only NumPy."""

import numpy as np

from src.mpnn.features.schema import feature_schema_hash
from src.mpnn.types import GraphSample


def sigmoid(x):
    return 1 / (1 + np.exp(-np.clip(x, -80, 80)))


class PortableModel:
    def __init__(self, path):
        with np.load(path, allow_pickle=False) as data:
            if str(data["schema"]) != feature_schema_hash():
                raise ValueError("MPNN feature schema mismatch")
            self.layers = int(data["layers"])
            self.penalty = float(data["penalty"])
            self.weights = {k: data[k] for k in data.files if "." in k}

    def __call__(self, graph: GraphSample):
        w = self.weights

        def linear(name, x):
            return x @ w[name + ".weight"].T + w[name + ".bias"]

        def mlp(name, x):
            return linear(name + ".2", np.maximum(linear(name + ".0", x), 0))

        def norm(name, x):
            centered = x - x.mean(-1, keepdims=True)
            std = np.sqrt((centered**2).mean(-1, keepdims=True) + 1e-5)
            return centered / std * w[name + ".weight"] + w[name + ".bias"]

        u = mlp("uav_encoder", graph.uav_x)
        t = mlp("task_encoder", graph.task_x)
        edges = graph.edge_x
        cost = edges[..., 1:5]
        mask = graph.feasible[..., None]
        shape = (*graph.feasible.shape, u.shape[-1])

        def pair(*features):
            return np.concatenate(
                [np.broadcast_to(u[:, None], shape), np.broadcast_to(t, shape), *features],
                axis=-1,
            )

        for i in range(self.layers):
            prefix = f"layers.{i}."
            gate = sigmoid(mlp(prefix + "gate", pair(cost)) - self.penalty * cost.sum(-1, keepdims=True))
            msg = np.where(mask, gate * mlp(prefix + "message", pair(edges)), 0)
            u = norm(prefix + "u_norm", u + msg.sum(1) / mask.sum(1, dtype=np.float32).clip(1))
            t = norm(prefix + "t_norm", t + msg.sum(0) / mask.sum(0, dtype=np.float32).clip(1))

        z = np.maximum(linear("pair_trunk.0", pair(edges, cost)), 0)

        def head(name):
            return linear("head_" + name, z)[..., 0]

        return {
            "success_prob": sigmoid(head("success")),
            "energy_norm": cost[..., 0] * (1 + 0.5 * np.tanh(head("energy"))),
            "duration_norm": cost[..., 1] * (1 + 0.5 * np.tanh(head("duration"))),
            "risk": sigmoid(head("risk")),
        }
