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
Workspace and reporting commands are local and never invoke tools or models.
"""
import os
import shlex
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from hellhound.core.ai_utils import get_default_model, list_available_models, load_config, save_config
from hellhound.core.emit import PlainEmit
from hellhound.core.tasks import create_or_load_target
from hellhound.core import local, providers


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


def _cmd_show(args, ctx, emit) -> Dict[str, Any]:
    name = ctx.get("target")
    if not name or name == "default":
        return {"response": "set a target first: /target example.com"}
    return {"response": _summarize_state(create_or_load_target(name))}


# ------------------------------------------------------------ LLM providers
# The engine (ai_utils.ask_neural_core) resolves a provider PER ROLE and reads
# the role key first:  cfg["<role>_provider"] or cfg["ai_provider"]. Anything
# here that writes only the legacy `ai_provider` is a no-op at runtime, because
# load_config() always materialises orchestrator_provider/synthesizer_provider.
# That gap is what made `/apikey nvidia <key>` store a perfectly good key and
# then die on "Ollama returned status 404" on the next message.
_LLM_PROVIDERS = providers.BUILTINS
_TIERS = ("orchestrator", "synthesizer")
_TIER_ALIASES = {"main": "orchestrator", "advisor": "synthesizer", "orch": "orchestrator", "synth": "synthesizer"}
_PROVIDER_ENV = {"nvidia": "NVIDIA_API_KEY", "openai": "OPENAI_API_KEY",
                 "gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


def _provider_names(cfg):
    return (*_LLM_PROVIDERS, *providers.profiles(cfg))


def _cmd_provider(args, ctx, emit):
    cfg = load_config()
    profiles = providers.profiles(cfg)
    usage = "Use /provider add <name> <base-url> <model-id> or /provider list."
    if not args or args == ["list"]:
        rows = [f"{name} · {info['base_url']} · {', '.join(info['models'])}"
                for name, info in profiles.items()]
        return {"response": "\n\n".join(rows + [usage])}
    if len(args) != 4 or args[0] != "add":
        raise ValueError(usage)
    name, url, model = args[1].lower(), args[2], args[3]
    if not providers.valid_name(name) or not providers.valid_model(model):
        raise ValueError("Use a unique provider name and a valid model ID.")
    base = providers.validate_url(url)
    if name in profiles:
        if profiles[name]["base_url"] != base:
            raise ValueError("This name is tied to another endpoint. Choose a new name and key.")
    else:
        if (name in cfg.get("custom_providers", {}) or name in cfg.get("api_keys", {})
                or name in cfg.get("keyring_providers", [])):
            raise ValueError("Provider name already in use.")
        profiles[name] = {"base_url": base, "models": []}
    if model not in profiles[name]["models"]:
        profiles[name]["models"].append(model)
    if cfg.get("_config_error"):
        raise ValueError("Configuration unreadable. No provider saved.")
    cfg.setdefault("custom_providers", {})[name] = profiles[name]
    if not save_config(cfg):
        raise ValueError("Could not save provider.")
    return {"response": f"Saved {name} · {base}. Use /apikey {name} then /model {name} {model}."}


def _label(tier):
    return "advisor" if tier == "synthesizer" else "main"


def _has_key(cfg: Dict[str, Any], provider: str) -> bool:
    """True if `provider` can actually authenticate — stored key, env var, or
    (for ollama) nothing needed."""
    if provider == "ollama":
        return True
    keys = cfg.get("api_keys") if isinstance(cfg.get("api_keys"), dict) else {}
    if keys.get(provider) or provider in cfg.get("keyring_providers", []):
        return True
    if provider not in _PROVIDER_ENV:
        return False
    if os.environ.get(_PROVIDER_ENV.get(provider, ""), ""):
        return True
    legacy = str(cfg.get("api_key") or "").strip()
    return bool(legacy and legacy != "ollama" and cfg.get("ai_provider") == provider)


def _is_fresh_config(cfg: Dict[str, Any]) -> bool:
    """True while nothing provider-related has been chosen yet: no stored cloud
    key and no real legacy api_key (the shipped default is the sentinel string
    "ollama"). The tier *providers* are deliberately NOT consulted — they default
    to the same single model, so "freshness" keys off stored keys, not routing.
    On a fresh config the first cloud key stored
    should be adopted as the active provider for BOTH tiers; otherwise the
    orchestrator stays on the default local Ollama, which a fresh user has no
    daemon for, and the next message dies on 'Ollama returned status 404' with
    the new key never in play.

    Call this BEFORE inserting the new key into api_keys — an empty api_keys is
    the signal, and the caller mutates it."""
    keys = cfg.get("api_keys") if isinstance(cfg.get("api_keys"), dict) else {}
    if keys or cfg.get("keyring_providers") or cfg.get("main_configured"):
        return False
    legacy = str(cfg.get("api_key") or "").strip().lower()
    return legacy in ("", "ollama")


def _apply_provider(cfg: Dict[str, Any], provider: str, model: Optional[str],
                    tiers=_TIERS) -> str:
    """Point `tiers` at provider/model, writing the per-role keys the engine
    reads. Legacy ai_provider/ai_model track only when BOTH tiers move, so a
    single-tier switch can't silently drag the other one with it."""
    profile = providers.profiles(cfg).get(provider)
    resolved = model or (profile["models"][0] if profile else get_default_model(provider))
    for tier in tiers:
        cfg[f"{tier}_provider"] = provider
        cfg[f"{tier}_model"] = resolved
    if set(tiers) == set(_TIERS):
        if cfg.get("ai_provider") != provider:
            cfg.pop("api_key", None)
        cfg["ai_provider"] = provider
        cfg["ai_model"] = resolved
    return resolved


