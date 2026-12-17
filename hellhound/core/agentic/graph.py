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
    advice: str                     # latest advisor guidance (advisor pairing only)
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
        self._emit = None
        self._on_token: Optional[Callable[[str], None]] = None
        self._cancel_check: Optional[Callable[[], bool]] = None
        self.last_convo: List[Dict[str, str]] = []

    # ---- nodes -----------------------------------------------------------------
    def _advise(self, state: GraphState) -> Dict[str, Any]:
        """Opt-in advisor: a strong model (synthesizer tier) gives strategic guidance that
        the executor (orchestrator tier) follows. No-op (and no extra LLM call) unless
        advisor_enabled. The advisor never calls tools — it only advises."""
        from hellhound.core.ai_utils import ask_neural_core, load_config
        if not load_config().get("advisor_enabled"):
            return {"advice": state.get("advice") or ""}
        if self._cancel_check and self._cancel_check():
            return {"advice": state.get("advice") or ""}
        results = state.get("results") or []
        recent = json.dumps(results[-4:], default=str)[:2000]
        goal = state.get("user_text") or ""
        strat = (f"You are the strategic ADVISOR for an authorised recon agent.\n"
                 f"Operator goal: {goal}\n"
                 f"Recent tool results (may be empty at the start):\n{recent or '(none yet)'}\n\n"
                 "Give brief, concrete guidance for the next step: which recon tools/techniques "
                 "to prioritise and why, what to avoid, and when to stop. Do NOT call tools or "
                 "invent results — advise in 3-5 sentences.")
        self._emit_status("consulting advisor")
        advice = ask_neural_core(
            prompt=strat, system_prompt="You are a senior reconnaissance strategist.",
            role="synthesizer", tools=None, cancel_check=self._cancel_check,
        )
        return {"advice": advice if isinstance(advice, str) else (state.get("advice") or "")}

    def _agent_turn(self, state: GraphState) -> Dict[str, Any]:
        from hellhound.core.ai_utils import ask_neural_core
        convo = list(state.get("convo") or [])
        if self._cancel_check and self._cancel_check():
            return {"convo": convo, "calls": [], "final": state.get("final") or ""}
        pending = state.get("pending") or state.get("user_text") or ""
        system = self.agent._system_prompt()
        advice = state.get("advice")
        if advice:
            system += f"\n\nADVISOR GUIDANCE (follow this strategy for your next tool choices):\n{advice}"
        resp = ask_neural_core(
            prompt=pending, system_prompt=system, history=convo,
            tools=self.agent._build_native_tools(), tool_choice="auto", role="orchestrator",
            on_token=self._on_token, cancel_check=self._cancel_check,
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
        emit = self.agent_emit
        for call in state.get("calls") or []:
            tool, args = call.get("tool", ""), (call.get("args") or {})
            if tool not in passive and decisions.get(_sig(call)) == "deny":
                tr = ToolResult(tool=tool, ok=False, blocked=True,
                                error="operator denied approval", data={"blocked": True})
            else:
                if hasattr(emit, "tool_start"):
                    try:
                        emit.tool_start(tool, args)
                    except Exception:  # noqa: BLE001
                        pass
                raw = self.agent.execute_tool(tool, args, emit)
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
        if self._cancel_check and self._cancel_check():
            return END
        cap = self.max_iterations
        if cap is None:
            from hellhound.core.ai_utils import load_config
            cap = int(load_config().get("max_agent_iterations", 40) or 40)
        return END if int(state.get("iterations") or 0) >= cap else "advise"

    def _build(self) -> StateGraph:
        g = StateGraph(GraphState)
        g.add_node("advise", self._advise)       # no-op unless advisor_enabled
        g.add_node("agent_turn", self._agent_turn)
        g.add_node("approve", self._approve)
        g.add_node("execute", self._execute)
        g.add_edge(START, "advise")
        g.add_edge("advise", "agent_turn")
        g.add_conditional_edges("agent_turn", self._after_turn, {"approve": "approve", END: END})
        g.add_edge("approve", "execute")
        g.add_conditional_edges("execute", self._after_execute, {"advise": "advise", END: END})
        return g

    # ---- public ----------------------------------------------------------------
    @property
    def agent_emit(self):
        from hellhound.core.emit import PlainEmit
        return getattr(self, "_emit", None) or PlainEmit()

    def run(self, user_text: str, thread_id: Optional[str] = None, emit: Any = None,
            on_token: Optional[Callable[[str], None]] = None,
            cancel_check: Optional[Callable[[], bool]] = None,
            on_approval: Optional[Callable[[Dict[str, Any]], str]] = None,
            history: Optional[List[Dict[str, str]]] = None) -> str:
        """Drive the graph to completion for one operator message; return the final text.

        on_token / cancel_check stream and cancel exactly as the classic loop does.
        on_approval(approval_dict) -> "allow"/"deny" resolves each active-tool interrupt;
        when it's None (or raises) the approval is DENIED, so no un-approved active tool
        ever runs. `history` seeds cross-message memory and the updated transcript is left
        on `self.last_convo` for the caller to persist."""
        import uuid
        from langgraph.types import Command

        self._emit = emit
        self._on_token = on_token
        self._cancel_check = cancel_check
        # Fresh checkpoint thread per message: cross-message memory rides on `history`
        # (seeded below), while the checkpointer only needs to survive this message's
        # interrupt/resume cycle. Persistent cross-session checkpoints are a later phase.
        cfg = {"configurable": {"thread_id": thread_id or uuid.uuid4().hex}}

        self._emit_status(f"planning · {self._model_line()}")
        state: Dict[str, Any] = {
            "user_text": user_text, "pending": user_text,
            "convo": list((history or [])[-12:]), "iterations": 0, "results": [],
        }
        result = self._graph.invoke(state, cfg)
        while result.get("__interrupt__"):
            req = result["__interrupt__"][0].value or {}
            decision = "deny"
            if on_approval is not None:
                try:
                    self._emit_status(f"awaiting approval · {req.get('tool', '?')}")
                    decision = "allow" if str(on_approval(req)).lower().startswith("allow") else "deny"
                except Exception:  # noqa: BLE001 — a broken resolver must fail closed
                    decision = "deny"
            result = self._graph.invoke(Command(resume=decision), cfg)

        self.last_convo = list(result.get("convo") or [])[-24:]
        return result.get("final") or "Reached the recon step limit — ask me to continue."

    # ---- observability ---------------------------------------------------------
    def _model_line(self) -> str:
        try:
            from hellhound.core.ai_utils import load_config
            cfg = load_config()
            prov = str(cfg.get("orchestrator_provider") or cfg.get("ai_provider") or "ollama")
            model = str(cfg.get("orchestrator_model") or cfg.get("ai_model") or "(default)")
            # NVIDIA model ids already carry a "nvidia/" prefix — don't double it.
            label = model if model.startswith(f"{prov}/") else f"{prov}/{model}"
            return f"{label} · effort={cfg.get('effort_level', 'medium')}"
        except Exception:  # noqa: BLE001
            return "model unknown"

    def _emit_status(self, msg: str) -> None:
        emit = self._emit
        fn = getattr(emit, "info", None) if emit else None
        if callable(fn):
            try:
                fn(f"[dim]⋯ {msg}[/dim]")
            except Exception:  # noqa: BLE001
                pass
