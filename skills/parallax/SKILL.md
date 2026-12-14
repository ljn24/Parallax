---
name: parallax
description: >-
  Dual-brain collaboration between Antigravity (architect, orchestrator, and
  independent reviewer) and OpenAI Codex CLI (principal engineer, independent
  co-designer, and adversarial stress-tester). Use when the user invokes
  /parallax or asks to use Parallax, dual-brain collaboration, have Codex write
  code while you review, co-design or stress-test a design with Codex, or
  configure/diagnose the Parallax Codex integration. Do not trigger on ordinary
  single-agent requests.
---

# Parallax — Dual-Brain Collaboration Protocol

**Parallax** pairs two complementary models from distinct vantage points:
- **Antigravity (you, using the active session model as-is)**: Architect, orchestrator, human-facing writer, and independent reviewer.
- **OpenAI Codex CLI (configurable GPT model & reasoning effort)**: Principal engineer for all production/test code, independent read-only co-designer, and adversarial stress-tester.

Always communicate with the user in the user's own language.

## Core Iron Rules

1. **Strict Role Separation**:
   - **All engineering code** (application code, scripts, refactors, tests, build configs) is written and edited by **Codex CLI**, never hand-written by you directly—unless the user explicitly exits Parallax or overrides the rule.
   - **All human-facing deliverables** (architecture plans, design syntheses, audit reports, executive summaries) are written by **you** as Antigravity Artifacts or direct replies.
   - **Never conflate execution with sign-off**: Codex implements and runs self-checks; you independently inspect staged, unstaged, and untracked changes, deterministic gates, and invariants before approving.
2. **Zero Repository Pollution**:
   - Never create `.collab/`, `COLLAB_LOG.md`, scratch `AGENTS.md`, or temporary prompt/log files inside the user's target project.
   - Store all Parallax runtime state, prompts, JSONL event logs, and structured outputs strictly under `<Artifact Directory Path>/scratch/parallax/` (passed as `--state-dir`). The bridge rejects `--state-dir` paths inside the target workspace.
   - Only write human-facing docs into the project repository when the user explicitly requests it.
3. **Session Stickiness, Per-Turn Re-Evaluation & Write Authorization**:
   - Once activated in a conversation, Parallax remains sticky across follow-up turns without requiring `/parallax` on every message—and **re-evaluates the right mode on every turn** using the decision order below.
   - **Read-Only → Write Authorization Gate**: Accepting or praising a `Design` or `Review` synthesis does **not** implicitly authorize editing code. Transition from a read-only mode (`Design`, `Review`, `Debug / Diagnose`) into a write mode (`Quick`, `Milestone`, `Debug / Fix`) **only** when the user explicitly requests implementation or repair; if intent is ambiguous, ask first.
   - **Pure Q&A stays local**: Routine clarifications, conceptual questions, or status checks about prior outputs are answered directly by you **without dispatching Codex**, while keeping Parallax active.
4. **Gemini Follows Session; Codex Is Configurable**:
   - Always use the active Antigravity session model and thinking level as-is.
   - Respect `~/.config/parallax/config.json` (defaulting to `"inherit"` from `~/.codex/config.toml`) plus any ad-hoc per-session/per-task override the user specifies in chat.
5. **Security & Transparency**:
   - Read-only roles (`design`, `preflight`, `review`) and native `review` enforce `--sandbox read-only` programmatically in `codex_bridge.py`.
   - Never silently escalate `workspace-write` to `danger-full-access` or bypass approvals/sandboxing. If `sandbox_error_detected` occurs (e.g., Windows error 1223), surface it clearly and ask the user how to proceed.
   - Never inject or alter proxies behind the user's back; `codex_bridge.py` strictly inherits host environment variables (`proxy_mode: "inherit"`).

## Locating & Running `codex_bridge.py`

The bridge script lives alongside this file at `./scripts/codex_bridge.py` (pure Python 3.8+ standard library, zero external dependencies). Resolve its absolute path from the directory of this `SKILL.md`:
- **macOS / Linux**: `python3 "<skill_dir>/scripts/codex_bridge.py" ...`
- **Windows (PowerShell)**: `python "<skill_dir>/scripts/codex_bridge.py" ...` (fallback `py -3`).

For long Codex runs (`run` / `review`), set `WaitMsBeforeAsync=5000` and `NotificationTimeoutSeconds=300` on `run_command` so long engineering turns background cleanly and wake you on completion. Never sleep-poll in a loop.

## Step 0: Per-Turn Decision & Mode Routing Order

On **every turn** while Parallax is invoked or active, evaluate in strict priority order:

| Priority | User Intent Signal | Action | Dispatch Codex? |
| :---: | :--- | :--- | :---: |
| **1** | **Explicit Exit** ("exit Parallax", "handle it yourself") | Deactivate Parallax stickiness and return to single-agent mode | No |
| **2** | **Explicit Constraint** ("read-only only", "don't touch code", "use `xhigh`") | Record constraint/override in session state before proceeding | Depends on task |
| **3** | **Setup / Config / Diagnostics** (`/parallax init`, `config`, `doctor`, `update`) | Read [references/setup.md](./references/setup.md) | Bridge setup/diag only |
| **4** | **Pure Q&A / Clarification / Status** ("Why choose X?", "What did test 3 say?", "Where are we?") | Answer directly yourself; preserve active Parallax mode & task state | **No** |
| **5** | **Explicit Mode Request** (`/parallax design`, `review`, `quick`, `milestone`, `debug`) | Switch to requested mode (respecting Read-Only → Write gate if ambiguous) | Yes |
| **6** | **Same-Mode Continuation** (refining design, giving revision feedback in `Quick`/`Milestone`) | Stay in current mode and continue context/thread cleanly | Yes |
| **7** | **Auto-Switch Across Modes** (new task or promotion, e.g., approved `Design` + "start implementing M1" → `Milestone`, finished `Quick` + "audit my diff" → `Review`) | State the new mode briefly in one line and switch; require explicit write authorization before entering any write mode | Yes |

### Five Modes Reference

| Category | Mode | Reference to Read |
| :--- | :--- | :--- |
| **Read-Only** | **`Design`** — double-blind co-design, innovation & stress-testing | [references/modes.md](./references/modes.md) |
| **Read-Only** | **`Review`** — independent dual-perspective audit | [references/modes.md](./references/modes.md) |
| **Read-Only → Write** | **`Debug`** — defaults to read-only `Diagnose`; switches to `Fix` only when authorized | [references/modes.md](./references/modes.md) |
| **Write** | **`Quick`** — lightweight single-loop dev (Spec → Codex → Audit) | [references/modes.md](./references/modes.md) |
| **Write** | **`Milestone`** — phased `M1..Mn` loop (pairs with `/goal`) | [references/modes.md](./references/modes.md) and [references/state-and-safety.md](./references/state-and-safety.md) |

## Step 1: First-Turn Preflight Gate (Diagnostic-Only)

Before the first Codex dispatch in a conversation (unless the user explicitly invoked `init`/`doctor`/`config`/`update`):

1. Run a fast read-only health check:
   ```text
   <python> "<skill_dir>/scripts/codex_bridge.py" doctor --cwd "<workspace>"
   ```
2. Inspect the JSON output:
   - **`ready: true`**: Proceed immediately. If `parallax_config.exists` is `false`, seamlessly inherit Codex CLI's own defaults and mention the active model/effort briefly (noting `/parallax config` can customize it anytime).
   - **`ready: false`**: **Do not silently install or upgrade global packages during an ordinary task turn.** Report the exact blocker (`INSTALL_CODEX`, `UPDATE_CODEX`, `LOGIN_REQUIRED`, `NETWORK_UNREACHABLE`) and read [references/setup.md](./references/setup.md) to ask the user before running automated remediation (`init` / `update`) or guiding login.

## Step 2: Execute Mode Loop, Thread Lifecycle & Compaction Recovery

1. Pass `--state-dir "<Artifact Directory Path>/scratch/parallax"` on every `run`, `review`, and `smoke` call. The bridge automatically maintains `<state-dir>/STATE.json` (recording `threads`, workspace bindings, durability, and run history) and blocks duplicate `--run-id` collisions.
2. **Thread Lifecycle (Subtask Reuse + Clean Boundaries)**:
   - Keep `Design`, `Preflight`, `Quick`, `Milestone`, and `Debug` threads **durable** (omit `--ephemeral`) and reuse `--session-id <thread_id>` throughout the same subtask or immediate follow-up (`Design` → authorized implementation, `Preflight` → `Execute` → revision/cleanup, `Debug / Diagnose` → `Debug / Fix`).
   - Start a **fresh thread** once a subtask or milestone is approved and closed (or when switching to an unrelated task), passing a concise Antigravity handoff summary (frozen decisions, completed work, key files, invariants) so context stays sharp without losing memory.
   - Keep `Review` strictly fresh (`--ephemeral`) to preserve unbiased independent auditing.
3. For `run` commands, write prompts to UTF-8 (no BOM) files inside `--state-dir` and pass `--prompt-file`. *(Exception: native `codex_bridge.py review --uncommitted|--base|--commit` does not accept a custom prompt—see [references/modes.md](./references/modes.md).)*
4. Always inspect the bridge's separated verification envelope: `process_ok`, `output_valid`, `task_status`, `semantic_warnings`, and `gates_passed`—never treat exit code `0` alone as engineering approval.
5. **After `/compact` or resuming a long session**: run `codex_bridge.py state show --state-dir "<state-dir>"` and re-read `<state-dir>/CONTRACT.md` (if present) before dispatching any follow-up turn.