def _provider_for_model(model: str, cfg: Dict[str, Any]) -> Optional[str]:
    """Infer the provider for a BARE model id — purely from the id — so
    `/model claude-sonnet-...` or `/model gpt-4o` needs no provider word (enterprise
    parity). Returns None when it can't be determined and the caller should ask for
    an explicit provider. Enterprise resolved the same prefixes; the only thing
    stripped is the interactive stdin fallback, which doesn't fit a non-interactive
    slash command."""
    m = model.strip()
    low = m.lower()
    if "/" in m and any(k in low for k in ("llama", "mistral", "deepseek", "nemotron", "nvidia")):
        return "nvidia"
    if low.startswith(("gpt-", "o1-", "o3-")):
        return "openai"
    if low.startswith("claude-"):
        return "anthropic"
    if low.startswith("gemini-"):
        return "gemini"
    try:  # last resort: a model id that's actually installed locally in Ollama
        if any(x.get("provider") == "ollama" and x.get("name") == m
               for x in list_available_models()):
            return "ollama"
    except Exception:
        pass
    return None


def _catalog_lines(cfg: Dict[str, Any]) -> List[str]:
    """Every model the engine can reach right now — installed Ollama tags plus the
    cloud models whose provider has a key — tagged with which tier currently uses
    it. This is the 'see and pick any model for any provider' list; it is a display
    aid, not a whitelist (any NIM/cloud id the provider serves still works)."""
    tier_now = {t: (str(cfg.get(f"{t}_provider") or cfg.get("ai_provider") or "ollama").lower(),
                    cfg.get(f"{t}_model") or cfg.get("ai_model") or "")
                for t in _TIERS}
    out = []
    try:
        models = list_available_models()
    except Exception:
        models = []
    if _has_key(cfg, "nvidia") and not any(m["provider"] == "nvidia" for m in models):
        out.append("  NVIDIA suggestions unavailable. Retry or use /model nvidia <model-id>.")
    for m in models:
        prov, name = m.get("provider", ""), m.get("name", "")
        used = [_label(t) for t, (p, mod) in tier_now.items() if p == prov and mod == name and (t == "orchestrator" or (cfg.get("agentic_graph") and cfg.get("advisor_enabled")))]
        tag = f"   ← {', '.join(used)}" if used else ""
        out.append(f"  [{prov.upper():<9}] {name}{tag}")
    return out


def _model_summary(cfg: Dict[str, Any]) -> str:
    lines = []
    for tier in _TIERS:
        prov = str(cfg.get(f"{tier}_provider") or cfg.get("ai_provider") or "ollama")
        mod = cfg.get(f"{tier}_model") or cfg.get("ai_model") or "(default)"
        flag = "" if _has_key(cfg, prov.lower()) else "   ← no API key set"
        if tier == "synthesizer" and not (cfg.get("agentic_graph") and cfg.get("advisor_enabled")):
            flag = "   (inactive)"
        lines.append(f"  {_label(tier):<13} {prov} / {mod}{flag}")
    keys = cfg.get("api_keys") if isinstance(cfg.get("api_keys"), dict) else {}
    stored = ", ".join(sorted(set(keys) | set(cfg.get("keyring_providers", [])))) or "(none)"

    catalog = _catalog_lines(cfg)
    catalog_block = ("\n\nModel suggestions (access depends on your provider)\n"
                     + "\n".join(catalog)) if catalog else (
        "\n\nno local Ollama models or cloud keys yet — add one with `/apikey <provider>`")

    return ("AI routing\n" + "\n".join(lines) + f"\n  keys stored   {stored}"
            + catalog_block
            + "\n\nusage: /model <provider> [model]           — set the main model and advisor default\n"
            "       /model <main|advisor> <provider> [model]\n"
            "       /model <model-id>                    — provider inferred from the id\n"
            "       /model set-key <provider>      — same as /apikey\n"
            f"providers: {', '.join(_provider_names(cfg))}")


