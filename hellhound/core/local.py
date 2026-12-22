"""Local-only console commands. No model or tool execution."""

from datetime import datetime, timezone
from html import escape
from importlib import metadata
import json
import hashlib
import uuid
from pathlib import Path
import re
import sys

from hellhound.core import ai_utils
from hellhound.core.ai_utils import load_config
from hellhound.core.scope import RULE_FLAGS, ScopeRules, valid_scope_entry
from hellhound.core.storage import save_json, write_private
from hellhound.core.tasks import (
    create_or_load_target,
    get_target_path,
    list_targets,
    redact_sensitive_dict_keys,
    save_target,
)


def describe(rules):
    return "\n".join(
        f"{label} — {', '.join(values) or 'none'}"
        for label, values in (
            ("Allowed", rules.in_scope),
            ("Excluded", rules.out_scope),
            ("Prohibited", rules.disallowed),
        )
    )


def target(args, ctx, emit):
    if len(args) != 1 or not valid_scope_entry(args[0]) or any(x in args[0] for x in "*/:"):
        return {"response": "Use /target with a single hostname or IPv4 address."}
    t = create_or_load_target(args[0].lower())
    ctx.pop("pending", None)
    ctx["target"] = t.name
    hint = "" if t.scope_rules.in_scope else "\nTools blocked until you set /scope and confirm."
    return {"response": f"Target {t.name}\n{describe(t.scope_rules)}{hint}", "reload": True}


