"""训练循环（依赖 torch）。

已具备：优化器、梯度裁剪、验证、最优权重保存、checkpoint 元信息（含 schema 指纹）。
未做（明确留给研究阶段）：图批处理、学习率调度、早停、消融批量跑。

用法::

    python -m src.mpnn.training.trainer --epochs 20 --out artifacts/mpnn.pt
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import torch
from torch.utils.data import DataLoader

from src.mpnn.config import MPNNConfig
from src.mpnn.features.schema import FEATURE_SCHEMA_VERSION, feature_schema_hash
from src.mpnn.model.losses import MultiTaskLoss
from src.mpnn.model.network import CostAwareMPNN
from src.mpnn.training.dataset import GraphDataset


@dataclass(slots=True)
class TrainConfig:
    epochs: int = 20
    lr: float = 1e-3
    weight_decay: float = 1e-4
    grad_clip: float = 1.0
    train_size: int = 512
    val_size: int = 64
    profile: str = "default"
    val_profile: str = "dense"      # 刻意换分布，避免"随机切分"式的假泛化
    alpha: float = 1.0
    beta: float = 1.0
    gamma: float = 0.0
    out: str = "artifacts/mpnn.pt"
    history: list[dict[str, float]] = field(default_factory=list)


class Trainer:
    def __init__(
        self,
        model: CostAwareMPNN,
        config: TrainConfig,
        mpnn_config: MPNNConfig | None = None,
    ) -> None:
        self.model = model
        self.cfg = config
        self.mpnn_config = mpnn_config or MPNNConfig.from_env()
        self.device = torch.device(self.mpnn_config.device)
        self.model.to(self.device)
        self.loss_fn = MultiTaskLoss(alpha=config.alpha, beta=config.beta, gamma=config.gamma)
        self.optimizer = torch.optim.AdamW(
            model.parameters(), lr=config.lr, weight_decay=config.weight_decay
        )

    # ── 数据 ──────────────────────────────────────────

    def _datasets(self) -> tuple[GraphDataset, GraphDataset]:
        train_ds = GraphDataset(
            self.cfg.train_size, self.mpnn_config, profile=self.cfg.profile, base_seed=0
        )
        val_ds = GraphDataset(
            self.cfg.val_size,
            self.mpnn_config,
            profile=self.cfg.val_profile,
            base_seed=10_000,
        )
        return train_ds, val_ds

    # ── 训练 ──────────────────────────────────────────

    def fit(self) -> TrainConfig:
        train_ds, val_ds = self._datasets()
        # batch_size=1：单图训练，未做图批处理（见 dataset.py TODO(batch)）
        train_loader = DataLoader(train_ds, batch_size=1, shuffle=True)
        val_loader = DataLoader(val_ds, batch_size=1, shuffle=False)

        best_val = float("inf")
        best_state = None

        for epoch in range(1, self.cfg.epochs + 1):
            self.model.train()
            train_loss, n = 0.0, 0
            for sample in train_loader:
                loss = self._step(sample)
                self.optimizer.zero_grad()
                loss.backward()
                if self.cfg.grad_clip > 0:
                    torch.nn.utils.clip_grad_norm_(self.model.parameters(), self.cfg.grad_clip)
                self.optimizer.step()
                train_loss += float(loss.detach())
                n += 1

            val_loss = self.evaluate(val_loader)
            self.cfg.history.append(
                {"epoch": epoch, "train_loss": train_loss / max(n, 1), "val_loss": val_loss}
            )

            print(epoch, self.cfg.history[-1], flush=True)
            if val_loss < best_val:
                best_val = val_loss
                best_state = {k: v.detach().clone() for k, v in self.model.state_dict().items()}

        if best_state is not None:
            self.model.load_state_dict(best_state)
        return self.cfg

    def _step(self, sample: dict[str, torch.Tensor]) -> torch.Tensor:
        outputs = self.model(
            feasible=sample["mask"].squeeze(0).to(self.device),
            uav_x=sample["uav_x"].squeeze(0).to(self.device),
            task_x=sample["task_x"].squeeze(0).to(self.device),
            edge_x=sample["edge_x"].squeeze(0).to(self.device),
            cost_vec=sample["cost_vec"].squeeze(0).to(self.device),
        )
        targets = {
            "success": sample["success"].squeeze(0).to(self.device),
            "energy_norm": sample["energy_norm"].squeeze(0).to(self.device),
            "duration_norm": sample["duration_norm"].squeeze(0).to(self.device),
            "risk": sample["risk"].squeeze(0).to(self.device),
        }
        mask = sample["mask"].squeeze(0).to(self.device)
        loss, _ = self.loss_fn(outputs, targets, mask)
        return loss

    @torch.no_grad()
    def evaluate(self, loader: DataLoader) -> float:
        self.model.eval()
        total, n = 0.0, 0
        for sample in loader:
            total += float(self._step(sample))
            n += 1
        return total / max(n, 1)

    # ── 产物 ──────────────────────────────────────────

    def save(self, path: str | None = None) -> Path:
        out = Path(path or self.cfg.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        torch.save(
            {
                "state_dict": self.model.state_dict(),
                "model_kwargs": self.model.model_kwargs,
                "meta": {
                    "history": self.cfg.history,
                    "seed": 42,
                    "feature_schema": FEATURE_SCHEMA_VERSION,
                    "feature_schema_hash": feature_schema_hash(),
                    "train_config": {
                        "epochs": self.cfg.epochs,
                        "lr": self.cfg.lr,
                        "train_size": self.cfg.train_size,
                        "profile": self.cfg.profile,
                        "val_size": self.cfg.val_size,
                        "val_profile": self.cfg.val_profile,
                    },
                },
            },
            out,
        )
        return out


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="训练成本感知 MPNN")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--train-size", type=int, default=512)
    parser.add_argument("--val-size", type=int, default=64)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--val-profile", default="dense")
    parser.add_argument("--ablation", default="full")
    parser.add_argument("--out", default="artifacts/mpnn.pt")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    torch.manual_seed(42)
    torch.set_num_threads(1)
    args = _build_parser().parse_args(argv)
    mpnn_config = MPNNConfig.from_env()
    model = CostAwareMPNN(
        hidden_dim=mpnn_config.hidden_dim,
        num_layers=mpnn_config.num_layers,
        dropout=mpnn_config.dropout,
        lambda_cost=mpnn_config.lambda_cost_gate,
        ablation=args.ablation,
    )
    cfg = TrainConfig(
        epochs=args.epochs,
        train_size=args.train_size,
        val_size=args.val_size,
        profile=args.profile,
        val_profile=args.val_profile,
        out=args.out,
    )
    trainer = Trainer(model, cfg, mpnn_config)
    trainer.fit()
    path = trainer.save()
    print(f"checkpoint 已写入 {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
