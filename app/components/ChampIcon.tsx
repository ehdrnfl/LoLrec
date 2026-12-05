"use client";
import { useEffect, useState } from "react";

type Map = Record<string, string>; // 한글 이름 → 이미지 ID
let cache: { version: string; map: Map } | null = null;

export default function ChampIcon({ name, size = 40 }: { name: string; size?: number }) {
  const [data, setData] = useState(cache);

  useEffect(() => {
    if (cache) return;
    (async () => {
      const [version] = await (await fetch("https://ddragon.leagueoflegends.com/api/versions.json")).json();
      const json = await (await fetch(`https://ddragon.leagueoflegends.com/cdn/${version}/data/ko_KR/champion.json`)).json();
      const map: Map = {};
      for (const c of Object.values(json.data) as { id: string; name: string }[]) map[c.name] = c.id;
      cache = { version, map };
      setData(cache);
    })();
  }, []);

  const id = data?.map[name];
  if (!id) {
    return (
      <div style={{ width: size, height: size }}
        className="flex items-center justify-center rounded-lg bg-slate-800 text-xs text-slate-400">
        {name?.slice(0, 1) || "—"}
      </div>
    );
  }
  return (
    <img
      src={`https://ddragon.leagueoflegends.com/cdn/${data!.version}/img/champion/${id}.png`}
      alt={name} width={size} height={size} className="rounded-lg"
    />
  );
}
