<div align="center">

# Beast — AI Bug Bounty Hunter

### A free, open-source agentic AI for bug hunting in your terminal

**Give Beast a question. Watch it choose tools, read the results and decide what to do next.**<br>
Run it locally with Ollama or bring your own model.

[Get started](#install) · [See the workflow](#a-hunt-in-beast) · [Use the Claude plugin](#use-beast-as-a-claude-plugin) · [Contribute](#contributing)

[![CI](https://github.com/projecthellhound/bounty-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/projecthellhound/bounty-hunter/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL%20v3-blue.svg?style=flat-square)](LICENSE)
![status](https://img.shields.io/badge/status-active%20·%20contributions%20welcome-brightgreen?style=flat-square)
![interface](https://img.shields.io/badge/interface-TUI-green?style=flat-square)
<img src="https://img.shields.io/badge/AI-Ollama%20%7C%20NVIDIA%20NIM%20%7C%20Claude%20%7C%20Gemini%20%7C%20OpenAI-red?style=flat-square" alt="AI"/>
<img src="https://img.shields.io/badge/Recon-Subfinder%20%7C%20HTTPX%20%7C%20Naabu%20%7C%20Katana%20%7C%20FFUF%20%7C%20DNSX-orange?style=flat-square" alt="Toolchain"/>

<img src="Images/hellhound.gif" alt="Beast terminal demo" width="100%"/>

</div>

---

## A hunt in Beast

> “From the results we just saw, what can I back up with evidence? What’s still a guess?”

Ask in plain English. Beast works through the question one tool call at a time. You can inspect
the results in the terminal, ask a follow-up, and save the conversation for tomorrow. Turn on
**agentic mode** in **Ctrl+S** to review active tool calls before they run.

**You decide what counts as a finding.** Keep your notes and evidence alongside the target,
then export a report that separates your findings from the model’s interpretation.

I built Beast so other bug hunters could use it for free, see how it works and make it their own.
You can run the whole conversation locally with Ollama. Cloud providers may charge for usage.

## What it does

- **Asset & subdomain discovery** — `subfinder`, `crt.sh`, permutation + DNS resolution, ASN expansion.
- **DNS & HTTP probing** — resolution, live-host detection, `.well-known`, URL probing.
- **Fingerprinting** — TLS certs, favicon hashes, service identification.
- **Port & service discovery** — `naabu` port scans, alternate web ports.
- **Content & parameter discovery** — directory/file enumeration (`ffuf`), hidden-param mining.
- **Crawling & JavaScript** — `katana`, `gf` pattern triage and JavaScript file analysis with `jsluice`.
- **Passive OSINT** — Wayback / waymore / OTX / urlscan / VirusTotal, company intel, dorking.
- **Offensive assistance** — generates payloads, scripts, and PoCs for *your* authorized testing.
- **Optional agentic mode** — LangGraph manages approval prompts and tool results. Enable it with
  `/agentic on`. Classic mode is the default and does not prompt before each active tool.
- **Model providers** — Ollama, NVIDIA NIM, Claude, Gemini and OpenAI.
- **Findings** — capture evidence, track report status and browse by severity with **Ctrl+F**.
- **Reports** — export text, JSON, Markdown or HTML for your own review.

---

## Install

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

### Check or update an installation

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

**Recon toolchain** — Beast shells out to standard binaries when they're on your `PATH`; missing
ones are just reported:

```bash
go install github.com/projectdiscovery/pdtm/cmd/pdtm@latest && pdtm -ia  # subfinder, httpx, naabu, dnsx, katana, …
go install github.com/ffuf/ffuf/v2@latest                               # content discovery
go install github.com/lc/gau/v2/cmd/gau@latest github.com/tomnomnom/gf@latest
pip install waymore arjun
```

### Docker

Build the minimal console image from this repository. It includes Python dependencies. External
recon binaries and local model servers are separate.

```bash
docker build -t beast-community .
docker run --rm -it -v beast-community-data:/home/beast/.beast-community beast-community
```

### One main model, optional advisor

**The main model chooses tools, interprets results and writes the final answer.** One model is
enough. There is no separate synthesis step. Open **Ctrl+S** to choose a model or use `/model`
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

## Quick start

The following uses a reserved example domain. Substitute only hosts you are authorized to test.

```text
/target example.test
/scope in: example.test *.example.test out: private.example.test
/scope confirm
/status
```

A new target starts with tools blocked. Review the replacement preview before confirming.
While a preview is pending, the console pauses model requests.
An allowed wildcard covers subdomains only. List the apex separately when authorized.
Exclusions win. For safety, a wildcard exclusion also blocks its apex.
Reopening a target preserves saved rules. Check them with `/scope` before resuming, especially
after an upgrade. Use `/scope cancel` to discard a preview or `/scope clear` followed by
`/scope confirm` to remove authorization. A new scope replaces the entire list, including exclusions.
Use host-level entries only. When authorization is restricted to specific paths or ports,
do not substitute broader host permissions.

Beast checks supplied destinations against the program rules before it dispatches a tool.
It limits calls per host, tracks failures and skips duplicate calls within a turn. External
binaries can make multiple requests per call. Check their request rates against program limits.

### Keep a local findings notebook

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

### Console reference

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

## Contributing

What would make your next hunt easier? Open an issue, share an idea or send a pull request.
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
