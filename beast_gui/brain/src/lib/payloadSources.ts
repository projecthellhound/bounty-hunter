// Live payload sources — fetched on demand instead of vendoring huge datasets
// onto disk. Each vuln class maps to one or more public raw lists (PayloadsAll-
// TheThings / payloadbox / SecLists). The /api/payloads route fetches + parses
// these; if the network is unreachable or a list 404s, the Brain falls back to
// the hand-curated built-in set in lib/payloads.ts. So it's "vast when online,
// still useful offline" with nothing heavy committed.
//
// URLs are best-effort: a stale one just degrades to the next source, then to
// the built-in set. Keep them raw + line-oriented so parsing stays trivial.

export type PayloadSource = { url: string; label: string };

export const PAYLOAD_SOURCES: Record<string, PayloadSource[]> = {
  XSS: [
    { url: "https://raw.githubusercontent.com/payloadbox/xss-payload-list/master/Intruder/xss-payload-list.txt", label: "payloadbox/xss" },
  ],
  SQLI: [
    { url: "https://raw.githubusercontent.com/payloadbox/sql-injection-payload-list/master/Intruder/detect/Generic_SQLI.txt", label: "payloadbox/sqli" },
    { url: "https://raw.githubusercontent.com/payloadbox/sql-injection-payload-list/master/Intruder/Auth_Bypass.txt", label: "payloadbox/sqli-authbypass" },
  ],
  RCE: [
    { url: "https://raw.githubusercontent.com/payloadbox/command-injection-payload-list/master/command-injection-payload-list.txt", label: "payloadbox/cmdi" },
  ],
  REDIR: [
    { url: "https://raw.githubusercontent.com/payloadbox/open-redirect-payload-list/master/Open-Redirect-payloads.txt", label: "payloadbox/open-redirect" },
  ],
  SSTI: [
    { url: "https://raw.githubusercontent.com/danielmiessler/SecLists/master/Fuzzing/template-engines-expression.txt", label: "SecLists/ssti" },
  ],
  TRAV: [
    { url: "https://raw.githubusercontent.com/danielmiessler/SecLists/master/Fuzzing/LFI/LFI-gracefulsecurity-linux.txt", label: "SecLists/lfi-linux" },
  ],
  INJ: [
    { url: "https://raw.githubusercontent.com/danielmiessler/SecLists/master/Fuzzing/XXE-Fuzzing.txt", label: "SecLists/xxe" },
  ],
  NOSQL: [
    { url: "https://raw.githubusercontent.com/danielmiessler/SecLists/master/Fuzzing/Databases/NoSQL.txt", label: "SecLists/nosql" },
  ],
  SSRF: [
    { url: "https://raw.githubusercontent.com/danielmiessler/SecLists/master/Fuzzing/SSRF-Payloads.txt", label: "SecLists/ssrf" },
  ],
};

// Parse a raw list into clean, copy-ready lines: strip comments/blank lines,
// trim, dedupe, and cap so a giant list can't flood the panel or memory.
export function parsePayloadList(raw: string, cap = 400): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const line of raw.split("\n")) {
    const t = line.replace(/\r$/, "").trim();
    if (!t || t.startsWith("#") || t.startsWith("//")) continue;
    if (seen.has(t)) continue;
    seen.add(t);
    out.push(t);
    if (out.length >= cap) break;
  }
  return out;
}
