<div align="center">

<img src="Images/hellhound.gif" alt="Beast — Bounty Hunter" width="100%"/>

# Beast — Community Edition

### Your AI recon partner for bug-bounty hunting — maps the attack surface, then helps you hit it.

<sub><b>asset discovery → probe → fingerprint → map</b> &nbsp;·&nbsp; then <b>writes you the payloads & scripts</b> to test what it found &nbsp;·&nbsp; driven by <b>your own LLM</b> &nbsp;·&nbsp; runs <b>free</b> on NVIDIA NIM or local Ollama</sub>

[![CI](https://github.com/projecthellhound/bounty-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/projecthellhound/bounty-hunter/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL%20v3-blue.svg?style=flat-square)](LICENSE)
![status](https://img.shields.io/badge/status-active%20·%20contributions%20welcome-brightgreen?style=flat-square)
![interface](https://img.shields.io/badge/interface-TUI-green?style=flat-square)
<img src="https://img.shields.io/badge/AI-Ollama%20%7C%20NVIDIA%20NIM%20%7C%20Claude%20%7C%20Gemini%20%7C%20OpenAI-red?style=flat-square" alt="AI"/>
<img src="https://img.shields.io/badge/Recon-Subfinder%20%7C%20HTTPX%20%7C%20Naabu%20%7C%20Katana%20%7C%20FFUF%20%7C%20DNSX-orange?style=flat-square" alt="Toolchain"/>

</div>

---

## Why Beast

Most recon tools dump a wall of hosts and leave you to make sense of it. **Beast is an agent.**
You talk to it in plain language; it drives a real recon toolchain, keeps a live model of the
target's attack surface, and explains what matters — then it goes a step further:

> **It doesn't just find the surface — it helps you test it.** Spot an interesting parameter? Ask
> *"give me a fuzzing script for this endpoint"* or *"write a payload to try for this reflected
> value"* and Beast writes it for you to run in your own authorized testing. Like a coding
> assistant that happens to know offensive security.

Beast **runs** reconnaissance for you (scoped, in code), and **assists** with everything around it —
payloads, custom scripts, PoCs, technique explanations, next-step suggestions. What it won't do is
fire exploits at the target itself or touch anything out of scope; that stays your call, in your
engagement.

---

## Why not just use Claude Code — or any AI with a shell?

Fair question — a general coding AI with shell access *will* run recon commands for you. The
difference is everything that keeps you safe and effective on a real program:

- **It won't touch anything out of scope — ever.** Point a generic shell-AI at a target and it does
  whatever the prompt leads to, including firing a request at a host you aren't authorized to test.
  On a bug-bounty program, one out-of-scope request can get you removed — or into legal trouble.
  Beast checks **every** call against your scope *in code* and refuses before a packet leaves. A
  shell is only safe if it's behind that gate; ungated, it's exactly the risk. That guarantee is the
  whole reason Beast exists.
- **It's a recon agent, not a command runner.** Beast already knows the toolchain (`subfinder`,
  `httpx`, `naabu`, `katana`, `ffuf`, `gau`/`gf`, `waymore`…), drives it in the right order, feeds
  each result into the next step, and keeps a live, scoped model of the attack surface — instead of
  you prompting one command at a time.
- **It won't hammer a live target.** A per-host rate limiter, circuit breaker, and dedup guard wrap
  every call, so you don't get yourself rate-limited or flagged. A raw shell has none of that.
- **It remembers the target.** Hosts, tech, open ports, parameters, secrets, and crawl trees persist
  across the session and get reused — no re-pasting context every turn.
- **It helps you attack, on your terms.** It writes the payloads, scripts, and PoCs for the leads it
  found — for *you* to run in *your* authorized engagement — rather than firing exploits itself.

Short version: a shell-AI does whatever you type. Beast is purpose-built so that "whatever you type"
can never leave your authorized scope.

---

## What it does

- **Asset & subdomain discovery** — `subfinder`, `crt.sh`, permutation + DNS resolution, ASN expansion.
- **DNS & HTTP probing** — resolution, live-host detection, `.well-known`, URL probing.
- **Fingerprinting** — TLS certs, favicon hashes, service identification.
- **Port & service discovery** — `naabu` port scans, alternate web ports.
- **Content & parameter discovery** — directory/file enumeration (`ffuf`), hidden-param mining.
- **Crawling & JS intel** — `katana`, `gf` pattern triage, JS endpoint/secret extraction.
- **Passive OSINT** — Wayback / waymore / OTX / urlscan / VirusTotal, company intel, cloud assets, dorking.
- **Offensive assistance** — generates payloads, scripts, and PoCs for *your* authorized testing.
- **Real agentic engine** — a **LangGraph** state machine (plan → approve → execute → re-plan),
  not a prompt wrapper: human-in-the-loop approval for target-hitting tools, reasoning-effort
  mapped to each provider's *real* API params, and an optional advisor pairing (a strong model
  strategizes, a cheap one executes). Toggle with `/agentic on`; configure by click in `Ctrl+S`.
- **Any LLM** — Ollama (local/free), NVIDIA NIM (free credits), Claude, Gemini, OpenAI.
- **Output** — rendered Markdown in the TUI, plus `/export` to text or JSON.

---

## How it works

1. **Set a target** (`/target example.com`). Scope defaults to that host + its subdomains and is
   enforced in code — a call against anything out of scope is refused before it runs.
2. **Ask for what you want** in plain language. Your LLM picks the right recon tool, Beast runs it,
   feeds the result back, and iterates until the surface is mapped.
3. **Every executed tool is gated** — scope gate, per-host rate limiter, circuit breaker, and a
   dedup guard wrap each call. Beast only ever *runs* recon tools, only within scope.
4. **Get a recon brief** in Markdown, `/export` it, and ask Beast to **write the scripts/payloads**
   to test the leads it found.

---

## Install

**Requirements:** Python 3.11+, Linux / macOS / WSL2, and an LLM (a free NVIDIA NIM key or local
Ollama is enough).

```bash
git clone https://github.com/projecthellhound/bounty-hunter.git
cd bounty-hunter
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
beast
```

**Recon toolchain** — Beast shells out to standard binaries when they're on your `PATH`; missing
ones are just reported:

```bash
go install github.com/projectdiscovery/pdtm/cmd/pdtm@latest && pdtm -ia  # subfinder, httpx, naabu, dnsx, katana, …
go install github.com/ffuf/ffuf/v2@latest                               # content discovery
go install github.com/lc/gau/v2/cmd/gau@latest github.com/tomnomnom/gf@latest
pip install waymore arjun
```

**Bring your own AI** — set it from inside `beast` with `/apikey` and `/model`:

| Provider | Cost | Setup |
|---|---|---|
| **NVIDIA NIM** — *free to start* | **Free** credits, no GPU | free key at **[build.nvidia.com](https://build.nvidia.com/)** → `/apikey nvidia <key>` |
| **Claude** | Paid API | `/apikey anthropic <key>` *(optionally `/model anthropic <model>`)* |
| **Gemini / OpenAI** | Paid API | `/apikey gemini <key>` · `/apikey openai <key>` |
| **Ollama** | Free, offline | `ollama pull qwen2.5:32b` → `/model ollama qwen2.5:32b` *(32B+ for solid tool-calling)* |

> **New here?** Grab a free NVIDIA key at [build.nvidia.com](https://build.nvidia.com/) — no GPU, no
> card — browse model IDs at [build.nvidia.com/models](https://build.nvidia.com/models). Keys live in
> `~/.beast-community/config.json`; only you hold them.

On a fresh install `/apikey <provider> <key>` is enough on its own — **whichever key you store
first becomes the active provider for both tiers**, whatever it is. NVIDIA is only the default
suggestion because it's free to start; a Claude user just runs `/apikey anthropic <key>` and the
whole pipeline routes to Claude. The `/model` step is only for pinning a *specific* model —
`/model gpt-4o`, `/model claude-opus-4-20250514`, `/model nvidia/nemotron-3-ultra-550b-a55b`;
the provider is inferred from the id, so you rarely need to name it.
Run `/model` with no arguments any time to see what's routing **and every model you can reach**:

```
AI routing
  orchestrator  nvidia / nvidia/nemotron-3-ultra-550b-a55b
  synthesizer   nvidia / nvidia/nemotron-3-ultra-550b-a55b
  keys stored   nvidia

available models (pick any — one key unlocks every id a provider serves):
  [OLLAMA   ] qwen2.5:32b
  [NVIDIA   ] nvidia/nemotron-3-ultra-550b-a55b   ← orchestrator, synthesizer
  [NVIDIA   ] nvidia/nemotron-3.5-lightning-30b-a3b
```

Beast runs two tiers — the **orchestrator** picks tools, the **synthesizer** writes the analysis.
Point them at different providers with `/model orchestrator ollama qwen2.5:32b` (cheap local
tool-calling) and `/model synthesizer nvidia <model>` (heavy reasoning) if you want.

---

## Quick start

```
› /target example.com
› enumerate subdomains, resolve them, and probe the live ones
› which hosts expose non-standard ports or interesting tech?
› I see a 'redirect' param on login.example.com — write me a script to test it for open redirect
› /export json
```

Type `/` for the palette. Commands: `/target`, `/scope`, `/show`, `/export json|text`,
`/model`, `/apikey`, `/help`. Everything else is a natural-language request.

---

## Use Beast as a Claude plugin

Prefer to drive Beast from **Claude Code**? Install the `beast` plugin: Claude does the
thinking and calls Beast's recon tools over MCP, while Beast runs them behind the same
unconditional scope gate. **Recon only — no exploitation — and recon runs locally on your
machine.**

**Prerequisites:** Python **3.11+** on your `PATH` as `python3`, and the recon binaries for
full coverage (subfinder, httpx, naabu, dnsx, katana, ffuf, gau, waymore, jsluice, gf, dig).
The plugin's `check_tools` reports what's missing; it never installs anything for you.

**Install:**

1. Download **`beast-plugin-v<version>.zip`** from the [latest GitHub Release](https://github.com/projecthellhound/bounty-hunter/releases) and unzip it.
2. In Claude Code:
   ```
   /plugin marketplace add /absolute/path/to/the/unzipped/folder
   /plugin install beast@beast
   ```
   First run builds a private virtualenv under the plugin's data dir (one-time; needs network).
   To try it for a single session without installing: `claude --plugin-dir /path/to/unzipped`.

**Full step-by-step, prerequisites, tool list, and troubleshooting: [PLUGIN_SETUP.md](PLUGIN_SETUP.md).**

**How scope works:** Claude asks you for the program name and the exact in-scope and
out-of-scope entries (paste them from the program's official scope page), then calls
`set_scope`. **Until a scope is set, every recon tool refuses.** Out-of-scope targets are
blocked by the gate even if asked for.

> **Never auto-allow the `set_scope` tool.** Approving `set_scope` is how *you* authorize
> what Beast may touch — review the program and the in/out scope every time. The server
> cannot verify authorization; **your approval is the authorization.**

---

## Contributing — this is yours to grow

Beast is **open and community-driven.** Today it runs recon and assists with your testing — but it's
built to grow into a full autonomous bug-bounty agent, and **that's up to the community.** New
discovery sources, exploitation modules, vulnerability validation, reporting, a GUI — all of it is
fair game, as long as every action against a target stays behind the **scope gate** and the work is
**authorized**. Adding a tool is small (an executor + a line in `dispatch.py`).

The invariant never changes: no path touches a host without passing `is_in_scope`, and it's for
**authorized testing only** — no unauthorized access, DoS, mass scanning, or credential stuffing.

**Start here:** [CONTRIBUTING.md](CONTRIBUTING.md) (how to contribute) · [AGENTS.md](AGENTS.md)
(hand this to Claude Code or any AI to pick up the work).

> ### Beast Community vs. Beast Enterprise
> Beast began as a full, open-source autonomous bug-bounty agent (recon → exploit → verify →
> report). That complete, fully-automated version is now **Beast Enterprise**, and it's **private
> — it has been licensed to a company to launch as a commercial product**, so it isn't the code
> shipped here. What stays free and open (AGPL-3.0) is this **Community Edition**: the recon &
> attack-surface base. It ships focused on recon + testing assistance — but nothing stops the
> community from growing it back toward a full agent. Enterprise is the done-for-you product;
> Community is the one you build.

---

## Authorized use only

Beast is for testing systems **you own or are explicitly authorized to test** (an active bug-bounty
scope, a written pentest authorization, your own lab). The scope gate keeps what Beast *runs* in
bounds, and anything it writes for you is yours to use responsibly, in scope, and within the law.

## License

[GNU AGPL-3.0-or-later](LICENSE) · Copyright (C) 2026 Sree Danush S
