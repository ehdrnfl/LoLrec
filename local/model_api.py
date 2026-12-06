"""Local API for LoLrec lane, composition, and ban recommendations.

Run from the repository root with:
    python -m uvicorn model_api:app --app-dir local --host 127.0.0.1 --port 8787
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import HTTPException

# Import the existing LCU bridge and extend its FastAPI app.
from bridge import app, get_draft  # noqa: E402
from counterpick_model import CounterpickRecommender  # noqa: E402
from ban_recommender import BanRecommender  # noqa: E402

LOCAL_DIR = Path(__file__).resolve().parent

# Lane and composition models are stored in local/models in the repository.
MODEL_PATH = Path(
    os.getenv("LANE_MODEL_PATH", str(LOCAL_DIR / "models" / "lane_dnn.pt"))
)
MATCH_MODEL_PATH = Path(
    os.getenv("MATCH_MODEL_PATH", str(LOCAL_DIR / "models" / "match_dnn.pt"))
)

# Prefer the live collector output when this repo is nested beside LoLdata/data/output.
# Fall back to the repository-local copy for the GitHub layout.
DEFAULT_MATCHUP_CSV = LOCAL_DIR.parent / "data" / "output" / "role_matchups.csv"
if not DEFAULT_MATCHUP_CSV.is_file():
    DEFAULT_MATCHUP_CSV = LOCAL_DIR.parent / "data" / "role_matchups.csv"
if not DEFAULT_MATCHUP_CSV.is_file():
    DEFAULT_MATCHUP_CSV = LOCAL_DIR / "role_matchups.csv"
MATCHUP_CSV = Path(os.getenv("ROLE_MATCHUPS_PATH", str(DEFAULT_MATCHUP_CSV)))

try:
    RECOMMENDER: CounterpickRecommender | None = CounterpickRecommender(
        model_path=MODEL_PATH,
        matchup_csv=MATCHUP_CSV,
        min_role_games=int(os.getenv("MIN_ROLE_GAMES", "500")),
        top_k=int(os.getenv("RECOMMENDATION_TOP_K", "5")),
        match_model_path=MATCH_MODEL_PATH,
    )
    MODEL_ERROR = ""
    print(f"[라인전 모델] 로드 완료: {MODEL_PATH}")
    if RECOMMENDER.match_model is not None:
        print(f"[조합 승률 모델] 로드 완료: {MATCH_MODEL_PATH}")
    else:
        print(
            "[조합 승률 모델 사용 불가] "
            f"{RECOMMENDER.match_model_error or '모델을 불러오지 못했습니다.'}"
        )
except Exception as exc:
    RECOMMENDER = None
    MODEL_ERROR = str(exc)
    print(f"[추천 모델 사용 불가] {MODEL_ERROR}")

try:
    BAN_RECOMMENDER: BanRecommender | None = BanRecommender(
        matchup_csv=MATCHUP_CSV,
        min_games=int(os.getenv("MIN_BAN_GAMES", "1000")),
        top_k=int(os.getenv("BAN_RECOMMENDATION_TOP_K", "5")),
    )
    BAN_ERROR = ""
    print(f"[밴 추천] 데이터 로드 완료: {MATCHUP_CSV}")
except Exception as exc:
    BAN_RECOMMENDER = None
    BAN_ERROR = str(exc)
    print(f"[밴 추천 사용 불가] {BAN_ERROR}")


@app.get("/api/recommendations")
def get_recommendations():
    """Return draft-based pick, composition-win, and ban recommendations."""
    try:
        draft = get_draft()
    except HTTPException as exc:
        return {"available": False, "error": str(exc.detail)}
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"드래프트 상태를 읽지 못했습니다: {exc}",
        ) from exc

    if not draft.get("inChampSelect"):
        return {
            "available": False,
            "message": draft.get("message", "챔피언 선택 세션이 없습니다."),
        }

    result: dict[str, object] = {"available": True}

    if RECOMMENDER is not None:
        result.update(RECOMMENDER.recommend_all(draft))
        # The model only returns a probability when both teams have all five roles.
        result["compositionWinProbability"] = RECOMMENDER.predict_team_composition(
            draft
        )
    else:
        result["recommendationError"] = MODEL_ERROR or "픽 추천 모델을 불러오지 못했습니다."
        result["compositionWinProbability"] = {
            "available": False,
            "reason": MODEL_ERROR or "조합 승률 모델을 불러오지 못했습니다.",
        }

    if BAN_RECOMMENDER is not None:
        result["banRecommendations"] = BAN_RECOMMENDER.recommend(draft)
    else:
        result["banRecommendations"] = {
            "available": False,
            "minUniqueGames": int(os.getenv("MIN_BAN_GAMES", "1000")),
            "items": [],
            "error": BAN_ERROR or "밴 추천 데이터를 불러오지 못했습니다.",
        }

    return result
