"use client";

import { useState } from "react";
import ChampIcon from "./ChampIcon";

export type RoleId = "TOP" | "JUNGLE" | "MID" | "ADC" | "SUPPORT";

type Rec = { champion: string; score: number; reason: string };
type SetKey = "meta" | "safe" | "mine";
type RecSets = Record<SetKey, Rec[]>;

type DraftLike = {
  inChampSelect: boolean;
  myTeam?: { champion: string }[];
  theirTeam?: { champion: string }[];
  myTeamBans?: string[];
  theirTeamBans?: string[];
};

const ROLE_LABEL: Record<RoleId, string> = {
  TOP: "탑", JUNGLE: "정글", MID: "미드", ADC: "바텀", SUPPORT: "서포터",
};

// ===== 임시(placeholder) 데이터: 모델/통계 연결 전까지 사용 =====
const MOCK_PICKS: RecSets = {
  meta: [
    { champion: "아리", score: 1.8, reason: "승률·픽률 종합 점수 상위" },
    { champion: "오리아나", score: 1.5, reason: "승률·픽률 종합 점수 상위" },
    { champion: "아지르", score: 1.2, reason: "승률·픽률 종합 점수 상위" },
    { champion: "신드라", score: 1.0, reason: "승률·픽률 종합 점수 상위" },
  ],
  safe: [
    { champion: "빅토르", score: 0.9, reason: "플레이 많음 · 라인전 편차 낮음" },
    { champion: "라이즈", score: 0.7, reason: "플레이 많음 · 라인전 편차 낮음" },
    { champion: "카시오페아", score: 0.5, reason: "플레이 많음 · 라인전 편차 낮음" },
    { champion: "말파이트", score: 0.4, reason: "플레이 많음 · 라인전 편차 낮음" },
  ],
  mine: [
    { champion: "야스오", score: 1.1, reason: "내 최다 플레이 · 승률 높음" },
    { champion: "요네", score: 0.8, reason: "내 최다 플레이 · 승률 높음" },
    { champion: "제드", score: 0.6, reason: "내 최다 플레이 · 승률 높음" },
    { champion: "탈론", score: 0.5, reason: "내 최다 플레이 · 승률 높음" },
  ],
};

// 밴 라인업 3개: 각 라인업 = 메타 밴 1 + 내 개인 밴 1
const MOCK_BANS = [
  { meta: { champion: "제드", reason: "메타 점수 1위" }, mine: { champion: "아칼리", reason: "내 라인전 승률이 가장 낮은 상대" } },
  { meta: { champion: "야스오", reason: "메타 점수 2위" }, mine: { champion: "카타리나", reason: "내 라인전 승률 낮은 상대 2위" } },
  { meta: { champion: "신드라", reason: "메타 점수 3위" }, mine: { champion: "르블랑", reason: "내 라인전 승률 낮은 상대 3위" } },
];

const SETS: { key: SetKey; label: string; badge: string; color: string }[] = [
  { key: "meta", label: "메타픽", badge: "1순위", color: "border-violet-400/40 text-violet-300" },
  { key: "safe", label: "무난한 픽", badge: "2순위", color: "border-slate-400/40 text-slate-300" },
  { key: "mine", label: "내가 선호하는 픽", badge: "3순위", color: "border-emerald-400/40 text-emerald-300" },
];

// TODO: 모델 연결 시 이 함수만 실제 점수 계산(lib/recommend.ts)으로 교체
function getPickRecs(role: RoleId | null, excluded: Set<string>): RecSets {
  void role;
  const out = {} as RecSets;
  const used = new Set<string>(); // 세트 간 중복 방지 (메타 → 무난 → 선호 순)
  for (const s of SETS) {
    out[s.key] = MOCK_PICKS[s.key]
      .filter((r) => !excluded.has(r.champion) && !used.has(r.champion))
      .slice(0, 3);
    out[s.key].forEach((r) => used.add(r.champion));
  }
  return out;
}

