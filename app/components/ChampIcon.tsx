"use client";
import { useEffect, useState } from "react";

type NameMap = Record<string, string>; // 한글 이름 → 이미지 ID
let cache: { version: string; map: NameMap } | null = null;
let loading: Promise<void> | null = null;

async function load() {
  const vers = await (await fetch("https://ddragon.leagueoflegends.com/api/versions.json")).json();
  const version = vers[0] as string;
  const json = await (
    await fetch(`https://ddragon.leagueoflegends.com/cdn/${version}/data/ko_KR/champion.json`)
  ).json();
  const map: NameMap = {};
  for (const c of Object.values(json.data) as { id: string; name: string }[]) map[c.name] = c.id;
  cache = { version, map };
}

export default function ChampIcon({ name, size = 40 }: { name?: string; size?: number }) {
  const [data, setData] = useState(cache);

  useEffect(() => {
    if (cache) return;
    loading = loading ?? load().catch(() => { loading = null; });
    loading.then(() => setData(cache));
  }, []);

  const id = name ? data?.map[name] : undefined;
  if (!id || !data) {
    return (
      <div
        style={{ width: size, height: size }}
        className="flex shrink-0 items-center justify-center rounded-lg bg-slate-800 text-xs font-bold text-slate-400"
      >
        {name && name !== "미선택" ? name.slice(0, 1) : "—"}
      </div>
    );
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={`https://ddragon.leagueoflegends.com/cdn/${data.version}/img/champion/${id}.png`}
      alt={name}
      width={size}
      height={size}
      style={{ width: size, height: size }}
      className="shrink-0 rounded-lg"
    />
  );
}
