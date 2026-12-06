"""Launch this module instead of bridge.py to add model recommendations.

From repository root:
  python -m uvicorn model_api:app --app-dir local --host 127.0.0.1 --port 8787
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import HTTPException

# Import the existing LCU bridge and extend its same FastAPI app.
from bridge import app, get_draft  # noqa: E402
from counterpick_model import CounterpickRecommender  # noqa: E402

LOCAL_DIR = Path(__file__).resolve().parent
MODEL_PATH = Path(os.getenv("LANE_MODEL_PATH", str(LOCAL_DIR / "models" / "lane_dnn.pt")))
MATCH_MODEL_PATH = Path(os.getenv("MATCH_MODEL_PATH", str(LOCAL_DIR / "models" / "match_dnn.pt")))
MATCHUP_CSV = Path(os.getenv("ROLE_MATCHUPS_PATH", str(LOCAL_DIR / "role_matchups.csv")))

try:
    RECOMMENDER: CounterpickRecommender | None = CounterpickRecommender(
        model_path=MODEL_PATH,
        matchup_csv=MATCHUP_CSV,
        min_role_games=int(os.getenv("MIN_ROLE_GAMES", "50")),
        top_k=int(os.getenv("RECOMMENDATION_TOP_K", "5")),
        match_model_path=MATCH_MODEL_PATH,
    )
    MODEL_ERROR = ""
    print(f"[라인전 모델] 로드 완료: {MODEL_PATH}")
    if RECOMMENDER.match_model is not None:
        print(f"[조합 승률 모델] 로드 완료: {MATCH_MODEL_PATH}")
    else:
        print(f"[조합 승률 모델 사용 불가] {RECOMMENDER.match_model_error}")
except Exception as exc:
    # Keep live LCU draft endpoints available if model files are not installed yet.
    RECOMMENDER = None
    MODEL_ERROR = str(exc)
    print(f"[추천 모델 사용 불가] {MODEL_ERROR}")


@app.get("/api/recommendations")
def get_recommendations():
    """Return per-role counterpicks or blind-pick scores from the current LCU draft."""
    try:
        draft = get_draft()
    except HTTPException as exc:
        return {"available": False, "error": str(exc.detail)}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"드래프트 상태를 읽지 못했습니다: {exc}") from exc

    if not draft.get("inChampSelect"):
        return {"available": False, "message": draft.get("message", "챔피언 선택 세션이 없습니다.")}
    if RECOMMENDER is None:
        return {"available": False, "error": MODEL_ERROR or "추천 모델을 불러오지 못했습니다."}
    return RECOMMENDER.recommend_all(draft)
