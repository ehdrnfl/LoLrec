"use client";

import { useEffect, useState } from "react";
import ChampIcon from "./ChampIcon";

type RoleId = "TOP" | "JUNGLE" | "MID" | "ADC" | "SUPPORT";

type BanItem = {
  championId: number;
  champion: string;
  position: string;
  positionLabel: string;
  uniqueGames: number;
  wins: number;
  winRate: number;
  winRatePercent: number;
};
type BanResponse = {
  available: boolean;
  positionLabel?: string;
  minUniqueGames?: number;
  items?: BanItem[];
  message?: string;
  error?: string;
};

export default function BanPanel({
  active,
  role,
}: {
  active: boolean;
  role: RoleId | null;
}) {
  const [data, setData] = useState<BanResponse | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!active || !role) {
      setData(null);
      setError("");
      return;
    }

    let alive = true;
    const refresh = async () => {
      try {
        const url = `http://127.0.0.1:8787/api/recommendations?role=${encodeURIComponent(role)}`;
        const response = await fetch(url, { cache: "no-store" });
        const body = (await response.json()) as {
          banRecommendations?: BanResponse;
          error?: string;
        };
        if (!response.ok) throw new Error(body.error ?? "밴 추천 API 응답 오류");
        if (alive) {
          setData(body.banRecommendations ?? null);
          setError(body.banRecommendations?.error ?? "");
        }
      } catch (e) {
        if (alive) {
          setError(e instanceof Error ? e.message : "밴 추천 서버에 연결할 수 없습니다.");
        }
      }
    };

    void refresh();
    const timer = window.setInterval(refresh, 2500);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [active, role]);

  if (!active) return null;

  return (
    <section className="mt-4 rounded-xl border border-rose-400/25 bg-rose-950/15 p-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <p className="text-xs font-bold tracking-[0.18em] text-rose-300">
            BAN ANALYSIS · MATCH DATA
          </p>
          <h3 className="mt-1 text-lg font-bold text-white">내 라인 기준 밴 후보</h3>
        </div>
        <p className="text-[11px] text-slate-400">
          {role ? `포지션별 고유 경기 ${data?.minUniqueGames?.toLocaleString() ?? 1000}회 이상` : "포지션 선택 필요"}
        </p>
      </div>

      {!role ? (
        <p className="mt-3 text-sm text-slate-300">먼저 내 포지션을 선택하면 해당 라인의 챔피언만 밴 후보로 보여드려요.</p>
      ) : error ? (
        <p className="mt-3 text-sm text-amber-200">{error}</p>
      ) : !data ? (
        <p className="mt-3 text-sm text-slate-400">내 라인의 밴 후보를 불러오는 중입니다…</p>
      ) : data.items?.length ? (
        <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
          {data.items.map((item, index) => (
            <article key={item.championId} className="rounded-lg border border-rose-400/20 bg-slate-950/60 p-3">
              <div className="text-[11px] font-bold text-rose-300">밴 후보 {index + 1}</div>
              <div className="mt-2 flex items-center gap-2">
                <ChampIcon name={item.champion} size={38} />
                <div className="min-w-0">
                  <div className="truncate font-bold text-white">{item.champion}</div>
                  <div className="text-xs text-slate-400">내 포지션 · {item.positionLabel}</div>
                </div>
              </div>
              <div className="mt-2 text-sm font-semibold text-rose-200">승률 {item.winRatePercent.toFixed(2)}%</div>
              <div className="text-[11px] text-slate-400">{item.wins.toLocaleString()}승 / 고유 경기 {item.uniqueGames.toLocaleString()}회</div>
            </article>
          ))}
        </div>
      ) : (
        <p className="mt-3 text-sm text-slate-400">{data.message ?? "선택한 포지션에서 기준을 충족하는 후보가 없습니다."}</p>
      )}
      <p className="mt-3 text-[11px] text-slate-500">선택한 포지션의 관측 승률 순위입니다. 밴했을 때의 인과적 승률 변화나 현재 상대 조합의 위협도는 추정하지 않습니다.</p>
    </section>
  );
}
