"""Beast recon as an MCP stdio server (`beast-mcp`).

Exposes the recon tools in dispatch.RECON_TOOLS to an MCP client (e.g. Claude), plus three
helpers — set_scope, get_scope, check_tools. The client's model does the LLM work; this
server only runs recon tools, and ONLY through the existing scope-gated surface:

  * every RECON tool call is routed through Agent.execute_tool (allow-list -> scope gate ->
    module rules -> guard -> dedup). Nothing here re-implements or bypasses that gate.
  * SCOPE IS FAIL-CLOSED: until set_scope succeeds, every RECON tool refuses. Only
    set_scope / get_scope / check_tools work without a scope. This is an extra layer in
    front of the agent's own gate, never a replacement for it.
  * auto-install is forced OFF, so the model can never trigger a binary install.
  * stdout carries MCP protocol only — all logging/emit goes to stderr.

This module is the one place that imports `mcp`; the TUI never imports it, so Beast's
console still runs whether or not the MCP SDK is installed.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import sys
import hashlib


# ── 1. State dir under the plugin, set BEFORE anything reads CONFIG_DIR ────────────────
def _init_home() -> None:
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    if data and not os.environ.get("BEAST_HOME"):
        os.environ["BEAST_HOME"] = os.path.join(data, "state")


_init_home()

# ── 2. stderr-only logging (stdout is the protocol channel — never print to it) ───────
logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                    format="beast-mcp %(levelname)s: %(message)s")
log = logging.getLogger("beast-mcp")

# ── 3. Force auto-install OFF before the tool modules bind load_config ────────────────
import hellhound.core.ai_utils as _ai  # noqa: E402

_real_load_config = _ai.load_config


def _load_config_no_autoinstall(*a, **k):
    cfg = _real_load_config(*a, **k)
    cfg["auto_install_missing_tools"] = False
    return cfg


_ai.load_config = _load_config_no_autoinstall
import hellhound.core.toolcheck as _toolcheck  # noqa: E402
_toolcheck.try_install = lambda *a, **k: False  # belt-and-suspenders: no installs, ever

from hellhound.core.agent import Agent  # noqa: E402
from hellhound.core.dispatch import RECON_TOOLS  # noqa: E402
from hellhound.core.emit import PlainEmit  # noqa: E402
from hellhound.core.scope import ScopeRules, normalize_host  # noqa: E402
from hellhound.core.tasks import create_or_load_target, save_target  # noqa: E402

MAX_RESULT_BYTES = 50_000
MAX_SCOPE_ENTRIES = 500
HELPER_TOOLS = ("set_scope", "get_scope", "check_tools")
_MARKUP = re.compile(r"\[/?[^\]]*\]")


class McpEmit(PlainEmit):
    """Satisfies the emit surface the executors expect, but routes every line to stderr
    (never stdout, which would corrupt the MCP protocol)."""

    def _send(self, msg):  # noqa: D401
        try:
            print(_MARKUP.sub("", str(msg)), file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001
            pass


# One session-scoped agent. It starts with NO scope (create_or_load_target does not
# auto-scope), so RECON tools are fail-closed until set_scope populates in_scope.
_AGENT = Agent(create_or_load_target(os.environ.get("BEAST_MCP_TARGET", "mcp-session")))
_EMIT = McpEmit()


# ── scope validation ──────────────────────────────────────────────────────────────────
_HOST_RE = re.compile(r"^(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")


def _valid_scope_entry(entry: str) -> bool:
    """A scope entry must be a concrete host / domain / wildcard / IP / CIDR. Reject the
    everything-wildcard '*' and bare-TLD wildcards like '*.com' (too broad to authorise)."""
    e = (entry or "").strip().lower()
    if not e or e == "*":
        return False
    # IP or CIDR
    try:
        ipaddress.ip_network(e, strict=False)
        return True
    except ValueError:
        pass
    if e.startswith("*."):
        rest = e[2:]
        if rest.count(".") < 1:   # '*.com' -> reject; '*.example.com' -> ok
            return False
    return bool(_HOST_RE.match(e))


def _validate_scope_list(label: str, items) -> list[str]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise ValueError(f"{label} must be a list of hosts/domains/wildcards/IPs/CIDRs")
    if len(items) > MAX_SCOPE_ENTRIES:
        raise ValueError(f"{label} too large ({len(items)} > {MAX_SCOPE_ENTRIES})")
    out: list[str] = []
    for it in items:
        s = str(it).strip().lower()
        if not s:
            continue
        if not _valid_scope_entry(s):
            raise ValueError(f"invalid {label} entry {it!r} — use a host, domain, *.domain, IP or CIDR (not '*' or a bare TLD wildcard)")
        if s not in out:
            out.append(s)
    return out


# ── tool list ─────────────────────────────────────────────────────────────────────────
def _build_tools():
    import mcp.types as types
    tools = []
    for name, spec in RECON_TOOLS.items():
        tools.append(types.Tool(
            name=name,
            description=(spec.description or f"recon tool {name}")[:1024],
            inputSchema=spec.parameters or {"type": "object", "properties": {}},
        ))
    tools.append(types.Tool(
        name="set_scope",
        description=("Set the authorised engagement scope. REQUIRED before any recon tool will "
                     "run. Ask the operator for the program name and the exact in-scope and "
                     "out-of-scope entries (host/domain/*.domain/IP/CIDR) from the program's "
                     "official scope page, then call this. Needs operator approval."),
        inputSchema={
            "type": "object",
            "properties": {
                "program": {"type": "string", "description": "Program/engagement name"},
                "in_scope": {"type": "array", "items": {"type": "string"},
                             "description": "Authorised targets (host/domain/*.domain/IP/CIDR). Required, non-empty."},
                "out_of_scope": {"type": "array", "items": {"type": "string"},
                                 "description": "Explicitly excluded targets."},
            },
            "required": ["program", "in_scope"],
        },
    ))
    tools.append(types.Tool(
        name="get_scope",
        description="Show the current engagement scope (program, in-scope, out-of-scope).",
        inputSchema={"type": "object", "properties": {}},
    ))
    tools.append(types.Tool(
        name="check_tools",
        description="Report which recon binaries are installed vs missing (with install hints). Read-only; never installs anything.",
        inputSchema={"type": "object", "properties": {}},
    ))
    return tools


# ── helpers ───────────────────────────────────────────────────────────────────────────
def _scope_snapshot() -> dict:
    r = _AGENT.target.scope_rules
    return {"program": _AGENT.target.name,
            "in_scope": list(r.in_scope or []),
            "out_of_scope": list(r.out_scope or [])}


def _handle_set_scope(args: dict) -> str:
    program = str(args.get("program") or "").strip()
    if not program:
        raise ValueError("program is required")
    in_scope = _validate_scope_list("in_scope", args.get("in_scope"))
    if not in_scope:
        raise ValueError("in_scope must list at least one authorised target")
    out_scope = _validate_scope_list("out_of_scope", args.get("out_of_scope"))

    target = create_or_load_target(program)
    prev_in = set(target.scope_rules.in_scope or [])
    prev_out = set(target.scope_rules.out_scope or [])
    target.scope_rules = ScopeRules(in_scope=in_scope, out_scope=out_scope,
                                    raw_text=f"set_scope: {program}")
    target.scope_summary = f"{len(in_scope)} in-scope, {len(out_scope)} out-of-scope"
    save_target(target)
    _AGENT.target = target  # subsequent recon calls run against this scope
    _AGENT._executed = {}

    added_in = sorted(set(in_scope) - prev_in)
    removed_in = sorted(prev_in - set(in_scope))
    widened = bool(added_in)
    lines = [f"scope set for program '{program}':",
             f"  in-scope ({len(in_scope)}): {', '.join(in_scope)}",
             f"  out-of-scope ({len(out_scope)}): {', '.join(out_scope) or '(none)'}"]
    if added_in:
        lines.append(f"  added: {', '.join(added_in)}")
    if removed_in:
        lines.append(f"  removed: {', '.join(removed_in)}")
    if widened:
        lines.append("  ** WIDENED ** — this scope is broader than before; confirm the operator authorised the added targets.")
    lines.append("The operator must approve this set_scope call in the client; the server cannot verify authorisation itself.")
    return "\n".join(lines)


def _handle_check_tools() -> str:
    names = sorted(set(_toolcheck.PD_TOOLS) | set(_toolcheck.OTHER_TOOLS) | {"dig"})
    rows = []
    for n in names:
        if _toolcheck.is_available(n):
            rows.append(f"  [ok]      {n}")
        else:
            rows.append(f"  [missing] {n}  — install: {_toolcheck.install_hint(n)}")
    return "recon binaries:\n" + "\n".join(rows) + "\n(read-only check; nothing was installed)"


def _truncate_result(name: str, result) -> str:
    text = json.dumps(result, indent=2, default=str)
    if len(text.encode("utf-8")) <= MAX_RESULT_BYTES:
        return text
    # Save the full result to the state dir and return a truncated view + path.
    from hellhound.core.ai_utils import CONFIG_DIR
    outdir = CONFIG_DIR / "mcp_results"
    outdir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    path = outdir / f"{name}-{h}.json"
    try:
        path.write_text(text, encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.warning("could not save full result: %s", e)
    head = text.encode("utf-8")[:MAX_RESULT_BYTES].decode("utf-8", "ignore")
    return (head + f"\n\n[... truncated at {MAX_RESULT_BYTES} bytes. "
            f"Full result saved to {path} ...]")


async def _handle_call(name: str, arguments: dict):
    import anyio
    import mcp.types as types
    arguments = arguments or {}

    def text(s: str):
        return [types.TextContent(type="text", text=s)]

    try:
        if name == "set_scope":
            return text(_handle_set_scope(arguments))
        if name == "get_scope":
            return text(json.dumps(_scope_snapshot(), indent=2))
        if name == "check_tools":
            return text(_handle_check_tools())

        if name not in RECON_TOOLS:
            return text(f"Error: unknown tool '{name}'.")

        # FAIL-CLOSED: no recon until a scope is set (extra layer before the agent's gate).
        if not (_AGENT.target.scope_rules and _AGENT.target.scope_rules.in_scope):
            return text("no scope set: ask the user for the program, in-scope and "
                        "out-of-scope entries, then call set_scope.")

        # Run the (blocking) gated executor off the event loop.
        result = await anyio.to_thread.run_sync(
            lambda: _AGENT.execute_tool(name, arguments, _EMIT))
        return text(_truncate_result(name, result))
    except Exception as e:  # noqa: BLE001
        log.exception("tool %s failed", name)
        return text(f"Error running {name}: {e}")


async def _serve() -> None:
    import mcp.server.stdio
    from mcp.server.lowlevel import NotificationOptions, Server
    from mcp.server.models import InitializationOptions

    server: "Server" = Server("beast-recon")

    @server.list_tools()
    async def _list():  # noqa: ANN202
        return _build_tools()

    @server.call_tool()
    async def _call(name: str, arguments: dict):  # noqa: ANN202
        return await _handle_call(name, arguments)

    log.info("beast-recon MCP server starting (BEAST_HOME=%s)", os.environ.get("BEAST_HOME", "default"))
    async with mcp.server.stdio.stdio_server() as (read, write):
        await server.run(read, write, InitializationOptions(
            server_name="beast-recon",
            server_version="1.0.0",
            capabilities=server.get_capabilities(NotificationOptions(), {}),
        ))


def main() -> None:
    import anyio
    anyio.run(_serve)


if __name__ == "__main__":
    main()