def _parse_scope(args):
    if args[0] == "import":
        if len(args) != 2:
            raise ValueError("Use /scope import <file.json>")
        data = json.loads(Path(args[1]).expanduser().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        data = data.get("scope_rules", data)
        if not isinstance(data, dict) or set(data) - {"in_scope", "out_scope", "disallowed"}:
            raise ValueError("Expected in_scope, out_scope and disallowed fields")
    else:
        data = {}
        section = "in_scope"
        for item in " ".join(args).replace(",", " ").split():
            if item.lower() in ("in:", "out:", "disallow:"):
                section = {"in:": "in_scope", "out:": "out_scope", "disallow:": "disallowed"}[
                    item.lower()
                ]
                continue
            data.setdefault(section, []).append(item)
    for field, entries in data.items():
        if not isinstance(entries, list) or not entries or len(entries) > 500:
            if field != "in_scope" and entries == []:
                continue
            raise ValueError("Expected a list of up to 500 scope entries")
        for entry in entries:
            if not isinstance(entry, str) or not (
                entry in RULE_FLAGS if field == "disallowed" else valid_scope_entry(entry)
            ):
                raise ValueError(
                    f"Invalid entry in {field}. Use hosts, *.domains, IPs or CIDRs and known rule names."
                )
        data[field] = list(dict.fromkeys(e.lower() for e in entries))
    if not data.get("in_scope"):
        raise ValueError("At least one authorized host is required")
    return ScopeRules(**data)


def scope(args, ctx, emit):
    if not ctx.get("target") or ctx["target"] == "default":
        return {"response": "Choose /target first."}
    t = create_or_load_target(ctx["target"])
    if not args or args == ["show"]:
        preview = ctx.get("pending")
        text = f"Current scope for {t.name}\n{describe(t.scope_rules)}"
        if preview and preview[0] == t.name:
            text += (
                f"\n\nPending replacement\n{describe(preview[2])}\nUse /scope confirm or /scope cancel."
            )
        return {"response": text}
    old = t.scope_rules.to_dict()
    pending = ctx.pop("pending", None)
    if args == ["cancel"]:
        return {"response": "Discarded any pending changes."}
    if args == ["confirm"]:
        if not pending or pending[:2] != (t.name, old):
            return {"response": "No matching preview. Review the scope again."}
        t.scope_rules = pending[2]
        t.scope_raw = ""
        t.scope_summary = describe(t.scope_rules)
        save_target(t)
        return {"response": f"Saved scope for {t.name}\n{t.scope_summary}", "reload": True}
    proposed = ScopeRules() if args == ["clear"] else _parse_scope(args)
    ctx["pending"] = (t.name, old, proposed)
    return {
        "response": f"Replace scope for {t.name}?\n\nCurrent\n{describe(t.scope_rules)}"
        f"\n\nProposed\n{describe(proposed)}\n\nReview all exclusions. "
        "Use /scope confirm only if authorized, or /scope cancel."
    }


def targets(args, ctx, emit):
    rows = []
    for name in list_targets():
        try:
            rules = create_or_load_target(name).scope_rules
            rows.append(f"{name} — {len(rules.in_scope)} allowed, {len(rules.out_scope)} excluded")
        except (ValueError, OSError):
            rows.append(f"{name} — unreadable")
    return {"response": "\n".join(rows) or "No saved targets."}


def _clean(value):
    # Field redaction is conservative. Free text still needs operator review.
    import os

    cfg = load_config()
    keys = list(cfg.get("api_keys", {}).values())
    keys.extend(
        os.getenv(name)
        for name in ("NVIDIA_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY")
    )
    if cfg.get("api_key") != "ollama":
        keys.append(cfg.get("api_key"))

    def clean(obj):
        if isinstance(obj, list):
            return [clean(v) for v in obj]
        if isinstance(obj, dict):
            return {clean(k): clean(v) for k, v in obj.items()}
        if isinstance(obj, str):
            for key in keys:
                if isinstance(key, str) and key:
                    obj = obj.replace(key, "[redacted]")
            obj = re.sub(
                r"(?i)(authorization|cookie|password|api[_-]?key|token)(\s*[:=]\s*)[^&\n]+",
                r"\1\2[redacted]",
                obj,
            )
            obj = re.sub(r"(?im)^/?(?:apikey|set-key|model\s+set-?key)\s+.*", "[redacted]", obj)
        return obj

    return clean(redact_sensitive_dict_keys(value))


def _workspace(ctx):
    if not ctx.get("target") or ctx["target"] == "default":
        raise ValueError("Choose /target first.")
    return Path(get_target_path(ctx["target"])).parent


def _label(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", name):
        raise ValueError("Use 1–40 letters, digits, underscores or hyphens, starting with a letter or digit.")
    return name.lower()


def program(args, ctx, emit):
    """One optional label per target. Never merge target scope or history."""
    if not args or args == ["list"] or (len(args) == 2 and args[0] == "show"):
        selected = _label(args[1]) if len(args) == 2 else None
        rows = []
        for name in list_targets():
            try:
                t = create_or_load_target(name)
            except (ValueError, OSError):
                rows.append(f"Unreadable workspace · {name}")
                continue
            if selected is None or t.program == selected:
                rows.append(f"{t.program or '(ungrouped)'} · {name} · {len(t.findings)} findings")
        return {"response": "\n\n".join(sorted(rows)) or "No matching targets. Use /program set <name>."}
    _workspace(ctx)
    if args == ["clear"]:
        label = ""
    elif len(args) == 2 and args[0] == "set":
        label = _label(args[1])
    else:
        raise ValueError("Use /program list, show <name>, set <name> or clear.")
    t = create_or_load_target(ctx["target"])
    t.program = label
    save_target(t)
    return {"response": f"{t.name} · {label or 'ungrouped'} · Scope unchanged.", "reload": True}


def _session_files(folder):
    for path in sorted(folder.glob("session*.json")):
        if path.name == "session.json":
            yield "default", path
        elif re.fullmatch(r"session-[a-z0-9][a-z0-9_-]{0,39}\.json", path.name):
            yield path.stem[8:], path


def sessions(args, ctx, emit):
    folder = _workspace(ctx)
    if not args or args == ["list"]:
        rows = []
        for name, path in _session_files(folder):
            if not path.is_symlink() and path.is_file():
                date = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
                rows.append(f"{name} · {date}")
        return {"response": "\n\n".join(rows) or "No saved chat. Use /sessions save [name]."}
    if args == ["new"]:
        return {"response": "Started fresh context. Saved chats are unchanged.", "history": []}
    if len(args) > 2 or args[0] not in ("save", "resume"):
        raise ValueError("Use /sessions list, new, save [name] or resume [name].")
    name = _label(args[1]) if len(args) == 2 else "default"
    path = folder / ("session.json" if name == "default" else f"session-{name}.json")
    if path.is_symlink():
        raise ValueError("Refusing symlinked conversation file")
    if args[0] == "save":
        history = ctx.get("history", [])[-24:]
        if not history or not history[-1].get("content"):
            raise ValueError("No conversation to save.")
        save_json(path, {"target": ctx["target"], "history": _clean(history)})
        return {
            "response": f"Saved chat {name} for this target. It may contain sensitive text."
        }
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        history = data.get("history") if isinstance(data, dict) else None
        if (
            not isinstance(history, list)
            or data.get("target") != ctx["target"]
            or not all(
                isinstance(m, dict)
                and m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str)
                for m in history
            )
        ):
            raise ValueError("Invalid session file.")
        return {
            "response": f"Restored chat {name} for this target.",
            "history": history[-24:],
        }
    return {"response": "Chat not found. Check /sessions list."}


def delete(args, ctx, emit):
    folder = _workspace(ctx)
    name = ctx["target"]
    if args != ["confirm", name]:
        return {
            "response": f"To delete the active target's local state, attachments and all saved chats, type /delete confirm {name}. "
            "Separate exports and backups are retained."
        }
    for _, path in _session_files(folder):
        path.unlink(missing_ok=True)
    for path in folder.glob("attachment-*"):
        if re.fullmatch(r"attachment-[0-9a-f]{32}\.(png|jpg|jpeg|txt|pdf|json|log)", path.name):
            path.unlink(missing_ok=True)
    (folder / "task.json").unlink(missing_ok=True)
    ctx.pop("pending", None)
    ctx["target"] = "default"
    return {"response": f"Deleted state and saved chat for {name}.", "reload": True, "history": []}


def _finding_summary(number, item):
    title = item.get("type") or item.get("kind") or "Untitled"
    return f"#{number} · {item.get('severity', 'info')} · {item.get('status', 'draft')} — {title}"


REPORT_FIELDS = ("summary", "steps", "expected", "actual", "impact", "fix")


def _attach(folder, source):
    """Store an opaque private copy. Never parse or embed file contents."""
    path = Path(source).expanduser()
    suffix = path.suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".txt", ".pdf", ".json", ".log"):
        raise ValueError("Choose a PNG, JPEG, TXT, PDF, JSON or LOG file.")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Choose a regular file, not a symbolic link.")
    with path.open("rb") as stream:
        data = stream.read(10 * 1024 * 1024 + 1)
    if not data or len(data) > 10 * 1024 * 1024:
        raise ValueError("Attachments must be nonempty and at most 10 MiB.")
    dest = folder / f"attachment-{uuid.uuid4().hex}{suffix}"
    meta = {"name": _clean(path.name), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "file": dest.name}
    write_private(dest, data, replace=False)
    return meta


