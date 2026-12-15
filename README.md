<div align="center">

<img src="Images/hellhound.gif" alt="Beast — Bounty Hunter" width="100%"/>

# 🐾 Beast — Community Edition

### Your AI recon partner for bug-bounty hunting — maps the attack surface, then helps you hit it.

<sub><b>asset discovery → probe → fingerprint → map</b> &nbsp;·&nbsp; then <b>writes you the payloads & scripts</b> to test what it found &nbsp;·&nbsp; driven by <b>your own LLM</b> &nbsp;·&nbsp; runs <b>free</b> on NVIDIA NIM or local Ollama</sub>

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

## What it does

- **Asset & subdomain discovery** — `subfinder`, `crt.sh`, permutation + DNS resolution, ASN expansion.
- **DNS & HTTP probing** — resolution, live-host detection, `.well-known`, URL probing.
- **Fingerprinting** — TLS certs, favicon hashes, service identification.
- **Port & service discovery** — `naabu` port scans, alternate web ports.
- **Content & parameter discovery** — directory/file enumeration (`ffuf`), hidden-param mining.
- **Crawling & JS intel** — `katana`, `gf` pattern triage, JS endpoint/secret extraction.
- **Passive OSINT** — Wayback / waymore / OTX / urlscan / VirusTotal, company intel, cloud assets, dorking.
- **🧠 Offensive assistance** — generates payloads, scripts, and PoCs for *your* authorized testing.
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

**Requirements:** Python 3.10+, Linux / macOS / WSL2, and an LLM (a free NVIDIA NIM key or local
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
| **NVIDIA NIM** — *recommended* | **Free** credits, no GPU | free key at **[build.nvidia.com](https://build.nvidia.com/)** → `/apikey nvidia <key>` → `/model nvidia nvidia/nemotron-3-ultra-550b-a55b` |
| **Claude / Gemini / OpenAI** | Paid API | `/apikey openai <key>` → `/model openai gpt-4o` |
| **Ollama** | Free, offline | `ollama pull qwen2.5:32b` → `/model ollama qwen2.5:32b` *(32B+ for solid tool-calling)* |

> **New here?** Grab a free NVIDIA key at [build.nvidia.com](https://build.nvidia.com/) — no GPU, no
> card — browse model IDs at [build.nvidia.com/models](https://build.nvidia.com/models). Keys live in
> `~/.beast/config.json`; only you hold them.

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

## 🤝 Contributing — help grow Beast

**This edition is open and actively maintained — contributions are welcome and wanted.** The tool
list isn't a cage: if it's recon or attack-surface mapping, it belongs here. Adding a tool is small
— write an executor, register it in `dispatch.py` with a schema, and it's available to the agent.
Ideas that fit: new discovery sources, smarter fingerprinting, better JS/secret extraction, richer
payload/script generation, nicer TUI. See **[CONTRIBUTING.md](CONTRIBUTING.md)**.

The only hard lines: never add a generic shell or a tool that *auto-attacks* a target, and never
weaken the scope gate, rate limiter, or circuit breaker. Help the researcher — don't attack for them.

> ### 📌 Beast Community vs. Beast Enterprise
> Beast started as a full, open-source autonomous bug-bounty agent (recon → exploit → verify →
> report). It was later **acquired**, and the complete automated product is now **Beast Enterprise**.
> This **Community Edition** is the part that stays free and open (AGPL-3.0): the recon &
> attack-surface mapper, plus the offensive-assistance smarts. Fully automated exploitation,
> vulnerability verification, findings & reports, the GUI, and team features live in Enterprise.
> Community is community-driven — grow it.

---

## ⚖️ Authorized use only

Beast is for testing systems **you own or are explicitly authorized to test** (an active bug-bounty
scope, a written pentest authorization, your own lab). The scope gate keeps what Beast *runs* in
bounds, and anything it writes for you is yours to use responsibly, in scope, and within the law.

## License

[GNU AGPL-3.0-or-later](LICENSE) · Copyright (C) 2026 Sree Danush S
