"use client";

import ChampIcon from "./ChampIcon";
import type { RoleId } from "./RecommendPanel";

export type TeamNames = Partial<Record<RoleId, string>>; // 포지션 → 챔피언 한글 이름

// 미니맵 위 위치(%, 왼쪽 위가 0,0). 블루 본진=왼쪽 아래, 레드 본진=오른쪽 위
const POS: Record<"blue" | "red", Record<RoleId, [number, number]>> = {
  blue: {
    TOP: [9, 30],
    JUNGLE: [30, 64],
    MID: [40, 60],
    ADC: [72, 91],
    SUPPORT: [58, 89],
  },
  red: {
    TOP: [30, 9],
    JUNGLE: [70, 36],
    MID: [60, 40],
    ADC: [91, 72],
    SUPPORT: [89, 58],
  },
};

const ROLE_LABEL: Record<RoleId, string> = {
  TOP: "탑", JUNGLE: "정글", MID: "미드", ADC: "바텀", SUPPORT: "서폿",
};
const ROLES = Object.keys(ROLE_LABEL) as RoleId[];

export default function Minimap({
  blue,
  red,
  myRole,
}: {
  blue: TeamNames;
  red: TeamNames;
  myRole: RoleId | null; // 내 포지션 (블루 = 우리 팀 기준)
}) {
  return (
    <div className="relative mx-auto aspect-square w-full max-w-[560px] overflow-hidden rounded-2xl border border-slate-700 bg-[#0b1220]">
      {/* 간단한 협곡 지도 (직접 그린 SVG) */}
      <svg viewBox="0 0 100 100" className="absolute inset-0 h-full w-full">
        <rect width="100" height="100" fill="#0e1a14" />
        {/* 강 */}
        <path d="M0 0 L100 100" stroke="#1d4e6b" strokeWidth="9" opacity="0.55" />
        {/* 정글 영역 느낌의 면 */}
        <polygon points="14,86 14,40 40,64" fill="#13281c" opacity="0.7" />
        <polygon points="86,14 86,60 60,36" fill="#13281c" opacity="0.7" />
        {/* 라인 */}
        <g stroke="#6b7280" strokeWidth="3.2" fill="none" strokeLinecap="round" strokeLinejoin="round" opacity="0.55">
          <path d="M8 92 L8 8 L92 8" />
          <path d="M8 92 L92 92 L92 8" />
          <path d="M12 88 L88 12" />
        </g>
        {/* 본진 */}
        <circle cx="10" cy="90" r="7" fill="#0ea5e9" opacity="0.35" />
        <circle cx="90" cy="10" r="7" fill="#f43f5e" opacity="0.35" />
      </svg>

      <div className="absolute bottom-2 left-3 text-[10px] font-bold tracking-widest text-sky-300/80">BLUE</div>
      <div className="absolute right-3 top-2 text-[10px] font-bold tracking-widest text-rose-300/80">RED</div>

      {(["blue", "red"] as const).flatMap((side) =>
        ROLES.map((role) => {
          const name = (side === "blue" ? blue : red)[role];
          const [x, y] = POS[side][role];
          const isMe = side === "blue" && myRole === role;
          return (
            <div
              key={`${side}-${role}`}
              className="absolute -translate-x-1/2 -translate-y-1/2"
              style={{ left: `${x}%`, top: `${y}%` }}
              title={`${side === "blue" ? "블루" : "레드"} ${ROLE_LABEL[role]}${name ? ` · ${name}` : ""}`}
            >
              <div
                className={`relative rounded-xl p-0.5 ${
                  side === "blue" ? "bg-sky-400" : "bg-rose-400"
                } ${isMe ? "ring-4 ring-amber-300 animate-pulse" : ""} ${name ? "" : "opacity-50"}`}
              >
                <ChampIcon name={name} size={38} />
                {isMe && (
                  <span className="absolute -top-2.5 left-1/2 -translate-x-1/2 rounded bg-amber-300 px-1.5 text-[9px] font-black text-slate-900">
                    ME
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-center text-[9px] font-semibold text-slate-300">
                {ROLE_LABEL[role]}
              </div>
            </div>
          );
        })
      )}
    </div>
  );
}
