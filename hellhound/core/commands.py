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
Slim slash-command layer for the Community TUI.

Exposes the two names the real TUI imports — COMMAND_REGISTRY (for the command
palette) and dispatch() (slash commands + plain-language routing to the agent).
The Enterprise command surface (programs, findings, reports, hunt/autopilot,
integrations) is intentionally not here — this edition is recon-only.
"""
import json
import os
import shlex
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from hellhound.core.ai_utils import load_config, save_config
from hellhound.core.emit import PlainEmit
from hellhound.core.tasks import create_or_load_target, extract_raw_host, save_target, set_scope


@dataclass
class Command:
    name: str
    aliases: List[str] = field(default_factory=list)
    description: str = ""
    usage: str = ""
    category: str = "general"
    handler: Optional[Callable[[List[str], Dict[str, Any], Any], Dict[str, Any]]] = None


COMMAND_REGISTRY: Dict[str, Command] = {}


def register_command(cmd: Command) -> None:
    COMMAND_REGISTRY[cmd.name] = cmd
    for a in cmd.aliases:
        COMMAND_REGISTRY[a] = cmd


def get_command(token: str) -> Optional[Command]:
    return COMMAND_REGISTRY.get(token.lstrip("/"))


# ------------------------------------------------------------------ helpers
_RECON_STATE_FIELDS = ("subdomains", "live_hosts", "technologies", "open_ports",
                       "ports", "endpoints", "urls", "js_endpoints", "certificates")


def _summarize_state(target) -> str:
    st = target.state or {}
    lines = [f"Target: {target.host or target.name}"]
    if target.scope_rules and target.scope_rules.in_scope:
        lines.append("In-scope: " + ", ".join(target.scope_rules.in_scope))
    any_data = False
    for k in _RECON_STATE_FIELDS:
        v = st.get(k)
        if not v:
            continue
        any_data = True
        if isinstance(v, (list, set)):
            v = list(v)
            lines.append(f"{k} ({len(v)}): " + ", ".join(map(str, v[:25])) + (" …" if len(v) > 25 else ""))
        else:
            lines.append(f"{k}: {v}")
    if not any_data:
        lines.append("(no recon data yet — ask me to run some recon)")
    return "\n".join(lines)


# ------------------------------------------------------------------ handlers
def _cmd_help(args, ctx, emit) -> Dict[str, Any]:
    seen, rows = set(), []
    for c in COMMAND_REGISTRY.values():
        if c.name in seen:
            continue
        seen.add(c.name)
        rows.append(f"  /{c.name:<9} {c.description}")
    return {"response": "Commands:\n" + "\n".join(sorted(rows)) +
            "\n\nAnything else is a natural-language recon request."}


def _cmd_target(args, ctx, emit) -> Dict[str, Any]:
    if not args:
        return {"response": "usage: /target <host-or-domain>"}
    host = args[0].strip().lstrip("*.")
    t = create_or_load_target(host)
    t.host = extract_raw_host(host) or host
    t = set_scope(t, "")
    save_target(t)
    ctx["target"] = t.name
    return {"response": f"active target: {t.host}  (scope: {', '.join(t.scope_rules.in_scope)})"}


def _cmd_scope(args, ctx, emit) -> Dict[str, Any]:
    name = ctx.get("target")
    if not name or name == "default":
        return {"response": "set a target first: /target example.com"}
    t = create_or_load_target(name)
    set_scope(t, " ".join(args))
    return {"response": f"scope: {', '.join(t.scope_rules.in_scope)}"}


def _cmd_show(args, ctx, emit) -> Dict[str, Any]:
    name = ctx.get("target")
    if not name or name == "default":
        return {"response": "set a target first: /target example.com"}
    return {"response": _summarize_state(create_or_load_target(name))}


def _cmd_export(args, ctx, emit) -> Dict[str, Any]:
    name = ctx.get("target")
    if not name or name == "default":
        return {"response": "set a target first: /target example.com"}
    t = create_or_load_target(name)
    fmt = (args[0] if args else "text").lower()
    path = args[1] if len(args) > 1 else None
    base = extract_raw_host(t.name) or t.name
    if fmt == "json":
        path = path or f"{base}.recon.json"
        data = {"target": t.host or t.name,
                "scope": t.scope_rules.in_scope if t.scope_rules else [],
                "state": t.state or {}}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)
    else:
        path = path or f"{base}.recon.txt"
        with open(path, "w", encoding="utf-8") as f:
            f.write(_summarize_state(t) + "\n")
    return {"response": f"wrote {fmt} → {os.path.abspath(path)}"}


def _cmd_model(args, ctx, emit) -> Dict[str, Any]:
    cfg = load_config()
    if not args:
        return {"response": f"provider: {cfg.get('ai_provider')}  model: {cfg.get('ai_model') or '(unset)'}\n"
                            "usage: /model <provider> <model>  (providers: ollama, nvidia, openai, anthropic, gemini, …)"}
    cfg["ai_provider"] = args[0]
    if len(args) > 1:
        cfg["ai_model"] = args[1]
    save_config(cfg)
    return {"response": f"provider: {cfg['ai_provider']}  model: {cfg.get('ai_model') or '(unset)'}"}


def _cmd_apikey(args, ctx, emit) -> Dict[str, Any]:
    if len(args) < 2:
        return {"response": "usage: /apikey <provider> <key>"}
    cfg = load_config()
    cfg.setdefault("api_keys", {})[args[0]] = args[1]
    save_config(cfg)
    return {"response": f"saved API key for {args[0]} (stored in ~/.beast-community/config.json)"}


for _c in [
    Command("help", ["h", "?"], "list commands", category="general", handler=_cmd_help),
    Command("target", ["t"], "set the active target (one host/domain)", "/target <host>", "recon", _cmd_target),
    Command("scope", [], "set scope rules (default: target + its subdomains)", "/scope <text>", "recon", _cmd_scope),
    Command("show", [], "show what recon has discovered so far", "/show", "recon", _cmd_show),
    Command("export", [], "write recon results to a file", "/export json|text [path]", "recon", _cmd_export),
    Command("model", [], "show or set the LLM provider/model", "/model <provider> <model>", "config", _cmd_model),
    Command("apikey", [], "store an LLM provider API key", "/apikey <provider> <key>", "config", _cmd_apikey),
]:
    register_command(_c)


# ------------------------------------------------------------------ dispatch
def dispatch(raw_input: str, session_context: Dict[str, Any], emit: Any = None,
             on_token: Optional[Callable[[str], None]] = None,
             cancel_check: Optional[Callable[[], bool]] = None) -> Optional[Dict[str, Any]]:
    """Route a slash command to its handler, or plain language to the agent."""
    if not raw_input or not raw_input.strip():
        return None
    emit = emit or PlainEmit()
    raw = raw_input.strip()
    if raw.startswith("/"):
        try:
            tokens = shlex.split(raw)
        except ValueError:
            tokens = raw.split()
        cmd = get_command(tokens[0])
        if cmd and cmd.handler:
            return cmd.handler(tokens[1:], session_context, emit)
        return {"response": f"unknown command '{tokens[0]}' — try /help"}
    # plain natural language → the recon agent
    from hellhound.core.agent import get_agent
    agent = get_agent(session_context.get("target"))
    text = agent.handle_message(raw, session_context=session_context, emit=emit,
                                on_token=on_token, cancel_check=cancel_check)
    return {"response": text}
