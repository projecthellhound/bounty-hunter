"""Headless tests for the LangGraph agent graph (hellhound/core/agentic/graph.py).

No network and no LLM: `ask_neural_core` is scripted and the executors are stubbed, so the
test exercises the ORCHESTRATION — the plan→approve→execute loop, interrupt-based human
approval, and that the existing scope gate still refuses out-of-scope targets through the
graph. Run: `python tests/test_agentic_graph.py` (needs langgraph; Python >=3.11).
"""
import os
import sys
import tempfile

os.environ.setdefault("BEAST_HOME", tempfile.mkdtemp(prefix="beast-agentic-"))
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hellhound.core.ai_utils as ai
from hellhound.core import dispatch
from hellhound.core.dispatch import ToolSpec
from hellhound.core.agent import Agent
from hellhound.core.tasks import create_or_load_target
from hellhound.core.agentic.graph import ReconGraph
from langgraph.types import Command

_failures = 0
_calls = {"crtsh_subdomains": 0, "httpx": 0}


def check(name, fn):
    global _failures
    try:
        fn()
        print(f"  PASS  {name}")
    except Exception as e:  # noqa: BLE001
        _failures += 1
        print(f"  FAIL  {name}: {e}")


def _stub(name, out):
    def ex(args, target, emit):
        _calls[name] += 1
        return out
    return ex


def _install_stubs():
    dispatch.RECON_TOOLS["crtsh_subdomains"] = ToolSpec(
        "crtsh_subdomains", "d", {"type": "object", "properties": {}},
        _stub("crtsh_subdomains", {"subdomains": ["a.example.com"]}))
    dispatch.RECON_TOOLS["httpx"] = ToolSpec(
        "httpx", "d", {"type": "object", "properties": {}},
        _stub("httpx", {"live": ["https://a.example.com"]}))


def _script(seq):
    seq = list(seq); i = {"n": 0}
    def fake(*a, **k):
        i["n"] += 1
        ot = k.get("on_token")  # emit a token so tests can prove streaming is threaded through
        if ot:
            ot("…")
        return seq[i["n"] - 1] if i["n"] - 1 < len(seq) else "Done."
    return fake


def _agent():
    a = Agent(create_or_load_target("example.com"))
    a.target.scope_rules.in_scope = ["example.com"]
    return a


def t_passive_loop():
    _calls["crtsh_subdomains"] = 0
    ai.ask_neural_core = _script([{"tool": "crtsh_subdomains", "args": {"domain": "example.com"}},
                                  "Done. Found a.example.com."])
    out = ReconGraph(_agent()).run("enumerate subdomains", thread_id="t1")
    assert _calls["crtsh_subdomains"] == 1, _calls
    assert "Done" in out, out  # passive tool => no approval prompt, loops straight to final


def t_active_requires_approval_then_allow():
    _calls["httpx"] = 0
    ai.ask_neural_core = _script([{"tool": "httpx", "args": {"url": "https://example.com"}}, "Probed."])
    g = ReconGraph(_agent()); cfg = {"configurable": {"thread_id": "t2"}}
    r = g._graph.invoke({"user_text": "probe", "pending": "probe", "convo": [],
                         "iterations": 0, "results": []}, cfg)
    assert r.get("__interrupt__"), "active tool must raise an approval interrupt"
    assert _calls["httpx"] == 0, "must not run before approval"
    r = g._graph.invoke(Command(resume="allow"), cfg)
    assert _calls["httpx"] == 1, "must run after allow"


def t_active_deny_blocks():
    before = _calls["httpx"]
    ai.ask_neural_core = _script([{"tool": "httpx", "args": {"url": "https://example.com"}}, "n/a"])
    g = ReconGraph(_agent()); cfg = {"configurable": {"thread_id": "t3"}}
    g._graph.invoke({"user_text": "probe", "pending": "probe", "convo": [],
                     "iterations": 0, "results": []}, cfg)
    r = g._graph.invoke(Command(resume="deny"), cfg)
    assert _calls["httpx"] == before, "deny must not call the executor"
    blocked = [x for x in r["results"] if x["blocked"]]
    assert blocked and "denied" in blocked[0]["error"], r["results"]


