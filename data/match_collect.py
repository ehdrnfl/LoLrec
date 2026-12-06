#!/usr/bin/env python3
"""Collect recent ranked-solo matches played by every currently listed KR Master+ account.

Uses Riot's official League-V4 and Match-V5 APIs. Progress is checkpointed in SQLite.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sqlite3
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

PLATFORM = "kr"
PLATFORM_HOST = "https://kr.api.riotgames.com"
REGIONAL_HOST = "https://asia.api.riotgames.com"
QUEUE_ID = 420  # Ranked Solo/Duo
QUEUE_NAME = "RANKED_SOLO_5x5"
ROLES = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
ROLE_LABELS = {"TOP": "TOP", "JUNGLE": "JUNGLE", "MIDDLE": "MIDDLE", "BOTTOM": "BOTTOM", "UTILITY": "UTILITY"}

MATCH_COLUMNS = [
    "match_id", "patch", "game_creation_utc", "queue_id", "duration_seconds",
    "winner_team", "blue_win", "collection_status",
]
ROLE_COLUMNS = [
    "match_id", "patch", "position", "blue_champion_id", "blue_champion",
    "red_champion_id", "red_champion", "blue_gold_15", "red_gold_15",
    "gold_diff_15", "frame_time_ms", "winner_team", "blue_win",
]


class RiotClient:
    # The supplied key allows 100 requests / 120 seconds; that is the
    # bottleneck, so keep a safe, smooth cadence just under that ceiling.
    MIN_RIOT_REQUEST_INTERVAL = 1.205

    def __init__(self, api_key: str):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "LoL-Match-Research-Collector/1.0"})
        self.api_key = api_key
        self.last_riot_request = 0.0

    def _wait_for_riot_slot(self) -> None:
        wait = self.last_riot_request + self.MIN_RIOT_REQUEST_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.last_riot_request = time.monotonic()

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        host = (urlparse(url).hostname or "").lower()
        is_riot_api = host.endswith(".api.riotgames.com") or host == "api.riotgames.com"
        while True:
            headers = None
            if is_riot_api:
                self._wait_for_riot_slot()
                headers = {"X-Riot-Token": self.api_key}
            try:
                response = self.session.get(url, params=params, headers=headers, timeout=60)
            except requests.RequestException as exc:
                print(f"[네트워크 재시도] {exc}", flush=True)
                time.sleep(5)
                continue

            if response.status_code == 429:
                try:
                    wait = max(1, int(response.headers.get("Retry-After", "10")))
                except ValueError:
                    wait = 10
                print(f"[요청 제한 429] {wait}초 대기 후 재시도", flush=True)
                time.sleep(wait)
                continue
            if response.status_code in (500, 502, 503, 504):
                print(f"[Riot 일시 오류 {response.status_code}] 10초 후 재시도", flush=True)
                time.sleep(10)
                continue
            if response.status_code == 401:
                raise RuntimeError("Riot API가 401을 반환했습니다. API 키가 만료/오입력되었는지 확인하세요.")
            if response.status_code == 403:
                raise RuntimeError("Riot API가 403을 반환했습니다. API 키 권한이나 Riot 정책을 확인하세요.")
            if response.status_code == 404:
                raise requests.HTTPError("404 not found", response=response)
            response.raise_for_status()
            return response.json()


def patch_key(version: str) -> tuple[int, int] | None:
    try:
        pieces = version.split(".")
        return int(pieces[0]), int(pieces[1])
    except (ValueError, IndexError, AttributeError):
        return None


def latest_three_patches(client: RiotClient) -> list[str]:
    versions = client.get_json("https://ddragon.leagueoflegends.com/api/versions.json")
    selected: list[str] = []
    seen: set[tuple[int, int]] = set()
    for version in versions:
        key = patch_key(version)
        if key and key not in seen:
            selected.append(f"{key[0]}.{key[1]}")
            seen.add(key)
        if len(selected) == 3:
            break
    if len(selected) < 3:
        raise RuntimeError("Data Dragon에서 최신 3개 패치를 확인하지 못했습니다.")
    return selected


def champion_names(client: RiotClient, patch: str) -> dict[int, str]:
    # Champion names are only labels; collection continues with numeric IDs if this request fails.
    version = None
    versions = client.get_json("https://ddragon.leagueoflegends.com/api/versions.json")
    for item in versions:
        if patch_key(item) == patch_key(patch):
            version = item
            break
    if not version:
        return {}
    try:
        payload = client.get_json(f"https://ddragon.leagueoflegends.com/cdn/{version}/data/ko_KR/champion.json")
        return {int(item["key"]): item["name"] for item in payload.get("data", {}).values()}
    except Exception as exc:
        print(f"[안내] 챔피언 한국어 이름을 불러오지 못했습니다: {exc}", flush=True)
        return {}


def connect_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS accounts (
            puuid TEXT PRIMARY KEY, tier TEXT NOT NULL, page_start INTEGER NOT NULL DEFAULT 0,
            finished INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS matches (
            match_id TEXT PRIMARY KEY, patch TEXT, game_creation_utc TEXT, queue_id INTEGER,
            duration_seconds INTEGER, winner_team TEXT, blue_win INTEGER,
            collection_status TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS role_matchups (
            match_id TEXT NOT NULL, position TEXT NOT NULL, patch TEXT,
            blue_champion_id INTEGER, blue_champion TEXT, red_champion_id INTEGER, red_champion TEXT,
            blue_gold_15 INTEGER, red_gold_15 INTEGER, gold_diff_15 INTEGER,
            frame_time_ms INTEGER, winner_team TEXT, blue_win INTEGER,
            PRIMARY KEY(match_id, position)
        );
        CREATE INDEX IF NOT EXISTS idx_matches_patch ON matches(patch);
        CREATE TABLE IF NOT EXISTS collector_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """)
    db.commit()
    return db


