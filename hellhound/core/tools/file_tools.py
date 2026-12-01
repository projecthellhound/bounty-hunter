"""
hellhound/core/tools/file_tools.py

Target-workspace file tools, extracted from agent.py:

  - save_file           write text into this target's ~/.beast/targets/<t>/raw/
  - delete_file         remove a file from this target's workspace
  - generate_cors_poc   render the CorsPoC.html template into the target's reports/

Self-contained apart from sanitize_target_name (tasks) and _html_escape
(tool_shared). agent.py re-imports the three executors so TOOL_REGISTRY resolves
unchanged.
"""

import os
import re
import html
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from hellhound.core.tasks import Target, sanitize_target_name
from hellhound.core.tool_shared import _html_escape


def _execute_save_file(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Write text content to a file under this target's own workspace
    (~/.beast/targets/<target>/raw/) — e.g. "save the resolved
    subdomains to a text file" after a recon pass. Deliberately NOT an
    arbitrary-path file writer: the filename is sanitized to a bare name
    (no directories, no traversal) and the write is containment-checked
    into the target's own raw/ directory, the same directory read_artifact
    already reads from — so a file saved this way is immediately
    inspectable later via read_artifact without any extra plumbing, and
    this tool can never be used to write outside the target's own storage.
    """
    filename = (args.get("filename") or "").strip()
    content = args.get("content")
    if not filename:
        return {"error": "No filename specified."}
    if content is None:
        return {"error": "No content specified."}
    if isinstance(content, list):
        content = "\n".join(str(c) for c in content)
    else:
        content = str(content)

    # Bare filename only — strip any directory components so this can't be
    # used to climb out of the target's raw/ dir via '../' or an absolute path.
    safe_name = os.path.basename(filename.strip().strip("/"))
    if not safe_name or safe_name in (".", ".."):
        return {"error": f"Invalid filename: {filename!r}"}

    target_name = target.name if (target and target.name) else "default"
    raw_dir = Path(os.path.expanduser(f"~/.beast/targets/{target_name}/raw")).resolve()
    raw_dir.mkdir(parents=True, exist_ok=True)
    out_path = (raw_dir / safe_name).resolve()
    if not str(out_path).startswith(str(raw_dir)):
        return {"error": "Resolved path escapes target storage — refusing to write."}

    try:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(content)
    except Exception as e:
        return {"error": f"Failed to write file: {e}"}

    if emit and hasattr(emit, "success"):
        emit.success(f"[+] Saved {len(content)} bytes to {out_path}")
    return {
        "status": "success", "path": str(out_path),
        "bytes_written": len(content.encode("utf-8")),
        "note": "Readable later via read_artifact with this path.",
    }


def _execute_delete_file(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Remove a file this session saved earlier via save_file (a scratch
    script, a wordlist, an old draft) from this target's own workspace —
    the counterpart save_file never had. CAUGHT IN THE WILD: asked to
    "delete the script you saved for this target," the only answer
    available was "I don't have a tool that can delete files — here's the
    rm -rf command to run yourself," handing back a raw shell command that
    nukes the ENTIRE target directory (raw/, screenshots/, everything) for
    what was really just "remove the one script you made." This gives it
    the one-file, contained version of that instead.

    Same safety shape as save_file, deliberately: bare filename only (no
    directory components, no traversal), and the resolved path is
    containment-checked to stay inside this target's own storage root —
    so this can delete a file IT created in the target's workspace and
    nothing else on the researcher's disk, ever.
    """
    filename = (args.get("filename") or "").strip()
    if not filename:
        return {"error": "No filename specified."}

    safe_name = os.path.basename(filename.strip().strip("/"))
    if not safe_name or safe_name in (".", ".."):
        return {"error": f"Invalid filename: {filename!r}"}

    target_name = target.name if (target and target.name) else "default"
    target_root = Path(os.path.expanduser(f"~/.beast/targets/{target_name}")).resolve()
    # save_file only ever writes into raw/, but a researcher could point at
    # a file anywhere under this target's own tree (e.g. screenshots/) —
    # search raw/ first (the common case) then the target root itself,
    # still never leaving target_root either way.
    candidates = [target_root / "raw" / safe_name, target_root / safe_name]
    out_path = None
    for cand in candidates:
        resolved = cand.resolve()
        if not str(resolved).startswith(str(target_root)):
            continue
        if resolved.is_file():
            out_path = resolved
            break

    if out_path is None:
        return {"error": f"No file named '{safe_name}' found in this target's workspace (checked raw/ and the target root)."}

    try:
        out_path.unlink()
    except Exception as e:
        return {"error": f"Failed to delete file: {e}"}

    if emit and hasattr(emit, "success"):
        emit.success(f"[+] Deleted {out_path}")
    return {"status": "success", "deleted": str(out_path)}


































def _execute_generate_cors_poc(args: Dict[str, Any], target: Target, emit: Any) -> Dict[str, Any]:
    """
    Writes a ready-to-open CORS PoC HTML page (credentialed XHR against a
    confirmed-misconfigured endpoint, raw/JSON-formatted response toggle)
    into this target's reports dir, pre-filled with the vulnerable URL.
    Pair with the cors_checker tool's findings — this does NOT test
    anything itself, it just produces the browser-side demo artifact for
    a CORS misconfig you've already confirmed, to attach as evidence.
    """
    url = str(args.get("url", "")).strip()
    if not url:
        return {
            "status": "no_url_given",
            "note": "Nah bro, generate_cors_poc needs the confirmed-vulnerable URL to pre-fill — pass that (from a cors_checker finding) and call this again.",
        }

    template_path = Path(__file__).resolve().parent.parent.parent / "tools" / "pocs" / "CorsPoC.html"
    if not template_path.exists():
        return {"error": f"CorsPoC.html template not found at {template_path}"}

    html = template_path.read_text(encoding="utf-8")
    # Pre-fill the target input's value attribute so the PoC opens ready to
    # fire. Single-line match on the placeholder attribute only — robust to
    # the template's CRLF line endings and exact indentation.
    needle = 'placeholder="https://target.com/api/endpoint"'
    if needle in html:
        html = html.replace(needle, f'{needle} value="{_html_escape(url)}"', 1)
    else:
        return {"error": "CorsPoC.html template has changed shape — couldn't locate the target-URL input to pre-fill."}

    target_name = sanitize_target_name(target.name)
    out_dir = Path(os.path.expanduser(f"~/.beast/targets/{target_name}/reports"))
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_host = re.sub(r"[^a-zA-Z0-9._-]", "_", urlparse(url).netloc or url)[:80]
    out_path = out_dir / f"cors_poc_{safe_host}_{int(time.time())}.html"
    out_path.write_text(html, encoding="utf-8")

    if emit and hasattr(emit, "success"):
        emit.success(f"[✓] CORS PoC written: {out_path}")

    return {
        "url": url,
        "poc_path": str(out_path),
        "note": "Open this file in a browser (served from any origin OTHER than the target's own, e.g. file:// or a throwaway localhost page) and hit Fetch — if the response renders, the CORS misconfig is live. Attach this file as evidence on record_finding/export_report.",
    }
