#!/usr/bin/env python3
"""Parallax Codex CLI Bridge — Cross-platform, pure Python stdlib orchestrator.

Features:
- Zero external dependencies (Python 3.8+ standard library only).
- Generic cross-platform Codex CLI discovery (Windows, macOS, Linux) avoiding
  PowerShell .ps1 ExecutionPolicy traps without hardcoding personal paths.
- Non-intervening network/proxy hygiene (inherits environment strictly as-is).
- Automated CLI install/update check, capability probing, live model catalog
  discovery, structured --output-schema execution, and thread-safe resume.
- Zero repository pollution: all runtime artifacts go to --state-dir and user
  preferences live in ~/.config/parallax/config.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from queue import Empty, Full, Queue
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
SCHEMAS_DIR = SKILL_DIR / "schemas"

READ_ONLY_ROLES = {"design", "preflight", "review"}
SCHEMA_BY_ROLE = {
    "design": SCHEMAS_DIR / "design.schema.json",
    "preflight": SCHEMAS_DIR / "preflight.schema.json",
    "execute": SCHEMAS_DIR / "execute.schema.json",
    "debug": SCHEMAS_DIR / "debug.schema.json",
    "review": SCHEMAS_DIR / "review.schema.json",
}

SANDBOX_MODES = ("read-only", "workspace-write", "danger-full-access")
CODEX_CONFIG_KEYS = ("model", "model_reasoning_effort", "model_provider", "approval_policy", "sandbox_mode")


DEFAULT_CONFIG: Dict[str, Any] = {
    "schema_version": 1,
    "codex_bin": "auto",
    "model": "inherit",
    "reasoning_effort": "inherit",
    "sandbox_write": "workspace-write",
    "proxy_mode": "inherit",
    "env": {},
}

REQUIRED_CAPABILITIES = (
    "exec",
    "output_schema",
    "json_stream",
    "output_last_message",
    "sandbox",
    "model",
    "resume",
    "review",
)

SANDBOX_ERROR_PATTERNS = (
    "shellexecuteexw",
    "error 1223",
    "os error 1223",
    "codex-windows-sandbox",
    "restricted token sandbox",
    "sandbox setup failed",
    "failed to create sandbox",
)


def configure_stdio() -> None:
    """Ensure UTF-8 output on Windows consoles with legacy code pages."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _emit_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


# Config


def get_config_path() -> Path:
    env_override = os.environ.get("PARALLAX_CONFIG", "").strip()
    if env_override:
        return Path(env_override).expanduser()
    return Path.home() / ".config" / "parallax" / "config.json"


def get_codex_home() -> Path:
    env_home = os.environ.get("CODEX_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".codex"


def load_parallax_config() -> Tuple[Dict[str, Any], Path, str, Optional[str]]:
    path = get_config_path()
    defaults = dict(DEFAULT_CONFIG, env={})
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return defaults, path, "missing", None
    except (OSError, ValueError) as exc:
        return defaults, path, "invalid", str(exc)

    if not isinstance(raw, dict) or type(raw.get("schema_version")) is not int:
        return defaults, path, "invalid", "Expected an object with integer schema_version"
    if raw["schema_version"] != 1:
        return defaults, path, "unsupported_version", "Only schema_version 1 is supported"
    for key, default in DEFAULT_CONFIG.items():
        if key in raw and not isinstance(raw[key], type(default)):
            return defaults, path, "invalid", f"Invalid type for {key}"
    cfg = {**defaults, **raw}
    if cfg["sandbox_write"] not in SANDBOX_MODES:
        return defaults, path, "invalid", "Invalid sandbox_write"
    if not cfg["codex_bin"].strip():
        return defaults, path, "invalid", "Empty codex_bin"
    for key, value in cfg["env"].items():
        if not key or "=" in key or "\0" in key or not isinstance(value, str) or "\0" in value:
            return defaults, path, "invalid", "Expected valid environment names and string values"
    return cfg, path, "ok", None


def redact_config_for_output(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {**cfg, "env": {key: "<redacted>" for key in cfg.get("env", {})}}


def _config_summary(
    cfg: Dict[str, Any], path: Path, status: str, error: Optional[str],
    effective: Optional[Dict[str, Any]] = None, *, models_only: bool = False,
) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "path": str(path), "exists": status != "missing", "status": status, "error": error,
    }
    if models_only:
        summary.update(model=cfg.get("model"), reasoning_effort=cfg.get("reasoning_effort"))
    else:
        summary["config"] = redact_config_for_output(cfg)
    if effective is not None:
        summary["effective"] = effective
    return summary


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=str(path.parent), delete=False)
    try:
        with temp:
            json.dump(data, temp, indent=2, ensure_ascii=False)
            temp.write("\n")
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def save_parallax_config(cfg: Dict[str, Any]) -> Path:
    path = get_config_path()
    _write_json_atomic(path, {**DEFAULT_CONFIG, **cfg})
    return path


def build_subprocess_env(cfg: Dict[str, Any]) -> Dict[str, str]:
    """Inherit host environment cleanly; never inject hardcoded or registry proxies."""
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    extra = cfg.get("env")
    if isinstance(extra, dict):
        for k, v in extra.items():
            if isinstance(k, str) and v is not None:
                env[k] = str(v)
    return env


def read_codex_user_defaults() -> Dict[str, Any]:
    """Read non-secret top-level defaults from $CODEX_HOME/config.toml."""
    codex_home = get_codex_home()
    config_toml = codex_home / "config.toml"
    result: Dict[str, Any] = {
        "codex_home": str(codex_home),
        "config_path": str(config_toml),
        "exists": config_toml.is_file(),
        **dict.fromkeys(CODEX_CONFIG_KEYS),
    }
    if not result["exists"]:
        return result

    text = config_toml.read_text(encoding="utf-8-sig", errors="replace")
    parsed: Optional[Dict[str, Any]] = None
    try:
        import tomllib  # type: ignore[import-not-found]

        parsed = tomllib.loads(text)
    except Exception:
        parsed = None

    if isinstance(parsed, dict):
        for key in CODEX_CONFIG_KEYS:
            val = parsed.get(key)
            if isinstance(val, str):
                result[key] = val
        return result

    # Fallback for Python 3.8-3.10: scan only top-level (before first [table])
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            break
        m = re.match(r'^([A-Za-z0-9_]+)\s*=\s*["\']([^"\']+)["\']', stripped)
        if m and m.group(1) in CODEX_CONFIG_KEYS:
            result[m.group(1)] = m.group(2)
    return result


def resolve_effective_settings(
    cfg: Dict[str, Any],
    codex_defaults: Dict[str, Any],
    cli_model: Optional[str] = None,
    cli_reasoning: Optional[str] = None,
) -> Dict[str, Any]:
    """Precedence: CLI flag > Parallax config > Codex config.toml (inherit)."""
    raw_model = cli_model if cli_model is not None else cfg.get("model", "inherit")
    raw_effort = cli_reasoning if cli_reasoning is not None else cfg.get("reasoning_effort", "inherit")

    model_override = None if (not raw_model or str(raw_model).lower() == "inherit") else str(raw_model)
    effort_override = None if (not raw_effort or str(raw_effort).lower() == "inherit") else str(raw_effort)

    return {
        "model_override": model_override,
        "reasoning_override": effort_override,
        "effective_model": model_override or codex_defaults.get("model") or "(codex default)",
        "effective_reasoning_effort": effort_override or codex_defaults.get("model_reasoning_effort") or "(codex default)",
        "model_source": "cli" if cli_model else ("parallax_config" if model_override else "codex_inherit"),
        "reasoning_source": "cli" if cli_reasoning else ("parallax_config" if effort_override else "codex_inherit"),
    }


# Discovery & Capabilities


