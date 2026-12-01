"""
hellhound/core/tools/web_probes.py

Active web / API surface probes, extracted from agent.py as one cohesive band
(they share WAF/CORS/GraphQL helpers, so they move together):

  - wafbuster          detect WAF/protection in front of the target
  - exmap              map fingerprinted tech/versions to CVEs
  - surface_auditor    audit the mapped attack surface
  - cors_checker       CORS misconfiguration probing
  - graphql_probe      GraphQL schema/introspection + injection probing
  - waf_evasion_probe  encoding-level WAF-bypass mutations

Shared leaf helpers come from tool_shared; timeline/state helpers from
hellhound.memory.investigation. The one agent.py helper these need,
_effective_spider_intel, is reached through a lazy wrapper so there's no import
cycle (agent.py imports this module; this module imports agent only at call
time). agent.py re-imports the six executors + _looks_waf_blocked, so
TOOL_REGISTRY and the one other call site resolve unchanged.
"""

import os
import re
import json
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, quote

import requests

from hellhound.core.tasks import Target, save_target
from hellhound.core.ai_utils import load_config
from hellhound.core.tool_shared import _bounded_request, _target_auth_options
from hellhound.memory.investigation import (
    record_timeline as _record_timeline,
    merge_state_list as _merge_state_list,
)


