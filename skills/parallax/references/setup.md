# Parallax Setup, Auto-Update, Diagnostics & Configuration

Use this guide for `/parallax init`, `/parallax config`, `/parallax doctor`, `/parallax update`, or when Step 1 Preflight reports `ready: false`.

## Automation & Safety Principle

- During **explicit setup commands** (`/parallax init`, `/parallax update`), automate every non-interactive installation, upgrade, diagnostic, and configuration step.
- During **ordinary task turns** (e.g., `/parallax design ...`), Step 1 Preflight is **diagnostic-only**: if Codex CLI is missing or outdated, report the finding and ask before modifying global CLI packages.
- Always pause for the user on:
  1. **Authentication** (`codex login` / OAuth / API key) — never read, store, or automate user login credentials.
  2. **Preferences** (default GPT model & reasoning effort) via `ask_question`.
  3. **Elevated permissions or sandbox fallback approval** if an install needs `sudo`/store action or Windows sandbox errors occur.

---

## 1. Full Setup Flow (`/parallax init`)

Execute in order:

### Step A — Run Diagnostics
```text
<python> "<skill_dir>/scripts/codex_bridge.py" doctor --cwd "<workspace>"
```

### Step B — Auto-Install or Upgrade Codex CLI to Latest
```text
<python> "<skill_dir>/scripts/codex_bridge.py" update
```
Inspect the returned JSON:
- `status == "installed"` or `"updated"`: report `old_version -> new_version` and selected binary.
- `status == "already_latest"`: confirm up-to-date version.
- `status == "unchanged"` or `"unknown"`: report honestly that the updater exited without raising the version (or that latest registry version could not be checked offline) rather than claiming it is latest.
- `status == "manual_action_required"`: print `manual_command` cleanly and wait for the user.

*(Note: `/parallax update` upgrades the **OpenAI Codex CLI** dependency; updating Parallax itself is done via `git pull` in the plugin install directory.)*

### Step C — Re-check Auth & Connectivity
```text
<python> "<skill_dir>/scripts/codex_bridge.py" doctor --cwd "<workspace>"
```
- **If `auth.authenticated == false`** (and the user is not using a custom non-OpenAI `model_provider`):
  - Pause and ask the user to authenticate in their terminal:
    - Local desktop: `codex login`
    - Headless / SSH host: `codex login --device-auth`
    - API key workflow: `OPENAI_API_KEY` / `CODEX_API_KEY` or `codex login --with-api-key`
  - Once they confirm, re-run `doctor` to verify `auth.authenticated == true`.
- **If `network.checked == true` and `network.ok == false`**:
  - Show the diagnostic summary from `doctor` (note: older Codex CLIs lacking `--network-only` degrade cleanly rather than throwing false errors).
  - Suggest standard checks: internet connectivity, shell `HTTP_PROXY`/`HTTPS_PROXY`, or Codex's native `~/.codex/.env`. Never alter proxy settings behind the user's back.

### Step D — Query Live Models & Pick Defaults
```text
<python> "<skill_dir>/scripts/codex_bridge.py" models
```
Inspect `catalog.source`, `catalog.freshness`, `codex_defaults`, and `catalog.models` (`visibility == "list"`):
- Note: if `catalog.source` fell back to `models_cache.json`, mention its freshness transparently; if the user uses a custom/OSS provider with an empty catalog, allow entering a custom model slug directly.
- Use `ask_question` (minimalist single default — Option A):
  1. **Default GPT / Codex Model**: `(Recommended) Inherit Codex CLI default (currently <codex_default_model>)` + top visible models from the catalog (never hardcode model names).
  2. **Default Reasoning Effort**: `(Recommended) Inherit Codex CLI default (currently <codex_default_effort>)` + effort levels supported by the chosen model (`supported_reasoning_levels`).
- Save to `~/.config/parallax/config.json`:
  ```text
  <python> "<skill_dir>/scripts/codex_bridge.py" config set --model "<chosen_model_or_inherit>" --reasoning "<chosen_effort_or_inherit>"
  ```
- *(Antigravity/Gemini always follows your active session model—never prompt for Gemini model settings.)*

### Step E — End-to-End Smoke Verification
Verify the user's actual effective model and reasoning effort end-to-end:
```text
<python> "<skill_dir>/scripts/codex_bridge.py" smoke --cwd "<workspace>" --state-dir "<Artifact Directory Path>/scratch/parallax"
```
Confirm `exit_code == 0`, `output_valid == true`, `gates_passed == true`, and `structured_output == {"status": "ok", "echo": "parallax_ready"}`. Report the final summary cleanly.

---

## 2. Quick Config Changes (`/parallax config`)

- View current & effective settings (any `env` values are automatically `<redacted>`):
  `codex_bridge.py config show`
- Update interactively: run `codex_bridge.py models`, ask via `ask_question`, then run `codex_bridge.py config set --model ... --reasoning ...`.
- Update directly if the user specified values (e.g., `/parallax config model=gpt-X effort=high`): run `config set` directly and surface any catalog compatibility warnings.
- Reset to pure defaults (`inherit`): `codex_bridge.py config reset`. *(If `config.json` is malformed, `config set` refuses to silently overwrite it unless `--force` or `config reset` is explicitly requested.)*

---

## 3. Diagnostics & Update (`/parallax doctor` / `/parallax update`)

- `/parallax doctor`: run `codex_bridge.py doctor --cwd "<workspace>"` and present a concise status table (binary, version, capabilities, auth/provider, network, config, and `next_steps`).
- `/parallax update`: run `codex_bridge.py update`, then `doctor`, and report exact `old_version -> new_version` (`status`: `updated` / `already_latest` / `unchanged` / `unknown` / `manual_action_required`).

---

## 4. Ad-Hoc Per-Session / Per-Task Overrides

When the user says *"use `gpt-X` with `xhigh` effort for this session"* or *"use `medium` for this quick fix"*:
- Do **not** mutate `~/.config/parallax/config.json` unless asked to persist it.
- Pass `--model` and/or `--reasoning` on `codex_bridge.py run` / `review` for that session/task.