def parse_semver_rank(text: str) -> Optional[Tuple[int, int, int, int, str]]:
    match = re.search(
        r"(?<![\d.])(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?![\w.-])",
        text or "",
    )
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    return int(major), int(minor), int(patch), int(not pre), pre or ""


def parse_semver(text: str) -> Optional[Tuple[int, int, int]]:
    rank = parse_semver_rank(text)
    return rank[:3] if rank else None


def format_semver(ver: Optional[Tuple[int, int, int]]) -> Optional[str]:
    if not ver:
        return None
    return f"{ver[0]}.{ver[1]}.{ver[2]}"


def _format_rank(rank: Tuple[int, int, int, int, str]) -> str:
    version = format_semver(rank[:3])
    return f"{version}-{rank[4]}" if rank[4] else str(version)


def _iter_path_candidates(names: Sequence[str], path_value: str) -> Iterator[str]:
    """Yield executable files in PATH order, skipping empty entries and PowerShell shims."""
    windows = platform.system() == "Windows"
    if windows:
        extensions = (".exe", ".cmd", ".bat")
        filenames = []
        for name in names:
            if name.lower().endswith(extensions):
                filenames.append(name)
            elif not name.lower().endswith(".ps1"):
                filenames.extend(name + ext for ext in extensions)
        names = filenames
    for directory in path_value.split(os.pathsep):
        if not directory:
            continue
        for name in names:
            candidate = Path(directory) / name
            if candidate.is_file() and (windows or os.access(str(candidate), os.X_OK)):
                yield str(candidate if windows else candidate.absolute())


