# Contributing to Beast Community Edition

**Beast Community is open and actively maintained — contributions are welcome and wanted.** This is
the edition the community grows. If it makes Beast a better recon / attack-surface mapper, or a more
helpful assistant for authorized testing, we want it.

## Great things to work on

- **New recon / surface tools** — discovery sources, fingerprinting, port/service probes, JS &
  secret extraction, content/parameter discovery, OSINT connectors.
- **Smarter assistance** — better payload/script/PoC generation, clearer technique explanations,
  sharper "what to test next" suggestions.
- **TUI & UX** — rendering, command palette, export formats, quality-of-life.
- **Reliability** — provider/tool-calling robustness, parsing, performance, docs.

## Adding a recon tool (it's small)

1. Write an executor `def _execute_<name>(args, target, emit) -> dict` in a module under
   `hellhound/core/tools/` (follow the existing ones — they shell out with an **argv list**, never a
   shell string).
2. Add a schema (description + JSON parameters) and register it in
   `hellhound/core/dispatch.py` so it joins `RECON_TOOLS`.
3. That's it — the agent can now call it, and every call automatically runs through the scope gate,
   rate limiter, circuit breaker, and dedup.

## The hard lines (please keep these)

These are what make Beast safe to publish and safe for people to run. Don't cross them:

- **Never add a generic shell / arbitrary-command tool**, and never add a tool that *auto-attacks*
  a target (runs exploitation or vulnerability validation against it). Beast **helps** the researcher
  attack — by generating payloads and scripts they run themselves — it doesn't attack for them.
- **Never weaken, bypass, default-open, or fail-open** the scope gate
  (`hellhound/core/scope.py::is_in_scope`), the rate limiter, or the circuit breaker
  (`hellhound/core/guard.py`). Every executed tool call stays gated.
- **No functionality for unauthorized access, DoS, mass unsolicited scanning, or credential
  stuffing.** Authorized testing only.
- Keep each source file's AGPL header, and keep dependencies pinned in `requirements.txt`.

## Workflow

Open an issue or PR. Keep changes focused, test against a target you're authorized to use, and note
what you ran. By contributing, you agree your contribution is licensed under **AGPL-3.0-or-later**.