def _finding_number(value, entries):
    if not value.isdecimal() or not 1 <= int(value) <= len(entries):
        raise ValueError("Unknown finding number. Check /findings.")
    return int(value)


def _latest_reply(ctx):
    return next(
        (
            m["content"]
            for m in reversed(ctx.get("history", []))
            if m.get("role") == "assistant" and not m["content"].startswith(("[{", '{"tool"'))
        ),
        "",
    )


def findings(args, ctx, emit):
    """User-initiated local records only. Never submit a report or invoke a tool."""
    folder = _workspace(ctx)
    target = create_or_load_target(ctx["target"])
    entries = target.findings
    if not args or args == ["list"]:
        rows = [_finding_summary(i, item) for i, item in enumerate(_clean(entries), 1)]
        return {
            "response": "\n\n".join(rows) or "No findings yet. Use /findings add <severity> <title>."
        }
    action = args[0].lower()
    reply = None
    if action == "draft":
        reply = _clean(_latest_reply(ctx)).strip()
        if not reply:
            raise ValueError("No assistant reply in this conversation to save.")
        for number, existing in enumerate(entries, 1):
            if existing.get("ai_note") == reply:
                return {"response": f"Reply already saved in finding #{number}. Ctrl+F to review."}
        args = ["add", "info", " ".join(args[1:]).strip() or "Review assistant reply"]
        action = "add"
    if len(args) < 3 or action not in ("add", "evidence", "status", "attach", "set"):
        raise ValueError(
            "Use /findings draft [title], add <severity> <title>, evidence <number> <text>, attach <number> <file>, set <number> <field> <text> or status <number> <status>."
        )
    value = _clean(" ".join(args[2:]).strip())
    if not value:
        raise ValueError("Enter a nonempty value.")
    now = datetime.now(timezone.utc).isoformat()
    attachment = None
    if action == "add":
        severity = args[1].lower()
        if severity not in ("critical", "high", "medium", "low", "info"):
            raise ValueError("Choose critical, high, medium, low or info.")
        number = len(entries) + 1
        item = {
            "type": value,
            "target": target.name,
            "severity": severity,
            "status": "draft",
            "created_at": now,
            "raw_evidence": [],
        }
        if reply:
            item["ai_note"] = reply
        entries.append(item)
    else:
        number = _finding_number(args[1], entries)
        item = entries[number - 1]
        if action == "set":
            if args[2] not in REPORT_FIELDS or not " ".join(args[3:]).strip():
                raise ValueError("Choose a field and enter text. Fields are " + ", ".join(REPORT_FIELDS))
            item[args[2]] = _clean(" ".join(args[3:]).strip())
        elif action == "attach":
            if len(args) != 3:
                raise ValueError("Quote a file path containing spaces.")
            attachment = _attach(folder, args[2])
            item.setdefault("attachments", []).append(attachment)
        elif action == "evidence":
            item.setdefault("raw_evidence", []).append(value)
        else:
            if value not in ("draft", "reported", "resolved", "dismissed"):
                raise ValueError("Choose draft, reported, resolved or dismissed.")
            item["status"] = value
    item["updated_at"] = now
    try:
        save_target(target)
    except Exception:
        if attachment:
            (folder / attachment["file"]).unlink(missing_ok=True)
        raise
    return {
        "response": f"Saved finding #{number} locally · {item.get('status', 'draft')} · Ctrl+F to review.",
        "reload": True,
    }


