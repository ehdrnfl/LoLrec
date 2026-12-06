#!/usr/bin/env python3
"""Train two DNNs from the collector's exported CSV files.

Patch is intentionally not a model input; the intended assumption is that champion
matchup patterns are sufficiently stable across the collected patches.

1) lane_dnn.pt: predicts blue-side 15-minute gold margin and lane-win probability
   from blue/red champion IDs and position.
2) match_dnn.pt: predicts blue-side final win probability from the ten champions
   in the complete draft. Post-game gold data is deliberately not used as input.

Expected files (as produced by lol_master_plus_all_matches.py):
  data/output/role_matchups.csv
  data/output/matches.csv

Example:
  python train_dnn.py --data-dir data/output --output-dir models
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import accuracy_score, log_loss, mean_absolute_error, roc_auc_score
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def load_inputs(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    role_path = data_dir / "role_matchups.csv"
    match_path = data_dir / "matches.csv"
    if not role_path.exists() or not match_path.exists():
        raise FileNotFoundError(
            f"CSV를 찾을 수 없습니다. 필요 파일: {role_path} 및 {match_path}"
        )

    roles = pd.read_csv(role_path, encoding="utf-8-sig")
    matches = pd.read_csv(match_path, encoding="utf-8-sig")
    required_roles = {
        "match_id", "position", "blue_champion_id", "red_champion_id",
        "gold_diff_15", "blue_win",
    }
    required_matches = {"match_id", "game_creation_utc", "blue_win", "collection_status"}
    missing_r = required_roles - set(roles.columns)
    missing_m = required_matches - set(matches.columns)
    if missing_r or missing_m:
        raise ValueError(f"필수 열 누락: role_matchups={sorted(missing_r)}, matches={sorted(missing_m)}")

    roles["match_id"] = roles["match_id"].astype(str)
    matches["match_id"] = matches["match_id"].astype(str)
    roles["position"] = roles["position"].astype(str).str.upper()
    for col in ["blue_champion_id", "red_champion_id", "gold_diff_15", "blue_win"]:
        roles[col] = pd.to_numeric(roles[col], errors="coerce")
    for col in ["blue_win"]:
        matches[col] = pd.to_numeric(matches[col], errors="coerce")
    matches["game_creation_utc"] = pd.to_datetime(matches["game_creation_utc"], errors="coerce", utc=True)
    matches = matches.drop_duplicates("match_id", keep="last")
    matches = matches[matches["collection_status"].astype(str).eq("collected")]
    return roles, matches


def chronological_split(df: pd.DataFrame, date_col: str = "game_creation_utc") -> tuple[set[str], set[str], set[str]]:
    """Split by match, never by individual lane row, in chronological order."""
    dates = df[["match_id", date_col]].dropna().drop_duplicates("match_id").sort_values(date_col)
    ids = dates["match_id"].astype(str).tolist()
    if len(ids) < 20:
        raise ValueError(f"유효 경기 수가 너무 적습니다({len(ids)}). 최소 20경기 이상 필요합니다.")
    n = len(ids)
    train_end = max(1, int(n * 0.70))
    val_end = max(train_end + 1, int(n * 0.85))
    val_end = min(val_end, n - 1)
    return set(ids[:train_end]), set(ids[train_end:val_end]), set(ids[val_end:])


def make_vocab(values: list[Any]) -> dict[str, int]:
    # 0 is reserved for unknown/missing values.
    return {str(v): i + 1 for i, v in enumerate(sorted(set(values), key=str))}


def encode(series: pd.Series, vocab: dict[str, int]) -> np.ndarray:
    return series.map(lambda x: vocab.get(str(int(x)) if pd.notna(x) and str(x).endswith(".0") else str(x), 0)).to_numpy(dtype=np.int64)


def loaders(arrays: list[np.ndarray], batch_size: int, shuffle: bool) -> DataLoader:
    tensors = [torch.as_tensor(a) for a in arrays]
    return DataLoader(TensorDataset(*tensors), batch_size=batch_size, shuffle=shuffle)


class LaneDNN(nn.Module):
    def __init__(self, n_champions: int, n_roles: int = 5, emb: int = 32):
        super().__init__()
        self.champ = nn.Embedding(n_champions, emb, padding_idx=0)
        self.role = nn.Embedding(n_roles, 8)
        self.net = nn.Sequential(
            nn.Linear(emb * 4 + 8, 128), nn.ReLU(), nn.Dropout(0.20),
            nn.Linear(128, 64), nn.ReLU(), nn.Dropout(0.10), nn.Linear(64, 2),
        )

    def forward(self, blue: torch.Tensor, red: torch.Tensor, role: torch.Tensor) -> torch.Tensor:
        b, r = self.champ(blue), self.champ(red)
        return self.net(torch.cat([b, r, b - r, b * r, self.role(role)], dim=1))


class MatchDNN(nn.Module):
    def __init__(self, n_champions: int, emb: int = 32):
        super().__init__()
        self.champ = nn.Embedding(n_champions, emb, padding_idx=0)
        self.net = nn.Sequential(
            nn.Linear(emb * 20, 256), nn.ReLU(), nn.Dropout(0.25),
            nn.Linear(256, 128), nn.ReLU(), nn.Dropout(0.15), nn.Linear(128, 1),
        )

    def forward(self, blue: torch.Tensor, red: torch.Tensor) -> torch.Tensor:
        b, r = self.champ(blue), self.champ(red)
        # For each lane: blue, red, blue-red, and blue*red embeddings.
        x = torch.cat([b, r, b - r, b * r], dim=2).flatten(start_dim=1)
        return self.net(x).squeeze(1)


def train_model(
    model: nn.Module,
    train_loader: DataLoader,
    val_loader: DataLoader,
    loss_fn,
    epochs: int,
    lr: float,
    patience: int,
) -> nn.Module:
    model.to(DEVICE)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    best_loss, best_state, stale = float("inf"), None, 0
    for epoch in range(1, epochs + 1):
        model.train()
        for batch in train_loader:
            batch = [x.to(DEVICE) for x in batch]
            optimizer.zero_grad()
            loss = loss_fn(model, batch)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
        model.eval()
        losses = []
        with torch.no_grad():
            for batch in val_loader:
                batch = [x.to(DEVICE) for x in batch]
                losses.append(float(loss_fn(model, batch).item()))
        val_loss = float(np.mean(losses)) if losses else float("inf")
        if val_loss < best_loss:
            best_loss, best_state, stale = val_loss, {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}, 0
        else:
            stale += 1
        if epoch == 1 or epoch % 10 == 0:
            print(f"  epoch {epoch:03d} | val_loss={val_loss:.5f}")
        if stale >= patience:
            break
    if best_state is not None:
        model.load_state_dict(best_state)
    return model


def eval_binary(y: np.ndarray, p: np.ndarray, label: str) -> dict[str, float | None]:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    result: dict[str, float | None] = {
        "log_loss": float(log_loss(y, p, labels=[0, 1])),
        "accuracy_at_0.5": float(accuracy_score(y, p >= 0.5)),
        "roc_auc": None,
    }
    if len(np.unique(y)) == 2:
        result["roc_auc"] = float(roc_auc_score(y, p))
    print(f"{label}: " + ", ".join(f"{k}={v:.4f}" if v is not None else f"{k}=N/A" for k, v in result.items()))
    return result


def fit_lane(roles: pd.DataFrame, matches: pd.DataFrame, output_dir: Path, args: argparse.Namespace) -> dict[str, Any]:
    df = roles.merge(matches[["match_id", "game_creation_utc"]], on="match_id", how="inner")
    df = df.dropna(subset=["blue_champion_id", "red_champion_id", "gold_diff_15", "blue_win", "game_creation_utc"])
    df = df[df["position"].isin(ROLES)].copy()
    df["blue_champion_id"] = df["blue_champion_id"].astype(int)
    df["red_champion_id"] = df["red_champion_id"].astype(int)
    df["blue_win"] = df["blue_win"].astype(int)
    df = df.drop_duplicates(["match_id", "position"])
    train_ids, val_ids, test_ids = chronological_split(df)
    champ_vocab = make_vocab(df["blue_champion_id"].tolist() + df["red_champion_id"].tolist())
    role_vocab = {role: i for i, role in enumerate(ROLES)}
    df["b"] = encode(df["blue_champion_id"], champ_vocab)
    df["r"] = encode(df["red_champion_id"], champ_vocab)
    df["pos"] = df["position"].map(role_vocab).astype(int)
    df["margin_scaled"] = df["gold_diff_15"].astype(float) / 1000.0
    df["lane_win"] = (df["gold_diff_15"] > 0).astype(float)

    def arrays(part: pd.DataFrame) -> list[np.ndarray]:
        return [part["b"].to_numpy(np.int64), part["r"].to_numpy(np.int64),
                part["pos"].to_numpy(np.int64), part["margin_scaled"].to_numpy(np.float32),
                part["lane_win"].to_numpy(np.float32)]
    tr, va, te = (df[df.match_id.isin(ids)] for ids in (train_ids, val_ids, test_ids))
    print(f"[라인전] train={len(tr):,}, val={len(va):,}, test={len(te):,}행 / champion_vocab={len(champ_vocab)}")
    model = LaneDNN(len(champ_vocab) + 1)
    def loss_fn(m: nn.Module, batch: list[torch.Tensor]) -> torch.Tensor:
        b, r, pos, margin, won = batch
        out = m(b, r, pos)
        return nn.functional.smooth_l1_loss(out[:, 0], margin) + nn.functional.binary_cross_entropy_with_logits(out[:, 1], won)
    model = train_model(model, loaders(arrays(tr), args.batch_size, True), loaders(arrays(va), args.batch_size, False), loss_fn, args.epochs, args.lr, args.patience)
    model.eval()
    with torch.no_grad():
        b, r, pos, margin, won = [torch.as_tensor(x).to(DEVICE) for x in arrays(te)]
        pred = model(b, r, pos)
        margin_pred = pred[:, 0].cpu().numpy() * 1000.0
        probs = torch.sigmoid(pred[:, 1]).cpu().numpy()
    mae = float(mean_absolute_error(te["gold_diff_15"].to_numpy(float), margin_pred))
    print(f"라인 골드 차 MAE={mae:.1f} gold")
    binary_metrics = eval_binary(te["lane_win"].to_numpy(int), probs, "블루 라인전 우위 확률")
    torch.save({"model_state": model.cpu().state_dict(), "champion_vocab": champ_vocab,
                "role_vocab": role_vocab, "roles": ROLES, "architecture": "LaneDNN",
                "target": "gold_diff_15 + (gold_diff_15 > 0)", "gold_scale": 1000.0,
                "metrics": {"gold_margin_mae": mae, **binary_metrics}}, output_dir / "lane_dnn.pt")
    return {"rows": len(df), "gold_margin_mae": mae, **binary_metrics}


def build_match_table(roles: pd.DataFrame, matches: pd.DataFrame) -> pd.DataFrame:
    data = roles[["match_id", "position", "blue_champion_id", "red_champion_id", "blue_win"]].copy()
    data["match_id"] = data["match_id"].astype(str)
    data["position"] = data["position"].astype(str).str.upper()
    data = data[data["position"].isin(ROLES)].drop_duplicates(["match_id", "position"])
    blue = data.pivot(index="match_id", columns="position", values="blue_champion_id")
    red = data.pivot(index="match_id", columns="position", values="red_champion_id")
    blue.columns = [f"blue_{c}" for c in blue.columns]
    red.columns = [f"red_{c}" for c in red.columns]
    wide = blue.join(red, how="inner").reset_index()
    needed = [f"{side}_{role}" for side in ("blue", "red") for role in ROLES]
    wide = wide.dropna(subset=needed)
    wide[needed] = wide[needed].astype(int)
    labels = data.groupby("match_id")["blue_win"].agg(lambda x: x.dropna().iloc[0] if len(x.dropna()) else np.nan).rename("blue_win")
    wide = wide.merge(labels, on="match_id", how="inner")
    wide["blue_win"] = pd.to_numeric(wide["blue_win"], errors="coerce")
    wide = wide.dropna(subset=["blue_win"])
    wide["blue_win"] = wide["blue_win"].astype(int)
    wide = wide.merge(matches[["match_id", "game_creation_utc"]], on="match_id", how="inner")
    return wide.dropna(subset=["game_creation_utc"])


def fit_match(roles: pd.DataFrame, matches: pd.DataFrame, output_dir: Path, args: argparse.Namespace) -> dict[str, Any]:
    df = build_match_table(roles, matches)
    train_ids, val_ids, test_ids = chronological_split(df)
    champ_cols = [f"{side}_{role}" for side in ("blue", "red") for role in ROLES]
    champ_vocab = make_vocab(df[champ_cols].to_numpy().ravel().tolist())
    for col in champ_cols:
        df[col] = encode(df[col], champ_vocab)
    def arrays(part: pd.DataFrame) -> list[np.ndarray]:
        blue = part[[f"blue_{r}" for r in ROLES]].to_numpy(np.int64)
        red = part[[f"red_{r}" for r in ROLES]].to_numpy(np.int64)
        y = part["blue_win"].to_numpy(np.float32)
        return [blue, red, y]
    tr, va, te = (df[df.match_id.isin(ids)] for ids in (train_ids, val_ids, test_ids))
    print(f"[최종 승리] train={len(tr):,}, val={len(va):,}, test={len(te):,}경기 / champion_vocab={len(champ_vocab)}")
    model = MatchDNN(len(champ_vocab) + 1)
    def loss_fn(m: nn.Module, batch: list[torch.Tensor]) -> torch.Tensor:
        blue, red, y = batch
        return nn.functional.binary_cross_entropy_with_logits(m(blue, red), y)
    model = train_model(model, loaders(arrays(tr), args.batch_size, True), loaders(arrays(va), args.batch_size, False), loss_fn, args.epochs, args.lr, args.patience)
    model.eval()
    with torch.no_grad():
        blue, red, y = [torch.as_tensor(x).to(DEVICE) for x in arrays(te)]
        probs = torch.sigmoid(model(blue, red)).cpu().numpy()
    metrics = eval_binary(te["blue_win"].to_numpy(int), probs, "블루 최종 승리 확률")
    torch.save({"model_state": model.cpu().state_dict(), "champion_vocab": champ_vocab,
                "roles": ROLES, "architecture": "MatchDNN", "target": "blue_win",
                "input_roles_order": ROLES, "metrics": metrics}, output_dir / "match_dnn.pt")
    return {"matches": len(df), **metrics}


def main() -> None:
    parser = argparse.ArgumentParser(description="LoL 수집 CSV로 라인전 및 최종 승리 DNN 학습")
    parser.add_argument("--data-dir", type=Path, default=Path("data/output"), help="collector가 만든 CSV 폴더")
    parser.add_argument("--output-dir", type=Path, default=Path("models"), help="모델 파일 저장 폴더")
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--patience", type=int, default=12)
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.epochs < 1 or args.batch_size < 1 or args.patience < 1:
        parser.error("epochs, batch-size, patience는 1 이상이어야 합니다.")
    seed_everything(args.seed)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    print(f"device={DEVICE}")
    roles, matches = load_inputs(args.data_dir)
    print(f"collector CSV: role_matchups={len(roles):,}행, matches={len(matches):,}행")
    print("패치 열은 모델 입력에서 제외합니다.")
    results = {
        "lane_model": fit_lane(roles, matches, args.output_dir, args),
        "match_model": fit_match(roles, matches, args.output_dir, args),
    }
    report_path = args.output_dir / "training_metrics.json"
    report_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n완료: {args.output_dir / 'lane_dnn.pt'}, {args.output_dir / 'match_dnn.pt'}")
    print(f"평가 지표: {report_path}")


if __name__ == "__main__":
    main()
