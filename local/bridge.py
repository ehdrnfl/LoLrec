"""Local LoL LCU bridge with live enemy-lane estimation.

Keep this file beside lane_estimator.py and lolps_lane_pickrates.csv.
Run: python -m uvicorn bridge:app --host 127.0.0.1 --port 8787
"""

import os
from pathlib import Path

import requests
import urllib3
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from lane_estimator import LaneEstimator

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_DIR = Path(__file__).resolve().parent
LOCKFILE = Path(r"C:\Riot Games\League of Legends\lockfile")
CSV_PATH = BASE_DIR / "lolps_lane_pickrates.csv"
FRONTEND_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "FRONTEND_ORIGINS",
        "https://lolrec.vercel.app,http://localhost:3000",
    ).split(",")
    if origin.strip()
]


if not CSV_PATH.exists():
    raise FileNotFoundError(
        f"Pick-rate CSV not found: {CSV_PATH}. Place lolps_lane_pickrates.csv beside bridge.py."
    )

LANE_ESTIMATOR = LaneEstimator(CSV_PATH)

LANE_TO_LCU_POSITION = {
    "TOP": "top",
    "JUNGLE": "jungle",
    "MID": "middle",
    "BOT": "bottom",
    "SUPPORT": "utility",
}
LCU_POSITION_TO_LANE = {
    "top": "TOP",
    "jungle": "JUNGLE",
    "middle": "MID",
    "mid": "MID",
    "bottom": "BOT",
    "adc": "BOT",
    "utility": "SUPPORT",
    "support": "SUPPORT",
}

app = FastAPI(title="LoLrec Local Bridge")
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["*"],
)


def load_champion_names():
    try:
        versions = requests.get(
            "https://ddragon.leagueoflegends.com/api/versions.json", timeout=10
        )
        versions.raise_for_status()
        version = versions.json()[0]
        response = requests.get(
            f"https://ddragon.leagueoflegends.com/cdn/{version}/data/ko_KR/champion.json",
            timeout=10,
        )
        response.raise_for_status()
        champions = response.json()["data"]
        return {champion["key"]: champion["name"] for champion in champions.values()}
    except (requests.RequestException, KeyError, IndexError):
        return {}


CHAMPION_NAMES = load_champion_names()


def champion_name(champion_id):
    if not champion_id:
        return "미선택"
    return CHAMPION_NAMES.get(str(champion_id), f"챔피언 ID {champion_id}")


def normalize_lcu_position(position):
    value = str(position or "").strip().lower()
    lane = LCU_POSITION_TO_LANE.get(value)
    return LANE_TO_LCU_POSITION.get(lane) if lane else None


def summarize_team(team):
    summarized = []
    for player in team:
        raw_id = player.get("championId") or 0
        try:
            champion_id = int(raw_id)
        except (TypeError, ValueError):
            champion_id = 0

        raw_position = player.get("assignedPosition") or ""
        normalized_position = normalize_lcu_position(raw_position)
        summarized.append(
            {
                "championId": champion_id,
                "champion": champion_name(champion_id),
                "position": normalized_position or "포지션 미정",
                "positionSource": "lcu" if normalized_position else "unknown",
                "confidence": 1.0 if normalized_position else None,
                "_fixedLane": LCU_POSITION_TO_LANE.get(str(raw_position).strip().lower()),
                "cellId": player.get("cellId"),
            }
        )
        
    return summarized   


def add_enemy_lane_estimates(enemy_team):
    """Use LCU positions when present; estimate the remaining visible picks."""
    active = [player for player in enemy_team if player["championId"] > 0]
    supported = [
        player for player in active if LANE_ESTIMATOR.contains_id(player["championId"])
    ]
    if not supported:
        return enemy_team

    champion_ids = [player["championId"] for player in supported]
    fixed_lanes = {
        player["championId"]: player["_fixedLane"]
        for player in supported
        if player["_fixedLane"]
    }

    try:
        result = LANE_ESTIMATOR.infer(champion_ids, fixed_lanes=fixed_lanes)
    except (KeyError, ValueError):
        # Keep draft polling alive if the data or LCU position information is inconsistent.
        return enemy_team

    estimates = {
        pick["champion_id"]: pick
        for pick in result["picks"]
    }
    for player in supported:
        estimate = estimates.get(player["championId"])
        if not estimate:
            continue

        lane = estimate["estimated_lane"]
        player["estimatedLane"] = lane
        player["confidence"] = estimate["confidence"]

        if player["positionSource"] != "lcu":
            player["position"] = LANE_TO_LCU_POSITION[lane]
            player["positionSource"] = "estimated"

    return enemy_team