def _finding_report(entries):
    rows = []
    for number, item in enumerate(entries, 1):
        lines = [_finding_summary(number, item)]
        if item.get("ai_note"):
            lines.append(f"Unverified AI note · {item['ai_note']}")
        if item.get("note"):
            lines.append(str(item["note"]))
        for field in REPORT_FIELDS:
            if item.get(field):
                lines.append(f"{field.title()} · {item[field]}")
        for attachment in item.get("attachments", []):
            lines.append(f"Attachment · {attachment['name']} · {attachment['bytes']} bytes · SHA256 {attachment['sha256']}")
        for note in item.get("raw_evidence") or []:
            lines.append(f"Evidence · {note}")
        rows.append("\n".join(lines))
    return "\n\n".join(rows) or "No findings recorded."


def report(args, ctx, emit):
    """Draft a single finding without other findings, chat or target state."""
    _workspace(ctx)
    if not args or len(args) > 3:
        raise ValueError("Use /report <number> [md|html|text|json] [new-file]")
    t = create_or_load_target(ctx["target"])
    number = _finding_number(args[0], t.findings)
    item = _clean(t.findings[number - 1])
    fmt = args[1] if len(args) > 1 else "md"
    if fmt not in ("md", "html", "text", "json"):
        raise ValueError("Choose md, html, text or json.")
    ext = "txt" if fmt == "text" else fmt
    path = Path(args[2] if len(args) == 3 else f"{t.name}.finding-{number}.{ext}").expanduser()
    sections = [
        ("Finding", _finding_summary(number, item)),
        ("Target", t.name),
        ("Program", t.program or "Ungrouped"),
    ]
    if item.get("ai_note"):
        sections.append(("Unverified AI note", item["ai_note"]))
    sections.extend((field.title(), item.get(field) or "Not provided") for field in REPORT_FIELDS)
    sections.append(("Evidence", "\n".join(item.get("raw_evidence") or []) or "No notes"))
    files = [f"{a['name']} · {a['bytes']} bytes · SHA256 {a['sha256']}" for a in item.get("attachments", [])]
    sections.append(("Attachments (files excluded)", "\n".join(files) or "None"))
    data = {"program": t.program, "target": t.name, "number": number, "finding": item}
    return _write_report(path, fmt, data, sections)


def export(args, ctx, emit):
    _workspace(ctx)
    t = create_or_load_target(ctx["target"])
    fmt = args[0].lower() if args else "text"
    if fmt not in ("json", "text", "md", "html") or len(args) > 2:
        raise ValueError("Use /export json|text|md|html [new-file]")
    ext = "txt" if fmt == "text" else fmt
    path = Path(args[1] if len(args) == 2 else f"{t.name}.recon.{ext}").expanduser()
    analysis = _latest_reply(ctx)
    rules = t.scope_rules.to_dict()
    rules.pop("raw_text")
    data = _clean(
        {
            "target": t.name,
            "program": t.program,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "scope": rules["in_scope"],
            "scope_rules": rules,
            "state": t.state,
            "findings": t.findings,
            "analysis": analysis,
        }
    )
    observations = json.dumps(data["state"], indent=2, ensure_ascii=False)
    brief = data["analysis"] or "No assistant answer in this conversation."
    sections = [
        (t.name, data["exported_at"]),
        ("Program", t.program or "Ungrouped"),
        ("Scope", describe(t.scope_rules)),
        ("Researcher findings", _finding_report(data["findings"])),
        ("Saved observations", observations),
        ("Latest AI answer · unverified", brief),
    ]
    return _write_report(path, fmt, data, sections)