def find_executable(name: str, env: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Find the first executable, respecting an explicitly supplied PATH."""
    path_value = (env or {}).get("PATH", os.environ.get("PATH", os.defpath))
    if platform.system() != "Windows" and os.path.dirname(name):
        return shutil.which(name, path=path_value)
    found = next(_iter_path_candidates((name,), path_value), None)
    if found:
        return found
    if platform.system() == "Windows":
        found = shutil.which(name, path=path_value)
        return found if found and not found.lower().endswith(".ps1") else None

    extra = ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin"))
    return next(_iter_path_candidates((name,), os.pathsep.join(extra)), None)


def classify_install_method(bin_path: str) -> str:
    low = bin_path.replace("\\", "/").lower()
    if "windowsapps/openai.codex" in low or "/codex.app/" in low:
        return "desktop-app"
    if "/homebrew/" in low or "/cellar/" in low or "/caskroom/" in low:
        return "homebrew"
    if "/pnpm/" in low:
        return "pnpm"
    if "/.bun/" in low or "/bun/" in low:
        return "bun"
    if "/npm/" in low or "node_modules" in low:
        return "npm"
    return "standalone"


def run_capture(
    cmd: Sequence[str],
    *,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: int = 15,
    stdin_text: Optional[str] = None,
) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=cwd,
            env=env,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return 124, out, (err + f"\n[parallax] Command timed out after {timeout}s").strip()
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except Exception as exc:
        return 1, "", str(exc)


def probe_codex_candidate(bin_path: str, source: str, env: Dict[str, str]) -> Optional[Dict[str, Any]]:
    path_obj = Path(bin_path)
    if not path_obj.is_file():
        return None
    rc, out, err = run_capture([str(path_obj), "--version"], env=env, timeout=10)
    combined = (out + "\n" + err).strip()
    rank = parse_semver_rank(combined)
    if rc != 0 or rank is None:
        return None
    return {
        "path": str(path_obj),
        "source": source,
        "install_method": classify_install_method(str(path_obj)),
        "version": _format_rank(rank),
        "version_tuple": list(rank[:3]),
        "raw_version": combined.splitlines()[0] if combined else "",
    }


def _discover_windows_desktop_codex() -> List[str]:
    ps_cmd = (
        '$pkgs = Get-AppxPackage -Name "OpenAI.Codex" -ErrorAction SilentlyContinue '
        '| Sort-Object Version -Descending; '
        'foreach ($p in $pkgs) { '
        '  $exe = Join-Path $p.InstallLocation "app\\resources\\codex.exe"; '
        '  if (Test-Path $exe) { Write-Output $exe } '
        '}'
    )
    rc, out, _ = run_capture(["powershell", "-NoProfile", "-Command", ps_cmd], timeout=10)
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _binary_rank(binary: Dict[str, Any]) -> tuple:
    return parse_semver_rank(binary.get("version")) or (*binary["version_tuple"], 1, "")


def discover_codex_binaries(
    cfg: Dict[str, Any],
    env: Dict[str, str],
    explicit_bin: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Discover all usable Codex CLI binaries and select the best candidate."""
    override = explicit_bin
    if override is None:
        override = os.environ.get("PARALLAX_CODEX_BIN", "").strip() or env.get("PARALLAX_CODEX_BIN", "").strip() or None
    if override is None and cfg.get("codex_bin", "auto") != "auto":
        override = cfg["codex_bin"]

    if override is not None:
        path = Path(override).expanduser()
        resolved = None
        if path.is_file():
            resolved = str(path.absolute())
        elif override and not os.path.dirname(override):
            resolved = find_executable(override, env)
        pinned = probe_codex_candidate(resolved, "explicit", env) if resolved else None
        if not pinned:
            raise ValueError("Explicit Codex binary not found or failed --version probe. Check --codex-bin, PARALLAX_CODEX_BIN and config.")
        return pinned, [pinned]

    path_value = env.get("PATH", os.environ.get("PATH", ""))
    raw_candidates = [(path, "path") for path in _iter_path_candidates(("codex",), path_value)]
    if platform.system() == "Windows":
        raw_candidates.extend((path, "desktop-app") for path in _discover_windows_desktop_codex())
    else:
        for directory in ("/opt/homebrew/bin", "/usr/local/bin"):
            candidate = Path(directory) / "codex"
            if candidate.is_file():
                raw_candidates.append((str(candidate), "system"))
        if platform.system() == "Darwin":
            for app_path in (
                Path("/Applications/Codex.app/Contents/Resources/codex"),
                Path.home() / "Applications/Codex.app/Contents/Resources/codex",
            ):
                if app_path.is_file():
                    raw_candidates.append((str(app_path), "desktop-app"))
        else:
            for linux_path in (
                Path.home() / ".local/bin/codex",
                Path.home() / ".npm-global/bin/codex",
            ):
                if linux_path.is_file():
                    raw_candidates.append((str(linux_path), "user-local"))

    seen: set = set()
    probed: List[Dict[str, Any]] = []
    for path_str, source in raw_candidates:
        try:
            key = os.path.normcase(str(Path(path_str).resolve()))
        except Exception:
            key = os.path.normcase(path_str)
        if key in seen:
            continue
        seen.add(key)
        info = probe_codex_candidate(path_str, source, env)
        if info:
            probed.append(info)

    if not probed:
        return None, []

    def sort_key(item: Dict[str, Any]) -> tuple:
        native = platform.system() == "Windows" and item["path"].lower().endswith(".exe")
        return _binary_rank(item), native, item["source"] == "path"

    selected = max(probed, key=sort_key)
    return selected, probed


def probe_capabilities(codex_bin: str, env: Dict[str, str]) -> Dict[str, Any]:
    def help_text(*command: str) -> Tuple[bool, str]:
        rc, out, err = run_capture([codex_bin, *command, "--help"], env=env, timeout=10)
        return rc == 0, (out + "\n" + err).lower()

    top_ok, top_text = help_text()
    exec_ok, exec_text = help_text("exec")
    review_ok, _ = help_text("exec", "review")
    doctor_ok, doctor_help = help_text("doctor")
    debug_ok, debug_help = help_text("debug")
    supported = {
        "exec_review": review_ok,
        "doctor_network_only": doctor_ok and "--network-only" in doctor_help,
        "debug_models": debug_ok and bool(re.search(r"(?m)^\s*models\b", debug_help)),
        "exec": exec_ok,
        "output_schema": "--output-schema" in exec_text,
        "json_stream": "--json" in exec_text,
        "output_last_message": ("--output-last-message" in exec_text) or ("-o," in exec_text),
        "sandbox": "--sandbox" in exec_text,
        "model": ("--model" in exec_text) or ("-m," in exec_text),
        "resume": "resume" in exec_text,
        "review": review_ok,
        "worktree": "--worktree" in exec_text,
        "ephemeral": "--ephemeral" in exec_text,
        "skip_git_repo_check": "--skip-git-repo-check" in exec_text,
        "doctor": doctor_ok,
        "debug": debug_ok,
        "update": "update" in top_text,
        "login": "login" in top_text,
    }
    missing = [cap for cap in REQUIRED_CAPABILITIES if not supported.get(cap)]
    return {
        "supported": supported,
        "missing_required": missing,
        "compatible": top_ok and not missing,
    }


# Diagnostics


def check_auth(
    codex_bin: str, env: Dict[str, str], model_provider: Optional[str] = None
) -> Dict[str, Any]:
    if model_provider and model_provider.lower() != "openai":
        return {"authenticated": True, "method": "custom_provider"}
    rc, out, err = run_capture([codex_bin, "login", "status"], env=env, timeout=10)
    combined = (out + "\n" + err).strip()
    low = combined.lower()
    has_api_key_env = bool(env.get("OPENAI_API_KEY", "").strip())
    has_codex_key = bool(env.get("CODEX_API_KEY", "").strip())
    authenticated = False
    method = "none"
    if rc == 0 and "not logged in" not in low:
        authenticated = True
        if "chatgpt" in low:
            method = "chatgpt"
        elif "api key" in low or "api_key" in low:
            method = "api_key"
        elif "token" in low:
            method = "access_token"
        else:
            method = "configured"
    elif has_codex_key:
        authenticated = True
        method = "env_codex_api_key"
    elif has_api_key_env:
        authenticated = True
        method = "env_openai_api_key"

    return {
        "authenticated": authenticated,
        "method": method,
        "has_openai_api_key_env": has_api_key_env,
        "has_codex_api_key_env": has_codex_key,
        "status_message": "Authenticated" if authenticated else "Not logged in",
    }


def check_network(
    codex_bin: str, cwd: str, env: Dict[str, str], offline: bool = False,
    supports_network_only: bool = True, supports_doctor: bool = True,
) -> Dict[str, Any]:
    if offline:
        return {"checked": False, "ok": True, "summary": "Skipped (--offline)"}
    if not supports_doctor:
        return {"checked": False, "status": "unsupported", "ok": True}
    cmd = [codex_bin, "doctor"]
    if supports_network_only:
        cmd.append("--network-only")
    rc, out, _ = run_capture(cmd + ["--json"], cwd=cwd, env=env, timeout=25)
    try:
        report = json.loads(out)
    except ValueError:
        report = None

    def mapping(value: Any) -> dict:
        return value if isinstance(value, dict) else {}

    checks = mapping(mapping(report).get("checks"))
    provider = mapping(checks.get("network.provider_reachability"))
    websocket = mapping(checks.get("network.websocket_reachability"))
    net_env = mapping(checks.get("network.env"))
    if not isinstance(report, dict) or not (provider or websocket or report.get("overallStatus") == "ok"):
        # Full doctor can fail for reasons unrelated to connectivity.
        return {
            "checked": False, "status": "inconclusive", "ok": not supports_network_only or rc == 0,
            "summary": "No usable network report from codex doctor",
        }
    provider_ok = provider.get("status") == "ok" if provider else (report.get("overallStatus") == "ok")
    ws_ok = websocket.get("status") in ("ok", "warning") if websocket else True
    ok = bool(provider_ok and ws_ok)

    return {
        "checked": True,
        "ok": ok,
        "overall_status": report.get("overallStatus"),
        "provider_reachability": provider.get("summary"),
        "websocket_reachability": websocket.get("summary"),
        "proxy_env_present": mapping(net_env.get("details")).get("proxy env vars present"),
        "remediation": provider.get("remediation") or websocket.get("remediation"),
    }


def detect_git_repo(cwd: Path) -> str:
    env = dict(os.environ, LC_ALL="C")
    rc, out, err = run_capture(
        ["git", "rev-parse", "--is-inside-work-tree"], cwd=str(cwd), env=env, timeout=5
    )
    if rc == 0 and out.strip().lower() == "true":
        return "git_repo"
    if (rc == 0 and out.strip().lower() == "false") or (rc == 128 and "not a git repository" in err.lower()):
        return "not_git_repo"
    return "error"


def is_git_repo(cwd: Path) -> bool:
    return detect_git_repo(cwd) == "git_repo"


def _parse_models_payload(text: str) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return None
    if isinstance(data, dict) and isinstance(data.get("models"), list):
        return data
    return None


def load_models_catalog(
    codex_bin: Optional[str],
    env: Dict[str, str],
    include_hidden: bool = False,
) -> Dict[str, Any]:
    raw_data: Optional[Dict[str, Any]] = None
    source = "none"

    if codex_bin:
        rc, out, _ = run_capture([codex_bin, "debug", "models"], env=env, timeout=15)
        if rc == 0:
            raw_data = _parse_models_payload(out)
            if raw_data is not None:
                source = "codex debug models"

    if raw_data is None:
        cache_path = get_codex_home() / "models_cache.json"
        if cache_path.is_file():
            try:
                raw_data = _parse_models_payload(cache_path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError):
                pass
            if raw_data is not None:
                source = str(cache_path)

    models_out: List[Dict[str, Any]] = []
    metadata = raw_data or {}
    for item in metadata.get("models", []):
        if not isinstance(item, dict):
            continue
        slug = item.get("slug")
        if not slug:
            continue
        visibility = item.get("visibility", "list")
        if not include_hidden and visibility != "list":
            continue
        raw_efforts = item.get("supported_reasoning_levels") or []
        efforts: List[str] = []
        for eff in raw_efforts:
            if isinstance(eff, dict) and eff.get("effort"):
                efforts.append(str(eff["effort"]))
            elif isinstance(eff, str):
                efforts.append(eff)
        models_out.append(
            {
                "slug": str(slug),
                "display_name": str(item.get("display_name") or slug),
                "description": str(item.get("description") or ""),
                "visibility": str(visibility),
                "default_reasoning_level": item.get("default_reasoning_level"),
                "supported_reasoning_levels": efforts,
            }
        )

    return {
        "source": source,
        "freshness": metadata.get("freshness", metadata.get("fetched_at")),
        "fetched_at": metadata.get("fetched_at"),
        "count": len(models_out),
        "models": models_out,
    }


def check_latest_npm_version(env: Dict[str, str]) -> Optional[str]:
    npm_bin = find_executable("npm", env)
    if not npm_bin:
        return None
    rc, out, _ = run_capture([npm_bin, "view", "@openai/codex", "version"], env=env, timeout=15)
    if rc == 0:
        rank = parse_semver_rank(out.strip())
        if rank:
            return _format_rank(rank)
    return None


def _codex_next_steps(
    selected: Dict[str, Any], binaries: List[Dict[str, Any]], caps: Dict[str, Any],
    auth: Dict[str, Any], network: Dict[str, Any],
) -> List[Dict[str, str]]:
    next_steps: List[Dict[str, str]] = []
    if not caps["compatible"]:
        missing = ", ".join(caps["missing_required"])
        next_steps.append({
            "code": "UPDATE_CODEX",
            "message": f"Codex CLI ({selected.get('version')}) is missing required capabilities: {missing}. "
                       "Run `codex_bridge.py update` to upgrade to the latest release.",
        })
    if len({b.get("version") for b in binaries}) > 1:
        selected_ver = _binary_rank(selected)
        older_path_cli = any(
            b.get("source") == "path" and _binary_rank(b) < selected_ver
            for b in binaries
        )
        hint = " Run `codex_bridge.py update` to upgrade your PATH CLI." if older_path_cli else ""
        next_steps.append({
            "code": "MULTIPLE_BINARIES",
            "message": "Multiple Codex CLI versions detected; auto-selected newest "
                       f"{selected.get('version')} ({selected['path']}).{hint}",
        })
    if not auth["authenticated"]:
        next_steps.append({
            "code": "LOGIN_REQUIRED",
            "message": "Codex CLI is not authenticated. Run `codex login` (or `codex login --device-auth` "
                       "on headless hosts, or `codex login --with-api-key`).",
        })
    if network.get("status") == "inconclusive":
        next_steps.append({"code": "NETWORK_CHECK_INCONCLUSIVE", "message": network["summary"]})
    if network.get("checked") and not network.get("ok"):
        next_steps.append({
            "code": "NETWORK_UNREACHABLE",
            "message": "Codex provider endpoints could not be reached. Verify internet connectivity, "
                       "shell HTTP_PROXY/HTTPS_PROXY, or ~/.codex/.env.",
        })
    return next_steps


# State & Streaming


def _resolve_prompt(args: argparse.Namespace) -> str:
    if getattr(args, "prompt_file", None):
        return Path(args.prompt_file).read_text(encoding="utf-8-sig")
    if getattr(args, "prompt", None):
        return str(args.prompt)
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise ValueError("No prompt provided (use --prompt-file, --prompt, or stdin).")


def is_path_inside(child: Path, parent: Path) -> bool:
    child_path = os.path.normcase(str(child.resolve()))
    parent_path = os.path.normcase(str(parent.resolve()))
    try:
        return os.path.commonpath([child_path, parent_path]) == parent_path
    except ValueError:  # Different Windows drives.
        return False


def _resolve_state_dir(state_dir_arg: Optional[str]) -> Path:
    if state_dir_arg is not None:
        return Path(state_dir_arg).expanduser().resolve()
    # Use a stable private directory so a later invocation can validate a resume.
    if os.name == "nt":
        user = hashlib.sha256(os.path.normcase(str(Path.home())).encode()).hexdigest()[:16]
    else:
        user = str(os.getuid())
    path = Path(tempfile.gettempdir()) / f"parallax-{user}"
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or path.resolve().parent != path.parent.resolve():
        raise ValueError("Unsafe default state directory")
    if os.name != "nt":
        info = path.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Default state directory must be private to the current user")
    return path.resolve()


def _load_state(directory: Path) -> dict:
    try:
        data = json.loads((directory / "STATE.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise ValueError(f"Invalid STATE.json ({exc})") from exc
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("threads", {}), dict)
        or not isinstance(data.get("runs", []), list)
    ):
        raise ValueError("Invalid STATE.json. Expected an object with optional threads object and runs array")
    return data


def _prepare_run(args: argparse.Namespace, cwd: Path, label: str) -> Tuple[Path, str]:
    directory = _resolve_state_dir(args.state_dir)
    if args.state_dir is not None and is_path_inside(directory, cwd) and not args.allow_in_repo_state:
        raise ValueError("--state-dir is inside the workspace. Choose an external directory or pass --allow-in-repo-state")
    run_id = sanitize_run_id(args.run_id) if args.run_id is not None else _make_run_id(label)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        os.path.lexists(directory / f"{run_id}.meta.json")
        or os.path.lexists(directory / f"{run_id}.events.jsonl")
        or any(directory.glob(f"{run_id}.last.*"))
    ):
        raise ValueError(f"Duplicate --run-id {run_id!r}. Existing artifacts would be overwritten")
    state = _load_state(directory)
    session_id = getattr(args, "session_id", None)
    threads = state.get("threads", {})
    if session_id and session_id in threads:
        thread = threads[session_id]
        if not isinstance(thread, dict):
            raise ValueError("Invalid thread record in STATE.json")
        if thread.get("ephemeral") is True or thread.get("resumable") is False:
            raise ValueError("Cannot resume a non-resumable ephemeral thread")
        if os.path.normcase(str(thread.get("workspace"))) != os.path.normcase(str(cwd.resolve())):
            raise ValueError("Cross-workspace resume rejected. The recorded thread belongs to a different workspace")
    return directory, run_id


