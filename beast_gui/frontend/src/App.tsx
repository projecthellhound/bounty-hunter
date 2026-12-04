import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Marked } from "marked";
import { markedHighlight } from "marked-highlight";
import hljs from "highlight.js/lib/common";
import "highlight.js/styles/github-dark.css";
import logo from "./logo.png";
import Brain from "./graph/Brain";
import "./App.css";

// localStorage can THROW (not just return null) in storage-disabled contexts —
// e.g. a WebKit private-mode window, or a browser with site data blocked. The
// app reads it during its first render (panel widths, zoom, layout), so an
// unguarded access white-screens the whole UI. Route everything through this
// so a missing store degrades to defaults instead of crashing.
const LS = {
  get(k: string): string | null {
    try { return localStorage.getItem(k); } catch { return null; }
  },
  set(k: string, v: string): void {
    try { localStorage.setItem(k, v); } catch { /* storage unavailable */ }
  },
  remove(k: string): void {
    try { localStorage.removeItem(k); } catch { /* storage unavailable */ }
  },
};

// marked + syntax highlighting for fenced code blocks (payloads, requests, JSON).
const marked = new Marked(
  markedHighlight({
    emptyLangClass: "hljs",
    langPrefix: "hljs language-",
    highlight(code, lang) {
      const language = lang && hljs.getLanguage(lang) ? lang : "";
      try {
        return language
          ? hljs.highlight(code, { language }).value
          : hljs.highlightAuto(code).value;
      } catch {
        return code;
      }
    },
  })
);

const WS_URL = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
const API = "";

const PROVIDERS = ["ollama", "nvidia", "openai", "anthropic", "gemini"] as const;

type LogKind = "info" | "warn" | "success" | "error" | "finding" | "banner" | "section";

interface UserMsg {
  kind: "user";
  text: string;
}

interface AssistantMsg {
  kind: "assistant";
  text: string;
  streaming?: boolean;
  startedAt?: number;   // ms epoch when the bubble began streaming
  at?: number;          // ms epoch when the turn finished
  elapsedMs?: number;   // generation duration
}

interface StatusLine {
  kind: "log";
  logKind: LogKind;
  text: string;
}

interface ToolCard {
  kind: "tool";
  cardId: string | null;
  tool: string;
  args: Record<string, unknown>;
  result?: unknown;
  done: boolean;
}

type Entry = UserMsg | AssistantMsg | StatusLine | ToolCard;

interface Finding {
  id: number;
  severity: string;
  kind: string;
  title: string;
  endpoint: string;
  note: string;
  affected_hosts: string[];
  report: string | null;
  target?: string;
}

interface ProgramMeta {
  name: string;
  display_name: string;
  targets: string[];
}

type Scope = { kind: "target"; name: string } | { kind: "program"; name: string };

interface CommandMeta {
  name: string;
  aliases: string[];
  description: string;
  usage: string;
  category: string;
}

interface Config {
  orchestrator_provider: string;
  orchestrator_model: string;
  synthesizer_provider: string;
  synthesizer_model: string;
  researcher_handle: string;
  auto_install_missing_tools: boolean;
  show_recaps: boolean;
  fuzz_rate_limit: number;
  max_agent_iterations: number;
  configured_providers: string[];
  provider_keys: Record<string, string>;  // provider → masked preview
}

const SEV_ORDER: Record<string, number> = {
  critical: 0, high: 1, medium: 2, low: 3, info: 4, informational: 4,
};

marked.setOptions({ breaks: true, gfm: true });

function prettyArgs(args: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(args)) {
    if (v == null || v === "") continue;
    let s = typeof v === "string" ? v : JSON.stringify(v);
    if (s.length > 80) s = s.slice(0, 77) + "…";
    parts.push(`${k}=${s}`);
  }
  return parts.join("  ");
}

function resultPreview(result: unknown): string {
  if (result == null) return "";
  if (typeof result === "string") return result;
  try { return JSON.stringify(result, null, 2); } catch { return String(result); }
}

function renderMd(text: string): { __html: string } {
  try {
    let html = marked.parse(text) as string;
    // Give every code block a header bar: language label + Wrap + Copy
    // (buttons handled via delegation in handleCodeClick below).
    html = html
      .replace(/<pre><code([^>]*)>/g, (_m, attrs: string) => {
        const lm = /language-([\w+#.-]+)/.exec(attrs);
        const lang = lm ? lm[1] : "text";
        return (
          '<div class="code-block-wrap"><div class="code-head">' +
          `<span class="code-lang">${lang}</span>` +
          '<span class="code-actions">' +
          '<button class="code-wrap-btn" type="button" title="Toggle word wrap">Wrap</button>' +
          '<button class="code-copy" type="button">Copy</button>' +
          `</span></div><pre><code${attrs}>`
        );
      })
      .replace(/<\/code><\/pre>/g, "</code></pre></div>");
    return { __html: html };
  } catch { return { __html: text }; }
}

// Delegated clicks for code-block controls: Copy copies the <pre> text; Wrap
// toggles soft-wrapping on long lines.
function handleCodeClick(e: React.MouseEvent) {
  const target = e.target as HTMLElement;
  const copyBtn = target.closest(".code-copy") as HTMLElement | null;
  if (copyBtn) {
    const pre = copyBtn.closest(".code-block-wrap")?.querySelector("pre");
    if (!pre) return;
    navigator.clipboard?.writeText(pre.textContent || "").then(() => {
      const orig = copyBtn.textContent;
      copyBtn.textContent = "Copied";
      copyBtn.classList.add("copied");
      setTimeout(() => { copyBtn.textContent = orig; copyBtn.classList.remove("copied"); }, 1300);
    }).catch(() => {});
    return;
  }
  const wrapBtn = target.closest(".code-wrap-btn") as HTMLElement | null;
  if (wrapBtn) {
    const pre = wrapBtn.closest(".code-block-wrap")?.querySelector("pre");
    pre?.classList.toggle("wrap");
    wrapBtn.classList.toggle("on");
  }
}

// The registrable ("apex") domain of a host, so subdomains of one site group
// together like a sitemap: content-service.bugbountymasterclass.com and
// bugbountymasterclass.com both resolve to "bugbountymasterclass.com". IPs and
// localhost are left as-is. A small set of two-part public suffixes is handled.
const _TWO_PART_TLDS = new Set([
  "co.uk", "org.uk", "gov.uk", "ac.uk", "co.jp", "co.in", "com.br", "com.au",
  "net.au", "com.mx", "co.za", "com.sg", "co.kr", "com.tr",
]);
function apexDomain(host: string): string {
  const h = (host || "").trim().toLowerCase().replace(/:\d+$/, "");
  if (!h || h === "localhost" || /^\d{1,3}(\.\d{1,3}){3}$/.test(h)) return h;
  const parts = h.split(".");
  if (parts.length <= 2) return h;
  const last2 = parts.slice(-2).join(".");
  return _TWO_PART_TLDS.has(last2) ? parts.slice(-3).join(".") : last2;
}
// The label shown for a host inside its apex group — just the subdomain part
// (api.google.com under google.com reads as "api"), or the full host if bare.
function subLabel(host: string, apex: string): string {
  const h = host.replace(/:\d+$/, "");
  return h === apex ? h : (h.endsWith("." + apex) ? h.slice(0, -(apex.length + 1)) : h);
}
// "4s" / "1m 20s" — how long the reply took to generate.
function fmtDuration(ms?: number): string {
  if (!ms || ms < 0) return "";
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60), r = s % 60;
  return r ? `${m}m ${r}s` : `${m}m`;
}
// Clock time the reply landed, e.g. "2:45 PM".
function fmtClock(at?: number): string {
  if (!at) return "";
  try { return new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); }
  catch { return ""; }
}