def _write_report(path, fmt, data, sections):
    if fmt == "json":
        content = json.dumps(data, indent=2, ensure_ascii=False)
    else:
        if fmt == "html":
            content = (
                '<!doctype html><meta charset="utf-8"><title>Beast report</title>'
                "<style>body{font:16px system-ui;margin:4em auto;max-width:70ch;padding:1em}"
                "pre{white-space:pre-wrap;overflow-wrap:anywhere}h2{color:#96352c}</style>"
            )
            content += "".join(f"<h2>{escape(k)}</h2><pre>{escape(v)}</pre>" for k, v in sections)
        elif fmt == "md":
            # Render untrusted notes as literal text, including Markdown links and HTML.
            from textwrap import indent

            content = "\n\n".join(f"## {k}\n\n{indent(v, '    ')}" for k, v in sections)
        else:
            content = "\n\n".join(f"{k}\n\n{v}" for k, v in sections)
    write_private(path, content + "\n", replace=False)
    return {"response": f"Wrote {path.absolute()}. Review free text for secrets before sharing."}


def missing_binaries():
    from hellhound.core.toolcheck import is_available

    binaries = "subfinder httpx naabu dnsx katana ffuf gau waymore jsluice gf dig tlsx alterx arjun"
    return [n for n in binaries.split() if not is_available(n)]


def doctor(args, ctx, emit):
    from hellhound.core.commands import _has_key

    cfg = load_config()
    provider = cfg.get("orchestrator_provider", "ollama")
    rows = [
        f"Python {sys.version.split()[0]}",
        f"Data folder {ai_utils.CONFIG_DIR}",
        f"Main provider {provider} — "
        + ("configured locally" if _has_key(cfg, provider) else "missing key"),
    ]
    if cfg.get("_config_error"):
        rows.append("Configuration unreadable. Restore config.json before continuing.")
    for package in ("textual", "langgraph", "mcp", "requests", "pydantic"):
        try:
            rows.append(f"{package} {metadata.version(package)}")
        except metadata.PackageNotFoundError:
            rows.append(f"{package} missing")
    missing = missing_binaries()
    rows.append("Missing optional binaries — " + (", ".join(missing) or "none detected"))
    rows.append("Only file presence is checked for optional binaries. Provider access and binary identities are unverified.")
    return {"response": "\n".join(rows)}


def status(args, ctx, emit):
    cfg = load_config()
    active = cfg.get("agentic_graph")
    model = cfg.get("orchestrator_model") or "(provider default)"
    name = ctx.get("target", "default")
    rules = create_or_load_target(name).scope_rules if name != "default" else ScopeRules()
    return {
        "response": f"Target {name}\n{describe(rules)}\nMain model {cfg.get('orchestrator_provider')} / {model}"
        f"\nMode {'agentic' if active else 'classic'}"
        f"\nAdvisor {'active' if active and cfg.get('advisor_enabled') else 'off'}"
        f"\nConversation messages {len(ctx.get('history', []))}\nCtrl+S opens settings."
    }


def privacy(args, ctx, emit):
    return {
        "response": f"Configuration, file-based keys and target data live in {ai_utils.CONFIG_DIR}. "
        "Use provider environment variables to avoid saving keys. Chat is in memory unless saved. "
        "Your model provider receives prompts, recent messages and tool data. An enabled advisor "
        "can receive them too. Tools may contact third parties. Review exports before sharing."
    }


def setup(args, ctx, emit):
    return {
        "response": "1. Run /doctor to check local dependencies.\n"
        "2. Choose a model in Ctrl+S or enter /apikey <provider> for masked key entry.\n"
        "3. Use /target example.test to open a workspace.\n"
        "4. Preview /scope in: example.test out: private.example.test and review all entries.\n"
        "5. Use /scope confirm only if authorized. Check /status and /privacy."
    }


_usage = {}


def record_usage(provider, model, inputs, output):
    counts = _usage.setdefault((provider, model), [0, 0, 0])
    counts[0] += 1
    for i, value in enumerate((inputs, output), 1):
        counts[i] += (len(json.dumps(value, default=str, ensure_ascii=False)) + 3) // 4


def usage(args, ctx, emit):
    rows = [
        "Process estimates only, roughly four characters per token. Excludes retries and hidden reasoning."
    ]
    if args and len(args) != 2:
        raise ValueError("Use /usage [input-USD-per-million output-USD-per-million]")
    for (provider, model), (calls, sent, received) in _usage.items():
        row = f"{provider}/{model} — {calls} calls, ~{sent} input and ~{received} output tokens"
        if args:
            cost = (sent * float(args[0]) + received * float(args[1])) / 1_000_000
            row += f", ~${cost:.5f} at supplied rates"
        rows.append(row)
    return {"response": "\n".join(rows) if _usage else "No model calls recorded in this process."}
