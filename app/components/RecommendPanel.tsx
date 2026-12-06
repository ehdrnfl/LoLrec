"use client";

import { useEffect, useState } from "react";
import ChampIcon from "./ChampIcon";

export type RoleId = "TOP" | "JUNGLE" | "MID" | "ADC" | "SUPPORT";

type Player = { champion: string; position: string; positionSource?: string; confidence?: number | null };
type DraftLike = {
  inChampSelect: boolean;
  myTeam?: Player[];
  theirTeam?: Player[];
  myTeamBans?: string[];
  theirTeamBans?: string[];
};
type RecItem = {
  championId: number;
  champion: string;
  score: number;
  expectedGoldDiff15: number;
  roleGames: number;
  reason: string;
};
type RoleRecommendations = {
  mode: "counter" | "safe";
  targetEnemy: { championId: number; champion: string; laneConfidence: number; positionSource: string } | null;
  items: RecItem[];
};
type CompositionWinProbability = {
  available: boolean;
  reason?: string;
  teamWinProbability?: number;
  opponentWinProbability?: number;
  sideNeutral?: boolean;
  interpretation?: string;
  modelMetrics?: {
    roc_auc?: number;
    "accuracy_at_0.5"?: number;
    log_loss?: number;
  } | null;
  missingRoles?: Record<string, string[]>;
};
type ApiResponse = {
  available: boolean;
  message?: string;
  error?: string;
  recommendationsByRole?: Record<string, RoleRecommendations>;
  compositionWinProbability?: CompositionWinProbability;
};

const ROLE_LABEL: Record<RoleId, string> = {
  TOP: "탑", JUNGLE: "정글", MID: "미드", ADC: "바텀", SUPPORT: "서포터",
};
const BACKEND_ROLE: Record<RoleId, string> = {
  TOP: "TOP", JUNGLE: "JUNGLE", MID: "MIDDLE", ADC: "BOTTOM", SUPPORT: "UTILITY",
};
const RECOMMENDATIONS_URL = "http://127.0.0.1:8787/api/recommendations";

