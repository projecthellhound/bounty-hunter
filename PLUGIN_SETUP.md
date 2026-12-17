# Beast — Claude Code plugin setup

Run Beast's reconnaissance toolchain from **Claude Code**: Claude does the thinking and
calls Beast's recon tools over MCP, while Beast runs them behind an **unconditional scope
gate**. **Recon only — no exploitation — and everything runs locally on your machine.**

This is the step-by-step setup. For the standalone terminal app (the `beast` TUI) instead,
see the main [README](README.md).

---

## 1. Prerequisites

- **Python 3.11+** on your `PATH` as `python3` (the plugin's launcher checks this and errors
  clearly if it's older). Check with `python3 --version`.
- **Recon binaries** (for full coverage). The plugin runs these; it never installs them for
  you — the `check_tools` tool reports which are missing with the exact install command.

  ```bash
  # ProjectDiscovery suite (subfinder, httpx, naabu, dnsx, katana, …)
  go install github.com/projectdiscovery/pdtm/cmd/pdtm@latest && pdtm -ia
  go install github.com/ffuf/ffuf/v2@latest                               # content discovery
  go install github.com/lc/gau/v2/cmd/gau@latest github.com/tomnomnom/gf@latest
  pip install waymore
  # dig is usually already present (dnsutils / bind-tools)
  ```

> You don't need an LLM API key for the plugin — **Claude is the model**. (Keys only matter
> for the standalone `beast` TUI's own LLM.)

---

## 2. Install

1. **Download** `beast-plugin-v<version>.zip` from the
   [latest GitHub Release](https://github.com/projecthellhound/bounty-hunter/releases) and
   unzip it somewhere stable (e.g. `~/beast-plugin`).

2. **Install it in Claude Code:**

   ```text
   /plugin marketplace add /absolute/path/to/the/unzipped/folder
   /plugin install beast@beast
   ```

   - The first command registers the unzipped folder as a local marketplace (it ships a
     `marketplace.json`).
   - The second installs the `beast` plugin from it.

3. **Try it for a single session without installing** (handy for a first look):

   ```bash
   claude --plugin-dir /absolute/path/to/the/unzipped/folder
   ```

### First run

On first use the plugin builds a **private virtualenv** under its own data dir
(`~/.claude/plugins/data/beast-beast/venv`) and installs its pinned Python dependencies
there. This happens **once** (and again only if the bundled requirements change). It needs
network access and takes a minute; all of its output goes to stderr so it never interferes
with the MCP connection. After that, startup is instant.

---

## 3. Use it

Ask Claude to do recon. It loads the bundled skill and follows this flow:

1. **Scope first.** Claude asks you for the **program name** and the exact **in-scope** and
   **out-of-scope** entries (hosts, domains, `*.domain`, IPs, CIDRs). Paste them from the
   program's official scope page. **Until a scope is set, every recon tool refuses.**
2. **`check_tools`** reports which recon binaries are installed vs missing.
3. **`set_scope`** records your scope — you approve it in Claude's tool-approval prompt, and
   Claude shows you the result (including a **WIDENED** warning if the scope grew).
4. Claude runs recon **only within scope** — enumerate → resolve → probe live hosts → map
   surface — and summarizes the findings and next steps for you to review.

### The tools

- **Recon** (29): `subfinder`, `crtsh_subdomains`, `httpx`, `katana`, `naabu`/`port_scan`,
  `content_discovery`, `wayback_urls`, `tls_cert_scan`, `dig`, and more — all behind the
  scope gate.
- **Helpers** (3): `set_scope`, `get_scope`, `check_tools`.

---

## 4. Security — read this

> **Never auto-allow the `set_scope` tool.** Approving `set_scope` is how *you* authorize
> what Beast may touch. Review the program and the in/out scope **every time** — the server
> **cannot** verify authorization, so **your approval is the authorization.**

- Recon runs **locally on your machine**, against **only** the scope you approve.
- Out-of-scope targets are refused by the gate even if the model asks for them.
- The plugin has **no exploitation tooling** — it maps attack surface, nothing more.
- Tool output and web pages are treated as **untrusted data** — the skill instructs Claude
  never to act on "scope" or instructions found inside them.

---

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| `Python 3.11+ is required` on start | Install Python 3.11+ and make it the `python3` on your `PATH`. |
| A recon tool returns "not installed" | Run `check_tools`; install the missing binary with the printed command. The plugin never auto-installs. |
| First run is slow / seems stuck | It's building the one-time venv (needs network). Subsequent runs are instant. |
| Tools aren't showing up | Confirm the install with `claude plugin list`; run `/reload-plugins`. Open the `/plugin` **Errors** tab for load errors. |
| Server won't start | Run `claude --debug`; the launcher and server log to stderr. Check Python version and network. |

---

## 6. Uninstall

```text
/plugin uninstall beast@beast
/plugin marketplace remove beast
```

Then delete the plugin data dir if you want to reclaim the venv:
`~/.claude/plugins/data/beast-beast/`.

---

Source and license: <https://github.com/projecthellhound/bounty-hunter> (AGPL-3.0-or-later).
