"""Unit tests for Parallax Codex CLI bridge, schemas, and plugin manifest."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "parallax" / "scripts"
SCHEMAS_DIR = REPO_ROOT / "skills" / "parallax" / "schemas"
sys.path.insert(0, str(SCRIPTS_DIR))

import codex_bridge  # noqa: E402


ALLOWED_PLUGIN_JSON_KEYS = {
    "name",
    "displayName",
    "version",
    "description",
    "logo",
    "suggestedPrompts",
    "author",
    "homepage",
    "repository",
    "disabled",
}


def assert_strict_openai_schema(testcase: unittest.TestCase, node: dict, path: str = "$") -> None:
    if not isinstance(node, dict):
        return
    node_type = node.get("type")
    if node_type == "object":
        testcase.assertIs(
            node.get("additionalProperties"),
            False,
            f"{path} must set additionalProperties=false",
        )
        props = node.get("properties") or {}
        req = set(node.get("required") or [])
        testcase.assertEqual(
            set(props.keys()),
            req,
            f"{path} must require every declared property for strict structured outputs",
        )
        for key, child in props.items():
            assert_strict_openai_schema(testcase, child, f"{path}.{key}")
    elif node_type == "array" and isinstance(node.get("items"), dict):
        assert_strict_openai_schema(testcase, node["items"], f"{path}[]")


class TestPluginManifestAndSchemas(unittest.TestCase):
    def test_plugin_json_valid_and_strict_fields(self) -> None:
        manifest_path = REPO_ROOT / "plugin.json"
        raw = manifest_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "plugin.json must not have UTF-8 BOM")
        data = json.loads(raw.decode("utf-8"))
        unknown = set(data.keys()) - ALLOWED_PLUGIN_JSON_KEYS
        self.assertEqual(unknown, set(), f"Unsupported top-level fields in plugin.json: {unknown}")
        self.assertEqual(data["name"], "parallax")
        self.assertNotIn("version", data)
        self.assertIsInstance(data["repository"], str)
        self.assertEqual(data["repository"], "https://github.com/ljn24/Parallax")
        self.assertTrue((REPO_ROOT / data["logo"]).is_file(), "plugin logo file must exist")
        self.assertLessEqual(len(data.get("suggestedPrompts") or []), 3)

    def test_all_schemas_strict_and_bom_free(self) -> None:
        expected = {"design", "preflight", "execute", "debug", "review"}
        found = {p.name.split(".")[0] for p in SCHEMAS_DIR.glob("*.schema.json")}
        self.assertEqual(found, expected)
        for schema_file in sorted(SCHEMAS_DIR.glob("*.schema.json")):
            raw = schema_file.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{schema_file.name} has UTF-8 BOM")
            schema = json.loads(raw.decode("utf-8"))
            assert_strict_openai_schema(self, schema, schema_file.name)


class TestCodexBridgeLogic(unittest.TestCase):
    def test_parse_semver(self) -> None:
        self.assertEqual(codex_bridge.parse_semver("codex-cli 0.177.1"), (0, 177, 1))
        self.assertEqual(codex_bridge.parse_semver("OpenAI Codex v1.2.3-beta"), (1, 2, 3))
        self.assertIsNone(codex_bridge.parse_semver("unknown"))

    def test_classify_install_method(self) -> None:
        self.assertEqual(
            codex_bridge.classify_install_method(
                r"C:\Program Files\WindowsApps\OpenAI.Codex_1.0.0_x64\app\resources\codex.exe"
            ),
            "desktop-app",
        )
        self.assertEqual(
            codex_bridge.classify_install_method("/Applications/Codex.app/Contents/Resources/codex"),
            "desktop-app",
        )
        self.assertEqual(
            codex_bridge.classify_install_method(r"C:\tools\npm\codex.cmd"),
            "npm",
        )
        self.assertEqual(
            codex_bridge.classify_install_method("/opt/homebrew/bin/codex"),
            "homebrew",
        )

    def test_resolve_effective_settings_precedence(self) -> None:
        codex_defaults = {"model": "gpt-default", "model_reasoning_effort": "medium"}
        cfg_inherit = {"model": "inherit", "reasoning_effort": "inherit"}
        eff = codex_bridge.resolve_effective_settings(cfg_inherit, codex_defaults)
        self.assertIsNone(eff["model_override"])
        self.assertIsNone(eff["reasoning_override"])
        self.assertEqual(eff["effective_model"], "gpt-default")
        self.assertEqual(eff["effective_reasoning_effort"], "medium")

        cfg_custom = {"model": "gpt-custom", "reasoning_effort": "high"}
        eff2 = codex_bridge.resolve_effective_settings(cfg_custom, codex_defaults)
        self.assertEqual(eff2["model_override"], "gpt-custom")
        self.assertEqual(eff2["reasoning_override"], "high")
        self.assertEqual(eff2["model_source"], "parallax_config")

        eff3 = codex_bridge.resolve_effective_settings(
            cfg_custom, codex_defaults, cli_model="gpt-override", cli_reasoning="xhigh"
        )
        self.assertEqual(eff3["model_override"], "gpt-override")
        self.assertEqual(eff3["reasoning_override"], "xhigh")
        self.assertEqual(eff3["model_source"], "cli")

    def test_build_exec_command_new_vs_resume(self) -> None:
        new_cmd = codex_bridge.build_exec_command(
            codex_bin="/usr/bin/codex",
            cwd=Path("/tmp/work"),
            sandbox_mode="read-only",
            model_override="gpt-test",
            reasoning_override="high",
            schema_path=Path("/tmp/schema.json"),
            last_msg_file=Path("/tmp/out.json"),
            session_id=None,
            ephemeral=True,
            worktree=False,
            add_dirs=[],
            skip_git_check=True,
        )
        self.assertIn("--sandbox", new_cmd)
        self.assertIn("-C", new_cmd)
        self.assertIn("--skip-git-repo-check", new_cmd)
        self.assertIn("--ephemeral", new_cmd)
        self.assertIn("--output-schema", new_cmd)
        self.assertEqual(new_cmd[-1], "-")

        resume_cmd = codex_bridge.build_exec_command(
            codex_bin="/usr/bin/codex",
            cwd=Path("/tmp/work"),
            sandbox_mode="workspace-write",
            model_override="demo",
            reasoning_override="medium",
            schema_path=Path("/tmp/schema.json"),
            last_msg_file=Path("/tmp/out.json"),
            session_id="01a2706f-ea23-7dd2-a65f-3bb334bf44e3",
            ephemeral=False,
            worktree=False,
            add_dirs=["extra"],
            skip_git_check=False,
        )
        self.assertEqual(resume_cmd[:9], [
            "/usr/bin/codex", "exec", "-C", str(Path("/tmp/work")), "--sandbox", "workspace-write",
            "--add-dir", str(Path("extra").resolve()), "resume",
        ])
        self.assertEqual(resume_cmd[9:-2], [
            "--json", "-c", 'approval_policy="never"', "-m", "demo", "-c",
            'model_reasoning_effort="medium"', "--output-schema", str(Path("/tmp/schema.json")),
            "-o", str(Path("/tmp/out.json")),
        ])
        self.assertEqual(resume_cmd[-2:], ["01a2706f-ea23-7dd2-a65f-3bb334bf44e3", "-"])

    def test_parse_codex_jsonl_stream(self) -> None:
        lines = [
            '{"type":"thread.started","thread_id":"tid-123"}',
            'WARNING: ShellExecuteExW failed with error 1223',
            '{"type":"item.completed","item":{"id":"i0","type":"agent_message","text":"{\\"status\\":\\"ok\\"}"}}',
            '{"type":"turn.completed","usage":{"input_tokens":100,"output_tokens":10}}',
        ]
        parsed = codex_bridge.parse_codex_jsonl_stream(lines)
        self.assertEqual(parsed["thread_id"], "tid-123")
        self.assertEqual(parsed["last_agent_message"], '{"status":"ok"}')
        self.assertEqual(parsed["usage"]["output_tokens"], 10)
        self.assertTrue(parsed["sandbox_error_detected"])

    def test_env_does_not_inject_hardcoded_proxies(self) -> None:
        env = codex_bridge.build_subprocess_env(dict(codex_bridge.DEFAULT_CONFIG))
        self.assertEqual(env.get("HTTP_PROXY"), os.environ.get("HTTP_PROXY"))
        self.assertEqual(env.get("HTTPS_PROXY"), os.environ.get("HTTPS_PROXY"))

    def test_build_review_command_enforces_read_only(self) -> None:
        cmd = codex_bridge.build_review_command(
            codex_bin="/usr/bin/codex",
            last_msg_file=Path("/tmp/review.md"),
            uncommitted=True,
            base=None,
            commit=None,
            title=None,
            ephemeral=True,
            model_override="gpt-test",
            reasoning_override="high",
            has_prompt=False,
        )
        self.assertIn('sandbox_mode="read-only"', cmd)
        self.assertIn('approval_policy="never"', cmd)
        self.assertIn("--uncommitted", cmd)
        self.assertNotIn("--output-schema", cmd)
        self.assertNotIn("--skip-git-repo-check", cmd)

    def test_run_id_uniqueness_and_sanitization(self) -> None:
        ids = {codex_bridge._make_run_id("review") for _ in range(10)}
        self.assertEqual(len(ids), 10)
        safe = codex_bridge.sanitize_run_id("../../evil/run name")
        self.assertNotIn("..", safe)
        self.assertNotIn("/", safe)
        self.assertNotIn("\\", safe)

    def test_sandbox_error_no_false_positive_on_successful_read(self) -> None:
        lines = [
            '{"type":"thread.started","thread_id":"tid-ok"}',
            '{"type":"item.completed","item":{"id":"c1","type":"command_execution","exit_code":0,"aggregated_output":"SANDBOX_ERROR_PATTERNS = (\\"shellexecuteexw\\", \\"error 1223\\")"}}',
            '{"type":"item.completed","item":{"id":"m1","type":"agent_message","text":"{\\"status\\":\\"ok\\"}"}}',
        ]
        parsed = codex_bridge.parse_codex_jsonl_stream(lines)
        self.assertFalse(parsed["sandbox_error_detected"])

class BridgeTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cwd = self.root / "workspace"
        self.cwd.mkdir()
        self.state = self.root / "state"
        self.config = self.root / "config.json"
        env = patch.dict(os.environ, PARALLAX_CONFIG=str(self.config), CODEX_HOME=tmp.name,
                         PARALLAX_CODEX_BIN="")
        env.start()
        self.addCleanup(env.stop)
        self.binary = {"path": "codex", "version": "1.0.0", "install_method": "standalone"}

    def cli(self, *args, expected=0):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            try:
                rc = codex_bridge.main(list(args))
            except SystemExit as exc:
                rc = exc.code
        self.assertEqual(rc, expected, stream.getvalue())
        return json.loads(stream.getvalue())

    def turn(self, action, *args, expected=0, directory=None):
        return self.cli(action, "--cwd", str(self.cwd), "--state-dir", str(directory or self.state),
                        *args, expected=expected)

    def mock_bridge(self, name, **kwargs):
        target = patch.object(codex_bridge, name, **kwargs)
        self.addCleanup(target.stop)
        return target.start()


class TestRunContracts(BridgeTestCase):
    def setUp(self):
        super().setUp()
        self.discovery = self.mock_bridge("discover_codex_binaries", return_value=(self.binary, [self.binary]))
        self.git = self.mock_bridge("detect_git_repo", return_value="git_repo")
        self.parsed = {"thread_id": "tid", "errors": [], "sandbox_error_detected": True}
        self.execute = self.mock_bridge("_execute_codex_stream", return_value=(0, 0.1, self.parsed, "review"))

    def test_incompatible_flags_rejected_before_discovery(self):
        for flags in [("--ephemeral", "--session-id", "t"), ("--worktree", "--ephemeral"),
                      ("--worktree", "--session-id", "t")]:
            with self.subTest(flags=flags):
                result = self.turn("run", *flags, expected=2)
                self.assertIn(flags[0], result["error"])
        self.discovery.assert_not_called()

    def test_review_validation(self):
        for flags in [("--base", "main", "--commit", "HEAD"), ("--uncommitted", "--base", "main"),
                      ("--uncommitted", "--commit", "HEAD"), ("--title", "bad")]:
            self.assertIn("error", self.turn("review", *flags, expected=2))
        for target in [("--uncommitted",), ("--base", "main"), ("--commit", "HEAD")]:
            for flag in ("--prompt", "--prompt-file"):
                error = self.turn("review", *target, flag, "unused", expected=2)["error"]
                self.assertIn("run --role review", error)
        for status in ("not_git_repo", "error"):
            self.git.return_value = status
            self.assertIn("Git repository", self.turn("review", expected=2)["error"])
        self.discovery.assert_not_called()

    def test_state_location_and_opt_in(self):
        inside = self.cwd / "nested" / ".." / "state"
        self.assertTrue(codex_bridge.is_path_inside(self.cwd, self.cwd))
        self.assertFalse(codex_bridge.is_path_inside(self.root / "workspace2", self.cwd))
        for action in ("run", "review", "smoke"):
            result = self.turn(action, directory=inside, expected=2)
            self.assertIn("--allow-in-repo-state", result["error"])
        self.assertEqual(list(self.cwd.iterdir()), [])
        self.discovery.assert_not_called()
        self.turn("review", "--allow-in-repo-state", directory=inside)
        self.assertTrue((self.cwd / "state" / "STATE.json").is_file())

    def test_private_default_state(self):
        with patch.object(tempfile, "gettempdir", return_value=str(self.root)):
            meta = self.cli("review", "--cwd", str(self.cwd))
            directory = Path(meta["events_file"]).parent
            self.assertEqual(directory, codex_bridge._resolve_state_dir(None))
            self.assertNotEqual(directory.name, "parallax-state")
            if os.name != "nt":
                self.assertEqual(directory.stat().st_mode & 0o077, 0)

    def test_duplicate_artifacts(self):
        self.state.mkdir()
        self.mock_bridge("_make_run_id", return_value="used")
        for suffix in ("meta.json", "events.jsonl", "last.json", "last.md", "last.other"):
            artifact = self.state / ("used." + suffix)
            artifact.write_text("sentinel", encoding="utf-8")
            for action in ("run", "review", "smoke"):
                result = self.turn(action, "--run-id", "used", expected=2)
                self.assertIn("Duplicate", result["error"])
                self.assertEqual(artifact.read_text(encoding="utf-8"), "sentinel")
            self.assertIn("Duplicate", self.turn("smoke", expected=2)["error"])
            artifact.unlink()
        self.discovery.assert_not_called()

    def test_resume_guards(self):
        self.state.mkdir()
        for record, expected in [
            ({"workspace": str(self.root)}, "Cross-workspace"),
            ({"workspace": str(self.cwd), "ephemeral": True}, "non-resumable"),
            ({"workspace": str(self.cwd), "resumable": False}, "non-resumable"),
        ]:
            (self.state / "STATE.json").write_text(json.dumps({"threads": {"tid": record}}), encoding="utf-8")
            result = self.turn("run", "--session-id", "tid", expected=2)
            self.assertIn(expected, result["error"])
        self.discovery.assert_not_called()

    def test_ledger_review_run_and_resume(self):
        self.state.mkdir()
        fields = {"mode": "milestone", "active": True, "session_overrides": {"model": "test"},
                  "current_milestone": "M1"}
        (self.state / "STATE.json").write_text(json.dumps(dict(fields, threads={"M1": "old"})), encoding="utf-8")
        meta = self.turn("review", "--commit", "HEAD", "--title", "test", "--run-id", "rev")
        self.assertTrue(meta["sandbox_error_detected"])
        self.assertNotIn("--skip-git-repo-check", self.execute.call_args.args[0])
        self.turn("run", "--session-id", "tid", "--prompt", "revise", "--no-schema", "--run-id", "again")
        self.assertIn("resume", self.execute.call_args.args[0])
        self.parsed["thread_id"] = "short"
        self.turn("run", "--role", "design", "--ephemeral", "--run-id", "once", "--prompt", "plan")
        state = self.cli("state", "show", "--state-dir", str(self.state))
        for key, value in fields.items():
            self.assertEqual(state[key], value)
        self.assertEqual([r["run_id"] for r in state["runs"]], ["rev", "again", "once"])
        self.assertEqual(state["threads"]["M1"], "old")
        thread = state["threads"]["tid"]
        self.assertEqual(thread["workspace"], os.path.normcase(str(self.cwd)))
        self.assertEqual(thread["last_run_id"], "again")
        self.assertTrue(thread["resumable"])
        self.assertTrue(thread["updated_at"].endswith("+00:00"))
        self.assertTrue(state["threads"]["short"]["ephemeral"])
        self.assertFalse(state["threads"]["short"]["resumable"])
        self.assertEqual(state["threads"]["short"]["role"], "design")

    def test_git_detection_error_and_skip(self):
        self.git.return_value = "error"
        self.assertIn("Git", self.turn("run", "--prompt", "task", expected=2)["error"])
        self.discovery.assert_not_called()
        for status in ("not_git_repo", "git_repo"):
            self.git.return_value = status
            self.turn("run", "--prompt", "task")
            self.assertEqual("--skip-git-repo-check" in self.execute.call_args.args[0], status == "not_git_repo")

    def test_separate_verification_fields(self):
        data = dict(status="completed", summary="done", files_changed=[], commands_run=[],
                    verification_passed=False, known_risks=[], blocking_reason=None)
        for rc, message, valid, warnings, passed in [
            (0, json.dumps(data), True, True, False),
            (0, "{}", False, False, False),
            (0, "broken", False, False, False),
            (7, json.dumps(dict(data, verification_passed=True)), True, False, False),
            (0, json.dumps(dict(data, verification_passed=True)), True, False, True),
        ]:
            self.execute.return_value = (rc, 1, self.parsed, message)
            meta = self.turn("run", "--prompt", "check", expected=rc)
            self.assertEqual(meta["process_ok"], rc == 0)
            self.assertEqual(meta["output_valid"], valid)
            self.assertEqual(bool(meta["schema_errors"]), not valid)
            self.assertEqual(bool(meta["semantic_warnings"]), warnings)
            self.assertEqual(meta["task_status"], "completed" if valid else None)
            self.assertEqual(meta["gates_passed"], passed)
            saved = self.state / (meta["run_id"] + ".meta.json")
            self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), meta)

    def test_design_multi_round_envelope_and_semantics(self):
        proposal = dict(
            id="P1", title="Two-tier cache", kind="independent_design",
            rationale="Decouples hot reads from invalidation fanout",
            mechanism="Local L1 LRU backed by versioned Redis L2",
            expected_upside="Cuts p99 read latency by >60%",
            tradeoffs_or_risks="Stale reads up to TTL window",
            evidence_or_grounding="Observed hot-key skew in gateway router",
            validation_probe="Replay 10k production read traces in dry-run",
        )
        round1 = dict(
            phase="independent_ideation", verdict="independent_proposal",
            summary="Independent two-tier cache design", proposals=[proposal],
            strongest_elements=[], objections=[],
            blind_spots=["Write burst distribution"], recommended_experiments=["Trace replay"],
        )
        self.execute.return_value = (0, 0.2, self.parsed, json.dumps(round1))
        meta1 = self.turn("run", "--role", "design", "--prompt", "neutral brief", "--run-id", "d1")
        self.assertTrue(meta1["output_valid"])
        self.assertTrue(meta1["gates_passed"])
        self.assertEqual(meta1["task_status"], "independent_proposal")
        self.assertEqual(meta1["sandbox"], "read-only")

        hollow_round2 = dict(round1, phase="cross_examination", verdict="high_risk", proposals=[])
        self.execute.return_value = (0, 0.2, self.parsed, json.dumps(hollow_round2))
        meta2 = self.turn("run", "--role", "design", "--session-id", meta1["thread_id"],
                          "--prompt", "round 2", "--run-id", "d2")
        self.assertTrue(meta2["output_valid"])
        self.assertFalse(meta2["gates_passed"])
        self.assertEqual(meta2["task_status"], "high_risk")
        self.assertIn("high_risk", " ".join(meta2["semantic_warnings"]))

    def test_smoke_exact_output_and_inherited_effort(self):
        good = {"status": "ok", "echo": "parallax_ready"}
        for rc, data, expected in [(0, good, 0), (0, dict(good, echo="wrong"), 1),
                                   (0, dict(good, extra=True), 1), (5, good, 5)]:
            self.execute.return_value = (rc, 1, self.parsed, json.dumps(data))
            result = self.turn("smoke", expected=expected)
            self.assertEqual(result["gates_passed"], expected == 0)
            self.assertFalse(any("model_reasoning_effort" in x for x in self.execute.call_args.args[0]))
        self.execute.return_value = (0, 1, self.parsed, json.dumps(good))
        self.turn("smoke", "--reasoning", "high")
        self.assertIn('model_reasoning_effort="high"', self.execute.call_args.args[0])


class TestConfiguration(BridgeTestCase):
    def test_config_persistence_isolated(self) -> None:
        cfg, path, status, error = codex_bridge.load_parallax_config()
        self.assertEqual(status, "missing")
        self.assertIsNone(error)
        self.assertEqual(path, self.config)
        self.assertEqual(cfg["proxy_mode"], "inherit")
        cfg["model"] = "gpt-test"
        cfg["reasoning_effort"] = "high"
        codex_bridge.save_parallax_config(cfg)

        cfg2, _, status, error = codex_bridge.load_parallax_config()
        self.assertEqual(status, "ok")
        self.assertIsNone(error)
        self.assertEqual(cfg2["model"], "gpt-test")
        self.assertEqual(cfg2["reasoning_effort"], "high")

        self.mock_bridge("discover_codex_binaries", return_value=(self.binary, [self.binary]))
        model = {"slug": "gpt-test", "supported_reasoning_levels": ["high"]}
        self.mock_bridge("load_models_catalog", return_value={"models": [model]})
        self.assertEqual(self.cli("config", "set")["warnings"], [])
        self.assertIn("not listed", self.cli("config", "set", "--reasoning", "low")["warnings"][0])
        custom = self.cli("config", "set", "--model", "custom")
        self.assertIn("not found", custom["warnings"][0])
        self.assertEqual(custom["config"]["model"], "custom")

    def test_config_and_doctor_never_serialize_env_values(self):
        secret = "SENTINEL_must_remain_private"
        cfg = dict(codex_bridge.DEFAULT_CONFIG, env={"KEY": secret, "TOKEN": secret})
        codex_bridge.save_parallax_config(cfg)
        safe = codex_bridge.redact_config_for_output(cfg)
        self.assertEqual(safe["env"], {"KEY": "<redacted>", "TOKEN": "<redacted>"})
        self.assertEqual(cfg["env"]["KEY"], secret)
        discovery = self.mock_bridge("discover_codex_binaries", return_value=(None, []))
        for args, rc in [(("config", "show"), 0), (("config", "set"), 0), (("doctor",), 1)]:
            report = self.cli(*args, expected=rc)
            self.assertNotIn(secret, json.dumps(report))
            self.assertIn("<redacted>", json.dumps(report))
        self.assertEqual(codex_bridge.load_parallax_config()[0]["env"], cfg["env"])
        discovery.return_value = self.binary, [self.binary]
        self.mock_bridge("probe_capabilities", return_value={"compatible": True, "supported": {}})
        self.mock_bridge("check_auth", return_value={"authenticated": True, "method": "configured"})
        self.assertNotIn(secret, json.dumps(self.cli("doctor", "--offline")))
        self.assertNotIn(secret, json.dumps(self.cli("config", "reset")))

    def test_invalid_config_protected_until_force(self):
        self.mock_bridge("discover_codex_binaries", return_value=(None, []))
        git = self.mock_bridge("detect_git_repo", return_value="error")
        report = self.cli("doctor", "--cwd", str(self.cwd), expected=1)
        git.assert_called_once_with(self.cwd)
        self.assertEqual(report["git_status"], "error")
        self.assertFalse(report["is_git_repo"])
        self.assertEqual([step["code"] for step in report["next_steps"]], ["INSTALL_CODEX", "INIT_CONFIG"])
        for contents, expected in [
            ("{", "invalid"), ("[]", "invalid"), ("{}", "invalid"),
            ('{"schema_version":true}', "invalid"), ('{"schema_version":2}', "unsupported_version"),
            ('{"schema_version":1,"env":{"A":1}}', "invalid"),
            ('{"schema_version":1,"model":false}', "invalid"),
            ('{"schema_version":1,"sandbox_write":"unsafe"}', "invalid"),
        ]:
            self.config.write_text(contents, encoding="utf-8")
            report = self.cli("config", "show")
            self.assertEqual(report["status"], expected)
            self.assertTrue(report["error"])
            self.assertIn("--force", self.cli("config", "set", expected=2)["error"])
            self.assertEqual(self.config.read_text(encoding="utf-8"), contents)
        report = self.cli("doctor", expected=1)
        self.assertEqual([step["code"] for step in report["next_steps"]], ["INSTALL_CODEX", "INVALID_CONFIG"])
        self.cli("config", "set", "--model", "inherit", "--force")
        self.assertEqual(self.cli("config", "show")["status"], "ok")

    def test_atomic_replace_failure_keeps_original_and_cleans_temp(self):
        self.config.write_text("original", encoding="utf-8")
        with patch.object(os, "replace", side_effect=OSError("replace failed")) as replace:
            with self.assertRaises(OSError):
                codex_bridge.save_parallax_config({})
        source, dest = map(Path, replace.call_args.args)
        self.assertEqual(dest, self.config)
        self.assertEqual(source.parent, dest.parent)
        self.assertFalse(source.exists())
        self.assertEqual(self.config.read_text(encoding="utf-8"), "original")


class TestValidation(unittest.TestCase):
    def test_nested_schema_and_boolean_distinction(self):
        validate = codex_bridge.validate_json_schema
        schema = json.loads((SCHEMAS_DIR / "execute.schema.json").read_text(encoding="utf-8"))
        data = dict(status="completed", summary="ok", files_changed=["file"], known_risks=[],
                    commands_run=[dict(command="cmd", exit_code=0, summary="ok")],
                    verification_passed=True, blocking_reason=None)
        self.assertEqual(validate(data, schema), [])
        data["commands_run"][0].update(exit_code=False, unexpected=True)
        data.update(status="invalid", blocking_reason=42, files_changed=[None])
        del data["summary"]
        errors = "\n".join(validate(data, schema))
        for expected in ("commands_run[0].exit_code", "unexpected", "enum", "blocking_reason",
                         "files_changed[0]", "summary"):
            self.assertIn(expected, errors)
        self.assertTrue(validate(True, {"enum": [1]}))
        self.assertTrue(validate(False, {"type": "number"}))
        self.assertEqual(validate(2, {"type": ["null", "number"]}), [])

    def test_role_contradictions(self):
        check = codex_bridge.check_role_semantics
        self.assertTrue(check("execute", {"status": "completed", "verification_passed": False}))
        self.assertTrue(check("execute", {"status": "blocked", "blocking_reason": None}))
        self.assertTrue(check("preflight", {"verdict": "blocked"}))
        data = dict(status="fixed", reproduced=True, confirmed_root_cause="cause",
                    regression_test="test", verification_passed=True)
        self.assertEqual(check("debug", data), [])
        for field in ("reproduced", "confirmed_root_cause", "regression_test", "verification_passed"):
            self.assertIn(field, " ".join(check("debug", {**data, field: False})))
        self.assertEqual(check("execute", []), [])

    def test_design_schema_and_semantics(self):
        validate = codex_bridge.validate_json_schema
        check = codex_bridge.check_role_semantics
        schema = json.loads((SCHEMAS_DIR / "design.schema.json").read_text(encoding="utf-8"))
        proposal = dict(
            id="P1", title="Event-sourced ledger", kind="independent_design",
            rationale="Avoids dual-write races", mechanism="Append-only log with projection",
            expected_upside="Deterministic replay", tradeoffs_or_risks="Projection lag",
            evidence_or_grounding="Existing write handlers mutate two tables",
            validation_probe="Benchmark replay throughput on 100k events",
        )
        objection = dict(
            id="O1", severity="major", claim="Projection lag breaks read-your-writes",
            evidence="Checkout immediately queries order status", impact="Transient 404 after POST",
            mitigation_or_probe="Return version token and wait for projection watermark",
        )
        r1 = dict(
            phase="independent_ideation", verdict="independent_proposal", summary="Round 1",
            proposals=[proposal], strongest_elements=[], objections=[],
            blind_spots=["Retention window"], recommended_experiments=["Replay bench"],
        )
        self.assertEqual(validate(r1, schema), [])
        self.assertEqual(check("design", r1), [])

        r2 = dict(
            phase="cross_examination", verdict="needs_revision", summary="Round 2",
            proposals=[dict(proposal, id="P2", kind="hybrid_fusion")],
            strongest_elements=["Clean API boundary"], objections=[objection],
            blind_spots=[], recommended_experiments=[],
        )
        self.assertEqual(validate(r2, schema), [])
        self.assertEqual(check("design", r2), [])
        self.assertEqual(check("design", dict(r2, phase="convergence", verdict="sound",
                                              proposals=[], objections=[])), [])
        self.assertEqual(check("design", dict(r2, phase="convergence", verdict="needs_revision",
                                              objections=[])), [])

        self.assertTrue(validate(dict(r1, phase="unknown"), schema))
        self.assertTrue(validate(dict(r1, proposals=[dict(proposal, kind="bogus")]), schema))
        self.assertTrue(validate(dict(r1, extra=1), schema))

        self.assertIn("no proposals", " ".join(check("design", dict(r1, proposals=[]))))
        self.assertIn("independent_proposal", " ".join(check("design", dict(r1, verdict="sound"))))
        for phase in ("cross_examination", "convergence"):
            self.assertIn("independent_proposal", " ".join(
                check("design", dict(r2, phase=phase, verdict="independent_proposal"))
            ))
        self.assertIn("high_risk", " ".join(check("design", dict(r2, verdict="high_risk", objections=[]))))
        self.assertIn("needs_revision", " ".join(
            check("design", dict(r2, verdict="needs_revision", proposals=[], objections=[]))
        ))


class TestDiscovery(BridgeTestCase):
    def test_stable_ranks_above_prerelease(self):
        rank = codex_bridge.parse_semver_rank
        self.assertEqual(rank("v0.177.4-beta.1"), (0, 177, 4, 0, "beta.1"))
        self.assertEqual(rank("0.177.4"), (0, 177, 4, 1, ""))
        self.assertGreater(rank("0.177.4"), rank("0.177.4-beta.1"))
        self.assertGreater(rank("0.177.5-alpha"), rank("0.177.4"))
        self.assertIsNone(rank("missing"))

    def test_probe_and_strict_pins(self):
        path = str(self.root / "bad-codex")
        capture = self.mock_bridge("run_capture", return_value=(0, "no version", ""))
        self.assertIn("Explicit Codex binary", self.cli("doctor", "--codex-bin", path, expected=2)["error"])
        capture.assert_not_called()
        Path(path).touch()
        for reply in [(0, "no version", ""), (1, "v1.2.3", "")]:
            capture.return_value = reply
            self.assertIsNone(codex_bridge.probe_codex_candidate(path, "path", {}))
            with patch.dict(os.environ, PARALLAX_CODEX_BIN=path):
                self.assertIn("failed", self.cli("models", expected=2)["error"])
            codex_bridge.save_parallax_config({"codex_bin": path})
            self.assertIn("failed", self.cli("update", expected=2)["error"])
        capture.return_value = (0, "v1.2.3-beta.2", "")
        selected, choices = codex_bridge.discover_codex_binaries({}, {}, path)
        self.assertEqual(selected["version"], "1.2.3-beta.2")
        self.assertEqual(choices, [selected])

    def test_all_path_directories_and_platform_tiebreaks(self):
        paths = [self.root / name for name in ("one", "two", "three")]
        for directory in paths:
            directory.mkdir()
        env = {"PATH": os.pathsep.join(map(str, paths))}
        versions = {}
        for directory, version in zip(paths, ["1.0.0", "2.0.0-beta.1", "2.0.0"]):
            binary = directory / "codex"
            binary.touch(mode=0o755)
            versions[str(binary)] = version

        def probe(cmd, **kwargs):
            self.assertFalse(cmd[0].lower().endswith(".ps1"))
            return (0, versions[cmd[0]], "") if cmd[0] in versions else (1, "", "")

        self.mock_bridge("run_capture", side_effect=probe)
        for system in ("Linux", "Darwin"):
            with patch.object(codex_bridge.platform, "system", return_value=system):
                selected, candidates = codex_bridge.discover_codex_binaries({}, env)
                self.assertEqual(codex_bridge.find_executable("codex", env), str(paths[0] / "codex"))
                self.assertEqual(len(candidates), 3)
                self.assertEqual(selected["path"], str(paths[2] / "codex"))
        desktop = self.root / "codex.exe"
        native = paths[1] / "codex.exe"
        shim = paths[0] / "codex.cmd"
        for path in (desktop, native, shim):
            path.touch()
            versions[str(path)] = "2.0.0"
        (paths[0] / "codex.ps1").touch()
        self.mock_bridge("_discover_windows_desktop_codex", return_value=[str(desktop)])
        with patch.object(codex_bridge.platform, "system", return_value="Windows"):
            selected, _ = codex_bridge.discover_codex_binaries({}, env)
            self.assertEqual(selected["path"], str(native))
            self.assertEqual(codex_bridge.find_executable("codex", env), str(shim))
            pinned, _ = codex_bridge.discover_codex_binaries({}, env, "codex.exe")
            self.assertEqual(pinned["path"], str(native))
            versions[str(shim)] = "2.0.1"
            selected, _ = codex_bridge.discover_codex_binaries({}, env)
            self.assertEqual(selected["path"], str(shim))

    def test_capabilities_use_specific_help(self):
        help_text = {"": "review doctor debug", "exec": "review", "exec review": "usage",
                     "doctor": "--network-only", "debug": "Commands:\n  models  List models"}

        def capture(cmd, **kwargs):
            self.assertEqual(cmd[-1], "--help")
            key = " ".join(cmd[1:-1])
            return (0 if key in help_text else 1, help_text.get(key, ""), "")

        self.mock_bridge("run_capture", side_effect=capture)
        for present in (True, False):
            supported = codex_bridge.probe_capabilities("codex", {})["supported"]
            for name in ("exec_review", "doctor_network_only", "debug_models"):
                self.assertEqual(supported[name], present)
            help_text = {"": "review doctor debug models --network-only", "exec": "review"}

    def test_git_detection(self):
        capture = self.mock_bridge("run_capture")
        for result, status in [
            ((0, "true", ""), "git_repo"), ((128, "", "fatal: not a git repository"), "not_git_repo"),
            ((127, "", "missing"), "error"), ((128, "", "dubious ownership"), "error"),
        ]:
            capture.return_value = result
            self.assertEqual(codex_bridge.detect_git_repo(self.cwd), status)
            self.assertEqual(codex_bridge.is_git_repo(self.cwd), status == "git_repo")


class TestDiagnostics(BridgeTestCase):
    def test_api_key_and_custom_provider(self):
        capture = self.mock_bridge("run_capture", return_value=(1, "", "not logged in"))
        for key in ("CODEX_API_KEY", "OPENAI_API_KEY"):
            auth = codex_bridge.check_auth("codex", {key: "sentinel"})
            self.assertTrue(auth["authenticated"])
            self.assertEqual(auth["method"], "env_" + key.lower())
            self.assertNotIn("sentinel", json.dumps(auth))
        capture.reset_mock()
        self.mock_bridge("discover_codex_binaries", return_value=(self.binary, [self.binary]))
        self.mock_bridge("probe_capabilities", return_value={"compatible": True, "supported": {}})
        git = self.mock_bridge("detect_git_repo", return_value="git_repo")
        self.mock_bridge("read_codex_user_defaults", return_value={"model_provider": "ollama"})
        report = self.cli("doctor")
        git.assert_called_once_with(Path.cwd().resolve())
        self.assertEqual(report["git_status"], "git_repo")
        self.assertTrue(report["is_git_repo"])
        self.assertTrue(report["ready"])
        self.assertEqual(report["auth"]["method"], "custom_provider")
        self.assertFalse(report["network"]["checked"])
        capture.assert_not_called()

    def test_network_fallback_and_malformed_response(self):
        check = codex_bridge.check_network
        capture = self.mock_bridge("run_capture", return_value=(0, '{"overallStatus":"ok"}', ""))
        result = check("codex", ".", {}, supports_network_only=False, supports_doctor=False)
        self.assertEqual(result, {"checked": False, "ok": True, "status": "unsupported"})
        capture.assert_not_called()
        self.assertTrue(check("codex", ".", {}, supports_network_only=False)["ok"])
        self.assertEqual(capture.call_args.args[0], ["codex", "doctor", "--json"])
        capture.return_value = (1, '{"overallStatus":"fail","checks":{"unrelated":{}}}', "")
        result = check("codex", ".", {}, supports_network_only=False)
        self.assertTrue(result["ok"])
        self.assertFalse(result["checked"])
        for output in ("not JSON", "null", "[]", '{"checks":[1]}'):
            capture.return_value = (0, output, "")
            self.assertFalse(check("codex", ".", {})["checked"])
        self.assertIn("--network-only", capture.call_args.args[0])
        report = {"checks": {"network.provider_reachability": {"status": "error"}}}
        capture.return_value = (1, json.dumps(report), "")
        self.assertFalse(check("codex", ".", {})["ok"])

    def test_cache_freshness(self):
        discovery = self.mock_bridge("discover_codex_binaries", return_value=(None, []))
        cache = {"models": [], "freshness": "cached", "fetched_at": "2026-08-09T10:00:00Z"}
        (self.root / "models_cache.json").write_text(json.dumps(cache), encoding="utf-8")
        report = self.cli("models")
        self.assertNotIn("config", report["parallax_config"])
        self.assertEqual(report["parallax_config"]["model"], "inherit")
        for key in ("freshness", "fetched_at"):
            self.assertEqual(report["catalog"][key], cache[key])

        discovery.return_value = self.binary, [self.binary]
        capture = self.mock_bridge("run_capture")
        for invalid in ("bad JSON", "[]", '{"models":{}}'):
            capture.return_value = (0, invalid, "")
            self.assertEqual(self.cli("models")["catalog"], report["catalog"])
        capture.return_value = (0, '{"models":[]}', "")
        self.assertEqual(self.cli("models")["catalog"]["source"], "codex debug models")

    def test_update_unknown_without_npm(self):
        self.mock_bridge("find_executable", return_value=None)
        self.mock_bridge("discover_codex_binaries", return_value=(self.binary, [self.binary]))
        report = self.cli("update", "--check-only", expected=1)
        self.assertEqual(report["status"], "unknown")
        self.assertFalse(report["actions"])

    def test_update_reprobes_and_uses_host_environment(self):
        codex_bridge.save_parallax_config({"env": {"PARALLAX_TEST_SECRET": "do-not-forward"}})
        self.mock_bridge("check_latest_npm_version", return_value="2.0.0")
        self.mock_bridge("find_executable", return_value="npm")
        capture = self.mock_bridge("run_capture", return_value=(0, "done", ""))
        discover = self.mock_bridge("discover_codex_binaries")
        old = self.binary
        new = dict(old, version="2.0.0")
        for before, after, status in [(old, old, "unchanged"), (old, new, "updated"), (None, new, "installed")]:
            discover.side_effect = [(before, [before] if before else []), (after, [after])]
            report = self.cli("update")
            self.assertEqual(report["status"], status)
            self.assertEqual(report["new_version"], after["version"])
            self.assertEqual(capture.call_args.kwargs["env"], dict(os.environ))


class TestProcessStream(BridgeTestCase):
    def child(self, script, timeout=5, prompt=None):
        return codex_bridge._execute_codex_stream(
            [sys.executable, "-c", script], cwd=self.root, env=os.environ.copy(), prompt_text=prompt,
            events_file=self.root / "events", last_msg_file=self.root / "last", timeout=timeout,
        )

    def test_large_concurrent_stdin_stdout_no_deadlock(self) -> None:
        """Verify 1 MiB stdout emitted before reading 1 MiB stdin completes without deadlock."""
        child_code = (
            "import sys; "
            "sys.stdout.write('X' * (1024 * 1024) + '\\n'); sys.stdout.flush(); "
            "data = sys.stdin.read(); "
            "print('{\"type\":\"item.completed\",\"item\":{\"id\":\"m1\",\"type\":\"agent_message\",\"text\":\"' + str(len(data)) + '\"}}')"
        )
        rc, _, parsed, last_msg = self.child(child_code, timeout=15, prompt="A" * (1024 * 1024))
        self.assertEqual(rc, 0)
        self.assertEqual(last_msg, str(1024 * 1024))
        self.assertEqual(parsed["errors"], [])

    def test_timeout_including_wait_after_stdout_closes(self):
        script = "import os,time; os.close(1); os.close(2); time.sleep(10)"
        rc, duration, parsed, _ = self.child(script, timeout=1)
        self.assertEqual(rc, 124)
        self.assertLess(duration, 5)
        self.assertIn("timed out", parsed["errors"][-1])

    def test_timeout_during_read(self):
        rc, duration, parsed, _ = self.child("import time; time.sleep(10)", timeout=1)
        self.assertEqual(rc, 124)
        self.assertLess(duration, 5)
        self.assertTrue(parsed["errors"])

    def test_bounded_stderr_and_no_stale_output(self):
        (self.root / "last").write_text("stale", encoding="utf-8")
        rc, _, parsed, message = self.child(
            "import sys\nfor i in range(500): print('diagnostic', i, file=sys.stderr)\nsys.exit(3)"
        )
        self.assertEqual(rc, 3)
        self.assertEqual(message, "")
        self.assertEqual(len(parsed["errors"]), 30)
        self.assertEqual(parsed["errors"][-1], "diagnostic 499")
        self.assertEqual(len((self.root / "events").read_text(encoding="utf-8").splitlines()), 500)

    def test_spawn_error_is_structured(self):
        with patch.object(codex_bridge.subprocess, "Popen", side_effect=OSError("no binary")):
            rc, _, parsed, message = self.child("")
        self.assertEqual(rc, 127)
        self.assertIn("no binary", parsed["errors"][0])
        self.assertFalse(message)

    def test_silent_nonzero_exit_has_diagnostic(self):
        rc, _, parsed, _ = self.child("raise SystemExit(8)")
        self.assertEqual(rc, 8)
        self.assertTrue(parsed["errors"])


class TestLedgerIntegration(BridgeTestCase):
    def test_stream_to_smoke_metadata_and_ledger(self):
        self.mock_bridge("discover_codex_binaries", return_value=(self.binary, [self.binary]))
        self.mock_bridge("detect_git_repo", return_value="not_git_repo")
        response = {"status": "ok", "echo": "parallax_ready"}
        events = [
            {"type": "thread.started", "thread_id": "smoke-thread"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(response)}},
            {"type": "turn.completed", "usage": {"input_tokens": 12}},
        ]
        child = "import sys\nassert 'parallax_ready' in sys.stdin.read()\n"
        child += "\n".join(f"print({json.dumps(event)!r})" for event in events)
        self.mock_bridge("build_exec_command", return_value=[sys.executable, "-c", child])
        with patch.object(os, "replace", wraps=os.replace) as replace:
            meta = self.turn("smoke", "--run-id", "probe", "--timeout", "10")
        self.assertTrue(meta["gates_passed"])
        self.assertEqual(meta["usage"]["input_tokens"], 12)
        lines = Path(meta["events_file"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(list(map(json.loads, lines)), events)
        self.assertEqual(json.loads(Path(meta["last_message_file"]).read_text(encoding="utf-8")), response)
        self.assertEqual(json.loads((self.state / "probe.meta.json").read_text(encoding="utf-8")), meta)
        src, dst = map(Path, replace.call_args.args)
        self.assertEqual(src.parent, self.state)
        self.assertEqual(dst, self.state / "STATE.json")
        state = self.cli("state", "show", "--state-dir", str(self.state))
        self.assertTrue(state["runs"][0]["gates_passed"])
        self.assertEqual(state["runs"][0]["task_status"], "ok")
        self.assertFalse(state["threads"]["smoke-thread"]["resumable"])
        self.assertIn("Duplicate", self.turn("smoke", "--run-id", "probe", expected=2)["error"])

    def test_malformed_ledger_preserved(self):
        self.state.mkdir()
        ledger = self.state / "STATE.json"
        ledger.write_text("{", encoding="utf-8")
        discover = self.mock_bridge("discover_codex_binaries")
        self.assertIn("STATE.json", self.turn("run", "--session-id", "tid", expected=2)["error"])
        discover.assert_not_called()
        self.assertEqual(ledger.read_text(encoding="utf-8"), "{")


if __name__ == "__main__":
    unittest.main()
