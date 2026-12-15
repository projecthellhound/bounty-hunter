#!/usr/bin/env python3
# Beast Community Edition — recon-only bug-bounty reconnaissance (TUI).
# Copyright (C) 2026 Sree Danush S  —  AGPL-3.0-or-later
"""
Standalone smoke test: proves a fresh install launches and behaves on a bare
machine — no API key, no config, none of the external recon binaries present.

Run directly (no pytest needed):  python tests/smoke_test.py
Exits non-zero on the first failure, so CI fails loudly.

Checks:
  1. The package imports and exposes a version.
  2. State is isolated under BEAST_HOME (never the real home dir).
  3. The scope gate allows in-scope and blocks out-of-scope targets.
  4. toolcheck runs on a bare machine without crashing.
  5. A recon tool whose binary is absent returns a clean error (no crash).
  6. The TUI actually boots headlessly with no key / no tools and exits clean.
"""
import asyncio
import os
import sys
import tempfile
import traceback
import types

# Point all state at a throwaway dir BEFORE importing anything that reads it,
# so the test never touches a real ~/.beast-community.
os.environ["BEAST_HOME"] = tempfile.mkdtemp(prefix="beast-smoke-")

_failures = 0


def check(name, fn):
    global _failures
    try:
        fn()
        print(f"  PASS  {name}")
    except Exception as e:  # noqa: BLE001 - a smoke test reports any failure
        _failures += 1
        print(f"  FAIL  {name}: {type(e).__name__}: {e}")
        traceback.print_exc()


def t_import_version():
    import hellhound  # noqa: F401 - the package itself must import
    from hellhound.cli import __version__  # the string `beast --version` prints
    assert __version__, "no version string"


def t_state_isolated():
    from hellhound.core.ai_utils import CONFIG_DIR
    assert str(CONFIG_DIR) == os.environ["BEAST_HOME"], CONFIG_DIR


def t_scope_gate():
    from hellhound.core.scope import is_in_scope, parse_program_rules
    rules = parse_program_rules("in: *.example.com\nout: admin.example.com")
    ok_in, _ = is_in_scope("api.example.com", rules)
    ok_out, _ = is_in_scope("evil.com", rules)
    assert ok_in is True and ok_out is False, (ok_in, ok_out)


def t_toolcheck_bare():
    from hellhound.core import toolcheck
    res = toolcheck.check_all_tools()
    assert isinstance(res, dict)
    assert toolcheck.is_available("subfinder") in (True, False)


def t_missing_binary_graceful():
    import hellhound.core.tools.recon_scan as rs
    # Force the binary to look absent regardless of the CI runner's PATH.
    rs.ensure_tool = lambda *a, **k: {"available": False, "message": "not installed (test)"}
    tgt = types.SimpleNamespace(name="example.com")
    out = rs._execute_subfinder({"domain": "example.com"}, tgt, lambda *a, **k: None)
    assert isinstance(out, dict) and out.get("error") == "subfinder not installed", out


def t_tui_boots_headless():
    from hellhound.core.tui import HellhoundApp

    async def boot():
        app = HellhoundApp(initial_target=None)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.screen is not None
            await pilot.pause(0.2)

    asyncio.run(boot())


if __name__ == "__main__":
    print(f"smoke test — Python {sys.version.split()[0]}  (BEAST_HOME={os.environ['BEAST_HOME']})")
    check("package imports + exposes version", t_import_version)
    check("state isolated under BEAST_HOME", t_state_isolated)
    check("scope gate allow in / block out", t_scope_gate)
    check("toolcheck runs on a bare machine", t_toolcheck_bare)
    check("missing recon binary -> clean error", t_missing_binary_graceful)
    check("TUI boots headlessly (no key / no tools)", t_tui_boots_headless)
    print()
    if _failures:
        print(f"FAILED: {_failures} check(s) failed")
        sys.exit(1)
    print("OK: all smoke checks passed")
