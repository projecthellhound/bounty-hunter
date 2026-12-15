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

"""The ONLY callable surface in Community: a hardcoded recon-tool registry.
No generic shell / arbitrary-command tool is registered here.
Each entry maps a tool name to its executor + JSON schema. The LLM may only
name a tool in RECON_TOOLS; anything else is refused by the dispatcher.
"""
from dataclasses import dataclass
from typing import Any, Callable, Dict

from hellhound.core.tool_schemas import TOOL_SCHEMAS

from hellhound.core.tools.content_discovery import _execute_content_discovery as content_discovery_exec
from hellhound.core.tools.crawl_scan import _execute_katana as katana_exec
from hellhound.core.tools.misc_recon import _execute_dig as dig_exec, _execute_cloudscout as cloudscout_exec
from hellhound.core.tools.network_recon import _execute_port_scan as port_scan_exec
from hellhound.core.tools.osint_recon import _execute_alt_port_scan as alt_port_scan_exec, _execute_service_probe as service_probe_exec, _execute_probe_urls as probe_urls_exec, _execute_wayback_urls as wayback_urls_exec, _execute_crtsh_subdomains as crtsh_subdomains_exec, _execute_favicon_hash as favicon_hash_exec, _execute_asn_expand as asn_expand_exec, _execute_well_known_probe as well_known_probe_exec, _execute_otx_urls as otx_urls_exec, _execute_urlscan_recon as urlscan_recon_exec, _execute_virustotal_lookup as virustotal_lookup_exec, _execute_company_intel as company_intel_exec, _execute_google_dork as google_dork_exec
from hellhound.core.tools.recon_extra import _execute_jsluice as jsluice_exec, _execute_js_miner as js_miner_exec
from hellhound.core.tools.recon_scan import _execute_subfinder as subfinder_exec, _execute_permute_subdomains as permute_subdomains_exec, _execute_resolve_candidates as resolve_candidates_exec, _execute_subdomain_sweep as subdomain_sweep_exec, _execute_httpx as httpx_exec, _execute_tls_cert_scan as tls_cert_scan_exec, _execute_gf_patterns as gf_patterns_exec, _execute_waymore as waymore_exec, _execute_param_discover as param_discover_exec

@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict
    executor: Callable[..., Dict[str, Any]]

