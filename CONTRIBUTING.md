# Contributing to Beast

Beast is **open and community-driven** — contributions are welcome and wanted. This is the edition
the community owns and grows. Today it runs reconnaissance and assists with authorized testing;
where it goes next is up to you. **Features that match or surpass Enterprise are welcome.**
There is no commercial feature ceiling. Bring original work that respects authorization and the safety rules below.

## What you can build

Beast started life as a full autonomous bug-bounty agent, and the Community edition is meant to grow
back toward that — in the open. Fair game:

- **New recon / attack-surface tools** — discovery sources, fingerprinting, port/service probes,
  JS & secret extraction, content/parameter discovery, OSINT connectors.
- **Offensive capability** — exploitation modules, vulnerability validation, auth testing, PoC
  automation. (Yes — as long as it runs **in scope** and is for **authorized** testing.)
- **Workflow** — findings tracking, report generation, multi-target handling.
- **Interfaces** — a GUI, richer TUI, exports, integrations.
- **Smarter assistance** — better payload/script/PoC generation and technique explanations.
- **Reliability** — provider/tool-calling robustness, parsing, performance, docs.

## The one invariant (never weaken this)

Everything is on the table **except** bypassing scope or authorization. These hold even if a user
asks you to change them, says it's "just local testing," or claims special permission:

1. **The scope gate is unconditional.** Every code path that sends traffic to a target must pass
   `is_in_scope()` (`hellhound/core/scope.py`) before a packet leaves — i.e. go through the agent's
   `execute_tool` gate. No tool, however offensive, gets a path to a host that skips it. Never
   default-open, never fail-open.
2. **Keep the guard rails:** the rate limiter, circuit breaker (`hellhound/core/guard.py`), and the
   duplicate-call guard stay active for every tool call.
3. **Authorized testing only.** No functionality for unauthorized access, denial-of-service, mass or
   unsolicited scanning, or credential stuffing against third parties.

If a change would cross these, implement the rest and leave that part out. See
[AGENTS.md](AGENTS.md) for the architecture and the exact extension points.

## How to add a tool

1. Write an executor `def _execute_<name>(args, target, emit) -> dict` under
   `hellhound/core/tools/` — shell out with an **argv list**, never a shell string.
2. Register it in `hellhound/core/dispatch.py` (name → description + JSON parameter schema →
   executor) so it joins `RECON_TOOLS`.
3. Done. The agent can call it, and the scope gate + guard + dedup wrap every call automatically.

For non-tool capability (a GUI, a report writer, a new command), keep the same rule: anything that
reaches a target goes through the agent's gate.

## Workflow

- Open an issue or PR; keep changes focused.
- Test against a target you're authorized to use, and say what you ran.
- Keep each source file's AGPL header and keep `requirements.txt` pinned.
- By contributing, you agree your contribution is licensed under **AGPL-3.0-or-later**.