export default function RecommendPanel({
  draft,
  role,
  auto,
  onRoleChange,
}: {
  draft: DraftLike | null;
  role: RoleId | null;
  auto: boolean;
  onRoleChange: (r: RoleId | "") => void;
}) {
  const [result, setResult] = useState<ApiResponse | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  // Only refresh when picks/bans actually change; the draft page polls more often.
  const draftKey = JSON.stringify({
    active: draft?.inChampSelect,
    blue: draft?.myTeam?.map((p) => [p.champion, p.position, p.positionSource]),
    red: draft?.theirTeam?.map((p) => [p.champion, p.position, p.positionSource]),
    bans: [draft?.myTeamBans, draft?.theirTeamBans],
  });

  useEffect(() => {
    if (!draft?.inChampSelect) {
      setResult(null);
      setError("");
      return;
    }
    let active = true;
    async function refresh() {
      try {
        setLoading(true);
        const response = await fetch(RECOMMENDATIONS_URL, { cache: "no-store" });
        const data = (await response.json()) as ApiResponse;
        if (!response.ok) throw new Error(data.error ?? data.message ?? "추천 API 응답 오류");
        if (active) {
          setResult(data);
          setError(data.available ? "" : (data.error ?? data.message ?? "추천 결과를 아직 사용할 수 없습니다."));
        }
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "로컬 추천 서버에 연결할 수 없습니다.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void refresh();
    const timer = window.setInterval(refresh, 2500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [draft?.inChampSelect, draftKey]);

  const backendRole = role ? BACKEND_ROLE[role] : "";
  const roleResult = backendRole ? result?.recommendationsByRole?.[backendRole] : undefined;
  const composition = result?.compositionWinProbability;

  return (
    <div className="mt-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs font-bold tracking-[0.2em] text-indigo-300">PICK ANALYSIS · DNN</p>
          <h3 className="mt-1 text-lg font-bold text-white">모델 픽 추천</h3>
        </div>
        <div className="flex items-center gap-2 text-xs text-slate-400">
          내 포지션
          {auto && role ? (
            <span className="rounded-md bg-emerald-400/15 px-2 py-1 font-semibold text-emerald-200">
              {ROLE_LABEL[role]} · 자동 감지
            </span>
          ) : (
            <select
              value={role ?? ""}
              onChange={(e) => onRoleChange(e.target.value as RoleId | "")}
              className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
            >
              <option value="">선택</option>
              {(Object.keys(ROLE_LABEL) as RoleId[]).map((r) => (
                <option key={r} value={r}>{ROLE_LABEL[r]}</option>
              ))}
            </select>
          )}
        </div>
      </div>

      <section className="rounded-xl border border-cyan-400/25 bg-cyan-950/15 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-xs font-bold tracking-[0.15em] text-cyan-300">FULL COMPOSITION · MATCH DNN</p>
            <h4 className="mt-1 font-bold text-white">현재 조합 예상 승률</h4>
          </div>
          {composition?.available && typeof composition.teamWinProbability === "number" && (
            <div className="text-right">
              <div className="text-2xl font-extrabold text-cyan-200">{(composition.teamWinProbability * 100).toFixed(1)}%</div>
              <div className="text-[11px] text-slate-400">아군 조합 · 진영 중립 추정</div>
            </div>
          )}
        </div>
        {composition?.available ? (
          <p className="mt-2 text-xs text-slate-400">{composition.interpretation} 이 값은 완성된 양 팀 5개 포지션이 확인된 경우에만 표시됩니다.</p>
        ) : (
          <p className="mt-2 text-xs text-slate-400">{composition?.reason ??
              (result
              ? "조합 승률 정보가 앱에서 오지 않았어요. LoLrec 앱을 최신 버전으로 업데이트하고 다시 실행해 주세요."
              : draft?.inChampSelect
                ? "현재 조합 정보를 불러오고 있어요."
                  : "밴픽창에 들어가면 조합 승률을 확인할 수 있어요.")}</p>
        )}
        {composition?.available && composition.modelMetrics?.roc_auc !== undefined && (
          <p className="mt-1 text-[11px] text-amber-300">테스트 AUC {(composition.modelMetrics.roc_auc * 100).toFixed(1)}% — 현재 모델 성능은 참고 수준이므로 실제 승률 예측으로 단정하지 마세요.</p>
        )}
      </section>

      {!role ? (
        <p className="rounded-lg border border-slate-700 bg-slate-950/50 p-3 text-sm text-slate-400">먼저 내 포지션을 선택하세요.</p>
      ) : error ? (
        <p className="rounded-lg border border-amber-700/40 bg-amber-950/20 p-3 text-sm text-amber-200">{error}</p>
      ) : !roleResult ? (
        <p className="rounded-lg border border-slate-700 bg-slate-950/50 p-3 text-sm text-slate-400">{loading ? "추천을 계산 중입니다…" : "현재 포지션의 추천을 기다리는 중입니다."}</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-semibold text-white">
              {ROLE_LABEL[role]} {roleResult.mode === "counter" ? "카운터 후보" : "선픽 안정 후보"}
            </p>
            <span className="rounded-full border border-slate-700 px-2 py-1 text-[11px] text-slate-400">
              {roleResult.mode === "counter"
                ? `상대 ${roleResult.targetEnemy?.champion ?? "픽"} 기준 · 라인 신뢰도 ${Math.round((roleResult.targetEnemy?.laneConfidence ?? 0) * 100)}%`
                : "해당 라인의 주요 상대 챔피언 평균"}
            </span>
          </div>
          <div className="grid gap-2 sm:grid-cols-3">
            {roleResult.items.slice(0, 3).map((item, index) => (
              <article key={item.championId} className="rounded-xl border border-indigo-400/25 bg-slate-950/60 p-3">
                <div className="text-[11px] font-bold text-indigo-300">추천 {index + 1}</div>
                <div className="mt-2 flex items-center gap-2">
                  <ChampIcon name={item.champion} size={42} />
                  <div className="min-w-0">
                    <div className="truncate font-bold text-white">{item.champion}</div>
                    <div className="text-xs text-emerald-300">라인 우위 추정 {(item.score * 100).toFixed(1)}%</div>
                  </div>
                </div>
                <div className="mt-2 text-[11px] text-slate-400">예상 15분 골드 차 {item.expectedGoldDiff15.toLocaleString()} · 포지션 표본 {item.roleGames.toLocaleString()}경기</div>
              </article>
            ))}
          </div>
          {roleResult.items.length === 0 && (
            <p className="text-sm text-slate-400">현재 조건에서 추천 후보가 없습니다. 모델 파일과 역할별 학습 CSV를 확인하세요.</p>
          )}
          <p className="text-[11px] text-slate-500">점수는 학습 데이터 기반의 후보 순위 참고값이며 승리를 보장하지 않습니다.</p>
        </>
      )}
    </div>
  );
}
