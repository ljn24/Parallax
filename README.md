<p align="center">
  <img src="./assets/logo.svg" width="96" height="96" alt="Parallax Logo" />
</p>

<h1 align="center">Parallax</h1>

<p align="center">
  <strong>Dual-brain collaboration between Antigravity (Gemini) and OpenAI Codex CLI (GPT)</strong><br/>
  <em>Two vantage points. Strict role separation. Zero repository pollution.</em>
</p>

<p align="center">
  <a href="./README.zh-CN.md">简体中文</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#five-collaboration-modes">Modes</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#security--privacy">Security</a>
</p>

---

## Why Parallax?

In astronomy, **parallax** measures true depth by observing the same object from two separated vantage points. Single-model agent workflows suffer from blind spots: an optimistic planner can overlook edge cases, while a defensive engineer can suppress bold ideas or hide bugs behind quiet fallbacks.

**Parallax** turns those complementary temperaments into a structured Antigravity plugin:
- **Antigravity (Gemini — follows your active session model)**: Architect, orchestrator, human-facing writer, and independent reviewer.
- **OpenAI Codex CLI (GPT — configurable model & reasoning effort)**: Principal engineer for all production/test code, independent read-only co-designer, and adversarial stress-tester.

### Key Highlights

- **100% Opt-In, Zero Intrusion**: Ships only an on-demand Skill (`/parallax`) with no global `rules/`. Ordinary conversations remain pure Antigravity until you invoke `/parallax` (or ask for dual-brain mode).
- **Sticky Multi-Turn Auto-Routing**: Activate once in a conversation and Parallax re-evaluates intent on every turn—answering pure Q&A locally without waking Codex, auto-switching across modes when appropriate, and strictly guarding the **Read-Only → Write** boundary.
- **Strict Role Separation**: Codex writes and tests engineering code; Antigravity designs, audits staged/unstaged/untracked diffs independently, and writes human-facing Artifacts/docs.
- **Zero Repository Pollution**: Prompts, JSONL logs, structured schema outputs, and bridge-managed `STATE.json` stay strictly inside Antigravity's scratch directory (enforced programmatically—in-repo `--state-dir` is rejected).
- **Deep Native Codex CLI Integration**: Uses `--output-schema` (5 strict JSON Schemas + built-in schema & semantic validation), subtask-scoped `codex exec resume` (warm thread reuse within each subtask, fresh threads with concise handoff summaries across subtasks, and `--ephemeral` fresh-eyes `Review`), native `codex exec review`, `codex debug models`, and version-aware `codex doctor`.
- **Cross-Platform & Zero Dependencies**: Pure Python 3.8+ standard library working across **Windows, macOS, and Linux**, with custom/OSS provider support and automated `/parallax init` setup.

---

## Five Collaboration Modes

You do not need to memorize mode names—`/parallax <your request>` automatically routes to the right mode, or you can specify one explicitly:

| Category | Mode | What Happens | Best For |
| :--- | :--- | :--- | :--- |
| **Read-Only** | **`Design`** | Default **double-blind independent ideation** (both brains ideate unanchored from a neutral brief) → mandatory Round 2 cross-pollination & stress-test (`proposals` + evidence-backed `objections`) → conditional Round 3 convergence → Antigravity synthesis with idea attribution | New architectures, RFCs, research/experiment plans, tech trade-offs |
| **Read-Only** | **`Review`** | Independent audit (native `codex review` or structured `read-only` audit + Antigravity review) → cross-triangulated report | Pre-merge PR review, uncommitted diff checks, data-leakage audits |
| **Read-Only → Write** | **`Debug`** | Defaults to **`Diagnose` (`read-only`)** with 2–4 competing hypotheses; switches to **`Fix` (`workspace-write`)** + regression test only when authorized | Hard bugs, training divergence, flaky tests, performance bottlenecks |
| **Write** | **`Quick`** | Antigravity writes crisp spec → Codex implements & self-tests → Antigravity audits full delta & gates (max 3 rounds) | Scoped features, utility scripts, refactors, adding unit tests |
| **Write** | **`Milestone`** | Phased `M1..Mn`: Preflight (`read-only`) → Implementation → Deterministic gates → Independent audit → Checkpoint (pairs with `/goal`) | Full projects, multi-stage engineering or ML research workflows |

