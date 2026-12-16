# Beast Community Edition — recon-only bug-bounty reconnaissance (TUI).
# Copyright (C) 2026 Sree Danush S
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or (at your
# option) any later version.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more
# details. You should have received a copy of the license along with this
# program. If not, see <https://www.gnu.org/licenses/>.
"""
The Community recon agent — a small, recon-only replacement for the Enterprise
agent.py monolith. It exposes the SAME surface the real Beast TUI drives
(`target`, `set_target()`, `handle_message()`, and a module-level `get_agent()`),
but the only tools it can ever call are the recon tools in dispatch.RECON_TOOLS,
and it reuses Beast's real multi-provider LLM layer (ai_utils.ask_neural_core)
for both tool-calling and the final summary.

Every tool call goes through the same unconditional safety sequence as Enterprise:
  dispatcher allow-list -> scope gate -> module rules -> circuit breaker ->
  rate limiter -> dedup. None of these may be bypassed or failed-open.
"""
import json
from typing import Any, Callable, Dict, List, Optional

from hellhound.core.ai_utils import ask_neural_core, load_config
from hellhound.core.dispatch import RECON_TOOLS, is_allowed
from hellhound.core.emit import PlainEmit
from hellhound.core.guard import AutopilotGuard
from hellhound.core.prompts import RECON_SYSTEM_PROMPT, build_tool_catalog
from hellhound.core.scope import check_module_against_rules, is_in_scope, normalize_host
from hellhound.core.tasks import (
    Target,
    create_or_load_target,
    extract_raw_host,
    save_target,
    set_scope,
)

_TARGET_ARG_KEYS = ("url", "target", "host", "hosts", "domain", "domains", "ip", "input", "seed")

# Passive subdomain/OSINT enumeration tools take a DOMAIN as a lookup *seed* and
# query third-party sources (CT logs, Wayback/OTX/urlscan/VT, passive APIs) or
# process locally — they send no traffic to that host's application. So when the
# in-scope entry is `*.apex`, these may seed on the bare `apex` even if the apex
# host itself is out of scope: it's how you enumerate the in-scope subdomains.
# Active tools (httpx, port_scan, katana, probe_urls, content_discovery, …) are
# NOT in this set and stay fully gated against the apex.
_PASSIVE_SEED_TOOLS = frozenset({
    "subfinder", "crtsh_subdomains", "permute_subdomains", "resolve_candidates",
    "subdomain_sweep", "wayback_urls", "waymore", "otx_urls", "urlscan_recon",
    "virustotal_lookup", "google_dork", "asn_expand", "company_intel",
    "cloudscout", "gf_patterns",
})


def _say(emit: Any, method: str, msg: str) -> None:
    fn = getattr(emit, method, None) or getattr(emit, "info", None)
    if callable(fn):
        try:
            fn(msg)
        except Exception:  # noqa: BLE001
            pass


def _extract_json_object(text: str) -> Optional[dict]:
    """First balanced top-level JSON object in text (the prompted-JSON fallback)."""
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except Exception:
                        break
        start = text.find("{", start + 1)
    return None


class Agent:
    """One target, recon-only."""

    def __init__(self, target: Target):
        self.target = target
        self.guard = AutopilotGuard(
            circuit_threshold=5, circuit_cooldown=60.0,
            recon_rps=4.0, test_rps=0.5, safe_methods_only=True,
        )
        self.history: List[Dict[str, str]] = []
        self._executed: Dict[str, bool] = {}

    # --------------------------------------------------------------- targets
    def set_target(self, target_name: str) -> Target:
        t = create_or_load_target(target_name)
        if not t.host:
            t.host = extract_raw_host(target_name) or target_name
        if not (t.scope_rules and t.scope_rules.in_scope):
            t = set_scope(t, "")  # auto: host + *.host in scope
        save_target(t)
        self.target = t
        self.history = []
        self._executed = {}
        return t

    # ---------------------------------------------------------------- safety
    def _candidates(self, args: Dict[str, Any]) -> List[str]:
        for k in _TARGET_ARG_KEYS:
            v = args.get(k)
            if not v:
                continue
            items = v if isinstance(v, (list, tuple)) else str(v).split(",")
            out = [str(it).strip() for it in items if str(it).strip()]
            if out:
                return out
            break
        return [self.target.host or self.target.name]

    def _check_scope(self, name: str, cand: str, rules) -> tuple:
        if rules and rules.in_scope:
            allowed, reason = is_in_scope(cand, rules)
            if not allowed and name in _PASSIVE_SEED_TOOLS:
                apexes = {e[2:] for e in rules.in_scope if e.startswith("*.")}
                ch, _ = normalize_host(cand)
                if ch in apexes:
                    return True, "passive enumeration seed for in-scope wildcard"
            return allowed, reason
        active = self.target.host or self.target.name
        ah, _ = normalize_host(active)
        ch, _ = normalize_host(cand)
        if ah and ch and ah != ch and not ch.endswith("." + ah):
            return False, f"'{ch}' is not the active target '{ah}'"
        return True, "in scope"

    def execute_tool(self, name: str, args: Any, emit: Any) -> Dict[str, Any]:
        if not is_allowed(name):
            return {"error": f"Tool '{name}' isn't part of this build yet — the open edition ships recon & attack-surface tools; this capability just hasn't been added here (contributions welcome — see CONTRIBUTING.md).",
                    "blocked": True}
        spec = RECON_TOOLS[name]
        if not isinstance(args, dict):
            try:
                args = json.loads(args) if isinstance(args, str) else {}
            except Exception:
                args = {}
        candidates = self._candidates(args)
        candidate = candidates[0]

        rules = self.target.scope_rules
        for cand in candidates:  # EVERY host in a multi-host call must be in scope
            allowed, reason = self._check_scope(name, cand, rules)
            if not allowed:
                _say(emit, "warn", f"out of scope: {reason}")
                return {"error": f"SCOPE_VIOLATION: {reason}", "target": cand, "blocked": True}

        allowed, reason = check_module_against_rules(name, rules)
        if not allowed:
            return {"error": f"RULE_VIOLATION: {reason}", "blocked": True}

        method = str(args.get("method", "GET")).upper()
        url = args.get("url") or (candidate if str(candidate).startswith(("http://", "https://"))
                                  else f"https://{candidate}")
        guard_result = self.guard.check_request(method, url)
        if guard_result.get("decision") in ("block", "require_approval"):
            return {"error": f"blocked: {guard_result.get('reason', 'guard')}", "blocked": True}

        sig = name + "|" + json.dumps(args, sort_keys=True, default=str)
        if sig in self._executed:
            return {"skipped": True, "note": "duplicate call skipped (identical args already ran)"}

        host = self.guard._extract_host(url)
        self.guard._limiter.wait(host, is_recon=True)
        try:
            result = spec.executor(args, self.target, emit)
            self.guard.record_success(host)
        except Exception as e:  # noqa: BLE001
            self.guard.record_failure(host)
            result = {"error": f"{name} failed: {e}"}
        self._executed[sig] = True
        try:
            save_target(self.target)
        except Exception:  # noqa: BLE001
            pass
        return result

    # ------------------------------------------------------------ llm layer
    def _build_native_tools(self) -> List[Dict[str, Any]]:
        out = []
        for name, spec in RECON_TOOLS.items():
            out.append({
                "type": "function",
                "function": {
                    "name": name,
                    "description": (spec.description or "")[:200],
                    "parameters": spec.parameters or {"type": "object", "properties": {}},
                },
            })
        return out

    def _system_prompt(self) -> str:
        catalog = build_tool_catalog(RECON_TOOLS)
        line = f"\nACTIVE TARGET: {self.target.host or self.target.name}"
        if self.target.scope_rules and self.target.scope_rules.in_scope:
            line += f"\nIN-SCOPE: {', '.join(self.target.scope_rules.in_scope)}"
        return RECON_SYSTEM_PROMPT.replace("{tool_catalog}", catalog) + line

    @staticmethod
    def _as_calls(resp) -> Optional[List[dict]]:
        if isinstance(resp, dict) and resp.get("tool"):
            return [resp]
        if isinstance(resp, list):
            calls = [c for c in resp if isinstance(c, dict) and c.get("tool")]
            return calls or None
        if isinstance(resp, str):
            obj = _extract_json_object(resp)
            if obj and obj.get("tool"):
                return [obj]
        return None

    def handle_message(self, user_text: str, session_context: Optional[Dict[str, Any]] = None,
                       emit: Any = None, on_token: Optional[Callable[[str], None]] = None,
                       cancel_check: Optional[Callable[[], bool]] = None,
                       max_iterations: Optional[int] = None,
                       on_approval: Optional[Callable[[Dict[str, Any]], str]] = None) -> str:
        emit = emit or PlainEmit()
        cfg = load_config()

        # Agentic path (opt-in): drive the LangGraph orchestration graph instead of the
        # in-process loop below. Same gated execute_tool, same provider layer and
        # streaming — only the orchestrator differs. Falls back to the classic loop if
        # the flag is off or langgraph isn't importable.
        if cfg.get("agentic_graph"):
            try:
                from hellhound.core.agentic.graph import ReconGraph
            except Exception:  # noqa: BLE001 — langgraph missing / import error
                ReconGraph = None  # type: ignore[assignment]
            if ReconGraph is not None:
                if getattr(self, "_graph", None) is None:
                    self._graph = ReconGraph(self)
                self._graph.max_iterations = max_iterations
                final = self._graph.run(
                    user_text, emit=emit, on_token=on_token, cancel_check=cancel_check,
                    on_approval=on_approval, history=self.history,
                )
                self.history = self._graph.last_convo
                self._last_turn_auto_continue = False
                if session_context is not None:
                    session_context["target"] = self.target.name
                return final
        max_iter = max_iterations or int(cfg.get("max_agent_iterations", 40) or 40)
        native = self._build_native_tools()
        system = self._system_prompt()
        convo = list(self.history[-12:])
        pending = user_text
        self._executed = {}
        final = ""

        for _ in range(max_iter):
            if cancel_check and cancel_check():
                break
            resp = ask_neural_core(
                prompt=pending, system_prompt=system, history=convo,
                tools=native, tool_choice="auto", role="orchestrator",
                on_token=on_token, cancel_check=cancel_check,
            )
            convo.append({"role": "user", "content": pending})
            calls = self._as_calls(resp)
            if calls:
                convo.append({"role": "assistant", "content": json.dumps(calls, default=str)})
                results = []
                for c in calls:
                    tool, targs = c.get("tool"), (c.get("args") or {})
                    if hasattr(emit, "tool_start"):
                        try:
                            emit.tool_start(tool, targs)
                        except Exception:  # noqa: BLE001
                            pass
                    results.append({tool: self.execute_tool(tool, targs, emit)})
                pending = "TOOL RESULTS:\n" + json.dumps(results, default=str)[:6000]
                continue
            final = resp.strip() if isinstance(resp, str) else ""
            convo.append({"role": "assistant", "content": final})
            break

        self.history = convo[-24:]
        if session_context is not None:
            session_context["target"] = self.target.name
        return final or "Reached the recon step limit for this request — ask me to continue for more."


# ---------------------------------------------------------- module surface
_AGENT: Optional[Agent] = None


def get_agent(target_name: Optional[str] = None) -> Agent:
    """Factory used by the TUI and commands. Keeps one active recon agent."""
    global _AGENT
    if _AGENT is None:
        _AGENT = Agent(create_or_load_target(target_name or "default"))
    elif target_name and target_name != _AGENT.target.name:
        _AGENT.set_target(target_name)
    return _AGENT


def handle_message(user_text: str, session_context: Optional[Dict[str, Any]] = None,
                   emit: Any = None, on_token: Optional[Callable[[str], None]] = None,
                   cancel_check: Optional[Callable[[], bool]] = None) -> str:
    agent = get_agent((session_context or {}).get("target"))
    return agent.handle_message(user_text, session_context=session_context, emit=emit,
                                on_token=on_token, cancel_check=cancel_check)