export default function RecommendPanel({
  draft,
  role,
  auto,
  onRoleChange,
}: {
  draft: DraftLike | null;
  role: RoleId | null; // 현재 내 포지션
  auto: boolean; // true면 bridge가 자동 감지한 값
  onRoleChange: (r: RoleId | "") => void; // 수동 선택
}) {
  const [tab, setTab] = useState<"auto" | "ban" | "pick">("auto");

  const bans = [...(draft?.myTeamBans ?? []), ...(draft?.theirTeamBans ?? [])];
  const picks = [...(draft?.myTeam ?? []), ...(draft?.theirTeam ?? [])]
    .map((p) => p.champion)
    .filter((c) => c && c !== "미선택");

  // 자동 모드: 밴이 10개 미만이면 밴 단계, 그 이후는 픽 단계
  const mode = tab === "auto" ? (bans.length < 10 ? "ban" : "pick") : tab;
  const recs = getPickRecs(role, new Set([...bans, ...picks]));

  return (
    <div className="mt-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex gap-1 rounded-lg bg-slate-950/60 p-1 text-xs">
          {([["auto", "자동"], ["ban", "밴 추천"], ["pick", "픽 추천"]] as const).map(([k, l]) => (
            <button
              key={k}
              onClick={() => setTab(k)}
              className={`rounded-md px-3 py-1.5 font-semibold ${
                tab === k ? "bg-indigo-500 text-white" : "text-slate-400"
              }`}
            >
              {l}
            </button>
          ))}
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

      <p className="text-[11px] text-amber-300">
        ※ placeholder 데이터입니다 (추천 모델 연결 전)
      </p>

      {mode === "ban" ? (
        <div className="space-y-3">
          <div className="text-sm font-bold text-white">밴 추천 라인업 3개</div>
          {MOCK_BANS.filter(
            (l) => !bans.includes(l.meta.champion) && !bans.includes(l.mine.champion)
          ).map((l, i) => (
            <div key={i} className="rounded-xl border border-rose-400/30 bg-slate-950/50 p-4">
              <div className="mb-2 text-xs font-bold text-rose-300">라인업 {i + 1}</div>
              <div className="grid gap-2 sm:grid-cols-2">
                <BanCard tag="메타 밴" tagColor="text-violet-300" {...l.meta} />
                <BanCard tag="내 맞춤 밴" tagColor="text-emerald-300" {...l.mine} />
              </div>
            </div>
          ))}
          <p className="text-[11px] text-slate-500">
            메타 7 : 개인 데이터 3 비중으로 계산된 추천입니다.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="text-sm font-bold text-white">
            {role ? `${ROLE_LABEL[role]} 픽 추천` : "픽 추천 (포지션을 선택하세요)"}
          </div>

          {/* 세트별 1위 = 최종 추천 3개 */}
          <div className="grid gap-2 sm:grid-cols-3">
            {SETS.map((s) => {
              const top = recs[s.key][0];
              return (
                <div key={s.key} className={`rounded-xl border bg-slate-950/50 p-4 ${s.color}`}>
                  <div className="text-[11px] font-bold">{s.badge} · {s.label}</div>
                  <div className="mt-2 flex items-center gap-2">
                    <ChampIcon name={top?.champion} size={48} />
                    <div className="text-lg font-black text-white">{top?.champion ?? "—"}</div>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-400">{top?.reason ?? "후보 없음"}</div>
                  {top && <div className="mt-1 text-xs">{top.score.toFixed(1)}점</div>}
                </div>
              );
            })}
          </div>

          {/* 각 세트의 2~3위 후보 */}
          <div className="grid gap-2 sm:grid-cols-3">
            {SETS.map((s) => (
              <div key={s.key} className="rounded-lg border border-slate-800 bg-slate-950/40 p-3">
                <div className="mb-1 text-[11px] text-slate-500">{s.label} 다음 후보</div>
                {recs[s.key].slice(1).map((r) => (
                  <div key={r.champion} className="flex justify-between text-xs text-slate-300">
                    <span className="flex items-center gap-1.5">
                      <ChampIcon name={r.champion} size={20} />
                      {r.champion}
                    </span>
                    <span className="text-slate-500">{r.score.toFixed(1)}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
          <p className="text-[11px] text-slate-500">
            상대 픽이 확정될 때마다 상성에 따라 점수가 갱신됩니다 (모델 연결 후).
          </p>
        </div>
      )}
    </div>
  );
}

function BanCard({ tag, tagColor, champion, reason }: { tag: string; tagColor: string; champion: string; reason: string }) {
  return (
    <div className="rounded-lg bg-slate-900 p-3">
      <div className={`text-[11px] font-bold ${tagColor}`}>{tag}</div>
      <div className="mt-1 flex items-center gap-2">
        <ChampIcon name={champion} size={40} />
        <div>
          <div className="text-sm font-semibold text-white">{champion}</div>
          <div className="text-[11px] text-slate-400">{reason}</div>
        </div>
      </div>
    </div>
  );
}
