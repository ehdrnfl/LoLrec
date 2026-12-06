"""Recommend ban targets for the user's selected role from observed match outcomes.

Ranking rule: among champion-role pairs with at least min_games unique matches,
rank by observed win rate, then unique match count. Only candidates from the
selected role are returned. This is descriptive, not a causal ban-effect estimate.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

ROLE_ALIASES = {
    "TOP": "TOP", "JUNGLE": "JUNGLE", "MIDDLE": "MIDDLE", "MID": "MIDDLE",
    "BOTTOM": "BOTTOM", "BOT": "BOTTOM", "ADC": "BOTTOM",
    "UTILITY": "UTILITY", "SUPPORT": "UTILITY", "SUP": "UTILITY",
}
ROLE_LABELS = {
    "TOP": "탑", "JUNGLE": "정글", "MIDDLE": "미드",
    "BOTTOM": "바텀", "UTILITY": "서포터",
}
REQUIRED = {"match_id", "position", "blue_champion_id", "red_champion_id", "blue_win"}


class BanRecommender:
    def __init__(self, matchup_csv: Path, min_games: int = 1000, top_k: int = 5):
        self.min_games = max(1, int(min_games))
        self.top_k = max(1, int(top_k))
        if not matchup_csv.is_file():
            raise FileNotFoundError(f"role_matchups.csv를 찾지 못했습니다: {matchup_csv}")

        df = pd.read_csv(
            matchup_csv,
            encoding="utf-8-sig",
            usecols=lambda c: c in REQUIRED | {"blue_champion", "red_champion"},
        )
        missing = REQUIRED - set(df.columns)
        if missing:
            raise ValueError(f"role_matchups.csv 필수 열 누락: {sorted(missing)}")

        self.name_by_id: dict[int, str] = {}
        for side in ("blue", "red"):
            id_col, name_col = f"{side}_champion_id", f"{side}_champion"
            if name_col in df.columns:
                for champ_id, name in df[[id_col, name_col]].dropna().itertuples(index=False, name=None):
                    try:
                        self.name_by_id[int(champ_id)] = str(name).strip()
                    except (TypeError, ValueError):
                        continue
        self.id_by_name = {name.casefold(): cid for cid, name in self.name_by_id.items() if name}

        df["_role"] = df["position"].fillna("").astype(str).str.strip().str.upper().map(ROLE_ALIASES)
        df["_blue_id"] = pd.to_numeric(df["blue_champion_id"], errors="coerce")
        df["_red_id"] = pd.to_numeric(df["red_champion_id"], errors="coerce")
        df["_blue_win"] = pd.to_numeric(df["blue_win"], errors="coerce")
        df = df.dropna(subset=["match_id", "_role", "_blue_id", "_red_id", "_blue_win"])
        df = df[df["_blue_win"].isin([0, 1]) & (df["_blue_id"] > 0) & (df["_red_id"] > 0)]

        clean_rows: list[tuple[str, str, int, int, int]] = []
        self.ambiguous_match_roles = 0
        for (match_id, role), group in df.groupby(["match_id", "_role"], sort=False):
            variants = group[["_blue_id", "_red_id", "_blue_win"]].drop_duplicates()
            if len(variants) != 1:
                self.ambiguous_match_roles += 1
                continue
            row = variants.iloc[0]
            clean_rows.append((str(match_id), str(role), int(row["_blue_id"]), int(row["_red_id"]), int(row["_blue_win"])))

        game_ids: dict[tuple[str, int], set[str]] = {}
        win_ids: dict[tuple[str, int], set[str]] = {}
        for match_id, role, blue_id, red_id, blue_win in clean_rows:
            if blue_id == red_id:
                self.ambiguous_match_roles += 1
                continue
            for champ_id, won in ((blue_id, blue_win == 1), (red_id, blue_win == 0)):
                key = (role, champ_id)
                game_ids.setdefault(key, set()).add(match_id)
                if won:
                    win_ids.setdefault(key, set()).add(match_id)

        self.stats: list[dict[str, Any]] = []
        for (role, champ_id), ids in game_ids.items():
            games = len(ids)
            if games < self.min_games:
                continue
            wins = len(win_ids.get((role, champ_id), set()) & ids)
            self.stats.append({
                "championId": champ_id,
                "champion": self.name_by_id.get(champ_id, f"챔피언 {champ_id}"),
                "position": role,
                "positionLabel": ROLE_LABELS.get(role, role),
                "uniqueGames": games,
                "wins": wins,
                "winRate": wins / games,
            })

    def recommend(self, draft: dict[str, Any] | None = None, role: str | None = None) -> dict[str, Any]:
        draft = draft or {}
        selected_role = ROLE_ALIASES.get(str(role or "").strip().upper())
        if selected_role is None:
            return {
                "available": False,
                "minUniqueGames": self.min_games,
                "items": [],
                "message": "내 포지션을 선택하면 해당 라인의 밴 후보를 보여드려요.",
            }

        excluded_ids: set[int] = set()
        excluded_names: set[str] = set()
        for team_key in ("myTeam", "theirTeam"):
            for player in draft.get(team_key, []) or []:
                try:
                    cid = int(player.get("championId") or 0)
                except (TypeError, ValueError):
                    cid = 0
                if cid > 0:
                    excluded_ids.add(cid)
                name = str(player.get("champion") or player.get("championName") or "").strip().casefold()
                if name:
                    excluded_names.add(name)
        for ban_key in ("myTeamBans", "theirTeamBans"):
            for value in draft.get(ban_key, []) or []:
                name = str(value).strip().casefold()
                if name:
                    excluded_names.add(name)
                    cid = self.id_by_name.get(name)
                    if cid:
                        excluded_ids.add(cid)

        # Restrict the ranking to the user's selected position before sorting.
        eligible = [
            item for item in self.stats
            if item["position"] == selected_role
            and item["championId"] not in excluded_ids
            and item["champion"].casefold() not in excluded_names
        ]
        eligible.sort(key=lambda item: (-item["winRate"], -item["uniqueGames"], item["champion"]))
        cards = [
            {**item, "winRatePercent": round(item["winRate"] * 100, 2)}
            for item in eligible[:self.top_k]
        ]
        return {
            "available": bool(cards),
            "position": selected_role,
            "positionLabel": ROLE_LABELS[selected_role],
            "minUniqueGames": self.min_games,
            "ranking": "선택한 포지션의 관측 승률 내림차순, 동률이면 고유 경기 수 내림차순",
            "ambiguousMatchRolesSkipped": self.ambiguous_match_roles,
            "items": cards,
            "message": (
                f"{ROLE_LABELS[selected_role]} 포지션에서 고유 경기 {self.min_games}회 이상인 후보가 없습니다."
                if not cards else ""
            ),
        }
