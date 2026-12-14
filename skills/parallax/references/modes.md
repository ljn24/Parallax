# Parallax Five Collaboration Modes

All five modes enforce **strict role separation** (Antigravity architects, directs, writes human-facing docs, and independently reviews; Codex CLI writes all engineering code and conducts read-only stress-tests) and **zero repository pollution** (all prompts, logs, and structured outputs stay in `--state-dir`).

## Mode Matrix & Auto-Routing Signals

| Category | Mode | Codex Role & Sandbox | Primary Intent Signals |
| :--- | :--- | :--- | :--- |
| **Read-Only** | **`Design`** | `--role design` (`read-only`) | New project/idea, architecture design, RFC, research plan, trade-off evaluation |
| **Read-Only** | **`Review`** | `review` or `--role review` (`read-only`) | Audit PR/commit/uncommitted diff, codebase health check, security or data-leakage audit |
| **Read-Only → Write** | **`Debug`** | `Diagnose`: `--role debug --sandbox read-only`<br>`Fix` (authorized): `--role debug` (`workspace-write`) | Hard bug, training divergence, flaky test, perf bottleneck. **Defaults to read-only `Diagnose`** unless user explicitly asks to fix |
| **Write** | **`Quick`** | `--role execute` (`workspace-write`) | Explicit request for a single clear feature, small script, localized refactor, or unit tests |
| **Write** | **`Milestone`** | `--role preflight` (`read-only`) + `--role execute` (`workspace-write`) | Explicit request to build a multi-stage project or ML experiment roadmap (pairs with `/goal`) |

## Per-Turn Auto-Switching & Thread Lifecycle Rules

Once Parallax is active in a conversation, **re-evaluate intent on every user message**:
1. **Local Q&A stays local**: Questions about existing reports, formulas, trade-offs, or progress ("Why did you pick X?", "Explain step 2", "What failed?") are answered directly by Antigravity **without dispatching Codex**, keeping Parallax active.
2. **Design acceptance ≠ Write authorization**: Saying *"Looks great"* or *"Approved, what about edge case Y?"* accepts or refines the design while staying **read-only**. Switch to `Quick` or `Milestone` **only** when the user gives clear implementation intent (*"Start implementing"*, *"Execute M1–M3"*, *"Go ahead and code this"*). If ambiguous, confirm before writing.
3. **Announce switches cleanly**: Whenever automatically switching modes (e.g., `Design` → `Milestone`, `Quick` → `Review`, `Milestone` → `Debug / Diagnose`), state the new mode in one concise line before dispatching.
4. **Thread Lifecycle (Reuse Inside a Subtask, Fresh Across Subtasks)**:
   - **Reuse (`--session-id <thread_id>`)** across consecutive turns of the same subtask: `Design` Round 1 → Round 2 → immediately authorized `Quick` or `M1`; `Milestone M(k)` `Preflight` → `Execute` → revision/cleanup; `Debug / Diagnose` → authorized `Debug / Fix`; immediate follow-up refactor on just-written code. Because `codex_bridge.py` places `--sandbox` before `resume`, resuming a durable `read-only` thread into `workspace-write` upgrades permissions cleanly.
   - **Start a fresh thread** once a subtask or milestone is approved and closed (or when switching to an unrelated module), including a concise Antigravity handoff summary (frozen decisions, completed changes, key files, invariants) at the top of the prompt.
   - **Never reuse for `Review`**: `Review` always runs `--ephemeral` for fresh, unbiased eyes.

## Complementary Temperament Protocol

- **Counterbalancing optimistic planning (for Codex)**: Instruct Codex to inspect real code/data/constraints and challenge hidden assumptions, mathematical edge cases, failure modes, and integration risks—**with concrete evidence**.
- **Counterbalancing defensive inertia (for Codex & Gemini)**:
  - In `Design` (`design.schema.json`), every objection requires `evidence` and `mitigation_or_probe`; in `Preflight` (`preflight.schema.json`), every issue requires `evidence` and `proposed_adjustment`. Hollow vetoes without a minimal test or alternative are invalid.
  - In `Quick`, `Milestone`, and `Debug / Fix` audits, explicitly check that Codex did **not** mask root causes behind overly defensive `try/except`, silent fallbacks, weakened assertions, or dead compatibility shims.

---

## Mode 1: `Design` (Read-Only Dialectical Co-Design)

**Goal**: Produce a high-ceiling yet battle-tested design or research plan without modifying repository files.

1. **Thesis (Antigravity)**:
   - Explore the workspace (read-only) as needed.
   - Draft a clear architectural or methodological proposal: goals, key innovations/approaches, explicit assumptions, interfaces, risks, and success criteria.
   - Respect any user preference on boldness vs conservatism (e.g., "maximize research novelty/performance" vs "minimize production risk").
