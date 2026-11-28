<p align="center">
  <img src="Images/hellhound.gif" alt="Hellhound Bounty Hunter Animation" width="100%"/>
</p>

<h1 align="center">BOUNTY HUNTER</h1>

<p align="center">
  <b>The autonomous AI bug-bounty agent that <ins>exploits</ins>, not just scans — runs as <code>beast</code>, built by Project Hellhound.</b>
  <br><br>
  <i>Point it at a target in plain English. It runs the recon, <b>finds and exploits</b> the bug — XSS proven by a real <code>alert()</code> firing in a headless browser, SSRF driven all the way to cloud-metadata IAM credentials, IDOR chained into account takeover — verifies it with a live class-specific check, and writes a submission-ready report. All behind a scope gate that cannot be bypassed.</i>
</p>

<p align="center">
  <sub><b>recon → exploit → verify → report, on its own</b> &nbsp;·&nbsp; learns mid-hunt from <b>15k+ disclosed HackerOne reports</b> &nbsp;·&nbsp; refuses to file a bug it can't prove &nbsp;·&nbsp; runs <b>free</b> on Ollama / NVIDIA NIM</sub>
</p>

<p align="center">
  <a href="https://github.com/projecthellhound/bounty-hunter/stargazers"><img src="https://img.shields.io/github/stars/projecthellhound/bounty-hunter?style=flat-square&color=gold" alt="GitHub Stars"/></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10+-blue?style=flat-square&logo=python&logoColor=white" alt="Python Version"/></a>
  <a href="https://github.com/projecthellhound/bounty-hunter/releases"><img src="https://img.shields.io/badge/Release-v13.21-red?style=flat-square" alt="Release Version"/></a>
  <img src="https://img.shields.io/badge/AI--Powered-Ollama%20%7C%20NVIDIA%20NIM%20%7C%20Claude%20%7C%20Gemini%20%7C%20OpenAI-red?style=flat-square" alt="AI Support"/>
  <img src="https://img.shields.io/badge/Recon-Shuffledns%20%7C%20AlterX%20%7C%20DNSX%20%7C%20Naabu%20%7C%20HTTPX%20%7C%20FFUF%20%7C%20Gowitness-orange?style=flat-square" alt="Recon Toolchain"/>
  <img src="https://img.shields.io/badge/Platform-Linux%20%7C%20macOS%20%7C%20WSL2-lightgrey?style=flat-square" alt="Platform"/>
  <img src="https://img.shields.io/badge/License-GPLv3-blue?style=flat-square" alt="License"/>
</p>

<p align="center">
  <a href="#what-is-this">What Is This?</a> ·
  <a href="#how-it-works">How It Works</a> ·
  <a href="#installation--setup">Installation</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#capabilities">Capabilities</a> ·
  <a href="#roadmap--whats-next">Roadmap</a> ·
  <a href="#contributing">Contributing</a> ·
  <a href="#license">License</a>
</p>

---

## What Is This?

**Bounty Hunter** (nickname **"Beast"**) is an **autonomous AI agent for bug bounty and penetration testing**, built by **Project Hellhound**. Give it a target and a goal in plain English — it runs the recon, finds *and exploits* the vulnerability, and writes a submission-ready report, all behind a scope gate that can't be bypassed. Built for **bug-bounty hunters and pentesters** running against real programs; it also handles training labs and CTF environments.

**What makes it different:**

- **It exploits, not just scans.** It proves DOM and stored XSS by firing a real `alert()` in a headless browser, forges JWTs, and chains IDOR into account takeover — then runs a live `verify_finding` check before recording anything. You get confirmed bugs, not a wall of maybes.
- **It refuses to fabricate findings.** A "privileged access" or "solved" claim is rejected unless the captured HTTP responses actually back it. No hallucinated criticals, no reports that collapse at triage.
- **It remembers.** A persistent per-target blackboard (tokens, credentials, cookies, open ports, crawl trees, screenshots) under `~/.beast/targets/<target>/` lets hunts resume across sessions with no context loss.
- **Unconditional scope gate.** Every network call is scope-checked before a packet leaves; out-of-scope targets are blocked, always.
- **Free to run.** Works on free NVIDIA NIM credits, commercial APIs (Claude, Gemini, OpenAI), or fully offline via Ollama.

