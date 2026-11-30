"use client";

import { useMemo, useState } from "react";
import type { PayloadGroup } from "@/lib/payloads";
import s from "./PayloadBook.module.css";

// The live payload book: filter across every class, one-click copy on each
// line. Copy uses the same navigator.clipboard pattern the map's MCP snippet
// uses, with a short-lived "Copied" flash.
export default function PayloadBook({ groups }: { groups: PayloadGroup[] }) {
  const [q, setQ] = useState("");
  const [copied, setCopied] = useState("");

  const copy = (key: string, value: string) => {
    navigator.clipboard?.writeText(value).then(() => {
      setCopied(key);
      setTimeout(() => setCopied(""), 1400);
    }).catch(() => {});
  };

  const needle = q.trim().toLowerCase();
  const shown = useMemo(() => {
    if (!needle) return groups;
    return groups
      .map((g) => {
        // A class matches wholesale on its name/id; otherwise filter its lines.
        const groupHit = g.name.toLowerCase().includes(needle) || g.id.toLowerCase().includes(needle);
        const items = groupHit ? g.items : g.items.filter(
          (it) => it.label.toLowerCase().includes(needle) || it.code.toLowerCase().includes(needle) || (it.note || "").toLowerCase().includes(needle)
        );
        return { ...g, items };
      })
      .filter((g) => g.items.length > 0);
  }, [groups, needle]);

  return (
    <div>
      <input
        className={s.filter}
        type="search"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder="Filter payloads — try xss, sleep, metadata, jwt…"
        aria-label="Filter payloads"
        autoComplete="off"
        spellCheck={false}
      />

      {shown.length === 0 && <p className={s.empty}>No payloads match “{q}”.</p>}

      {shown.map((g) => (
        <section key={g.id} id={g.id} className={s.group}>
          <h2 className={s.gname}>
            {g.name} <span className={s.gid}>#{g.id}</span>
          </h2>
          <p className={s.blurb}>{g.blurb}</p>
          <ul className={s.list}>
            {g.items.map((it, i) => {
              const key = `${g.id}:${i}`;
              return (
                <li key={key} className={s.row}>
                  <div className={s.meta}>
                    <span className={s.label}>{it.label}</span>
                    {it.note && <span className={s.note}>{it.note}</span>}
                  </div>
                  <div className={s.codeline}>
                    <code className={s.code}>{it.code}</code>
                    <button
                      type="button"
                      className={s.copy}
                      onClick={() => copy(key, it.code)}
                      aria-label={`Copy ${it.label}`}
                    >
                      {copied === key ? "Copied" : "Copy"}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
