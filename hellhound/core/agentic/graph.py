"""The agent orchestration graph.

A LangGraph `StateGraph` that turns the flat handle_message loop into an explicit,
checkpointed state machine with real human-in-the-loop approval — while reusing the
existing pieces unchanged:

  * the LLM node calls `ai_utils.ask_neural_core` (same provider layer, streaming, tools),
  * the tool node calls the existing **scope-gated** `Agent.execute_tool` (allow-list →
    scope gate → module rules → guard → dedup). Nothing here re-implements or bypasses it.

Flow:  agent_turn ──(tool calls?)──> approve ──> execute ──> agent_turn ──(no calls)──> END

`approve` raises a LangGraph `interrupt` for any *active* (target-hitting) tool so the
operator authorises it before a packet leaves; passive/OSINT enumeration runs without a
prompt. The LLM can never self-approve — approval is an out-of-band resume value.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from hellhound.core.agentic.schemas import ApprovalRequest, ToolCall, ToolResult

# Active tools send traffic to the target and need operator approval. Passive/OSINT
# enumeration (third-party sources, DNS, local processing) does not — it mirrors the
# agent's own _PASSIVE_SEED_TOOLS classification, imported lazily to avoid a cycle.
def _passive_tools() -> frozenset:
    from hellhound.core.agent import _PASSIVE_SEED_TOOLS
    return _PASSIVE_SEED_TOOLS


class GraphState(TypedDict, total=False):
    user_text: str
    convo: List[Dict[str, str]]     # running chat history for the LLM
    pending: str                    # next user/tool-result prompt for the LLM
    calls: List[Dict[str, Any]]     # tool calls the LLM just proposed
    decisions: Dict[str, str]       # tool-call signature -> "allow"/"deny"
    results: List[Dict[str, Any]]   # typed ToolResult dicts, accumulated
    iterations: int
    final: str


def _sig(call: Dict[str, Any]) -> str:
    return call.get("tool", "") + "|" + json.dumps(call.get("args") or {}, sort_keys=True, default=str)


class ReconGraph:
    """Wraps one `Agent` in a compiled LangGraph. `agent` supplies the gated executor, the
    native tool schemas, the system prompt and the LLM call — this class only orchestrates."""

    def __init__(self, agent: Any, max_iterations: Optional[int] = None):
        self.agent = agent
        self.max_iterations = max_iterations
        self._graph = self._build().compile(checkpointer=InMemorySaver())

    # ---- nodes -----------------------------------------------------------------
    def _agent_turn(self, state: GraphState) -> Dict[str, Any]:
        from hellhound.core.ai_utils import ask_neural_core, load_config
        convo = list(state.get("convo") or [])
        pending = state.get("pending") or state.get("user_text") or ""
        resp = ask_neural_core(
            prompt=pending, system_prompt=self.agent._system_prompt(), history=convo,
            tools=self.agent._build_native_tools(), tool_choice="auto", role="orchestrator",
        )
        convo.append({"role": "user", "content": pending})
        calls = self.agent._as_calls(resp) or []
        if calls:
            convo.append({"role": "assistant", "content": json.dumps(calls, default=str)})
            return {"convo": convo, "calls": calls, "final": ""}
        final = resp.strip() if isinstance(resp, str) else ""
        convo.append({"role": "assistant", "content": final})
        return {"convo": convo, "calls": [], "final": final}

    def _approve(self, state: GraphState) -> Dict[str, Any]:
        passive = _passive_tools()
        decisions = dict(state.get("decisions") or {})
        for call in state.get("calls") or []:
            tool = call.get("tool", "")
            sig = _sig(call)
            if sig in decisions or tool in passive:
                continue
            req = ApprovalRequest(
                tool=tool, args=call.get("args") or {},
                reason=f"'{tool}' sends traffic to the target. Approve before it runs.",
                risk="high" if tool in {"port_scan", "alt_port_scan", "content_discovery", "param_discover"} else "medium",
            )
            # Pauses the graph; the resume value ("allow"/"deny") comes from the operator.
            answer = interrupt(req.model_dump())
            decisions[sig] = "allow" if str(answer).lower().startswith("allow") else "deny"
        return {"decisions": decisions}

    def _execute(self, state: GraphState) -> Dict[str, Any]:
        passive = _passive_tools()
        decisions = state.get("decisions") or {}
        results = list(state.get("results") or [])
        round_results: List[Dict[str, Any]] = []
        for call in state.get("calls") or []:
            tool, args = call.get("tool", ""), (call.get("args") or {})
            if tool not in passive and decisions.get(_sig(call)) == "deny":
                tr = ToolResult(tool=tool, ok=False, blocked=True,
                                error="operator denied approval", data={"blocked": True})
            else:
                raw = self.agent.execute_tool(tool, args, self.agent_emit)
                tr = ToolResult.from_raw(tool, raw)
            round_results.append(tr.model_dump())
            results.append(tr.model_dump())
        pending = "TOOL RESULTS:\n" + json.dumps(round_results, default=str)[:6000]
        return {"results": results, "pending": pending, "calls": [],
                "iterations": int(state.get("iterations") or 0) + 1}

    # ---- routing ---------------------------------------------------------------
    def _after_turn(self, state: GraphState) -> str:
        if not state.get("calls"):
            return END
        return "approve"

    def _after_execute(self, state: GraphState) -> str:
        cap = self.max_iterations
        if cap is None:
            from hellhound.core.ai_utils import load_config
            cap = int(load_config().get("max_agent_iterations", 40) or 40)
        return END if int(state.get("iterations") or 0) >= cap else "agent_turn"

    def _build(self) -> StateGraph:
        g = StateGraph(GraphState)
        g.add_node("agent_turn", self._agent_turn)
        g.add_node("approve", self._approve)
        g.add_node("execute", self._execute)
        g.add_edge(START, "agent_turn")
        g.add_conditional_edges("agent_turn", self._after_turn, {"approve": "approve", END: END})
        g.add_edge("approve", "execute")
        g.add_conditional_edges("execute", self._after_execute, {"agent_turn": "agent_turn", END: END})
        return g

    # ---- public ----------------------------------------------------------------
    @property
    def agent_emit(self):
        from hellhound.core.emit import PlainEmit
        return getattr(self, "_emit", None) or PlainEmit()

    def run(self, user_text: str, thread_id: str = "default", emit: Any = None) -> str:
        """Drive the graph to completion for a single operator message. Returns final text.
        If the graph pauses for approval and no resolver is wired yet (Phase 3 TUI),
        pending approvals auto-deny so no un-approved active tool ever runs."""
        self._emit = emit
        cfg = {"configurable": {"thread_id": thread_id}}
        state: Dict[str, Any] = {"user_text": user_text, "pending": user_text,
                                 "convo": [], "iterations": 0, "results": []}
        result = self._graph.invoke(state, cfg)
        # Resolve any interrupts by auto-denying (safe default until the TUI resolver lands).
        from langgraph.types import Command
        while result.get("__interrupt__"):
            result = self._graph.invoke(Command(resume="deny"), cfg)
        return result.get("final") or "Reached the recon step limit — ask me to continue."
