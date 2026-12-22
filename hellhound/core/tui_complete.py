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
hellhound/core/tui_complete.py — slash-command autocomplete for the TUI.

Ports the old prompt_toolkit `HellhoundCompleter` logic into a framework-
agnostic function: given the current input text, return a ranked list of
suggestions. The Textual UI renders these in a dropdown you arrow-key through
(see tui.py's SuggestionBox); this module just computes WHAT to suggest so the
command/argument knowledge lives in one place.

Each suggestion is a tuple: (new_line, label, meta)
  new_line — the full input line to set if this suggestion is accepted
             (so the UI never has to do cursor math)
  label    — short text shown in the dropdown (the command/value)
  meta     — dim description shown after the label
"""

from __future__ import annotations

import os
from typing import List, Tuple

Suggestion = Tuple[str, str, str]


_SUBCOMMANDS = {
    ("/provider",): [("add", "Register a Chat Completions base URL and model"),
                      ("list", "Show registered providers and models")],
    ("/model",): [("main", "Choose the main model"), ("advisor", "Optional agentic advisor")],
    ("/scope",): [("show", "View scope"), ("in:", "Preview a replacement"),
                  ("import", "Preview a JSON scope file"), ("cancel", "Discard preview"),
                  ("clear", "Preview removing authorization")],
    ("/export",): [(f, "Export report") for f in ("json", "text", "md", "html")],
    ("/findings",): [("add", "Record a finding with severity and title"),
                     ("draft", "Save the latest AI reply for review [title]"),
                     ("evidence", "Append an evidence note by number"),
                     ("attach", "Copy a file locally · attach <number> <path>"),
                     ("set", "Set summary, steps, expected, actual, impact or fix"),
                     ("status", "Set draft, reported, resolved or dismissed")],
    ("/sessions",): [("list", "Show named chats"), ("new", "Clear active context"),
                     ("save", "Save chat [name]"), ("resume", "Restore chat [name]")],
    ("/program",): [("list", "List grouped targets"), ("show", "Filter by program name"),
                    ("set", "Group current target"), ("clear", "Ungroup current target")],
    ("/agentic",): [("on", "Enable approvals"), ("off", "Classic mode")],
}


def _match(val: str, word: str) -> bool:
    return val.lower().startswith(word.lower())


def compute_suggestions(text: str, limit: int = 40) -> List[Suggestion]:
    """Return autocomplete suggestions for the current input line."""
    if not text.startswith("/"):
        return []

    try:
        from hellhound.core.commands import COMMAND_REGISTRY
    except Exception:
        COMMAND_REGISTRY = {}

    tokens = text.split()

    # 1. Base command completion ("/sc" -> /scope, /scan, ...)
    if len(tokens) <= 1 and not text.endswith(" "):
        target = (tokens[0] if tokens else "/").lower()
        seen = set()
        system, skills = [], []
        for name, cmd in COMMAND_REGISTRY.items():
            primary = "/" + cmd.name.lower().lstrip("/")
            if primary in seen or not primary.startswith(target):
                continue
            seen.add(primary)
            meta = (cmd.description or "").split("\n")[0][:70]
            entry = (primary + " ", primary, meta)
            if getattr(cmd, "category", "") == "skills":
                skills.append(entry)
            else:
                system.append(entry)
        system.sort(key=lambda e: e[1].lower())
        skills.sort(key=lambda e: e[1].lower())
        return (system + skills)[:limit]

    # 2. Subcommand / argument completion
    cmd_name = tokens[0].lower()
    word = "" if text.endswith(" ") else tokens[-1]
    prefix = text[: len(text) - len(word)]

    def mk(val: str, meta: str) -> Suggestion:
        return (prefix + val + " ", val, meta)

    # dynamic: target names
    if cmd_name == "/target":
        out: List[Suggestion] = []
        try:
            from hellhound.core.tasks import list_targets, _get_targets_dir
            for name in list_targets():
                meta = "saved target"
                try:
                    mtime = os.path.getmtime(os.path.join(_get_targets_dir(), name, "task.json"))
                    meta = f"saved target · {_humanize_age(mtime)}"
                except Exception:
                    pass
                if _match(name, word):
                    out.append(mk(name, meta))
        except Exception:
            pass
        return out[:limit]

    if len(tokens) > 2 or (len(tokens) == 2 and text.endswith(" ")):
        return []
    # static subcommand tables
    for keys, subs in _SUBCOMMANDS.items():
        if cmd_name in keys:
            return [mk(val, meta) for val, meta in subs if _match(val, word)][:limit]

    return []


def _humanize_age(mtime: float) -> str:
    import time
    delta = max(0, int(time.time() - mtime))
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    return f"{delta // 86400}d ago"