RECON_TOOLS: Dict[str, ToolSpec] = {
    'subfinder': ToolSpec('subfinder', TOOL_SCHEMAS['subfinder']['description'], TOOL_SCHEMAS['subfinder']['parameters'], subfinder_exec),
    'permute_subdomains': ToolSpec('permute_subdomains', TOOL_SCHEMAS['permute_subdomains']['description'], TOOL_SCHEMAS['permute_subdomains']['parameters'], permute_subdomains_exec),
    'resolve_candidates': ToolSpec('resolve_candidates', TOOL_SCHEMAS['resolve_candidates']['description'], TOOL_SCHEMAS['resolve_candidates']['parameters'], resolve_candidates_exec),
    'subdomain_sweep': ToolSpec('subdomain_sweep', TOOL_SCHEMAS['subdomain_sweep']['description'], TOOL_SCHEMAS['subdomain_sweep']['parameters'], subdomain_sweep_exec),
    'httpx': ToolSpec('httpx', TOOL_SCHEMAS['httpx']['description'], TOOL_SCHEMAS['httpx']['parameters'], httpx_exec),
    'tls_cert_scan': ToolSpec('tls_cert_scan', TOOL_SCHEMAS['tls_cert_scan']['description'], TOOL_SCHEMAS['tls_cert_scan']['parameters'], tls_cert_scan_exec),
    'gf_patterns': ToolSpec('gf_patterns', TOOL_SCHEMAS['gf_patterns']['description'], TOOL_SCHEMAS['gf_patterns']['parameters'], gf_patterns_exec),
    'waymore': ToolSpec('waymore', TOOL_SCHEMAS['waymore']['description'], TOOL_SCHEMAS['waymore']['parameters'], waymore_exec),
    'alt_port_scan': ToolSpec('alt_port_scan', TOOL_SCHEMAS['alt_port_scan']['description'], TOOL_SCHEMAS['alt_port_scan']['parameters'], alt_port_scan_exec),
    'service_probe': ToolSpec('service_probe', TOOL_SCHEMAS['service_probe']['description'], TOOL_SCHEMAS['service_probe']['parameters'], service_probe_exec),
    'probe_urls': ToolSpec('probe_urls', TOOL_SCHEMAS['probe_urls']['description'], TOOL_SCHEMAS['probe_urls']['parameters'], probe_urls_exec),
    'wayback_urls': ToolSpec('wayback_urls', TOOL_SCHEMAS['wayback_urls']['description'], TOOL_SCHEMAS['wayback_urls']['parameters'], wayback_urls_exec),
    'crtsh_subdomains': ToolSpec('crtsh_subdomains', TOOL_SCHEMAS['crtsh_subdomains']['description'], TOOL_SCHEMAS['crtsh_subdomains']['parameters'], crtsh_subdomains_exec),
    'favicon_hash': ToolSpec('favicon_hash', TOOL_SCHEMAS['favicon_hash']['description'], TOOL_SCHEMAS['favicon_hash']['parameters'], favicon_hash_exec),
    'asn_expand': ToolSpec('asn_expand', TOOL_SCHEMAS['asn_expand']['description'], TOOL_SCHEMAS['asn_expand']['parameters'], asn_expand_exec),
    'well_known_probe': ToolSpec('well_known_probe', TOOL_SCHEMAS['well_known_probe']['description'], TOOL_SCHEMAS['well_known_probe']['parameters'], well_known_probe_exec),
    'otx_urls': ToolSpec('otx_urls', TOOL_SCHEMAS['otx_urls']['description'], TOOL_SCHEMAS['otx_urls']['parameters'], otx_urls_exec),
    'urlscan_recon': ToolSpec('urlscan_recon', TOOL_SCHEMAS['urlscan_recon']['description'], TOOL_SCHEMAS['urlscan_recon']['parameters'], urlscan_recon_exec),
    'virustotal_lookup': ToolSpec('virustotal_lookup', TOOL_SCHEMAS['virustotal_lookup']['description'], TOOL_SCHEMAS['virustotal_lookup']['parameters'], virustotal_lookup_exec),
    'company_intel': ToolSpec('company_intel', TOOL_SCHEMAS['company_intel']['description'], TOOL_SCHEMAS['company_intel']['parameters'], company_intel_exec),
    'google_dork': ToolSpec('google_dork', TOOL_SCHEMAS['google_dork']['description'], TOOL_SCHEMAS['google_dork']['parameters'], google_dork_exec),
    'port_scan': ToolSpec('port_scan', TOOL_SCHEMAS['port_scan']['description'], TOOL_SCHEMAS['port_scan']['parameters'], port_scan_exec),
    'dig': ToolSpec('dig', TOOL_SCHEMAS['dig']['description'], TOOL_SCHEMAS['dig']['parameters'], dig_exec),
    'cloudscout': ToolSpec('cloudscout', TOOL_SCHEMAS['cloudscout']['description'], TOOL_SCHEMAS['cloudscout']['parameters'], cloudscout_exec),
    'katana': ToolSpec('katana', TOOL_SCHEMAS['katana']['description'], TOOL_SCHEMAS['katana']['parameters'], katana_exec),
    'content_discovery': ToolSpec('content_discovery', TOOL_SCHEMAS['content_discovery']['description'], TOOL_SCHEMAS['content_discovery']['parameters'], content_discovery_exec),
    'param_discover': ToolSpec('param_discover', TOOL_SCHEMAS['param_discover']['description'], TOOL_SCHEMAS['param_discover']['parameters'], param_discover_exec),
    'jsluice': ToolSpec('jsluice', TOOL_SCHEMAS['jsluice']['description'], TOOL_SCHEMAS['jsluice']['parameters'], jsluice_exec),
    'js_miner': ToolSpec('js_miner', TOOL_SCHEMAS['js_miner']['description'], TOOL_SCHEMAS['js_miner']['parameters'], js_miner_exec),
}

def is_allowed(tool_name: str) -> bool:
    return tool_name in RECON_TOOLS
