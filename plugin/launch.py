#!/usr/bin/env python3
"""First-run bootstrap + launcher for the beast MCP server.

Claude Code starts this with ${CLAUDE_PLUGIN_ROOT}/launch.py. On first run it creates a
private virtualenv under ${CLAUDE_PLUGIN_DATA}/venv, installs the bundled, pinned
requirements and the bundled `hellhound` package into it, then hands off to
`python -m hellhound.mcp_server`. Later runs reuse the venv and only reinstall when the
bundled requirements.txt changes (hash-stamped).

EVERY line this script prints goes to stderr — stdout is the MCP protocol channel the
server will speak on, so a stray byte there would corrupt the connection.
"""
import hashlib
import os
import subprocess
import sys
import venv
from pathlib import Path


def log(*a: object) -> None:
    print("[beast-launch]", *a, file=sys.stderr, flush=True)


def _python_in(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main() -> None:
    if sys.version_info < (3, 11):
        log(f"Python 3.11+ is required (found {sys.version.split()[0]}). "
            "Install a newer Python and make it the `python3` on PATH.")
        sys.exit(1)

    root = Path(os.environ.get("CLAUDE_PLUGIN_ROOT", str(Path(__file__).resolve().parent)))
    data = Path(os.environ.get("CLAUDE_PLUGIN_DATA", str(root / ".data")))
    venv_dir = data / "venv"
    state = data / "state"
    req = root / "requirements.txt"
    state.mkdir(parents=True, exist_ok=True)

    py = _python_in(venv_dir)
    stamp = venv_dir / ".requirements.sha256"
    req_hash = hashlib.sha256(req.read_bytes()).hexdigest() if req.exists() else ""
    have_hash = stamp.read_text(encoding="utf-8").strip() if stamp.exists() else ""

    if not py.exists() or have_hash != req_hash:
        log(f"first-run setup: building venv at {venv_dir} (this happens once)")
        venv.EnvBuilder(with_pip=True, clear=True).create(venv_dir)
        pip = [str(py), "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
        try:
            subprocess.check_call(pip + ["--upgrade", "pip"], stdout=sys.stderr.fileno())
            if req.exists():
                subprocess.check_call(pip + ["-r", str(req)], stdout=sys.stderr.fileno())
        except subprocess.CalledProcessError as e:
            log(f"dependency install failed: {e}. Check network access and Python/pip.")
            sys.exit(1)
        stamp.write_text(req_hash, encoding="utf-8")
        log("setup complete")

    env = dict(os.environ)
    env["BEAST_HOME"] = str(state)
    env.setdefault("CLAUDE_PLUGIN_DATA", str(data))
    # The bundled `hellhound` package sits at the plugin root — put it on PYTHONPATH so the
    # venv (which has only the third-party deps) can import it, with no package build step.
    env["PYTHONPATH"] = str(root) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    # Hand off to the server. subprocess (not execve) so it works on Windows too; stdin/
    # stdout/stderr are inherited, so the server speaks MCP on the pipe Claude gave us.
    proc = subprocess.run([str(py), "-m", "hellhound.mcp_server"], env=env)
    sys.exit(proc.returncode)


if __name__ == "__main__":
    main()
