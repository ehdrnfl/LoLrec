"""Windows entry point for the LoLrec local bridge + recommendation model."""
from __future__ import annotations

import os
import sys
from pathlib import Path


# In a PyInstaller onedir build, bundled data is rooted at sys._MEIPASS.
# In a source checkout, the repository root is two levels above this file.
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
LOCAL_DIR = BUNDLE_ROOT / "local"
MODEL_DIR = BUNDLE_ROOT / "models"

# Restrict browser access to the deployed LoLrec site and local development.
os.environ.setdefault(
    "FRONTEND_ORIGINS",
    "https://lolrec.vercel.app,http://localhost:3000",
)
os.environ.setdefault("LANE_MODEL_PATH", str(MODEL_DIR / "lane_dnn.pt"))
os.environ.setdefault("MATCH_MODEL_PATH", str(MODEL_DIR / "match_dnn.pt"))
os.environ.setdefault("ROLE_MATCHUPS_PATH", str(MODEL_DIR / "role_matchups.csv"))

# model_api.py imports bridge.py as a top-level module.
sys.path.insert(0, str(LOCAL_DIR))

from model_api import app  # noqa: E402
import uvicorn  # noqa: E402


if __name__ == "__main__":
    print("LoLrec 로컬 브리지와 추천 모델을 실행합니다.")
    print("웹사이트: https://lolrec.vercel.app")
    print("종료하려면 이 창을 닫거나 Ctrl+C를 누르세요.")
    uvicorn.run(app, host="127.0.0.1", port=8787, log_level="info")
