"""Inference for the trained lane DNN. Patch is intentionally not a feature."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import torch
from torch import nn

ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
ROLE_ALIASES = {
    "TOP": "TOP", "JUNGLE": "JUNGLE", "MIDDLE": "MIDDLE", "MID": "MIDDLE",
    "BOTTOM": "BOTTOM", "BOT": "BOTTOM", "ADC": "BOTTOM",
    "UTILITY": "UTILITY", "SUPPORT": "UTILITY", "SUP": "UTILITY",
}


class LaneDNN(nn.Module):
    """Architecture must stay identical to LaneDNN in train_dnn.py."""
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
    """Exact architecture used by train_dnn.py for the final-win model."""
    def __init__(self, n_champions: int, emb: int = 32):
        super().__init__()
        self.champ = nn.Embedding(n_champions, emb, padding_idx=0)
        self.net = nn.Sequential(
            nn.Linear(emb * 20, 256), nn.ReLU(), nn.Dropout(0.25),
            nn.Linear(256, 128), nn.ReLU(), nn.Dropout(0.15), nn.Linear(128, 1),
        )

    def forward(self, blue: torch.Tensor, red: torch.Tensor) -> torch.Tensor:
        b, r = self.champ(blue), self.champ(red)
        x = torch.cat([b, r, b - r, b * r], dim=2).flatten(start_dim=1)
        return self.net(x).squeeze(1)


class CounterpickRecommender:
    """Ranks counterpicks when an enemy lane is known; otherwise ranks safer blind picks.

    With no known side, the matchup score averages both blue/red orientations.
    """
    def __init__(self, model_path: Path, matchup_csv: Path, min_role_games: int = 200,
                 max_safe_opponents: int = 30, top_k: int = 5,
                 match_model_path: Path | None = None):
        if not model_path.exists():
            raise FileNotFoundError(f"학습 모델 파일을 찾지 못했습니다: {model_path}")
        if not matchup_csv.exists():
            raise FileNotFoundError(f"추천 후보 집계용 role_matchups.csv를 찾지 못했습니다: {matchup_csv}")
        try:
            checkpoint = torch.load(model_path, map_location="cpu", weights_only=False)
        except TypeError:
            checkpoint = torch.load(model_path, map_location="cpu")

        self.champion_vocab = {str(k): int(v) for k, v in checkpoint["champion_vocab"].items()}
        self.id_to_index = {int(k): int(v) for k, v in self.champion_vocab.items()}
        self.role_vocab = {str(k): int(v) for k, v in checkpoint["role_vocab"].items()}
        self.gold_scale = float(checkpoint.get("gold_scale", 1000.0))
        self.model = LaneDNN(len(self.champion_vocab) + 1, n_roles=len(self.role_vocab))
        self.model.load_state_dict(checkpoint["model_state"])
        self.model.eval()
        self.match_model = None
        self.match_vocab: dict[str, int] = {}
        self.match_metrics: dict[str, Any] | None = None
        self.match_roles = list(ROLES)
        self.match_model_error = ""
        if match_model_path is not None and match_model_path.exists():
            try:
                try:
                    match_checkpoint = torch.load(match_model_path, map_location="cpu", weights_only=False)
                except TypeError:
                    match_checkpoint = torch.load(match_model_path, map_location="cpu")
                self.match_vocab = {str(k): int(v) for k, v in match_checkpoint["champion_vocab"].items()}
                self.match_roles = list(match_checkpoint.get("input_roles_order", ROLES))
                self.match_metrics = match_checkpoint.get("metrics")
                self.match_model = MatchDNN(len(self.match_vocab) + 1)
                self.match_model.load_state_dict(match_checkpoint["model_state"])
                self.match_model.eval()
            except Exception as exc:
                self.match_model_error = str(exc)
        elif match_model_path is not None:
            self.match_model_error = f"조합 승률 모델 파일이 없습니다: {match_model_path}"
        self.min_role_games = min_role_games
        self.max_safe_opponents = max_safe_opponents
        self.top_k = top_k

        df = pd.read_csv(matchup_csv, encoding="utf-8-sig", usecols=lambda c: c in {
            "match_id", "position", "blue_champion_id", "blue_champion", "red_champion_id", "red_champion", "blue_win"
        })
        required = {"match_id", "position", "blue_champion_id", "red_champion_id", "blue_win"}
        if not required.issubset(df.columns):
            raise ValueError(f"role_matchups.csv 필수 열 누락: {sorted(required - set(df.columns))}")
        self.counts: dict[str, dict[int, int]] = {role: {} for role in ROLES}
        self.win_rates: dict[str, dict[int, float]] = {role: {} for role in ROLES}
        self.pick_rates: dict[str, dict[int, float]] = {role: {} for role in ROLES}
        self.name_by_id: dict[int, str] = {}
        for side in ("blue", "red"):
            id_col, name_col = f"{side}_champion_id", f"{side}_champion"
            if name_col in df.columns:
                for champ_id, name in df[[id_col, name_col]].dropna().itertuples(index=False, name=None):
                    try:
                        self.name_by_id[int(champ_id)] = str(name)
                    except (TypeError, ValueError):
                        pass
        # Normalize role values before deduplicating. For example, SUPPORT and
        # UTILITY are the same role and must not create two rows for one game.
        raw_positions = df["position"].fillna("").astype(str).str.strip().str.upper()
        normalized_positions = raw_positions.map(ROLE_ALIASES)
        unmapped_positions = sorted({
            raw_positions.iloc[i]
            for i, canonical in enumerate(normalized_positions)
            if raw_positions.iloc[i] and pd.isna(canonical)
        })
        if unmapped_positions:
            print(f"[역할 집계 경고] 매핑되지 않아 집계에서 제외한 position 값: {unmapped_positions}")

        role_data = df.copy()
        role_data["_normalized_position"] = normalized_positions
        for role in ROLES:
            rows = role_data[role_data["_normalized_position"] == role].copy()
            rows["match_id"] = rows["match_id"].fillna("").astype(str).str.strip()
            rows["blue_champion_id"] = pd.to_numeric(rows["blue_champion_id"], errors="coerce")
            rows["red_champion_id"] = pd.to_numeric(rows["red_champion_id"], errors="coerce")
            rows["blue_win"] = pd.to_numeric(rows["blue_win"], errors="coerce")
            rows = rows.dropna(subset=["blue_champion_id", "red_champion_id", "blue_win"])
            rows = rows[rows["match_id"] != ""]

            # One match should have one matchup row per normalized role.
            # Collapse identical duplicates; fail on conflicting assignments.
            duplicate_mask = rows.duplicated(["match_id", "_normalized_position"], keep=False)
            if duplicate_mask.any():
                duplicate_values = rows.loc[duplicate_mask].groupby(
                    ["match_id", "_normalized_position"]
                )[["blue_champion_id", "red_champion_id"]].nunique()
                conflicting = duplicate_values[(duplicate_values > 1).any(axis=1)]
                if not conflicting.empty:
                    sample_ids = [key[0] for key in conflicting.index[:5]]
                    raise ValueError(
                        f"{role}에서 동일 match_id의 챔피언 배정이 다른 중복 행을 발견했습니다. "
                        f"예시 match_id: {sample_ids}"
                    )
                rows = rows.drop_duplicates(
                    ["match_id", "_normalized_position"], keep="first"
                )

            # roleGames is the number of DISTINCT matches for this champion-role.
            # The two role slots remain the denominator for pick rate.
            game_outcomes: dict[int, dict[str, float]] = {}
            pick_counts: dict[int, int] = {}
            for _, row in rows.iterrows():
                match_id = str(row["match_id"])
                blue_id = int(row["blue_champion_id"])
                red_id = int(row["red_champion_id"])
                blue_won = int(row["blue_win"]) == 1
                if blue_id == red_id:
                    # A mirror matchup is one unique game for this champion.
                    game_outcomes.setdefault(blue_id, {})[match_id] = 0.5
                    pick_counts[blue_id] = pick_counts.get(blue_id, 0) + 2
                else:
                    game_outcomes.setdefault(blue_id, {})[match_id] = float(blue_won)
                    game_outcomes.setdefault(red_id, {})[match_id] = float(not blue_won)
                    pick_counts[blue_id] = pick_counts.get(blue_id, 0) + 1
                    pick_counts[red_id] = pick_counts.get(red_id, 0) + 1

            counts = {cid: len(outcomes) for cid, outcomes in game_outcomes.items()}
            wins = {cid: sum(outcomes.values()) for cid, outcomes in game_outcomes.items()}
            total_role_slots = 2 * rows["match_id"].nunique()
            self.counts[role] = counts
            self.win_rates[role] = {
                cid: wins[cid] / counts[cid] for cid in counts if counts[cid]
            }
            self.pick_rates[role] = {
                cid: 100.0 * pick_counts[cid] / total_role_slots
                for cid in pick_counts
            } if total_role_slots else {}

        # Map readable ban names to IDs. Existing bridge returns ban names.
        self.id_by_name = {name.strip().casefold(): champ_id for champ_id, name in self.name_by_id.items()}
        self._cache_key: tuple[Any, ...] | None = None
        self._cache_value: dict[str, Any] | None = None

    @staticmethod
    def _role(player: dict[str, Any]) -> str | None:
        # Estimated lane is the estimator's canonical value; assigned LCU position is fallback.
        value = player.get("estimatedLane") or player.get("position") or ""
        return ROLE_ALIASES.get(str(value).strip().upper())

    def _id(self, player: dict[str, Any]) -> int:
        try:
            return int(player.get("championId") or 0)
        except (TypeError, ValueError):
            return 0

    def _name(self, champ_id: int) -> str:
        return self.name_by_id.get(champ_id, f"챔피언 ID {champ_id}")

    def _probabilities(self, candidate_ids: list[int], enemy_ids: list[int], role: str) -> tuple[list[float], list[float]]:
        """Return side-symmetric lane-win probabilities and 15m gold-margin estimates."""
        if not candidate_ids or not enemy_ids:
            return [], []
        ci = torch.tensor([self.id_to_index[x] for x in candidate_ids], dtype=torch.long)
        ei = torch.tensor([self.id_to_index[x] for x in enemy_ids], dtype=torch.long)
        candidate_batch = ci.repeat_interleave(len(enemy_ids))
        enemy_batch = ei.repeat(len(candidate_ids))
        role_batch = torch.full_like(candidate_batch, self.role_vocab[role])
        with torch.inference_mode():
            blue = self.model(candidate_batch, enemy_batch, role_batch)
            red = self.model(enemy_batch, candidate_batch, role_batch)
            p = (torch.sigmoid(blue[:, 1]) + 1.0 - torch.sigmoid(red[:, 1])) / 2.0
            margin = (blue[:, 0] - red[:, 0]) * (self.gold_scale / 2.0)
        p = p.reshape(len(candidate_ids), len(enemy_ids))
        margin = margin.reshape(len(candidate_ids), len(enemy_ids))
        return p.tolist(), margin.tolist()

    def _visible_state(self, draft: dict[str, Any]) -> tuple[set[int], set[int], dict[str, list[dict[str, Any]]]]:
        picked: set[int] = set()
        enemies: dict[str, list[dict[str, Any]]] = {role: [] for role in ROLES}
        my_team = draft.get("myTeam", []) or []
        their_team = draft.get("theirTeam", []) or []
        for player in my_team + their_team:
            champ_id = self._id(player)
            if champ_id > 0:
                picked.add(champ_id)
        for player in their_team:
            champ_id = self._id(player)
            role = self._role(player)
            if champ_id <= 0 or not role:
                continue
            conf = player.get("confidence")
            try:
                conf = float(conf) if conf is not None else 0.0
            except (TypeError, ValueError):
                conf = 0.0
            enemies[role].append({"id": champ_id, "confidence": conf,
                                  "source": player.get("positionSource", "unknown")})

        banned: set[int] = set()
        for key in ("myTeamBans", "theirTeamBans"):
            for name in draft.get(key, []) or []:
                champ_id = self.id_by_name.get(str(name).strip().casefold())
                if champ_id:
                    banned.add(champ_id)
        return picked, banned, enemies

    def _signature(self, draft: dict[str, Any]) -> tuple[Any, ...]:
        state = []
        for team_key in ("myTeam", "theirTeam"):
            for p in draft.get(team_key, []) or []:
                state.append((team_key, self._id(p), self._role(p), p.get("positionSource"), p.get("confidence")))
        bans = tuple(sorted(str(x) for key in ("myTeamBans", "theirTeamBans") for x in draft.get(key, []) or []))
        return tuple(state), bans

    def predict_team_composition(self, draft: dict[str, Any]) -> dict[str, Any]:
        """Predict local-team win probability only when both five-role lineups are known.

        LCU bridge currently does not provide which side is blue. Score both possible
        side assignments and average them, so the displayed estimate is side-neutral.
        """
        if self.match_model is None:
            return {"available": False, "reason": self.match_model_error or "match_dnn.pt를 불러오지 못했습니다."}

        sides: dict[str, dict[str, int]] = {"myTeam": {}, "theirTeam": {}}
        for team_key in ("myTeam", "theirTeam"):
            for player in draft.get(team_key, []) or []:
                champ_id = self._id(player)
                role = self._role(player)
                if champ_id <= 0 or role is None:
                    continue
                # Skip ambiguous duplicate role assignments rather than silently overwrite.
                if role in sides[team_key] and sides[team_key][role] != champ_id:
                    return {"available": False, "reason": f"{team_key}의 {role} 포지션이 중복되어 조합을 확정할 수 없습니다."}
                sides[team_key][role] = champ_id

        missing = {team: [r for r in ROLES if r not in lineup] for team, lineup in sides.items()}
        if any(missing.values()):
            return {
                "available": False,
                "reason": "양 팀 5개 포지션의 챔피언이 모두 확인되면 조합 승률을 계산합니다.",
                "missingRoles": missing,
            }

        unknown = [champ_id for lineup in sides.values() for champ_id in lineup.values()
                   if str(champ_id) not in self.match_vocab]
        if unknown:
            return {"available": False, "reason": f"학습 사전에 없는 챔피언 ID가 있습니다: {sorted(set(unknown))}"}

        role_order = self.match_roles
        my_ids = [sides["myTeam"][role] for role in role_order]
        enemy_ids = [sides["theirTeam"][role] for role in role_order]
        my_encoded = [self.match_vocab[str(x)] for x in my_ids]
        enemy_encoded = [self.match_vocab[str(x)] for x in enemy_ids]
        my_as_blue = torch.tensor([my_encoded], dtype=torch.long)
        enemy_as_blue = torch.tensor([enemy_encoded], dtype=torch.long)
        enemy_as_red = torch.tensor([enemy_encoded], dtype=torch.long)
        my_as_red = torch.tensor([my_encoded], dtype=torch.long)
        with torch.inference_mode():
            p_my_blue = float(torch.sigmoid(self.match_model(my_as_blue, enemy_as_red))[0].item())
            p_enemy_blue = float(torch.sigmoid(self.match_model(enemy_as_blue, my_as_red))[0].item())
        local_prob = (p_my_blue + (1.0 - p_enemy_blue)) / 2.0
        return {
            "available": True,
            "model": "match_dnn",
            "teamWinProbability": round(local_prob, 4),
            "opponentWinProbability": round(1.0 - local_prob, 4),
            "sideNeutral": True,
            "interpretation": "블루/레드 진영을 알 수 없어 양쪽 진영 예측을 평균한 값입니다.",
            "modelMetrics": getattr(self, "match_metrics", None),
            "lineups": {
                "myTeam": {role: {"championId": sides["myTeam"][role], "champion": self._name(sides["myTeam"][role])} for role in ROLES},
                "theirTeam": {role: {"championId": sides["theirTeam"][role], "champion": self._name(sides["theirTeam"][role])} for role in ROLES},
            },
        }

    def recommend_all(self, draft: dict[str, Any]) -> dict[str, Any]:
        key = self._signature(draft)
        if key == self._cache_key and self._cache_value is not None:
            return self._cache_value

        picked, banned, enemies = self._visible_state(draft)
        excluded = picked | banned
        by_role: dict[str, Any] = {}
        for role in ROLES:
            counts = self.counts[role]
            candidates = [cid for cid, n in counts.items()
                          if n >= self.min_role_games and cid in self.id_to_index and cid not in excluded]
            # If an enemy's lane is inferred or known, perform a counterpick ranking.
            target = max(enemies[role], key=lambda x: x["confidence"], default=None)
            if target and target["id"] in self.id_to_index:
                mode = "counter"
                opponent_ids = [target["id"]]
                opponent_weights = [1.0]
                target_payload = {
                    "championId": target["id"], "champion": self._name(target["id"]),
                    "laneConfidence": target["confidence"], "positionSource": target["source"],
                }
            else:
                # Blind-pick fallback: expected score against common opposing champions in this lane.
                mode = "safe"
                opponents = [(cid, n) for cid, n in counts.items()
                             if cid in self.id_to_index and cid not in excluded]
                opponents.sort(key=lambda x: x[1], reverse=True)
                opponents = opponents[:self.max_safe_opponents]
                opponent_ids = [cid for cid, _ in opponents]
                total = sum(n for _, n in opponents) or 1
                opponent_weights = [n / total for _, n in opponents]
                target_payload = None

            ranked: list[dict[str, Any]] = []
            if candidates and opponent_ids:
                probs, margins = self._probabilities(candidates, opponent_ids, role)
                for row_idx, champ_id in enumerate(candidates):
                    score = sum(probs[row_idx][j] * opponent_weights[j] for j in range(len(opponent_ids)))
                    gold_diff = sum(margins[row_idx][j] * opponent_weights[j] for j in range(len(opponent_ids)))
                    why = (f"{target_payload['champion']} 상대 매치업 추정" if mode == "counter"
                           else f"이 포지션의 주요 상대 챔피언 {len(opponent_ids)}종 평균")
                    role_games = int(counts[champ_id])
                    pick_rate = float(self.pick_rates[role].get(champ_id, 0.0))
                    win_rate = float(self.win_rates[role].get(champ_id, 0.0))
                    tags: list[str] = []
                    # Screenshot minimums used as transparent local-data thresholds:
                    # honey = moderate pick rate below OP floor + win rate at honey floor;
                    # OP = at/above OP group's minimum pick and win rates.
                    if (role_games >= self.min_role_games and 3.57 <= pick_rate < 5.64
                            and win_rate * 100.0 >= 50.50):
                        tags.append("꿀챔")
                    if (role_games >= self.min_role_games and pick_rate >= 5.64
                            and win_rate * 100.0 >= 49.96):
                        tags.append("OP챔")
                    ranked.append({
                        "championId": champ_id, "champion": self._name(champ_id),
                        "score": round(float(score), 4),
                        "expectedGoldDiff15": round(float(gold_diff)),
                        "roleGames": role_games,
                        "pickRate": round(pick_rate, 2),
                        "winRate": round(win_rate, 4),
                        "tags": tags,
                        "reason": why,
                    })
                ranked.sort(key=lambda x: (x["score"], x["expectedGoldDiff15"], x["roleGames"]), reverse=True)

            by_role[role] = {
                "mode": mode,
                "targetEnemy": target_payload,
                "items": ranked[:self.top_k],
            }

        result = {
            "available": True,
            "model": "lane_dnn",
            "recommendationsByRole": by_role,
        }
        self._cache_key, self._cache_value = key, result
        return result