/** Normalize raw saved entries from JSON into strongly-typed Entry objects */
function normalizeEntry(item: any): Entry {
  if (!item || typeof item !== "object") {
    return { kind: "log", logKind: "info", text: String(item) };
  }
  if (item.kind === "user" || item.kind === "assistant") {
    return item as Entry;
  }
  if (item.kind === "tool") {
    return {
      kind: "tool",
      cardId: item.cardId ?? null,
      tool: item.tool || "",
      args: item.args || {},
      result: item.result,
      done: Boolean(item.done),
    };
  }
  if (item.kind === "log") {
    // The server's own echo of what the user typed — distinct from a
    // command's real banner output (e.g. /skills' library header), which
    // must stay a log line, not masquerade as something the user said.
    if (item.logKind === "user_echo") {
      return { kind: "user", text: item.text || "" };
    }
    // If it's a turn end success message, convert to assistant message
    if (item.logKind === "success" && (item.text.length > 80 || item.text.includes("\n") || /\*\*|`/.test(item.text))) {
      return { kind: "assistant", text: item.text };
    }
    return { kind: "log", logKind: item.logKind || "info", text: item.text || "" };
  }
  return { kind: "log", logKind: "info", text: JSON.stringify(item) };
}

// ── inline icons (no emoji in chrome — keeps the UI crisp at any zoom) ──────
const IcoPin = ({ filled }: { filled?: boolean }) => (
  <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"
    fill={filled ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d="M9 4h6l-1 5 3 3v2H7v-2l3-3-1-5z" /><path d="M12 14v6" />
  </svg>
);
const IcoArchive = () => (
  <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <rect x="3" y="4" width="18" height="4" rx="1" /><path d="M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8" /><path d="M10 12h4" />
  </svg>
);
const IcoUnarchive = () => (
  <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <rect x="3" y="4" width="18" height="4" rx="1" /><path d="M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8" /><path d="M12 18v-6M9.5 14l2.5-2.5 2.5 2.5" />
  </svg>
);
const IcoLink = () => (
  <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
    <path d="M10 13a5 5 0 0 0 7 0l2-2a5 5 0 0 0-7-7l-1 1" /><path d="M14 11a5 5 0 0 0-7 0l-2 2a5 5 0 0 0 7 7l1-1" />
  </svg>
);
const IcoUnlink = () => (
  <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
    <path d="M16 7l1-1a5 5 0 0 1 7 7l-2 2M8 17l-1 1a5 5 0 0 1-7-7l2-2" /><path d="M4 4l16 16" />
  </svg>
);
const IcoFolder = () => (
  <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" />
  </svg>
);
const IcoEye = () => (
  <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z" /><circle cx="12" cy="12" r="3" />
  </svg>
);
const IcoEyeOff = () => (
  <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d="M9.9 4.24A9.1 9.1 0 0 1 12 4c6.5 0 10 7 10 7a13.2 13.2 0 0 1-1.67 2.68M6.1 6.1A13.3 13.3 0 0 0 2 12s3.5 7 10 7a9.1 9.1 0 0 0 4-.9" /><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2" /><path d="M3 3l18 18" />
  </svg>
);

export default function App() {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [toasts, setToasts] = useState<{ id: number; text: string; kind: "info" | "success" | "error" }[]>([]);
  const toast = useCallback((text: string, kind: "info" | "success" | "error" = "info") => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, text, kind }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 3200);
  }, []);
  const [targets, setTargets] = useState<string[]>([]);
  const [activeTarget, setActiveTarget] = useState<string>("default");
  const [findings, setFindings] = useState<Finding[]>([]);
  const [programs, setPrograms] = useState<ProgramMeta[]>([]);
  const [collapsedPrograms, setCollapsedPrograms] = useState<Set<string>>(new Set());
  const [sessions, setSessions] = useState<{ id: string; title: string; target: string; updated: number; pinned?: boolean; archived?: boolean; folder?: string }[]>([]);
  const [showArchived, setShowArchived] = useState(false);
  const [collapsedFolders, setCollapsedFolders] = useState<Set<string>>(new Set());
  const [folderEditId, setFolderEditId] = useState("");   // session id whose folder input is open
  const [folderDraft, setFolderDraft] = useState("");
  const [activeSession, setActiveSession] = useState<string>("");
  const [chatSearch, setChatSearch] = useState("");
  const [searchResults, setSearchResults] = useState<{ id: string; title: string; target: string; snippet?: string }[] | null>(null);
  const [renamingId, setRenamingId] = useState("");
  const [renameDraft, setRenameDraft] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [dragOverProg, setDragOverProg] = useState("");
  const [pendingAttach, setPendingAttach] = useState<{ id: string; target: string; program: string; label: string } | null>(null);
  const [addingProgram, setAddingProgram] = useState<string>(""); // program name whose "+ asset" input is open
  const [addAsset, setAddAsset] = useState<string>("");
  const [attachOpen, setAttachOpen] = useState<boolean>(false); // "attach this chat to a program" panel
  const [attachProgram, setAttachProgram] = useState<string>("");
  const [attachTarget, setAttachTarget] = useState<string>("");
  // Rules of engagement / scope box for the active chat's target.
  const [rulesOpen, setRulesOpen] = useState(false);
  const [rulesRaw, setRulesRaw] = useState("");          // persisted policy text
  const [rulesSummary, setRulesSummary] = useState("");  // "N in-scope, M prohibited…"
  const [rulesDraft, setRulesDraft] = useState("");      // textarea buffer
  const [scope, setScope] = useState<Scope>({ kind: "target", name: "default" });
  const [navView, setNavView] = useState<"chat" | "graph" | "settings" | "tester" | "findings" | "tools">(() => (LS.get("beast.navView") === "graph" ? "graph" : "chat"));
  // Settings can be opened straight to a tab/provider (from the model switcher's
  // "add a key" rows) instead of always landing on Models.
  const [settingsInitialTab, setSettingsInitialTab] = useState<string | null>(null);
  const [settingsInitialProvider, setSettingsInitialProvider] = useState<string | null>(null);
  // "Send to Tester" — right-click a URL/token in chat to open a Tester tool
  // pre-filled, Burp-style. testerInit is handed to TesterView on mount.
  const [testerInit, setTesterInit] = useState<{ tool: string; value: string } | null>(null);
  const [ctxMenu, setCtxMenu] = useState<{ x: number; y: number; type: "url" | "jwt"; value: string } | null>(null);
  // Tools panel — direct tool runs streamed over the chat WS, keyed by run_id.
  type ToolRun = { tool: string; log: any[]; result: any; done: boolean };
  const [toolRuns, setToolRuns] = useState<Record<string, ToolRun>>({});
  const runTool = useCallback((tool: string, args: Record<string, any>, target: string) => {
    const runId = Math.random().toString(36).slice(2);
    setToolRuns((m) => ({ ...m, [runId]: { tool, log: [], result: null, done: false } }));
    wsRef.current?.send(JSON.stringify({ type: "run_tool", tool, args, target, run_id: runId }));
    return runId;
  }, []);
  const stopTool = useCallback((runId: string) => {
    wsRef.current?.send(JSON.stringify({ type: "stop_tool_run", run_id: runId }));
  }, []);
  // Hand a Tools result to the AI to investigate. If the target already lives in
  // a program AND has a chat, ask whether to continue that chat or spin up a new
  // one attached to the program; otherwise go straight to the target's chat.
  const [investigate, setInvestigate] = useState<null | { target: string; text: string; program: string; programLabel: string }>(null);
  const [input, setInput] = useState("");
  const [connected, setConnected] = useState(false);
  const [busy, setBusy] = useState(false);
  const [statusLabel, setStatusLabel] = useState("");
  // ── active-model switcher (composer footer, Claude-desktop style) ──────────
  type ModelInfo = { name: string; provider: string; type?: string };
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const [availModels, setAvailModels] = useState<ModelInfo[]>([]);
  const [activeModel, setActiveModel] = useState<{ provider: string; model: string }>({ provider: "", model: "" });
  const [synthModel, setSynthModel] = useState<{ provider: string; model: string }>({ provider: "", model: "" });
  // which role a click retargets. "both" keeps it one model (what most want);
  // split lets power users run a strong orchestrator + a cheaper synthesizer.
  const [modelRole, setModelRole] = useState<"both" | "orchestrator" | "synthesizer">("both");
  const [configuredProviders, setConfiguredProviders] = useState<string[]>([]);
  const refreshModelBar = useCallback(() => {
    fetch(`${API}/api/config`).then((r) => r.json()).then((d) => {
      setActiveModel({ provider: d.orchestrator_provider || "", model: d.orchestrator_model || "" });
      setSynthModel({ provider: d.synthesizer_provider || "", model: d.synthesizer_model || "" });
      setConfiguredProviders(d.configured_providers || []);
    }).catch(() => {});
    fetch(`${API}/api/models`).then((r) => r.json()).then((d) => setAvailModels(d.models || [])).catch(() => {});
  }, []);
  useEffect(() => { refreshModelBar(); }, [refreshModelBar]);
  // re-read after leaving Settings (the model may have changed there)
  useEffect(() => { if (navView === "chat") refreshModelBar(); }, [navView, refreshModelBar]);
  const switchModel = useCallback(async (provider: string, model: string) => {
    const body: Record<string, string> = {};
    if (modelRole !== "synthesizer") { body.orchestrator_provider = provider; body.orchestrator_model = model; setActiveModel({ provider, model }); }
    if (modelRole !== "orchestrator") { body.synthesizer_provider = provider; body.synthesizer_model = model; setSynthModel({ provider, model }); }
    setModelMenuOpen(false);
    const short = model.includes("/") ? model.split("/").pop() : model;
    const who = modelRole === "both" ? "Model" : modelRole === "orchestrator" ? "Orchestrator" : "Synthesizer";
    try {
      await fetch(`${API}/api/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      toast(`${who} → ${short}`, "success");
    } catch { toast("Couldn't switch model", "error"); }
  }, [modelRole, toast]);
  const openKeyForProvider = useCallback((provider: string) => {
    setModelMenuOpen(false);
    setSettingsInitialTab("llm-keys");
    setSettingsInitialProvider(provider);
    setNavView("settings");
  }, []);
  // Remembered layout — panel open/closed state persists across restarts.
  const [leftCollapsed, setLeftCollapsed] = useState(() => LS.get("beast.leftCollapsed") === "1");
  const [rightCollapsed, setRightCollapsed] = useState(() => LS.get("beast.rightCollapsed") !== "0");
  // UI zoom (Ctrl +/-/0) — whole-app scale, remembered across restarts.
  const [uiScale, setUiScale] = useState<number>(() => { const v = Number(LS.get("beast.uiScale")); return v >= 0.7 && v <= 1.6 ? v : 1; });
  // Resizable side panels — widths persist across restarts.
  const [leftW, setLeftW] = useState<number>(() => { const v = Number(LS.get("beast.leftW")); return v >= 180 && v <= 460 ? v : 248; });
  const [rightW, setRightW] = useState<number>(() => { const v = Number(LS.get("beast.rightW")); return v >= 240 && v <= 560 ? v : 324; });
  const [resizing, setResizing] = useState<null | "left" | "right">(null);
  const [report, setReport] = useState<{ title: string; file: string; target: string } | null>(null);
  const [userScrolled, setUserScrolled] = useState(false);
  const [commands, setCommands] = useState<CommandMeta[]>([]);
  const [cmdHighlight, setCmdHighlight] = useState(0);
  // @-mention a target: picker over the composer, triggered by typing "@".
  const [mention, setMention] = useState<{ start: number; end: number; query: string } | null>(null);
  const [mentionHi, setMentionHi] = useState(0);
  // Command palette (Ctrl/Cmd+K): jump to any chat, target, or command by click.
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState("");
  const [paletteIdx, setPaletteIdx] = useState(0);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  // Find-in-chat: search within the open conversation (vs. the sidebar's
  // across-chats search). Highlights matching message rows and jumps between them.
  const [findOpen, setFindOpen] = useState(false);
  const [findQuery, setFindQuery] = useState("");
  const [findCursor, setFindCursor] = useState(0);
  const [findCount, setFindCount] = useState(0);
  const findMatchesRef = useRef<HTMLElement[]>([]);

  const wsRef = useRef<WebSocket | null>(null);
  const logRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const scopeRef = useRef<Scope>(scope);
  useEffect(() => { scopeRef.current = scope; }, [scope]);

  useEffect(() => {
    if (scope.kind === "program") {
      fetch(`${API}/api/findings?program=${encodeURIComponent(scope.name)}`)
        .then((r) => r.json()).then((d) => setFindings(d.findings || [])).catch(() => {});
    }
  }, [scope]);

  const pushEntry = useCallback((e: Entry) => setEntries((prev) => [...prev, e]), []);

  useEffect(() => {
    let closed = false;
    function connect() {
      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;
      // Clear busy on (re)connect — a socket that dropped mid-turn never
      // delivers turn_end, so without this the composer stays disabled forever.
      ws.onopen = () => { setConnected(true); setBusy(false); };
      ws.onclose = () => { setConnected(false); if (!closed) setTimeout(connect, 1500); };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        switch (msg.type) {
          case "targets": setTargets(msg.list || []); break;
          case "tool_run_start":
            setToolRuns((m) => ({ ...m, [msg.run_id]: { tool: msg.tool, log: [], result: null, done: false } }));
            break;
          case "tool_run_log":
            setToolRuns((m) => { const r = m[msg.run_id]; if (!r) return m; return { ...m, [msg.run_id]: { ...r, log: [...r.log, msg.event] } }; });
            break;
          case "tool_run_done":
            setToolRuns((m) => { const r = m[msg.run_id] || { tool: "", log: [] }; return { ...m, [msg.run_id]: { ...r, result: msg.result, done: true } }; });
            break;
          case "scope":
            setRulesRaw(msg.raw || "");
            setRulesSummary(msg.summary || "");
            if (!rulesOpen) setRulesDraft(msg.raw || "");  // keep draft synced while closed
            if (msg.error) toast(msg.error, "error");
            break;
          case "sessions": {
            setSessions(msg.list || []);
            if (msg.active) {
              setActiveSession(msg.active);
              // Keep the active target in step with the active chat's target,
              // so a blank chat reads as scope-free (not the previous target).
              const act = (msg.list || []).find((s: { id: string; target: string }) => s.id === msg.active);
              if (act) { const t = act.target || "default"; setActiveTarget(t); setScope({ kind: "target", name: t }); }
            }
            break;
          }
          case "findings":
            if (msg.target) setActiveTarget(msg.target);
            // A program-wide view aggregates findings across every target in
            // it (fetched separately, below) — a per-target push here would
            // clobber that aggregate with just the one target's findings.
            if (scopeRef.current.kind === "target") setFindings(msg.list || []);
            break;
          case "chat_history":
            // A blank session reports target "" → the chat is scope-free.
            setActiveTarget(msg.target || "default");
            if (msg.session) setActiveSession(msg.session);
            if (Array.isArray(msg.entries)) {
              setEntries(msg.entries.map(normalizeEntry));
            }
            break;
          case "log":
            // The user's own message is already shown optimistically by
            // send() below — the server's user_echo exists only so history
            // replay (chat_history) can reconstruct it later, never live.
            if (msg.kind !== "user_echo") {
              pushEntry({ kind: "log", logKind: msg.kind, text: msg.text });
            }
            break;
          case "status_label": setStatusLabel(msg.text || ""); break;
          case "tool_start":
            pushEntry({ kind: "tool", cardId: msg.card_id ?? null, tool: msg.tool, args: msg.args || {}, done: false });
            break;
          case "tool_result":
            setEntries((prev) => {
              for (let i = prev.length - 1; i >= 0; i--) {
                const e = prev[i];
                if (e.kind === "tool" && !e.done && e.cardId === msg.card_id) {
                  const next = prev.slice();
                  next[i] = { ...e, result: msg.result, done: true };
                  return next;
                }
              }
              return prev;
            });
            break;
          case "token":
            // Grow a live assistant bubble as tokens arrive (real-time stream).
            setEntries((prev) => {
              const last = prev[prev.length - 1];
              if (last && last.kind === "assistant" && last.streaming) {
                const next = prev.slice();
                next[next.length - 1] = { ...last, text: last.text + (msg.text || "") };
                return next;
              }
              return [...prev, { kind: "assistant", text: msg.text || "", streaming: true, startedAt: Date.now() }];
            });
            break;
          case "turn_status": setStatusLabel(msg.text || ""); break;
          case "turn_end":
            setStatusLabel("");
            // Finalize the streamed bubble (or create one if nothing streamed).
            setEntries((prev) => {
              const last = prev[prev.length - 1];
              const now = Date.now();
              if (last && last.kind === "assistant" && last.streaming) {
                const next = prev.slice();
                next[next.length - 1] = {
                  kind: "assistant", text: msg.text || last.text, at: now,
                  elapsedMs: last.startedAt ? now - last.startedAt : undefined,
                };
                return next;
              }
              return msg.text ? [...prev, { kind: "assistant", text: msg.text, at: now }] : prev;
            });
            if (!msg.auto_continue) setBusy(false);
            break;
          case "error":
            pushEntry({ kind: "log", logKind: "error", text: msg.text });
            toast(msg.text || "Something went wrong", "error");
            setBusy(false); setStatusLabel("");
            break;
        }
      };
    }
    connect();
    return () => { closed = true; wsRef.current?.close(); };
  }, [pushEntry]);

  useEffect(() => {
    fetch(`${API}/api/commands`).then((r) => r.json()).then((d) => setCommands(d.commands || [])).catch(() => {});
  }, []);

  // Program membership (which targets live under which program) only
  // changes via /program commands, which also push a fresh "targets" list —
  // piggyback on that same signal instead of polling.
  useEffect(() => {
    fetch(`${API}/api/programs`).then((r) => r.json()).then((d) => setPrograms(d.programs || [])).catch(() => {});
  }, [targets]);

  // Slash-command picker: live while the user is still typing the command
  // token itself ("/" with no space yet) — same idea as the TARGETS list,
  // but for the ~45 commands commands.py registers, so nobody has to
  // memorize /recon, /scope, /program, /loot, /mcp... to use them.
  const slashToken = /^\/(\S*)$/.exec(input.split(" ")[0] ?? "");
  const slashActive = input.startsWith("/") && !input.includes(" ");
  const slashFiltered = slashActive
    ? commands.filter((c) => {
        const q = (slashToken?.[1] || "").toLowerCase();
        return !q || c.name.toLowerCase().includes(q) || c.aliases.some((a) => a.toLowerCase().includes(q));
      }).slice(0, 8)
    : [];

  useEffect(() => { setCmdHighlight(0); }, [input]);
  useEffect(() => { setMentionHi(0); }, [mention?.query]);

  // Targets matching the active @-mention query (most recent first-ish).
  const mentionList = useMemo(() => {
    if (!mention) return [] as string[];
    const q = mention.query.toLowerCase();
    return targets.filter((t) => t && t !== "default" && (!q || t.toLowerCase().includes(q))).slice(0, 8);
  }, [mention, targets]);

  // Recompute the @-mention token from the textarea value + caret position.
  const updateMention = useCallback((value: string, caret: number) => {
    const pre = value.slice(0, caret);
    const m = /(^|\s)@([\w.\-]*)$/.exec(pre);
    if (!m) { setMention(null); return; }
    const query = m[2];
    setMention({ start: caret - query.length - 1, end: caret, query });
  }, []);

  const pickMention = useCallback((name: string) => {
    setMention((cur) => {
      if (cur) {
        const next = input.slice(0, cur.start) + name + " " + input.slice(cur.end);
        setInput(next);
        const caret = cur.start + name.length + 1;
        requestAnimationFrame(() => {
          const el = inputRef.current;
          if (el) { el.focus(); el.setSelectionRange(caret, caret); }
        });
      }
      return null;
    });
  }, [input]);

  // "default" is the real bucket name the backend uses before any target has
  // been picked — a storage detail, not something to show as if it were an
  // actual engagement.
  const hasTarget = !!activeTarget && activeTarget !== "default";

  const pickCommand = useCallback((c: CommandMeta) => {
    setInput(c.name + " ");
    inputRef.current?.focus();
  }, []);

  // Detect user scrolling up so we don't snap back on them
  const handleLogScroll = useCallback(() => {
    const el = logRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
    setUserScrolled(!atBottom);
  }, []);

  // Smooth-scroll to bottom unless the user has scrolled up
  useEffect(() => {
    if (userScrolled) return;
    const el = logRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [entries, statusLabel, userScrolled]);

  // Send arbitrary text straight to the backend (used by the composer and by
  // the quick-action toolbar buttons, which must not depend on composer state).
  const sendText = useCallback((raw: string) => {
    const text = raw.trim();
    if (!text || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    pushEntry({ kind: "user", text });
    wsRef.current.send(JSON.stringify({ type: "message", text }));
    setBusy(true);
    setUserScrolled(false);
  }, [pushEntry]);
  // Messages typed while a turn is running are queued and auto-sent, in order,
  // as each turn finishes — so you never have to wait to line up follow-ups.
  const [queued, setQueued] = useState<string[]>([]);
  const send = useCallback(() => {
    const text = input.trim();
    if (!text) return;
    if (busy) setQueued((q) => [...q, text]); else sendText(text);
    setInput("");
  }, [input, busy, sendText]);
  useEffect(() => {
    if (!busy && queued.length) { const next = queued[0]; setQueued((q) => q.slice(1)); sendText(next); }
  }, [busy, queued, sendText]);

  // Stop the in-flight turn (agent bails at the next tool boundary).
  const stopTurn = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ type: "stop_turn" }));
  }, []);

  // Regenerate the last reply: keep the last user message, drop the reply (and
  // its tool cards), ask the backend to rewind + re-run. Optimistic client view.
  const regenerate = useCallback(() => {
    if (busy || !wsRef.current) return;
    setEntries((prev) => {
      const next = prev.slice();
      while (next.length && next[next.length - 1].kind !== "user") next.pop();
      return next;
    });
    wsRef.current.send(JSON.stringify({ type: "regenerate" }));
    setBusy(true);
    setUserScrolled(false);
  }, [busy]);

  // Edit the k-th user message and resend — fork the chat from that point.
  const editResend = useCallback((userIndex: number, text: string) => {
    const t = text.trim();
    if (!t || !wsRef.current) return;
    setEntries((prev) => {
      let count = -1, cut = prev.length;
      for (let i = 0; i < prev.length; i++) {
        if (prev[i].kind === "user") { count++; if (count === userIndex) { cut = i; break; } }
      }
      return [...prev.slice(0, cut), { kind: "user", text: t } as Entry];
    });
    wsRef.current.send(JSON.stringify({ type: "edit_resend", user_index: userIndex, text: t }));
    setBusy(true);
    setUserScrolled(false);
  }, []);

  const scrollToBottom = useCallback(() => {
    const el = logRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    setUserScrolled(false);
  }, []);

  const switchTarget = useCallback((name: string) => {
    // Picking a target always lands you in its chat — even from the Tester /
    // Settings / Brain / Findings views (was leaving you stuck on that tab).
    setNavView("chat");
    wsRef.current?.send(JSON.stringify({ type: "switch_target", target: name }));
    setScope({ kind: "target", name });
    setUserScrolled(false);
  }, []);

  // ── "Send to Tester" right-click ──────────────────────────────────────────
  const openInTester = useCallback((tool: string, value: string) => {
    setTesterInit({ tool, value });
    setCtxMenu(null);
    setNavView("tester");
  }, []);
  // Decide what (if anything) under the cursor is testable: a link/URL or a JWT.
  const detectTestable = (el: HTMLElement | null): { type: "url" | "jwt"; value: string } | null => {
    const isJwt = (s: string) => /^eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*$/.test(s.trim());
    const isUrl = (s: string) => /^https?:\/\/\S+$/.test(s.trim());
    const sel = (window.getSelection?.()?.toString() || "").trim();
    if (sel) { if (isJwt(sel)) return { type: "jwt", value: sel }; if (isUrl(sel)) return { type: "url", value: sel }; }
    let node: HTMLElement | null = el;
    for (let i = 0; node && i < 4; i++, node = node.parentElement) {
      if (node.tagName === "A") { const href = (node as HTMLAnchorElement).getAttribute("href") || ""; if (isUrl(href)) return { type: "url", value: href }; }
      if (node.tagName === "CODE") { const t = (node.textContent || "").trim(); if (isJwt(t)) return { type: "jwt", value: t }; if (isUrl(t)) return { type: "url", value: t }; }
    }
    return null;
  };
  const onLogContextMenu = (e: React.MouseEvent) => {
    const hit = detectTestable(e.target as HTMLElement);
    if (!hit) return;                 // nothing testable → let the native menu show
    e.preventDefault();
    setCtxMenu({ x: e.clientX, y: e.clientY, type: hit.type, value: hit.value });
  };

  // Permanently remove a target (its data + program membership). If it's the
  // one the current chat is on, detach the chat first. Re-requesting the target
  // list triggers the programs refresh (the effect keyed on `targets`).
  const deleteTarget = useCallback((name: string) => {
    fetch(`${API}/api/targets/delete`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: name }),
    })
      .then(async (r) => {
        const data = await r.json();
        // Only detach from the current target if the delete actually succeeded
        // — a refused/failed delete must NOT strip the user's active target.
        if (data.status === "success") {
          if (name === activeTarget) wsRef.current?.send(JSON.stringify({ type: "switch_target", target: "" }));
          toast(`Deleted ${name}`, "success");
        } else {
          toast(data.error === "refuse_private" ? "Can't delete a private target" : `Couldn't delete ${name}`, "error");
        }
        wsRef.current?.send(JSON.stringify({ type: "list_targets" }));
      })
      .catch(() => toast(`Couldn't delete ${name}`, "error"));
  }, [activeTarget, toast]);

  // Clicking a program (rather than one of its targets) broadens the
  // Findings/Knowledge-Graph view to the whole engagement, while chat still
  // necessarily talks to one concrete target's Agent — there's no merged
  // multi-target chat session — so it auto-picks one to land on: whichever
  // of the program's targets is already active, else its first.
  const selectProgram = useCallback((program: ProgramMeta) => {
    setNavView("chat");
    setScope({ kind: "program", name: program.name });
    const land = program.targets.includes(activeTarget) ? activeTarget : program.targets[0];
    if (land && land !== activeTarget) {
      wsRef.current?.send(JSON.stringify({ type: "switch_target", target: land }));
    }
    setUserScrolled(false);
  }, [activeTarget]);

  // Hand a Tools result to the AI to investigate. If the target already lives in
  // a program AND has a chat, ask whether to continue that chat or spin up a new
  // one attached to the program; otherwise go straight to the target's chat.
  const investigateWithAI = useCallback((tool: string, target: string, result: any) => {
    let summary = typeof result === "string" ? result : JSON.stringify(result, null, 2);
    if (summary.length > 4000) summary = summary.slice(0, 4000) + "\n…(truncated)";
    const text = `I ran the \`${tool}\` tool directly on \`${target}\` (outside your loop) and got the result below. Investigate it: what's genuinely interesting, what's a real/confirmed issue vs noise, and the next concrete steps to validate.\n\n\`\`\`json\n${summary}\n\`\`\``;
    const prog = programs.find((p) => p.targets.includes(target) || p.targets.some((t) => apexDomain(t) === apexDomain(target)));
    const hasChats = sessions.some((s) => s.target === target);
    if (prog || hasChats) {
      // known target — let the researcher pick which chat, or a new one in its program
      setInvestigate({ target, text, program: prog?.name || "", programLabel: prog?.display_name || "" });
    } else {
      // brand-new target we've never worked — just open a fresh chat on it
      setNavView("chat");
      wsRef.current?.send(JSON.stringify({ type: "new_session", target }));
      setTimeout(() => sendText(text), 300);
    }
  }, [programs, sessions, sendText]);
  const investigateToProgram = useCallback((target: string, program: string, text: string) => {
    setInvestigate(null); setNavView("chat");
    wsRef.current?.send(JSON.stringify(program
      ? { type: "new_session_for_program", target, program }
      : { type: "new_session", target }));
    setTimeout(() => sendText(text), 300);
  }, [sendText]);

  const toggleProgram = useCallback((name: string) => {
    setCollapsedPrograms((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name); else next.add(name);
      return next;
    });
  }, []);

  const clearChat = useCallback(() => {
    // No browser confirm() dialog (it renders as an ugly native popup). With
    // sessions this is low-stakes — start a New chat to keep history instead.
    wsRef.current?.send(JSON.stringify({ type: "clear_history" }));
    setEntries([]);
  }, []);

  // ── chat sessions ──────────────────────────────────────────────────────
  // Any chat action yanks you into the chat view — so New chat / opening a chat
  // works even while you're looking at the Brain panel (was stuck before).
  const newChat = useCallback(() => {
    setNavView("chat");
    wsRef.current?.send(JSON.stringify({ type: "new_session" }));
  }, []);
  const switchSession = useCallback((id: string) => {
    setNavView("chat");
    if (id && id !== activeSession) wsRef.current?.send(JSON.stringify({ type: "switch_session", id }));
  }, [activeSession]);
  const investigateToSession = useCallback((sessionId: string, text: string) => {
    setInvestigate(null); setNavView("chat"); switchSession(sessionId); setTimeout(() => sendText(text), 300);
  }, [switchSession, sendText]);
  const deleteSession = useCallback((id: string) => {
    const wasActive = id === activeSession;
    fetch(`${API}/api/sessions/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }) })
      .then((r) => r.json())
      .then((d) => {
        setSessions(d.sessions || []);
        // If we deleted the open chat, land on the newest remaining one (or a fresh blank).
        if (wasActive) {
          const next = (d.sessions || [])[0];
          if (next) switchSession(next.id); else newChat();
        }
      })
      .catch(() => {});
  }, [activeSession, switchSession, newChat]);
  const renameSession = useCallback((id: string, title: string) => {
    const t = title.trim();
    setRenamingId("");
    if (!t) return;
    fetch(`${API}/api/sessions/rename`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, title: t }) })
      .then((r) => r.json()).then((d) => setSessions(d.sessions || [])).catch(() => {});
  }, []);
  const exportChat = useCallback((id: string) => {
    window.open(`${API}/api/sessions/export?id=${encodeURIComponent(id)}`, "_blank");
    toast("Exporting chat as Markdown…");
  }, [toast]);
  const flagSession = useCallback((id: string, flags: { pinned?: boolean; archived?: boolean }) => {
    // Via the WS so the backend keeps the active session's in-memory copy in
    // sync (a bare REST write gets clobbered by the WS's next save).
    wsRef.current?.send(JSON.stringify({ type: "flag_session", id, ...flags }));
    if ("pinned" in flags) toast(flags.pinned ? "Pinned to top" : "Unpinned");
    else if ("archived" in flags) toast(flags.archived ? "Chat archived" : "Chat restored");
  }, [toast]);
  // Undo a mis-attach: remove this chat's target from its program(s).
  const detachFromProgram = useCallback((id: string) => {
    wsRef.current?.send(JSON.stringify({ type: "detach_session_from_program", id }));
    toast("Detached — chat is scope-free now");
  }, [toast]);
  // Move a chat into a folder (or "" to remove it from its folder).
  const moveToFolder = useCallback((id: string, folder: string) => {
    wsRef.current?.send(JSON.stringify({ type: "flag_session", id, folder: folder.trim() }));
    setFolderEditId("");
    setFolderDraft("");
    if (folder.trim()) toast(`Moved to “${folder.trim()}”`);
  }, [toast]);
  const toggleFolder = useCallback((name: string) => {
    setCollapsedFolders((prev) => { const n = new Set(prev); n.has(name) ? n.delete(name) : n.add(name); return n; });
  }, []);

  // Debounced full-text search across all conversations.
  useEffect(() => {
    const q = chatSearch.trim();
    if (!q) { setSearchResults(null); return; }
    const h = setTimeout(() => {
      fetch(`${API}/api/sessions/search?q=${encodeURIComponent(q)}`)
        .then((r) => r.json()).then((d) => setSearchResults(d.results || [])).catch(() => setSearchResults([]));
    }, 220);
    return () => clearTimeout(h);
  }, [chatSearch]);

  // ── Per-chat draft persistence ─────────────────────────────────────────
  // Each conversation remembers its own unsent composer text. Previously a
  // typed draft bled across chats (input was never reset on switch); now it's
  // keyed by session in localStorage — saved as you type, restored on switch,
  // and cleared on send (send() empties input, which this persists as "").
  const draftSessionRef = useRef(activeSession);
  // Save on keystroke, but ONLY for the session the text currently belongs to,
  // so the switch-commit (activeSession already changed, input not yet swapped)
  // can't clobber the other chat's saved draft. Defined before the load effect
  // so on a switch it runs first and no-ops on the mismatch.
  useEffect(() => {
    if (activeSession && activeSession === draftSessionRef.current) {
      try { LS.set(`beast.draft.${activeSession}`, input); } catch {}
    }
  }, [input, activeSession]);
  // Load on switch: persist the outgoing chat's text, then swap in the incoming
  // chat's saved draft. `input` here is still the OLD chat's text (not yet reset).
  useEffect(() => {
    if (activeSession === draftSessionRef.current) return;
    try { if (draftSessionRef.current) LS.set(`beast.draft.${draftSessionRef.current}`, input); } catch {}
    draftSessionRef.current = activeSession;
    try { setInput(LS.get(`beast.draft.${activeSession}`) || ""); } catch { setInput(""); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSession]);

  // ── Global keyboard shortcuts (chat-app ergonomics) ─────────────────────
  // Ctrl/Cmd+N new chat · Ctrl/Cmd+F search · Ctrl/Cmd+B toggle sidebar ·
  // Esc stops a running turn, else closes whatever overlay is open.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (shortcutsOpen) { setShortcutsOpen(false); return; }
        if (paletteOpen) { setPaletteOpen(false); return; }
        if (findOpen) { setFindOpen(false); setFindQuery(""); return; }
        if (busy) { stopTurn(); return; }
        if (navView === "settings" || navView === "tester" || navView === "findings" || navView === "tools") { setNavView("chat"); return; }
        if (report) { setReport(null); return; }
        if (attachOpen) { setAttachOpen(false); return; }
        if (searchOpen) { setSearchOpen(false); setChatSearch(""); return; }
        return;
      }
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const k = e.key.toLowerCase();
      if (k === "/" || k === "?") { e.preventDefault(); setShortcutsOpen((v) => !v); }
      else if (k === "k") { e.preventDefault(); setPaletteQuery(""); setPaletteIdx(0); setPaletteOpen((v) => !v); }
      else if (k === "n") { e.preventDefault(); newChat(); }
      else if (k === "f" && e.shiftKey) { e.preventDefault(); setFindOpen(true); }
      else if (k === "f") { e.preventDefault(); setSearchOpen(true); }
      else if (k === "b") { e.preventDefault(); setLeftCollapsed((v) => !v); }
      else if (k === "=" || k === "+") { e.preventDefault(); setUiScale((s) => Math.min(1.6, Math.round((s + 0.1) * 10) / 10)); }
      else if (k === "-" || k === "_") { e.preventDefault(); setUiScale((s) => Math.max(0.7, Math.round((s - 0.1) * 10) / 10)); }
      else if (k === "0") { e.preventDefault(); setUiScale(1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, navView, report, attachOpen, searchOpen, paletteOpen, shortcutsOpen, findOpen, stopTurn, newChat]);

  // Apply + persist UI zoom (whole-app scale) and the remembered layout.
  useEffect(() => {
    (document.documentElement.style as any).zoom = String(uiScale);
    LS.set("beast.uiScale", String(uiScale));
  }, [uiScale]);
  useEffect(() => { LS.set("beast.leftCollapsed", leftCollapsed ? "1" : "0"); }, [leftCollapsed]);
  useEffect(() => { LS.set("beast.rightCollapsed", rightCollapsed ? "1" : "0"); }, [rightCollapsed]);
  useEffect(() => { if (navView === "chat" || navView === "graph") LS.set("beast.navView", navView); }, [navView]);

  // Find-in-chat: recompute matching message rows when the query, the
  // transcript, or the bar's open state changes. Highlights hits at the DOM
  // level (the assistant bodies are dangerouslySetInnerHTML, so row-level
  // marking is the clean way) and resets to the first match.
  useEffect(() => {
    const log = logRef.current;
    if (!log) return;
    log.querySelectorAll(".find-hit, .find-current").forEach((el) => el.classList.remove("find-hit", "find-current"));
    const q = findOpen ? findQuery.trim().toLowerCase() : "";
    if (!q) { findMatchesRef.current = []; setFindCount(0); setFindCursor(0); return; }
    const hits = ([...log.querySelectorAll(".chat-row")] as HTMLElement[]).filter(
      (r) => (r.textContent || "").toLowerCase().includes(q)
    );
    hits.forEach((r) => r.classList.add("find-hit"));
    findMatchesRef.current = hits;
    setFindCount(hits.length);
    setFindCursor(0);
  }, [findQuery, findOpen, entries]);

  // Move the "current match" marker + scroll it into view as the cursor moves.
  useEffect(() => {
    const hits = findMatchesRef.current;
    hits.forEach((h) => h.classList.remove("find-current"));
    const cur = hits[findCursor];
    if (cur) { cur.classList.add("find-current"); cur.scrollIntoView({ block: "center", behavior: "smooth" }); }
  }, [findCursor, findCount]);

  const findStep = useCallback((dir: 1 | -1) => {
    setFindCursor((c) => {
      const n = findMatchesRef.current.length;
      if (n === 0) return 0;
      return (c + dir + n) % n;
    });
  }, []);

  // Add a new asset under a program and open a chat scoped to it.
  const addToProgram = useCallback((program: string) => {
    const asset = addAsset.trim();
    if (asset) {
      wsRef.current?.send(JSON.stringify({ type: "new_session_for_program", target: asset, program }));
    }
    setAddingProgram("");
    setAddAsset("");
  }, [addAsset]);

  // Attach the CURRENT chat to a chosen program + asset — works from the empty
  // state AND the always-available topbar button (even mid-conversation).
  const attachCurrentToProgram = useCallback(() => {
    const asset = attachTarget.trim();
    if (asset) {
      setNavView("chat");
      wsRef.current?.send(JSON.stringify({ type: "attach_current_to_program", target: asset, program: attachProgram }));
      const label = programs.find((p) => p.name === attachProgram)?.display_name || attachProgram;
      toast(label ? `Attached ${asset} to ${label}` : `Chat scoped to ${asset}`, "success");
    }
    setAttachOpen(false);
    setAttachTarget("");
    setAttachProgram("");
  }, [attachTarget, attachProgram, programs, toast]);

  // Open the attach popover, prefilling the program + the chat's current target.
  const openAttach = useCallback(() => {
    setAttachProgram(programs[0]?.name || "");
    setAttachTarget(hasTarget ? activeTarget : "");
    setAttachOpen(true);
  }, [programs, hasTarget, activeTarget]);

  // Open the rules box, fetching the latest persisted policy for this target.
  const openRules = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ type: "get_scope" }));
    setRulesDraft(rulesRaw);
    setRulesOpen(true);
  }, [rulesRaw]);
  const saveRules = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ type: "set_scope", raw: rulesDraft }));
    setRulesOpen(false);
    toast(rulesDraft.trim() ? "Engagement rules saved — BEAST will respect them" : "Rules cleared", "success");
  }, [rulesDraft, toast]);

  // Drag a chat onto a program → attach it (confirm first). A chat that already
  // has a target joins the program directly; a scope-free one opens the popover.
  const dropChatOnProgram = useCallback((sessionId: string, sessionTarget: string, programName: string, programLabel: string) => {
    setDragOverProg("");
    const tgt = (sessionTarget || "").trim();
    if (tgt) {
      // Inline confirm (no native dialog) — rendered as a banner.
      setPendingAttach({ id: sessionId, target: tgt, program: programName, label: programLabel });
    } else {
      // No target on that chat — open it and prompt for the asset to attach.
      switchSession(sessionId);
      setAttachProgram(programName);
      setAttachTarget("");
      setAttachOpen(true);
    }
  }, [switchSession]);

  const confirmPendingAttach = useCallback(() => {
    if (pendingAttach) {
      wsRef.current?.send(JSON.stringify({ type: "attach_session_to_program", id: pendingAttach.id, program: pendingAttach.program }));
      toast(`Attached ${pendingAttach.target} to ${pendingAttach.label}`, "success");
    }
    setPendingAttach(null);
  }, [pendingAttach, toast]);

  // Panel resize drag — track the mouse while a divider is held.
  useEffect(() => {
    if (!resizing) return;
    const onMove = (e: MouseEvent) => {
      if (resizing === "left") setLeftW(Math.min(460, Math.max(180, e.clientX)));
      else setRightW(Math.min(560, Math.max(240, window.innerWidth - e.clientX)));
    };
    const onUp = () => setResizing(null);
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => { window.removeEventListener("mousemove", onMove); window.removeEventListener("mouseup", onUp); };
  }, [resizing]);
  useEffect(() => { LS.set("beast.leftW", String(leftW)); }, [leftW]);
  useEffect(() => { LS.set("beast.rightW", String(rightW)); }, [rightW]);

  const sortedFindings = [...findings].sort(
    (a, b) => (SEV_ORDER[a.severity] ?? 5) - (SEV_ORDER[b.severity] ?? 5) || a.id - b.id
  );

  // Command-palette items: quick actions + every chat, target, and slash
  // command, each with a click action. Reuses the existing handlers so the
  // palette is pure navigation sugar, not a second code path.
  type PItem = { group: string; label: string; hint?: string; run: () => void };
  const paletteItems = useMemo<PItem[]>(() => {
    const items: PItem[] = [
      { group: "Actions", label: "New chat", hint: "Ctrl+N", run: () => newChat() },
      { group: "Actions", label: "Search chats", hint: "Ctrl+F", run: () => setSearchOpen(true) },
      { group: "Actions", label: "Chat workspace", run: () => setNavView("chat") },
      { group: "Actions", label: "Findings (per target/program)", run: () => setNavView("findings") },
      { group: "Actions", label: "Brain (knowledge graph)", run: () => setNavView("graph") },
      { group: "Actions", label: "Tester (CORS & security tools)", run: () => setNavView("tester") },
      { group: "Actions", label: "Settings", run: () => setNavView("settings") },
    ];
    for (const s of sessions) items.push({ group: "Chats", label: s.title || "New chat", hint: s.target || "scope-free", run: () => switchSession(s.id) });
    for (const t of targets) items.push({ group: "Targets", label: t, run: () => switchTarget(t) });
    for (const c of commands) items.push({ group: "Commands", label: c.name, hint: c.description, run: () => pickCommand(c) });
    return items;
  }, [sessions, targets, commands, newChat, switchSession, switchTarget, pickCommand]);

  const paletteFiltered = useMemo(() => {
    const q = paletteQuery.trim().toLowerCase();
    if (!q) return paletteItems;
    return paletteItems.filter((it) => (it.label + " " + (it.hint || "") + " " + it.group).toLowerCase().includes(q));
  }, [paletteItems, paletteQuery]);

  const runPalette = useCallback((it?: PItem) => {
    setPaletteOpen(false);
    setPaletteQuery("");
    it?.run();
  }, []);

  // Quick-action toolbar on the active target: common slash commands as buttons
  // ("not a terminal"). Light read commands run on click; heavy ones (recon,
  // hunt) prefill the composer so the scan is a deliberate second action.
  // Only surfaces buttons whose command actually exists in the registry.
  const quickActions = useMemo(() => {
    const want = [
      { name: "/recon", label: "Recon", prefill: true },
      { name: "/scope", label: "Scope" },
      { name: "/program", label: "Program" },
      { name: "/report", label: "Report" },
      { name: "/mcp", label: "MCP" },
      { name: "/hunt", label: "Hunt", prefill: true },
    ];
    const have = new Set(commands.map((c) => c.name));
    return want.filter((w) => have.has(w.name));
  }, [commands]);
  const actions = entries.filter((e): e is ToolCard => e.kind === "tool");
  const runningCount = actions.filter((a) => !a.done).length;

  return (
    <div className={`app ${leftCollapsed ? "l-col" : ""} ${rightCollapsed ? "r-col" : ""} ${resizing ? "resizing" : ""}`}
      style={{ ["--left-w" as any]: `${leftW}px`, ["--right-w" as any]: `${rightW}px` }}>
      <div className="toast-stack">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`} onClick={() => setToasts((all) => all.filter((x) => x.id !== t.id))}>{t.text}</div>
        ))}
      </div>
      {!leftCollapsed && (
        <div className={`resize-handle ${resizing === "left" ? "dragging" : ""}`} title="Drag to resize"
          style={{ left: `${leftW}px` }} onMouseDown={(e) => { e.preventDefault(); setResizing("left"); }} />
      )}
      {!rightCollapsed && (
        <div className={`resize-handle ${resizing === "right" ? "dragging" : ""}`} title="Drag to resize"
          style={{ left: `calc(100% - ${rightW}px)` }} onMouseDown={(e) => { e.preventDefault(); setResizing("right"); }} />
      )}

      {/* ── LEFT RAIL ─── */}
      <aside className={`rail left ${leftCollapsed ? "collapsed" : ""}`}>
        <div className="brand">
          <img className="brand-logo" src={logo} alt="Beast" />
          {!leftCollapsed && <span className="brand-name">BEAST</span>}
          <button
            className="rail-toggle"
            title={leftCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setLeftCollapsed((v) => !v)}
          >
            {leftCollapsed ? "»" : "«"}
          </button>
        </div>

        {leftCollapsed ? (
          <div className="rail-collapsed-actions">
            <button
              className="collapsed-icon-btn"
              title="New chat"
              onClick={newChat}
            >
              +
            </button>
            <button
              className="collapsed-icon-btn"
              title="Settings"
              onClick={() => setNavView("settings")}
            >
              ⚙
            </button>
          </div>
        ) : (
          <>
            <nav className="nav">
              <button className="nav-item" onClick={newChat} title="Start a new chat">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" d="M12 5v14M5 12h14"/></svg>
                <span>New</span>
              </button>
              <button className={`nav-item ${searchOpen ? "active" : ""}`} title="Search your chats"
                onClick={() => { setSearchOpen((v) => { const nv = !v; if (!nv) setChatSearch(""); return nv; }); }}>
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2"/><path stroke="currentColor" strokeWidth="2" strokeLinecap="round" d="M21 21l-4-4"/></svg>
                <span>Search</span>
              </button>
              <button className={`nav-item ${navView === "chat" ? "active" : ""}`} onClick={() => setNavView("chat")} title="Chat workspace">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M4 5h16v11H7l-3 3z"/></svg>
                <span>Chat</span>
              </button>
              <button className={`nav-item ${navView === "findings" ? "active" : ""}`} onClick={() => setNavView("findings")} title="Findings — verified issues per target/program">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" d="M12 3l7 4v5c0 4.4-3 7.3-7 9-4-1.7-7-4.6-7-9V7l7-4z"/><path fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" d="M9.2 12l2 2 3.6-3.8"/></svg>
                <span>Findings</span>
              </button>
              <button className={`nav-item ${navView === "graph" ? "active" : ""}`} onClick={() => setNavView("graph")} title="Knowledge graph (Brain)">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="6" r="2.4" fill="none" stroke="currentColor" strokeWidth="1.8"/><circle cx="6" cy="17" r="2.4" fill="none" stroke="currentColor" strokeWidth="1.8"/><circle cx="18" cy="17" r="2.4" fill="none" stroke="currentColor" strokeWidth="1.8"/><path stroke="currentColor" strokeWidth="1.8" d="M11 8l-4 7M13 8l4 7M8 17h8"/></svg>
                <span>Brain</span>
              </button>
              <button className={`nav-item ${navView === "tester" ? "active" : ""}`} onClick={() => setNavView("tester")} title="Tester — CORS & security test tools">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" d="M9 3h6M10 3v5.5L5.5 17a2 2 0 0 0 1.8 3h9.4a2 2 0 0 0 1.8-3L14 8.5V3"/><path stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" d="M8 14h8"/></svg>
                <span>Tester</span>
              </button>
              <button className={`nav-item ${navView === "tools" ? "active" : ""}`} onClick={() => setNavView("tools")} title="Tools — run a scanner directly on a target">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" d="M14.7 6.3a4 4 0 0 0-5.4 5.2L4 16.8 7.2 20l5.3-5.3a4 4 0 0 0 5.2-5.4l-2.6 2.6-2.1-.5-.5-2.1 2.2-2.6z"/></svg>
                <span>Tools</span>
              </button>
              <button className={`nav-item ${navView === "settings" ? "active" : ""}`} onClick={() => setNavView("settings")} title="Settings & API keys">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" strokeWidth="2"/><path fill="none" stroke="currentColor" strokeWidth="1.6" d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1"/></svg>
                <span>Settings</span>
              </button>
              <button className="nav-item" onClick={() => setShortcutsOpen(true)} title="Keyboard shortcuts (Ctrl+/)">
                <svg className="nav-ic" viewBox="0 0 24 24" aria-hidden="true"><rect x="2.5" y="6" width="19" height="12" rx="2" fill="none" stroke="currentColor" strokeWidth="1.8"/><path stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" d="M6 9.5h0M9 9.5h0M12 9.5h0M15 9.5h0M18 9.5h0M6 12.5h0M9 12.5h0M12 12.5h0M15 12.5h0M18 12.5h0M8 15.5h8"/></svg>
                <span>Shortcuts</span>
              </button>
            </nav>
            <div className="rail-section-title chats-head">
              <span>CHATS</span>
            </div>
            {searchOpen && (
              <div className="chat-search-wrap">
                <input className="chat-search" autoFocus placeholder="Search chats…" value={chatSearch}
                  onChange={(e) => setChatSearch(e.target.value)} />
                {chatSearch && <button className="chat-search-x" title="Clear" onClick={() => setChatSearch("")}>✕</button>}
              </div>
            )}
            <div className="session-list">
              {searchResults !== null ? (
                <>
                  {searchResults.map((s) => (
                    <div key={s.id} className={`session-row ${s.id === activeSession ? "active" : ""}`}>
                      <button className="session-open" onClick={() => { switchSession(s.id); setChatSearch(""); }} title={s.target ? `on ${s.target}` : "scope-free chat"}>
                        <span className="session-name">{s.title || "New chat"}</span>
                        {s.snippet ? <span className="session-snippet">{s.snippet}</span> : null}
                      </button>
                    </div>
                  ))}
                  {searchResults.length === 0 && <div className="empty">no matches</div>}
                </>
              ) : (
                <>
                  {(() => {
                    const live = sessions.filter((s) => !s.archived);
                    const archived = sessions.filter((s) => s.archived);
                    const allFolders = [...new Set(sessions.map((s) => (s.folder || "").trim()).filter(Boolean))].sort();
                    const row = (s: typeof sessions[number]) => (
                      <Fragment key={s.id}>
                        <div className={`session-row ${s.id === activeSession ? "active" : ""} ${s.pinned ? "pinned" : ""}`}
                          draggable={renamingId !== s.id}
                          onDragStart={(e) => { e.dataTransfer.setData("application/json", JSON.stringify({ id: s.id, target: s.target || "" })); e.dataTransfer.effectAllowed = "move"; }}
                          title="Drag onto a program below to attach this chat">
                          {renamingId === s.id ? (
                            <input className="session-rename" autoFocus value={renameDraft}
                              onChange={(e) => setRenameDraft(e.target.value)}
                              onBlur={() => renameSession(s.id, renameDraft)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") renameSession(s.id, renameDraft);
                                if (e.key === "Escape") setRenamingId("");
                              }} />
                          ) : (
                            <button className="session-open" onClick={() => switchSession(s.id)}
                              onDoubleClick={() => { setRenamingId(s.id); setRenameDraft(s.title || ""); }}
                              title={s.target ? `on ${s.target} — double-click to rename` : "scope-free chat — double-click to rename"}>
                              <span className="session-name">{s.pinned && <span className="pin-dot"><IcoPin filled /></span>}{s.title || "New chat"}</span>
                              {s.target ? <span className="session-target">{s.target}</span> : null}
                            </button>
                          )}
                          {!!s.target && programs.some((p) => p.targets.some((pt) => apexDomain(pt) === apexDomain(s.target))) && (
                            <button className="session-act" title="Detach from program"
                              onClick={(e) => { e.stopPropagation(); detachFromProgram(s.id); }}><IcoUnlink /></button>
                          )}
                          <button className={`session-act ${s.folder ? "on" : ""}`} title={s.folder ? `In “${s.folder}” — move` : "Move to folder"}
                            onClick={(e) => { e.stopPropagation(); setFolderEditId(folderEditId === s.id ? "" : s.id); setFolderDraft(s.folder || ""); }}><IcoFolder /></button>
                          {!s.archived && (
                            <button className={`session-act ${s.pinned ? "on" : ""}`} title={s.pinned ? "Unpin" : "Pin to top"}
                              onClick={(e) => { e.stopPropagation(); flagSession(s.id, { pinned: !s.pinned }); }}><IcoPin filled={s.pinned} /></button>
                          )}
                          <button className="session-act" title={s.archived ? "Unarchive" : "Archive"}
                            onClick={(e) => { e.stopPropagation(); flagSession(s.id, { archived: !s.archived }); }}>{s.archived ? <IcoUnarchive /> : <IcoArchive />}</button>
                          <button className="session-act" title="Export as Markdown" onClick={(e) => { e.stopPropagation(); exportChat(s.id); }}>↓</button>
                          <button className="session-del" title="Delete chat" onClick={(e) => { e.stopPropagation(); deleteSession(s.id); }}>✕</button>
                        </div>
                        {folderEditId === s.id && (
                          <div className="folder-edit-row">
                            <input list="beast-folder-names" autoFocus placeholder="folder name…" value={folderDraft}
                              onChange={(e) => setFolderDraft(e.target.value)}
                              onKeyDown={(e) => { if (e.key === "Enter") moveToFolder(s.id, folderDraft); if (e.key === "Escape") setFolderEditId(""); }} />
                            <button className="fe-btn" onClick={() => moveToFolder(s.id, folderDraft)}>Move</button>
                            {s.folder && <button className="fe-btn ghost" onClick={() => moveToFolder(s.id, "")}>Remove</button>}
                          </div>
                        )}
                      </Fragment>
                    );
                    const grouped = new Map<string, typeof sessions>();
                    const ungrouped: typeof sessions = [];
                    for (const s of live) {
                      const f = (s.folder || "").trim();
                      if (f) { if (!grouped.has(f)) grouped.set(f, [] as any); grouped.get(f)!.push(s); }
                      else ungrouped.push(s);
                    }
                    return (
                      <>
                        <datalist id="beast-folder-names">{allFolders.map((f) => <option key={f} value={f} />)}</datalist>
                        {[...grouped.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([fname, items]) => {
                          const col = collapsedFolders.has(fname);
                          return (
                            <div key={fname} className="folder-group">
                              <button className="folder-head" onClick={() => toggleFolder(fname)}>
                                <span className="folder-arrow">{col ? "▸" : "▾"}</span><IcoFolder /><span className="folder-name">{fname}</span><span className="folder-count">{items.length}</span>
                              </button>
                              {!col && items.map(row)}
                            </div>
                          );
                        })}
                        {ungrouped.map(row)}
                        {live.length === 0 && <div className="empty">no chats yet</div>}
                        {archived.length > 0 && (
                          <button className="archived-toggle" onClick={() => setShowArchived((v) => !v)}>
                            {showArchived ? "▾" : "▸"} Archived ({archived.length})
                          </button>
                        )}
                        {showArchived && archived.map(row)}
                      </>
                    );
                  })()}
                </>
              )}
            </div>
            <div className="rail-section-title">TARGETS</div>
            <div className="target-list">
              {(() => {
                // A program's apex domains → the program, so a loose subdomain
                // of the same site (content-service.bugbountymasterclass.com)
                // joins its program instead of floating as a separate target.
                const progOf = new Map<string, string>();
                for (const p of programs) for (const t of p.targets) if (targets.includes(t)) progOf.set(apexDomain(t), p.name);

                const inProgram = new Set(programs.flatMap((p) => p.targets.filter((t) => targets.includes(t))));
                const attached = new Map<string, string[]>(); // program.name → loose subs that belong to it
                const trulyLoose: string[] = [];
                for (const t of targets) {
                  if (inProgram.has(t)) continue;
                  const pn = progOf.get(apexDomain(t));
                  if (pn) { const a = attached.get(pn) || []; a.push(t); attached.set(pn, a); }
                  else trulyLoose.push(t);
                }
                const byHost = (a: string, b: string) => a.length - b.length || a.localeCompare(b);

                // Programs — their own hosts plus any loose subdomains of the same site.
                const progEls = programs.map((p) => {
                  const mine = [...new Set([...p.targets.filter((t) => targets.includes(t)), ...(attached.get(p.name) || [])])].sort(byHost);
                  if (mine.length === 0) return null;
                  const collapsed = collapsedPrograms.has(p.name);
                  return (
                    <div key={p.name} className="program-group">
                      <div className={`program-row ${scope.kind === "program" && scope.name === p.name ? "active" : ""} ${dragOverProg === p.name ? "drop-hover" : ""}`}
                        onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; if (dragOverProg !== p.name) setDragOverProg(p.name); }}
                        onDragLeave={() => setDragOverProg((cur) => (cur === p.name ? "" : cur))}
                        onDrop={(e) => {
                          e.preventDefault();
                          try {
                            const d = JSON.parse(e.dataTransfer.getData("application/json") || "{}");
                            if (d.id) dropChatOnProgram(d.id, d.target || "", p.name, p.display_name);
                          } catch { setDragOverProg(""); }
                        }}>
                        <button className="program-arrow" onClick={() => toggleProgram(p.name)}>{collapsed ? "▸" : "▾"}</button>
                        <button className="program-name" onClick={() => selectProgram(p)} title={`View the whole ${p.display_name} program`}>{p.display_name}</button>
                        <button className="program-add" title={`Add an asset to ${p.display_name} and start a chat on it`}
                          onClick={(e) => { e.stopPropagation(); setAddingProgram(addingProgram === p.name ? "" : p.name); setAddAsset(""); }}>+</button>
                      </div>
                      {addingProgram === p.name && (
                        <div className="program-add-row">
                          <input
                            className="program-add-input"
                            autoFocus
                            value={addAsset}
                            placeholder="asset to attack, e.g. app.example.com"
                            onChange={(e) => setAddAsset(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") { e.preventDefault(); addToProgram(p.name); }
                              if (e.key === "Escape") { setAddingProgram(""); setAddAsset(""); }
                            }}
                          />
                          <button className="program-add-go" onClick={() => addToProgram(p.name)} disabled={!addAsset.trim()}>Start</button>
                        </div>
                      )}
                      {!collapsed && mine.map((t) => (
                        <TargetRow key={t} name={t} label={t} nested active={t === activeTarget} onSelect={switchTarget} onDelete={deleteTarget} />
                      ))}
                    </div>
                  );
                });

                // Truly-loose targets grouped by apex domain → a sitemap tree per site.
                const byApex = new Map<string, string[]>();
                for (const t of trulyLoose) { const a = apexDomain(t); const arr = byApex.get(a); if (arr) arr.push(t); else byApex.set(a, [t]); }
                const looseEls = [...byApex.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([apex, subs]) => {
                  if (subs.length === 1) {
                    const t = subs[0];
                    return <TargetRow key={t} name={t} label={t} active={t === activeTarget} onSelect={switchTarget} onDelete={deleteTarget} />;
                  }
                  const key = `apex:${apex}`;
                  const collapsed = collapsedPrograms.has(key);
                  return (
                    <div key={key} className="program-group">
                      <div className="program-row">
                        <button className="program-arrow" onClick={() => toggleProgram(key)}>{collapsed ? "▸" : "▾"}</button>
                        <span className="program-name" title={`${subs.length} hosts under ${apex}`}>{apex}</span>
                      </div>
                      {!collapsed && [...subs].sort(byHost).map((t) => (
                        <TargetRow key={t} name={t} label={subLabel(t, apex)} nested active={t === activeTarget} onSelect={switchTarget} onDelete={deleteTarget} />
                      ))}
                    </div>
                  );
                });

                return [...progEls, ...looseEls];
              })()}
              {targets.length === 0 && <div className="empty">no targets yet</div>}
            </div>
          </>
        )}
      </aside>

      {/* ── CENTER ─── */}
      <main className="center">
        {navView === "settings" ? (
          <SettingsModal initialTab={settingsInitialTab} initialKeyProvider={settingsInitialProvider}
            onClose={() => { setNavView("chat"); setSettingsInitialTab(null); setSettingsInitialProvider(null); }} />
        ) : navView === "tester" ? (
          <TesterView
            initialTool={testerInit?.tool}
            initialUrl={testerInit && testerInit.tool !== "jwt" ? testerInit.value : (hasTarget ? `https://${activeTarget}/` : "")}
            initialToken={testerInit && testerInit.tool === "jwt" ? testerInit.value : ""}
            onClose={() => { setNavView("chat"); setTesterInit(null); }} />
        ) : navView === "tools" ? (
          <ToolsView activeTarget={activeTarget} targets={targets} toolRuns={toolRuns} runTool={runTool} stopTool={stopTool} onInvestigate={investigateWithAI} onClose={() => setNavView("chat")} />
        ) : navView === "findings" ? (
          <FindingsView programs={programs} targets={targets} activeTarget={activeTarget}
            onOpenChat={(t) => switchTarget(t)}
            onViewReport={(f, t) => setReport({ title: f.title || "report", file: f.report!, target: t })}
            onClose={() => setNavView("chat")} />
        ) : (
        <>
        <header className="topbar">
          <div className="tb-target">
            <span className={`target-badge ${hasTarget ? "" : "unset"}`}>{hasTarget ? activeTarget : "No target yet"}</span>
            {scope.kind === "program" && (
              <span className="program-badge" title="Findings and Knowledge Graph are showing the whole program; chat still talks to the target above">
                whole program: {programs.find((p) => p.name === scope.name)?.display_name || scope.name}
              </span>
            )}
          </div>
          <div className="tb-meta">
            {findings.length > 0 && (
              <span className="tb-findings-count">{findings.length} findings</span>
            )}
            {programs.length > 0 && (
              <button className="tb-attach-btn" title="Attach this chat to a program" onClick={openAttach}>
                <IcoLink /> Attach
              </button>
            )}
            {hasTarget && (
              <button className={`tb-attach-btn ${rulesRaw ? "has-rules" : ""}`} title="Scope & rules of engagement for this target" onClick={openRules}>
                <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3l7 4v5c0 4.4-3 7.3-7 9-4-1.7-7-4.6-7-9V7l7-4z"/></svg>
                Rules{rulesRaw ? " ✓" : ""}
              </button>
            )}
            <button className={`tb-find-btn ${findOpen ? "active" : ""}`} title="Find in this chat (Ctrl+Shift+F)"
              onClick={() => setFindOpen((v) => !v)}>
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2"/><path stroke="currentColor" strokeWidth="2" strokeLinecap="round" d="M21 21l-4-4"/></svg>
            </button>
            <button className="tb-clear-btn" title="Clear chat for this target" onClick={clearChat}>
              clear chat
            </button>
            <div className={`tb-status ${connected ? "ok" : "err"}`}>
              {connected ? "● connected" : "○ reconnecting"}
            </div>
            <button
              className="topbar-toggle-btn right-toggle"
              title={rightCollapsed ? "Show Actions & Findings" : "Hide panel"}
              onClick={() => setRightCollapsed((v) => !v)}
            >
              {rightCollapsed ? "« panel" : "»"}
            </button>
          </div>
        </header>

        {pendingAttach && (
          <div className="attach-confirm">
            <span>Attach <strong>{pendingAttach.target}</strong> to the <strong>{pendingAttach.label}</strong> program?</span>
            <div className="attach-confirm-actions">
              <button className="attach-go" onClick={confirmPendingAttach}>Attach</button>
              <button className="attach-cancel" onClick={() => setPendingAttach(null)}>Cancel</button>
            </div>
          </div>
        )}

        {rulesOpen && (
          <div className="attach-popover rules-popover">
            <div className="attach-pop-title">Scope &amp; rules of engagement — {activeTarget}</div>
            <p className="rules-hint">Paste the program's scope / policy text (copy it from the platform; formatting it with another model first is fine). BEAST parses it into enforced scope and reads it as binding rules — it won't do what the policy forbids.</p>
            <textarea className="rules-textarea" autoFocus value={rulesDraft} placeholder={"e.g.\nIn scope: *.example.com\nOut of scope: shop.example.com\nNo automated scanning. No DoS. XSS is out of scope."}
              onChange={(e) => setRulesDraft(e.target.value)} />
            {rulesSummary && <div className="rules-summary">{rulesSummary}</div>}
            <div className="attach-pop-actions">
              <button className="attach-go" onClick={saveRules}>Save rules</button>
              <button className="attach-cancel" onClick={() => setRulesOpen(false)}>Cancel</button>
            </div>
          </div>
        )}

        {attachOpen && (
          <div className="attach-popover">
            <div className="attach-pop-title">Attach this chat to a program</div>
            <div className="attach-pop-row">
              <select value={attachProgram} onChange={(e) => setAttachProgram(e.target.value)}>
                {programs.length === 0 && <option value="">no programs yet</option>}
                {programs.map((p) => <option key={p.name} value={p.name}>{p.display_name}</option>)}
              </select>
              <input value={attachTarget} placeholder="asset domain, e.g. app.example.com"
                onChange={(e) => setAttachTarget(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); attachCurrentToProgram(); } if (e.key === "Escape") setAttachOpen(false); }} />
            </div>
            <div className="attach-pop-actions">
              <button className="attach-go" disabled={!attachTarget.trim() || !attachProgram} onClick={attachCurrentToProgram}>Attach</button>
              <button className="attach-cancel" onClick={() => setAttachOpen(false)}>Cancel</button>
            </div>
          </div>
        )}

        {navView === "graph" ? (
          <Brain
            activeTarget={hasTarget ? activeTarget : undefined}
            apiBase={API}
            onViewReport={(title: string, file: string, target?: string) => setReport({ title, file, target: target || activeTarget || "" })}
          />
        ) : (
        <>
        {findOpen && (
          <div className="find-bar">
            <svg className="find-ic" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2"/><path stroke="currentColor" strokeWidth="2" strokeLinecap="round" d="M21 21l-4-4"/></svg>
            <input
              className="find-input"
              autoFocus
              placeholder="Find in this chat…"
              value={findQuery}
              onChange={(e) => setFindQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") { e.preventDefault(); findStep(e.shiftKey ? -1 : 1); }
                else if (e.key === "Escape") { e.preventDefault(); setFindOpen(false); setFindQuery(""); }
              }}
            />
            <span className="find-count">{findCount ? `${findCursor + 1}/${findCount}` : (findQuery.trim() ? "0" : "")}</span>
            <button className="find-nav" title="Previous (Shift+Enter)" disabled={!findCount} onClick={() => findStep(-1)}>↑</button>
            <button className="find-nav" title="Next (Enter)" disabled={!findCount} onClick={() => findStep(1)}>↓</button>
            <button className="find-nav" title="Close (Esc)" onClick={() => { setFindOpen(false); setFindQuery(""); }}>✕</button>
          </div>
        )}
        <div className="log" ref={logRef} onScroll={handleLogScroll} onContextMenu={onLogContextMenu}>
          {entries.length === 0 && (
            <div className="chat-empty-state">
              <img className="empty-logo" src={logo} alt="Beast" />
              <h2>BEAST</h2>
              <p>
                {hasTarget
                  ? <>Target: <strong>{activeTarget}</strong>. Tell me what to go after.</>
                  : "Point me at a domain, or pick an existing engagement from the sidebar."}
              </p>
              <div className="empty-suggestions">
                {hasTarget ? (
                  <>
                    <button onClick={() => setInput(`recon ${activeTarget} and discover endpoints`)}>
                      <code>recon {activeTarget} and discover endpoints</code>
                    </button>
                    <button onClick={() => setInput(`check ${activeTarget} for IDOR and access control issues`)}>
                      <code>check {activeTarget} for IDOR and access control issues</code>
                    </button>
                  </>
                ) : (
                  <>
                    <button onClick={() => { setInput("recon "); inputRef.current?.focus(); }}>
                      <code>recon &lt;domain&gt;</code>
                    </button>
                    <button onClick={() => { setInput("/program "); inputRef.current?.focus(); }}>
                      <code>/program list</code>
                    </button>
                  </>
                )}
                <button onClick={() => setInput("what did we find so far?")}>
                  <code>what did we find so far?</code>
                </button>
              </div>
              {!hasTarget && programs.length > 0 && (
                <div className="empty-attach">
                  <button className="attach-open-btn" onClick={openAttach}>
                    <IcoLink /> Attach this chat to a program
                  </button>
                </div>
              )}
            </div>
          )}

          {(() => {
            // Collapse consecutive identical non-user entries into one row with a
            // "xN" badge — e.g. an auto-continue loop that emits the same
            // "cut off mid-JSON" / error message turn after turn should read as a
            // single line, not a wall of duplicates. User messages never collapse.
            const sig = (x: Entry) => {
              const a = x as any;
              if (x.kind === "tool" || x.kind === "user") return null;
              const t = (a.text || "").trim();
              if (!t || a.streaming) return null;
              return `${x.kind} ${a.logKind || ""} ${t}`;
            };
            const rows: { e: Entry; key: number; repeat: number }[] = [];
            for (let i = 0; i < entries.length; i++) {
              const e = entries[i];
              const prev = rows.length ? rows[rows.length - 1] : null;
              const s = sig(e);
              if (prev && s !== null && s === sig(prev.e)) { prev.repeat++; }
              else { rows.push({ e, key: i, repeat: 1 }); }
            }
            let lastAssistantIdx = -1;
            for (let j = rows.length - 1; j >= 0; j--) { if (rows[j].e.kind === "assistant") { lastAssistantIdx = j; break; } }
            let uCount = -1;
            return rows.map((row, i) => {
              let userIndex = -1;
              if (row.e.kind === "user") { uCount++; userIndex = uCount; }
              return (
                <EntryRow key={row.key} entry={row.e} repeat={row.repeat}
                  isLastAssistant={i === lastAssistantIdx && !busy}
                  userIndex={userIndex}
                  onRegenerate={regenerate}
                  onEdit={busy ? undefined : editResend} />
              );
            });
          })()}

          {busy && <WorkingStatus label={statusLabel} />}
        </div>

        {userScrolled && entries.length > 0 && (
          <button className="scroll-bottom" title="Jump to latest" onClick={scrollToBottom}>
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M12 5v14M6 13l6 6 6-6"/></svg>
          </button>
        )}

        <div className="composer-area">
          {hasTarget && quickActions.length > 0 && (
            <div className="quick-actions">
              {quickActions.map((a) => (
                <button
                  key={a.name}
                  className="quick-action"
                  title={a.prefill ? `Prefill ${a.name}` : `Run ${a.name} on ${activeTarget}`}
                  disabled={busy && !a.prefill}
                  onClick={() => {
                    if (a.prefill) { setInput(a.name + " "); inputRef.current?.focus(); }
                    else sendText(a.name);
                  }}
                >
                  {a.label}
                </button>
              ))}
            </div>
          )}
          {mention && mentionList.length > 0 && (
            <div className="slash-popup mention-popup">
              <div className="mention-head">Scope to a target</div>
              {mentionList.map((t, i) => (
                <button
                  key={t}
                  className={`slash-item ${i === mentionHi ? "highlight" : ""}`}
                  onClick={() => pickMention(t)}
                  onMouseEnter={() => setMentionHi(i)}
                >
                  <span className="slash-name">@{t}</span>
                </button>
              ))}
            </div>
          )}
          {slashActive && slashFiltered.length > 0 && (
            <div className="slash-popup">
              {slashFiltered.map((c, i) => (
                <button
                  key={c.name}
                  className={`slash-item ${i === cmdHighlight ? "highlight" : ""}`}
                  onClick={() => pickCommand(c)}
                  onMouseEnter={() => setCmdHighlight(i)}
                >
                  <span className="slash-name">{c.name}</span>
                  <span className="slash-cat">{c.category}</span>
                  <span className="slash-desc">{c.description}</span>
                </button>
              ))}
            </div>
          )}
          <div className="composer">
            <button
              className="slash-trigger"
              title="Browse slash commands"
              onClick={() => { setInput("/"); inputRef.current?.focus(); }}
            >
              /
            </button>
            <textarea
              ref={inputRef}
              value={input}
              placeholder={busy ? "Hunting in progress… (you can queue more instructions)" : hasTarget ? `Message BEAST about ${activeTarget}… ("/" for commands, "@" for targets)` : `Message BEAST… ("/" for commands, "@" for targets)`}
              onChange={(e) => { setInput(e.target.value); updateMention(e.target.value, e.target.selectionStart ?? e.target.value.length); }}
              onKeyUp={(e) => updateMention(e.currentTarget.value, e.currentTarget.selectionStart ?? e.currentTarget.value.length)}
              onClick={(e) => updateMention(e.currentTarget.value, e.currentTarget.selectionStart ?? e.currentTarget.value.length)}
              onKeyDown={(e) => {
                if (mention && mentionList.length > 0) {
                  if (e.key === "ArrowDown") { e.preventDefault(); setMentionHi((h) => (h + 1) % mentionList.length); return; }
                  if (e.key === "ArrowUp") { e.preventDefault(); setMentionHi((h) => (h - 1 + mentionList.length) % mentionList.length); return; }
                  if (e.key === "Tab" || e.key === "Enter") { e.preventDefault(); pickMention(mentionList[mentionHi]); return; }
                  if (e.key === "Escape") { e.preventDefault(); setMention(null); return; }
                }
                if (slashActive && slashFiltered.length > 0) {
                  if (e.key === "ArrowDown") { e.preventDefault(); setCmdHighlight((h) => (h + 1) % slashFiltered.length); return; }
                  if (e.key === "ArrowUp") { e.preventDefault(); setCmdHighlight((h) => (h - 1 + slashFiltered.length) % slashFiltered.length); return; }
                  if (e.key === "Tab" || e.key === "Enter") { e.preventDefault(); pickCommand(slashFiltered[cmdHighlight]); return; }
                  if (e.key === "Escape") { e.preventDefault(); setInput(""); return; }
                }
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }}
              rows={1}
            />
            <div className="send-group">
              {busy && input.trim() && (
                <button className="send arrow" onClick={send} title="Queue this message">
                  <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" d="M12 19V5M5 12l7-7 7 7"/></svg>
                </button>
              )}
              {busy ? (
                <button className="send stop" onClick={stopTurn} title="Stop generating">
                  <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/></svg>
                </button>
              ) : (
                <button className="send arrow" onClick={send} disabled={!connected || !input.trim()} title="Send (Enter)">
                  <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" d="M12 19V5M5 12l7-7 7 7"/></svg>
                </button>
              )}
            </div>
          </div>
          {queued.length > 0 && (
            <div className="queued-row">
              {queued.map((qm, i) => (
                <span className="queued-chip" key={i} title={qm}>
                  <span className="queued-txt">{qm.length > 46 ? qm.slice(0, 46) + "…" : qm}</span>
                  <button className="queued-x" title="Remove from queue" onClick={() => setQueued((q) => q.filter((_, j) => j !== i))}>✕</button>
                </span>
              ))}
            </div>
          )}
          {/* active-model switcher — pick the model inline instead of in Settings */}
          <div className="composer-foot">
            <div className="model-switch">
              <button className="model-pill" title="Switch the model Beast uses — no key? you'll be prompted to add one" onClick={() => { setModelMenuOpen((v) => !v); if (!modelMenuOpen) refreshModelBar(); }}>
                <svg className="model-ic" viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3.2"/><circle cx="12" cy="12" r="8.2"/></svg>
                <span className="model-pill-name">{activeModel.model ? (activeModel.model.includes("/") ? activeModel.model.split("/").pop() : activeModel.model) : "No model set"}</span>
                <span className="model-pill-caret">▾</span>
              </button>
              {modelMenuOpen && (
                <>
                  <div className="model-backdrop" onClick={() => setModelMenuOpen(false)} />
                  <div className="model-menu">
                    <div className="model-menu-head">Switch model</div>
                    {/* role toggle — "Both" keeps one model; split for a strong
                        orchestrator + a cheaper synthesizer */}
                    <div className="model-role">
                      {(["both", "orchestrator", "synthesizer"] as const).map((r) => (
                        <button key={r} className={`model-role-btn ${modelRole === r ? "active" : ""}`} onClick={() => setModelRole(r)}>
                          {r === "both" ? "Both" : r === "orchestrator" ? "Orchestrator" : "Synthesizer"}
                        </button>
                      ))}
                    </div>
                    <div className="model-roles-now">
                      <span><b>Orchestrator</b> {activeModel.model ? (activeModel.model.includes("/") ? activeModel.model.split("/").pop() : activeModel.model) : "—"}</span>
                      <span><b>Synthesizer</b> {synthModel.model ? (synthModel.model.includes("/") ? synthModel.model.split("/").pop() : synthModel.model) : "—"}</span>
                    </div>
                    {(() => {
                      const target = modelRole === "synthesizer" ? synthModel : activeModel;
                      const inList = availModels.some((m) => m.provider === target.provider && m.name === target.model);
                      return (<>
                      {target.model && !inList && (
                        <button className="model-item current" onClick={() => setModelMenuOpen(false)}>
                          <span className="model-item-name">{target.model.includes("/") ? target.model.split("/").pop() : target.model}</span>
                          <span className="model-item-prov">{target.provider}</span>
                          <span className="model-check">✓</span>
                        </button>
                      )}
                      {availModels.map((m) => {
                        const cur = m.provider === target.provider && m.name === target.model;
                        return (
                          <button key={m.provider + m.name} className={`model-item ${cur ? "current" : ""}`} onClick={() => switchModel(m.provider, m.name)}>
                            <span className="model-item-name">{m.name.includes("/") ? m.name.split("/").pop() : m.name}</span>
                            <span className="model-item-prov">{m.provider}</span>
                            {cur && <span className="model-check">✓</span>}
                          </button>
                        );
                      })}
                      </>);
                    })()}
                    {PROVIDERS.filter((p) => p !== "ollama" && !configuredProviders.includes(p)).length > 0 && (
                      <div className="model-menu-sub">Add a key to unlock</div>
                    )}
                    {PROVIDERS.filter((p) => p !== "ollama" && !configuredProviders.includes(p)).map((p) => (
                      <button key={p} className="model-item locked" onClick={() => openKeyForProvider(p)} title={`Configure a ${p} API key to use its models`}>
                        <span className="model-item-name">{p}</span>
                        <span className="model-item-prov">add key</span>
                        <svg className="model-lock" viewBox="0 0 24 24" width="12" height="12" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>
                      </button>
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
        </>
        )}
        </>
        )}
      </main>

      {/* ── RIGHT RAIL ─── */}
      <aside className={`rail right ${rightCollapsed ? "collapsed" : ""}`}>
        <button
          className="rail-toggle solo"
          title={rightCollapsed ? "Show findings & actions" : "Hide panel"}
          onClick={() => setRightCollapsed((v) => !v)}
        >
          {rightCollapsed ? "«" : "»"}
        </button>
        {!rightCollapsed && (
          <>
            <div className="rail-section-title">
              ACTIONS <span className="count">{runningCount > 0 ? `${runningCount} running` : actions.length}</span>
            </div>
            <div className="action-list">
              {actions.slice(-14).reverse().map((a, i) => (
                <div key={i} className={`action ${a.done ? "done" : "running"}`}>
                  <span className="action-dot" />
                  <span className="action-name">{a.tool}</span>
                  <span className="action-args">{prettyArgs(a.args)}</span>
                </div>
              ))}
              {actions.length === 0 && <div className="empty">no actions yet</div>}
            </div>
            <div className="rail-section-title">
              FINDINGS <span className="count">{findings.length}</span>
            </div>
            <div className="finding-list">
              {sortedFindings.map((f) => (
                <div key={f.id} className="finding">
                  <div className="finding-head">
                    <span className={`sev sev-${f.severity}`}>{f.severity}</span>
                    <span className="finding-title">{f.title || f.kind || "finding"}</span>
                  </div>
                  {scope.kind === "program" && f.target && <div className="finding-ep">{f.target}</div>}
                  {f.endpoint && <div className="finding-ep">{f.endpoint}</div>}
                  {f.report && (
                    <button
                      className="view-report"
                      onClick={() => setReport({ title: f.title || "report", file: f.report!, target: f.target || activeTarget })}
                    >
                      view report
                    </button>
                  )}
                </div>
              ))}
              {findings.length === 0 && <div className="empty">no findings yet</div>}
            </div>
          </>
        )}
      </aside>

      {shortcutsOpen && <ShortcutsModal onClose={() => setShortcutsOpen(false)} />}
      {investigate && (() => {
        const chats = sessions.filter((s) => s.target === investigate.target);
        return (
          <div className="modal-backdrop" onClick={() => setInvestigate(null)}>
            <div className="modal invest-modal" onClick={(e) => e.stopPropagation()}>
              <div className="modal-head"><span>Ask Beast</span><button onClick={() => setInvestigate(null)}>✕</button></div>
              <div className="modal-body">
                <p className="invest-p">
                  <code>{investigate.target}</code>{investigate.programLabel ? <> is in the <strong>{investigate.programLabel}</strong> program.</> : <> already has chats.</>} Where should the investigation go?
                </p>
                <div className="invest-choices">
                  <button className="invest-choice primary" onClick={() => investigateToProgram(investigate.target, investigate.program, investigate.text)}>
                    <span className="invest-choice-t">{investigate.program ? <>New chat in {investigate.programLabel}</> : <>New chat on {investigate.target}</>}</span>
                    <span className="invest-choice-d">{investigate.program ? "Fresh conversation, kept under this program." : "Start a fresh conversation on this target."}</span>
                  </button>
                  {chats.length > 0 && <div className="invest-sub">or continue an existing chat</div>}
                  {chats.map((s) => (
                    <button key={s.id} className="invest-choice" onClick={() => investigateToSession(s.id, investigate.text)}>
                      <span className="invest-choice-t">{s.title || "Untitled chat"}</span>
                      <span className="invest-choice-d">{s.target || "scope-free"}</span>
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        );
      })()}
      {ctxMenu && (
        <>
          <div className="ctx-backdrop" onClick={() => setCtxMenu(null)} onContextMenu={(e) => { e.preventDefault(); setCtxMenu(null); }} />
          <div className="ctx-menu" style={{ left: Math.min(ctxMenu.x, window.innerWidth - 230), top: Math.min(ctxMenu.y, window.innerHeight - 160) }}>
            <div className="ctx-head">{ctxMenu.type === "jwt" ? "JWT token" : "URL"}</div>
            <div className="ctx-val">{ctxMenu.value.length > 48 ? ctxMenu.value.slice(0, 48) + "…" : ctxMenu.value}</div>
            {ctxMenu.type === "url" ? (
              <>
                <button className="ctx-item" onClick={() => openInTester("repeater", ctxMenu.value)}>Send to HTTP Repeater</button>
                <button className="ctx-item" onClick={() => openInTester("headers", ctxMenu.value)}>Send to Security Headers</button>
                <button className="ctx-item" onClick={() => openInTester("cors", ctxMenu.value)}>Send to CORS tester</button>
              </>
            ) : (
              <button className="ctx-item" onClick={() => openInTester("jwt", ctxMenu.value)}>Send to JWT Inspector</button>
            )}
            <button className="ctx-item ctx-copy" onClick={() => { navigator.clipboard?.writeText(ctxMenu.value).catch(() => {}); setCtxMenu(null); }}>Copy</button>
          </div>
        </>
      )}
      {report && (
        <ReportModal
          title={report.title}
          target={report.target}
          file={report.file}
          api={API}
          onClose={() => setReport(null)}
        />
      )}
      {paletteOpen && (
        <div className="palette-backdrop" onClick={() => runPalette()}>
          <div className="palette" onClick={(e) => e.stopPropagation()}>
            <input
              className="palette-input"
              autoFocus
              placeholder="Jump to a chat, target, or command…"
              value={paletteQuery}
              onChange={(e) => { setPaletteQuery(e.target.value); setPaletteIdx(0); }}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown") { e.preventDefault(); setPaletteIdx((i) => Math.min(paletteFiltered.length - 1, i + 1)); }
                else if (e.key === "ArrowUp") { e.preventDefault(); setPaletteIdx((i) => Math.max(0, i - 1)); }
                else if (e.key === "Enter") { e.preventDefault(); runPalette(paletteFiltered[paletteIdx]); }
                else if (e.key === "Escape") { e.preventDefault(); setPaletteOpen(false); }
              }}
            />
            <div className="palette-list">
              {paletteFiltered.map((it, i) => (
                <button
                  key={it.group + it.label + i}
                  className={`palette-row ${i === paletteIdx ? "active" : ""}`}
                  onMouseEnter={() => setPaletteIdx(i)}
                  onClick={() => runPalette(it)}
                >
                  <span className="palette-group">{it.group}</span>
                  <span className="palette-label">{it.label}</span>
                  {it.hint && <span className="palette-hint">{it.hint}</span>}
                </button>
              ))}
              {paletteFiltered.length === 0 && <div className="empty">no matches</div>}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** Component to render any Entry row (User prompt, Assistant reply, Tool Card, or Status) */
function EntryRow({ entry, isLastAssistant, userIndex, repeat, onRegenerate, onEdit }: {
  entry: Entry;
  isLastAssistant?: boolean;
  userIndex?: number;
  repeat?: number;
  onRegenerate?: () => void;
  onEdit?: (userIndex: number, text: string) => void;
}) {
  const repeatBadge = (repeat ?? 1) > 1
    ? <span className="repeat-badge" title={`This message repeated ${repeat} times`}>×{repeat}</span>
    : null;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");

  if (entry.kind === "user") {
    const canEdit = !!onEdit && (userIndex ?? -1) >= 0;
    if (editing) {
      const commit = () => { onEdit?.(userIndex ?? -1, draft); setEditing(false); };
      return (
        <div className="chat-row user-row">
          <div className="user-edit">
            <textarea className="user-edit-area" value={draft} autoFocus
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); commit(); }
                if (e.key === "Escape") setEditing(false);
              }} />
            <div className="user-edit-actions">
              <button className="ue-btn" onClick={commit}>Send</button>
              <button className="ue-btn ghost" onClick={() => setEditing(false)}>Cancel</button>
            </div>
          </div>
        </div>
      );
    }
    return (
      <div className="chat-row user-row">
        <div className="user-bubble">
          {entry.text}
          {canEdit && (
            <button className="user-edit-btn" title="Edit & resend"
              onClick={() => { setDraft(entry.text); setEditing(true); }}>
              <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
            </button>
          )}
        </div>
      </div>
    );
  }

  if (entry.kind === "assistant") {
    return (
      <div className="chat-row assistant-row">
        <div className="assistant-avatar">
          <img src={logo} alt="Beast" />
        </div>
        <div className="assistant-content">
          <div className="assistant-header">
            <span className="assistant-name">BEAST</span>
            {repeatBadge}
          </div>
          <div className="assistant-body md" onClick={handleCodeClick} dangerouslySetInnerHTML={renderMd(entry.text)} />
          {entry.streaming && <span className="stream-caret" />}
          {!entry.streaming && entry.text && (
            <div className="msg-actions">
              <button className="act-btn" title="Copy message"
                onClick={(ev) => {
                  const btn = ev.currentTarget;
                  navigator.clipboard?.writeText(entry.text).then(() => {
                    btn.classList.add("ok");
                    setTimeout(() => btn.classList.remove("ok"), 1300);
                  }).catch(() => {});
                }}>
                <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" d="M9 9h10v10H9zM5 15V5h10"/></svg>
                <span className="act-label">Copy</span>
              </button>
              <button className="act-btn" title="Share / copy as quote"
                onClick={(ev) => {
                  const btn = ev.currentTarget;
                  const share = `> ${entry.text.replace(/\n/g, "\n> ")}\n\n— BEAST`;
                  const done = () => { btn.classList.add("ok"); setTimeout(() => btn.classList.remove("ok"), 1300); };
                  if (navigator.share) { navigator.share({ text: entry.text }).then(done).catch(() => {}); }
                  else { navigator.clipboard?.writeText(share).then(done).catch(() => {}); }
                }}>
                <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" d="M4 12v7a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-7M16 6l-4-4-4 4M12 2v13"/></svg>
                <span className="act-label">Share</span>
              </button>
              {isLastAssistant && onRegenerate && (
                <button className="act-btn" title="Regenerate reply" onClick={onRegenerate}>
                  <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" d="M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6"/></svg>
                  <span className="act-label">Retry</span>
                </button>
              )}
              {(entry.elapsedMs || entry.at) && (
                <span className="act-time" title={fmtClock(entry.at)}>
                  {entry.elapsedMs ? fmtDuration(entry.elapsedMs) : fmtClock(entry.at)}
                </span>
              )}
            </div>
          )}
        </div>
      </div>
    );
  }

  if (entry.kind === "tool") {
    return <ToolCardView card={entry} />;
  }

  // Generic log line (finding, error, section)
  if (entry.logKind === "finding") {
    return <div className="line finding">{entry.text}{repeatBadge}</div>;
  }
  if (entry.logKind === "section") {
    return <div className="line section">{entry.text}{repeatBadge}</div>;
  }
  return <div className={`line ${entry.logKind}`}>{entry.text}{repeatBadge}</div>;
}

function TargetRow({ name, label, nested, active, onSelect, onDelete }: {
  name: string; label: string; nested?: boolean; active: boolean;
  onSelect: (n: string) => void; onDelete: (n: string) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  if (confirming) {
    return (
      <div className={`target-row confirming ${nested ? "nested" : ""}`}>
        <span className="target-confirm-label" title={name}>Remove {label}?</span>
        <button className="target-confirm-yes" onClick={(e) => { e.stopPropagation(); setConfirming(false); onDelete(name); }}>Remove</button>
        <button className="target-confirm-no" onClick={(e) => { e.stopPropagation(); setConfirming(false); }}>Cancel</button>
      </div>
    );
  }
  return (
    <div className={`target-row ${nested ? "nested" : ""} ${active ? "active" : ""}`}>
      <button className={`target ${nested ? "nested" : ""} ${active ? "active" : ""}`} onClick={() => onSelect(name)} title={name}>
        <span className="target-dot" /><span className="target-name">{label}</span>
      </button>
      <button className="target-del" title="Remove this target" onClick={(e) => { e.stopPropagation(); setConfirming(true); }}>✕</button>
    </div>
  );
}

// The rotating "it's working" phrases, ported verbatim from the TUI's
// WorkingIndicator (hellhound/core/tui_status.py) so the GUI and terminal
// speak with the same voice. Loose "just starting -> deep in it -> wrapping
// up" order; walked by elapsed seconds so a long turn visibly moves through
// them instead of sitting on one word.
const HUNT_PHRASES = [
  "Picking up the scent", "On the hunt", "Sniffing around", "Digging in",
  "Working on it", "Poking the target", "Cooking", "Chasing it down",
  "Correlating", "Still at it", "Wrapping up",
];
const PHRASE_EVERY = 4; // seconds each phrase stays up (matches the TUI)

// The live status line shown for the whole duration of a turn. When a tool
// pins a specific label (set_label -> status_label), we show THAT; otherwise
// we cycle the hunt phrases. The text itself shimmers (a slow highlight
// sweeping across dimmed characters) for the "Claude feel" — the TUI gets the
// same liveness from its braille spinner.
function WorkingStatus({ label }: { label: string }) {
  const [t0] = useState(() => Date.now());
  const [, force] = useState(0);
  useEffect(() => {
    const id = setInterval(() => force((n) => (n + 1) % 1_000_000), 1000);
    return () => clearInterval(id);
  }, []);
  const elapsed = Math.floor((Date.now() - t0) / 1000);
  // A pinned tool label already carries its own "(Ns)" timer, so don't double
  // it; a bare phrase gets the global elapsed appended.
  const text = label || `${HUNT_PHRASES[Math.floor(elapsed / PHRASE_EVERY) % HUNT_PHRASES.length]}…`;
  const suffix = label ? "esc to cancel" : `${elapsed}s · esc to cancel`;
  return (
    <div className="turn-status-bar">
      <span className="spinner" />
      <span className="shimmer-text">{text}</span>
      <span className="status-elapsed">{suffix}</span>
    </div>
  );
}

function ToolCardView({ card }: { card: ToolCard }) {
  const [open, setOpen] = useState(false);
  const preview = card.done ? resultPreview(card.result) : "";
  return (
    <div className={`tool-card ${card.done ? "done" : "running"}`}>
      <button className="tool-head" onClick={() => setOpen((v) => !v)}>
        <span className="tool-dot" />
        <span className="tool-name">{card.tool}</span>
        <span className="tool-args">{prettyArgs(card.args)}</span>
        <span className="tool-caret">{open ? "▾" : "▸"}</span>
      </button>
      {open && card.done && <pre className="tool-result">{preview.slice(0, 25000)}</pre>}
    </div>
  );
}

function ShortcutsModal({ onClose }: { onClose: () => void }) {
  const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
  const mod = isMac ? "⌘" : "Ctrl";
  const groups: { title: string; items: [string[], string][] }[] = [
    {
      title: "Chats & navigation",
      items: [
        [[mod, "K"], "Command palette — jump to any chat, target, or command"],
        [[mod, "N"], "New chat"],
        [[mod, "F"], "Search your chats"],
        [[mod, "Shift", "F"], "Find in the current chat"],
        [[mod, "B"], "Show / hide the left sidebar"],
      ],
    },
    {
      title: "View",
      items: [
        [[mod, "="], "Zoom in"],
        [[mod, "−"], "Zoom out"],
        [[mod, "0"], "Reset zoom"],
        [[mod, "/"], "This shortcuts list"],
      ],
    },
    {
      title: "Composer & turns",
      items: [
        [["Enter"], "Send message"],
        [["Shift", "Enter"], "New line"],
        [["Esc"], "Stop the running turn, or close an open panel"],
        [["↑", "↓", "Enter"], "Navigate & run items in the command palette"],
      ],
    },
  ];
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal shortcuts-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><span>Keyboard shortcuts</span><button onClick={onClose}>✕</button></div>
        <div className="modal-body">
          {groups.map((g) => (
            <div className="sc-group" key={g.title}>
              <div className="sc-group-title">{g.title}</div>
              {g.items.map(([keys, desc]) => (
                <div className="sc-row" key={desc}>
                  <span className="sc-keys">
                    {keys.map((k, i) => (
                      <span key={i}>
                        <kbd className="kbd">{k}</kbd>
                        {i < keys.length - 1 && <span className="sc-plus">+</span>}
                      </span>
                    ))}
                  </span>
                  <span className="sc-desc">{desc}</span>
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

interface CorsResult {
  request: { url: string; origin: string; method: string; credentials: boolean };
  response: { status: number; acao: string | null; acac: string | null; acam: string | null; vary: string | null };
  verdict: { vulnerable: boolean; severity: string; reason: string };
}

// The Tester workspace — a home for active security-test tools (CORS today,
// more to come). Mirrors Settings: a left tool rail + a roomy content pane,
// living inside the center column with the sidebar still visible.
const TESTER_TOOLS = [
  { id: "repeater", label: "HTTP Repeater", sub: "send a raw request" },
  { id: "headers", label: "Security Headers", sub: "response hardening grade" },
  { id: "jwt", label: "JWT Inspector", sub: "decode & inspect a token" },
  { id: "cors", label: "CORS", sub: "cross-origin read access" },
] as const;
type TesterTool = (typeof TESTER_TOOLS)[number]["id"];

function TesterView({ initialUrl, initialToken, initialTool, onClose }: { initialUrl: string; initialToken?: string; initialTool?: string; onClose: () => void }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  const [tool, setTool] = useState<TesterTool>((TESTER_TOOLS.some((t) => t.id === initialTool) ? initialTool : "repeater") as TesterTool);
  return (
    <div className="page-view tester-view">
      <div className="fullpage-head">
        <span>Tester <span className="cors-sub">active security-test tools</span></span>
        <button className="fullpage-close" title="Close (Esc)" onClick={onClose}>✕</button>
      </div>
      <div className="fullpage-main">
        <nav className="fullpage-nav">
          {TESTER_TOOLS.map((t) => (
            <button key={t.id} className={`fullpage-nav-item tester-nav-item ${tool === t.id ? "active" : ""}`} onClick={() => setTool(t.id)}>
              <span className="tester-nav-label">{t.label}</span>
              <span className="tester-nav-sub">{t.sub}</span>
            </button>
          ))}
          <div className="tester-nav-soon">More tools coming</div>
        </nav>
        <div className="fullpage-content">
          <div className="fullpage-scroll tester-scroll">
            {tool === "repeater" && <RepeaterTool initialUrl={initialUrl} />}
            {tool === "headers" && <SecHeadersTool initialUrl={initialUrl} />}
            {tool === "jwt" && <JwtTool initialToken={initialToken} />}
            {tool === "cors" && <CorsTool initialUrl={initialUrl} />}
          </div>
        </div>
      </div>
    </div>
  );
}

function CorsTool({ initialUrl }: { initialUrl: string }) {
  const [url, setUrl] = useState(initialUrl);
  const [origin, setOrigin] = useState("https://beast-cors-poc.evil.example");
  const [method, setMethod] = useState("GET");
  const [creds, setCreds] = useState(true);
  const [busy, setBusy] = useState(false);
  const [server, setServer] = useState<CorsResult | null>(null);
  const [serverErr, setServerErr] = useState("");
  const [live, setLive] = useState<{ ok: boolean; note: string } | null>(null);
  const [liveBusy, setLiveBusy] = useState(false);

  const runServer = async () => {
    setBusy(true); setServerErr(""); setServer(null);
    try {
      const r = await fetch(`${API}/api/cors-test`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: url.trim(), origin: origin.trim(), method, credentials: creds }) });
      const d = await r.json();
      if (d.status === "success") setServer(d); else setServerErr(d.error || "probe failed");
    } catch (e: any) { setServerErr(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  // Real cross-origin fetch from THIS GUI's origin — the authentic browser demo.
  const runLive = async () => {
    setLiveBusy(true); setLive(null);
    try {
      const res = await fetch(url.trim(), { method, credentials: creds ? "include" : "omit", mode: "cors" });
      const body = await res.text();
      setLive({ ok: true, note: `Browser ALLOWED the cross-origin read from ${location.origin} → HTTP ${res.status}, ${body.length} bytes readable. The target reflects an arbitrary origin, so this CORS is genuinely exploitable from any site.` });
    } catch (e: any) {
      setLive({ ok: false, note: `Browser BLOCKED the cross-origin read (${e?.message || "CORS error"}). The target does NOT permit ${location.origin}, so it's not exploitable cross-site from an arbitrary origin.` });
    } finally { setLiveBusy(false); }
  };

  const v = server?.verdict;
  const resp = server?.response;
  const hdr = (name: string, val: string | null, hot?: boolean) => (
    <div className={`cors-hline ${hot ? "hot" : ""} ${val == null ? "absent" : ""}`}>
      <span className="cors-hname">{name}</span>
      <span className="cors-hval">{val ?? "— not present —"}</span>
    </div>
  );
  return (
    <div className="cors-tool">
        <div className="cors-intro">
          <h2>CORS tester</h2>
          <p>Probe a URL for cross-origin read access. The server sends a spoofed <code>Origin</code> a browser can’t fake and inspects the <code>Access-Control-*</code> reply; the live test fires a real cross-origin <code>fetch()</code> from this app’s own origin.</p>
        </div>
        {/* request bar — method · url · send */}
        <div className="cors-bar">
          <select className="cors-method" value={method} onChange={(e) => setMethod(e.target.value)}>
            {["GET", "POST", "PUT", "DELETE", "OPTIONS"].map((m) => <option key={m}>{m}</option>)}
          </select>
          <input className="cors-url" placeholder="https://target.tld/api/me" value={url} autoFocus
            onChange={(e) => setUrl(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") runServer(); }} />
          <button className="cors-send" disabled={busy || !url.trim()} onClick={runServer}>{busy ? "Sending…" : "Send"}</button>
        </div>
        <div className="cors-opts">
          <label className="cors-opt"><span>Origin</span><input value={origin} onChange={(e) => setOrigin(e.target.value)} /></label>
          <label className="cors-opt chk"><input type="checkbox" checked={creds} onChange={(e) => setCreds(e.target.checked)} /> send credentials (cookies)</label>
          <button className="cors-live-btn" disabled={liveBusy || !url.trim()} onClick={runLive} title="Fire a real cross-origin fetch from this app's own origin">{liveBusy ? "Testing…" : "▶ Live browser test"}</button>
        </div>

        {serverErr && <div className="cors-err">{serverErr}</div>}

        {v && (
          <div className={`cors-verdict sev-${v.severity}`}>
            <span className="cors-badge">{v.vulnerable ? `vulnerable · ${v.severity}` : "not vulnerable"}</span>
            <p>{v.reason}</p>
          </div>
        )}

        {(server || !v) && (
          <div className="cors-panes">
            <div className="cors-pane">
              <div className="cors-pane-head">Request</div>
              <div className="cors-pane-body">
                {server ? (
                  <>
                    <div className="cors-reqline">{server.request.method} {server.request.url}</div>
                    {hdr("Origin", server.request.origin, true)}
                    {hdr("Credentials", server.request.credentials ? "include (cookies)" : "omit", false)}
                  </>
                ) : <div className="cors-empty">Send a request to see what was sent.</div>}
              </div>
            </div>
            <div className="cors-pane">
              <div className="cors-pane-head">Response {resp ? <span className={`cors-status s${Math.floor(resp.status / 100)}`}>{resp.status}</span> : null}</div>
              <div className="cors-pane-body">
                {resp ? (
                  <>
                    {hdr("Access-Control-Allow-Origin", resp.acao, true)}
                    {hdr("Access-Control-Allow-Credentials", resp.acac, true)}
                    {hdr("Access-Control-Allow-Methods", resp.acam, false)}
                    {hdr("Vary", resp.vary, false)}
                  </>
                ) : <div className="cors-empty">The target's CORS response headers appear here.</div>}
              </div>
            </div>
          </div>
        )}

        {live && <div className={`cors-live ${live.ok ? "hit" : "miss"}`}>{live.note}</div>}
    </div>
  );
}

// ── Tools workspace ───────────────────────────────────────────────────────
// Every runnable scanner as a card with its own flags (rendered from the
// tool's parameter schema) — run it directly on a target, no AI loop. Output
// streams in from the executor over the chat WS.
interface ToolSpecJson { name: string; description: string; category: string; parameters: any; binary?: string; available?: boolean; install_hint?: string }
function ToolsView({ activeTarget, targets, toolRuns, runTool, stopTool, onInvestigate, onClose }: {
  activeTarget: string; targets: string[];
  toolRuns: Record<string, { tool: string; log: any[]; result: any; done: boolean }>;
  runTool: (tool: string, args: Record<string, any>, target: string) => string;
  stopTool: (runId: string) => void;
  onInvestigate: (tool: string, target: string, result: any) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  const [tools, setTools] = useState<ToolSpecJson[]>([]);
  const [cat, setCat] = useState<string>("");
  const [q, setQ] = useState("");
  const [target, setTarget] = useState(activeTarget || "");
  useEffect(() => {
    fetch(`${API}/api/tools`).then((r) => r.json()).then((d) => {
      const t: ToolSpecJson[] = d.tools || [];
      setTools(t);
      setCat((c) => c || (t[0]?.category || ""));
    }).catch(() => {});
  }, []);
  const cats = [...new Set(tools.map((t) => t.category))].sort();
  const filtered = q.trim()
    ? tools.filter((t) => (t.name + " " + t.description).toLowerCase().includes(q.toLowerCase()))
    : tools.filter((t) => t.category === cat);

  return (
    <div className="page-view tools-view">
      <div className="fullpage-head">
        <span>Tools <span className="cors-sub">run a scanner directly — no AI</span></span>
        <button className="fullpage-close" title="Close (Esc)" onClick={onClose}>✕</button>
      </div>
      <div className="fullpage-main">
        <nav className="fullpage-nav tools-nav">
          <input className="tools-search" placeholder="Search tools…" value={q} onChange={(e) => setQ(e.target.value)} />
          {!q.trim() && cats.map((c) => (
            <button key={c} className={`fullpage-nav-item ${cat === c ? "active" : ""}`} onClick={() => setCat(c)}>
              {c} <span className="fv-count">{tools.filter((t) => t.category === c).length}</span>
            </button>
          ))}
        </nav>
        <div className="fullpage-content">
          <div className="fullpage-scroll tools-scroll">
            <div className="tools-targetbar">
              <label>Target</label>
              <input list="tools-targets" value={target} onChange={(e) => setTarget(e.target.value)} placeholder="example.com or https://example.com/path" />
              <datalist id="tools-targets">{targets.map((t) => <option key={t} value={t} />)}</datalist>
            </div>
            <div className="tools-grid">
              {filtered.map((t) => <ToolCard key={t.name} spec={t} target={target} runTool={runTool} stopTool={stopTool} onInvestigate={onInvestigate} toolRuns={toolRuns} />)}
              {filtered.length === 0 && <div className="cors-empty">No tools match.</div>}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

// Known option sets for params the JSON-schema leaves as free text — rendered
// as toggle chips / dropdowns instead of a text box. Keyed "<tool>.<param>"
// (specific) or "<param>" (applies to every tool with that param).
const TOOL_OPTION_PRESETS: Record<string, { options: string[]; multi?: boolean }> = {
  "severity": { options: ["info", "low", "medium", "high", "critical"], multi: true },
  "nuclei_scan.tags": { options: ["cve", "exposure", "misconfiguration", "takeover", "default-login", "panel", "config", "tech", "sqli", "xss", "rce", "lfi", "ssrf", "redirect", "xxe", "ssti", "disclosure", "backup", "debug", "token", "auth-bypass"], multi: true },
};
const presetFor = (tool: string, k: string) => TOOL_OPTION_PRESETS[`${tool}.${k}`] || TOOL_OPTION_PRESETS[k];

// One result object → a compact human line (severity badge + title + location).
function toolResultLine(o: any): React.ReactNode {
  if (o == null || typeof o !== "object") return <span className="tc-rloc">{String(o)}</span>;
  const sev = o.severity || o.sev;
  const title = o.title || o.name || o.template || o.template_id || o.id || o.kind || o.type || o.matcher_name;
  const loc = o.url || o.endpoint || o.host || o.matched || o.matched_at || o.location || o.path || o.value || o.subdomain;
  if (!sev && !title && !loc) return <span className="tc-rloc">{JSON.stringify(o).slice(0, 140)}</span>;
  return <>
    {sev && <span className={`sev sev-${String(sev).toLowerCase()}`}>{String(sev)}</span>}
    {title && <span className="tc-rtitle">{String(title)}</span>}
    {loc && <span className="tc-rloc">{String(loc)}</span>}
  </>;
}

function ToolResultView({ result }: { result: any }) {
  const [raw, setRaw] = useState(false);
  if (result == null) return null;
  if (typeof result !== "object") return <div className="tc-rnote">{String(result)}</div>;
  const err = typeof result.error === "string" ? result.error : "";
  const note = typeof result.note === "string" ? result.note : "";
  const skip = new Set(["error", "note"]);
  return (
    <div className="tc-rview">
      <button className="tc-rtoggle" onClick={() => setRaw((r) => !r)}>{raw ? "← formatted" : "raw JSON"}</button>
      {raw ? <pre className="tc-result">{JSON.stringify(result, null, 2)}</pre> : <>
        {err && <div className="tc-rerr">{err}</div>}
        {note && <div className="tc-rnote">{note}</div>}
        {Object.entries(result).map(([k, v]) => {
          if (skip.has(k)) return null;
          if (Array.isArray(v)) {
            if (v.length === 0) return null;
            const strs = v.every((x) => x == null || typeof x !== "object");
            const cap = strs ? 120 : 60;
            return (
              <div className="tc-rblock" key={k}>
                <div className="tc-rlabel">{k.replace(/_/g, " ")} <span className="tc-rcount">{v.length}</span></div>
                {strs
                  ? <div className="tc-rchips">{v.slice(0, cap).map((x, i) => <span className="tc-rchip" key={i}>{String(x)}</span>)}</div>
                  : <div className="tc-rlist">{v.slice(0, cap).map((o, i) => <div className="tc-ritem" key={i}>{toolResultLine(o)}</div>)}</div>}
                {v.length > cap && <div className="tc-rmore">+{v.length - cap} more — see raw JSON</div>}
              </div>
            );
          }
          if (v && typeof v === "object") {
            return (
              <div className="tc-rblock" key={k}>
                <div className="tc-rlabel">{k.replace(/_/g, " ")}</div>
                <div className="tc-rkv">{Object.entries(v).map(([kk, vv]) => <div className="tc-rrow" key={kk}><span>{kk}</span><span>{typeof vv === "object" ? JSON.stringify(vv) : String(vv)}</span></div>)}</div>
              </div>
            );
          }
          if (v === "" || v == null) return null;
          return <div className="tc-rrow solo" key={k}><span>{k.replace(/_/g, " ")}</span><span>{String(v)}</span></div>;
        })}
      </>}
    </div>
  );
}

function ToolCard({ spec, target, runTool, stopTool, onInvestigate, toolRuns }: {
  spec: ToolSpecJson; target: string;
  runTool: (tool: string, args: Record<string, any>, target: string) => string;
  stopTool: (runId: string) => void;
  onInvestigate: (tool: string, target: string, result: any) => void;
  toolRuns: Record<string, { tool: string; log: any[]; result: any; done: boolean }>;
}) {
  const props: Record<string, any> = spec.parameters?.properties || {};
  const required: string[] = spec.parameters?.required || [];
  const targetKeys = ["target", "domain", "url", "host", "hostname"];
  const LS_KEY = `beast.tool.${spec.name}.args`;
  const [open, setOpen] = useState(false);
  const [args, setArgs] = useState<Record<string, any>>(() => {
    const init: Record<string, any> = {};
    for (const [k, v] of Object.entries(props)) {
      const d = (v as any).default;
      if (d === undefined) continue;
      const preset = presetFor(spec.name, k);
      init[k] = preset?.multi && typeof d === "string" ? d.split(",").map((s) => s.trim()).filter(Boolean) : d;
    }
    // restore last-used options for this tool (remembers your picks)
    try { const saved = JSON.parse(localStorage.getItem(LS_KEY) || "null"); if (saved && typeof saved === "object") Object.assign(init, saved); } catch { /* ignore */ }
    return init;
  });
  const [runId, setRunId] = useState<string | null>(null);
  const run = runId ? toolRuns[runId] : null;
  const busy = !!run && !run.done;
  const unavailable = spec.available === false;
  // required params not covered by the shared Target field
  const missingRequired = required.filter((k) => !targetKeys.includes(k) && (args[k] === undefined || args[k] === "" || (Array.isArray(args[k]) && !args[k].length)));

  const set = (k: string, val: any) => setArgs((a) => { const next = { ...a, [k]: val }; try { localStorage.setItem(LS_KEY, JSON.stringify(next)); } catch { /* ignore */ } return next; });
  const fire = () => {
    const finalArgs: Record<string, any> = {};
    for (const [k, v] of Object.entries(args)) {
      const preset = presetFor(spec.name, k);
      if (preset?.multi && Array.isArray(v)) { if (v.length) finalArgs[k] = v.join(","); }
      else if (v !== "" && v != null) finalArgs[k] = v;
    }
    // auto-fill the tool's target-ish param from the shared Target field
    for (const k of Object.keys(props)) if (targetKeys.includes(k) && !finalArgs[k] && target) finalArgs[k] = target;
    setRunId(runTool(spec.name, finalArgs, target));
    setOpen(true);
  };

  const control = (k: string, p: any) => {
    const preset = presetFor(spec.name, k);
    if (preset) {
      const sel: string[] = Array.isArray(args[k]) ? args[k] : (typeof args[k] === "string" && args[k] ? args[k].split(",").map((s: string) => s.trim()).filter(Boolean) : []);
      if (preset.multi) return (
        <div className="tc-chips">
          {preset.options.map((o) => {
            const on = sel.includes(o);
            return <button type="button" key={o} className={`tc-chip ${on ? "on" : ""}`} onClick={() => set(k, on ? sel.filter((x) => x !== o) : [...sel, o])}>{o}</button>;
          })}
        </div>
      );
      return <select value={args[k] ?? ""} onChange={(e) => set(k, e.target.value)}><option value="">—</option>{preset.options.map((o) => <option key={o} value={o}>{o}</option>)}</select>;
    }
    const enumv = p.enum as any[] | undefined;
    if (enumv) return <select value={args[k] ?? ""} onChange={(e) => set(k, e.target.value)}><option value="">—</option>{enumv.map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}</select>;
    if (p.type === "boolean") return <button type="button" className={`tc-switch ${args[k] ? "on" : ""}`} onClick={() => set(k, !args[k])} aria-pressed={!!args[k]}><span /></button>;
    if (p.type === "integer" || p.type === "number") return <input type="number" value={args[k] ?? ""} onChange={(e) => set(k, e.target.value === "" ? "" : Number(e.target.value))} />;
    const isTgt = targetKeys.includes(k);
    return <input value={args[k] ?? ""} placeholder={isTgt ? "(uses Target above)" : ""} onChange={(e) => set(k, e.target.value)} />;
  };

  return (
    <div className={`trun-card ${open ? "open" : ""}`}>
      <div className="tc-top" onClick={() => setOpen((o) => !o)}>
        <div className="tc-head">
          <span className="tc-name">{spec.name}</span>
          {spec.binary && <span className={`tc-avail ${unavailable ? "off" : "on"}`} title={unavailable ? `needs ${spec.binary} — ${spec.install_hint}` : `${spec.binary} ready`}>{unavailable ? `needs ${spec.binary}` : "ready"}</span>}
          <span className="tc-caret">{open ? "▾" : "▸"}</span>
        </div>
        <div className="tc-desc">{spec.description}</div>
      </div>
      {open && (
        <>
          <div className="tc-form">
            {Object.entries(props).map(([k, p]) => (
              <div className="tc-field" key={k}>
                <label>{k}{required.includes(k) && <span className="tc-req">*</span>}</label>
                {control(k, p)}
                {(p as any).description && <span className="tc-hint">{String((p as any).description).slice(0, 90)}</span>}
              </div>
            ))}
            {Object.keys(props).length === 0 && <div className="tc-noargs">No options — runs on the Target above.</div>}
          </div>
          {unavailable && <div className="tc-warn">Needs <code>{spec.binary}</code> — <span>{spec.install_hint}</span></div>}
          <div className="tc-actions">
            {busy
              ? <button className="tc-stop" onClick={() => runId && stopTool(runId)}>Stop</button>
              : <button className="tc-run" disabled={unavailable || missingRequired.length > 0} title={missingRequired.length ? `Set: ${missingRequired.join(", ")}` : ""} onClick={fire}>Run</button>}
            {missingRequired.length > 0 && !busy && <span className="tc-miss">needs {missingRequired.join(", ")}</span>}
          </div>
          {run && (
            <div className="tc-output">
              {run.log.map((ev, i) => {
                if (ev.type === "log") return <div key={i} className={`tc-line k-${ev.kind}`}>{ev.text}</div>;
                if (ev.type === "status_label") return <div key={i} className="tc-line k-status">{ev.text}</div>;
                if (ev.type === "tool_start") return <div key={i} className="tc-line k-status">▸ {ev.tool}</div>;
                return null;
              })}
              {run.done && <ToolResultView result={run.result} />}
              {busy && <div className="tc-line k-status">running…</div>}
              {run.done && run.result != null && (
                <button className="tc-invest" onClick={() => onInvestigate(spec.name, target, run.result)}>
                  <img src={logo} alt="" width="14" height="14" style={{ borderRadius: "3px" }} />
                  Ask Beast
                </button>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// A dedicated Findings browser: pick a program (whole engagement) or a single
// target on the left, read its verified findings on the right. Separate from
// the live chat — fetches over REST so it never disturbs the active session.
function FindingsView({ programs, targets, activeTarget, onOpenChat, onViewReport, onClose }: {
  programs: ProgramMeta[]; targets: string[]; activeTarget: string;
  onOpenChat: (target: string) => void;
  onViewReport: (f: Finding, target: string) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  // Group targets into programs the SAME way the sidebar does: a program owns
  // its registered targets plus any loose subdomain of the same site, and
  // empty programs (incl. stale/duplicate test ones) are hidden.
  const progOf = new Map<string, string>();
  for (const p of programs) for (const t of p.targets) if (targets.includes(t)) progOf.set(apexDomain(t), p.name);
  const inProgram = new Set(programs.flatMap((p) => p.targets.filter((t) => targets.includes(t))));
  const attached = new Map<string, string[]>();
  const loose: string[] = [];
  for (const t of targets) {
    if (inProgram.has(t)) continue;
    const pn = progOf.get(apexDomain(t));
    if (pn) { const a = attached.get(pn) || []; a.push(t); attached.set(pn, a); }
    else loose.push(t);
  }
  const progGroups = programs
    .map((p) => ({ p, mine: [...new Set([...p.targets.filter((t) => targets.includes(t)), ...(attached.get(p.name) || [])])].sort((a, b) => a.length - b.length || a.localeCompare(b)) }))
    .filter((g) => g.mine.length > 0);
  const [sel, setSel] = useState<{ kind: "target" | "program"; name: string }>(
    () => activeTarget ? { kind: "target", name: activeTarget } : programs[0] ? { kind: "program", name: programs[0].name } : targets[0] ? { kind: "target", name: targets[0] } : { kind: "target", name: "" }
  );
  const [findings, setFindings] = useState<Finding[]>([]);
  const [loading, setLoading] = useState(false);
  // For a whole-program view, aggregate over the SAME targets the nav groups
  // under it (registered + apex-attached loose subs) — the backend's program
  // membership can miss loose subdomains the UI shows under the program.
  const progTargets = (name: string) => progGroups.find((g) => g.p.name === name)?.mine || [];
  useEffect(() => {
    if (!sel.name) { setFindings([]); return; }
    setLoading(true);
    const list = sel.kind === "program" ? progTargets(sel.name) : [sel.name];
    Promise.all(list.map((t) =>
      fetch(`${API}/api/findings?target=${encodeURIComponent(t)}`).then((r) => r.json())
        .then((d) => (d.findings || []).map((f: Finding) => ({ ...f, target: t }))).catch(() => [])
    )).then((lists) => setFindings(lists.flat())).catch(() => setFindings([])).finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel.kind, sel.name]);

  const sorted = [...findings].sort((a, b) => (SEV_ORDER[b.severity] || 0) - (SEV_ORDER[a.severity] || 0));
  const selLabel = sel.kind === "program" ? (programs.find((p) => p.name === sel.name)?.display_name || sel.name) : sel.name;

  return (
    <div className="page-view findings-view">
      <div className="fullpage-head">
        <span>Findings <span className="cors-sub">verified issues per target &amp; program</span></span>
        <button className="fullpage-close" title="Close (Esc)" onClick={onClose}>✕</button>
      </div>
      <div className="fullpage-main">
        <nav className="fullpage-nav fv-nav">
          {progGroups.map(({ p, mine }) => (
            <div key={p.name} className="fv-prog">
              <button className={`fullpage-nav-item fv-prog-name ${sel.kind === "program" && sel.name === p.name ? "active" : ""}`} onClick={() => setSel({ kind: "program", name: p.name })}>
                {p.display_name} <span className="fv-count">whole program</span>
              </button>
              {mine.map((t) => (
                <button key={t} className={`fullpage-nav-item fv-target ${sel.kind === "target" && sel.name === t ? "active" : ""}`} onClick={() => setSel({ kind: "target", name: t })}>{t}</button>
              ))}
            </div>
          ))}
          {loose.length > 0 && <div className="fv-nav-sub">Targets</div>}
          {loose.map((t) => (
            <button key={t} className={`fullpage-nav-item fv-target ${sel.kind === "target" && sel.name === t ? "active" : ""}`} onClick={() => setSel({ kind: "target", name: t })}>{t}</button>
          ))}
          {programs.length === 0 && targets.length === 0 && <div className="fv-nav-sub">No targets yet</div>}
        </nav>
        <div className="fullpage-content">
          <div className="fullpage-scroll fv-scroll">
            <div className="fv-head">
              <h2>{selLabel || "No target selected"}</h2>
              {sel.kind === "target" && sel.name && (
                <button className="fv-open-chat" onClick={() => onOpenChat(sel.name)}>Open chat →</button>
              )}
            </div>
            {loading && <div className="empty">loading…</div>}
            {!loading && sorted.length === 0 && <div className="fv-empty">No verified findings for {selLabel || "this selection"} yet.</div>}
            {!loading && sorted.map((f) => (
              <div key={`${f.target || sel.name}:${f.id}`} className="fv-card">
                <div className="fv-card-head">
                  <span className={`sev sev-${f.severity}`}>{f.severity}</span>
                  <span className="fv-card-title">{f.title || f.kind || "finding"}</span>
                  {sel.kind === "program" && f.target && <span className="fv-card-target">{f.target}</span>}
                </div>
                {f.endpoint && <div className="fv-card-ep">{f.endpoint}</div>}
                {f.affected_hosts && f.affected_hosts.length > 0 && <div className="fv-card-hosts">{f.affected_hosts.join(", ")}</div>}
                {f.note && <div className="fv-card-note">{f.note}</div>}
                {f.report && (
                  <button className="fv-card-report" onClick={() => onViewReport(f, f.target || sel.name)}>View report</button>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

interface RepeaterResp {
  code: number; reason: string; headers: Record<string, string>;
  body: string; truncated: boolean; size: number; ms: number;
}
function RepeaterTool({ initialUrl }: { initialUrl: string }) {
  const [method, setMethod] = useState("GET");
  const [url, setUrl] = useState(initialUrl);
  const [headersText, setHeadersText] = useState("");
  const [bodyText, setBodyText] = useState("");
  const [insecure, setInsecure] = useState(true);
  const [busy, setBusy] = useState(false);
  const [resp, setResp] = useState<RepeaterResp | null>(null);
  const [err, setErr] = useState("");

  const parseHeaders = (text: string): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const line of text.split("\n")) {
      const i = line.indexOf(":");
      if (i <= 0) continue;
      const k = line.slice(0, i).trim();
      const v = line.slice(i + 1).trim();
      if (k) out[k] = v;
    }
    return out;
  };

  const send = async () => {
    setBusy(true); setErr(""); setResp(null);
    try {
      const r = await fetch(`${API}/api/http-send`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ method, url: url.trim(), headers: parseHeaders(headersText), body: bodyText, insecure }),
      });
      const d = await r.json();
      if (d.status === "success") setResp(d.response); else setErr(d.error || "request failed");
    } catch (e: any) { setErr(String(e?.message || e)); }
    finally { setBusy(false); }
  };

  return (
    <div className="cors-tool">
      <div className="cors-intro">
        <h2>HTTP Repeater</h2>
        <p>Send a raw request and read the real response — arbitrary method, headers (even <code>Host</code>), and body, with redirects <b>not</b> followed so you see the true status. Server-side, like Burp’s Repeater.</p>
      </div>
      <div className="cors-bar">
        <select className="cors-method" value={method} onChange={(e) => setMethod(e.target.value)}>
          {["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"].map((m) => <option key={m}>{m}</option>)}
        </select>
        <input className="cors-url" placeholder="https://target.tld/api/endpoint" value={url} autoFocus
          onChange={(e) => setUrl(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) send(); }} />
        <button className="cors-send" disabled={busy || !url.trim()} onClick={send}>{busy ? "Sending…" : "Send"}</button>
      </div>
      <div className="cors-opts">
        <label className="cors-opt chk"><input type="checkbox" checked={insecure} onChange={(e) => setInsecure(e.target.checked)} /> ignore TLS cert errors</label>
        <span className="rep-hint">Ctrl/⌘+Enter sends</span>
      </div>
      {err && <div className="cors-err">{err}</div>}
      <div className="rep-cols">
        <div className="rep-col">
          <div className="cors-pane-head">Request</div>
          <div className="rep-field">
            <label>Headers <span className="rep-sub">one per line — <code>Name: value</code></span></label>
            <textarea className="rep-area" rows={7} placeholder={"User-Agent: Beast\nAuthorization: Bearer …\nX-Custom: 1"} value={headersText} onChange={(e) => setHeadersText(e.target.value)} />
          </div>
          <div className="rep-field">
            <label>Body <span className="rep-sub">POST / PUT / PATCH</span></label>
            <textarea className="rep-area" rows={6} placeholder={'{"example":"payload"}'} value={bodyText} onChange={(e) => setBodyText(e.target.value)} />
          </div>
        </div>
        <div className="rep-col">
          <div className="cors-pane-head">
            Response
            {resp && <span className={`cors-status s${Math.floor(resp.code / 100)}`}>{resp.code} {resp.reason}</span>}
            {resp && <span className="rep-meta">{resp.ms} ms · {resp.size.toLocaleString()} B</span>}
          </div>
          {resp ? (
            <>
              <div className="rep-resp-headers">
                {Object.entries(resp.headers).map(([k, v]) => (
                  <div className="cors-hline" key={k}><span className="cors-hname">{k}</span><span className="cors-hval">{v}</span></div>
                ))}
              </div>
              <pre className="rep-resp-body">{resp.body || "(empty body)"}{resp.truncated ? "\n\n… response truncated at 200 KB" : ""}</pre>
            </>
          ) : <div className="cors-empty">Send a request to see the response headers and body.</div>}
        </div>
      </div>
    </div>
  );
}

// ── Security-headers grader ───────────────────────────────────────────────
type HdrGrade = { name: string; level: "good" | "warn" | "bad" | "info"; value: string | null; note: string };
function gradeSecurityHeaders(h: Record<string, string>, isHttps: boolean): HdrGrade[] {
  const g = (k: string) => { // case-insensitive lookup
    const hit = Object.keys(h).find((x) => x.toLowerCase() === k);
    return hit ? h[hit] : null;
  };
  const out: HdrGrade[] = [];
  const hsts = g("strict-transport-security");
  out.push(hsts
    ? { name: "Strict-Transport-Security", level: /max-age=\s*0(\b|;|$)/.test(hsts) ? "bad" : "good", value: hsts, note: /max-age=\s*0/.test(hsts) ? "max-age=0 disables HSTS." : "HSTS forces HTTPS on return visits." }
    : { name: "Strict-Transport-Security", level: isHttps ? "bad" : "info", value: null, note: isHttps ? "Missing — downgrade/SSL-strip attacks are possible." : "Only meaningful over HTTPS." });
  const csp = g("content-security-policy");
  out.push(csp
    ? { name: "Content-Security-Policy", level: /unsafe-inline|unsafe-eval/.test(csp) ? "warn" : "good", value: csp, note: /unsafe-inline|unsafe-eval/.test(csp) ? "Present but allows unsafe-inline/eval — weakens XSS protection." : "Restricts resource loading — strong XSS mitigation." }
    : { name: "Content-Security-Policy", level: "bad", value: null, note: "Missing — no policy-level XSS/injection mitigation." });
  const xfo = g("x-frame-options");
  const frameAnc = csp && /frame-ancestors/i.test(csp);
  out.push((xfo || frameAnc)
    ? { name: "X-Frame-Options", level: "good", value: xfo || "(CSP frame-ancestors)", note: "Clickjacking is blocked." }
    : { name: "X-Frame-Options", level: "warn", value: null, note: "Missing — page may be framable (clickjacking)." });
  const xcto = g("x-content-type-options");
  out.push((xcto || "").toLowerCase().includes("nosniff")
    ? { name: "X-Content-Type-Options", level: "good", value: xcto, note: "MIME-sniffing disabled." }
    : { name: "X-Content-Type-Options", level: "warn", value: xcto, note: "Set to 'nosniff' to stop MIME-type sniffing." });
  const ref = g("referrer-policy");
  out.push(ref
    ? { name: "Referrer-Policy", level: "good", value: ref, note: "Controls referrer leakage." }
    : { name: "Referrer-Policy", level: "info", value: null, note: "Missing — full URLs may leak to third parties." });
  const pp = g("permissions-policy") || g("feature-policy");
  out.push(pp
    ? { name: "Permissions-Policy", level: "good", value: pp, note: "Restricts powerful browser features." }
    : { name: "Permissions-Policy", level: "info", value: null, note: "Missing — camera/mic/geo etc. aren't restricted." });
  const cookie = g("set-cookie");
  if (cookie) {
    const flags: string[] = [];
    if (!/;\s*secure/i.test(cookie)) flags.push("Secure");
    if (!/;\s*httponly/i.test(cookie)) flags.push("HttpOnly");
    if (!/;\s*samesite/i.test(cookie)) flags.push("SameSite");
    out.push(flags.length
      ? { name: "Set-Cookie flags", level: "warn", value: cookie.split(";")[0] + " …", note: `Cookie missing: ${flags.join(", ")}.` }
      : { name: "Set-Cookie flags", level: "good", value: cookie.split(";")[0] + " …", note: "Secure, HttpOnly and SameSite all set." });
  }
  const server = g("server"), xpb = g("x-powered-by");
  if (server || xpb) out.push({ name: "Version disclosure", level: "info", value: [server, xpb].filter(Boolean).join(" · "), note: "Server/framework version is advertised — minor info leak." });
  return out;
}
function SecHeadersTool({ initialUrl }: { initialUrl: string }) {
  const [url, setUrl] = useState(initialUrl);
  const [busy, setBusy] = useState(false);
  const [grades, setGrades] = useState<HdrGrade[] | null>(null);
  const [err, setErr] = useState("");

  const run = async () => {
    setBusy(true); setErr(""); setGrades(null);
    try {
      const r = await fetch(`${API}/api/http-send`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ method: "GET", url: url.trim(), insecure: true }),
      });
      const d = await r.json();
      if (d.status === "success") setGrades(gradeSecurityHeaders(d.response.headers || {}, url.trim().startsWith("https://")));
      else setErr(d.error || "request failed");
    } catch (e: any) { setErr(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  const counts = grades ? grades.reduce((a, g) => { a[g.level] = (a[g.level] || 0) + 1; return a; }, {} as Record<string, number>) : null;

  return (
    <div className="cors-tool">
      <div className="cors-intro">
        <h2>Security Headers</h2>
        <p>Fetch a URL and grade its response hardening — HSTS, CSP, framing, MIME-sniffing, referrer, permissions and cookie flags — so you can spot a missing protection at a glance.</p>
      </div>
      <div className="cors-bar">
        <input className="cors-url" placeholder="https://target.tld/" value={url} autoFocus
          onChange={(e) => setUrl(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") run(); }} style={{ borderRadius: "9px 0 0 9px" }} />
        <button className="cors-send" disabled={busy || !url.trim()} onClick={run}>{busy ? "Checking…" : "Check"}</button>
      </div>
      {err && <div className="cors-err">{err}</div>}
      {counts && (
        <div className="sh-summary">
          <span className="sh-pill good">{counts.good || 0} good</span>
          <span className="sh-pill warn">{counts.warn || 0} warn</span>
          <span className="sh-pill bad">{counts.bad || 0} missing/bad</span>
          <span className="sh-pill info">{counts.info || 0} info</span>
        </div>
      )}
      {grades && grades.map((g) => (
        <div key={g.name} className={`sh-row lvl-${g.level}`}>
          <span className={`sh-dot lvl-${g.level}`} />
          <div className="sh-body">
            <div className="sh-name">{g.name} {g.value == null && <span className="sh-absent">— missing —</span>}</div>
            {g.value != null && <div className="sh-val">{g.value}</div>}
            <div className="sh-note">{g.note}</div>
          </div>
        </div>
      ))}
      {!grades && !err && <div className="cors-empty">Enter a URL and Check to grade its security headers.</div>}
    </div>
  );
}

// ── JWT inspector ─────────────────────────────────────────────────────────
function b64urlDecode(s: string): string {
  let t = s.replace(/-/g, "+").replace(/_/g, "/");
  t += "=".repeat((4 - (t.length % 4)) % 4);
  return decodeURIComponent(atob(t).split("").map((c) => "%" + ("00" + c.charCodeAt(0).toString(16)).slice(-2)).join(""));
}
function JwtTool({ initialToken }: { initialToken?: string }) {
  const [token, setToken] = useState(initialToken || "");
  const parsed = useMemo(() => {
    const t = token.trim();
    if (!t) return null;
    const parts = t.split(".");
    if (parts.length < 2) return { error: "Not a JWT — expected header.payload.signature." };
    try {
      const header = JSON.parse(b64urlDecode(parts[0]));
      const payload = JSON.parse(b64urlDecode(parts[1]));
      const flags: { level: "bad" | "warn" | "info"; msg: string }[] = [];
      const alg = String(header.alg || "");
      if (/^none$/i.test(alg)) flags.push({ level: "bad", msg: "alg: none — if the server honors this, the signature is skipped entirely (auth bypass)." });
      if (/^HS/i.test(alg)) flags.push({ level: "info", msg: `${alg} is symmetric (HMAC) — test for a weak/guessable secret and for alg-confusion (RS→HS).` });
      if (payload.exp == null) flags.push({ level: "warn", msg: "No exp claim — the token never expires." });
      else if (Number(payload.exp) * 1000 < Date.now()) flags.push({ level: "info", msg: "Token is expired (exp in the past)." });
      if (!parts[2]) flags.push({ level: "warn", msg: "No signature segment present." });
      return { header, payload, flags, sig: parts[2] || "" };
    } catch (e: any) {
      return { error: "Couldn't decode — the header/payload isn't valid base64url JSON." };
    }
  }, [token]);

  const ts = (v: any) => (typeof v === "number" ? `${v}  (${new Date(v * 1000).toISOString()})` : String(v));

  return (
    <div className="cors-tool">
      <div className="cors-intro">
        <h2>JWT Inspector</h2>
        <p>Paste a JSON Web Token to decode its header and claims locally (nothing leaves the app) and flag common weaknesses — <code>alg:none</code>, no expiry, symmetric signing.</p>
      </div>
      <textarea className="rep-area jwt-input" rows={4} placeholder="eyJhbGciOi… . eyJzdWIiOi… . signature" value={token} onChange={(e) => setToken(e.target.value)} />
      {parsed && "error" in parsed && parsed.error && <div className="cors-err">{parsed.error}</div>}
      {parsed && !("error" in parsed) && (
        <>
          {parsed.flags.length > 0 && (
            <div className="jwt-flags">
              {parsed.flags.map((f, i) => (
                <div key={i} className={`sh-row lvl-${f.level}`}><span className={`sh-dot lvl-${f.level}`} /><div className="sh-body"><div className="sh-note">{f.msg}</div></div></div>
              ))}
            </div>
          )}
          <div className="rep-cols">
            <div className="rep-col">
              <div className="cors-pane-head">Header</div>
              <pre className="rep-resp-body jwt-json">{JSON.stringify(parsed.header, null, 2)}</pre>
            </div>
            <div className="rep-col">
              <div className="cors-pane-head">Payload (claims)</div>
              <div className="jwt-claims">
                {Object.entries(parsed.payload).map(([k, v]) => (
                  <div className="cors-hline" key={k}>
                    <span className="cors-hname">{k}</span>
                    <span className="cors-hval">{["exp", "iat", "nbf"].includes(k) ? ts(v) : (typeof v === "object" ? JSON.stringify(v) : String(v))}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      )}
      {!token.trim() && <div className="cors-empty">Paste a token above to decode it.</div>}
    </div>
  );
}

function ReportModal({ title, target, file, api, onClose }: { title: string; target: string; file: string; api: string; onClose: () => void }) {
  const url = `${api}/api/report?target=${encodeURIComponent(target)}&file=${encodeURIComponent(file)}`;
  const isMd = file.toLowerCase().endsWith(".md");
  const [md, setMd] = useState<string | null>(null);

  useEffect(() => {
    if (!isMd) return;
    let live = true;
    fetch(url).then((r) => r.text()).then((t) => { if (live) setMd(t); }).catch(() => { if (live) setMd("*Failed to load report.*"); });
    return () => { live = false; };
  }, [url, isMd]);

  // Render the Markdown, rewriting relative image paths to the asset endpoint
  // so `![](shot.png)` in a report resolves from the target's own storage.
  const html = useMemo(() => {
    if (md == null) return "";
    let out = marked.parse(md) as string;
    out = out.replace(
      /(<img[^>]+src=")(?!https?:|data:|\/)([^"]+)(")/g,
      (_m, a, p, b) => `${a}${api}/api/report-asset?target=${encodeURIComponent(target)}&file=${encodeURIComponent(p)}${b}`
    );
    return out;
  }, [md, api, target]);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal report-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><span>{title}</span><button onClick={onClose}>✕</button></div>
        {isMd ? (
          <div className="report-frame report-md" dangerouslySetInnerHTML={{ __html: html }} />
        ) : (
          <iframe className="report-frame" src={url} title={title} />
        )}
      </div>
    </div>
  );
}

interface ToolKey {
  tool: string;
  set: boolean;
  masked: string | null;
  source: string | null;
  hint: string;
}

const SETTINGS_TABS = ["models", "llm-keys", "tool-keys", "mcp", "profile", "behavior", "doctor", "data"] as const;
type SettingsTab = (typeof SETTINGS_TABS)[number];
const SETTINGS_TAB_LABELS: Record<SettingsTab, string> = {
  "models": "Models",
  "llm-keys": "LLM API Keys",
  "tool-keys": "Recon Tool Keys",
  "mcp": "Integrations",
  "profile": "Handle & Headers",
  "behavior": "Behavior",
  "doctor": "Setup",
  "data": "Data",
};

interface DoctorData {
  python: string;
  tools: { installed_count: number; total: number; missing: string[]; install_cmd: string; by_tool: Record<string, { available: boolean; type: string; install: string }>; error?: string };
  providers: Record<string, boolean>;
  orchestrator: { provider: string; model: string };
  synthesizer: { provider: string; model: string };
  ollama: boolean;
  models_count: number;
}

function SettingsModal({ onClose, initialTab, initialKeyProvider }: { onClose: () => void; initialTab?: string | null; initialKeyProvider?: string | null }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  const [cfg, setCfg] = useState<Config | null>(null);
  const [tab, setTab] = useState<SettingsTab>((initialTab as SettingsTab) || "models");
  const [keyProvider, setKeyProvider] = useState<string>(initialKeyProvider || "nvidia");
  const [keyValue, setKeyValue] = useState("");
  const [saved, setSaved] = useState("");

  const [toolKeys, setToolKeys] = useState<ToolKey[]>([]);
  const [newTool, setNewTool] = useState("");
  const [newToolValue, setNewToolValue] = useState("");

  const [headers, setHeaders] = useState<Record<string, string>>({});
  const [newHeaderName, setNewHeaderName] = useState("");
  const [newHeaderValue, setNewHeaderValue] = useState("");

  const [doctor, setDoctor] = useState<DoctorData | null>(null);
  const [doctorLoading, setDoctorLoading] = useState(false);
  const refreshDoctor = () => {
    setDoctorLoading(true);
    fetch(`${API}/api/doctor`).then((r) => r.json()).then(setDoctor).catch(() => setDoctor(null)).finally(() => setDoctorLoading(false));
  };
  useEffect(() => { if (tab === "doctor" && !doctor) refreshDoctor(); }, [tab]); // lazy-load on first open

  const [beastInfo, setBeastInfo] = useState<{ path: string; size_mb: number; targets: number; sessions: number } | null>(null);
  const [importing, setImporting] = useState(false);
  const refreshInfo = () => fetch(`${API}/api/beast-info`).then((r) => r.json()).then(setBeastInfo).catch(() => {});
  useEffect(() => { if (tab === "data" && !beastInfo) refreshInfo(); }, [tab]);

  // ── MCP integrations (Burp / Caido / HexBrain) ──────────────────────────
  const [mcpServers, setMcpServers] = useState<Record<string, any>>({});
  const [mcpBusy, setMcpBusy] = useState("");            // which server is mid-action
  const [mcpResult, setMcpResult] = useState<Record<string, { ok: boolean; msg: string }>>({});
  const [hexbrainKey, setHexbrainKey] = useState("");
  const [burpUrl, setBurpUrl] = useState("http://127.0.0.1:9876");
  const [caidoUrl, setCaidoUrl] = useState("http://localhost:8080");
  const refreshMcp = () => fetch(`${API}/api/mcp`).then((r) => r.json()).then((d) => setMcpServers(d.servers || {})).catch(() => {});
  useEffect(() => { if (tab === "mcp" && Object.keys(mcpServers).length === 0) refreshMcp(); }, [tab]);
  const mcpAction = async (server: string, args: string[]) => {
    setMcpBusy(server);
    try {
      const r = await fetch(`${API}/api/mcp/action`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ args }) });
      const d = await r.json();
      const sub = d[server] || {};
      const ok = d.status === "success" && (sub.ok !== false);
      const msg = sub.ok === false ? (sub.error || "connection failed")
        : (sub.ok ? `connected — ${(sub.tools || []).length} tool(s)` : (d.error || (d.status === "success" ? "done" : "failed")));
      setMcpResult((m) => ({ ...m, [server]: { ok, msg } }));
    } catch {
      setMcpResult((m) => ({ ...m, [server]: { ok: false, msg: "request failed" } }));
    } finally {
      setMcpBusy("");
      refreshMcp();
    }
  };
  const testAllMcp = async () => {
    setMcpBusy("test");
    try {
      const r = await fetch(`${API}/api/mcp/action`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ args: ["test"] }) });
      const d = await r.json();
      const next: Record<string, { ok: boolean; msg: string }> = {};
      for (const s of ["hexbrain", "burp", "caido"]) {
        if (d[s]) next[s] = { ok: !!d[s].ok, msg: d[s].ok ? `connected — ${(d[s].tools || []).length} tool(s)` : (d[s].error || "not reachable") };
      }
      setMcpResult((m) => ({ ...m, ...next }));
    } catch { /* ignore */ } finally {
      setMcpBusy("");
    }
  };

  const doExport = () => {
    // backend sends Content-Disposition: attachment — an anchor click downloads it.
    const a = document.createElement("a");
    a.href = `${API}/api/export`;
    a.download = "";
    document.body.appendChild(a); a.click(); a.remove();
    flash("exporting…");
  };
  const doImport = async (file: File) => {
    setImporting(true);
    try {
      const buf = await file.arrayBuffer();
      const r = await fetch(`${API}/api/import`, { method: "POST", body: buf });
      const d = await r.json();
      flash(d.status === "success" ? `restored ${d.files} files ✓` : `import failed: ${d.error || "?"}`);
      refreshInfo();
    } catch (e) {
      flash("import failed");
    } finally {
      setImporting(false);
    }
  };

  useEffect(() => {
    fetch(`${API}/api/config`).then((r) => r.json()).then(setCfg).catch(() => setCfg(null));
    refreshToolKeys();
    refreshHeaders();
  }, []);

  const refreshToolKeys = () => fetch(`${API}/api/tool-keys`).then((r) => r.json()).then((d) => setToolKeys(d.tools || [])).catch(() => {});
  const refreshHeaders = () => fetch(`${API}/api/headers`).then((r) => r.json()).then((d) => setHeaders(d.headers || {})).catch(() => {});

  const patch = (p: Partial<Config>) => setCfg((c) => (c ? { ...c, ...p } : c));
  const flash = (msg: string) => { setSaved(msg); setTimeout(() => setSaved(""), 1500); };

  const saveConfig = async () => {
    if (!cfg) return;
    const r = await fetch(`${API}/api/config`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cfg),
    });
    setCfg(await r.json()); flash("saved ✓");
  };

  const saveKey = async () => {
    if (!keyValue.trim()) return;
    await fetch(`${API}/api/apikey`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider: keyProvider, key: keyValue }),
    });
    setKeyValue(""); flash(`${keyProvider} key saved ✓`);
    const r = await fetch(`${API}/api/config`); setCfg(await r.json());
  };

  // eye toggle — fetch the full key on demand, re-hide on second click
  const [revealed, setRevealed] = useState<Record<string, string>>({});
  const toggleReveal = async (provider: string) => {
    if (revealed[provider] !== undefined) { setRevealed((m) => { const n = { ...m }; delete n[provider]; return n; }); return; }
    try {
      const d = await fetch(`${API}/api/apikey/reveal?provider=${encodeURIComponent(provider)}`).then((r) => r.json());
      setRevealed((m) => ({ ...m, [provider]: d.key || "" }));
    } catch { /* ignore */ }
  };
  const clearKey = async (provider: string) => {
    await fetch(`${API}/api/apikey/delete`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider }) });
    setRevealed((m) => { const n = { ...m }; delete n[provider]; return n; });
    flash(`${provider} key cleared`);
    const r = await fetch(`${API}/api/config`); setCfg(await r.json());
  };

  const saveToolKey = async (tool: string, value: string) => {
    if (!tool.trim() || !value.trim()) return;
    await fetch(`${API}/api/tool-keys`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tool, value }),
    });
    setNewTool(""); setNewToolValue(""); flash(`${tool} key saved ✓`);
    refreshToolKeys();
  };

  const clearToolKey = async (tool: string) => {
    await fetch(`${API}/api/tool-keys/delete`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tool }),
    });
    flash(`${tool} key cleared`);
    refreshToolKeys();
  };

  const saveHeader = async () => {
    if (!newHeaderName.trim()) return;
    await fetch(`${API}/api/headers`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: newHeaderName, value: newHeaderValue }),
    });
    setNewHeaderName(""); setNewHeaderValue(""); flash("header saved ✓");
    refreshHeaders();
  };

  const deleteHeader = async (name: string) => {
    await fetch(`${API}/api/headers/delete`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }),
    });
    flash("header removed");
    refreshHeaders();
  };

  return (
    <div className="page-view settings-view">
      <div className="fullpage-head"><span>Settings</span><button className="fullpage-close" title="Close (Esc)" onClick={onClose}>✕</button></div>
      <div className="fullpage-main">
          <nav className="fullpage-nav">
            {SETTINGS_TABS.map((t) => (
              <button key={t} className={`fullpage-nav-item ${tab === t ? "active" : ""}`} onClick={() => setTab(t)}>
                {SETTINGS_TAB_LABELS[t]}
              </button>
            ))}
          </nav>
          <div className="fullpage-content">
            <div className="fullpage-scroll">
          {!cfg && <div className="empty">loading…</div>}
          {cfg && tab === "models" && (
            <>
              <Field label="Orchestrator provider">
                <ProviderSelect value={cfg.orchestrator_provider} configured={cfg.configured_providers} onChange={(v) => patch({ orchestrator_provider: v })} />
              </Field>
              <Field label="Orchestrator model">
                <input value={cfg.orchestrator_model} onChange={(e) => patch({ orchestrator_model: e.target.value })} />
              </Field>
              <Field label="Synthesizer provider">
                <ProviderSelect value={cfg.synthesizer_provider} configured={cfg.configured_providers} onChange={(v) => patch({ synthesizer_provider: v })} />
              </Field>
              <Field label="Synthesizer model">
                <input value={cfg.synthesizer_model} onChange={(e) => patch({ synthesizer_model: e.target.value })} />
              </Field>
            </>
          )}
          {cfg && tab === "llm-keys" && (
            <>
              <p className="settings-hint">Keys for the model providers powering the orchestrator/synthesizer. Stored in <code>~/.beast/config.json</code>.</p>
              {Object.keys(cfg.provider_keys || {}).length > 0 && (
                <div className="kv-list">
                  {Object.entries(cfg.provider_keys).map(([p, masked]) => (
                    <div className="kv-row" key={p}>
                      <span className="kv-key">{p}</span>
                      <span className={`kv-val masked ${revealed[p] !== undefined ? "shown" : ""}`}>{revealed[p] !== undefined ? (revealed[p] || "(empty)") : masked}</span>
                      <button className="kv-eye" title={revealed[p] !== undefined ? "Hide" : "Reveal full key"} onClick={() => toggleReveal(p)}>
                        {revealed[p] !== undefined ? <IcoEyeOff /> : <IcoEye />}
                      </button>
                      <button className="kv-del" title="Clear this key" onClick={() => clearKey(p)}>✕</button>
                    </div>
                  ))}
                </div>
              )}
              <div className="key-status">
                {PROVIDERS.filter((p) => p !== "ollama").map((p) => (
                  <span key={p} className={`chip ${cfg.configured_providers.includes(p) ? "on" : ""}`}>
                    {p}{cfg.configured_providers.includes(p) ? " ✓" : ""}
                  </span>
                ))}
              </div>
              <Field label="Provider">
                <select value={keyProvider} onChange={(e) => setKeyProvider(e.target.value)}>
                  {PROVIDERS.filter((p) => p !== "ollama").map((p) => <option key={p} value={p}>{p}</option>)}
                </select>
              </Field>
              <Field label="API key">
                <input type="password" value={keyValue} placeholder="paste key — stored in ~/.beast/config.json" onChange={(e) => setKeyValue(e.target.value)} />
              </Field>
              <button className="primary" onClick={saveKey}>{cfg.configured_providers.includes(keyProvider) ? "Update key" : "Save key"}</button>
            </>
          )}
          {tab === "tool-keys" && (
            <>
              <p className="settings-hint">Keys for external recon tools — separate from the LLM provider keys above. Saved once, reused on every future target.</p>
              <div className="kv-list">
                {toolKeys.map((tk) => (
                  <div key={tk.tool} className="kv-row">
                    <span className="kv-key">{tk.tool}</span>
                    {tk.set ? (
                      <>
                        <span className="kv-val masked">{tk.masked}{tk.source && tk.source !== "/apikey" ? ` (via ${tk.source})` : ""}</span>
                        <button className="kv-del" onClick={() => clearToolKey(tk.tool)}>clear</button>
                      </>
                    ) : (
                      <span className="kv-val unset" title={tk.hint}>unset{tk.hint ? ` — ${tk.hint}` : ""}</span>
                    )}
                  </div>
                ))}
                {toolKeys.length === 0 && <div className="empty">loading…</div>}
              </div>
              <div className="kv-add">
                <input placeholder="tool (e.g. wpscan)" value={newTool} onChange={(e) => setNewTool(e.target.value)} />
                <input type="password" placeholder="key" value={newToolValue} onChange={(e) => setNewToolValue(e.target.value)} />
                <button className="primary" onClick={() => saveToolKey(newTool, newToolValue)}>Add</button>
              </div>
            </>
          )}
          {tab === "mcp" && (
            <>
              <p className="settings-hint">Connect MCP tool servers with buttons — the same thing <code>/mcp</code> does in the terminal. Keys are stored once and never shown back.</p>
              <div className="mcp-list">
                {([
                  { id: "hexbrain", name: "HexBrain", sub: "disclosed-report corpus", input: hexbrainKey, setInput: setHexbrainKey, ph: "API key (free at hexbrainai.com/account)", pw: true, args: () => ["hexbrain", hexbrainKey.trim()] },
                  { id: "burp", name: "Burp Suite", sub: "Burp MCP server", input: burpUrl, setInput: setBurpUrl, ph: "http://127.0.0.1:9876", pw: false, args: () => ["burp", burpUrl.trim()] },
                  { id: "caido", name: "Caido", sub: "caido-mcp-server / GraphQL", input: caidoUrl, setInput: setCaidoUrl, ph: "http://localhost:8080", pw: false, args: () => ["caido", caidoUrl.trim()] },
                ] as const).map((m) => (
                  <div key={m.id} className="mcp-card">
                    <div className="mcp-head">
                      <span className="mcp-name">{m.name} <span className="mcp-sub">{m.sub}</span></span>
                      <span className={`mcp-status ${mcpServers[m.id] ? "on" : ""}`}>{mcpServers[m.id] ? "configured" : "not set"}</span>
                    </div>
                    <div className="mcp-row">
                      <input type={m.pw ? "password" : "text"} placeholder={m.ph} value={m.input} onChange={(e) => m.setInput(e.target.value)} />
                      <button className="primary" disabled={mcpBusy === m.id || !m.input.trim()} onClick={() => mcpAction(m.id, m.args())}>{mcpBusy === m.id ? "…" : "Connect"}</button>
                      {mcpServers[m.id] && <button className="kv-del" onClick={() => mcpAction(m.id, [m.id, "remove"])}>remove</button>}
                    </div>
                    {mcpResult[m.id] && <div className={`mcp-result ${mcpResult[m.id].ok ? "ok" : "err"}`}>{mcpResult[m.id].msg}</div>}
                  </div>
                ))}
              </div>
              <button className="primary" disabled={!!mcpBusy} onClick={testAllMcp}>{mcpBusy === "test" ? "Testing…" : "Test all connections"}</button>
            </>
          )}
          {tab === "profile" && (
            <>
              {cfg && (
                <Field label="Researcher handle (X-Bugbounty header + sign-off)">
                  <input value={cfg.researcher_handle} onChange={(e) => patch({ researcher_handle: e.target.value })} />
                </Field>
              )}
              <p className="settings-hint">Custom HTTP headers sent with every outgoing request (e.g. program-required auth tokens).</p>
              <div className="kv-list">
                {Object.entries(headers).map(([name, value]) => (
                  <div key={name} className="kv-row">
                    <span className="kv-key">{name}</span>
                    <span className="kv-val">{value}</span>
                    <button className="kv-del" onClick={() => deleteHeader(name)}>remove</button>
                  </div>
                ))}
                {Object.keys(headers).length === 0 && <div className="empty">no custom headers set</div>}
              </div>
              <div className="kv-add">
                <input placeholder="Header-Name" value={newHeaderName} onChange={(e) => setNewHeaderName(e.target.value)} />
                <input placeholder="value" value={newHeaderValue} onChange={(e) => setNewHeaderValue(e.target.value)} />
                <button className="primary" onClick={saveHeader}>Add</button>
              </div>
            </>
          )}
          {cfg && tab === "behavior" && (
            <>
              <Field label="Fuzz rate limit (req/s)"><input type="number" value={cfg.fuzz_rate_limit} onChange={(e) => patch({ fuzz_rate_limit: Number(e.target.value) })} /></Field>
              <Field label="Max agent iterations"><input type="number" value={cfg.max_agent_iterations} onChange={(e) => patch({ max_agent_iterations: Number(e.target.value) })} /></Field>
              <label className="check"><input type="checkbox" checked={cfg.auto_install_missing_tools} onChange={(e) => patch({ auto_install_missing_tools: e.target.checked })} /> Auto-install missing tools</label>
              <label className="check"><input type="checkbox" checked={cfg.show_recaps} onChange={(e) => patch({ show_recaps: e.target.checked })} /> Show recaps</label>
            </>
          )}

          {tab === "doctor" && (
            <>
              <p className="settings-hint">A quick health check of your setup — no terminal needed.</p>
              {doctorLoading && !doctor && <div className="empty">checking…</div>}
              {doctor && (
                <>
                  <div className="doctor-grid">
                    <div className="doctor-stat">
                      <span className="doctor-stat-label">Recon tools</span>
                      <span className={`doctor-stat-val ${doctor.tools.missing.length === 0 ? "ok" : "warn"}`}>
                        {doctor.tools.installed_count}/{doctor.tools.total}
                      </span>
                    </div>
                    <div className="doctor-stat">
                      <span className="doctor-stat-label">Local AI (Ollama)</span>
                      <span className={`doctor-stat-val ${doctor.ollama ? "ok" : "off"}`}>{doctor.ollama ? "reachable" : "off"}</span>
                    </div>
                    <div className="doctor-stat">
                      <span className="doctor-stat-label">Models available</span>
                      <span className="doctor-stat-val">{doctor.models_count}</span>
                    </div>
                    <div className="doctor-stat">
                      <span className="doctor-stat-label">Python</span>
                      <span className="doctor-stat-val">{doctor.python}</span>
                    </div>
                  </div>

                  <div className="doctor-section-title">AI providers</div>
                  <div className="key-status">
                    {Object.entries(doctor.providers).map(([p, on]) => (
                      <span key={p} className={`chip ${on ? "on" : ""}`}>{p}{on ? " ✓" : ""}</span>
                    ))}
                  </div>
                  <p className="settings-hint">
                    Orchestrator: <code>{doctor.orchestrator.provider} · {doctor.orchestrator.model || "—"}</code>
                  </p>

                  {doctor.tools.missing.length > 0 ? (
                    <>
                      <div className="doctor-section-title">Missing tools ({doctor.tools.missing.length})</div>
                      <div className="doctor-missing">
                        {doctor.tools.missing.map((t) => (
                          <span key={t} className="chip warn-chip">{t}</span>
                        ))}
                      </div>
                      {doctor.tools.install_cmd && (
                        <div className="doctor-install">
                          <code>{doctor.tools.install_cmd}</code>
                          <button className="copy-mini" onClick={(e) => {
                            const b = e.currentTarget;
                            navigator.clipboard?.writeText(doctor.tools.install_cmd).then(() => { b.textContent = "Copied"; setTimeout(() => (b.textContent = "Copy"), 1200); }).catch(() => {});
                          }}>Copy</button>
                        </div>
                      )}
                      <p className="settings-hint">Or enable <b>Auto-install missing tools</b> in Behavior to install them on demand.</p>
                    </>
                  ) : (
                    <p className="doctor-allgood">✓ All {doctor.tools.total} recon tools installed.</p>
                  )}
                </>
              )}
            </>
          )}

          {tab === "data" && (
            <>
              <p className="settings-hint">Back up or restore everything Beast knows — targets, chat sessions, findings, config and lessons. Great for moving to another machine or into the Docker volume.</p>
              {beastInfo && (
                <div className="doctor-grid">
                  <div className="doctor-stat"><span className="doctor-stat-label">Backup size</span><span className="doctor-stat-val">{beastInfo.size_mb} MB</span></div>
                  <div className="doctor-stat"><span className="doctor-stat-label">Targets</span><span className="doctor-stat-val">{beastInfo.targets}</span></div>
                  <div className="doctor-stat"><span className="doctor-stat-label">Chat sessions</span><span className="doctor-stat-val">{beastInfo.sessions}</span></div>
                  <div className="doctor-stat"><span className="doctor-stat-label">Location</span><span className="doctor-stat-val" style={{ fontSize: "12px" }}>{beastInfo.path}</span></div>
                </div>
              )}
              <div className="data-actions">
                <button className="primary" onClick={doExport}>⭳ Export backup</button>
                <label className={`ghost-btn file-btn ${importing ? "busy" : ""}`}>
                  {importing ? "Importing…" : "⭱ Import backup"}
                  <input type="file" accept=".zip,application/zip" style={{ display: "none" }} disabled={importing}
                    onChange={(e) => { const f = e.target.files?.[0]; if (f) doImport(f); e.currentTarget.value = ""; }} />
                </label>
              </div>
              <p className="settings-hint">Importing merges a backup over your current data (existing files are overwritten). Caches and logs aren't included in exports.</p>
            </>
          )}
            </div>
            <div className="fullpage-foot">
              <span className="saved">{saved}</span>
              {tab === "doctor" && (
                <button className="ghost-btn" onClick={refreshDoctor} disabled={doctorLoading}>{doctorLoading ? "Checking…" : "Re-check"}</button>
              )}
              {(tab === "models" || tab === "profile" || tab === "behavior") && (
                <button className="primary" onClick={saveConfig} disabled={!cfg}>Save</button>
              )}
            </div>
          </div>
        </div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="field"><span>{label}</span>{children}</label>;
}

function ProviderSelect({ value, configured, onChange }: { value: string; configured: string[]; onChange: (v: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      {PROVIDERS.map((p) => <option key={p} value={p}>{p}{p !== "ollama" && !configured.includes(p) ? " (no key)" : ""}</option>)}
    </select>
  );
}