def _positive_ids(values):
    """Return unique positive champion IDs, ignoring LCU placeholder values."""
    output = []
    seen = set()
    for value in values or []:
        try:
            champion_id = int(value)
        except (TypeError, ValueError):
            continue
        if champion_id > 0 and champion_id not in seen:
            output.append(champion_id)
            seen.add(champion_id)
    return output


def extract_bans(session_data):
    """Read bans from the summary fields and supplement them from completed actions."""
    bans = session_data.get("bans") or {}
    my_bans = _positive_ids(bans.get("myTeamBans"))
    their_bans = _positive_ids(bans.get("theirTeamBans"))

    my_cells = {
        int(player["cellId"])
        for player in session_data.get("myTeam", [])
        if player.get("cellId") is not None
    }
    their_cells = {
        int(player["cellId"])
        for player in session_data.get("theirTeam", [])
        if player.get("cellId") is not None
    }

    # Some LCU responses have empty/partial bans arrays while completed ban
    # actions are already present. Use those actions as a fallback/supplement.
    for action_group in session_data.get("actions") or []:
        if isinstance(action_group, dict):
            action_group = [action_group]
        for action in action_group or []:
            if str(action.get("type", "")).lower() != "ban" or not action.get("completed"):
                continue
            try:
                champion_id = int(action.get("championId") or 0)
                actor_cell_id = int(action.get("actorCellId"))
            except (TypeError, ValueError):
                continue
            if champion_id <= 0:
                continue
            if actor_cell_id in my_cells and champion_id not in my_bans:
                my_bans.append(champion_id)
            elif actor_cell_id in their_cells and champion_id not in their_bans:
                their_bans.append(champion_id)

    return {
        "myTeamBans": [champion_name(champion_id) for champion_id in my_bans],
        "theirTeamBans": [champion_name(champion_id) for champion_id in their_bans],
    }


@app.get("/api/draft")
def get_draft():
    if not LOCKFILE.exists():
        raise HTTPException(
            status_code=503,
            detail="League Client lockfile을 찾지 못했습니다.",
        )

    try:
        parts = LOCKFILE.read_text(encoding="utf-8").strip().split(":")
        if len(parts) < 5:
            raise HTTPException(status_code=503, detail="lockfile 형식을 읽지 못했습니다.")

        _, _, port, token, protocol = parts[:5]
        url = f"{protocol}://127.0.0.1:{port}/lol-champ-select/v1/session"
        response = requests.get(
            url, auth=("riot", token), verify=False, timeout=3
        )

        if response.status_code == 404:
            return {
                "inChampSelect": False,
                "message": "현재 챔피언 선택 세션이 없습니다.",
            }
            


        response.raise_for_status()
        data = response.json()
        timer = data.get("timer") or {}
        ban_lists = extract_bans(data)

        my_team = summarize_team(data.get("myTeam", []))
        enemy_team = add_enemy_lane_estimates(
            summarize_team(data.get("theirTeam", []))
        )

        # Internal helper key is not exposed to the browser.
        for player in my_team + enemy_team:
            player.pop("_fixedLane", None)

        return {
            "inChampSelect": True,
            "phase": timer.get("phase", "단계 정보 없음"),
            "localPlayerCellId": data.get("localPlayerCellId"),
            "myTeam": my_team,
            "theirTeam": enemy_team,
            "myTeamBans": ban_lists["myTeamBans"],
            "theirTeamBans": ban_lists["theirTeamBans"],
        }

    except requests.RequestException as error:
        raise HTTPException(status_code=503, detail=f"LCU 연결 실패: {error}")
