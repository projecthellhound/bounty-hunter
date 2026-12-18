"""Verify effort/model params map to REAL provider API params (brief §3), by capturing
the request payload the provider call functions build — no network. Guards the Claude
temperature-400 regression: modern Claude (4.6+/5) must NOT receive temperature and must
use output_config.effort; legacy Claude uses thinking budget_tokens + temperature; OpenAI
reasoning models use reasoning_effort and drop temperature; chat models keep temperature.
Run: `python tests/test_provider_params.py`.
"""
import os
import sys
import tempfile

os.environ.setdefault("BEAST_HOME", tempfile.mkdtemp(prefix="beast-params-"))
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hellhound.core.ai_utils as ai
from hellhound.core.ai_utils import load_config, save_config

_failures = 0
_cap = {}


class _Stop(Exception):
    pass


def _install():
    c = load_config(); c["effort_level"] = "high"; save_config(c)
    def fake_post(url, **k):
        _cap["json"] = k.get("json"); raise _Stop()
    ai.requests.post = fake_post


def _grab(fn, **kw):
    _cap.clear()
    try:
        fn(**kw)
    except Exception:
        pass
    return _cap.get("json", {})


def check(name, fn):
    global _failures
    try:
        fn(); print(f"  PASS  {name}")
    except Exception as e:  # noqa: BLE001
        _failures += 1; print(f"  FAIL  {name}: {e}")


def t_modern_claude_no_temp_uses_effort():
    p = _grab(ai.call_anthropic, prompt="hi", api_key="sk-ant-x", model="claude-sonnet-5",
              tools=None, on_token=None)
    assert "temperature" not in p, f"modern Claude must not send temperature: {p}"
    assert p.get("output_config") == {"effort": "high"}, p
    assert p.get("thinking") == {"type": "adaptive"}, p


def t_modern_claude_with_tools_no_thinking():
    p = _grab(ai.call_anthropic, prompt="hi", api_key="sk-ant-x", model="claude-sonnet-5",
              tools=[{"function": {"name": "t", "parameters": {}}}], on_token=None)
    assert "temperature" not in p and p.get("output_config") == {"effort": "high"}, p
    assert "thinking" not in p, p  # thinking withheld on the tool-calling turn


def t_legacy_claude_budget_keeps_temp():
    p = _grab(ai.call_anthropic, prompt="hi", api_key="sk-ant-x",
              model="claude-3-5-sonnet-20240620", tools=None, on_token=None)
    assert p.get("temperature") == 1, p  # required when legacy thinking is enabled
    assert p.get("thinking", {}).get("type") == "enabled", p
    assert "output_config" not in p, p


def t_openai_reasoning_drops_temp():
    p = _grab(ai.call_openai, prompt="hi", api_key="sk-x", model="o3", tools=None)
    assert "temperature" not in p, f"reasoning model must not send temperature: {p}"
    assert p.get("reasoning_effort") == "high", p


def t_openai_chat_keeps_temp():
    p = _grab(ai.call_openai, prompt="hi", api_key="sk-x", model="gpt-4o", tools=None)
    assert p.get("temperature") == 0.7 and "reasoning_effort" not in p, p


if __name__ == "__main__":
    print(f"provider params test — Python {sys.version.split()[0]}  ({sys.executable})")
    _install()
    check("modern Claude: no temperature, output_config.effort", t_modern_claude_no_temp_uses_effort)
    check("modern Claude + tools: effort, thinking withheld", t_modern_claude_with_tools_no_thinking)
    check("legacy Claude: budget_tokens + temperature=1", t_legacy_claude_budget_keeps_temp)
    check("OpenAI reasoning: reasoning_effort, no temperature", t_openai_reasoning_drops_temp)
    check("OpenAI chat: temperature kept, no reasoning_effort", t_openai_chat_keeps_temp)
    print()
    if _failures:
        print(f"FAILED: {_failures} check(s) failed"); sys.exit(1)
    print("OK: all provider param checks passed")
