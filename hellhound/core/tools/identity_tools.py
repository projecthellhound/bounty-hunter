"""
hellhound/core/tools/identity_tools.py

Multi-identity / differential access-testing tools, extracted from agent.py as a
cohesive group (they share the JSON-diff helpers):

  - capture_identity   snapshot a logged-in session's identity for later reuse
  - swap_session       re-issue a request under a different captured identity
                       (horizontal access-control / IDOR testing)
  - race_test          fire N concurrent copies of a request (race conditions)
  - response_diff      structured diff of two responses (field-level)

Shared leaf helpers come from tool_shared; the two agent.py helpers these need
(_cookies_for_browser_seed and _execute_curl) are reached through lazy wrappers so
there's no import cycle. agent.py re-imports the four executors, so TOOL_REGISTRY
resolves unchanged.
"""

import json
import time
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

from hellhound.core.tasks import Target, save_target
from hellhound.core.tool_shared import _target_auth_options


def _cookies_for_browser_seed(target: "Target", cookies_override: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Lazy passthrough to agent._cookies_for_browser_seed (stays in agent.py)."""
    from hellhound.core.agent import _cookies_for_browser_seed as _f
    return _f(target, cookies_override)


def _execute_curl(args: Dict[str, Any], target: "Target", emit: Any) -> Dict[str, Any]:
    """Lazy passthrough to agent._execute_curl (stays in agent.py)."""
    from hellhound.core.agent import _execute_curl as _f
    return _f(args, target, emit)


def _execute_capture_identity(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Snapshots a named identity's session material (cookies + auth token)
    into target.state["identities"][name] for later recall via
    swap_session. This is the first half of the two-account primitive
    IDOR/BAC testing needs — without it, the agent only ever has ONE
    live session at a time (whatever curl/spider last auto-attached from
    target.state["cookies"]/["auth_token"]), so there's no way to compare
    "what the attacker sees" against "what the victim sees" without
    manually juggling raw cookie strings in every tool call.

    Typical flow: log in as one identity (via curl/browser_control, which
    update target.state["cookies"]/["auth_token"] as a side effect the
    normal way), THEN call capture_identity("victim") to snapshot that
    into a named slot before logging in as someone else and overwriting
    the active session. Explicit cookies/auth_token args let the model
    capture an identity without it ever being the "active" session at
    all (e.g. from a session already seen in curl_evidence_log).

    BROWSER BRIDGE: pass `from_browser_session` (a browser_control
    `session` name, e.g. "victim") to pull cookies straight from that
    LIVE Playwright context instead — for when a login only ever
    happened through browser_control (a JS-driven multi-step flow curl
    can't follow) and never touched curl/target.state["cookies"] at all.
    This is the other half of the bridge swap_session completes (see its
    docstring): capture_identity can PULL FROM a named browser session,
    and swap_session can PUSH INTO one, so the same captured identity is
    usable from curl, spider, AND the browser without logging in twice.

    Local-only (reads/writes target.state + optionally an already-running
    local browser context), no network traffic to the TARGET — exempt
    from the network scope gate the same way record_finding/set_target/
    manage_scope are (see execute_tool_call's bypass list).
    """
    name = str(args.get("name") or "").strip().lower()
    if not name:
        return {"error": "capture_identity needs 'name' (e.g. 'victim', 'attacker', 'anonymous', 'admin')."}
    if not target or not hasattr(target, "state") or not isinstance(target.state, dict):
        return {"error": "No active target to capture an identity against."}

    cookies = args.get("cookies")
    auth_token = args.get("auth_token")
    from_browser_session = str(args.get("from_browser_session") or "").strip()

    if not cookies and not auth_token and from_browser_session:
        try:
            from hellhound.core import browser_control
            target_prefix = target.name if (target and target.name) else "default"
            key = f"{target_prefix}::{from_browser_session}"
            browser_result = browser_control.run_browser_action(key, "get_cookies", {}, timeout=15)
        except Exception as e:
            return {"error": f"Failed to read cookies from browser_control session '{from_browser_session}': {e}"}
        if browser_result.get("status") != "success":
            return {"error": f"Could not read browser session '{from_browser_session}': {browser_result.get('error', 'unknown error')}"}
        raw_cookies = browser_result.get("cookies") or []
        cookies = {c.get("name"): c.get("value") for c in raw_cookies if isinstance(c, dict) and c.get("name") and c.get("value") is not None} or None
        if not cookies:
            return {
                "error": (
                    f"browser_control session '{from_browser_session}' has no cookies yet — log in through "
                    f"that session first (browser_control(session='{from_browser_session}', action='goto'/'fill'/'click', ...))."
                )
            }

    if not cookies and not auth_token:
        # No explicit material given -- snapshot whatever is CURRENTLY
        # active (the normal "just logged in as X" case).
        cookies = target.state.get("cookies") or target.state.get("session_cookie")
        auth_token = target.state.get("auth_token")
        if not cookies and not auth_token:
            return {
                "error": (
                    "No active session to capture (no cookies/auth_token currently set on this target, "
                    "and none passed explicitly). Log in as this identity first, or pass cookies/auth_token "
                    "directly if you already have them from a captured login response, or "
                    "from_browser_session=<name> to pull from a live browser_control session."
                )
            }

    identities = target.state.setdefault("identities", {})
    identities[name] = {
        "cookies": cookies,
        "auth_token": auth_token,
        "label": args.get("label") or "",
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        save_target(target)
    except Exception as e:
        return {"error": f"Captured identity but failed to persist it: {e}"}

    if emit and hasattr(emit, "success"):
        emit.success(f"[✓] Identity '{name}' captured ({'cookies' if cookies else ''}{' + ' if cookies and auth_token else ''}{'auth token' if auth_token else ''}).")

    return {
        "status": "captured",
        "name": name,
        "has_cookies": bool(cookies),
        "has_auth_token": bool(auth_token),
        "known_identities": sorted(identities.keys()),
        "note": "Call swap_session(name) to make this identity the active one for subsequent curl/spider/other tool calls.",
    }


def _execute_swap_session(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Makes a previously-captured identity (see capture_identity) the
    ACTIVE session — curl/spider/etc. auto-attach target.state["cookies"]/
    ["auth_token"] exactly like they already do for the normal single-
    session case, so no other tool needs to change at all to support
    multi-identity testing. name="anonymous" (or any identity captured
    with explicitly empty cookies/auth_token) clears the active session
    entirely, for testing unauthenticated access.

    BROWSER BRIDGE: if a browser_control session with THE SAME NAME is
    already open for this target (e.g. the model already ran
    browser_control(session="victim", action="goto", ...) earlier),
    this also seeds that live browser context's cookie jar with the
    identity's cookies — best-effort, and deliberately only for a
    session that's ALREADY open. It never launches a new browser
    context just because swap_session was called (swap_session is a
    fast, local, no-network state write; spinning up a real Playwright
    browser as a silent side effect of every call would change that
    cost profile). A FRESH, not-yet-open browser session doesn't need
    this bridge at all — swap_session already updates
    target.state["cookies"] to this identity's cookies, and
    _execute_browser_control's existing default-session goto-time seed
    (_cookies_for_browser_seed(target) with no override) reads exactly
    that, so a plain browser_control(action="goto") right after
    swap_session already opens pre-authenticated as the right identity.
    This bridge covers the other order: a NAMED browser session was
    opened and logged into FIRST, and swap_session is now bringing it
    back in sync after curl/spider sent requests under a different
    identity in between.

    Local-only, no network traffic to the TARGET -- same scope-gate
    exemption as capture_identity.
    """
    name = str(args.get("name") or "").strip().lower()
    if not name:
        return {"error": "swap_session needs 'name' — one of the identities captured via capture_identity."}
    if not target or not hasattr(target, "state") or not isinstance(target.state, dict):
        return {"error": "No active target to swap sessions on."}

    identities = target.state.get("identities") or {}
    if name == "anonymous" and name not in identities:
        # Special-cased even without an explicit capture_identity("anonymous")
        # call -- "test as nobody" is common enough to not require a priming step.
        target.state["cookies"] = None
        target.state["auth_token"] = None
        target.state["active_identity"] = "anonymous"
        try:
            save_target(target)
        except Exception as e:
            return {"error": f"Failed to persist session swap: {e}"}
        if emit and hasattr(emit, "success"):
            emit.success("[✓] Swapped to 'anonymous' — no cookies/auth token will be auto-attached to subsequent requests.")
        return {"status": "swapped", "name": "anonymous", "note": "Subsequent curl/spider calls carry no session material unless explicitly passed."}

    identity = identities.get(name)
    if not identity or not isinstance(identity, dict):
        return {
            "error": f"No identity named '{name}' has been captured on this target yet.",
            "known_identities": sorted(k for k in identities.keys()) if isinstance(identities, dict) else [],
            "note": "Call capture_identity(name) after logging in as that identity first, or pass name='anonymous' to test unauthenticated.",
        }

    target.state["cookies"] = identity.get("cookies")
    target.state["auth_token"] = identity.get("auth_token")
    target.state["active_identity"] = name
    try:
        save_target(target)
    except Exception as e:
        return {"error": f"Failed to persist session swap: {e}"}

    # Browser bridge, push half: if a browser_control session named
    # EXACTLY `name` is already open for this target, refresh its cookie
    # jar with this identity's current cookies too. Deliberately checked
    # via list_sessions first and never creates a new browser context —
    # see this function's docstring for why swap_session must stay a
    # fast, local, no-new-process state write.
    browser_session_synced = False
    if identity.get("cookies"):
        try:
            from hellhound.core import browser_control
            target_prefix = target.name if (target and target.name) else "default"
            open_sessions = browser_control.list_sessions(target_prefix)
            open_ids = {s.get("session_id") for s in (open_sessions.get("sessions") or []) if isinstance(s, dict)}
            if name in open_ids:
                seed_cookies = _cookies_for_browser_seed(target, cookies_override=identity.get("cookies"))
                if seed_cookies:
                    seed_result = browser_control.seed_session_cookies(f"{target_prefix}::{name}", seed_cookies, timeout=15)
                    browser_session_synced = seed_result.get("status") == "success"
        except Exception:
            pass  # best-effort — never block the actual swap over this

    if emit and hasattr(emit, "success"):
        emit.success(f"[✓] Swapped active session to identity '{name}' — curl/spider/etc. now auto-attach this identity's cookies/auth token." + (" Also refreshed the matching open browser session." if browser_session_synced else ""))

    result = {
        "status": "swapped",
        "name": name,
        "has_cookies": bool(identity.get("cookies")),
        "has_auth_token": bool(identity.get("auth_token")),
        "browser_session_synced": browser_session_synced,
        "note": (
            f"To also drive this identity in the browser, call browser_control(session='{name}', action='goto', ...) "
            f"— a session named exactly '{name}' auto-seeds from this identity's cookies on its first goto."
        ),
    }
    # If this identity was marked stale earlier (a request under it came back
    # 401/redirect-to-login and auto-relogin never revived it), warn now rather
    # than let the agent run a whole cross-account test on a dead session and
    # misread the uniform 401s as "not vulnerable".
    if identity.get("stale"):
        result["stale_warning"] = (
            f"HEADS UP: identity '{name}' was flagged STALE ({identity.get('stale_reason') or 'session died earlier'}). "
            f"Its stored cookies/token likely no longer authenticate. Re-capture it (log in as '{name}' again, then "
            f"capture_identity(name='{name}', ...)) before relying on it — otherwise requests under it will 401 and "
            f"look like 'no access' when it's really 'dead session'."
        )
    return result


_RESPDIFF_MISSING = object()  # sentinel: a JSON key present on one side, absent on the other


def _json_field_diff(a: Any, b: Any, path: str = "", out: Optional[List[Dict[str, Any]]] = None, cap: int = 60) -> List[Dict[str, Any]]:
    """Recursive structural diff of two JSON-ish values. Returns a flat list
    of {path, baseline, test} changes — 'which field differs', the signal
    that actually matters for access-control/IDOR/mass-assignment work
    (e.g. role: "user" -> "admin"). Bounded by `cap` so a huge array of
    differences can't blow up the result."""
    if out is None:
        out = []
    if len(out) >= cap:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in list(dict.fromkeys(list(a.keys()) + list(b.keys()))):
            if len(out) >= cap:
                break
            _json_field_diff(a.get(k, _RESPDIFF_MISSING), b.get(k, _RESPDIFF_MISSING),
                             f"{path}.{k}" if path else str(k), out, cap)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append({"path": path or "(root)", "baseline": f"<list len {len(a)}>", "test": f"<list len {len(b)}>"})
        for i in range(min(len(a), len(b))):
            if len(out) >= cap:
                break
            _json_field_diff(a[i], b[i], f"{path}[{i}]", out, cap)
    else:
        if a is not b and a != b:
            out.append({
                "path": path or "(root)",
                "baseline": "<absent>" if a is _RESPDIFF_MISSING else a,
                "test": "<absent>" if b is _RESPDIFF_MISSING else b,
            })
    return out


def _try_json(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:
        return _RESPDIFF_MISSING


_RACE_MAX_COUNT = 50  # hard cap: a controlled burst for a race test, never a DoS


def _execute_race_test(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Fire N identical requests at the SAME endpoint as close to simultaneously
    as possible (barrier-synchronized) to probe for race conditions / TOCTOU
    logic flaws — the limit-overrun / double-spend / coupon-reuse class that a
    one-request-at-a-time tool can't surface. Reports the outcome distribution
    and, when a `state_url` is given, GETs it before and after the burst and
    diffs it (reusing response_diff's field-diff) to show whether state
    actually over-mutated (e.g. balance dropped by 3× a single transfer).

    It does NOT record a finding — it's a signal-gatherer; confirm with the
    state diff / success count and then verify_finding + record_finding. The
    burst is hard-capped at 50 requests (a race test, not a stress/DoS tool).
    Scope-gated like every network tool; a `state_url` must hit the same host.
    """
    url = (args.get("url") or "").strip()
    if not url:
        return {"error": "race_test needs 'url' — the endpoint whose single-use action you want to race "
                         "(e.g. redeem coupon, withdraw, transfer, apply credit)."}
    method = (args.get("method") or "POST").upper()
    try:
        count = int(args.get("count", 20))
    except Exception:
        count = 20
    count = max(2, min(_RACE_MAX_COUNT, count))
    success_marker = args.get("success_marker")
    state_url = (args.get("state_url") or "").strip()

    # Scope: the dispatcher gated `url`; re-check it + state_url here (defense
    # in depth) and require same host, exactly like response_diff/verify_finding.
    host_of = lambda u: normalize_host(u if u.startswith(("http://", "https://")) else f"https://{u}")[0]
    if state_url and host_of(state_url) and host_of(url) and host_of(state_url) != host_of(url):
        return {"error": f"state_url host ('{host_of(state_url)}') differs from the race target "
                         f"('{host_of(url)}') — they must be the same host. Refusing."}
    if target and target.scope_rules and target.scope_rules.in_scope:
        for u in [url] + ([state_url] if state_url else []):
            allowed, reason = is_in_scope(u, target.scope_rules)
            if not allowed:
                return {"error": f"SCOPE_VIOLATION: {reason}", "target": u, "blocked": True}

    auth = _target_auth_options(target) if not args.get("isolate") else {}
    headers = {"User-Agent": "Hellhound/1.0"}
    headers.update(auth.get("auth_headers", {}))
    if isinstance(args.get("headers"), dict):
        headers.update(args["headers"])
    cookies = dict(auth.get("auth_cookies", {}))
    if isinstance(args.get("cookies"), dict):
        cookies.update(args["cookies"])
    json_payload = args.get("json") if isinstance(args.get("json"), (dict, list)) else None
    data_payload = args.get("body") if args.get("body") is not None else args.get("data")

    def _get_state(u):
        try:
            r = requests.get(u, headers=headers, cookies=cookies or None, timeout=10, verify=False, allow_redirects=False)
            return {"status": r.status_code, "body": r.text[:4000]}
        except Exception as e:
            return {"error": str(e)}

    state_before = _get_state(state_url) if state_url else None

    # Barrier-synchronized burst: every worker blocks until all are ready, then
    # releases together — the requests hit the wire within a sub-millisecond
    # window, widening the odds of landing inside a check-then-act race.
    results: List[Optional[Dict[str, Any]]] = [None] * count
    barrier = threading.Barrier(count)

    def _worker(i: int):
        try:
            barrier.wait(timeout=15)
        except threading.BrokenBarrierError:
            results[i] = {"error": "barrier_broken"}
            return
        t0 = time.monotonic()
        try:
            if json_payload is not None:
                r = requests.request(method, url, headers=headers, cookies=cookies or None, json=json_payload, timeout=15, verify=False, allow_redirects=False)
            else:
                r = requests.request(method, url, headers=headers, cookies=cookies or None, data=data_payload, timeout=15, verify=False, allow_redirects=False)
            results[i] = {"status": r.status_code, "length": len(r.content), "body": (r.text or "")[:1500], "ms": round((time.monotonic() - t0) * 1000, 1)}
        except Exception as e:
            results[i] = {"error": f"{type(e).__name__}: {e}"}

    threads = [threading.Thread(target=_worker, args=(i,), daemon=True) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    state_after = _get_state(state_url) if state_url else None

    # ── Analysis ──
    ok = [r for r in results if isinstance(r, dict) and "status" in r]
    errs = [r for r in results if isinstance(r, dict) and r.get("error")]
    status_dist: Dict[str, int] = {}
    for r in ok:
        status_dist[str(r["status"])] = status_dist.get(str(r["status"]), 0) + 1
    n_2xx = sum(1 for r in ok if 200 <= int(r["status"]) < 300)
    n_marker = None
    if success_marker:
        n_marker = sum(1 for r in ok if success_marker in (r.get("body") or ""))

    state_delta = None
    if state_before and state_after and "body" in state_before and "body" in state_after:
        b_json, a_json = _try_json(state_before["body"]), _try_json(state_after["body"])
        if b_json is not _RESPDIFF_MISSING and a_json is not _RESPDIFF_MISSING:
            state_delta = _json_field_diff(b_json, a_json)
        else:
            state_delta = ("changed" if state_before["body"] != state_after["body"] else "unchanged")

    # ── Verdict (advisory — never records) ──
    successes = n_marker if n_marker is not None else n_2xx
    strong_state = isinstance(state_delta, list) and len(state_delta) > 0
    if successes > 1:
        verdict = (f"POSSIBLE RACE — {successes} request(s) succeeded"
                   + (f" (matched success_marker {success_marker!r})" if n_marker is not None else " (HTTP 2xx)")
                   + f" out of {count} fired simultaneously. If this action is supposed to succeed only ONCE "
                     "(redeem/withdraw/transfer/apply), that's the race. Confirm the state actually "
                     "over-mutated, then verify_finding + record_finding.")
    elif strong_state:
        verdict = (f"POSSIBLE RACE — only {successes} response(s) looked successful, but the state at "
                   f"{state_url} changed across the burst: {state_delta[:5]}. Check whether it moved more "
                   "than a single request should have.")
    else:
        verdict = (f"No obvious race — {successes} successful response(s) out of {count}; the server likely "
                   "serialized the requests (locking/idempotency). A tighter single-packet technique or a "
                   "wider window might still win, but this run shows no over-application.")

    return {
        "status": "success",
        "url": url,
        "fired": count,
        "status_distribution": status_dist,
        "successful_responses": successes,
        "errors": len(errs),
        "success_marker_hits": n_marker,
        "state_before": state_before,
        "state_after": state_after,
        "state_delta": state_delta,
        "sample_responses": ok[:6],
        "verdict": verdict,
    }


def _execute_response_diff(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Fire a BASELINE request and a TEST request, then surface exactly how the
    two responses differ: status, body length, which JSON fields changed
    (recursively, by path), and a bounded line-level diff for non-JSON
    bodies. This is the mechanical backbone for access-control / IDOR /
    mass-assignment testing — "the test response differs from baseline ONLY
    in the `role` field (user -> admin)" is the signal a human researcher
    eyeballs, computed deterministically instead of guessed from a wall of
    JSON. It deliberately does NOT assert a vulnerability (that's
    verify_finding's job, and record_finding's gate after that) — it just
    reports the delta honestly, including "no difference at all", which is
    itself the answer to a lot of false-positive IDOR claims.

    Both sides run through _execute_curl, so each inherits the exact same
    auto-attach/isolation/evidence-capture behavior as any curl call. The
    two sides MUST resolve to the same host — a diff across two different
    hosts is meaningless, and (per AGENTS.md) must never be a way to reach
    an unvalidated second target: every resolved URL is re-checked against
    the configured scope rules here before any request fires.
    """
    shared_url = (args.get("url") or "").strip()
    shared_method = str(args.get("method") or "GET").upper()
    baseline_spec = dict(args.get("baseline")) if isinstance(args.get("baseline"), dict) else {}
    test_spec = dict(args.get("test")) if isinstance(args.get("test"), dict) else {}
    # Convenience: baseline_identity/test_identity at the top level map onto the
    # per-side 'identity' field, so the dead-simple IDOR call is
    # response_diff(url=..., baseline_identity="victim", test_identity="attacker").
    if args.get("baseline_identity"):
        baseline_spec.setdefault("identity", args["baseline_identity"])
    if args.get("test_identity"):
        test_spec.setdefault("identity", args["test_identity"])

    def _resolve_identity(name):
        """Resolve a captured identity's cookies + auth token from the store."""
        ids = target.state.get("identities", {}) if (target and isinstance(getattr(target, "state", None), dict)) else {}
        rec = ids.get(name) if isinstance(ids, dict) else None
        if not isinstance(rec, dict):
            return None  # not captured
        return rec.get("cookies") or {}, rec.get("auth_token") or ""

    # Validate any named identities up front so the researcher gets a clear
    # "capture it first" instead of a silently-wrong same-session diff.
    for side_name, spec in (("baseline", baseline_spec), ("test", test_spec)):
        ident = spec.get("identity")
        if ident and _resolve_identity(ident) is None:
            captured = list((target.state.get("identities") or {}).keys()) if target and isinstance(target.state, dict) else []
            return {"error": f"{side_name} identity '{ident}' isn't captured — capture it first with "
                             f"capture_identity(name='{ident}', ...). Captured so far: {captured or 'none'}."}

    def _side_url(spec):
        return (spec.get("url") or shared_url or "").strip()

    b_url, t_url = _side_url(baseline_spec), _side_url(test_spec)
    if not b_url or not t_url:
        return {"error": "response_diff needs a URL for each side — pass a shared 'url' and/or per-side "
                         "'baseline'/'test' objects each with their own 'url'. The common IDOR shape is one "
                         "shared 'url' with different 'cookies' per side (victim vs attacker identity)."}

    # Same-host enforcement + explicit per-side scope check (defense in depth:
    # the dispatcher's generic gate only inspects the top-level 'url', so a
    # per-side override could otherwise slip past it).
    b_host, _ = normalize_host(b_url if b_url.startswith(("http://", "https://")) else f"https://{b_url}")
    t_host, _ = normalize_host(t_url if t_url.startswith(("http://", "https://")) else f"https://{t_url}")
    if b_host and t_host and b_host != t_host:
        return {"error": f"baseline host ('{b_host}') and test host ('{t_host}') differ — a response diff "
                         f"must compare the SAME endpoint under two conditions (identity, parameter value), "
                         f"not two different hosts. Refusing rather than silently testing a second target."}
    if target and target.scope_rules and target.scope_rules.in_scope:
        for u in (b_url, t_url):
            allowed, reason = is_in_scope(u, target.scope_rules)
            if not allowed:
                return {"error": f"SCOPE_VIOLATION: {reason}", "target": u, "blocked": True}

    def _build_curl_args(spec, side_url):
        cookies = spec.get("cookies")
        headers = spec.get("headers")
        isolate = bool(spec.get("isolate", args.get("isolate", False)))
        # Per-side identity: ride ONLY this captured identity's session on this
        # side. Passing its (non-empty) cookies explicitly suppresses the active
        # session's auto-attach, and isolate=True is belt-and-suspenders — this
        # is what makes a real cross-account IDOR diff instead of accidentally
        # testing the same session on both sides (the exact trap hit on the lab).
        ident = spec.get("identity")
        if ident:
            resolved = _resolve_identity(ident)
            if resolved is not None:
                ic, itok = resolved
                if ic:
                    cookies = ic
                if itok:
                    headers = dict(headers or {})
                    headers.setdefault("Authorization", f"Bearer {itok}")
                isolate = True
        return {
            "url": side_url,
            "method": str(spec.get("method") or shared_method).upper(),
            "headers": headers,
            "cookies": cookies,
            "json": spec.get("json"),
            "body": spec.get("body"),
            "isolate": isolate,
        }

    baseline_resp = _execute_curl(_build_curl_args(baseline_spec, b_url), target, emit)
    if isinstance(baseline_resp, dict) and baseline_resp.get("error"):
        return {"error": f"baseline request failed: {baseline_resp['error']}"}
    test_resp = _execute_curl(_build_curl_args(test_spec, t_url), target, emit)
    if isinstance(test_resp, dict) and test_resp.get("error"):
        return {"error": f"test request failed: {test_resp['error']}"}

    b_status = baseline_resp.get("status_code")
    t_status = test_resp.get("status_code")
    b_body = baseline_resp.get("body_preview") or ""
    t_body = test_resp.get("body_preview") or ""
    b_ctype = (baseline_resp.get("headers") or {}).get("Content-Type", "") or (baseline_resp.get("headers") or {}).get("content-type", "")
    t_ctype = (test_resp.get("headers") or {}).get("Content-Type", "") or (test_resp.get("headers") or {}).get("content-type", "")

    result: Dict[str, Any] = {
        "status": "success",
        "baseline": {"url": b_url, "status_code": b_status, "length": len(b_body), "content_type": b_ctype},
        "test": {"url": t_url, "status_code": t_status, "length": len(t_body), "content_type": t_ctype},
        "status_changed": b_status != t_status,
        "length_delta": len(t_body) - len(b_body),
    }

    b_json, t_json = _try_json(b_body), _try_json(t_body)
    both_json = b_json is not _RESPDIFF_MISSING and t_json is not _RESPDIFF_MISSING
    field_changes: List[Dict[str, Any]] = []
    if both_json:
        field_changes = _json_field_diff(b_json, t_json)
        result["diff_type"] = "json"
        result["field_changes"] = field_changes
        result["field_change_count"] = len(field_changes)
    else:
        max_lines = int(args.get("max_body_diff_lines", 60) or 60)
        line_diff = list(difflib.unified_diff(
            b_body.splitlines(), t_body.splitlines(),
            fromfile="baseline", tofile="test", lineterm=""))[: max_lines]
        result["diff_type"] = "text"
        result["body_line_diff"] = line_diff
        result["body_line_diff_truncated"] = len(line_diff) >= max_lines

    identical = (b_status == t_status) and (b_body == t_body)
    if identical:
        summary = ("Responses are IDENTICAL (same status, byte-identical body). For an IDOR/access-control "
                   "test this means the test condition made NO difference — strong evidence it is NOT a "
                   "cross-account bypass (either no auth gate at all, or the control change had no effect).")
    else:
        parts = [f"status {b_status} -> {t_status}" if b_status != t_status else f"status {b_status} (same)"]
        if result["length_delta"]:
            parts.append(f"body length {len(b_body)} -> {len(t_body)} ({result['length_delta']:+d} bytes)")
        if both_json:
            if field_changes:
                preview = ", ".join(
                    f"{c['path']}: {c['baseline']!r}->{c['test']!r}" for c in field_changes[:6])
                parts.append(f"{len(field_changes)} JSON field(s) changed: {preview}"
                             + (" ..." if len(field_changes) > 6 else ""))
            else:
                parts.append("JSON bodies parse but no field differs")
        summary = "Responses DIFFER — " + "; ".join(parts) + (
            ". A changed field under the TEST identity that holds another account's data (e.g. a different "
            "user_id, wallet, email) is the IDOR signal — confirm with verify_finding before recording.")
    result["summary"] = summary

    if emit and hasattr(emit, "tool_result"):
        pass  # the dispatcher already renders the result; nothing extra to print here
    return result