def _record_run(directory: Path, meta: Dict[str, Any]) -> None:
    _write_json_atomic(directory / (meta["run_id"] + ".meta.json"), meta)
    # Serialize read-modify-replace across simultaneous bridge processes.
    lock = directory / ".ledger.lock"
    deadline = time.monotonic() + 5
    while True:
        try:
            lock.touch(exist_ok=False)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise ValueError(f"Timed out waiting for ledger lock {lock}")
            time.sleep(0.025)
    try:
        state = _load_state(directory)
        state.setdefault("schema_version", 1)
        now = datetime.now(timezone.utc).isoformat()
        if meta["thread_id"]:
            state.setdefault("threads", {})[meta["thread_id"]] = {
                "workspace": os.path.normcase(meta["cwd"]),
                "role": meta["role"],
                "ephemeral": meta["ephemeral"],
                "resumable": not meta["ephemeral"],
                "last_run_id": meta["run_id"],
                "updated_at": now,
            }
        keys = ("run_id", "role", "thread_id", "exit_code", "task_status", "gates_passed")
        entry = {key: meta[key] for key in keys if key in meta}
        state.setdefault("runs", []).append(dict(entry, updated_at=now))
        _write_json_atomic(directory / "STATE.json", state)
    finally:
        lock.unlink()