> **Multi-Turn Safety**: Accepting a `Design` synthesis freezes the plan but does **not** silently edit code—implementation starts only when you explicitly ask to build/implement. Routine follow-up questions (*"Why choose X?"*, *"What did test 2 show?"*) are answered locally by Antigravity without spawning Codex. Say `"exit Parallax"` anytime to return to single-agent mode.

---

## Quick Start

### Prerequisites
- [Google Antigravity](https://antigravity.google)
- **Python 3.8+**
- **Git** (for installing/updating the plugin and Git-aware diff/review workflows)
- **OpenAI Codex CLI** — or a package manager (`npm`, `pnpm`, `bun`, or Homebrew on macOS) so `/parallax init` can install/upgrade it automatically

### 1. Install the Plugin

Clone this repository directly into Antigravity's global plugins directory:

**macOS / Linux:**
```bash
git clone https://github.com/ljn24/Parallax.git ~/.gemini/config/plugins/parallax
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/ljn24/Parallax.git "$env:USERPROFILE\.gemini\config\plugins\parallax"
```

Antigravity discovers the plugin automatically—`/parallax` is ready on your next turn.

### 2. Initialize & Configure (One-Time)

In Antigravity chat, run:
```text
/parallax init
```

Parallax will automatically:
1. Check and upgrade (or install) **OpenAI Codex CLI** to the latest version.
2. Probe required CLI capabilities (`--output-schema`, `--json`, `resume`, `exec review`, `doctor`) and network reachability.
3. Verify authentication (pausing **only** if you need to run `codex login`, `codex login --device-auth`, or configure API keys/custom providers).
4. Query available GPT models and supported reasoning efforts via `codex debug models`, and let you choose your defaults interactively.
5. Run a read-only schema smoke test against your effective configuration.

### 3. Start Collaborating

```text
/parallax design a pluggable caching layer for our API gateway
/parallax review uncommitted changes for concurrency bugs
/parallax implement pagination for the /v2/orders endpoint with unit tests
/parallax debug why the validation loss spikes after epoch 12
```

Pair with `/goal` for autonomous multi-milestone execution:
```text
/goal /parallax milestone implement the M1–M3 pipeline defined in our design
```

---

## Configuration

- **Antigravity (Gemini) side**: Always uses your active Antigravity session model and thinking level—zero extra configuration.
- **Codex (GPT) side**: Uses a clean 3-tier precedence hierarchy:
  1. **Per-session / ad-hoc override** (say *"use `gpt-X` with `xhigh` effort for this task"* in chat)
  2. **Parallax user config** (`~/.config/parallax/config.json`, managed via `/parallax config`)
  3. **Codex CLI default** (`inherit` — respects your `~/.codex/config.toml` out of the box)

Example `~/.config/parallax/config.json` (stored outside the plugin and your projects):
```json
{
  "schema_version": 1,
  "codex_bin": "auto",
  "model": "inherit",
  "reasoning_effort": "inherit",
  "sandbox_write": "workspace-write",
  "proxy_mode": "inherit",
  "env": {}
}
```

### Setup & Maintenance Commands

| Command | Description |
| :--- | :--- |
| `/parallax init` | Automated setup: install/update Codex CLI, verify auth & network, pick default model & effort, run smoke test |
| `/parallax config` | View or change default Codex model and reasoning effort |
| `/parallax doctor` | Diagnostic-only environment, binary, capability, auth, and network check |
| `/parallax update` | Upgrade **OpenAI Codex CLI** to the latest version (does not modify the Parallax plugin itself) |

### Updating & Uninstalling Parallax

- **Update Parallax plugin**:
  ```bash
  git -C ~/.gemini/config/plugins/parallax pull
  ```
  *(Windows PowerShell: `git -C "$env:USERPROFILE\.gemini\config\plugins\parallax" pull`)*
- **Disable or uninstall**: Toggle or remove Parallax from Antigravity's **Customizations / Plugins** UI, or delete `~/.gemini/config/plugins/parallax`.
- **Optional config cleanup**: Remove `~/.config/parallax/config.json` if you no longer want saved preferences.

---

## Security & Privacy

Parallax clearly separates **programmatic bridge guarantees** from **orchestrator protocol rules**:

### Programmatically Enforced (`codex_bridge.py`)
- **Zero Proxy Interference**: `proxy_mode` defaults strictly to `"inherit"`. Parallax never hardcodes proxies or reads OS proxy registries; it respects standard `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` and Codex's native `~/.codex/.env`.
- **Read-Only Sandbox Lock**: `Design`, `Review`, `Preflight`, and native `review` always force `read-only` sandboxing. Write roles default to `workspace-write` and never silently escalate to `danger-full-access`.
- **Workspace-Bound Resume & State Isolation**: Rejects cross-workspace thread resumption, ephemeral-thread resumption, in-repo `--state-dir` paths, and duplicate `--run-id` overwrites.
- **Credential Hygiene & Redaction**: Parallax never reads or stores OpenAI login credentials (`auth.json` tokens or API keys). Any optional `config.env` entries are automatically `<redacted>` in diagnostic output and excluded from installer/updater subprocesses.
- **Separated Verification Envelope**: Reports `process_ok`, `output_valid`, `schema_errors`, `task_status`, `semantic_warnings`, and `gates_passed` independently.

### Enforced by the Orchestrator Protocol (`SKILL.md` / `references/`)
- **Read-Only → Write Authorization Gate**: Requires clear user intent before crossing from design/audit/diagnosis into code writes.
- **Circuit Breakers & Human Gates**: Halts after 3 consecutive failed revision rounds (or any `blocked` preflight/execution) and pauses before irreversible actions (remote Git pushes, dataset deletions, blind test-set unlocks).

---

## Repository Layout

```text
Parallax/
├── plugin.json                         # Antigravity plugin manifest
├── assets/logo.svg                     # Plugin icon
├── README.md / README.zh-CN.md         # Documentation (EN / ZH)
├── skills/parallax/
│   ├── SKILL.md                        # Core orchestrator protocol (/parallax)
│   ├── references/
│   │   ├── modes.md                    # 5 collaboration modes & per-turn routing
│   │   ├── setup.md                    # Automated init, update, config & doctor flows
│   │   └── state-and-safety.md         # Zero-pollution state, compaction recovery & guardrails
│   ├── schemas/                        # Strict JSON Schemas for --output-schema
│   │   ├── design.schema.json
│   │   ├── preflight.schema.json
│   │   ├── execute.schema.json
│   │   ├── debug.schema.json
│   │   └── review.schema.json
│   └── scripts/
│       └── codex_bridge.py             # Pure stdlib cross-platform Codex CLI bridge
└── tests/
    └── test_codex_bridge.py            # Standard-library unittest suite
```

## Running Tests

```bash
python3 -W error -m unittest discover -s tests -v
```

### Local Development (Live Reload)

To develop Parallax directly from a cloned repo without copying files into `~/.gemini/config/plugins/`, register its parent directory in `~/.gemini/config/plugins.json`:

```json
{
  "entries": [
    {
      "path": "/path/to/parent/folder",
      "include_only": ["Parallax"]
    }
  ]
}
```

Remove the entry from `~/.gemini/config/plugins.json` to unlink the development registration.

## License

[MIT](./LICENSE)
