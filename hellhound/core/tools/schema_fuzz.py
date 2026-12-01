"""
hellhound/core/tools/schema_fuzz.py

Schema-driven BOLA / mass-assignment fuzzing — extracted from agent.py.

Consumes the endpoint/param table spider.py's probe_openapi() (and ordinary
crawling) already builds into target.state["spider_intel"] instead of asking the
model to guess endpoints blind. Two checks, each capped and signal-gated rather
than blasting every endpoint:

  BOLA (horizontal privilege escalation): endpoints with a numeric ID in the path
  or an id-like query param get ONE adjacent-ID mutation tried (id+1 / id-1) with
  the SAME session, comparing against the baseline.

  Mass assignment: POST/PUT/PATCH endpoints with known body params get a single
  request carrying the legitimate params PLUS a batch of common privilege/financial
  fields the client was never supposed to be able to set, checking whether the
  server echoes/accepts them.

Both only ever report a SIGNAL for the model to confirm — consistent with the
non-determinism/false-positive discipline, this tool does not call record_finding
itself.

agent.py re-imports _execute_schema_fuzz from here, so there's no import cycle
(agent imports this module; this module lazily imports the one agent helper it
needs, _flatten_json_dict, at call time).
"""

import re
from typing import Any, Dict, List
from urllib.parse import urlparse, urlunparse, parse_qsl

import requests

from hellhound.core.tasks import Target
from hellhound.core.tool_shared import _bounded_request, _target_auth_options

_ID_PATH_RE = re.compile(r'^\d+$')
_UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.I)
_ID_PARAM_NAME_RE = re.compile(r'(^id$|_id$|^uid$|^uuid$)', re.I)

# Leaf field names (case-insensitive, last path segment of a flattened JSON
# key) worth diffing between a BOLA baseline and mutated-ID response. A
# difference in one of THESE specifically is real evidence the mutated ID
# returned a different identity's data — unlike a raw whole-body diff, which
# flips on a timestamp or CSRF token with zero relation to whose data it is.
_BOLA_IDENTITY_FIELDS = frozenset({
    "email", "useremail", "user_email", "username", "user_name", "name",
    "fullname", "full_name", "firstname", "first_name", "lastname",
    "last_name", "displayname", "display_name", "phone", "phonenumber",
    "phone_number", "address", "accountid", "account_id", "userid",
    "user_id", "ssn", "dob", "dateofbirth",
})

_MASS_ASSIGNMENT_FIELDS: Dict[str, Any] = {
    "role": "admin", "isAdmin": True, "is_admin": True, "admin": True,
    "permissions": ["admin"], "privilege": "admin", "account_type": "admin",
    "verified": True, "is_verified": True, "premium": True,
    "balance": 999999, "price": 0, "discount": 100, "approved": True,
}