def sanitize_run_id(raw_id: str) -> str:
    """Restrict run identifiers to safe single-segment filenames inside state_dir."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_id.strip())
    cleaned = cleaned.replace("..", "_").strip("._")
    if not cleaned:
        raise ValueError("--run-id must contain a usable filename character")
    return cleaned


def _make_run_id(label: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe = sanitize_run_id(label)
    return f"{ts}_{safe}_{secrets.token_hex(3)}"


def parse_codex_jsonl_stream(lines: Iterable[str]) -> Dict[str, Any]:
    """Extract thread_id, usage, final agent_message, errors, and sandbox flags."""
    thread_id: Optional[str] = None
    usage: Optional[Dict[str, Any]] = None
    last_agent_message: Optional[str] = None
    errors = deque(maxlen=30)
    diagnostics = deque(maxlen=30)
    sandbox_error_detected = False

    def _has_sandbox_err(text: str) -> bool:
        low = text.lower()
        return any(pat in low for pat in SANDBOX_ERROR_PATTERNS)

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            evt = json.loads(stripped) if stripped.startswith("{") else None
        except ValueError:
            evt = None
        if not isinstance(evt, dict):
            diagnostics.append(stripped[-2000:])
            if _has_sandbox_err(stripped):
                sandbox_error_detected = True
            continue

        evt_type = evt.get("type")
        if evt_type == "thread.started" and evt.get("thread_id"):
            thread_id = str(evt["thread_id"])
        elif evt_type == "item.completed":
            item = evt.get("item") or {}
            if isinstance(item, dict):
                item_type = item.get("type")
                if item_type == "agent_message":
                    txt = item.get("text")
                    if isinstance(txt, str):
                        last_agent_message = txt
                elif item_type == "command_execution":
                    exit_code = item.get("exit_code")
                    agg = str(item.get("aggregated_output") or "")
                    if exit_code not in (None, 0) and _has_sandbox_err(agg):
                        sandbox_error_detected = True
        elif evt_type == "turn.completed" and isinstance(evt.get("usage"), dict):
            usage = evt["usage"]
        elif evt_type in ("error", "turn.failed"):
            detail = evt.get("error")
            msg = evt.get("message") or (detail.get("message") if isinstance(detail, dict) else detail) or stripped
            errors.append(str(msg)[-2000:])
            if _has_sandbox_err(str(msg)):
                sandbox_error_detected = True

    return {
        "thread_id": thread_id,
        "usage": usage,
        "last_agent_message": last_agent_message,
        "errors": list(errors),
        "diagnostics": list(diagnostics),
        "sandbox_error_detected": sandbox_error_detected,
    }


def _execute_codex_stream(
    cmd: List[str],
    *,
    cwd: Path,
    env: Dict[str, str],
    prompt_text: Optional[str],
    events_file: Path,
    last_msg_file: Path,
    timeout: Optional[int] = None,
) -> Tuple[int, float, Dict[str, Any], str]:
    t0 = time.monotonic()
    deadline = t0 + timeout if timeout and timeout > 0 else None

    def remaining() -> Optional[float]:
        return max(0.0, deadline - time.monotonic()) if deadline is not None else None

    # Reserve the event log exclusively before starting a process for this ID.
    with events_file.open("x", encoding="utf-8"):
        pass
    last_msg_file.unlink(missing_ok=True)
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(cwd), env=env,
            stdin=subprocess.PIPE if prompt_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
    except OSError as exc:
        parsed = parse_codex_jsonl_stream(())
        parsed["errors"].append(str(exc))
        return 127, round(time.monotonic() - t0, 2), parsed, ""

    # Write stdin in a background thread to avoid pipe-buffer deadlock on large prompts.
    writer_thread: Optional[threading.Thread] = None
    if prompt_text is not None and proc.stdin is not None:
        stdin_pipe = proc.stdin

        def _feed_stdin() -> None:
            try:
                stdin_pipe.write(prompt_text)
            except OSError:
                pass
            finally:
                try:
                    stdin_pipe.close()
                except OSError:
                    pass

        writer_thread = threading.Thread(target=_feed_stdin, daemon=True)
        writer_thread.start()

    # A descendant can inherit stdout and hold the pipe open even after the
    # parent exits. Keep blocking reads off the thread enforcing the deadline.
    output = Queue(maxsize=32)
    stop = threading.Event()
    stdout_pipe = proc.stdout
    assert stdout_pipe is not None

    def enqueue(line: Optional[str]) -> None:
        while not stop.is_set():
            try:
                output.put(line, timeout=0.1)
                return
            except Full:
                continue

    def read_stdout() -> None:
        try:
            with stdout_pipe:
                for line in stdout_pipe:
                    if stop.is_set():
                        break
                    enqueue(line)
        except OSError as exc:
            enqueue(str(exc))
        finally:
            enqueue(None)

    reader = threading.Thread(target=read_stdout, daemon=True)
    reader.start()
    timed_out = False
    rc = 124
    try:
        with events_file.open("a", encoding="utf-8") as ef:
            def log_lines() -> Iterable[str]:
                nonlocal timed_out
                while True:
                    wait = remaining()
                    try:
                        if wait == 0:
                            raise Empty
                        line = output.get(timeout=wait)
                    except Empty:
                        timed_out = True
                        return
                    if line is None:
                        return
                    ef.write(line)
                    ef.flush()
                    yield line

            parsed = parse_codex_jsonl_stream(log_lines())
        if not timed_out:
            try:
                rc = proc.wait(timeout=remaining())
            except subprocess.TimeoutExpired:
                timed_out = True
    finally:
        stop.set()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join(timeout=remaining())
        if writer_thread is not None:
            writer_thread.join(timeout=remaining() if deadline is not None else 2)

    duration = round(time.monotonic() - t0, 2)
    if timed_out:
        parsed["errors"].append(f"Command timed out after {timeout}s")
    if rc != 0 and not parsed["errors"]:
        parsed["errors"] = parsed["diagnostics"] or [f"Codex exited with code {rc}"]

    last_message_text = ""
    if last_msg_file.is_file():
        last_message_text = last_msg_file.read_text(encoding="utf-8-sig", errors="replace").strip()
    elif parsed.get("last_agent_message"):
        last_message_text = str(parsed["last_agent_message"]).strip()
        last_msg_file.write_text(last_message_text + "\n", encoding="utf-8")

    return rc, duration, parsed, last_message_text


# Commands & CLI


def build_exec_command(
    *,
    codex_bin: str,
    cwd: Path,
    sandbox_mode: str,
    model_override: Optional[str],
    reasoning_override: Optional[str],
    schema_path: Optional[Path],
    last_msg_file: Path,
    session_id: Optional[str],
    ephemeral: bool,
    worktree: bool,
    add_dirs: Sequence[str],
    skip_git_check: bool,
) -> List[str]:
    cmd = [codex_bin, "exec", "-C", str(cwd), "--sandbox", sandbox_mode]
    for extra_dir in add_dirs:
        cmd.extend(["--add-dir", str(Path(extra_dir).resolve())])
    if session_id:
        cmd.append("resume")
    else:
        cmd.extend(["--color", "never"])
    cmd.extend(["--json", "-c", 'approval_policy="never"'])

    if skip_git_check:
        cmd.append("--skip-git-repo-check")
    if ephemeral:
        cmd.append("--ephemeral")
    if worktree:
        cmd.append("--worktree")
    if model_override:
        cmd.extend(["-m", model_override])
    if reasoning_override:
        cmd.extend(["-c", f'model_reasoning_effort="{reasoning_override}"'])
    if schema_path is not None:
        cmd.extend(["--output-schema", str(schema_path)])

    cmd.extend(["-o", str(last_msg_file)])
    if session_id:
        cmd.append(session_id)
    cmd.append("-")
    return cmd


def build_review_command(
    *,
    codex_bin: str,
    last_msg_file: Path,
    uncommitted: bool,
    base: Optional[str],
    commit: Optional[str],
    title: Optional[str],
    ephemeral: bool,
    model_override: Optional[str],
    reasoning_override: Optional[str],
    has_prompt: bool,
) -> List[str]:
    cmd = [
        codex_bin,
        "exec",
        "review",
        "--json",
        "-c",
        'approval_policy="never"',
        "-c",
        'sandbox_mode="read-only"',
    ]
    if uncommitted:
        cmd.append("--uncommitted")
    if base:
        cmd.extend(["--base", base])
    if commit:
        cmd.extend(["--commit", commit])
    if title:
        cmd.extend(["--title", title])
    if ephemeral:
        cmd.append("--ephemeral")
    if model_override:
        cmd.extend(["-m", model_override])
    if reasoning_override:
        cmd.extend(["-c", f'model_reasoning_effort="{reasoning_override}"'])
    cmd.extend(["-o", str(last_msg_file)])
    if has_prompt:
        cmd.append("-")
    return cmd


def validate_json_schema(data: Any, schema: Dict[str, Any]) -> List[str]:
    """Validate the JSON Schema subset used by the bundled role schemas."""
    errors: List[str] = []
    types = {
        "object": (dict,), "array": (list,), "string": (str,), "boolean": (bool,),
        "integer": (int,), "number": (int, float), "null": (type(None),),
    }

    def visit(value: Any, rule: dict, path: str) -> None:
        expected = rule.get("type")
        if expected is not None:
            names = expected if isinstance(expected, list) else [expected]
            if not any(type(value) in types.get(name, ()) for name in names):
                errors.append(f"{path}: expected {expected}, got {type(value).__name__}")
                return
        if "enum" in rule and not any(
            value == option and isinstance(value, bool) == isinstance(option, bool)
            for option in rule["enum"]
        ):
            errors.append(f"{path}: value outside enum {rule['enum']}")
        if isinstance(value, dict):
            props = rule.get("properties", {})
            for key in rule.get("required", []):
                if key not in value:
                    errors.append(f"{path}.{key}: missing required property")
            for key, child in value.items():
                if key in props:
                    visit(child, props[key], f"{path}.{key}")
                elif rule.get("additionalProperties") is False:
                    errors.append(f"{path}.{key}: additional property not allowed")
        elif isinstance(value, list) and "items" in rule:
            for index, child in enumerate(value):
                visit(child, rule["items"], f"{path}[{index}]")

    visit(data, schema, "$")
    return errors


def check_role_semantics(role: str, data: Any) -> List[str]:
    warnings: List[str] = []
    if not isinstance(data, dict):
        return warnings
    status = data.get("status")
    if role == "execute":
        if status == "completed" and data.get("verification_passed") is False:
            warnings.append("Execution reported completed with verification_passed=false")
        if status == "blocked" and not data.get("blocking_reason"):
            warnings.append("Blocked execution is missing blocking_reason")
    if role == "debug" and status == "fixed":
        if data.get("reproduced") is False:
            warnings.append("Fix reported with reproduced=false")
        for field in ("confirmed_root_cause", "regression_test"):
            if not data.get(field):
                warnings.append(f"Fix is missing {field}")
        if data.get("verification_passed") is False:
            warnings.append("Fix reported with verification_passed=false")
    if role == "preflight" and data.get("verdict") == "blocked":
        warnings.append("Preflight verdict is blocked")
    if role == "design":
        phase = data.get("phase")
        verdict = data.get("verdict")
        proposals = data.get("proposals")
        objections = data.get("objections")
        if phase == "independent_ideation":
            if verdict != "independent_proposal":
                warnings.append("Design independent_ideation should use verdict='independent_proposal'")
            if not proposals:
                warnings.append("Design independent_ideation returned no proposals")
        elif phase in ("cross_examination", "convergence") and verdict == "independent_proposal":
            warnings.append(f"Design {phase} cannot use verdict='independent_proposal'")
        if verdict == "high_risk" and not objections:
            warnings.append("Design verdict is high_risk with no objections")
        if verdict == "needs_revision" and not objections and not proposals:
            warnings.append("Design verdict is needs_revision with neither objections nor proposals")
    return warnings


SMOKE_EXPECTED = {"status": "ok", "echo": "parallax_ready"}


def _verify_output(role: str, message: str, schema: Optional[dict], rc: int) -> dict:
    errors: List[str] = []
    try:
        output = json.loads(message)
    except ValueError as exc:
        output = None
        if schema is not None:
            errors.append(f"Invalid JSON output ({exc})")
    else:
        if schema is not None:
            errors = validate_json_schema(output, schema)
    warnings = check_role_semantics(role, output)
    if role == "smoke" and output != SMOKE_EXPECTED:
        warnings.append("Smoke response did not match the expected status and echo")
    return {
        "structured_output": output,
        "raw_last_message": message if output is None else None,
        "process_ok": rc == 0,
        "output_valid": not errors,
        "schema_errors": errors,
        "task_status": (output.get("status") or output.get("verdict")) if isinstance(output, dict) else None,
        "semantic_warnings": warnings,
        "gates_passed": rc == 0 and not errors and not warnings,
    }


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg, cfg_path, status, error = load_parallax_config()
    env = build_subprocess_env(cfg)
    cwd_path = Path(args.cwd).resolve()
    codex_defaults = read_codex_user_defaults()
    selected, binaries = discover_codex_binaries(cfg, env, explicit_bin=args.codex_bin)
    git_status = detect_git_repo(cwd_path) if cwd_path.exists() else "error"

    if selected:
        caps = probe_capabilities(selected["path"], env)
        auth = check_auth(selected["path"], env, codex_defaults.get("model_provider"))
        if auth["method"] == "custom_provider":
            network = {"checked": False, "ok": True, "status": "custom_provider"}
        else:
            network = check_network(
                selected["path"], str(cwd_path), env, offline=args.offline,
                supports_network_only=caps["supported"].get("doctor_network_only", False),
                supports_doctor=caps["supported"].get("doctor", False),
            )
        effective = resolve_effective_settings(cfg, codex_defaults)
        next_steps = _codex_next_steps(selected, binaries, caps, auth, network)
    else:
        caps = {"compatible": False, "missing_required": list(REQUIRED_CAPABILITIES)}
        auth = {"authenticated": False, "method": "none"}
        network = {"checked": False, "ok": False}
        effective = None
        next_steps = [{
            "code": "INSTALL_CODEX",
            "message": "OpenAI Codex CLI was not found. Run `codex_bridge.py update` to install automatically, "
                       "or install via `npm install -g @openai/codex@latest` (or `brew install --cask codex` on macOS).",
        }]

    if error:
        next_steps.append({"code": "INVALID_CONFIG", "message": error})
    if status == "missing":
        next_steps.append({
            "code": "INIT_CONFIG",
            "message": "No Parallax user config found yet; inheriting Codex CLI defaults. "
                       "Run `/parallax init` or `/parallax config` to customize.",
        })

    ready = bool(caps["compatible"] and auth["authenticated"] and (args.offline or network.get("ok")))
    _emit_json({
        "ready": ready,
        "platform": platform.system(),
        "python_version": platform.python_version(),
        "cwd": str(cwd_path),
        "git_status": git_status,
        "is_git_repo": git_status == "git_repo",
        "binaries": binaries,
        "selected_binary": selected,
        "capabilities": caps,
        "auth": auth,
        "network": network,
        "codex_defaults": codex_defaults,
        "parallax_config": _config_summary(cfg, cfg_path, status, error, effective),
        "next_steps": next_steps,
    })
    return 0 if ready else 1


def cmd_models(args: argparse.Namespace) -> int:
    cfg, cfg_path, status, error = load_parallax_config()
    env = build_subprocess_env(cfg)
    selected, _ = discover_codex_binaries(cfg, env, explicit_bin=args.codex_bin)
    codex_defaults = read_codex_user_defaults()
    catalog = load_models_catalog(selected["path"] if selected else None, env, include_hidden=args.all)
    effective = resolve_effective_settings(cfg, codex_defaults)

    _emit_json({
        "codex_binary": selected["path"] if selected else None,
        "codex_version": selected["version"] if selected else None,
        "codex_defaults": {
            "model": codex_defaults.get("model"),
            "reasoning_effort": codex_defaults.get("model_reasoning_effort"),
        },
        "parallax_config": _config_summary(cfg, cfg_path, status, error, effective, models_only=True),
        "catalog": catalog,
    })
    return 0


def _validate_model_preferences(
    cfg: Dict[str, Any], codex_defaults: Dict[str, Any], env: Dict[str, str],
) -> List[str]:
    """Check explicit binary pins even when both model preferences are inherited."""
    selected, _ = discover_codex_binaries(cfg, env)
    model, effort = cfg["model"], cfg["reasoning_effort"]
    if not selected or (model == "inherit" and effort == "inherit"):
        return []

    catalog = load_models_catalog(selected["path"], env, include_hidden=True)
    by_slug = {item["slug"]: item for item in catalog.get("models") or []}
    if by_slug and model != "inherit" and model not in by_slug:
        return [f"Model '{model}' was not found in the local Codex catalog; keeping as custom override."]

    target = codex_defaults.get("model") if model == "inherit" else model
    supported = by_slug.get(target, {}).get("supported_reasoning_levels")
    if effort != "inherit" and supported and effort not in supported:
        return [
            f"Reasoning effort '{effort}' is not listed for '{target}' "
            f"(supported: {', '.join(supported)})."
        ]
    return []


def cmd_config(args: argparse.Namespace) -> int:
    cfg, cfg_path, status, error = load_parallax_config()
    codex_defaults = read_codex_user_defaults()

    if args.config_action == "show":
        effective = resolve_effective_settings(cfg, codex_defaults)
        summary = _config_summary(cfg, cfg_path, status, error, effective)
        _emit_json({**summary, "codex_defaults": codex_defaults})
        return 0

    if args.config_action == "reset":
        saved = save_parallax_config(dict(DEFAULT_CONFIG))
        _emit_json({"status": "reset", "path": str(saved), "config": redact_config_for_output(DEFAULT_CONFIG)})
        return 0

    if args.config_action != "set":
        return 2
    if status in ("invalid", "unsupported_version") and not args.force:
        raise ValueError(f"Refusing to overwrite {status} config ({error}). Use --force to replace it.")

    for key, value in (
        ("model", args.model), ("reasoning_effort", args.reasoning), ("codex_bin", args.codex_bin),
    ):
        if value is not None:
            cfg[key] = value.strip() or DEFAULT_CONFIG[key]
    if args.sandbox_write is not None:
        cfg["sandbox_write"] = args.sandbox_write

    warnings = _validate_model_preferences(cfg, codex_defaults, build_subprocess_env(cfg))
    saved = save_parallax_config(cfg)
    _emit_json({
        "status": "saved",
        "path": str(saved),
        "config": redact_config_for_output(cfg),
        "effective": resolve_effective_settings(cfg, codex_defaults),
        "warnings": warnings,
    })
    return 0


def _select_update_command(
    before_selected: Optional[Dict[str, Any]], before_bins: List[Dict[str, Any]],
    latest_npm_ver: Optional[Tuple[int, int, int, int, str]],
) -> Optional[List[str]]:
    npm_args = ["install", "-g", "@openai/codex@latest"]
    if not before_selected:
        if platform.system() == "Darwin":
            brew = find_executable("brew")
            if brew:
                return [brew, "install", "--cask", "codex"]
        add_args = ["add", "-g", "@openai/codex@latest"]
        for manager, args in (("npm", npm_args), ("pnpm", add_args), ("bun", add_args)):
            exe = find_executable(manager)
            if exe:
                return [exe, *args]
        return None

    if not latest_npm_ver:
        return None
    upgrade_selected = latest_npm_ver > _binary_rank(before_selected)
    npm_bin = next((b for b in before_bins if b.get("install_method") == "npm"), None)
    brew_bin = next((b for b in before_bins if b.get("install_method") == "homebrew"), None)
    if brew_bin and upgrade_selected:
        brew = find_executable("brew")
        return [brew, "upgrade", "--cask", "codex"] if brew else [brew_bin["path"], "update"]
    # An older npm CLI can coexist with a current desktop installation.
    if npm_bin and (upgrade_selected or latest_npm_ver > _binary_rank(npm_bin)):
        npm = find_executable("npm")
        return [npm, *npm_args] if npm else [npm_bin["path"], "update"]
    return [before_selected["path"], "update"] if upgrade_selected else None


def cmd_update(args: argparse.Namespace) -> int:
    """Install Codex CLI if missing, or upgrade it to the latest version."""
    cfg, _, _, _ = load_parallax_config()
    env = os.environ.copy()
    before_selected, before_bins = discover_codex_binaries(cfg, env, explicit_bin=args.codex_bin)
    latest_npm = check_latest_npm_version(env)
    latest_npm_ver = parse_semver_rank(latest_npm or "")
    cmd = _select_update_command(before_selected, before_bins, latest_npm_ver)

    actions: List[Dict[str, Any]] = []
    manual_command = None
    after_selected, after_bins = before_selected, before_bins
    if not cmd and not before_selected:
        status = "manual_action_required"
        manual_command = (
            "brew install --cask codex  # or: npm install -g @openai/codex@latest"
            if platform.system() == "Darwin"
            else "npm install -g @openai/codex@latest"
        )
    elif not cmd:
        status = "already_latest" if latest_npm_ver else "unknown"
    elif args.check_only or args.dry_run:
        status = "update_available" if before_selected else "install_available"
        actions.append({"command": cmd, "executed": False})
    else:
        rc, out, err = run_capture(cmd, env=env, timeout=180)
        actions.append({
            "command": cmd, "executed": True, "exit_code": rc,
            "output": (out + "\n" + err).strip()[-800:],
        })
        after_selected, after_bins = discover_codex_binaries(cfg, env, explicit_bin=args.codex_bin)
        if rc != 0:
            status = "manual_action_required"
            manual_command = " ".join(cmd)
        elif after_selected and not before_selected:
            status = "installed"
        elif after_selected and _binary_rank(after_selected) > _binary_rank(before_selected):
            status = "updated"
        else:
            status = "unchanged"

    _emit_json({
        "status": status,
        "old_version": before_selected.get("version") if before_selected else None,
        "new_version": after_selected.get("version") if after_selected else None,
        "latest_npm_version": latest_npm,
        "selected_binary": after_selected,
        "binaries": after_bins,
        "actions": actions,
        "manual_command": manual_command,
    })
    success = ("installed", "updated", "unchanged", "already_latest", "install_available", "update_available")
    return 0 if status in success else 1


def cmd_state(args: argparse.Namespace) -> int:
    directory = Path(args.state_dir).expanduser().resolve()
    if not (directory / "STATE.json").is_file():
        raise ValueError(f"No STATE.json in {directory}")
    _emit_json(_load_state(directory))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    if args.session_id is not None and not args.session_id.strip():
        raise ValueError("--session-id must be non-empty")
    if args.ephemeral and args.session_id is not None:
        raise ValueError("--ephemeral cannot be combined with --session-id")
    if args.worktree and (args.ephemeral or args.session_id is not None):
        raise ValueError("--worktree cannot be combined with --ephemeral or --session-id")
    return _run_turn(args, native_review=False)


def cmd_review(args: argparse.Namespace) -> int:
    if args.title is not None and not args.commit:
        raise ValueError("--title requires --commit")
    if args.uncommitted or args.base is not None or args.commit is not None:
        if args.prompt is not None or args.prompt_file is not None:
            raise ValueError("Native review targets cannot be combined with --prompt or --prompt-file. "
                             "Use run --role review for custom-prompt audits")
    return _run_turn(args, native_review=True)


def cmd_smoke(args: argparse.Namespace) -> int:
    """Verify the exact read-only, ephemeral response through the normal run path."""
    return cmd_run(argparse.Namespace(
        **vars(args), role="smoke", prompt_file=None,
        prompt="Return exactly this JSON without running commands: " + json.dumps(SMOKE_EXPECTED),
        session_id=None, ephemeral=True, sandbox="read-only", output_schema=None,
        no_schema=False, worktree=False, add_dir=[],
    ))


def _run_turn(args: argparse.Namespace, *, native_review: bool) -> int:
    role = "review" if native_review else args.role
    cwd = Path(args.cwd).resolve()
    directory, run_id = _prepare_run(args, cwd, role)
    git_status = detect_git_repo(cwd)
    if native_review and git_status != "git_repo":
        raise ValueError("Native review requires a valid Git repository")
    if git_status == "error":
        raise ValueError("Git repository detection failed. Check Git availability and workspace permissions")

    cfg, _, _, _ = load_parallax_config()
    env = build_subprocess_env(cfg)
    selected, _ = discover_codex_binaries(cfg, env, explicit_bin=args.codex_bin)
    if not selected:
        print(json.dumps({"error": "Codex CLI not found. Run codex_bridge.py doctor."}))
        return 127
    effective = resolve_effective_settings(cfg, read_codex_user_defaults(), args.model, args.reasoning)
    events_file = directory / f"{run_id}.events.jsonl"
    last_file = directory / (run_id + (".last.md" if native_review else ".last.json"))
    common = dict(
        codex_bin=selected["path"], last_msg_file=last_file, ephemeral=args.ephemeral,
        model_override=effective["model_override"], reasoning_override=effective["reasoning_override"],
    )
    sandbox = "read-only"
    session_id = None
    schema_path = None
    schema = None
    if native_review:
        prompt = _resolve_prompt(args) if args.prompt_file or args.prompt else None
        cmd = build_review_command(
            **common, uncommitted=args.uncommitted, base=args.base, commit=args.commit,
            title=args.title, has_prompt=prompt is not None,
        )
    else:
        session_id = args.session_id
        prompt = _resolve_prompt(args)
        if role not in READ_ONLY_ROLES:
            sandbox = args.sandbox or cfg["sandbox_write"]
        if role == "smoke":
            schema_path = directory / f"{run_id}.smoke.schema.json"
            schema = {
                "type": "object",
                "properties": {key: {"type": "string", "enum": [value]} for key, value in SMOKE_EXPECTED.items()},
                "required": list(SMOKE_EXPECTED),
                "additionalProperties": False,
            }
            _write_json_atomic(schema_path, schema)
        elif not args.no_schema:
            schema_path = Path(args.output_schema).resolve() if args.output_schema else SCHEMA_BY_ROLE.get(role)
            if schema_path:
                schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))
                if not isinstance(schema, dict):
                    raise ValueError("Expected an object in --output-schema")
        cmd = build_exec_command(
            **common, cwd=cwd, sandbox_mode=sandbox, schema_path=schema_path,
            session_id=session_id, worktree=args.worktree, add_dirs=args.add_dir,
            skip_git_check=git_status == "not_git_repo",
        )

    rc, duration, parsed, message = _execute_codex_stream(
        cmd, cwd=cwd, env=env, prompt_text=prompt, events_file=events_file,
        last_msg_file=last_file, timeout=args.timeout,
    )
    meta = {
        "run_id": run_id,
        "role": role,
        "codex_bin": selected["path"],
        "codex_version": selected.get("version"),
        "cwd": str(cwd),
        "sandbox": sandbox,
        "ephemeral": args.ephemeral,
        "thread_id": parsed.get("thread_id") or session_id,
        "effective_model": effective["effective_model"],
        "effective_reasoning_effort": effective["effective_reasoning_effort"],
        "exit_code": rc,
        "duration_sec": duration,
        "usage": parsed.get("usage"),
        "errors": parsed.get("errors"),
        "sandbox_error_detected": parsed.get("sandbox_error_detected", False),
        "events_file": str(events_file),
        "last_message_file": str(last_file),
    }
    if native_review:
        meta["review_markdown"] = message
    else:
        meta["resumed_from"] = session_id
        meta["schema_path"] = str(schema_path) if schema_path else None
        meta.update(_verify_output(role, message, schema, rc))
    _record_run(directory, meta)
    _emit_json(meta)
    if role == "smoke" and not meta["gates_passed"]:
        return rc or 1
    return rc


class BridgeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, json.dumps({"error": message}) + "\n")


def _add_common_turn_args(
    subparser: argparse.ArgumentParser, *, include_prompt: bool = False, include_ephemeral: bool = False,
) -> None:
    subparser.add_argument("--cwd", default=".", help="Target workspace directory")
    subparser.add_argument("--state-dir", help="Scratch directory for logs/outputs (outside the workspace by default)")
    subparser.add_argument("--allow-in-repo-state", action="store_true", help="Allow state inside the workspace")
    subparser.add_argument("--run-id", help="Optional run identifier")
    if include_prompt:
        subparser.add_argument("--prompt-file", help="UTF-8 file containing the task prompt")
        subparser.add_argument("--prompt", help="Inline task prompt string")
    if include_ephemeral:
        subparser.add_argument("--ephemeral", action="store_true", help="Do not persist Codex session files")
    subparser.add_argument("--model", help="Per-run model override (or 'inherit')")
    subparser.add_argument("--reasoning", help="Per-run reasoning effort override (or 'inherit')")
    subparser.add_argument("--timeout", type=int, help="Optional timeout in seconds")
    subparser.add_argument("--codex-bin", help="Explicit Codex binary path override")


def build_parser() -> argparse.ArgumentParser:
    parser = BridgeParser(
        prog="codex_bridge.py",
        description="Parallax cross-platform Codex CLI bridge (stdlib-only).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Diagnose Codex CLI installation, capabilities, auth, network, and Parallax config.")
    p_doc.add_argument("--cwd", default=".", help="Workspace directory (default: .)")
    p_doc.add_argument("--offline", action="store_true", help="Skip live network reachability probe")
    p_doc.add_argument("--codex-bin", help="Explicit Codex binary path override")
    p_doc.set_defaults(func=cmd_doctor)

    p_mod = sub.add_parser("models", help="List live available Codex models and supported reasoning efforts.")
    p_mod.add_argument("--all", action="store_true", help="Include hidden models")
    p_mod.add_argument("--codex-bin", help="Explicit Codex binary path override")
    p_mod.set_defaults(func=cmd_models)

    p_upd = sub.add_parser("update", aliases=["install-or-update"], help="Install Codex CLI if missing, or upgrade to latest.")
    p_upd.add_argument("--check-only", action="store_true", help="Check status without installing/updating")
    p_upd.add_argument("--dry-run", action="store_true", help="Preview install/update command without running it")
    p_upd.add_argument("--codex-bin", help="Explicit Codex binary path override")
    p_upd.set_defaults(func=cmd_update)

    p_cfg = sub.add_parser("config", help="Show, set, or reset Parallax user configuration (~/.config/parallax/config.json).")
    cfg_sub = p_cfg.add_subparsers(dest="config_action", required=True)
    cfg_sub.add_parser("show", help="Show current and effective configuration")
    cfg_sub.add_parser("reset", help="Reset configuration to defaults (inherit)")
    p_cfg_set = cfg_sub.add_parser("set", help="Update configuration fields")
    p_cfg_set.add_argument("--force", action="store_true", help="Replace an invalid or unsupported config")
    p_cfg_set.add_argument("--model", help="Default Codex model slug or 'inherit'")
    p_cfg_set.add_argument("--reasoning", help="Default reasoning effort or 'inherit'")
    p_cfg_set.add_argument("--codex-bin", help="Explicit Codex binary path or 'auto'")
    p_cfg_set.add_argument(
        "--sandbox-write",
        choices=SANDBOX_MODES,
        help="Default sandbox for write roles (read-only roles always enforce read-only)",
    )
    p_cfg.set_defaults(func=cmd_config)

    p_state = sub.add_parser("state", help="Inspect the Parallax run ledger.")
    state_sub = p_state.add_subparsers(dest="state_action", required=True)
    show_state = state_sub.add_parser("show")
    show_state.add_argument("--state-dir", required=True)
    show_state.set_defaults(func=cmd_state)

    p_run = sub.add_parser("run", help="Run a structured non-interactive Codex CLI turn.")
    p_run.add_argument("--role", choices=["design", "preflight", "execute", "debug", "review", "custom"], default="execute")
    _add_common_turn_args(p_run, include_prompt=True, include_ephemeral=True)
    p_run.add_argument("--session-id", help="Exact thread_id to resume via `codex exec resume`")
    p_run.add_argument("--sandbox", choices=SANDBOX_MODES)
    p_run.add_argument("--output-schema", help="Custom JSON Schema path")
    p_run.add_argument("--no-schema", action="store_true", help="Disable --output-schema enforcement")
    p_run.add_argument("--worktree", action="store_true", help="Run inside an isolated Git worktree")
    p_run.add_argument("--add-dir", action="append", default=[], help="Additional writable directory")
    p_run.set_defaults(func=cmd_run)

    p_rev = sub.add_parser("review", help="Run native `codex exec review` against git changes.")
    _add_common_turn_args(p_rev, include_prompt=True, include_ephemeral=True)
    target = p_rev.add_mutually_exclusive_group()
    target.add_argument("--uncommitted", action="store_true", help="Review staged, unstaged, and untracked changes")
    target.add_argument("--base", help="Review changes against base branch")
    target.add_argument("--commit", help="Review changes introduced by a commit SHA")
    p_rev.add_argument("--title", help="Optional commit/review title")
    p_rev.set_defaults(func=cmd_review)

    p_smk = sub.add_parser("smoke", help="Run a fast read-only schema smoke test.")
    _add_common_turn_args(p_smk)
    p_smk.set_defaults(func=cmd_smoke)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