def _cmd_model(args, ctx, emit) -> Dict[str, Any]:
    cfg = load_config()
    if not args:
        return {"response": _model_summary(cfg)}

    head = args[0].lower().strip()
    if head in ("set-key", "setkey"):
        return _cmd_apikey(args[1:], ctx, emit)

    tiers, rest = _TIERS, args
    tier = _TIER_ALIASES.get(head, head if head in _TIERS else None)
    if tier:
        tiers, rest = (tier,), args[1:]

    if not rest:
        return {"response": f"usage: /model {head} <provider> [model]\n"
                            f"providers: {', '.join(_provider_names(cfg))}"}

    provider = rest[0].lower().strip()
    if provider in _provider_names(cfg):
        model = rest[1] if len(rest) > 1 else None
    else:
        # Not a provider word — treat rest[0] as a bare model id and infer the
        # provider from it:  /model gpt-4o, /model claude-..., /model nvidia/... .
        detected = _provider_for_model(rest[0], cfg)
        if not detected:
            prefix = f"{tier} " if tier else ""
            return {"response": f"'{rest[0]}' is not a known provider, and its provider "
                                "couldn't be inferred from the id.\n"
                                f"give the provider explicitly: /model {prefix}<provider> {rest[0]}\n"
                                f"providers: {', '.join(_provider_names(cfg))}"}
        provider, model = detected, rest[0]

    if provider in providers.profiles(cfg) and model:
        if not providers.valid_model(model):
            raise ValueError("Invalid model ID.")
        models = cfg["custom_providers"][provider]["models"]
        if model not in models:
            models.append(model)
    if provider == "nvidia" and model:
        from hellhound.core.ai_utils import _NIM_OLD_DEFAULT
        if model == _NIM_OLD_DEFAULT:
            return {"response": "That NVIDIA model is unavailable. Use /model nvidia for the current default."}
    model = _apply_provider(cfg, provider, model, tiers)
    if not save_config(cfg):
        return {"response": "Could not save model settings."}

    scope = "main model and advisor default" if len(tiers) == 2 else _label(tiers[0])
    out = f"{scope} → {provider} / {model}"
    if provider in providers.profiles(cfg) and not _has_key(cfg, provider):
        out += f"\nEnter a separate key with /apikey {provider}."
    elif not _has_key(cfg, provider):
        out += (f"\n[!] no {provider} API key stored yet — run "
                f"`/apikey {provider}` or export {_PROVIDER_ENV.get(provider, 'the key')}")
    return {"response": out}


def _cmd_apikey(args, ctx, emit, *, keyring=False) -> Dict[str, Any]:
    cfg = load_config()
    if len(args) < 2:
        cloud = ", ".join(p for p in _provider_names(cfg) if p != "ollama")
        return {"response": f"usage: /apikey <provider>  (providers: {cloud})"}

    provider = args[0].lower().strip()
    key = args[1]
    if provider == "ollama" or provider not in _provider_names(cfg) or not key.strip():
        return {"response": "Use a supported cloud provider and a nonempty key."}

    if cfg.get("_config_error"):
        return {"response": "Configuration unreadable. No key saved."}
    fresh = _is_fresh_config(cfg)  # check BEFORE we populate api_keys below
    keyring_names = set(cfg.get("keyring_providers", []))
    if keyring:
        try:
            from keyring import set_password
            set_password("beast-community", providers.keyring_account(cfg, provider), key)
        except Exception:
            return {"response": "Keyring unavailable. Install the keyring extra and unlock your OS keyring."}
        keyring_names.add(provider)
        cfg.setdefault("api_keys", {}).pop(provider, None)
    else:
        keyring_names.discard(provider)
        cfg.setdefault("api_keys", {})[provider] = key
    if cfg.get("ai_provider") == provider:
        cfg.pop("api_key", None)
    cfg["keyring_providers"] = sorted(keyring_names)

    # Storing the key used to be ALL this did. The orchestrator tier stayed on
    # the default local Ollama, so the very next message hit :11434 and returned
    # 404 with no hint that the key was never in play. On a fresh config, the
    # first cloud key adopts the provider for both tiers — that's the only
    # reading of `/apikey nvidia <key>` that matches what a new user expects.
    adopted = ""
    if provider != "ollama" and fresh:
        model = _apply_provider(cfg, provider, None, _TIERS)
        adopted = f"\nactive provider → {provider} / {model}"
    if not save_config(cfg):
        return {"response": "Could not save key. Check configuration permissions."}

    out = f"Saved {provider} key.{adopted}"
    if not adopted and provider != "ollama":
        cur = str(cfg.get("orchestrator_provider") or cfg.get("ai_provider") or "ollama")
        if cur.lower() != provider:
            out += f"\nstill routing to {cur} — switch with `/model {provider}`"
    return {"response": out}