2. **Antithesis (Codex CLI — `read-only`, durable thread)**:
   - Write the proposal + concrete questions to `<state-dir>/design_prompt.md`.
   - Dispatch without `--ephemeral` so follow-up design rounds or an immediately authorized implementation can reuse the warm codebase context:
     ```text
     <python> "<skill_dir>/scripts/codex_bridge.py" run \
       --role design --cwd "<workspace>" --state-dir "<state-dir>" \
       --prompt-file "<state-dir>/design_prompt.md"
     ```
   - Codex reads files/runs read-only checks and returns `design.schema.json`.
   - For an optional Round 2 (max 2 rounds), resume the same durable thread (`--session-id <thread_id>`) with your point-by-point responses.
3. **Synthesis (Antigravity)**:
   - Evaluate every Codex objection independently: mark each **Accepted**, **Accepted with Revision**, or **Rejected (with rationale)**.
   - Deliver the final synthesized plan as a clean **Antigravity Artifact** (or concise reply for short designs).
   - **Read-Only Exit**: Freeze the approved plan into `<state-dir>/CONTRACT.md` when accepted, and **wait for explicit user authorization** before promoting to `Quick` or `Milestone`.

---

## Mode 2: `Review` (Read-Only Independent Dual-Perspective Audit)

**Goal**: Catch subtle bugs, architectural flaws, security risks, or data-leakage errors via two independent eyes.

1. **Choose the Exact Codex Review Command**:
   - **Standard Git diff review (no custom prompt)**: Use native `codex_bridge.py review` (strictly requires a valid Git repo; `--uncommitted`, `--base <branch>`, and `--commit <sha>` are mutually exclusive; `--title` is only valid with `--commit`; **do not pass `--prompt` or `--prompt-file`** alongside target flags):
     ```text
     <python> "<skill_dir>/scripts/codex_bridge.py" review \
       --cwd "<workspace>" --state-dir "<state-dir>" --uncommitted --ephemeral
     ```
   - **Focused or non-diff audit (custom instructions, e.g., concurrency audit, data-leakage check, specific directory)**: Use `codex_bridge.py run --role review --ephemeral` with `--prompt-file` (enforces `--sandbox read-only` + `review.schema.json`).
2. **Independent Antigravity Pass**:
   - Inspect unstaged (`git diff`), staged (`git diff --cached`), and untracked files (`git status --short`) yourself *before* letting Codex's findings anchor your judgment.
3. **Cross-Triangulated Report (Antigravity)**:
   - Deduplicate and merge findings, explicitly separating:
     - **High-Confidence Consensus Findings** (flagged by both perspectives)
     - **Antigravity Architectural / Logic Findings**
     - **Codex Implementation / Edge-Case Findings**
     - **Rejected / Filtered False Positives** (with evidence)
   - Never edit code during `Review` unless the user explicitly authorizes switching to `Quick` to fix findings.

---

## Mode 3: `Quick` (Lightweight Single-Loop Engineering)

**Goal**: Fast, disciplined engineering for explicitly authorized scoped features, scripts, refactors, or unit tests.

1. **Baseline & Spec (Antigravity)**:
   - Capture pre-edit baseline (`git rev-parse --short HEAD` and `git status --porcelain`) so pre-existing user changes are never confused with Codex edits.
   - Write a crisp spec to `<state-dir>/quick_spec.md`: goal, owned files/interfaces, edge cases, non-goals, irreversible-action prohibitions, and exact deterministic verification commands.
2. **Implementation (Codex CLI — `workspace-write`, durable thread)**:
   - Dispatch **without `--ephemeral`** (if immediately promoted from `Design` or following up directly on just-written code, pass `--session-id <thread_id>` to reuse the warm thread; otherwise start a fresh durable thread):
     ```text
     <python> "<skill_dir>/scripts/codex_bridge.py" run \
       --role execute --cwd "<workspace>" --state-dir "<state-dir>" \
       --prompt-file "<state-dir>/quick_spec.md"
     ```
   - Check the returned envelope: `process_ok`, `output_valid`, `task_status`, `semantic_warnings`, `gates_passed`, and `sandbox_error_detected`.
3. **Deterministic Gate + Independent Audit (Antigravity)**:
   - Inspect the full delta against your pre-edit baseline: `git status --porcelain`, `git diff` (unstaged), `git diff --cached` (staged), and contents of newly created untracked files.
   - Verify deterministic test/build commands independently (re-run key checks yourself if evidence is incomplete or warnings exist).
   - Audit for spec compliance, edge cases, silent defensive masking (`try/except` swallowing errors), and out-of-scope edits.
   - If defects exist: write numbered revision notes and resume the exact durable thread (`--session-id <thread_id>`). **Circuit breaker: max 3 revision rounds** before escalating to the user.
