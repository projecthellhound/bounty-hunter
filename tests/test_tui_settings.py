"""Textual pilot tests for the clickable Settings picker and the approval modal
(hellhound/core/tui.py). Headless — drives the real app via App.run_test(), no terminal.
Run: `python tests/test_tui_settings.py` (needs textual + langgraph; Python >=3.11).
"""
import asyncio
import os
import sys
import tempfile

os.environ.setdefault("BEAST_HOME", tempfile.mkdtemp(prefix="beast-tui-"))
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.widgets import Button

from hellhound.core.ai_utils import load_config, save_config
from hellhound.core.tui import ApprovalScreen, HellhoundApp, SettingsScreen

_failures = 0


def _set_model(provider: str, model: str, effort: str = "medium") -> None:
    c = load_config()
    c["orchestrator_provider"] = c["synthesizer_provider"] = provider
    c["orchestrator_model"] = c["synthesizer_model"] = model
    c["ai_provider"] = provider; c["ai_model"] = model
    c["effort_level"] = effort
    save_config(c)


def _eff_buttons(screen):
    return {(b.id or ""): b for b in screen.query(Button) if (b.id or "").startswith("eff-")}


async def _run():
    global _failures
    app = HellhoundApp(initial_target=None)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()

        # 1. Non-reasoning model (Ollama) => effort buttons greyed out (brief §3).
        _set_model("ollama", "qwen2.5:3b-instruct-q4_0")
        await app.push_screen(SettingsScreen()); await pilot.pause()
        effs = _eff_buttons(app.screen)
        assert effs and all(b.disabled for b in effs.values()), \
            f"ollama effort must be disabled, got {{k: b.disabled for k,b in effs.items()}}"
        app.pop_screen(); await pilot.pause()
        print("  PASS  effort greyed out for non-reasoning model")

        # 2. Reasoning model (Claude) => enabled; clicking an effort persists it.
        _set_model("anthropic", "claude-sonnet-5", effort="medium")
        await app.push_screen(SettingsScreen()); await pilot.pause()
        effs = _eff_buttons(app.screen)
        assert not effs["eff-high"].disabled, "claude effort must be enabled"
        await pilot.click("#eff-high"); await pilot.pause()
        assert load_config().get("effort_level") == "high", load_config().get("effort_level")
        app.pop_screen(); await pilot.pause()
        print("  PASS  effort enabled for reasoning model + click persists")

        # 3. Agentic toggle button flips the flag. Fresh screen per direction so two
        #    rapid pilot clicks aren't coalesced into a double-click.
        c = load_config(); c["agentic_graph"] = False; save_config(c)
        await app.push_screen(SettingsScreen()); await pilot.pause()
        await pilot.click("#agentic-toggle"); await pilot.pause()
        assert load_config().get("agentic_graph") is True, "toggle should enable agentic"
        app.pop_screen(); await pilot.pause()
        await app.push_screen(SettingsScreen()); await pilot.pause()
        await pilot.click("#agentic-toggle"); await pilot.pause()
        assert load_config().get("agentic_graph") is False, "toggle should disable agentic"
        app.pop_screen(); await pilot.pause()
        print("  PASS  agentic toggle button flips the flag")

        # 3b. Advisor toggle button flips its flag too.
        c = load_config(); c["advisor_enabled"] = False; save_config(c)
        await app.push_screen(SettingsScreen()); await pilot.pause()
        await pilot.click("#advisor-toggle"); await pilot.pause()
        assert load_config().get("advisor_enabled") is True, "toggle should enable advisor"
        app.pop_screen(); await pilot.pause()
        print("  PASS  advisor toggle button flips the flag")

        # 4. Approval modal: 'a' => allow, 'd' => deny (dismiss value).
        res = []
        app.push_screen(ApprovalScreen({"tool": "httpx", "args": {"url": "http://x"},
                                        "risk": "high", "reason": "r"}), callback=res.append)
        await pilot.pause(); await pilot.press("a"); await pilot.pause()
        assert res == ["allow"], res
        res.clear()
        app.push_screen(ApprovalScreen({"tool": "port_scan", "args": {}, "risk": "high",
                                        "reason": "r"}), callback=res.append)
        await pilot.pause(); await pilot.press("d"); await pilot.pause()
        assert res == ["deny"], res
        print("  PASS  approval modal returns allow / deny")


if __name__ == "__main__":
    print(f"tui settings test — Python {sys.version.split()[0]}  ({sys.executable})")
    try:
        asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        _failures += 1
        import traceback; traceback.print_exc()
        print(f"\nFAILED: {e}")
        sys.exit(1)
    print("\nOK: all tui settings checks passed")
