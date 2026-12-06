"use client";

import { useEffect, useState } from "react";
import ChampIcon from "./ChampIcon";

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
  minUniqueGames?: number;
  items?: BanItem[];
  message?: string;
  error?: string;
};

export default function BanPanel({ active }: { active: boolean }) {
  const [data, setData] = useState<BanResponse | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!active) {
      setData(null);
      setError("");
      return;
    }
    let alive = true;
    const refresh = async () => {
      try {
        const response = await fetch("http://127.0.0.1:8787/api/recommendations", { cache: "no-store" });
        const body = (await response.json()) as { banRecommendations?: BanResponse; error?: string };
        if (!response.ok) throw new Error(body.error ?? "밴 추천 API 응답 오류");
        if (alive) {
          setData(body.banRecommendations ?? null);
          setError(body.banRecommendations?.error ?? "");
        }
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "밴 추천 서버에 연결할 수 없습니다.");
      }
    };
    void refresh();
    const timer = window.setInterval(refresh, 2500);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [active]);

  if (!active) return null;

  return (
    <section className="mt-4 rounded-xl border border-rose-400/25 bg-rose-950/15 p-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <p className="text-xs font-bold tracking-[0.18em] text-rose-300">BAN ANALYSIS · MATCH DATA</p>
          <h3 className="mt-1 text-lg font-bold text-white">승률 기반 밴 후보</h3>
        </div>
        <p className="text-[11px] text-slate-400">포지션별 고유 경기 {data?.minUniqueGames?.toLocaleString() ?? 1000}회 이상</p>
      </div>

      {error ? (
        <p className="mt-3 text-sm text-amber-200">{error}</p>
      ) : !data ? (
        <p className="mt-3 text-sm text-slate-400">밴 후보를 불러오는 중입니다…</p>
      ) : data.items?.length ? (
        <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
          {data.items.map((item, index) => (
            <article key={item.championId} className="rounded-lg border border-rose-400/20 bg-slate-950/60 p-3">
              <div className="text-[11px] font-bold text-rose-300">밴 후보 {index + 1}</div>
              <div className="mt-2 flex items-center gap-2">
                <ChampIcon name={item.champion} size={38} />
                <div className="min-w-0">
                  <div className="truncate font-bold text-white">{item.champion}</div>
                  <div className="text-xs text-slate-400">주요 포지션 · {item.positionLabel}</div>
                </div>
              </div>
              <div className="mt-2 text-sm font-semibold text-rose-200">승률 {item.winRatePercent.toFixed(2)}%</div>
              <div className="text-[11px] text-slate-400">{item.wins.toLocaleString()}승 / 고유 경기 {item.uniqueGames.toLocaleString()}회</div>
            </article>
          ))}
        </div>
      ) : (
        <p className="mt-3 text-sm text-slate-400">{data.message ?? "기준을 충족하는 후보가 없습니다."}</p>
      )}
      <p className="mt-3 text-[11px] text-slate-500">관측 데이터의 포지션별 승률 순위입니다. 해당 챔피언을 밴했을 때의 인과적 승률 변화나 조합별 위협도는 추정하지 않습니다.</p>
    </section>
  );
}