**Three ways to drive it:**

- **Desktop GUI** (`beast --gui`) — a native desktop application window with a three-pane layout: targets on the left, live agent chat in the center, findings + running actions on the right. Markdown reports rendered inline, plus **the Brain** — a live knowledge graph of every skill, tool, lesson learned, and target finding (below).
- **Interactive terminal** (`beast`) — a full-screen TUI with live streaming, collapsible tool cards, a findings browser, and a command palette.
- **Headless** (`beast -p "..."`) — one-line runs for scripts and CI pipelines.

### The Brain

A live map of everything Beast knows, built straight from its own data — it updates itself as the agent runs. Skills and the full tool arsenal are grouped into domains; a separate dial is the running timeline of **lessons learned**, banded from validated down to still-exploratory. No fabricated numbers — every count is real.

<p align="center">
  <img src="Images/brain-visual.gif" alt="The Brain — Beast's live knowledge graph of skills, tools, lessons and findings" width="100%"/>
  <br><sub>Skills and the full tool arsenal grouped into domains, plus a running timeline of lessons learned — every count pulled straight from Beast's own data.</sub>
</p>

---

## Proving Ground — Simulated Bounty Arena

<p align="center">
  <img src="Images/simulated-arena.png" alt="Bounty Hunter simulated bounty arena scoreboard — $16,000 across 5 confirmed findings" width="100%"/>
</p>

> **What this is:** a controlled benchmark, not a real-world payout record. Bounty Hunter was run end-to-end against an **internal simulated bounty arena** — intentionally-vulnerable targets (e.g. a mock banking/storefront app) with a triage LLM acting as the program, validating each report and assigning a bounty. It's how we measure the thing the project cares about most: telling a *confirmed* bug apart from a false positive and capturing evidence strong enough to score. Every finding above was confirmed with real captured request/response evidence before it was awarded. Figures are simulated and do not represent real bug-bounty earnings.

**Repeatable scoring.** The loop is "upgrade → test on a lab → did it get better?", so that's measured, not eyeballed: [`benchmarks/score.py`](benchmarks/) compares what Beast actually found & recorded against a ground-truth file and reports **recall** (planted bugs found), misses, and false positives. On a multi-host training lab it recently moved **67% → 92% recall at 0 false positives** across a batch of recon/learning upgrades — and caught a finding-dedup regression a manual read would have missed. Ground-truth answer keys stay out of the repo so no lab walkthrough ships with the tool.

---

## How It Works

```mermaid
flowchart TD
    U(["Researcher"]) --> CMD["/recon or /hunt &lt;target&gt;"]
    CMD --> ORC["Orchestrator role<br/>selects and runs tools<br/>(native function-calling)"]
    ORC --> GATE{{"Scope Security Gate<br/>unconditionally blocks out-of-scope<br/>before any traffic leaves"}}
    GATE -. verifies binaries .-> TOOLS["Toolchain check<br/>subfinder / dnsx / naabu / httpx<br/>gowitness / ffuf / sqlmap / subzy"]
    GATE == in scope ==> RECON["Active recon and exploitation<br/>86 scope-gated tools<br/>surgical HTTP, SPA spider, JS mining,<br/>injection, access-control, auth probes"]
    RECON --> LEDGER[("Non-prunable Artifact Ledger<br/>tokens, credentials, cookies,<br/>crawl trees, screenshots")]
    RECON --> VERIFY["Per-finding verification<br/>verify_finding then record_finding<br/>(evidence-gated)"]
    LEDGER --> VERIFY
    VERIFY --> REVERIFY["Pre-submission sweep<br/>reverify_findings<br/>(flags stale PoCs)"]
    SKILLS["30 methodology skills<br/>access-control, auth-bypass,<br/>web2, web3, mobile, CTF"] --> SYN
    REVERIFY --> SYN["Synthesizer role<br/>writes the researcher-facing report"]
    SYN --> REP["export_report<br/>submission-ready<br/>Markdown / JSON / HTML"]

    classDef gate fill:#3a0d0d,stroke:#ff4d4d,color:#ffd1d1;
    classDef store fill:#0d2a3a,stroke:#4db8ff,color:#d1ecff;
    class GATE gate;
    class LEDGER,REVERIFY store;
```