def get_accounts(client: RiotClient, db: sqlite3.Connection) -> int:
    tiers = [
        ("MASTER", f"{PLATFORM_HOST}/lol/league/v4/masterleagues/by-queue/{QUEUE_NAME}"),
        ("GRANDMASTER", f"{PLATFORM_HOST}/lol/league/v4/grandmasterleagues/by-queue/{QUEUE_NAME}"),
        ("CHALLENGER", f"{PLATFORM_HOST}/lol/league/v4/challengerleagues/by-queue/{QUEUE_NAME}"),
    ]
    total_entries = 0
    for tier, url in tiers:
        league = client.get_json(url)
        entries = league.get("entries", [])
        print(f"{tier}: {len(entries):,}개 계정 항목", flush=True)
        for entry in entries:
            puuid = entry.get("puuid")
            if not puuid:
                summoner_id = entry.get("summonerId")
                if not summoner_id:
                    continue
                try:
                    summoner = client.get_json(f"{PLATFORM_HOST}/lol/summoner/v4/summoners/{summoner_id}")
                    puuid = summoner.get("puuid")
                except requests.HTTPError as exc:
                    print(f"[계정 건너뜀] summoner 조회 실패: {exc}", flush=True)
                    continue
            if puuid:
                db.execute("INSERT INTO accounts(puuid,tier) VALUES(?,?) ON CONFLICT(puuid) DO UPDATE SET tier=excluded.tier", (puuid, tier))
                total_entries += 1
        db.commit()
    return total_entries


