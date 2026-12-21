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
hellhound/core/scope.py

Target-Scope Security Guard System.
Enforces strict in-scope / out-of-scope domain boundaries, wildcard evaluation,
path-level exclusions, and program rule / prohibited testing constraints.
"""

from dataclasses import dataclass, field, asdict
from typing import List, Tuple, Optional, Dict, Any
import ipaddress
import re
from urllib.parse import urlparse


_HOST_RE = re.compile(r"^(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")


def valid_scope_entry(entry: str) -> bool:
    """A scope entry must be a concrete host / domain / wildcard / IP / CIDR. Reject the
    everything-wildcard '*' and bare-TLD wildcards like '*.com' (too broad to authorise)."""
    e = (entry or "").strip().lower()
    if not e or e == "*":
        return False
    # IP or CIDR
    try:
        return ipaddress.ip_network(e, strict=True).prefixlen > 0
    except ValueError:
        pass
    if e.startswith("*."):
        rest = e[2:]
        if rest.count(".") < 1:   # '*.com' -> reject; '*.example.com' -> ok
            return False
    return bool(_HOST_RE.match(e))


# Standardized Disallowed Rule Flags
RULE_FLAGS = {
    "no-dos": ["dos", "denial of service", "ddos", "stress test", "volumetric"],
    "no-brute-force": ["brute force", "bruteforce", "credential stuffing", "password spraying", "hydra"],
    "no-automated-scanners": ["automated scanner", "automated scanning", "vulnerability scanner", "burp active scan", "zap active"],
    "no-rate-limit-testing": ["rate limit", "rate-limit", "rate limiting", "throttling"],
    "no-fuzzing": ["fuzzing", "fuzz", "payload fuzzing", "wordlist fuzzing"],
    "no-active-exploitation": ["active exploitation", "rce execution", "data destruction", "modifying data", "active exploit", "poc only", "poc-only"],
}

# Module Risk Classifications
MODULE_RISK_MAP = {
    "hydra": ["no-brute-force", "no-dos", "no-rate-limit-testing", "no-automated-scanners"],
    "subbrute": ["no-brute-force", "no-dos", "no-automated-scanners"],
    "fuzzhunter": ["no-fuzzing", "no-dos", "no-automated-scanners"],
    # exmap (cve_map) is NOT gated: it maps already-fingerprinted versions to
    # CVEs via NVD + local ExploitDB/Metasploit search and sends ZERO packets to
    # the target. It's passive intel (same class as subfinder/wayback), not
    # active exploitation, so it stays allowed even under 'no active
    # exploitation / PoC-only' RoE — knowing a version is vulnerable is recon,
    # not exploiting it.
    "bypass403": ["no-automated-scanners"],
    # nuclei -dast sends real payloads against every live param-bearing URL
    # it's handed — same risk class as fuzzhunter/hydra, not a passive lookup.
    "gaunucleisweep": ["no-fuzzing", "no-dos", "no-automated-scanners"],
    # nmap --script vuln,default is an active vulnerability-scanning sweep.
    "nmapservicescan": ["no-dos", "no-automated-scanners"],
    # Active, TARGET-HITTING discovery / fuzzing / scanning — the activity a
    # "no automated scanners touching the target, manual low-impact only, strict
    # RPS" program forbids. Tagged so disallowing no-automated-scanners /
    # no-fuzzing / no-brute-force at the scope gate actually BLOCKS them.
    # DELIBERATELY NOT tagged: passive, OSINT-only enumeration — subfinder,
    # subdomain_sweep (subfinder+dnsx), wayback_urls, otx_urls, urlscan_recon —
    # they query third-party sources / DNS and never send traffic to the target,
    # so they stay allowed even under these restrictions. Only tools that put
    # automated load ON the target's own infrastructure are listed here.
    "dnsbruteforce": ["no-brute-force", "no-automated-scanners"],
    "contentdiscovery": ["no-fuzzing", "no-brute-force", "no-automated-scanners"],
    "vhostfuzz": ["no-fuzzing", "no-automated-scanners"],
    "schemafuzzer": ["no-fuzzing", "no-automated-scanners"],
    "portscan": ["no-dos", "no-automated-scanners"],
    "takeoverscanner": ["no-automated-scanners"],
    "wpscanscan": ["no-automated-scanners"],
    "sqlmapscan": ["no-automated-scanners"],
    # nuclei templates / dalfox send real payloads at the target — same active
    # scanner class as gaunucleisweep. Blocked where automated scanning/fuzzing
    # is disallowed. (param_discover is deliberately NOT tagged: on a strict
    # program it self-downgrades to a gentle, capped built-in probe.)
    "nucleiscan": ["no-fuzzing", "no-dos", "no-automated-scanners"],
    "dalfoxscan": ["no-fuzzing", "no-automated-scanners"],
}


@dataclass
class ScopeRules:
    """
    Structured representation of engagement scope and rules.
    """
    in_scope: List[str] = field(default_factory=list)
    out_scope: List[str] = field(default_factory=list)
    disallowed: List[str] = field(default_factory=list)
    raw_text: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ScopeRules":
        if not isinstance(data, dict):
            return cls()
        for field_name in ("in_scope", "out_scope", "disallowed"):
            entries = data.get(field_name, [])
            if not isinstance(entries, list) or any(not isinstance(entry, str) for entry in entries):
                raise ValueError("Invalid scope list")
        return cls(
            in_scope=list(data.get("in_scope", [])),
            out_scope=list(data.get("out_scope", [])),
            disallowed=list(data.get("disallowed", [])),
            raw_text=str(data.get("raw_text", ""))
        )


def normalize_host(target: str) -> Tuple[str, str]:
    """Public wrapper around _normalize_host for callers outside this module."""
    return _normalize_host(target)


def _normalize_host(target: str) -> Tuple[str, str]:
    """
    Extracts the normalized hostname/domain and path from a target string.
    Supports URLs, hostname:port, raw domains, and IP addresses.
    """
    target = target.strip()
    if not target:
        return "", ""

    if any(c.isspace() or c in "\\@" for c in target):
        return "", ""
    try:
        parsed = urlparse(target if "://" in target else "https://" + target)
        if parsed.scheme not in ("http", "https") or parsed.port == 0:
            return "", ""
        hostname = (parsed.hostname or "").lower().rstrip(".")
        if not re.fullmatch(r"[a-z0-9*][a-z0-9.*:-]*", hostname) or ".." in hostname:
            return "", ""
        return hostname, parsed.path or "/"
    except ValueError:
        return "", ""


def _match_pattern(host: str, path: str, pattern: str) -> bool:
    """
    Checks if host and path match a scope pattern.
    Supports wildcards (*.example.com), IP ranges/CIDRs, and path prefixes.
    """
    pattern = pattern.strip().lower()
    if not pattern:
        return False

    pat_host, pat_path = _normalize_host(pattern)

    # 1. IP / CIDR check
    try:
        if "/" in pattern and not pattern.startswith("http"):
            net = ipaddress.ip_network(pattern, strict=False)
            target_ip = ipaddress.ip_address(host)
            return target_ip in net
    except Exception:
        pass

    # 2. Host matching (Wildcards and Subdomains)
    #    A bare pattern like "example.com" matches ONLY that exact host —
    #    NOT its subdomains. Scope is a legal/authorization boundary, not
    #    just a routing convenience: if a program lists the apex domain
    #    without a wildcard, testing "staging.example.com" or
    #    "admin.example.com" is out of scope unless the researcher (or the
    #    program's own scope text) explicitly adds "*.example.com".
    host_match = False
    if pat_host.startswith("*."):
        suffix = pat_host[2:]
        if host.endswith("." + suffix):
            host_match = True
    elif "*" in pat_host:
        return False
    else:
        if host == pat_host:
            host_match = True

    if not host_match:
        return False

    # 3. Path matching if pattern includes a specific path
    if pat_path and pat_path != "/":
        if not path.startswith(pat_path):
            return False

    return True


def is_in_scope(target: str, rules: Optional[ScopeRules]) -> Tuple[bool, str]:
    """
    Determines if a target is authorized for testing based on ScopeRules.
    Enforces deny-overrides-allow logic.

    Returns:
        (allowed: bool, reason: str)
    """
    if not rules or not rules.in_scope:
        return False, "No authorized scope configured"

    if any(not isinstance(e, str) or not valid_scope_entry(e)
           for e in rules.in_scope + rules.out_scope):
        return False, "Unsupported scope entry. Review authorization before continuing."
    host, path = _normalize_host(target)
    if not host or "*" in host:
        return False, f"Invalid target format: '{target}'"

    # Step 1: Out-of-Scope check (Deny overrides allow)
    for out_pat in rules.out_scope:
        # Preserve the legacy exclusion of the apex for wildcard denials.
        if _match_pattern(host, path, out_pat) or out_pat.strip().lower() == f"*.{host}":
            return False, f"Target '{target}' matches out-of-scope exclusion rule '{out_pat}'"

    for in_pat in rules.in_scope:
        if _match_pattern(host, path, in_pat):
            return True, f"Target '{target}' matches in-scope rule '{in_pat}'"
    return False, f"Target '{target}' is outside the authorized scope"


def check_module_against_rules(module_name: str, rules: Optional[ScopeRules]) -> Tuple[bool, str]:
    """
    Cross-references a vulnerability module's risk profile against program restriction flags.

    Returns:
        (allowed: bool, reason: str)
    """
    if not rules or not rules.disallowed:
        return True, "Module permitted"

    if "no-automated-scanners" in rules.disallowed:
        return False, "This program prohibits automated scanners"
    if "no-fuzzing" in rules.disallowed and module_name in ("content_discovery", "param_discover"):
        return False, "This program prohibits fuzzing"
    norm_name = module_name.lower().replace("_", "").replace("-", "")
    matching_mod = next((k for k in MODULE_RISK_MAP if k.replace("_", "") == norm_name), None)

    if matching_mod:
        risks = MODULE_RISK_MAP[matching_mod]
        for disallowed_flag in rules.disallowed:
            flag_norm = disallowed_flag.lower().strip()
            if flag_norm in risks:
                return False, f"Module '{module_name}' is prohibited by engagement rule: '{disallowed_flag}'"

    return True, "Module permitted under engagement rules"


def parse_program_rules(raw_text: str) -> ScopeRules:
    """
    Parses unstructured text, markdown, or program summaries (HackerOne, Bugcrowd, etc.)
    into a structured ScopeRules instance.
    """
    if not raw_text or not raw_text.strip():
        return ScopeRules(raw_text=raw_text)

    in_scope: List[str] = []
    out_scope: List[str] = []
    disallowed: List[str] = []

    lines = re.split(r"[\n\r\|]+", raw_text)
    current_section = "in_scope"  # default section

    section_headers = {
        "in_scope": [
            r"^in:",
            r"^#*\s*in[\s_-]scope",
            r"^#*\s*eligible\s*targets?",
            r"^#*\s*scope",
            r"^#*\s*included\s*assets?",
            r"^#*\s*targets?",
            r"^#*\s*assets?\s*/\s*in[\s_-]scope"
        ],
        "out_scope": [
            r"^out:",
            r"^#*\s*out[\s_-]of[\s_-]scope",
            r"^#*\s*out[\s_-]scope",
            r"^#*\s*exclusions?",
            r"^#*\s*excluded\s*targets?",
            r"^#*\s*ineligible",
            r"^#*\s*non[\s_-]targets?"
        ],
        "disallowed": [
            r"^#*\s*disallowed",
            r"^#*\s*restrictions?",
            r"^#*\s*rules\s*of\s*engagement",
            r"^#*\s*prohibited\s*(actions|activities)?",
            r"^#*\s*out[\s_-]of[\s_-]bounds",
            r"^#*\s*unacceptable\s*behavior"
        ]
    }

    # Extract target candidates: domains, wildcards, URLs, IP ranges
    target_regex = re.compile(
        r"(?:\*\.)?[a-zA-Z0-9][-a-zA-Z0-9]*(?:\.[a-zA-Z0-9][-a-zA-Z0-9]*)+(?::\d+)?(?:/[^\s`\"'<>]*)?"
        r"|https?://[^\s`\"'<]+"
        r"|\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b"
    )

    for line in lines:
        clean_line = line.strip()
        if not clean_line:
            continue

        lower_line = clean_line.lower()

        # Check section header transition (and inline definitions like 'Targets: a.com, b.com')
        header_matched = False
        remaining_line = clean_line
        for sec, patterns in section_headers.items():
            for p in patterns:
                m_hdr = re.search(p, lower_line)
                if m_hdr:
                    current_section = sec
                    header_matched = True
                    # Remove the header prefix if there is a colon
                    if ":" in clean_line:
                        remaining_line = clean_line.split(":", 1)[1].strip()
                    else:
                        remaining_line = ""
                    break
            if header_matched:
                break

        target_text_to_scan = remaining_line if header_matched else clean_line

        # Check for disallowed flags in the line
        for flag_name, keywords in RULE_FLAGS.items():
            if any(kw in lower_line for kw in keywords) or flag_name in lower_line:
                if flag_name not in disallowed:
                    disallowed.append(flag_name)

        # If we are in the disallowed section, also extract any standard bullet items
        if current_section == "disallowed" and target_text_to_scan:
            for item in re.split(r"[,;\n\r]+", target_text_to_scan):
                item_clean = re.sub(r"^[\*\-\+\d\.\s\|\`]+", "", item).strip()
                if item_clean:
                    for flag_name, keywords in RULE_FLAGS.items():
                        if any(kw in item_clean.lower() for kw in keywords) or flag_name in item_clean.lower():
                            if flag_name not in disallowed:
                                disallowed.append(flag_name)

        # Extract targets if in scope/out scope sections
        if target_text_to_scan and current_section in ("in_scope", "out_scope"):
            # Strip list bullets, backticks, pipes, and numbered list prefixes (e.g. '1. ')
            clean_text = re.sub(r"^(?:\*\s+|[\-+|\s`]+|\d+\.\s+)", "", target_text_to_scan)
            matches = target_regex.findall(clean_text)
            for m in matches:
                m_clean = m.strip("`'\",;|()[]{}")
                if not m_clean or len(m_clean) < 3:
                    continue
                # Only filter out generic informational platforms
                if m_clean.lower() in ("github.com", "hackerone.com", "bugcrowd.com", "intigriti.com"):
                    continue

                if current_section == "in_scope":
                    if m_clean not in in_scope:
                        in_scope.append(m_clean)
                elif current_section == "out_scope":
                    if m_clean not in out_scope:
                        out_scope.append(m_clean)

    return ScopeRules(
        in_scope=in_scope,
        out_scope=out_scope,
        disallowed=disallowed,
        raw_text=raw_text
    )