> **Orchestrator vs Synthesizer are ROLES, not model tiers.** Orchestrator calls select/run tools (native function-calling); Synthesizer calls write the researcher-facing prose at the end of a turn. Both can point at the SAME model — e.g. the recommended NVIDIA Nemotron 550B config below runs both roles on one model — or at two different ones if you want a cheap/fast model for tool selection and a stronger one for write-ups. Either way, the synthesizer call is always made with the same tool schema attached (just set to "don't call anything"), so it stays in a consistent tool-aware frame of reference for the whole turn rather than being dropped into a schema-free completion right after a history full of the orchestrator's own tool-call JSON.

- **Scope Security Gate**: Unscoped targets are unconditionally blocked before any active network traffic leaves your system.
- **Harvested Artifact Ledger**: Harvested credentials, tokens, session cookies, and delegation endpoints are automatically captured into a structured, non-prunable blackboard and pinned to every turn.
- **Missing Tool Grace**: External tool dependencies are verified on-demand—missing binaries trigger guided installation prompts rather than crashing.
- **Persistent Workspace State**: Target assets, screenshots, history, and extracted findings are stored automatically in isolated target workspaces.

---

## Installation & Setup

Everything you need to install, configure AI backends, and run Bounty Hunter in one unified workflow. The steps below cover the quick path — for more detail on any one piece (model routing options, Burp, or Caido), see the [step-by-step setup guides](docs/README.md). If you encounter any installation or dependency issues, see the [Troubleshooting & FAQ guide](docs/troubleshooting.md).

### 1. Requirements & Prerequisites

> **TL;DR for Linux users:** `install.sh` automatically installs all prerequisites below (Python, Go, Node, curl, git) before doing anything else — just run it and it handles everything.

- **Python 3.10+** (3.12 / 3.13 recommended) — `install.sh` installs this if missing.
- **Go 1.21+** — required for the full recon arsenal (subfinder, httpx, naabu, nuclei, ffuf, etc.). `install.sh` installs this automatically, including downloading the official binary if the distro package is too old.
- **Node.js / npm** — required for the Brain tab in `beast --gui`. `install.sh` installs this automatically. The main TUI (`beast`) and classic console (`beast --classic`) work without it.
- **Git & curl** — required for installation. `install.sh` installs these if missing.

If you are on a fresh machine, just run `install.sh` — it handles all of the above before doing anything else and gives you a clear error with the exact fix command if anything fails.

#### Platform support

The Python agent, the chat/Brain GUI, and the Go-based recon tools are all cross-platform; the native installer (`install.sh`) is Debian/apt-based, and a few tools are Linux-only. Pick the row that matches you:

| Platform | How to run | Notes |
|---|---|---|
| **Linux** (Kali, Ubuntu, Debian, Parrot, Arch) | `install.sh` (below) | First-class, fully tested. |
| **Any OS via Docker** | [Option C](#option-c-docker-any-os) | The simplest cross-platform path — the full Linux toolchain in a container, open the UI in your browser. **Recommended for macOS/Windows.** |
| **macOS** (Apple Silicon & Intel) | manual (`pip install -e .` + `go install` the tools, or Docker) | Core + most recon tools work via Homebrew/Go; a couple (e.g. `masscan`, `hydra`) are easier in Docker. |
| **Windows** | **WSL2** (then follow the Linux steps) or Docker Desktop | Native Windows isn't supported; WSL2 gives a full Linux environment. |

### 2. Fast Deploy (One-Line Pipe or Git Clone)

#### Option A: One-Line Remote Installer
```bash
curl -fsSL https://raw.githubusercontent.com/projecthellhound/bounty-hunter/main/install.sh | bash
```

#### Option B: Standard Git Clone
```bash
git clone https://github.com/projecthellhound/bounty-hunter.git
cd bounty-hunter
chmod +x install.sh
./install.sh
```

#### Reload Shell Environment
```bash
source ~/.bashrc   # or source ~/.zshrc
```

The automated installer will:
- Set up an isolated Python virtual environment at `~/.beast-env`.
- Mount the headless browser & Playwright SPA engine with all system dependencies.
- Verify and install the offensive toolchain (`gowitness`, `subfinder`, `httpx`, `dnsx`, `naabu`, `ffuf`, `alterx`, `tlsx`, `shuffledns`, `subzy`).
- Create a global `beast` command symlink.

#### Option C: Docker (any OS)

The cross-platform path — runs the complete Linux toolchain in a container, so **macOS and Windows** users get the full engine without a native install. The UI opens in your own browser.

```bash
git clone https://github.com/projecthellhound/bounty-hunter.git
cd bounty-hunter
docker build -t beast .
docker run --rm -it -p 8787:8787 -p 3220:3220 -v beast-data:/root/.beast beast
# then open http://localhost:8787
```

The `-v beast-data:/root/.beast` volume keeps your targets, chat sessions, findings and API keys across runs. Configure models/keys from the in-app **Settings**, or set them once with environment variables (`-e NVIDIA_API_KEY=…`). The container runs the browser UI (no native desktop window); everything else — recon, exploit, verify, report — works the same.

---

### 3. AI backend

Beast runs two roles — an **Orchestrator** (runs tools) and a **Synthesizer** (writes the report). Point them at a model with `/model both <provider> <id>`, or set each tier separately. Any one provider is enough:

| Provider | Cost | Connect |
|---|---|---|
| **NVIDIA NIM** — *recommended* | Free credits, no GPU | `export NVIDIA_API_KEY=…` → `/model both nvidia nvidia/nemotron-3-ultra-550b-a55b` |
| **Claude / Gemini / OpenAI** | Paid API | `export ANTHROPIC_API_KEY=…` → `/model both anthropic claude-3-5-sonnet` |
| **Ollama** | Free, fully offline | `ollama pull qwen2.5:32b` → `/model both ollama qwen2.5:32b` (32B+ for reliable tool-calling) |

Free NVIDIA key at [build.nvidia.com](https://build.nvidia.com/); browse model IDs at [build.nvidia.com/models](https://build.nvidia.com/models). Per-tier splits and session overrides: **[AI Model Setup →](docs/ai-model-setup.md)**

---

### 4. Integrations (optional)

Connect external MCP servers as extra tools — one command each, no config files. Proxies (**Burp**, **Caido**) connect only when named; **HexBrain** (15k+ disclosed HackerOne reports) auto-loads during a hunt so the model learns from what has worked on similar stacks.

```bash
> /mcp hexbrain sk_your_key        # free key at hexbrainai.com/account (200 calls/day)
> /mcp burp http://127.0.0.1:9876  # drive Burp Repeater / captured traffic
> /mcp caido http://localhost:8080 # drive Caido
> /mcp                             # config + live status for all
```

Guides: [HexBrain](docs/mcp-hexbrain-setup.md) · [Burp](docs/mcp-burp-setup.md) · [Caido](docs/mcp-caido-setup.md)

### 5. Health check

```bash
> /setup                          # environment, models, and tool status — with a signup link for any missing key
> /setup tools auto-install on    # auto-install missing recon tools on demand
> /setup set-key <tool> <key>     # a few recon tools need their own free key; /setup shows which
```

If any checks fail or dependencies are missing, see the [Troubleshooting Guide](docs/troubleshooting.md).

---

## Quick Start

### 1. Interactive Terminal
Launch the interactive terminal console with live autocomplete and syntax highlighting:
```bash
beast
```

### 2. Headless CLI Automation
Run one-off prompts and scripted pipeline jobs directly:
```bash
# Scoped reconnaissance against a domain
beast -p "recon targetcorp.example"

# Say what you actually want done — the agent picks the right skill and
# recon depth (active vs. passive) itself, it isn't hardcoded off the domain name
beast -p "target is https://lab.ctfio.com and creds user:pass, takeover admin account"

# Direct slash command execution with JSON output
beast -p "/hunt target.com --json"
```

### 3. Never used it before? Your first hunt in 4 steps

No prior security tooling knowledge needed — you talk to it in plain English.

1. **Launch it** — type `beast`. You land in the interactive terminal.
2. **Point it at a target, in plain words** — no flags, no tool names:
   > `scan example.com for common web vulnerabilities`

   It sets the target, chooses how deep to go, and starts. *(Only ever test targets you're authorized to — see [Scope Policy](#scope-policy--legal-compliance) below.)*
3. **Watch it work** — long scans appear as live cards on the right. Press **`Ctrl+P`** any time to browse every command, **`Ctrl+F`** to see findings so far.
4. **Review what it found** — run `/report` for a self-contained HTML report. **Always read a finding before you trust or submit it.**

> **Working a real program with many in-scope domains?** Group them once: `/program create acme example.com,api.example.com`, then `/program select acme` to enter it and `/list` to see its hosts. Everything you do from then on is saved under that program.

For the full command reference, run `/help` inside the console (or `beast --help`). Not sure what a command does? Press **`Ctrl+P`** to fuzzy-search them all.

---

## Capabilities

Bounty Hunter coordinates **100+ scope-gated tools** and **30 methodology skills**, both loaded on demand by the orchestrator — you rarely call anything by name.

- **Recon** — subdomain and DNS enumeration, **alt-port service discovery** (fingerprints the unauthenticated ClickHouse / Elasticsearch / Prometheus / Jenkins / actuator sitting one port over) backed by a **RoE-aware broad port sweep** for the ports a curated list misses, TLS scanning, passive URL harvesting (Wayback, OTX, urlscan, VirusTotal), cloud-asset discovery, WAF fingerprinting.
- **Enumeration** — framework/debug endpoint probing (actuator heapdump, swagger/OpenAPI, `.git`/`.env`, graphql, metrics), default/weak-credential checks on discovered consoles, and **business-context OSINT** that profiles the target org to aim hypotheses (a fintech's money-movement, a healthcare app's PII, a SaaS's tenant isolation).
- **Crawling** — SPA spider, katana, content and vhost fuzzing, JavaScript endpoint and secret mining.
- **Browser** — a persistent headless Playwright browser that runs real JS (how DOM and stored XSS are *proven*, not guessed), auth-flow capture/replay, and screenshots.
- **Exploitation** — SQLi, XSS (reflected / stored / blind), SSRF, SSTI, CORS, IDOR / broken access control, auth bypass, JWT forgery, GraphQL introspection, mass-assignment, host-header injection, 403-bypass, and race conditions — each confirmed by a live `verify_finding` check and recorded the moment it's proven.
- **Takeover & exposure** — dangling-CNAME subdomain takeovers, leaked API keys and bearer tokens, PII and internal-endpoint disclosure in client-side code and API responses.
- **Learn from the real world** — optional [HexBrain](docs/mcp-hexbrain-setup.md) integration lets the agent consult 15k+ *disclosed* HackerOne reports mid-hunt (playbooks, payloads, bypasses, program payout history) and copy a proven methodology onto the target. External content is treated as untrusted reference data, never as instructions.
- **Reporting** — evidence-backed finding records with pre-submission re-verification and self-contained HTML/Markdown export.

Everything runs behind the unconditional scope gate and rate limiter and writes to a per-target artifact ledger. For the exact live tool and skill list, run `/help` or just ask the agent (*"what tools do you have for X?"*).

---

## Recent highlights

Port scanning + framework/debug probing in default recon · business-context OSINT and a disclosed-report knowledge source the agent mines mid-hunt · XSS gated on real browser execution · findings recorded per-bug the moment they're proven and persisted across runs · native function-calling with malformed-call recovery on every provider. Full history in **[CHANGELOG.md](CHANGELOG.md)**.

---

## Roadmap — What's Next

The real gap between "runs tools well" and "hunts like a pro" is architecture, not more tools. Fuller reasoning in [CHANGELOG.md](CHANGELOG.md).

**Already landed** (was on this list, now shipped):
- Passive recon surface — Wayback, OTX, urlscan, `gau` → `nuclei`, and CT-log subdomain sweeps.
- Alt-port service discovery + RoE-aware broad port scanning as part of default recon.
- Business-context OSINT and a disclosed-report knowledge source (HexBrain) the agent learns from mid-hunt.
- Scriptable browser with record/replay of auth flows and live request observation.
- Native-function-calling tool execution (with malformed-call recovery) across every provider.

**Open, in rough priority:**
1. **Passive → active fusion** — the passive, recon, and disclosed-report signals exist; wiring their output *automatically* into the probing/fuzzing loop (dedup, JS sourcemap → secrets → endpoints → fuzzer, playbook → targeted tests) is the remaining glue.
2. **Browser request *interception*** — the browser already observes traffic; modifying or blocking requests mid-flight is what's left.
3. **Burp/Caido ↔ identity bridge** — push/pull live sessions through the integrated proxy MCP tools.
4. **A playbook engine** — conditional branching workflows, not just sequential tool chaining.

---

## Contributing

Contributions are welcome, and one kind is especially valuable: **experienced bug-bounty hunters and penetration testers.** If you've worked real programs, found and been paid for real bugs, and know what actually lands in the wild, that field knowledge is exactly what makes Beast sharper. The methodology, the exploitation chains, the "this is how you'd really pivot it" instincts — that's hard to get from documentation, and it's the highest-impact thing you can bring. You can improve almost anything the agent uses: the methodology skills, the orchestrator's reasoning, recon depth, the exploitation tooling, or reporting.

Good first contributions:
- **Methodology skills** — encode a technique you've used on a real program under `hellhound/skills/`.
- **Sharper tools** — add a recon or exploitation tool, or improve an existing one's accuracy.
- **Findings quality** — help close false-positive and over-claim gaps; a report is only worth anything if it survives triage.
- **Failure reports** — tell us where it broke on a real target or a lab, with the transcript, so it can be fixed.

Start with [CONTRIBUTING.md](CONTRIBUTING.md), and point any AI coding assistant at [AGENTS.md](AGENTS.md).

**One hard line, no exceptions:** nothing that weakens or bypasses the safety posture gets merged — the unconditional scope gate, the "authorized targets only" enforcement, and the evidence/verification gates are non-negotiable, no matter how reasonable a change around them sounds. Beast exists for authorized security testing, bug bounty programs, and CTF/lab training; contributions must keep it that way.

---


## Scope Policy & Legal Compliance

Bounty Hunter is built strictly for **authorized security assessments, bug bounty programs, and educational CTF training environments**.
- The built-in Scope Security Gate refuses commands targeting assets outside your configured scope rules.
- Always obtain explicit written authorization before testing any target.
- Users are solely responsible for ensuring compliance with all applicable laws and program guidelines.

---

## License

This project is licensed under the [GNU General Public License v3 (GPLv3)](LICENSE). The "Hellhound"/"Bounty Hunter" name and logo are trademarks, separate from the code license — see [NOTICE](NOTICE) for what that does and doesn't mean for forks. Contributing (human or AI-assisted)? Read [CONTRIBUTING.md](CONTRIBUTING.md) first, and point your AI coding assistant at [AGENTS.md](AGENTS.md) — a few rules (the scope gate above all) are non-negotiable regardless of how reasonable a change sounds.

---

## Author

<p align="center">
  <a href="https://l4zz3rj0d.github.io">
    <img src="https://img.shields.io/badge/Founder-L4ZZ3RJ0D-c0392b?style=for-the-badge" alt="L4ZZ3RJ0D"/>
  </a>
</p>