def export_csv(db: sqlite3.Connection, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for table, columns, filename in [
        ("matches", MATCH_COLUMNS, "matches.csv"),
        ("role_matchups", ROLE_COLUMNS, "role_matchups.csv"),
    ]:
        path = out_dir / filename
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in db.execute(f"SELECT {','.join(columns)} FROM {table} ORDER BY match_id"):
                writer.writerow(dict(row))


def get_match_ids(client: RiotClient, puuid: str, start: int) -> list[str]:
    return client.get_json(
        f"{REGIONAL_HOST}/lol/match/v5/matches/by-puuid/{puuid}/ids",
        params={"queue": QUEUE_ID, "start": start, "count": 100},
    )


def game_patch(info: dict[str, Any]) -> str | None:
    key = patch_key(info.get("gameVersion", ""))
    return f"{key[0]}.{key[1]}" if key else None


def get_15m_frame(timeline: dict[str, Any]) -> tuple[dict[str, Any] | None, int | None]:
    frames = timeline.get("info", {}).get("frames", [])
    if not frames:
        return None, None
    target = 900_000
    candidates = [(abs(int(frame.get("timestamp", 0)) - target), frame) for frame in frames]
    delta, frame = min(candidates, key=lambda pair: pair[0])
    if delta > 30_000:
        return None, None
    return frame.get("participantFrames", {}), int(frame.get("timestamp", 0))


def save_unusable(db: sqlite3.Connection, match_id: str, status: str, patch: str | None = None) -> None:
    db.execute("INSERT OR IGNORE INTO matches(match_id,patch,collection_status) VALUES(?,?,?)", (match_id, patch, status))
    db.commit()


def collect_match(client: RiotClient, db: sqlite3.Connection, match_id: str, target_patches: set[str], names: dict[int, str]) -> tuple[str | None, bool]:
    """Return (patch, older_than_window)."""
    existing = db.execute("SELECT patch, collection_status FROM matches WHERE match_id=?", (match_id,)).fetchone()
    if existing and existing["collection_status"] != "pending_timeline":
        patch = existing["patch"]
        if patch and patch_key(patch) and patch_key(patch) < min(patch_key(p) for p in target_patches if patch_key(p)):
            return patch, True
        return patch, False
    # If the process stopped after saving match details but before its timeline,
    # retry that match instead of silently treating it as complete.

    try:
        detail = client.get_json(f"{REGIONAL_HOST}/lol/match/v5/matches/{match_id}")
    except requests.HTTPError as exc:
        save_unusable(db, match_id, f"detail_http_{getattr(exc.response, 'status_code', 'error')}")
        return None, False
    info = detail.get("info", {})
    patch = game_patch(info)
    if not patch:
        save_unusable(db, match_id, "missing_patch")
        return None, False
    oldest = min(patch_key(p) for p in target_patches if patch_key(p))
    if patch_key(patch) < oldest:
        save_unusable(db, match_id, "outside_patch_window", patch)
        return patch, True
    if patch not in target_patches:
        save_unusable(db, match_id, "patch_not_selected", patch)
        return patch, False

    # These are already queue-filtered, but check again before saving.
    if int(info.get("queueId", -1)) != QUEUE_ID:
        save_unusable(db, match_id, "not_ranked_solo", patch)
        return patch, False

    participants = info.get("participants", [])
    blue = next((t for t in info.get("teams", []) if int(t.get("teamId", 0)) == 100), {})
    red = next((t for t in info.get("teams", []) if int(t.get("teamId", 0)) == 200), {})
    blue_win_bool = bool(blue.get("win", False))
    winner = "BLUE" if blue_win_bool else ("RED" if red.get("win") else None)
    creation_ms = info.get("gameCreation")
    created = dt.datetime.fromtimestamp(creation_ms / 1000, tz=dt.timezone.utc).isoformat() if creation_ms else ""
    status = "collected"
    db.execute("""INSERT OR REPLACE INTO matches
        (match_id,patch,game_creation_utc,queue_id,duration_seconds,winner_team,blue_win,collection_status)
        VALUES(?,?,?,?,?,?,?,?)""",
        (match_id, patch, created, int(info.get("queueId", QUEUE_ID)), int(info.get("gameDuration", 0)), winner, int(blue_win_bool), "pending_timeline"))
    db.commit()

    try:
        timeline = client.get_json(f"{REGIONAL_HOST}/lol/match/v5/matches/{match_id}/timeline")
    except requests.HTTPError as exc:
        db.execute("UPDATE matches SET collection_status=? WHERE match_id=?", (f"timeline_http_{getattr(exc.response, 'status_code', 'error')}", match_id))
        db.commit()
        return patch, False
    frame_participants, frame_time = get_15m_frame(timeline)
    if frame_participants is None:
        db.execute("UPDATE matches SET collection_status='no_15m_frame' WHERE match_id=?", (match_id,))
        db.commit()
        return patch, False

    role_candidates: dict[str, list[dict[str, Any]]] = {}
    for participant in participants:
        role = participant.get("teamPosition")
        team = int(participant.get("teamId", 0))
        if role in ROLES and team in (100, 200):
            role_candidates.setdefault(f"{team}_{role}", []).append(participant)

    # Ambiguous duplicate role assignments are omitted rather than guessed.
    by_role = {key: value[0] for key, value in role_candidates.items() if len(value) == 1}
    added = 0
    for role in ROLES:
        b = by_role.get(f"100_{role}")
        r = by_role.get(f"200_{role}")
        if not b or not r:
            continue
        bpid, rpid = str(b.get("participantId")), str(r.get("participantId"))
        bframe, rframe = frame_participants.get(bpid), frame_participants.get(rpid)
        if not bframe or not rframe or "totalGold" not in bframe or "totalGold" not in rframe:
            continue
        bg, rg = int(bframe["totalGold"]), int(rframe["totalGold"])
        bc, rc = int(b.get("championId", 0)), int(r.get("championId", 0))
        db.execute("""INSERT OR REPLACE INTO role_matchups
            (match_id,patch,position,blue_champion_id,blue_champion,red_champion_id,red_champion,
             blue_gold_15,red_gold_15,gold_diff_15,frame_time_ms,winner_team,blue_win)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (match_id, patch, role, bc, names.get(bc, str(bc)), rc, names.get(rc, str(rc)), bg, rg, bg-rg, frame_time, winner, int(blue_win_bool)))
        added += 1
    final_status = "collected" if added else "no_valid_role_matchups"
    db.execute("UPDATE matches SET collection_status=? WHERE match_id=?", (final_status, match_id))
    db.commit()
    return patch, False


def run(args: argparse.Namespace) -> None:
    api_key = os.environ.get("RIOT_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("RIOT_API_KEY 환경변수가 없습니다. 실행 안내의 PowerShell 단계를 먼저 따라 하세요.")
    client = RiotClient(api_key)
    db = connect_db(Path(args.db))
    saved_patches = db.execute("SELECT value FROM collector_meta WHERE key='target_patches'").fetchone()
    if saved_patches:
        target_patches = json.loads(saved_patches["value"])
        print("기존 DB의 대상 패치 설정을 사용합니다.", flush=True)
    else:
        target_patches = latest_three_patches(client)
        db.execute("INSERT INTO collector_meta(key,value) VALUES('target_patches',?)", (json.dumps(target_patches),))
        db.commit()
    names = champion_names(client, target_patches[0])
    print("대상 패치(최신순): " + ", ".join(target_patches), flush=True)
    account_count = db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    if account_count == 0:
        count = get_accounts(client, db)
        print(f"현재 마스터+ 계정 {count:,}개를 최초 명단으로 저장했습니다.", flush=True)
    else:
        print(f"기존 계정 명단 {account_count:,}개와 진행 체크포인트를 유지합니다. 리그 명단은 다시 조회하지 않습니다.", flush=True)

    # Continue unfinished Grandmaster accounts first, then Master, and defer
    # any unfinished/new Challenger rows until last. This prevents a resumed
    # run from jumping back to newly listed Challengers ahead of the saved cursor.
    rows = db.execute("""SELECT puuid,tier,page_start FROM accounts WHERE finished=0
        ORDER BY CASE tier WHEN 'GRANDMASTER' THEN 0 WHEN 'MASTER' THEN 1 WHEN 'CHALLENGER' THEN 2 ELSE 3 END,
                 puuid""").fetchall()
    total = len(rows)
    processed_matches = 0
    try:
        for account_no, account in enumerate(rows, start=1):
            puuid, tier, start = account["puuid"], account["tier"], int(account["page_start"])
            print(f"\n계정 {account_no:,}/{total:,} ({tier}), match offset={start}", flush=True)
            while True:
                ids = get_match_ids(client, puuid, start)
                if not ids:
                    db.execute("UPDATE accounts SET finished=1 WHERE puuid=?", (puuid,))
                    db.commit()
                    break
                crossed_window = False
                for match_id in ids:
                    patch, old = collect_match(client, db, match_id, set(target_patches), names)
                    processed_matches += 1
                    if processed_matches % 25 == 0:
                        export_csv(db, Path(args.output))
                        total_matches = db.execute("SELECT COUNT(*) FROM matches WHERE collection_status='collected'").fetchone()[0]
                        print(f"  처리한 매치 ID {processed_matches:,}개 / 유효 수집 매치 {total_matches:,}개", flush=True)
                    if old:
                        crossed_window = True
                        break
                if crossed_window or len(ids) < 100:
                    db.execute("UPDATE accounts SET finished=1 WHERE puuid=?", (puuid,))
                    db.commit()
                    break
                start += len(ids)
                db.execute("UPDATE accounts SET page_start=? WHERE puuid=?", (start, puuid))
                db.commit()
                export_csv(db, Path(args.output))
            export_csv(db, Path(args.output))
    except KeyboardInterrupt:
        print("\n중단 요청을 받았습니다. 지금까지 저장된 DB와 CSV를 내보냅니다.", flush=True)
    finally:
        export_csv(db, Path(args.output))
        db.close()
    print(f"\n완료/중단 상태의 CSV: {Path(args.output).resolve()}", flush=True)
    print("같은 명령으로 다시 실행하면 SQLite 체크포인트를 사용해 이어서 진행합니다.", flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="한국 서버 현재 Master+ 계정의 최근 3개 패치 랭크 솔로 매치 수집")
    parser.add_argument("--db", default="data/lol_master_plus.sqlite", help="체크포인트 SQLite 경로")
    parser.add_argument("--output", default="data/output", help="CSV 출력 폴더")
    return parser.parse_args()


if __name__ == "__main__":
    try:
        run(parse_args())
    except Exception as exc:
        print(f"\n오류: {exc}", file=sys.stderr)
        sys.exit(1)
