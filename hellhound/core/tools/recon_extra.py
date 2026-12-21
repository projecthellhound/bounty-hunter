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

"""Recon executors extracted from the Enterprise agent.py monolith."""
from typing import Any, Dict, List
import subprocess, json, os
import requests
from hellhound.core.tasks import Target
from hellhound.core.scope import is_in_scope
from hellhound.core.tool_shared import _run_cmd_with_heartbeat, _bounded_request, _target_auth_options
from hellhound.core.toolcheck import ensure_tool, get_binary_path
from hellhound.core.ai_utils import load_config
from hellhound.memory import update_from_spider


def _execute_jsluice(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    JS endpoint/secret extraction via jsluice (BishopFox) — the
    researcher's preferred alternative to BlobUnpacker's own JS secret/
    endpoint scan when they want jsluice specifically (it parses the
    actual JS AST rather than BlobUnpacker's regex-based scan, so it finds
    structurally-embedded URLs/secrets BlobUnpacker's patterns can miss,
    at the cost of not doing BlobUnpacker's other job — sourcemap
    unpacking). Use this when the researcher names jsluice directly, or
    js_static_analysis (BlobUnpacker) crashed/came back empty and a second
    pass with a different tool is worth trying on the same JS files.

    jsluice itself only operates on local files, not live URLs, so this
    fetches each JS file's content first (reusing the target's already-
    captured session the same way every other tool here does) and feeds
    it to `jsluice urls` / `jsluice secrets` as temp files.
    """
    js_urls = args.get("js_urls")
    if isinstance(js_urls, str):
        js_urls = [js_urls]
    if not js_urls:
        single = args.get("url")
        if single:
            js_urls = [single]
    if not js_urls:
        # Fall back to whatever JS files spider/katana already discovered
        # for this target this session, rather than making the researcher
        # re-list every .js URL by hand.
        js_urls = list(target.state.get("js_routes", []) or [])[:20]
    if not js_urls:
        return {
            "error": "No JS file(s) to analyze — pass 'js_urls' (or 'url' for a single file), or run spider/katana first so this can pick up discovered JS files automatically.",
        }

    if any(not isinstance(u, str) or not is_in_scope(u, target.scope_rules)[0] for u in js_urls):
        return {"blocked": True, "error": "JavaScript URL outside authorized scope"}
    auto_install = bool(load_config().get("auto_install_missing_tools", False))
    check = ensure_tool("jsluice", emit=emit, auto_install=auto_install)
    if not check["available"]:
        if emit and hasattr(emit, "warn"):
            emit.warn(check["message"])
        return {
            "error": "jsluice not installed",
            "message": check["message"],
            "hint": "go install github.com/BishopFox/jsluice/cmd/jsluice@latest",
            "note": "js_static_analysis (BlobUnpacker) still works without jsluice — use that instead if jsluice can't be installed right now.",
        }

    binary = get_binary_path("jsluice") or "jsluice"
    auth_opts = _target_auth_options(target)
    fetch_headers = dict(auth_opts.get("auth_headers") or {})
    fetch_cookies = dict(auth_opts.get("auth_cookies") or {})

    import tempfile
    all_urls: List[Dict[str, Any]] = []
    all_secrets: List[Dict[str, Any]] = []
    fetched = []
    fetch_errors = []

    with tempfile.TemporaryDirectory(prefix="hh_jsluice_") as tmpdir:
        local_files = []
        for js_url in js_urls[:20]:
            try:
                r = _bounded_request(lambda u=js_url: requests.get(
                    u, allow_redirects=False, headers=fetch_headers, cookies=fetch_cookies, timeout=15, verify=False
                ))
                if r.status_code >= 400 or not r.text:
                    fetch_errors.append(f"{js_url}: HTTP {r.status_code}")
                    continue
                fname = os.path.join(tmpdir, f"js_{len(local_files)}.js")
                with open(fname, "w", encoding="utf-8", errors="replace") as f:
                    f.write(r.text)
                local_files.append(fname)
                fetched.append(js_url)
            except Exception as e:
                fetch_errors.append(f"{js_url}: {e}")

        if not local_files:
            return {
                "error": "Could not fetch any of the given JS file(s) to analyze.",
                "fetch_errors": fetch_errors,
            }

        for subcmd, sink in (("urls", all_urls), ("secrets", all_secrets)):
            try:
                proc = _run_cmd_with_heartbeat(
                    [binary, subcmd, *local_files], timeout=45, emit=emit,
                    label=f"jsluice {subcmd} ({len(local_files)} file(s))"
                )
            except subprocess.TimeoutExpired:
                continue
            except Exception:
                return {"error": "jsluice execution failed"}
            for line in (proc.stdout or "").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, dict):
                    sink.append(rec)

    # Normalize into the same shape extract_and_store_artifacts/record_finding
    # already know how to read from other recon tools, rather than a
    # jsluice-specific schema nothing downstream understands.
    new_endpoints = []
    for rec in all_urls:
        u = rec.get("url") or rec.get("path") or rec.get("endpoint")
        if u and str(u).strip() and str(u) not in new_endpoints:
            new_endpoints.append(str(u).strip())

    secrets_exposed = []
    for rec in all_secrets:
        data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
        value = data.get("key") or data.get("secret") or data.get("value") or data.get("token")
        secrets_exposed.append({
            "kind": rec.get("kind") or rec.get("type") or "secret",
            "value": value,
            "raw": rec if not value else None,  # keep the full record only when we couldn't pull a clean value out of it
        })

    if new_endpoints and hasattr(target, "state"):
        try:
            update_from_spider(target, endpoints=new_endpoints)
        except Exception:
            pass

    return {
        "files_analyzed": len(fetched),
        "fetched_urls": fetched,
        "fetch_errors": fetch_errors or None,
        "new_endpoints_found": len(new_endpoints),
        "new_endpoints": new_endpoints[:50],
        "secrets_found": len(secrets_exposed),
        "secrets_exposed": secrets_exposed[:25],
        "note": (
            "jsluice's exact JSON field names can vary by version — if 'secrets_exposed' entries "
            "show up with raw!=null instead of a clean value, the raw record is still there to "
            "read manually; the field-name guesses here (data.key/secret/value/token) cover the "
            "common cases but haven't been verified against every jsluice release."
        ) if all_secrets else None,
    }
