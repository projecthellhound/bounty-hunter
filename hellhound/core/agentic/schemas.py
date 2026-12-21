"""Typed structures the agent graph passes around.

These are deliberately thin: the LLM proposes `ToolCall`s, the graph turns each into a
`ToolResult` by running it through the existing scope-gated `Agent.execute_tool`, and the
plan/approval types give the orchestration graph something strongly typed to route on.
The executors themselves still return plain dicts — `ToolResult.from_raw` adapts that dict
shape (the `error`/`blocked`/`skipped` keys the agent already uses) into a typed result so
the rest of the graph never has to re-interpret raw executor output.
"""
from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field

# Mirrors ai_utils.EFFORT_LEVELS. Kept here too so the agentic layer doesn't have to
# import the whole provider module just to validate an effort string.
EffortLevel = Literal["low", "medium", "high", "extra", "max"]
EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "extra", "max")

StepStatus = Literal["pending", "running", "done", "failed", "skipped", "blocked"]


class ToolCall(BaseModel):
    """A single tool the model wants to run. `args` is validated as a dict; the scope
    gate and the executor's own argument handling do the deeper validation."""

    model_config = {"extra": "forbid"}

    tool: str = Field(..., min_length=1)
    args: Dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    """Typed view of what an executor returned, so routing logic reads flags instead of
    re-parsing dicts. `data` keeps the full raw result for the LLM's result-analysis step."""

    model_config = {"extra": "forbid"}

    tool: str
    ok: bool = True
    blocked: bool = False
    skipped: bool = False
    error: Optional[str] = None
    data: Dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_raw(cls, tool: str, raw: Any) -> "ToolResult":
        """Adapt the plain dict an executor (or `Agent.execute_tool`) returns.

        Shapes handled (all already produced by the existing code):
          {"error": "...", "blocked": True}   -> a gate/guard refusal or failure
          {"skipped": True, "note": "..."}     -> dedup skip
          {...anything else...}                -> success, raw kept in `data`
        """
        if not isinstance(raw, dict):
            return cls(tool=tool, ok=False, error=f"non-dict result: {type(raw).__name__}",
                       data={"value": raw} if raw is not None else {})
        blocked = bool(raw.get("blocked"))
        skipped = bool(raw.get("skipped"))
        err = raw.get("error")
        return cls(
            tool=tool,
            ok=err is None and not blocked and not skipped and not raw.get("cancelled") and raw.get("ok") is not False,
            blocked=blocked,
            skipped=skipped,
            error=str(err) if err is not None else None,
            data=raw,
        )


class PlanStep(BaseModel):
    """One step in the agent's execution plan. A step may or may not map to a tool —
    reasoning/summary steps carry no tool."""

    model_config = {"extra": "forbid"}

    description: str
    tool: Optional[str] = None
    args: Dict[str, Any] = Field(default_factory=dict)
    status: StepStatus = "pending"


class ApprovalRequest(BaseModel):
    """Raised (via LangGraph `interrupt`) before a consequential tool runs. The server/TUI
    shows this to the operator, who allows or denies — the LLM cannot self-approve."""

    model_config = {"extra": "forbid"}

    tool: str
    args: Dict[str, Any] = Field(default_factory=dict)
    reason: str = "This operation needs operator approval before it runs."
    risk: Literal["low", "medium", "high"] = "medium"
