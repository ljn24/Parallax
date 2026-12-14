# State Management, Safety Guardrails & Optional Extensions

## 1. Zero-Pollution Runtime State (`--state-dir`)

Parallax enforces zero repository pollution at the bridge level: `codex_bridge.py` resolves `--state-dir` and **programmatically rejects** any path inside `--cwd` (the target workspace), and rejects duplicate `--run-id` collisions so stale outputs can never bleed into a new run.

```text
<Artifact Directory Path>/scratch/parallax/
├── STATE.json                  # Automatically maintained atomically by codex_bridge.py
├── CONTRACT.md                 # Frozen spec / milestone contract (written by Antigravity)
├── <run-id>_prompt.md          # Task prompts dispatched to Codex
├── <run-id>.events.jsonl       # Raw Codex JSONL event stream
├── <run-id>.last.json / .md    # Final output from Codex (-o)
└── <run-id>.meta.json          # Separated verification envelope & metadata
```

### Bridge-Managed `STATE.json` Shape
`codex_bridge.py` atomically updates `threads` and `runs` after every `run` and `review` while preserving orchestrator-level keys (`active`, `mode`, `current_milestone`, `session_overrides`):
```json
{
  "schema_version": 1,
  "active": true,
  "mode": "milestone",
  "workspace": "/abs/path/to/repo",
  "session_overrides": {
    "model": null,
    "reasoning_effort": null
  },
  "current_milestone": "M1",
  "threads": {
    "01a2...": {
      "workspace": "/abs/path/to/repo",
      "role": "execute",
      "ephemeral": false,
      "resumable": true,
      "last_run_id": "20261214T013000Z_execute_a1b2c3",
      "updated_at": "2026-12-14T01:30:12Z"
    }
  },
  "runs": [
    {
      "run_id": "20261214T012500Z_preflight_9f8e7d",
      "role": "preflight",
      "thread_id": "01a1...",
      "task_status": "ready_with_revisions",
      "gates_passed": true
    }
  ]
}
```

### Compaction (`/compact`) & Cross-Session Recovery
- **After `/compact` in a long conversation**: Before dispatching any Codex turn, run:
  ```text
  <python> "<skill_dir>/scripts/codex_bridge.py" state show --state-dir "<Artifact Directory Path>/scratch/parallax"
  ```
  and re-read `<state-dir>/CONTRACT.md` (if present). Verify `current_milestone`, active `threads`, and `git status --short` before continuing so work is never duplicated and circuit breakers are never forgotten.
- **Across separate Antigravity conversations**: The user can `@`-mention the prior conversation or point to its `CONTRACT.md`. Always start fresh threads in the new workspace/state directory unless explicitly verifying the workspace binding.

---

## 2. Programmatic Guardrails vs. Orchestrator Protocol Rules

Be transparent about what is enforced in code vs. by the orchestrating protocol:

### Programmatically Enforced by `codex_bridge.py`
1. **Read-Only Sandbox Lock**: `design`, `preflight`, `review` roles and native `review` always enforce `read-only` sandboxing regardless of `sandbox_write` or `~/.codex/config.toml`.
2. **Workspace-Bound Resume & Sandbox Upgrades**: `codex exec -C <cwd> --sandbox <mode> resume <session_id>` places workspace and sandbox flags before `resume`, allowing durable `read-only` threads (`Design`, `Preflight`, `Debug / Diagnose`) to resume cleanly into `workspace-write` once authorized, while `cmd_run` validates `session_id` against `STATE.json` to block cross-repo and ephemeral-thread resumes.
3. **Incompatible Flag Rejection**: Rejects `--ephemeral + --session-id`, `--worktree + --ephemeral`, `--worktree + --session-id`, and native `review` target flags combined with custom prompts or `--title` without `--commit`.
4. **In-Repo State & Collision Blocking**: Rejects `--state-dir` inside `--cwd` and refuses duplicate `--run-id` overwrites.
5. **Separated Verification & Semantic Checks**: Emits distinct `process_ok`, `output_valid`, `schema_errors`, `task_status`, `semantic_warnings`, and `gates_passed` fields.
6. **Secret Redaction & Safe Config**: Redacts `config.env` values (`<redacted>`) in serialized diagnostics, separates installer env from inference env, writes `config.json` atomically, and refuses to silently overwrite malformed config files.

### Enforced by the Antigravity Orchestrator Protocol
1. **Per-Turn Routing & Read-Only → Write Authorization Gate**: Never cross from read-only modes into code edits without clear user authorization.
2. **Pre-Edit Baseline & Complete Delta Audit**: Capture `HEAD` + `git status --porcelain` before write turns; audit unstaged (`git diff`), staged (`git diff --cached`), and new untracked files afterward.
3. **Transparent Sandbox Escalation**: If `sandbox_error_detected: true` occurs (e.g., Windows error 1223), halt and ask the user whether to fix the local sandbox or explicitly authorize a different policy—never silently escalate to `danger-full-access`.
4. **Revision & Design Circuit Breaker (Max 3 Rounds)**: Halt after 3 consecutive `CHANGES_REQUESTED` rounds on a single task/milestone—or after 3 Codex rounds in `Design` if genuine architectural trade-offs remain unresolved—or immediately on `preflight` `verdict == "blocked"` or `execute`/`debug` `status == "blocked"`, and escalate to the user with evidence from both sides.
5. **Human Confirmation Gates (Irreversible Actions)**: Include explicit exclusions in every Codex implementation prompt and confirm with the user before deleting datasets/databases, unlocking blind test sets, pushing/force-pushing to Git remotes, or deploying/publishing.
6. **Worktree Isolation (`--worktree`)**: Only use `--worktree` on fresh non-ephemeral runs when explicitly requested for risky refactors; inspect the resulting worktree diff directly before integrating or discarding it, and do not re-pass `--worktree` on follow-up `resume` turns.

---

## 3. Optional Extension: Remote Compute / SSH Clusters

Parallax defaults to **100% local single-machine execution** with zero remote assumptions.

Only if the **user explicitly specifies** a remote compute target (e.g., an SSH GPU server or Slurm cluster):
- Record the user-provided target in `<state-dir>/CONTRACT.md`.
- Keep Antigravity and Codex CLI orchestration local, passing the user's remote execution instructions in the task prompt.
- Never assume or probe remote hosts unless explicitly requested.