def _cmd_agentic(args, ctx, emit) -> Dict[str, Any]:
    """Toggle/show the LangGraph agentic orchestrator (vs the classic loop)."""
    cfg = load_config()
    cur = bool(cfg.get("agentic_graph"))
    try:
        import langgraph  # noqa: F401
        available = True
    except Exception:  # noqa: BLE001
        available = False

    arg = (args[0].lower().strip() if args else "")
    if arg in ("on", "enable", "true", "1"):
        cfg["agentic_graph"] = True
        if not save_config(cfg):
            return {"response": "Could not save agentic settings."}
        msg = "agentic orchestrator: ON (plan → approve → execute graph)"
        if not available:
            msg += "\n[!] langgraph isn't importable — tools remain blocked until dependencies are repaired."
        return {"response": msg}
    if arg in ("off", "disable", "false", "0"):
        cfg["agentic_graph"] = False
        if not save_config(cfg):
            return {"response": "Could not save agentic settings."}
        return {"response": "agentic orchestrator: OFF (classic in-process loop)"}

    state = "ON" if cur else "OFF"
    lg = "available" if available else "NOT installed"
    return {"response": f"agentic orchestrator: {state}  (langgraph: {lg})\n"
                        "usage: /agentic on | off"}


for _c in [
    Command("help", ["h", "?"], "list commands", category="general", handler=_cmd_help),
    Command("target", ["t"], "set the active target (one host/domain)", "/target <host>", "recon", local.target),
    Command("scope", [], "preview, confirm or view scope", "/scope [in: hosts out: exclusions]", "recon", local.scope),
    Command("show", [], "show what recon has discovered so far", "/show", "recon", _cmd_show),
    Command("findings", description="record findings, evidence and report status locally", handler=local.findings),
    Command("program", description="group targets locally without changing scope", usage="/program list|show <name>|set <name>|clear", handler=local.program),
    Command("report", description="write one finding without conversation or file contents", usage="/report <number> [md|html|text|json] [path]", handler=local.report),
    Command("export", [], "export findings, observations and the latest AI answer", "/export json|text|md|html [path]", "recon", local.export),
    Command("targets", description="list saved targets and scope counts", handler=local.targets),
    Command("status", ["config"], "show model, mode, scope and chat status", handler=local.status),
    Command("doctor", description="check local dependencies and configuration", handler=local.doctor),
    Command("privacy", description="explain data storage and sharing", handler=local.privacy),
    Command("sessions", description="list, save or resume named chats, or start new context", handler=local.sessions),
    Command("delete", description="review deletion of this target's state, attachments and chats", handler=local.delete),
    Command("usage", description="estimate model tokens for this process", handler=local.usage),
    Command("setup", description="configure the main model and approval mode", handler=local.setup),
    Command("model", [], "show or set the LLM provider/model for main or advisor", "/model [<tier>] <provider> [model]", "config", _cmd_model),
    Command("provider", description="register or list OpenAI-compatible providers", handler=_cmd_provider),
    Command("apikey", ["set-key"], "store an LLM provider API key (and adopt it on first run)", "/apikey <provider>", "config", _cmd_apikey),
    Command("agentic", [], "toggle the LangGraph agentic orchestrator (vs classic loop)", "/agentic on|off", "config", _cmd_agentic),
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
        cmd = get_command(tokens[0].lower())
        if cmd and cmd.handler:
            try:
                return cmd.handler(tokens[1:], session_context, emit)
            except FileExistsError:
                return {"response": "File already exists. Choose a new export path."}
            except (OSError, ValueError) as exc:
                return {"response": f"Command failed — {exc}"}
        return {"response": f"unknown command '{tokens[0]}' — try /help"}
    if session_context.get("pending"):
        return {"response": "Use /scope confirm or /scope cancel before continuing."}
    # plain natural language → the recon agent
    from hellhound.core.agent import get_agent
    agent = get_agent(session_context.get("target"))
    text = agent.handle_message(raw, session_context=session_context, emit=emit,
                                on_token=on_token, cancel_check=cancel_check)
    return {"response": text}