def _execute_schema_fuzz(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    from hellhound.core.agent import _flatten_json_dict

    spider_intel = args.get("spider_intel") or target.state.get("spider_intel", {}) or {}
    endpoints = spider_intel.get("endpoints", []) if isinstance(spider_intel, dict) else []
    if not endpoints:
        return {"error": "No endpoints in spider_intel yet — run 'spider' first so this has a param table to work from."}

    max_checks = max(1, min(int(args.get("max_checks", 8) or 8), 15))  # bounded — not a blind fuzzer
    checks_do = (args.get("checks") or "bola,mass_assignment").lower()

    auth_opts = _target_auth_options(target)
    headers = {"User-Agent": "Hellhound/1.0"}
    headers.update(auth_opts.get("auth_headers", {}))
    cookies = auth_opts.get("auth_cookies", {})

    bola_results = []
    mass_assignment_results = []

    # ---- BOLA: adjacent-ID swap on endpoints with a path/query ID ----
    if "bola" in checks_do:
        bola_candidates = []
        for ep in endpoints:
            url = ep.get("url", "")
            if not url:
                continue
            try:
                parsed = urlparse(url)
            except Exception:
                continue
            segs = parsed.path.split("/")
            found = False
            for i, seg in enumerate(segs):
                if _ID_PATH_RE.match(seg):
                    try:
                        orig_int = int(seg)
                    except Exception:
                        continue
                    mutated_int = orig_int + 1 if orig_int < 10 ** 9 else orig_int - 1
                    new_segs = list(segs)
                    new_segs[i] = str(mutated_int)
                    mutated_url = urlunparse((parsed.scheme, parsed.netloc, "/".join(new_segs), parsed.params, parsed.query, parsed.fragment))
                    bola_candidates.append({"url": url, "mutated_url": mutated_url, "method": ep.get("method", "GET"), "kind": "path_numeric_id"})
                    found = True
                    break
                if _UUID_RE.match(seg):
                    # Can't guess a valid adjacent UUID — flag as needing a
                    # manually-supplied second ID rather than silently skip.
                    bola_candidates.append({"url": url, "mutated_url": None, "method": ep.get("method", "GET"), "kind": "path_uuid_unguessable"})
                    found = True
                    break
            if not found and parsed.query:
                for pname, pval in parse_qsl(parsed.query):
                    if _ID_PARAM_NAME_RE.search(pname) and pval.strip():
                        if _ID_PATH_RE.match(pval.strip()):
                            mutated_val = str(int(pval) + 1)
                            mutated_url = url.replace(f"{pname}={pval}", f"{pname}={mutated_val}")
                            bola_candidates.append({"url": url, "mutated_url": mutated_url, "method": ep.get("method", "GET"), "kind": f"query_param_id ({pname})"})
                        else:
                            bola_candidates.append({"url": url, "mutated_url": None, "method": ep.get("method", "GET"), "kind": f"query_param_id_unguessable ({pname})"})
                        break

        for cand in bola_candidates[:max_checks]:
            if not cand["mutated_url"]:
                bola_results.append({**cand, "tested": False, "note": "No numeric ID to mutate automatically — try this one manually with a second known object ID (e.g. another test account)."})
                continue
            try:
                r_base = _bounded_request(lambda: requests.request(cand["method"], cand["url"], headers=headers, cookies=cookies, timeout=10, verify=False, allow_redirects=False))
                r_mut = _bounded_request(lambda: requests.request(cand["method"], cand["mutated_url"], headers=headers, cookies=cookies, timeout=10, verify=False, allow_redirects=False))
                raw_diff = (
                    r_mut.status_code == 200
                    and r_base.status_code == 200
                    and len(r_mut.text or "") > 20
                    and r_mut.text != r_base.text
                )

                # Raw body-diff alone is noisy — a timestamp, nonce, or CSRF
                # token embedded anywhere in the page flips `text != text`
                # even when the object is identical, which is exactly why
                # this was "possible_bola" with a manual-confirm caveat
                # rather than something closer to proof. Where both
                # responses parse as JSON, diff identity-revealing fields
                # specifically (email, username, name, phone, account ids)
                # instead of the whole blob — if those differ between the
                # SAME session's baseline and mutated-ID response, that's a
                # much stronger signal the mutated ID actually belongs to a
                # different real identity, not noise elsewhere in the body.
                identity_diff: Dict[str, List[Any]] = {}
                confirmation_level = "weak"
                if raw_diff:
                    try:
                        base_json = r_base.json()
                        mut_json = r_mut.json()
                        base_flat = _flatten_json_dict(base_json) if isinstance(base_json, (dict, list)) else {}
                        mut_flat = _flatten_json_dict(mut_json) if isinstance(mut_json, (dict, list)) else {}
                        for fk, fv in mut_flat.items():
                            leaf = fk.split(".")[-1].split("[")[0].lower()
                            if leaf in _BOLA_IDENTITY_FIELDS:
                                base_v = base_flat.get(fk)
                                if base_v is not None and fv is not None and base_v != fv and str(fv).strip():
                                    identity_diff[fk] = [base_v, fv]
                        if identity_diff:
                            confirmation_level = "strong"
                    except Exception:
                        pass  # non-JSON or unparseable response — fall back to the raw body-diff signal below

                suspicious = raw_diff
                if suspicious and confirmation_level == "strong":
                    note = (
                        f"STRONG signal: identity-revealing field(s) {list(identity_diff.keys())} actually "
                        f"differ between YOUR session's baseline response and the mutated-ID response "
                        f"(e.g. {next(iter(identity_diff.values()))}) — this is real evidence the mutated ID "
                        f"returned a DIFFERENT identity's data, not just incidental body noise (timestamps, "
                        f"nonces, CSRF tokens). Still confirm the mutated ID genuinely belongs to someone else "
                        f"(not a second resource of your own) before recording a finding."
                    )
                elif suspicious:
                    note = (
                        "WEAK signal: mutated ID returned 200 with a different body using the SAME session, but "
                        "no identity-revealing field could be diffed (non-JSON response, or no "
                        "email/username/name/id-type field present) — this could just as easily be a timestamp, "
                        "nonce, or CSRF token changing. Manually confirm the returned object actually belongs to "
                        "a different user/account before recording a finding."
                    )
                else:
                    note = "No signal — same status/body pattern, or mutated ID was rejected."

                bola_results.append({
                    **cand, "tested": True,
                    "baseline_status": r_base.status_code, "mutated_status": r_mut.status_code,
                    "baseline_body_len": len(r_base.text or ""), "mutated_body_len": len(r_mut.text or ""),
                    "possible_bola": suspicious,
                    "confirmation_level": confirmation_level if suspicious else None,
                    "identity_fields_diff": identity_diff or None,
                    "note": note,
                })
            except Exception as e:
                bola_results.append({**cand, "tested": False, "error": str(e)})

    # ---- Mass assignment: inject extra privileged fields into one write ----
    if "mass_assignment" in checks_do:
        ma_candidates = [
            ep for ep in endpoints
            if ep.get("method", "GET").upper() in ("POST", "PUT", "PATCH")
            and (ep.get("params") or ep.get("params_detail"))
        ][:max_checks]

        for ep in ma_candidates:
            url = ep.get("url", "")
            method = ep.get("method", "POST").upper()
            legit_params = ep.get("params") or []
            body = {p: "test" for p in legit_params if p}
            body.update(_MASS_ASSIGNMENT_FIELDS)
            try:
                r = _bounded_request(lambda: requests.request(method, url, headers={**headers, "Content-Type": "application/json"},
                                      cookies=cookies, json=body, timeout=10, verify=False, allow_redirects=False))
                accepted_fields = []
                if r.status_code in (200, 201, 202, 204):
                    try:
                        resp_json = r.json()
                        flat = _flatten_json_dict(resp_json) if isinstance(resp_json, (dict, list)) else {}
                        for extra_field in _MASS_ASSIGNMENT_FIELDS:
                            for fk, fv in flat.items():
                                if fk.split(".")[-1].lower() == extra_field.lower() and fv == _MASS_ASSIGNMENT_FIELDS[extra_field]:
                                    accepted_fields.append(extra_field)
                    except Exception:
                        pass
                mass_assignment_results.append({
                    "url": url, "method": method, "status_code": r.status_code,
                    "injected_fields": list(_MASS_ASSIGNMENT_FIELDS.keys()),
                    "fields_echoed_back_as_sent": accepted_fields,
                    "possible_mass_assignment": bool(accepted_fields) or r.status_code in (200, 201, 202),
                    "note": (
                        f"Response echoed back {accepted_fields} exactly as injected — strong signal the server "
                        f"bound these client-supplied fields directly. Confirm by checking actual effect (does a "
                        f"follow-up GET on this object show the privilege/balance change?) before recording."
                        if accepted_fields else
                        f"Got {r.status_code} without validation rejecting the extra fields by name — body didn't "
                        f"clearly echo them though. Weaker signal; check manually whether any field actually took effect."
                        if r.status_code in (200, 201, 202) else
                        "Request was rejected — no mass-assignment signal here."
                    ),
                })
            except Exception as e:
                mass_assignment_results.append({"url": url, "method": method, "error": str(e)})

    return {
        "bola": bola_results,
        "mass_assignment": mass_assignment_results,
        "summary": (
            f"BOLA: {sum(1 for b in bola_results if b.get('possible_bola'))} suspicious / {len(bola_results)} tested. "
            f"Mass assignment: {sum(1 for m in mass_assignment_results if m.get('possible_mass_assignment'))} suspicious / {len(mass_assignment_results)} tested."
        ),
    }
