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
hellhound/core/tools/crawl_scan.py — recon crawler.

Community edition ships only `katana` (the JS-aware crawler) from this module;
the Enterprise scanner tools that used to live here are not part of the
recon-only edition. Shared plumbing comes from tool_shared.
"""
import os
import re
import json
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests

from hellhound.core.tool_shared import (
    _find_binary, _run_cmd_with_heartbeat, _bounded_request,
    _with_identity_bearer_header, _target_auth_options)
from hellhound.core.scope import is_in_scope, normalize_host
from hellhound.core.tasks import Target, save_target, sanitize_target_name
from hellhound.core.ai_utils import load_config
from hellhound.core.http_utils import merge_global_context, normalize_headers, normalize_cookies
from hellhound.core.toolcheck import ensure_tool, get_binary_path, is_available, pick_available, install_hint
from hellhound.memory import update_from_spider

logger = logging.getLogger("hellhound.agent")


def _execute_katana(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Targeted crawl via ProjectDiscovery's katana — a purpose-built, fast Go
    crawler (JS-aware endpoint discovery, form/field extraction) that
    complements the built-in Spider module rather than replacing it: Spider
    is Hellhound's own crawler with deep intel extraction (credentials,
    secrets, JS orphan params) wired straight into investigation memory;
    katana is the researcher's preferred tool for FAST, EFFICIENT crawling
    on a specific scope when they want katana specifically rather than
    Spider's own slower, deeper pass. Use this when the researcher names
    katana directly, or when Spider already ran and a quicker, narrower
    pass is what's needed. Discovered endpoints feed the same
    target.state["endpoints"]/js_routes bucket Spider uses, so later tools
    (content_discovery, js_static_analysis, etc.) see the combined result
    either way.
    """
    url = args.get("url") or target.name
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    depth = args.get("depth", 2)
    try:
        depth = max(1, min(int(depth), 5))
    except (TypeError, ValueError):
        depth = 2
    js_crawl = bool(args.get("js_crawl", True))
    known_files = args.get("known_files")  # e.g. "robotstxt,sitemapxml" — katana's own flag values

    auto_install = bool(load_config().get("auto_install_missing_tools", False))
    check = ensure_tool("katana", emit=emit, auto_install=auto_install)
    if not check["available"]:
        if emit and hasattr(emit, "warn"):
            emit.warn(check["message"])
        return {
            "error": "katana not installed",
            "message": check["message"],
            "hint": "pdtm -i katana",
            "note": "The built-in 'spider' tool still works without katana — use that instead if katana can't be installed right now.",
        }

    binary = get_binary_path("katana") or "katana"
    cmd = [binary, "-dr", "-fs", "fqdn", "-u", url, "-d", str(depth), "-silent", "-jsonl", "-timeout", "15", "-no-color"]
    if js_crawl:
        cmd.append("-jc")
    if known_files:
        cmd.extend(["-kf", str(known_files)])

    auth_opts = _target_auth_options(target)
    auth_headers = auth_opts.get("auth_headers") or {}
    auth_cookies = auth_opts.get("auth_cookies") or {}
    for hk, hv in auth_headers.items():
        cmd.extend(["-H", f"{hk}: {hv}"])
    if auth_cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in auth_cookies.items())
        cmd.extend(["-H", f"Cookie: {cookie_str}"])

    try:
        proc = _run_cmd_with_heartbeat(cmd, timeout=90, emit=emit, label=f"katana crawl ({url})")
    except subprocess.TimeoutExpired:
        return {"url": url, "error": "katana timed out after 90s — try a lower depth."}
    except Exception as e:
        return {"url": url, "error": f"katana execution failed: {e}"}

    endpoints: List[str] = []
    js_routes: List[str] = []
    forms_found = 0
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            # Not every katana build/flag-set emits valid JSON per line —
            # fall back to treating the raw line as a bare URL rather than
            # silently dropping the whole crawl's output.
            if line.startswith(("http://", "https://")):
                endpoints.append(line)
            continue
        req = rec.get("request") if isinstance(rec, dict) else None
        ep = (req or {}).get("endpoint") or (rec.get("url") if isinstance(rec, dict) else None)
        if not ep:
            continue
        ep = str(ep).strip()
        if ep.lower().endswith(".js") or ".js?" in ep.lower():
            if ep not in js_routes:
                js_routes.append(ep)
        elif ep not in endpoints:
            endpoints.append(ep)
        if isinstance(rec, dict) and rec.get("response", {}).get("forms"):
            forms_found += len(rec["response"]["forms"])

    try:
        update_from_spider(target, endpoints=endpoints, js_routes=js_routes)
        save_target(target)
    except Exception:
        pass

    return {
        "url": url,
        "depth": depth,
        "endpoints_found": len(endpoints),
        "js_routes_found": len(js_routes),
        "sample_endpoints": endpoints[:50],
        "js_routes": js_routes[:30],
        "forms_found": forms_found,
        "stderr_tail": (proc.stderr or "").strip()[-500:] if proc.returncode != 0 else None,
    }






# ──────────────────────────────────────────────────────────────────────────
# Adaptive WAF evasion: mutation-feedback loop
# ──────────────────────────────────────────────────────────────────────────
#
# WAFbuster's active_trigger() only ever sends 3 fixed, unmutated payloads
# to FINGERPRINT whether a WAF exists — it was never meant to, and doesn't,
# try to get a genuinely malicious payload PAST one. This is the other half:
# given a payload that already got blocked, try a bounded, ordered list of
# mutations and stop at the FIRST one that gets through, rather than firing
# every mutation at the target regardless (that would be exactly the
# "reach for a tool/noise randomly" behavior the rest of this file
# deliberately avoids). Each mutation is cheap and well-known, not a fuzzer —
# this is for the specific, common case of "my payload is right but a WAF
# in front of the app is eating it."




# CAUGHT IN THE WILD (VaultFi/localhost): a SQLi finding on /login.php's
# username parameter was confirmed via sqlmap, but request_ref was just
# the bare endpoint ("http://localhost:8081/login.php") -- and the SAME
# URL also got hit repeatedly afterward by completely unrelated, benign
# plain-login curl calls (testing the SSO flow). URL-containment matching
# alone can't tell those apart, so the two MOST RECENT /login.php curl
# entries -- plain "username=testuser&password=testpass123" logins with
# nothing injection-related in them -- won, and got attached to the
# finding as its "proof." A triager correctly called this out: both
# captured responses were identical 302s with no evidence of the actual
# SLEEP-based timing delay sqlmap used to confirm the bug. The real proof
# (sqlmap's own payload + timing output) existed in terminal_evidence_log
# the whole time, but _lookup_curl_evidence never got a chance to miss so
# the terminal fallback below never triggered. Fix: for vuln classes where
# the PoC is a specific payload (not just "any request to this URL"),
# only accept a curl-log match that actually contains a payload marker for
# that class -- returning nothing is correct here, since it's what makes
# record_finding fall through to _lookup_terminal_evidence next.