def _effective_spider_intel(target: "Target", explicit: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Lazy passthrough to agent._effective_spider_intel (stays in agent.py) —
    imported at call time to avoid an import cycle."""
    from hellhound.core.agent import _effective_spider_intel as _f
    return _f(target, explicit)


def _execute_wafbuster(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    from hellhound.core.engine import HellhoundEngine
    url = args.get("url") or target.name
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    # Was calling run_single() with no `options` kwarg at all — WAFbuster.py
    # (and every module like it) unconditionally calls
    # http_utils.apply_session_config(session, options) near the top of
    # run(), which crashed on options=None (AttributeError on the first
    # .get()), caught by the module's own broad except-and-log-nothing-
    # useful block. Net effect: wafbuster silently no-op'd on every call
    # through the chat box — confirmed independently while wiring auth
    # through here, not a hypothetical. Passing a real opts dict (even an
    # empty one) fixes that outright; it also now carries the captured
    # session same as the other four wrappers below.
    opts = {"spider_intel": _effective_spider_intel(target)}
    opts.update(_target_auth_options(target))
    engine = HellhoundEngine()
    try:
        res = engine.run_single("wafbuster", url, options=opts, emit=emit)

        # wafbuster's "data.waf"/"data.tech_stack" never got persisted
        # anywhere before this -- every single call re-detected the same
        # WAF/tech fingerprint from scratch and generate_hypotheses had no
        # way to see it either (this target's "technologies" only ever got
        # populated by httpx, never by this tool, even when wafbuster was
        # the one that actually identified the stack). Mirror both into
        # target.state the same way update_from_httpx already does for
        # httpx's own tech detections.
        try:
            data = res.get("data") if isinstance(res, dict) else None
            if isinstance(data, dict) and hasattr(target, "state") and isinstance(target.state, dict):
                detected_waf = data.get("waf") or []
                detected_tech = data.get("tech_stack") or []
                if detected_tech:
                    update_from_httpx(target, [], detected_tech)
                if detected_waf:
                    added = _merge_state_list(target, "waf_detected", detected_waf)
                    if added:
                        _record_timeline(target, f"WAFbuster detected {added} WAF/protection signature(s): {', '.join(detected_waf)}.")
                if detected_tech or detected_waf:
                    save_target(target)
        except Exception:
            pass  # best-effort persistence; never break the actual WAF check result over this

        # Intelligence layer: a rule-based "a WAF exists" result is only half the
        # job — turn the fingerprint into ACTIONABLE, WAF-specific guidance the AI
        # brain can act on. Reuse stealth's WAF→tactics table (same one the
        # `stealth` tool uses) so a detected Cloudflare/Akamai/Imperva/etc. comes
        # back with the coherent browser-header set and the specific tactics
        # (pacing, header-order, encoding) that make authorised test traffic get
        # through, instead of leaving the model to guess what the WAF implies.
        out = {"url": url, "result": res}
        try:
            waf_names = []
            if hasattr(target, "state") and isinstance(target.state, dict):
                waf_names = list(target.state.get("waf_detected") or [])
            if not waf_names and isinstance(res, dict):
                waf_names = ((res.get("data") or {}).get("waf")) or []
            if waf_names:
                from hellhound.core import stealth as _stealth
                prof = _stealth.waf_evasion_profile(waf_names)
                if prof.get("matched_wafs") or prof.get("notes"):
                    out["waf_evasion_intel"] = {
                        "detected": waf_names,
                        "matched_profiles": prof.get("matched_wafs"),
                        "recommended_headers": prof.get("headers"),
                        "tactics": prof.get("notes"),
                    }
                    out["actionable_note"] = (
                        "A WAF is present — don't just note it. Apply the recommended_headers (coherent "
                        "browser set) via the `stealth` tool on your curl/sqlmap/fuzz calls so legit test "
                        "traffic isn't dropped before the payload is even evaluated, and if a SPECIFIC payload "
                        "gets blocked use waf_evasion_probe (encoding/case mutations). The tactics above are "
                        "the per-WAF levers for this exact family.")
        except Exception:
            pass  # evasion intel is additive; never break the WAF result over it
        return out
    except Exception as e:
        return {"url": url, "error": f"WAF check error: {e}"}


def _execute_exmap(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """Version -> known-CVE mapper. Takes the tech already fingerprinted on the
    target (httpx / wafbuster / spider), and for every component that carries a
    version looks up matching CVEs from NVD and cross-references the LOCAL
    exploit DBs — `searchsploit` (ExploitDB, always) and optionally
    `msfconsole` (Metasploit module search) — to flag which CVEs are
    *weaponized* (public exploit / MSF module exists). Pure intel: it never
    sends a packet to the target, so it's safe even under 'no active
    exploitation' RoE. Was fully built but never wired to a tool until now."""
    from hellhound.core.engine import HellhoundEngine

    # Tech list: an explicit arg wins; otherwise use everything fingerprinted
    # so far (target.state["technologies"] is the canonical bucket httpx /
    # wafbuster feed, e.g. "nginx/1.18.0", "Apache 2.4.41", "jQuery 3.4.1").
    techs: List[str] = []
    explicit = args.get("tech_stack")
    if isinstance(explicit, str):
        techs = [t.strip() for t in re.split(r"[,\n]+", explicit) if t.strip()]
    elif isinstance(explicit, list):
        techs = [str(t).strip() for t in explicit if str(t).strip()]
    if not techs and hasattr(target, "state") and isinstance(target.state, dict):
        techs = [str(t) for t in (target.state.get("technologies") or []) if t]

    if not techs:
        return {
            "status": "no_tech",
            "note": "cve_map needs at least one fingerprinted technology (ideally with a version). "
                    "Run httpx / wafbuster / spider first to fingerprint the stack, then call cve_map again.",
        }

    # ExploitDB/MSF are suppressed for version-less components (too noisy), so
    # warn — don't block — when nothing carries a version.
    has_version = any(re.search(r"\d+\.\d+", t) for t in techs)

    spider_intel = _effective_spider_intel(target)
    spider_intel["tech_stack"] = techs

    cfg = load_config()
    tool_keys = cfg.get("tool_api_keys", {}) if isinstance(cfg.get("tool_api_keys"), dict) else {}
    api_keys = cfg.get("api_keys", {}) if isinstance(cfg.get("api_keys"), dict) else {}
    nvd_key = tool_keys.get("nvd") or api_keys.get("nvd") or os.environ.get("NVD_API_KEY", "")

    opts = {
        "spider_intel": spider_intel,
        "nvd_api_key": nvd_key,
        # msfconsole startup is ~10-30s PER component, so it's opt-in; searchsploit
        # (fast, local) runs unconditionally and covers weaponization for most
        # web tech. The model can pass use_msf=true for Metasploit correlation.
        "use_msf": bool(args.get("use_msf", False)),
        "min_evidence": int(args.get("min_evidence", 40)),
    }
    opts.update(_target_auth_options(target))

    engine = HellhoundEngine()
    try:
        res = engine.run_single("exmap", target.name, options=opts, emit=emit)
    except Exception as e:
        return {"error": f"cve_map error: {e}"}

    intel = res.get("intel", {}) if isinstance(res, dict) else {}
    cves = intel.get("cves", []) or []
    exploits = intel.get("exploits", []) or []
    msf = intel.get("metasploit_modules", []) or []

    # Persist CVE intel so generate_hypotheses / loot can see it later.
    try:
        if cves and hasattr(target, "state") and isinstance(target.state, dict):
            existing = {c.get("id") for c in (target.state.get("cves") or []) if isinstance(c, dict)}
            fresh = [c for c in cves if isinstance(c, dict) and c.get("id") not in existing]
            if fresh:
                target.state.setdefault("cves", []).extend(fresh)
                weap = len([c for c in fresh if c.get("weaponized")])
                _record_timeline(target, f"Exmap mapped {len(fresh)} CVE(s) to fingerprinted tech ({weap} weaponized).")
                save_target(target)
    except Exception:
        pass  # best-effort persistence; never break the CVE result over it

    summary: Dict[str, Any] = {
        "status": "success",
        "cves_found": len(cves),
        "weaponized": len([c for c in cves if isinstance(c, dict) and c.get("weaponized")]),
        "exploitdb_hits": len(exploits),
        "metasploit_modules": msf[:20],
        "risk_score": intel.get("risk_score", 0),
        "tools_available": intel.get("tools_available", {}),
        "cves": cves[:25],
        "exploits": exploits[:25],
    }
    if not has_version:
        summary["note"] = ("No versioned tech was available — ExploitDB/MSF lookups were skipped "
                           "(too noisy without a version). Fingerprint versions (httpx/wafbuster) "
                           "for weaponized CVE mapping.")
    return summary


def _execute_surface_auditor(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    from hellhound.core.engine import HellhoundEngine
    url = args.get("url") or target.name
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    spider_intel = _effective_spider_intel(target, args.get("spider_intel"))
    opts = {"spider_intel": spider_intel}
    # Hand over this session's own port_scan (naabu) results, if any --
    # SurfaceAuditor's port check reuses them instead of re-probing the
    # same small port list with a raw socket connect right after a real
    # scanner already covered it.
    known_open_ports = target.state.get("open_ports") if hasattr(target, "state") and isinstance(target.state, dict) else None
    if known_open_ports:
        opts["known_open_ports"] = known_open_ports
    opts.update(_target_auth_options(target))
    engine = HellhoundEngine()
    try:
        res = engine.run_single("surface_auditor", url, options=opts, emit=emit)
        return {
            "url": url,
            "result": res
        }
    except Exception as e:
        return {"url": url, "error": f"Surface auditor error: {e}"}


# Surface intelligence for CORS target selection. A CORS misconfig only MATTERS
# on an endpoint that returns sensitive data a cross-origin attacker would want
# to read, and that the browser would send credentials to — i.e. a JSON/data API,
# ideally an authenticated one. Testing a login page, the HTML homepage, or a CSS
# file for CORS is wasted effort and noise. These heuristics score a discovered
# endpoint for CORS-relevance so the right targets are prioritised instead of the
# tool blindly sweeping every URL rule-based. (Seen in the wild: the agent kept
# running cors_checker against /api/profile / the account page instead of the
# JSON data endpoint where the credentialed bug actually lived.)
_CORS_DATA_PATH = re.compile(
    r"(/api/|/v\d+/|/graphql|/rest/|account|profile|/me\b|user|data|export|download|"
    r"balance|order|invoice|transaction|settings|wallet|key|token|secret|session|"
    r"cart|basket|message|notification|admin|report|search|feed)", re.I)
_CORS_SKIP_ASSET = re.compile(r"\.(js|css|png|jpe?g|gif|svg|woff2?|ttf|eot|ico|map|webp|pdf|mp4)(\?|$)", re.I)
_CORS_SKIP_PAGE = re.compile(r"(/login|/register|/signup|/logout|/static/|/assets/|/css/|/js/|/images?/|favicon|robots\.txt|sitemap)", re.I)


def _cors_worthiness(url: str, content_type: str = "", authenticated: bool = False):
    """Score an endpoint 0..100 for how worth CORS-testing it is, with reasons."""
    path = urlparse(url).path if "://" in url else url
    if _CORS_SKIP_ASSET.search(url) or _CORS_SKIP_PAGE.search(path):
        return 0, []
    score = 0
    reasons = []
    ct = (content_type or "").lower()
    if "json" in ct or "javascript" in ct and "api" in url.lower():
        score += 50; reasons.append("returns JSON/data")
    elif ct and "html" in ct:
        score += 5  # an HTML page can still carry data, but it's a weak CORS target
    if _CORS_DATA_PATH.search(path):
        score += 35; reasons.append("data/API-shaped path")
    if authenticated:
        score += 20; reasons.append("credentialed (session attached)")
    return score, reasons


def _data_endpoints_from_surface(target: Target, limit: int = 20):
    """
    Pick the endpoints most worth CORS-testing from everything discovered so far
    — real responses in curl_evidence_log (where we know the Content-Type and
    whether a session rode along) first, then spider/known endpoints by path
    shape. Returns [{url, score, reason}], best first.
    """
    cand = {}
    if hasattr(target, "state") and isinstance(target.state, dict):
        for e in reversed(target.state.get("curl_evidence_log") or []):
            url = e.get("url")
            if not url or url in cand:
                continue
            raw = str(e.get("raw") or "")
            m = re.search(r"(?im)^content-type:\s*([^\r\n]+)", raw)
            ct = m.group(1) if m else ""
            authed = bool(e.get("req_cookies")) or "authorization" in raw.lower()[:1500]
            score, reasons = _cors_worthiness(url, ct, authed)
            if score > 0:
                cand[url] = {"url": url, "score": score, "reason": ", ".join(reasons) or "data-shaped"}
    # spider / known endpoints (path heuristics only — no observed content-type)
    si = _effective_spider_intel(target, None) or {}
    for ep in (si.get("endpoints") or []):
        url = ep if isinstance(ep, str) else (ep.get("url") if isinstance(ep, dict) else None)
        if not url or url in cand:
            continue
        score, reasons = _cors_worthiness(url)
        if score > 0:
            cand[url] = {"url": url, "score": score, "reason": ", ".join(reasons) or "data-shaped path"}
    return sorted(cand.values(), key=lambda c: -c["score"])[:limit]


def _execute_cors_checker(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    from hellhound.core.engine import HellhoundEngine
    url = args.get("url") or target.name
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    spider_intel = dict(_effective_spider_intel(target, args.get("spider_intel")) or {})

    # Intelligence layer: identify the endpoints actually worth CORS-testing
    # (JSON/data, ideally authenticated) and make sure CORSbuster tests THEM,
    # not just whatever single URL was passed. They're merged into the endpoint
    # list the engine sweeps, and surfaced back so the model knows where the real
    # CORS exposure is instead of guessing.
    smart_targets = _data_endpoints_from_surface(target)
    if smart_targets:
        existing = list(spider_intel.get("endpoints") or [])
        existing_urls = {e if isinstance(e, str) else (e.get("url") if isinstance(e, dict) else None) for e in existing}
        for st in smart_targets:
            if st["url"] not in existing_urls:
                existing.append(st["url"])
        spider_intel["endpoints"] = existing

    opts = {"spider_intel": spider_intel}
    opts.update(_target_auth_options(target))
    engine = HellhoundEngine()
    try:
        res = engine.run_single("corsbuster", url, options=opts, emit=emit)
        _mirror_cors_evidence(res, target)
        out = {"url": url, "result": res}
        if smart_targets:
            out["smart_cors_targets"] = smart_targets[:10]
            out["targeting_note"] = (
                "CORS only matters where sensitive data is returned to a credentialed cross-origin request. "
                "Prioritised the data/API endpoints above (JSON responses / data-shaped paths / authenticated) "
                "rather than sweeping every page. If CORSbuster found nothing, re-test the top smart target "
                "directly with an attacker Origin header (and the victim's session) and diff the ACAO/ACAC.")
        return out
    except Exception as e:
        return {"url": url, "error": f"CORS check error: {e}"}


def _mirror_cors_evidence(res: Dict[str, Any], target: Target) -> None:
    """
    CORSbuster makes its own HTTP requests via a raw requests.Session(),
    bypassing _execute_curl/run_terminal_command entirely -- so its probes
    never reached target.state['curl_evidence_log'], and record_finding's
    evidence lookup (_lookup_curl_evidence, URL-substring match only) would
    instead silently attach whatever UNRELATED earlier curl happened to hit
    the same URL. That's worse than no evidence: a real finding ends up
    backed by a request/response that doesn't actually demonstrate it (e.g.
    a plain authenticated GET with no Origin header standing in as "proof"
    of an origin-reflection bypass). Mirroring each confirmed finding's own
    captured request/response here, timestamped at probe time, makes it the
    newest entry for that URL -- which _lookup_curl_evidence's recency-first
    match then picks correctly.
    """
    try:
        if not hasattr(target, "state") or not isinstance(target.state, dict):
            return
        findings = ((res or {}).get("intel") or {}).get("cors_vulnerabilities") or []
        if not findings:
            return
        evidence_log = target.state.setdefault("curl_evidence_log", [])
        for f in findings:
            url = f.get("url")
            payload = f.get("payload")
            if not url or not payload:
                continue
            status = f.get("status_code")
            resp_headers = f.get("response_headers") or {}
            method = (f.get("repro_data") or {}).get("method", "OPTIONS")
            status_line = f"HTTP/1.1 {status} " + ("OK" if status and status < 400 else "") if status else "(no response captured)"
            headers_block = "\n".join(f"{k}: {v}" for k, v in resp_headers.items())
            raw_evidence = (
                f"$ curl -s -X {method} \"{url}\" -H \"Origin: {payload}\"\n\n"
                f"{status_line}\n{headers_block}"
            )
            evidence_log.append({
                "url": url,
                "method": method,
                "origin_sent": payload,
                "status": status,
                "raw": raw_evidence,
                "ts": datetime.now(timezone.utc).isoformat(),
                "source": "cors_checker",
            })
        if len(evidence_log) > 40:
            del evidence_log[: len(evidence_log) - 40]
    except Exception:
        pass


# GraphQL operations that are high-value the moment introspection exposes them:
# state-changing/privileged mutations and queries that return sensitive data.
# A rule-based "GraphQL is exposed" result isn't actionable — the AI brain needs
# to know WHICH operation to attack (can a low-priv user call deleteUser? is
# there SQLi in a filter arg? does getUser leak passwords?).
# A clearly destructive/privileged VERB, or a SENSITIVE NOUN, in an operation
# name. A mutation is flagged if it's destructive OR touches a sensitive noun; a
# query only on a sensitive noun — so generic state-changers like addReview /
# updateProfile aren't noise, but deleteUser / updateUserRole / getUser are.
_GQL_DESTRUCTIVE_VERB = re.compile(
    r"delete|remove|drop|destroy|revoke|disable|ban\b|deactivat|refund|transfer|payout|grant|promote|reset", re.I)
_GQL_SENSITIVE_NOUN = re.compile(
    r"user|admin|role|permission|privileg|password|passwd|credential|token|secret|apikey|api_key|"
    r"account|payment|billing|invoice|order|ssn|email|impersonat|session|auth|key\b|wallet|balance", re.I)


def _flag_graphql_risks(schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flag the sensitive/dangerous operations in an introspected schema.
    `schema` = {"queries": [names], "mutations": [{"name":.., "args":[..]}]}."""
    risks = []
    for m in (schema.get("mutations") or []):
        name = m.get("name") if isinstance(m, dict) else str(m)
        if not name:
            continue
        destructive = bool(_GQL_DESTRUCTIVE_VERB.search(name))
        sensitive = bool(_GQL_SENSITIVE_NOUN.search(name))
        if destructive or sensitive:
            risks.append({"operation": name, "type": "mutation",
                          "args": (m.get("args") if isinstance(m, dict) else None),
                          "why": ("destructive/privileged mutation — test for broken authorization (can a "
                                  "low-priv or anonymous caller invoke it?) and injection in its arguments")})
    for q in (schema.get("queries") or []):
        name = q if isinstance(q, str) else (q.get("name") if isinstance(q, dict) else None)
        if name and _GQL_SENSITIVE_NOUN.search(name):
            risks.append({"operation": name, "type": "query",
                          "why": "query over sensitive data — test whether it returns other users'/privileged "
                                 "data (IDOR/BOLA) or is injectable via its filter args"})
    return risks


def _fetch_graphql_schema(url: str, target: Target) -> Optional[Dict[str, Any]]:
    """Send a targeted introspection query and return the query/mutation operation
    names (+ mutation arg names). Best-effort; returns None if introspection is off
    or the endpoint doesn't answer. Issues no destructive traffic — read-only."""
    q = ("{__schema{queryType{fields{name}} mutationType{fields{name args{name}}}}}")
    try:
        auth = _target_auth_options(target)
        r = _bounded_request(lambda: requests.post(
            url, json={"query": q},
            headers={"Content-Type": "application/json", **auth.get("auth_headers", {})},
            cookies=auth.get("auth_cookies") or None, timeout=10, verify=False))
        if r is None or r.status_code != 200 or "__schema" not in (r.text or ""):
            return None
        data = (r.json() or {}).get("data", {}).get("__schema", {})
        queries = [f.get("name") for f in ((data.get("queryType") or {}).get("fields") or []) if f.get("name")]
        mutations = [{"name": f.get("name"), "args": [a.get("name") for a in (f.get("args") or []) if a.get("name")]}
                     for f in ((data.get("mutationType") or {}).get("fields") or []) if f.get("name")]
        if not queries and not mutations:
            return None
        return {"queries": queries, "mutations": mutations}
    except Exception:
        return None


def _execute_graphql_probe(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    from hellhound.core.engine import HellhoundEngine
    url = args.get("url") or target.name
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"

    spider_intel = _effective_spider_intel(target, args.get("spider_intel"))
    opts = {"spider_intel": spider_intel}
    opts.update(_target_auth_options(target))
    engine = HellhoundEngine()
    try:
        res = engine.run_single("graphql", url, options=opts, emit=emit)
        out = {"url": url, "result": res}
        # Intelligence: if a GraphQL endpoint is live with introspection open,
        # pull the schema and surface the DANGEROUS operations to attack, instead
        # of stopping at "GraphQL is exposed".
        try:
            discovered = ((res or {}).get("intel") or {}).get("endpoints") or []
            gql_url = discovered[0] if discovered else url
            if isinstance(gql_url, dict):
                gql_url = gql_url.get("url") or url
            schema = _fetch_graphql_schema(str(gql_url), target)
            if schema:
                risks = _flag_graphql_risks(schema)
                out["introspection_enabled"] = True
                out["operation_counts"] = {"queries": len(schema.get("queries") or []),
                                           "mutations": len(schema.get("mutations") or [])}
                if risks:
                    out["sensitive_operations"] = risks[:25]
                    out["graphql_note"] = (
                        "Introspection is OPEN and exposes sensitive operations (above). This is itself an "
                        "info-disclosure finding, and each listed op is a lead: test the mutations for broken "
                        "authorization (call them as a low-priv/anonymous user) and the args of both for "
                        "injection/IDOR. Craft the queries with curl and verify_finding before recording.")
                    if emit and hasattr(emit, "warn"):
                        emit.warn(f"[graphql] introspection open — {len(risks)} sensitive operation(s): "
                                  f"{', '.join(r['operation'] for r in risks[:6])}")
        except Exception:
            pass  # intelligence layer is additive; never break the base result
        return out
    except Exception as e:
        return {"url": url, "error": f"GraphQL check error: {e}"}





def _waf_mutations(payload: str, payload_type: str) -> List[Dict[str, str]]:
    import urllib.parse as _up

    muts: List[Dict[str, str]] = [{"name": "baseline (unmutated)", "value": payload}]

    # 1. Single URL-encoding of the whole payload.
    muts.append({"name": "url_encode_once", "value": _up.quote(payload, safe="")})
    # 2. Double URL-encoding — classic WAF bypass since many WAFs decode once.
    muts.append({"name": "url_encode_twice", "value": _up.quote(_up.quote(payload, safe=""), safe="")})
    # 3. Alternating case on every alphabetic character.
    muts.append({"name": "case_alternate", "value": "".join(
        c.upper() if i % 2 == 0 else c.lower() for i, c in enumerate(payload)
    )})
    # 4. Spaces -> URL-encoded tab (%09) — some regex-based WAFs key on a
    #    literal space between keywords and miss other whitespace chars.
    if " " in payload:
        muts.append({"name": "space_to_tab", "value": payload.replace(" ", "%09")})
        muts.append({"name": "space_to_newline", "value": payload.replace(" ", "%0a")})
    # 5. Trailing null-byte — some older/legacy WAF rule engines stop
    #    matching at %00 even though the backend parser doesn't.
    muts.append({"name": "trailing_null_byte", "value": payload + "%00"})

    if payload_type == "sqli" or re.search(r'\b(union|select|or|and)\b', payload, re.I):
        # 6. Inline SQL comments splitting keywords — bypasses WAFs doing a
        #    literal substring match on "UNION SELECT" etc.
        def _inline_comment_sqli(p: str) -> str:
            return re.sub(
                r'\b(union|select|from|where|and|or|insert|update|delete)\b',
                lambda m: m.group(1)[:len(m.group(1)) // 2] + "/**/" + m.group(1)[len(m.group(1)) // 2:],
                p, flags=re.I,
            )
        muts.append({"name": "sql_inline_comment_split", "value": _inline_comment_sqli(payload)})
        # 7. Keyword case-mix specifically on SQL keywords (UnIoN SeLeCt).
        def _mixed_case_sqli(p: str) -> str:
            return re.sub(
                r'\b(union|select|from|where|and|or|insert|update|delete)\b',
                lambda m: "".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(m.group(1))),
                p, flags=re.I,
            )
        muts.append({"name": "sql_mixed_case_keywords", "value": _mixed_case_sqli(payload)})

    if payload_type == "xss" or re.search(r'<\s*script|on\w+\s*=', payload, re.I):
        # 8. HTML entity-encode angle brackets — browsers decode entities in
        #    attribute/text context; some WAFs only pattern-match raw '<'.
        muts.append({"name": "html_entity_angle_brackets", "value": payload.replace("<", "&lt;").replace(">", "&gt;")})
        # 9. Hex HTML entity encoding of angle brackets (a different
        #    encoding path than decimal entities — some filters miss it).
        muts.append({"name": "hex_html_entity_angle_brackets", "value": payload.replace("<", "&#x3C;").replace(">", "&#x3E;")})

    return muts


_WAF_BLOCK_PHRASES = (
    "blocked", "forbidden", "access denied", "request rejected", "security policy",
    "not acceptable", "attack detected", "malicious request", "waf", "firewall",
    "mod_security", "modsecurity", "incapsula", "cloudflare", "unauthorized activity",
    "your request has been blocked", "suspicious activity",
)


def _looks_waf_blocked(status_code: int, body: str) -> bool:
    if status_code in (403, 406, 429, 501):
        return True
    body_low = (body or "")[:2000].lower()
    return any(p in body_low for p in _WAF_BLOCK_PHRASES)


def _execute_waf_evasion_probe(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Given a payload that already got blocked (by a WAF, not by the app's
    own logic — confirm that distinction yourself before reaching for this),
    try a bounded, ordered list of well-known encoding/case/whitespace
    mutations against the SAME endpoint and stop at the first one that gets
    through. Returns every attempt tried so the model can see exactly what
    was blocked and what wasn't, instead of silently picking one. This does
    NOT confirm the underlying vuln still fires with the mutated payload —
    that still needs its own confirmation step (reflected in response,
    sqlmap, OOB callback, etc.) per the non-determinism/false-positive
    discipline every other tool in this file follows.
    """
    url = (args.get("url") or "").strip()
    payload = args.get("payload")
    if not url or not payload:
        return {"error": "waf_evasion_probe requires both 'url' and the 'payload' that already got blocked."}
    param = (args.get("param") or "test").strip()
    method = (args.get("method") or "GET").upper()
    payload_type = (args.get("payload_type") or "generic").strip().lower()

    auth_opts = _target_auth_options(target)
    headers = {"User-Agent": "Hellhound/1.0"}
    headers.update(auth_opts.get("auth_headers", {}))
    cookies = auth_opts.get("auth_cookies", {})

    mutations = _waf_mutations(str(payload), payload_type)[:9]  # hard cap — bounded, not a fuzzer
    attempts = []
    winning = None

    for mut in mutations:
        try:
            if method == "GET":
                sep = "&" if "?" in url else "?"
                probe_url = f"{url}{sep}{param}={mut['value']}"
                r = _bounded_request(lambda: requests.get(probe_url, headers=headers, cookies=cookies, timeout=10, verify=False, allow_redirects=False))
            else:
                probe_url = url
                headers_post = dict(headers)
                headers_post.setdefault("Content-Type", "application/x-www-form-urlencoded")
                r = _bounded_request(lambda: requests.request(method, probe_url, headers=headers_post, cookies=cookies,
                                      data=f"{param}={mut['value']}", timeout=10, verify=False, allow_redirects=False))
            blocked = _looks_waf_blocked(r.status_code, r.text)
            attempts.append({
                "mutation": mut["name"], "payload_sent": mut["value"],
                "status_code": r.status_code, "blocked": blocked,
            })
            if not blocked:
                winning = mut["name"]
                break
        except Exception as e:
            attempts.append({"mutation": mut["name"], "payload_sent": mut["value"], "error": str(e)})

    # Immediate cross-target lesson, same reasoning as dismiss_finding's and
    # record_finding's: a WAF bypass (or a confirmed dead end) is exactly
    # the kind of generalizable thing the NEXT target with a similar stack
    # should start with instead of re-discovering it from scratch — don't
    # wait on the end-of-session LLM mining pass for this.
    try:
        tech_sig = (list(target.state.get("technologies") or []) if hasattr(target, "state") and isinstance(target.state, dict) else []) + [payload_type]
        if winning:
            add_lesson(
                technique=f"WAF-evasion mutation '{winning}' got a {payload_type} payload past a blocking WAF/filter",
                outcome="worked",
                tech_signature=tech_sig,
                note=f"Baseline payload was blocked; '{winning}' encoding/case mutation got a non-blocked response.",
                target_name=target.name if target else "",
            )
        elif attempts:
            add_lesson(
                technique=f"Standard encoding/case/whitespace WAF-evasion mutations for {payload_type} payloads",
                outcome="failed",
                tech_signature=tech_sig,
                note="None of the tried mutations (" + ", ".join(a.get("mutation", "?") for a in attempts) + ") got past this WAF.",
                target_name=target.name if target else "",
            )
    except Exception:
        pass

    return {
        "url": url,
        "param": param,
        "method": method,
        "original_payload": payload,
        "attempts": attempts,
        "bypass_found": winning is not None,
        "winning_mutation": winning,
        "note": (
            "A mutation getting a non-blocked response means it got PAST the WAF — it does NOT by itself "
            "confirm the vulnerability still triggers. Re-verify impact with this exact mutated payload "
            "(reflection check, sqlmap_scan, OOB listener, etc.) before recording a finding."
            if winning else
            "None of the tried mutations got past this WAF. Consider a different injection point, a slower "
            "delivery path (out-of-band), or that this may not be bypassable with encoding-level tricks alone."
        ),
    }