4. **Handoff**: Report verified changes, test results, and any residual risks.

---

## Mode 4: `Milestone` (Phased Engineering / Research Loop)

**Goal**: Autonomous, gated multi-milestone delivery (`M1 -> Mn`), designed to pair with `/goal`.

1. **Freeze Contract (Antigravity)**:
   - Break work into verifiable milestones `M1..Mn` with hard acceptance criteria and deterministic verification commands. Save to `<state-dir>/CONTRACT.md`.
   - Confirm user authorization for the milestone roadmap before writing code.
2. **Per-Milestone Closed Loop (`M(k)`)** *(one durable thread per milestone; fresh thread with handoff summary when advancing to `M(k+1)`)*:
   - **Step 2.1 — Preflight (`read-only`, durable thread)**:
     - Dispatch `codex_bridge.py run --role preflight` (no `--ephemeral`; for `M1` promoted immediately from `Design`, you may resume the `Design` thread via `--session-id`).
     - Enforce exact `preflight.schema.json` verdicts:
       - `verdict == "blocked"`: **Halt implementation immediately**; resolve the blocker or escalate to the user.
       - `verdict == "ready_with_revisions"`: Evaluate every issue's `evidence` and `proposed_adjustment`, revise the `M(k)` spec accordingly (re-run Preflight on the same thread if scope changed materially).
       - `verdict == "ready"`: Proceed to Step 2.2.
   - **Step 2.2 — Baseline & Implementation (`workspace-write`, resume `M(k)` thread)**:
     - Record pre-milestone Git baseline (`HEAD` + `git status --porcelain`).
     - Dispatch `codex_bridge.py run --role execute --session-id <M(k)_thread_id>` so implementation directly inherits the `Preflight` context while upgrading sandbox to `workspace-write`.
   - **Step 2.3 — Hard Deterministic Gates First**:
     - Inspect `process_ok`, `output_valid`, `semantic_warnings`, and `gates_passed`, and verify project tests/builds/linters directly.
   - **Step 2.4 — Independent Audit (Antigravity)**:
     - Audit unstaged, staged, and untracked deltas independently.
     - Verdict: `APPROVED` or `CHANGES_REQUESTED` (resume `--session-id <thread_id>`; circuit breaker at 3 failed rounds or `task_status == "blocked"`).
   - **Step 2.5 — Checkpoint & Advance**:
     - Update `<state-dir>/STATE.json` milestone progress. Record a local Git checkpoint only if authorized by the user (never push to remote without explicit confirmation). Advance to `M(k+1)`.
3. **Final Delivery**: Present a structured milestone summary (Artifact for large projects) with verified metrics/tests and final `git status`.

---

## Mode 5: `Debug` (Two-Phase Multi-Hypothesis Root-Cause Hunter)

**Goal**: Defeat single-model tunnel vision on stubborn bugs, numerical/training divergence, or regressions—without prematurely editing code.

1. **Phase A — `Debug / Diagnose` (Default, `read-only`, durable thread)**:
   - Read logs, stack traces, and relevant code yourself.
   - Formulate **2–4 competing root-cause hypotheses** plus concrete falsification probes.
   - If the user asked to investigate/explain without explicitly authorizing edits, dispatch read-only without `--ephemeral` so Phase B can resume directly:
     ```text
     <python> "<skill_dir>/scripts/codex_bridge.py" run \
       --role debug --sandbox read-only --cwd "<workspace>" --state-dir "<state-dir>" \
       --prompt-file "<state-dir>/debug_diagnose_prompt.md"
     ```
   - Report the verified root cause and proposed minimal fix, then ask for authorization before modifying files.
2. **Phase B — `Debug / Fix` (`workspace-write`, when explicitly authorized)**:
   - Record Git baseline, then resume the Phase A thread (`--session-id <thread_id>`, upgrading sandbox to `workspace-write`; or start fresh if skipping Phase A) with `codex_bridge.py run --role debug`, instructing Codex to confirm reproduction, apply a **minimal root-cause fix**, and add a **regression test** that fails before and passes after.
   - Check `semantic_warnings` (the bridge automatically flags `status == "fixed"` when `reproduced == false`, `confirmed_root_cause` is missing, `regression_test` is missing, or `verification_passed == false`).
   - Independently inspect unstaged, staged, and untracked deltas with special scrutiny against symptom-masking (swallowed exceptions, arbitrary sleeps/retries, loosened tolerances). Resume via `--session-id <thread_id>` if needed (max 3 rounds).
