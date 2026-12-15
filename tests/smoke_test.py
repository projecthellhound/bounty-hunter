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
  6. /apikey <cloud> <key> actually switches the tiers the engine reads.
  7. /model <bare-model-id> infers the provider from the id alone.
  8. The TUI actually boots headlessly with no key / no tools and exits clean.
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

# APPEND (never insert) the repo root, so running this from inside tests/ — or
# from a checkout nobody has `pip install -e .`'d yet — still resolves
# `hellhound`, while CI keeps testing the genuinely INSTALLED package because
# an installed copy still wins on sys.path order.
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def t_apikey_adopts_provider():
    """Regression: `/apikey nvidia <key>` on a fresh config used to store the
    key and leave every tier pointed at local Ollama, so the next message died
    on 'Ollama returned status 404' with the valid key never in play."""
    from hellhound.core import ai_utils, commands
    cfg_file = ai_utils.CONFIG_FILE
    if cfg_file.exists():
        cfg_file.unlink()
    try:
        commands._cmd_apikey(["nvidia", "nvapi-" + "t" * 24], {}, None)
        cfg = ai_utils.load_config()
        for role in ("orchestrator", "synthesizer"):
            # Exactly how ask_neural_core resolves it (ai_utils.ask_neural_core).
            prov = cfg.get(f"{role}_provider") or cfg.get("ai_provider", "ollama")
            assert prov == "nvidia", f"{role} still routed to {prov}"
        assert cfg["api_keys"]["nvidia"].startswith("nvapi-"), cfg.get("api_keys")

        # A single-tier switch must not drag the other tier with it.
        commands._cmd_model(["orchestrator", "ollama", "llama3.2:3b"], {}, None)
        cfg = ai_utils.load_config()
        assert cfg["orchestrator_provider"] == "ollama", cfg["orchestrator_provider"]
        assert cfg["synthesizer_provider"] == "nvidia", cfg["synthesizer_provider"]
    finally:
        if cfg_file.exists():
            cfg_file.unlink()


def t_model_infers_provider_from_bare_id():
    """`/model <bare-model-id>` should infer the provider from the id alone —
    `/model gpt-4o` → openai, `/model claude-...` → anthropic — so a user who
    knows their model name doesn't have to also name the provider (ported from
    the enterprise /model command)."""
    from hellhound.core import ai_utils, commands
    cfg_file = ai_utils.CONFIG_FILE
    if cfg_file.exists():
        cfg_file.unlink()
    try:
        commands._cmd_model(["gpt-4o"], {}, None)
        cfg = ai_utils.load_config()
        assert cfg["orchestrator_provider"] == "openai", cfg["orchestrator_provider"]
        assert cfg["orchestrator_model"] == "gpt-4o", cfg["orchestrator_model"]

        commands._cmd_model(["synthesizer", "claude-opus-4-20250514"], {}, None)
        cfg = ai_utils.load_config()
        assert cfg["synthesizer_provider"] == "anthropic", cfg["synthesizer_provider"]
        # and the bare-id synth switch must not disturb the orchestrator tier
        assert cfg["orchestrator_provider"] == "openai", cfg["orchestrator_provider"]

        # An id with no inferable provider must NOT be applied — it returns a
        # hint instead, leaving routing untouched.
        before = cfg["orchestrator_provider"]
        out = commands._cmd_model(["frobnicate-9000"], {}, None)["response"]
        assert "couldn't be inferred" in out, out
        assert ai_utils.load_config()["orchestrator_provider"] == before
    finally:
        if cfg_file.exists():
            cfg_file.unlink()


def t_tui_boots_headless():
    from hellhound.core.tui import HellhoundApp

    async def boot():
        app = HellhoundApp(initial_target=None)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.screen is not None
            await pilot.pause(0.2)

    asyncio.run(boot())


def _preflight() -> None:
    """One clear line beats seven identical ModuleNotFoundError tracebacks.
    The usual cause isn't a broken checkout, it's the wrong interpreter —
    `python3` picks up the system Python while the package and its deps live
    in the project venv."""
    try:
        import hellhound  # noqa: F401
    except ModuleNotFoundError as e:
        print(f"smoke test — Python {sys.version.split()[0]}  ({sys.executable})\n")
        print(f"  cannot import {e.name!r} with this interpreter.\n")
        print("  Run it from the project venv, at the repo root:\n")
        print("      .venv/bin/python tests/smoke_test.py\n")
        print("  Or set the venv up first:\n")
        print("      python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -e .")
        sys.exit(2)


if __name__ == "__main__":
    _preflight()
    print(f"smoke test — Python {sys.version.split()[0]}  ({sys.executable})"
          f"\n             BEAST_HOME={os.environ['BEAST_HOME']}")
    check("package imports + exposes version", t_import_version)
    check("state isolated under BEAST_HOME", t_state_isolated)
    check("scope gate allow in / block out", t_scope_gate)
    check("toolcheck runs on a bare machine", t_toolcheck_bare)
    check("missing recon binary -> clean error", t_missing_binary_graceful)
    check("/apikey adopts provider across tiers", t_apikey_adopts_provider)
    check("/model infers provider from bare id", t_model_infers_provider_from_bare_id)
    check("TUI boots headlessly (no key / no tools)", t_tui_boots_headless)
    print()
    if _failures:
        print(f"FAILED: {_failures} check(s) failed")
        sys.exit(1)
    print("OK: all smoke checks passed")
