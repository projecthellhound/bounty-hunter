<div align="center">

<img src="Images/beast-logo.png" alt="Beast — Bounty Hunter" width="240">

# Beast — AI Bug Bounty Hunter

### A free, open-source AI agent for bug hunting in your terminal

[![Python 3.11 or newer](https://img.shields.io/badge/Python-3.11%2B-007ec6)](#installation)
[![License](https://img.shields.io/badge/License-AGPL--3.0%2B-97ca00)](LICENSE)
[![Edition](https://img.shields.io/badge/Edition-Community-d73a49)](#contributing)
[![Claude Code plugin](https://img.shields.io/badge/MCP-Claude_Code-8b1995)](#claude-code)
[![Version](https://img.shields.io/badge/Version-1.0.0-fe7d37)](setup.py)
[![Registered tools](https://img.shields.io/badge/Tools-27-4c1)](#features)
[![Model providers](https://img.shields.io/badge/Model_Providers-5-8b1995)](#model-setup)
<br>
[![CI](https://github.com/projecthellhound/bounty-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/projecthellhound/bounty-hunter/actions/workflows/ci.yml)
[![GitHub stars](https://img.shields.io/github/stars/projecthellhound/bounty-hunter?style=social)](https://github.com/projecthellhound/bounty-hunter/stargazers)

**Ask Beast a question about your target. It chooses tools, reviews the results and shows you the evidence behind each answer.**

**Owned & developed by Project [Hellhound](https://hellhound.triopsecurity.com)**

[📋 What's New](#whats-new) • [🏗️ Architecture](#architecture) • [🚀 Installation](#installation) • [🛠️ Features](#features) • [🤖 Models](#model-setup) • [⌨️ Commands](#commands) • [🤝 Contribute](#contributing)

---

## Follow Our Social Accounts

[![Join our Discord](https://img.shields.io/badge/Discord-Join-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/f67Mzsp5a)
[![Follow Project Hellhound on GitHub](https://img.shields.io/badge/GitHub-Follow_Us-0969da?style=for-the-badge&logo=github&logoColor=white)](https://github.com/projecthellhound)

</div>

---

## What's New

| | In this build |
| --- | --- |
| **One-command install** | Set up Beast on Linux, macOS or WSL2 in a private Python environment. |
| **Scope preview** | Review allowed hosts and exclusions before saving a change. Reopening a workspace keeps its rules. |
| **Findings notebook** | Press **Ctrl+F** to browse findings by severity. Export your evidence separately from the AI’s assessment. |
| **Optional advisor** | Let a second model offer guidance in agentic mode. Your main model still writes the answer. |

## Example

> “Which observations can I back up with evidence? What’s still a guess?”

Inspect each tool card as the hunt unfolds. Ask follow-up questions without repeating the context.
Use `/sessions save` to keep a snapshot and `/sessions resume` to pick it up later.

## Architecture

One model runs the conversation. It can answer directly or request a registered tool, then review the result before deciding what to do next.

```mermaid
flowchart TD
    U["Researcher · Terminal"] --> M["Main model"]
    A["Optional advisor"] -. Guidance .-> M
    M -->|Tool request| P["Approval when required"]
    P --> G{"Scope, rules and guards"}
    G -->|Allowed| T["Registered tools"]
    G -->|Blocked| B["Refusal"]
    T -->|Results| M
    B --> M
    M -->|Answer| U
    U --> N["Local findings and reports"]
    classDef dark fill:#17191d,stroke:#9ca3af,color:#f9fafb
    classDef red fill:#991b1b,stroke:#f87171,color:#fff
    classDef light fill:#f3f4f6,stroke:#6b7280,color:#111827
    class U,T,N dark
    class M,G red
    class A,P,B light
```

- **Classic mode** is the default. The main model works through tool results without per-call approval prompts.
- **Agentic mode** uses LangGraph. Turn it on with `/agentic on` to review active tool calls. Passive lookups can run without a prompt.
- **Scope checks apply in both modes.** Beast checks the supplied destinations and program rules, limits calls per host, tracks failures and skips duplicate calls within a turn. External binaries may make multiple requests per call.

## Installation

**Linux, macOS and Windows via WSL2** · Run this in Bash as your regular user. On Windows, use
your Linux distribution’s terminal. You’ll need Git and either Python 3.11+ with `venv` and
`pip`, or `uv` to provision Python if it’s missing.

```bash
git clone https://github.com/projecthellhound/bounty-hunter.git && bash bounty-hunter/install.sh
```

Already cloned the repository? Run **`bash install.sh`** from its root. The installer creates
a private Python environment in `~/.local/share/beast-community/venv`, installs the console,
MCP server and required Python packages, then checks dependencies and reports missing optional
binaries. It leaves existing launchers and shell profiles alone. No `sudo` or activation is needed.

**Launch Beast** from any directory. The full path works even if `~/.local/bin` is outside your PATH.

```bash
~/.local/bin/beast-community
```

Use `/setup` to choose a model. The model, provider credentials and external reconnaissance tools
are separate. For the shorter `beast` and `beast-mcp` commands, put `~/.local/bin` on PATH.
If those names are taken, use `beast-community` and `beast-community-mcp`.

<details>
<summary><strong>Verify, update or remove Beast</strong></summary>

```bash
~/.local/bin/beast-community --version
~/.local/bin/beast-community --doctor
```

The doctor checks local dependencies without running a scan or testing provider credentials.
On Debian or Ubuntu, including WSL2, a missing `venv` module may require the matching
`python3-venv` package. For the first install you can select a specific interpreter with
`PYTHON=python3.12 bash install.sh`.

To update, run `git pull --ff-only && bash install.sh` in your checkout. For optional OS
credential storage, use `bash install.sh --keyring`. To remove the Python package, run
`~/.local/share/beast-community/venv/bin/python -m pip uninstall beast-community`.
That keeps the isolated environment, launcher links and your data under `~/.beast-community`.

</details>

<details>
<summary><strong>Docker installation</strong></summary>

Build the minimal console image from this repository. It includes Python dependencies. External
recon binaries and local model servers are separate.

```bash
docker build -t beast-community .
docker run --rm -it -v beast-community-data:/home/beast/.beast-community beast-community
```

</details>

<details>
<summary>Developer install in a project virtual environment</summary>

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
beast
```

</details>

<details>
<summary><strong>Optional external dependencies</strong></summary>

**Recon toolchain** — Beast shells out to standard binaries when they're on your `PATH`; missing
ones are just reported:

```bash
go install github.com/projectdiscovery/pdtm/cmd/pdtm@latest && pdtm -ia  # subfinder, httpx, naabu, dnsx, katana, …
go install github.com/ffuf/ffuf/v2@latest                               # content discovery
go install github.com/lc/gau/v2/cmd/gau@latest github.com/tomnomnom/gf@latest
pip install waymore arjun
```

</details>

## Quick start

The following uses a reserved example domain. Substitute only hosts you are authorized to test.

```text
/target example.test
/scope in: example.test *.example.test out: private.example.test
/scope confirm
/status
```

> [!IMPORTANT]
> A new target starts with tools blocked. Review the full preview before confirming.
> Use host-level entries only. If a program limits testing to specific paths or ports, do not grant broader host permissions.

- **Wildcards** cover subdomains. List the apex separately when authorized. A wildcard exclusion also blocks its apex.
- **Exclusions** take precedence. A new scope replaces the entire list, including exclusions. Model requests pause while the preview is pending.
- **Saved rules** persist when you reopen a target. Check them with `/scope`, discard a preview with `/scope cancel`, or remove authorization with `/scope clear` followed by `/scope confirm`.

## Features

| Area | What Beast brings into the terminal |
| --- | --- |
| 🌐 **Asset discovery** | Subdomains, DNS records, certificate transparency and ASN data |
| 🔎 **Web and service mapping** | Live hosts, open ports, TLS certificates, technologies and favicon hashes |
| 🗂️ **Content and JavaScript** | Crawl results, file and parameter discovery, JavaScript file analysis with `jsluice` |
| 🕰️ **Public sources** | Archived URLs and results from Wayback, OTX, urlscan and VirusTotal |
| 📝 **Research notes** | Per-target findings, evidence, severity, report status and opt-in chat snapshots |
| 📄 **Reporting** | Markdown, HTML, JSON and plain text with separate sections for observations and AI analysis |

### Keyboard shortcuts

| Shortcut | Action | Shortcut | Action |
| --- | --- | --- | --- |
| **Ctrl+S** | Model and approval settings | **Ctrl+F** | Browse findings |
| **Ctrl+P** | Command palette | **Ctrl+Y** | Copy the last tool result |
| **Esc** | Cancel a turn | **Ctrl+Q** | Quit Beast |

## Model setup

Choose **Ollama** for local inference or connect **NVIDIA NIM**, **Claude**, **Gemini** or **OpenAI**.
Beast is free. Cloud providers may charge for usage.

**The main model chooses tools, interprets results and writes the final answer.** Open **Ctrl+S** to choose a model or use `/model`
to inspect your settings. Selecting a general model also sets the advisor default.

| Goal | Console command |
| --- | --- |
| Use a local model you already have | `/model ollama qwen2.5:32b` |
| Enter a provider key in a masked prompt | `/apikey nvidia` (also accepts `anthropic`, `gemini` or `openai`) |
| Choose a cloud model | `/model openai gpt-4o` |
| Change only the main model | `/model main ollama qwen2.5:32b` |
| Configure optional guidance | `/model advisor openai gpt-4o` |

On a fresh configuration, the first saved cloud key selects that provider. To use an advisor,
enable **agentic mode and advisor** in **Ctrl+S**. The advisor gives guidance during the loop.
The main model still writes the response. The advisor may make additional billable requests and
receive research context. It stays inactive in classic mode. Older `orchestrator` and
`synthesizer` settings map to `main` and `advisor` respectively.

## Claude Code

Use Beast from Claude Code through the **Model Context Protocol (MCP)**. Claude handles the conversation, and Beast runs the registered tools locally with the same scope checks.

**Prerequisites** · Python **3.11+** on your `PATH` as `python3`, and the recon binaries for
full coverage (subfinder, httpx, naabu, dnsx, katana, ffuf, gau, waymore, jsluice, gf, dig).
The plugin’s `check_tools` reports missing binaries. It never installs them.

### Install the plugin

1. Download **`beast-plugin-v<version>.zip`** from the [latest GitHub Release](https://github.com/projecthellhound/bounty-hunter/releases) and unzip it.
2. Run these commands in Claude Code.
   ```
   /plugin marketplace add /absolute/path/to/the/unzipped/folder
   /plugin install beast@beast
   ```
   The first run needs network access to build a private environment in the plugin’s data directory.
   To try it for a single session without installing: `claude --plugin-dir /path/to/unzipped`.

See the [plugin setup and troubleshooting guide](PLUGIN_SETUP.md) for prerequisites and a tool list.

**Scope approval** · Claude asks you for the program name and the exact in-scope and
out-of-scope entries (paste them from the program's official scope page), then calls
`set_scope`. **Until a scope is set, every recon tool refuses.** Out-of-scope targets are
blocked by the gate even if asked for.

> [!IMPORTANT]
> Never auto-approve `set_scope`. The server cannot verify permission. Review the program, allowed hosts and exclusions every time.

## Findings and reports

Try this example in the `example.test` workspace. These commands only update local records.

```text
/findings add low "Account settings show an outdated email address"
/findings evidence 1 "Screenshot from the test account, 10:30 UTC"
/findings status 1 reported
/findings
/export md
```

Use the number returned by `/findings add`. Choose `info`, `low`, `medium`, `high` or `critical`.
New entries start as `draft`. You can mark them `reported`, `resolved` or `dismissed` and return
them to `draft`. Status changes never submit a report. Evidence entries are text notes.
Press **Ctrl+F** to browse the current target’s findings and expand a card to review its evidence.

## Commands

Type `/` or press **Ctrl+P** for commands. Use `/help` for the full list.

| Command | Purpose |
| --- | --- |
| `/targets`, `/status`, `/config` | List local workspaces or inspect the active target, scope and model |
| `/show` | Summarize saved observations |
| `/findings` | List your findings, severity and status for this target |
| `/sessions save`, `/sessions resume` | Replace or restore one snapshot of up to 24 recent messages per target |
| `/export json`, `/export text`, `/export md`, `/export html` | Save a report. Append a new path to choose the filename. Existing files are preserved. |
| `/scope import file.json` | Preview rules from a Community JSON export or an object with `in_scope`, `out_scope` and `disallowed` arrays |
| `/usage` | Estimate process-wide token counts. Append input and output USD rates per million tokens for a rough cost at those rates. |
| `/privacy` | Review where data is stored and shared |
| `/delete` | Show the confirmation required to remove the current target state and chat. Separate exports and backups remain. |

### Privacy

Configuration and workspace data live under `~/.beast-community` or `BEAST_HOME`.
File-based keys are plaintext in an owner-only configuration file. To keep keys out of the file,
set `NVIDIA_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `OPENAI_API_KEY` before launch.
Stored keys take precedence. Use the masked prompt instead of typing a key into the chat field.
For OS credential storage, run `bash install.sh --keyring` and enter
`/apikey openai --keyring` with your provider name. This requires an unlocked system keyring.
If storage fails, Beast reports the failure without silently writing a plaintext key.

Model providers receive prompts, conversation context and tool data. Some tools contact third-party
services. Reports distinguish stored observations from unverified AI text. Automatic redaction is
limited. Review free text, URLs, stored snapshots and exported files before sharing.

---

## Contributing

I built Beast so other bug hunters could use it for free, see how it works and make it their own.

What would make your next hunt easier? [Join our Discord](https://discord.gg/f67Mzsp5a),
[open an issue](https://github.com/projecthellhound/bounty-hunter/issues) or send a pull request.
We welcome everything from a clearer error message to a whole new interface.

Start with [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md). Run
`python -m pip install pytest` and `python -m pytest -q` to exercise the offline suites.

## Responsible use

Only test systems you own or have explicit permission to test. Follow the program’s scope and
rate limits. Contributions must preserve the scope gate, rate limiter, circuit breaker and
duplicate guard. Unauthorized access, denial of service, unsolicited or mass scanning and
credential stuffing are outside the project’s scope.

## Beast Community vs. Enterprise

**Community is free and open source. There’s no feature ceiling.** We welcome original, ethical
contributions that match or surpass Enterprise. This is what each edition ships today.

| Capability | Community | Enterprise |
| --- | :---: | :---: |
| Free and open source | ✅ AGPL-3.0-or-later | ❌ Private, commercially licensed |
| Agentic bug hunting in a terminal | ✅ | ✅ |
| Local and cloud model support | ✅ | ✅ |
| Scope checks and execution guards | ✅ | ✅ |
| Reconnaissance and attack surface mapping | ✅ | ✅ |
| Saved targets and conversations | ✅ | ✅ |
| Findings and evidence tracking | ✅ Researcher-entered | ✅ Evidence-backed reports |
| Markdown, JSON and HTML reports | ✅ Local snapshots | ✅ Finding reports with verification evidence |
| Docker installation | ✅ Minimal console image | ✅ |
| Desktop GUI and browser interface | ❌ | ✅ |
| Headless command-line automation | ❌ | ✅ |
| Program workspaces across multiple targets | ❌ | ✅ |
| Cross-target learning | ❌ | ✅ |
| Automated exploitation and verification | ❌ | ✅ |
| Linux, macOS and WSL2 installer | ✅ `install.sh` | ✅ |

Community also ships a **Claude Code plugin over MCP**. In the terminal, one main model runs
the hunt and writes the answer. An optional advisor can provide guidance in agentic mode.
Enterprise uses separate orchestration and report-writing roles.

## License

[GNU AGPL-3.0-or-later](LICENSE) · Copyright (C) 2026 Sree Danush S

---

## Author

**L4ZZ3RJ0D** · [l4zz3rj0d.github.io](https://l4zz3rj0d.github.io/) | [Beast](https://github.com/projecthellhound/bounty-hunter)

---

## Owned & Developed By

<div align="center">

**Beast is owned and developed by Project [Hellhound](https://hellhound.triopsecurity.com).**

<a href="https://hellhound.triopsecurity.com"><img src="Images/project-hellhound-logo.png" width="112" alt="Project Hellhound"></a>

[![Visit Hellhound](https://img.shields.io/badge/Visit-Hellhound-cb1628?style=for-the-badge)](https://hellhound.triopsecurity.com)

</div>

---

<p align="center"><a href="#beast--ai-bug-bounty-hunter">↑ Back to top</a></p>
