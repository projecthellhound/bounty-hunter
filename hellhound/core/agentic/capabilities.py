"""Map Beast's model controls onto the parameters each provider/model actually supports.

§3 of the agentic brief: reasoning effort and model params must map to *real* API
parameters — never simulated through prompt text, never surfaced as a control a model
doesn't honour. This module is the single source of truth for "what does this exact
model support, and how do our five effort levels (low/medium/high/extra/max) translate
into its native knobs." The provider call functions in `ai_utils` consume `resolve()`
(wired in a later phase); the TUI/model UI consumes `capabilities_for()` to grey out
controls a model can't use.

Nothing here makes network calls — it's pure classification + translation, so it's cheap
to call per request and trivial to unit-test.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field

from hellhound.core.agentic.schemas import EFFORT_LEVELS, EffortLevel

# ── effort translation tables (our 5 levels -> each provider's native scale) ──────────
# Anthropic Claude 4.6+/5 family: output_config.effort accepts low|medium|high|xhigh|max.
_EFFORT_TO_CLAUDE = {"low": "low", "medium": "medium", "high": "high", "extra": "xhigh", "max": "max"}
# OpenAI reasoning models: reasoning_effort accepts low|medium|high. extra/max fold to high.
_EFFORT_TO_OPENAI = {"low": "low", "medium": "medium", "high": "high", "extra": "high", "max": "high"}
# Gemini 2.5 thinkingConfig.thinkingBudget is a token budget (int; -1 = dynamic).
_EFFORT_TO_GEMINI_BUDGET = {"low": 1024, "medium": 4096, "high": 8192, "extra": 16384, "max": -1}
# Legacy Claude (pre-4.6) thinking is a fixed token budget, not adaptive. 0 => thinking off.
_EFFORT_TO_CLAUDE_BUDGET = {"low": 0, "medium": 4096, "high": 8192, "extra": 12288, "max": 16384}


class ModelCapabilities(BaseModel):
    """What a specific (provider, model) pair supports. Drives both param resolution and
    which controls the UI should enable."""

    model_config = {"extra": "forbid"}

    provider: str
    model: str
    reasoning: bool = False        # exposes a real reasoning/thinking effort knob
    temperature: bool = True       # accepts a sampling temperature
    context_window: bool = False   # caller can set the context window (Ollama num_ctx)
    max_output_tokens: bool = True  # accepts an output-token cap
    notes: str = ""


class ResolvedParams(BaseModel):
    """Normalised result of `resolve()`. `extra` holds provider-specific wire kwargs the
    call layer passes straight through (e.g. Claude's effort/thinking, OpenAI's
    reasoning_effort, Gemini's thinkingBudget, Ollama's num_ctx)."""

    model_config = {"extra": "forbid"}

    provider: str
    model: str
    effort: EffortLevel
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None  # None when the model rejects temperature
    stream: bool = True
    thinking: bool = False               # request a thinking/reasoning pass
    extra: Dict[str, Any] = Field(default_factory=dict)


# ── model-family classification (by id substring — providers don't expose a capability API
#    uniformly, and NIM/Ollama serve arbitrary ids, so substring matching is the pragmatic
#    approach the existing code already uses for reasoning detection) ───────────────────

def _is_openai_reasoning(model: str) -> bool:
    m = model.lower()
    return m.startswith(("o1", "o3", "o4")) or m.startswith("gpt-5") or "reasoning" in m


def _is_claude_modern(model: str) -> bool:
    """Claude models on the adaptive-thinking + effort API (4.6 and later, Sonnet 5,
    Fable 5). These REMOVE temperature and reject budget_tokens; they take
    output_config.effort + thinking:{type:"adaptive"}. Older Claude (3.x/4.0/4.1/4.5,
    sonnet-4-5, opus-4-5) keep temperature and use thinking budget_tokens."""
    m = model.lower()
    if "fable" in m or "sonnet-5" in m or "opus-5" in m or "haiku-4-5" in m:
        return True
    # claude-opus-4-6/4-7/4-8, claude-sonnet-4-6
    for fam, floor in (("opus-4-", 6), ("sonnet-4-", 6)):
        if fam in m:
            try:
                minor = int(m.split(fam, 1)[1][0])
                return minor >= floor
            except (ValueError, IndexError):
                return False
    return False


def _is_nvidia_reasoning(model: str) -> bool:
    m = model.lower()
    return any(k in m for k in ("nemotron", "deepseek-r1", "qwq", "reasoning", "thinking"))


def _is_gemini_thinking(model: str) -> bool:
    m = model.lower()
    return "2.5" in m or "3.0" in m or "-thinking" in m


def capabilities_for(provider: str, model: str) -> ModelCapabilities:
    """Classify what (provider, model) supports. `model` may be empty (use defaults)."""
    p = (provider or "").lower().strip()
    model = model or ""

    if p == "anthropic":
        modern = _is_claude_modern(model)
        return ModelCapabilities(
            provider=p, model=model, reasoning=True,
            temperature=not modern,  # removed on 4.6+/5 (sending it 400s)
            notes="adaptive thinking + output_config.effort" if modern
                  else "legacy thinking budget_tokens + temperature",
        )
    if p == "openai":
        reasoning = _is_openai_reasoning(model)
        return ModelCapabilities(
            provider=p, model=model, reasoning=reasoning,
            temperature=not reasoning,  # reasoning models reject temperature
            notes="reasoning_effort" if reasoning else "chat (temperature)",
        )
    if p in ("nvidia", "nim"):
        return ModelCapabilities(
            provider="nvidia", model=model, reasoning=_is_nvidia_reasoning(model),
            temperature=True, notes="NIM OpenAI-compatible",
        )
    if p == "gemini":
        return ModelCapabilities(
            provider=p, model=model, reasoning=_is_gemini_thinking(model),
            temperature=True, notes="thinkingConfig.thinkingBudget" if _is_gemini_thinking(model) else "chat",
        )
    if p in ("ollama", "local"):
        return ModelCapabilities(
            provider="ollama", model=model, reasoning=False, temperature=True,
            context_window=True, notes="local; num_predict/num_ctx; no native effort",
        )
    # Unknown provider: assume a plain chat model.
    return ModelCapabilities(provider=p, model=model, reasoning=False, temperature=True)


def resolve(
    provider: str,
    model: str,
    *,
    effort: str = "medium",
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    stream: bool = True,
) -> ResolvedParams:
    """Translate requested controls into what this model will actually accept.

    Drops temperature for models that reject it, turns effort into the provider's native
    reasoning knob (into `extra`), and leaves `thinking` set when the model has a reasoning
    pass to request. The call layer reads `extra` and applies it per provider."""
    eff: EffortLevel = effort if effort in EFFORT_LEVELS else "medium"  # type: ignore[assignment]
    caps = capabilities_for(provider, model)
    extra: Dict[str, Any] = {}
    thinking = False

    if caps.provider == "anthropic" and _is_claude_modern(model):
        # Claude 4.6+/5: adaptive thinking + output_config.effort; temperature is removed.
        extra["effort"] = _EFFORT_TO_CLAUDE[eff]
        thinking = eff != "low"            # low => thinking off; otherwise adaptive
        extra["thinking"] = "adaptive" if thinking else "off"
    elif caps.provider == "anthropic":
        # Legacy Claude (3.x/4.0/4.1/4.5): fixed thinking budget_tokens, keeps temperature.
        budget = _EFFORT_TO_CLAUDE_BUDGET[eff]
        thinking = budget > 0
        extra["thinking"] = "budget" if thinking else "off"
        if thinking:
            extra["budget_tokens"] = budget
    elif caps.provider == "openai" and caps.reasoning:
        extra["reasoning_effort"] = _EFFORT_TO_OPENAI[eff]
        thinking = True
    elif caps.provider == "gemini" and caps.reasoning:
        extra["thinking_budget"] = _EFFORT_TO_GEMINI_BUDGET[eff]
        thinking = eff != "low"
    elif caps.provider == "nvidia" and caps.reasoning:
        thinking = eff != "low"            # NIM reasoning models gate on a thinking flag
        extra["reasoning"] = thinking

    temp = temperature if caps.temperature else None
    return ResolvedParams(
        provider=caps.provider, model=model, effort=eff,
        max_tokens=max_tokens, temperature=temp, stream=stream,
        thinking=thinking, extra=extra,
    )
