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
from typing import Any, Dict, List, Optional
import subprocess, json, os, re, time
import requests
from hellhound.core.tasks import Target
from hellhound.core.scope import is_in_scope, normalize_host
from hellhound.core.tool_shared import _find_binary, _run_cmd_with_heartbeat, _bounded_request, _target_auth_options
from hellhound.core.toolcheck import ensure_tool, get_binary_path, is_available, pick_available, install_hint
from hellhound.core.http_utils import merge_global_context, normalize_headers, normalize_cookies
from hellhound.core.ai_utils import load_config
from hellhound.memory import update_from_spider


def _flag_sensitive_endpoints(endpoints):
    """Return the discovered endpoints that look high-value (admin/delete/internal…)."""
    out = []
    for e in endpoints or []:
        u = e.get("url") if isinstance(e, dict) else (e if isinstance(e, str) else None)
        if u and _SENSITIVE_ENDPOINT_RE.search(u):
            out.append(u)
    # dedupe, keep order
    return list(dict.fromkeys(out))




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
                    u, headers=fetch_headers, cookies=fetch_cookies, timeout=15, verify=False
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
            except Exception as e:
                logger.warning(f"jsluice {subcmd} execution failed: {e}")
                continue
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
            save_target(target)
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


def _execute_js_miner(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    CAUGHT IN THE WILD (2026-10): the researcher asked for a tool that
    "goes to the target, gets the API/JS files, and extracts each of the
    endpoints from APIs or whatever endpoints he's getting from the JS
    file" — and pointed out that js_static_analysis (BlobUnpacker under
    the hood) is the wrong tool for that: BlobUnpacker exists to unpack
    exposed .map SOURCEMAP files, and only mines endpoints out of raw JS
    as a side effect of looking for a sourcemap reference — which (before
    a separate fix to BlobUnpacker.py this same round) got thrown away
    entirely whenever no sourcemap/secret happened to be present, which is
    the common case. js_miner is a genuinely separate, endpoint-focused
    tool: find every reachable JS file (script tags, SPA/webpack/Next.js
    chunks), fetch each one, and extract the API endpoint/route strings
    called from it. It does NOT touch sourcemaps or hunt for secrets —
    that's deliberately left to js_static_analysis/BlobUnpacker so the two
    tools keep answering different questions instead of duplicating each
    other.
    """
    from hellhound.core.engine import HellhoundEngine
    url = args.get("url") or target.name
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    spider_intel = args.get("spider_intel") or target.state.get("spider_intel", {})
    js_urls = args.get("js_urls")
    if isinstance(js_urls, str):
        js_urls = [u.strip() for u in js_urls.split(",") if u.strip()]

    opts = {"spider_intel": spider_intel, "js_urls": js_urls}
    opts.update(_target_auth_options(target))

    engine = HellhoundEngine()
    try:
        res = engine.run_single("js_miner", url, options=opts, emit=emit)
    except Exception as e:
        return {"url": url, "error": f"JSMiner error: {e}"}

    intel = res.get("intel", {}) if isinstance(res, dict) else {}
    endpoints = intel.get("endpoints", [])
    bundled_hits = list(intel.get("bundled_data", []) or [])

    # Also scan the MAIN PAGE HTML: framework state blobs (__NEXT_DATA__,
    # __INITIAL_STATE__, __APOLLO_STATE__, window.__INIT_PROFILE__, inline JSON)
    # that bundle a user's own — or OTHER users' — records live in the document,
    # not the JS chunks. This is where the real sensitive-data-exposure leaks are.
    inline_eps: List[Dict[str, Any]] = []
    try:
        from hellhound.core.js_intel import scan_bundled_data, summarize_bundled_hits, extract_inline_endpoints
        auth = _target_auth_options(target)
        r = _bounded_request(lambda: requests.get(
            url, headers={"User-Agent": "Hellhound/1.0", **auth.get("auth_headers", {})},
            cookies=auth.get("auth_cookies") or None, timeout=12, verify=False, allow_redirects=True))
        if r is not None and getattr(r, "text", None):
            bundled_hits.extend(scan_bundled_data(r.text, url))
            # INLINE-SCRIPT endpoints: templates whose ${placeholders} are filled by
            # onclick/call-site literals -> concrete, hittable URLs with a valid id a
            # path-guessing pass never finds. This is how the staged-files/<fileName>
            # SSRF sink (fileName fetched server-side) becomes reachable.
            inline_eps = extract_inline_endpoints(r.text, url)
    except Exception:
        summarize_bundled_hits = lambda h: ""  # noqa: E731

    # Feed discovered endpoints into the same spider-intel store every
    # other discovery tool writes to.
    endpoint_urls = [e.get("url") for e in endpoints if isinstance(e, dict) and e.get("url")]
    # Fold in the concrete inline-script endpoints (real URLs with a valid id).
    _inline_concrete = [e.get("url") for e in inline_eps if e.get("url")]
    endpoint_urls.extend(u for u in _inline_concrete if u not in endpoint_urls)
    if endpoint_urls and hasattr(target, "state"):
        try:
            update_from_spider(target, endpoints=endpoint_urls)
        except Exception:
            pass
    # Flag a server-fetched path/file parameter from an inline endpoint as an
    # SSRF/LFI candidate so hypothesis generation and gf_patterns pick it up — a
    # `fileName`/`path`/`url`/`file` segment that the server resolves is the classic
    # staged-files sink that reaches cloud metadata.
    if inline_eps and hasattr(target, "state") and isinstance(target.state, dict):
        _sig = target.state.setdefault("param_signals", [])
        _sink_re = re.compile(r"(file|path|url|uri|dest|redirect|template|doc|load|fetch|resource|name)", re.I)
        _already = {s.get("param") for s in _sig if isinstance(s, dict)}
        for e in inline_eps:
            for p in (e.get("params") or []):
                if _sink_re.search(p) and p not in _already:
                    _already.add(p)
                    _sig.append({"param": p, "signal": "server-fetched path/file param (SSRF/LFI candidate)",
                                 "source": "inline_js", "example": e.get("url") or e.get("template")})
        _eps_state = target.state.setdefault("endpoints", [])
        for u in _inline_concrete:
            if u not in _eps_state:
                _eps_state.append(u)
    # Persist high-signal bundled secrets (JWTs/api keys) into the secrets
    # store so the artifact ledger and reporting pick them up.
    if bundled_hits and hasattr(target, "state") and isinstance(target.state, dict):
        secs = target.state.setdefault("secrets", [])
        for h in bundled_hits:
            if h.get("type") in ("jwt", "api_key") and h.get("sample") and h["sample"] not in secs:
                secs.append(h["sample"])
    try:
        save_target(target)
    except Exception:
        pass

    high_bundled = [h for h in bundled_hits if h.get("severity") == "high"]
    if high_bundled and emit and hasattr(emit, "info"):
        try:
            emit.info(summarize_bundled_hits(bundled_hits))
        except Exception:
            pass

    # Intelligence: flag the high-value endpoints among what was extracted so the
    # brain acts on the admin/delete/internal path instead of scanning a flat list
    # (an unprotected admin panel whose unpredictable URL is disclosed in the JS is
    # a classic — the path IS the finding).
    sensitive_eps = _flag_sensitive_endpoints(endpoints)
    if sensitive_eps and emit and hasattr(emit, "warn"):
        emit.warn(f"[js_miner] HIGH-VALUE endpoint(s) disclosed in JS: {', '.join(sensitive_eps[:6])}")

    return {
        "url": url,
        "js_files_found": intel.get("js_files_found", 0),
        "js_files_scanned": intel.get("js_files_scanned", 0),
        "fetch_errors": intel.get("fetch_errors", 0),
        "endpoints_found": len(endpoints),
        "endpoints": endpoints[:100],
        "sensitive_endpoints": sensitive_eps[:20] or None,
        "sensitive_endpoints_note": (
            "These paths were disclosed in the client-side JS and look high-value (admin/delete/internal/"
            "secret). Go hit them directly — an unprotected admin panel or user-management action reachable "
            "at a URL only revealed in JS is itself a broken-access-control finding." if sensitive_eps else None),
        "graphql_operations": intel.get("graphql_operations", []),
        "bundled_data_leaks": bundled_hits[:40],
        "bundled_data_summary": summarize_bundled_hits(bundled_hits) if bundled_hits else None,
        "note": (
            "No JS files were reachable to mine — if JS is known to exist, try passing 'js_urls' "
            "explicitly, or run spider/katana first so this can pick up already-discovered .js URLs."
        ) if not endpoints and not intel.get("js_files_scanned") and not bundled_hits else None,
    }