def t_scope_gate_through_graph():
    ai.ask_neural_core = _script([{"tool": "crtsh_subdomains", "args": {"domain": "evil.test"}}, "n/a"])
    g = ReconGraph(_agent())
    g.run("enum evil.test", thread_id="t4")
    results = g._graph.get_state({"configurable": {"thread_id": "t4"}}).values["results"]
    sv = [x for x in results if x["blocked"]]
    assert sv and "SCOPE" in sv[0]["error"], sv  # gate refuses out-of-scope even when the LLM asks


def t_advisor_pairing():
    """With advisor_enabled, a strong model (synthesizer tier) advises and the executor
    (orchestrator tier) tool-calls, steered by that advice injected into its system prompt."""
    from hellhound.core.ai_utils import load_config, save_config
    _calls["crtsh_subdomains"] = 0
    cfg = load_config(); cfg["agentic_graph"] = True; cfg["advisor_enabled"] = True; save_config(cfg)

    roles, systems = [], []
    def fake(*a, **k):
        role = k.get("role"); roles.append(role); systems.append(k.get("system_prompt") or "")
        if role == "synthesizer":                       # advisor: no tools, just strategy
            assert not k.get("tools"), "advisor must not be given tools"
            return "Prioritise passive CT-log enumeration before any active probe."
        n = sum(1 for r in roles if r == "orchestrator")
        return {"tool": "crtsh_subdomains", "args": {"domain": "example.com"}} if n == 1 else "Done."
    ai.ask_neural_core = fake
    try:
        out = _agent().handle_message("map the attack surface")
        assert "synthesizer" in roles, "advisor (synthesizer) must be consulted"
        exec_sys = [s for r, s in zip(roles, systems) if r == "orchestrator"]
        assert any("ADVISOR GUIDANCE" in s for s in exec_sys), "advice must reach the executor"
        assert _calls["crtsh_subdomains"] == 1 and "Done" in out, (out, _calls)
    finally:
        cfg = load_config(); cfg["advisor_enabled"] = False; cfg["agentic_graph"] = False; save_config(cfg)


def t_handle_message_delegates_when_flag_on():
    """With agentic_graph=True, Agent.handle_message drives the graph: streaming through
    on_token, history persisted, approval auto-denied with no resolver."""
    from hellhound.core.ai_utils import load_config, save_config
    _calls["crtsh_subdomains"] = 0
    cfg = load_config(); cfg["agentic_graph"] = True; save_config(cfg)
    ai.ask_neural_core = _script([{"tool": "crtsh_subdomains", "args": {"domain": "example.com"}},
                                  "Enumerated a.example.com"])
    toks: list = []
    a = _agent()
    out = a.handle_message("find subs", on_token=toks.append)
    assert _calls["crtsh_subdomains"] == 1
    assert "Enumerated" in out, out
    assert toks, "on_token must fire through the graph's LLM node"
    assert a.history, "history must persist after a graph-driven turn"
    cfg = load_config(); cfg["agentic_graph"] = False; save_config(cfg)  # restore default


if __name__ == "__main__":
    print(f"agentic graph test — Python {sys.version.split()[0]}  ({sys.executable})")
    _install_stubs()
    check("passive tool loops to final (no approval)", t_passive_loop)
    check("active tool needs approval, then allow runs it", t_active_requires_approval_then_allow)
    check("deny blocks the executor", t_active_deny_blocks)
    check("scope gate refuses out-of-scope through the graph", t_scope_gate_through_graph)
    check("advisor pairing: synthesizer advises, orchestrator executes", t_advisor_pairing)
    check("handle_message delegates to the graph when flag is on", t_handle_message_delegates_when_flag_on)
    print()
    if _failures:
        print(f"FAILED: {_failures} check(s) failed"); sys.exit(1)
    print("OK: all agentic graph checks passed")
