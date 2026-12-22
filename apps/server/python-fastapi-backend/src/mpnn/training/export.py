"""Export a full CostAwareMPNN checkpoint for the NumPy runtime."""

import argparse
from pathlib import Path

import numpy as np
import torch


def export(source: Path, target: Path) -> None:
    bundle = torch.load(source, map_location="cpu", weights_only=True)
    cfg = bundle["model_kwargs"]
    if cfg["ablation"] != "full":
        raise ValueError("Portable inference supports the full model only")
    np.savez_compressed(
        target,
        schema=bundle["meta"]["feature_schema_hash"],
        layers=cfg["num_layers"],
        penalty=cfg["lambda_cost"],
        **{k: v.numpy() for k, v in bundle["state_dict"].items()},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    export(args.source, args.target)
