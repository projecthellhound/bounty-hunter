import { NextResponse } from "next/server";
import { PAYLOAD_SOURCES, parsePayloadList } from "@/lib/payloadSources";

// GET /api/payloads?class=XSS
// Fetches the live payload list(s) for a vuln class and returns clean, copy-
// ready lines. Never throws at the caller: if the network is unreachable, a
// source 404s, or the class has no live source, it returns { ok:true, items:[] }
// and the client shows the hand-curated built-in set instead. Each upstream
// fetch is cached for a day and capped, so this stays cheap.

export const dynamic = "force-dynamic"; // the class is a query param

async function fetchList(url: string): Promise<string | null> {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 6000); // don't let a slow mirror hang the panel
  try {
    const r = await fetch(url, { signal: ctl.signal, next: { revalidate: 86400 } });
    if (!r.ok) return null;
    return await r.text();
  } catch {
    return null; // offline / blocked / timeout -> caller falls back to built-in
  } finally {
    clearTimeout(t);
  }
}

export async function GET(req: Request) {
  const id = (new URL(req.url).searchParams.get("class") || "").toUpperCase();
  const sources = PAYLOAD_SOURCES[id];
  if (!sources || sources.length === 0) {
    return NextResponse.json({ ok: true, source: null, items: [] });
  }

  const groups: { label: string; items: string[] }[] = [];
  for (const s of sources) {
    const raw = await fetchList(s.url);
    if (!raw) continue;
    const items = parsePayloadList(raw);
    if (items.length) groups.push({ label: s.label, items });
  }

  const flat = Array.from(new Set(groups.flatMap((g) => g.items))).slice(0, 600);
  return NextResponse.json({
    ok: true,
    source: groups.map((g) => g.label).join(", ") || null,
    count: flat.length,
    items: flat,
  });
}
