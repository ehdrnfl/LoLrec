"""Infer enemy lanes using lolps_lane_pickrates.csv.

Required CSV columns:
    champion_id, champion_name, top_pct, jungle_pct, mid_pct, bot_pct, support_pct

The CSV may contain additional columns (source rates, patch, tier, region, etc.);
this estimator ignores them and uses the reconciled *_pct values above.
Requires: pandas
"""

from __future__ import annotations

import argparse
import itertools
import math
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

LANES = ("TOP", "JUNGLE", "MID", "BOT", "SUPPORT")
RATE_COLUMNS = {
    "TOP": "top_pct",
    "JUNGLE": "jungle_pct",
    "MID": "mid_pct",
    "BOT": "bot_pct",
    "SUPPORT": "support_pct",
}
LANE_LABELS = {
    "TOP": "탑",
    "JUNGLE": "정글",
    "MID": "미드",
    "BOT": "바텀",
    "SUPPORT": "서포터",
}


class LaneEstimator:
    """Estimate lanes for 1-5 enemy picks.

    For multiple picks, enumerate one-to-one lane assignments and combine their
    probabilities. Per-champion probabilities in the result are marginals across
    all valid assignments, while joint_assignment is the highest-scoring layout.
    """

    def __init__(self, csv_path: str | Path, probability_floor: float = 1e-6):
        if probability_floor <= 0:
            raise ValueError("probability_floor must be greater than 0")

        df = pd.read_csv(csv_path)
        required = {"champion_id", "champion_name", *RATE_COLUMNS.values()}
        missing = required.difference(df.columns)
        if missing:
            raise ValueError(
                f"CSV is missing required columns: {sorted(missing)}. "
                "Expected champion_name and top_pct/jungle_pct/mid_pct/bot_pct/support_pct."
            )

        for col in RATE_COLUMNS.values():
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).clip(lower=0)

        self._by_id: dict[int, dict[str, Any]] = {}
        self._by_name: dict[str, dict[str, Any]] = {}

        for _, row in df.iterrows():
            rates = {lane: float(row[col]) for lane, col in RATE_COLUMNS.items()}
            total = sum(rates.values())
            if total <= 0:
                probs = {lane: 1.0 / len(LANES) for lane in LANES}
            else:
                # Normalize so rounding differences in the CSV do not affect results.
                probs = {lane: value / total for lane, value in rates.items()}
                # Keep rounded zeros from making an otherwise valid lineup impossible.
                probs = {lane: max(prob, probability_floor) for lane, prob in probs.items()}
                norm = sum(probs.values())
                probs = {lane: prob / norm for lane, prob in probs.items()}

            champ_id = int(row["champion_id"])
            champ_name = str(row["champion_name"]).strip()
            item = {
                "champion_id": champ_id,
                "champion_name": champ_name,
                "probabilities": probs,
            }
            self._by_id[champ_id] = item
            self._by_name[champ_name.casefold()] = item

    def _lookup(self, champion: int | str) -> dict[str, Any]:
        if isinstance(champion, int) or (isinstance(champion, str) and champion.strip().isdigit()):
            champ_id = int(champion)
            if champ_id not in self._by_id:
                raise KeyError(f"Unknown champion_id: {champ_id}")
            return self._by_id[champ_id]

        champ_name = str(champion).strip().casefold()
        if champ_name not in self._by_name:
            raise KeyError(f"Unknown champion_name: {champion!r}")
        return self._by_name[champ_name]

    def contains_id(self, champion_id: int) -> bool:
        """Return whether this dataset contains the given Riot champion ID."""
        return int(champion_id) in self._by_id

    def infer(
        self,
        champions: Iterable[int | str] | int | str,
        fixed_lanes: dict[int, str] | None = None,
    ) -> dict[str, Any]:
        """Infer lane assignments, optionally locking known LCU positions.

        fixed_lanes maps Riot champion IDs to lanes such as {41: "TOP"}.
        Example: estimator.infer([41, "Warwick"], fixed_lanes={41: "TOP"})
        """
        if isinstance(champions, (int, str)):
            champions = [champions]
        picked = [self._lookup(champion) for champion in champions]
        if not 1 <= len(picked) <= len(LANES):
            raise ValueError("Pass between 1 and 5 champion picks")

        # Validate and normalize any positions already supplied by the LCU.
        fixed_lanes = fixed_lanes or {}
        fixed_lanes = {int(champ_id): str(lane).upper() for champ_id, lane in fixed_lanes.items()}
        invalid = {lane for lane in fixed_lanes.values() if lane not in LANES}
        if invalid:
            raise ValueError(f"Invalid fixed lane(s): {sorted(invalid)}")
        picked_ids = {champ["champion_id"] for champ in picked}
        unknown_fixed = set(fixed_lanes) - picked_ids
        if unknown_fixed:
            raise ValueError(f"fixed_lanes contains champion IDs not in picks: {sorted(unknown_fixed)}")
        if len(set(fixed_lanes.values())) != len(fixed_lanes):
            raise ValueError("Two known champions cannot be fixed to the same lane")

        # A valid team assignment maps each known champion to a different lane,
        # while preserving any valid position already reported by the LCU.
        candidates = []
        for assignment in itertools.permutations(LANES, len(picked)):
            if any(
                champ["champion_id"] in fixed_lanes
                and assignment[i] != fixed_lanes[champ["champion_id"]]
                for i, champ in enumerate(picked)
            ):
                continue
            log_score = sum(
                math.log(picked[i]["probabilities"][assignment[i]])
                for i in range(len(picked))
            )
            candidates.append((assignment, log_score))

        if not candidates:
            raise ValueError("No valid lane assignment remains after applying fixed_lanes")

        # Stable softmax converts assignment scores to a posterior distribution.
        max_log = max(score for _, score in candidates)
        weights = [math.exp(score - max_log) for _, score in candidates]
        total_weight = sum(weights)
        posterior = [weight / total_weight for weight in weights]

        marginals = [{lane: 0.0 for lane in LANES} for _ in picked]
        best_idx = max(range(len(candidates)), key=lambda idx: candidates[idx][1])
        best_assignment = candidates[best_idx][0]

        for (assignment, _), weight in zip(candidates, posterior):
            for i, lane in enumerate(assignment):
                marginals[i][lane] += weight

        estimates = []
        for i, champ in enumerate(picked):
            ranked = sorted(marginals[i].items(), key=lambda item: item[1], reverse=True)
            estimates.append({
                "champion_id": champ["champion_id"],
                "champion_name": champ["champion_name"],
                "estimated_lane": best_assignment[i],
                "confidence": round(marginals[i][best_assignment[i]], 6),
                "lane_probabilities": {
                    lane: round(marginals[i][lane], 6) for lane in LANES
                },
                "top_alternatives": [
                    {"lane": lane, "probability": round(prob, 6)}
                    for lane, prob in ranked[:3]
                ],
            })

        return {
            "picks": estimates,
            "joint_assignment": [
                {"champion_name": picked[i]["champion_name"], "lane": best_assignment[i]}
                for i in range(len(picked))
            ],
            "joint_assignment_probability": round(posterior[best_idx], 6),
            "assumption": "Each known enemy champion occupies a different lane.",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Infer enemy lanes from LoL pick-rate CSV")
    parser.add_argument("csv", help="Path to lolps_lane_pickrates.csv")
    parser.add_argument(
        "champions",
        nargs="+",
        help="1-5 champion IDs or exact English names, e.g. 41 Warwick Lissandra",
    )
    args = parser.parse_args()

    estimator = LaneEstimator(args.csv)
    result = estimator.infer(args.champions)
    # Keep terminal output compact and ordered by lane, not by champion input order.
    lane_order = {lane: index for index, lane in enumerate(LANES)}
    assignments = sorted(
        result["joint_assignment"],
        key=lambda item: lane_order[item["lane"]],
    )
    print(", ".join(
        f"{LANE_LABELS[item['lane']]} - {item['champion_name']}"
        for item in assignments
    ))


if __name__ == "__main__":
    main()
