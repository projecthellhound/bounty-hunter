#!/usr/bin/env python3
"""Build the installable beast plugin release zip.

Produces dist/beast-plugin-v<version>.zip containing a self-contained plugin:
  .claude-plugin/plugin.json      (the manifest)
  .claude-plugin/marketplace.json (so `/plugin marketplace add ./<dir>` works)
  .mcp.json, launch.py, skills/   (the plugin surface)
  hellhound/                      (the bundled package, incl. DNS wordlists)
  requirements.txt, LICENSE, PLUGIN_README.txt

hellhound/ is bundled here (not committed under plugin/) and put on PYTHONPATH by launch.py.
Tests, caches, .git and dist are excluded. Version comes from setup.py.
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"


def _version() -> str:
    txt = (ROOT / "setup.py").read_text(encoding="utf-8")
    m = re.search(r'version\s*=\s*"([^"]+)"', txt)
    v = m.group(1) if m else "0.0.0"
    return v.split("+")[0]  # drop any local segment like 1.0.0+community


def _skip(path: Path) -> bool:
    parts = set(path.parts)
    return bool(parts & {"__pycache__", ".git", ".pytest_cache", "dist", "tests"}) or path.suffix in (".pyc", ".pyo")


def _add_tree(zf: zipfile.ZipFile, src: Path, arc_prefix: str) -> None:
    for p in sorted(src.rglob("*")):
        if p.is_dir() or _skip(p):
            continue
        zf.write(p, f"{arc_prefix}/{p.relative_to(src).as_posix()}")


_MARKETPLACE = {
    "name": "beast",
    "owner": {"name": "Project Hellhound", "url": "https://github.com/projecthellhound/bounty-hunter"},
    "plugins": [{
        "name": "beast",
        "source": "./",
        "description": "Scope-gated recon / attack-surface mapping for authorized bug-bounty testing, over MCP. Recon only.",
    }],
}

_PLUGIN_README = """\
Beast — recon over MCP (Claude Code plugin)

WHAT IT IS
  Scope-gated reconnaissance / attack-surface mapping for AUTHORIZED bug-bounty testing.
  Claude does the thinking; Beast runs the recon tools behind an unconditional scope gate.
  Recon only -- there are no exploitation tools.

REQUIREMENTS
  - Python 3.11+ available on PATH as `python3`.
  - Recon binaries for full coverage: subfinder, httpx, naabu, dnsx, katana, ffuf, gau,
    waymore, jsluice, gf, dig. The `check_tools` tool reports which are missing; the plugin
    NEVER installs anything itself.

INSTALL (persistent)
  1. Unzip this release.
  2. In Claude Code:   /plugin marketplace add /absolute/path/to/the/unzipped/folder
  3.                   /plugin install beast@beast
  First run builds a private virtualenv under the plugin's data dir (one-time; needs network).

TRY IT FOR ONE SESSION (no install)
  claude --plugin-dir /absolute/path/to/the/unzipped/folder

SECURITY -- READ THIS
  - NEVER auto-allow the `set_scope` tool. Approving set_scope is how YOU authorize what
    Beast may touch: review the program name and the in-scope / out-of-scope entries every
    time. The server cannot verify authorization -- your approval IS the authorization.
  - Until a scope is set, every recon tool refuses. Recon runs locally, against only the
    scope you approved.

SOURCE / LICENSE
  https://github.com/projecthellhound/bounty-hunter   (AGPL-3.0-or-later)
"""


def main() -> None:
    version = _version()
    DIST.mkdir(exist_ok=True)
    out = DIST / f"beast-plugin-v{version}.zip"
    if out.exists():
        out.unlink()

    plugin = ROOT / "plugin"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        # plugin surface
        zf.write(plugin / ".claude-plugin" / "plugin.json", ".claude-plugin/plugin.json")
        zf.writestr(".claude-plugin/marketplace.json", json.dumps(_MARKETPLACE, indent=2))
        zf.write(plugin / ".mcp.json", ".mcp.json")
        zf.write(plugin / "launch.py", "launch.py")
        _add_tree(zf, plugin / "skills", "skills")
        # bundled package (incl. wordlists via rglob) + runtime files
        _add_tree(zf, ROOT / "hellhound", "hellhound")
        zf.write(ROOT / "requirements.txt", "requirements.txt")
        zf.write(ROOT / "LICENSE", "LICENSE")
        zf.writestr("PLUGIN_README.txt", _PLUGIN_README)

    size = out.stat().st_size
    print(f"built {out.relative_to(ROOT)}  ({size // 1024} KiB, version {version})")


if __name__ == "__main__":
    main()
