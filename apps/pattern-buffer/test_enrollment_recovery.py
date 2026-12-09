"""Advisory default, explicit strict gate, read-only enrollment diagnostics and exact-owner initialization."""

import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import pattern_buffer as ci
from _test_support import isolate_state_home


SCRIPT = Path(__file__).with_name("pattern_buffer.py")
APP = SCRIPT.parent
OWNER_SESSION_VARIABLES = ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID")
OWNER = "11111111-1111-4111-8111-111111111111"
UNBOUND = "22222222-2222-4222-8222-222222222222"
OTHER = "33333333-3333-4333-8333-333333333333"


class EnrollmentRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pattern-buffer-enrollment-recovery-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        home_patch = mock.patch.object(Path, "home", return_value=self.home)
        home_patch.start()
        self.addCleanup(home_patch.stop)
        self.state_home = isolate_state_home(self)
        self.root = self.home / "repo"
        self.root.mkdir()
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Fixture"],
                       check=True)
        self.gitdir = Path(subprocess.run(["git", "-C", str(self.root), "rev-parse", "--absolute-git-dir"],
                                          check=True, capture_output=True, text=True).stdout.strip())
        self.env = {**os.environ, "HOME": str(self.home), "XDG_STATE_HOME": str(self.state_home)}
        self.env.pop(ci.DISPATCH_ENV, None)
        for name in OWNER_SESSION_VARIABLES:
            self.env.pop(name, None)
        # In-process owner-terminal checks must not inherit this test runner's harness session.
        process_environment = mock.patch.dict(os.environ, {}, clear=False)
        process_environment.start()
        self.addCleanup(process_environment.stop)
        for name in OWNER_SESSION_VARIABLES:
            os.environ.pop(name, None)
        self.helper = ci.auxiliary("required_reads")
        self.cli("init")
        self.manifest = self.home / "required-reads.json"
        self.standing = self.home / "designer-standing.md"
        self.standing.write_text((APP / "templates" / "default.md").read_text(encoding="utf-8"), encoding="utf-8")
        documents = []
        for index in (1, 2):
            document = self.home / f"designer-reading-{index}.md"
            document.write_text(f"# Designer reading {index}\nSynthetic fixture document.\n", encoding="utf-8")
            documents.append({"name": f"reading-{index}", "path": str(document), "roles": ["designer"]})
        self.manifest.write_text(json.dumps({"schema_version": 1, "entries": documents}), encoding="utf-8")

    def cli(self, *args, env=None, success=True, cwd=None):
        result = subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(cwd or self.root), *args],
                                capture_output=True, text=True, env={**self.env, **(env or {})})
        self.assertEqual(result.returncode, 0 if success else 1, result.stdout + result.stderr)
        return result

    def native(self, session):
        return {"CLAUDE_CODE_SESSION_ID": session, "CMUX_AGENT_LAUNCH_KIND": "claude"}

    def hook(self, event, *, session=UNBOUND, tool="Edit", command=None, source="startup"):
        payload = {"hook_event_name": event, "source": source, "cwd": str(self.root),
                   "session_id": session, "tool_name": tool,
                   "tool_input": {"command": command} if command is not None else {}}
        result = subprocess.run([sys.executable, str(SCRIPT), "hook", "--harness", "claude"],
                                input=json.dumps(payload), capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout.strip() else {}

    def set_mode(self, mode):
        with mock.patch.object(self.helper, "_require_owner_terminal", return_value=None):
            return self.helper.set_mode(ci, self.root, self.gitdir, mode,
                                        confirm=lambda _prompt: self.root.name)

    def register(self):
        with mock.patch.object(self.helper, "_require_owner_terminal", return_value=None):
            return self.helper.set_list(ci, self.root, self.gitdir, str(self.manifest),
                                        confirm=lambda _prompt: self.root.name)

    def enroll_owner(self):
        self.cli("session-enroll", "--harness", "claude", "--session", OWNER,
                 "--context-file", str(self.standing), "--role", "designer")

    def test_default_mode_nudges_missing_reads_without_blocking_ordinary_tools(self):
        self.register()
        edit = self.hook("PreToolUse", tool="Edit")
        self.assertNotIn("permissionDecision", edit)
        self.assertIn("Required reads are pending", edit["additionalContext"])
        self.assertIn("Advisory mode is the default", edit["additionalContext"])
        self.assertEqual(self.hook("PreToolUse", tool="Bash", command="ls"), {})

    def test_advisory_nudge_repeats_only_after_a_new_context_generation(self):
        self.register()
        self.assertIn("additionalContext", self.hook("PreToolUse", tool="Edit"))
        self.assertEqual(self.hook("PreToolUse", tool="Edit"), {})
        self.hook("SessionStart", source="compact")
        self.assertIn("additionalContext", self.hook("PreToolUse", tool="Edit"))

    def test_strict_mode_blocks_ordinary_tools_but_keeps_diagnostics_callable(self):
        self.register()
        self.set_mode("strict")
        self.assertEqual(self.hook("PreToolUse", tool="Edit")["permissionDecision"], "deny")
        diagnostic = (f"python3 {SCRIPT} --cwd {self.root} enrollment-check --harness claude "
                      f"--session {UNBOUND}")
        self.assertNotIn("permissionDecision", self.hook("PreToolUse", tool="Bash", command=diagnostic))
        self.assertEqual(self.hook("PreToolUse", tool="Bash", command="ls")["permissionDecision"], "deny")

    def test_mode_change_is_owner_only_and_preserves_other_configuration(self):
        self.cli("init", "--default-role", "designer")
        with mock.patch("sys.stdin", io.StringIO("")), self.assertRaises(ValueError):
            self.helper.set_mode(ci, self.root, self.gitdir, "strict", confirm=lambda _prompt: self.root.name)
        with mock.patch.object(self.helper, "_require_owner_terminal", return_value=None), \
                self.assertRaises(ValueError):
            self.helper.set_mode(ci, self.root, self.gitdir, "strict", confirm=lambda _prompt: "wrong")
        self.assertEqual(ci.load(self.root, self.gitdir)[0].get("required_reads_mode", "advisory"), "advisory")
        self.assertEqual(self.set_mode("strict")["previous"], "advisory")
        config, _source = ci.load(self.root, self.gitdir)
        self.assertEqual((config["required_reads_mode"], config["default_role"]), ("strict", "designer"))

    def test_invalid_mode_configuration_is_rejected_and_gate_stays_advisory(self):
        self.register()
        config_path = self.gitdir / "context-injector" / "config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config_path.write_text(json.dumps({**config, "required_reads_mode": "maybe"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            ci.load(self.root, self.gitdir)
        self.assertNotIn("permissionDecision", self.hook("PreToolUse", tool="Edit"))

    def test_check_reports_each_input_even_when_the_registry_is_corrupt(self):
        self.register()
        self.enroll_owner()
        registry = self.gitdir / "context-injector" / "session-enrollments" / "registry.json"
        registry.write_text("{not json", encoding="utf-8")
        report = json.loads(self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND).stdout)
        self.assertEqual(report["binding"]["status"], "error")
        self.assertIn("corrupt", report["binding"]["error"])
        self.assertTrue(report["queried_runtime"]["sha256"])
        self.assertTrue(report["required_reads"]["ok"])
        self.assertEqual(report["required_reads"]["pending_count"], 2)

    def test_check_reports_invalid_manifest_without_hiding_identity_or_runtime(self):
        self.register()
        self.document = self.home / "designer-reading-1.md"
        self.document.unlink()
        report = json.loads(self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND).stdout)
        self.assertFalse(report["required_reads"]["ok"])
        self.assertTrue(report["required_reads"]["integrity_errors"])
        self.assertEqual(report["identity"]["session_id"], UNBOUND)
        self.assertEqual(report["hook_runtime"]["status"], "unknown")

    def test_check_names_a_compatible_hook_runtime_when_the_queried_cli_differs(self):
        settings = self.home / "claude-settings.json"
        other_app = self.home / "other-app"
        shutil.copytree(APP, other_app, ignore=shutil.ignore_patterns("__pycache__", ".context-injector"))
        with (other_app / "pattern_buffer.py").open("a", encoding="utf-8") as handle:
            handle.write("\n# fixture difference for a separately installed hook runtime\n")
        runtime = self.home / "hook-runtime"
        subprocess.run([sys.executable, str(other_app / "pattern_buffer.py"), "install", "--harness", "claude",
                        "--settings", str(settings), "--runtime-dir", str(runtime)],
                       check=True, capture_output=True, text=True, env=self.env)
        report = json.loads(self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND,
                                     "--settings", str(settings)).stdout)
        hook = report["hook_runtime"]
        self.assertEqual(hook["status"], "configured")
        self.assertFalse(hook["matches_queried_cli"])
        self.assertEqual(hook["loaded"], "unverified")
        self.assertIn(str(runtime / "pattern_buffer_claude.py"), hook["compatible_command"])

    def test_strict_gate_keeps_a_byte_identical_installed_alias_callable(self):
        runtime = self.home / "matching-runtime"
        subprocess.run([sys.executable, str(SCRIPT), "install", "--harness", "claude",
                        "--settings", str(self.home / "matching-settings.json"), "--runtime-dir", str(runtime)],
                       check=True, capture_output=True, text=True, env=self.env)
        self.register()
        self.set_mode("strict")
        alias = runtime / "pattern_buffer_claude.py"
        command = f"python3 {alias} --cwd {self.root} enrollment-check --harness claude --session {UNBOUND}"
        self.assertNotIn("permissionDecision", self.hook("PreToolUse", tool="Bash", command=command))

    def test_check_is_read_only(self):
        self.register()
        before = sorted(path.relative_to(self.gitdir) for path in self.gitdir.rglob("*"))
        self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND)
        self.assertEqual(before, sorted(path.relative_to(self.gitdir) for path in self.gitdir.rglob("*")))

    def test_initialization_uses_the_approved_default_role_and_context_then_stays_idempotent(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        first = json.loads(self.cli("enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
                                    env=self.native(UNBOUND)).stdout)
        self.assertEqual(first["state"], "initialized")
        self.assertEqual((first["enrollment"]["role"], first["enrollment"]["file_status"]), ("designer", "valid"))
        self.assertIn("role: designer", first["standing_context"])
        self.assertEqual(first["required_reads"]["pending_count"], 2)
        self.assertIn("read-required", first["required_reads"]["next_command"])
        retry = json.loads(self.cli("enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
                                    env=self.native(UNBOUND)).stdout)
        self.assertEqual((retry["state"], retry["source_drift"]), ("already_enrolled", False))
        context = self.root / ".context-injector" / "context.md"
        context.write_text(context.read_text(encoding="utf-8") + "\nChanged after enrollment.\n", encoding="utf-8")
        drift = json.loads(self.cli("enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
                                    env=self.native(UNBOUND)).stdout)
        self.assertEqual((drift["state"], drift["source_drift"]), ("already_enrolled", True))

    def test_initialization_refuses_a_seat_already_held_by_another_session(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        self.enroll_owner()
        result = self.cli("enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
                          env=self.native(UNBOUND), success=False)
        self.assertIn("already held by another enrollment", result.stderr)
        self.assertIsNone(json.loads(self.cli("enrollment-status", "--harness", "claude",
                                              "--session", UNBOUND).stdout).get("enrollment"))

    def test_initialization_requires_an_approved_role_an_intact_manifest_and_the_exact_session(self):
        self.register()
        self.assertIn("no owner-approved default role", self.cli(
            "enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
            env=self.native(UNBOUND), success=False).stderr)
        self.cli("init", "--default-role", "designer")
        self.assertIn("exact outgoing or incoming native session", self.cli(
            "enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
            env=self.native(OTHER), success=False).stderr)
        self.document = self.home / "designer-reading-1.md"
        self.document.unlink()
        self.assertIn("failed integrity", self.cli(
            "enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
            env=self.native(UNBOUND), success=False).stderr)

    def test_initialization_never_bypasses_an_explicit_pending_handoff(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        self.enroll_owner()
        enrollment_id = json.loads(self.cli("enrollment-status", "--harness", "claude",
                                            "--session", OWNER).stdout)["enrollment_id"]
        self.cli("enrollment-release", "--harness", "claude", "--session", OWNER,
                 "--enrollment-id", enrollment_id, "--next-harness", "claude", "--next-session", UNBOUND,
                 "--evidence", "fixture handoff reference", env=self.native(OWNER))
        result = self.cli("enrollment-initialize", "--harness", "claude", "--session", UNBOUND,
                          env=self.native(UNBOUND), success=False)
        self.assertIn("pending binding", result.stderr)

    def test_strict_gate_admits_initialization_only_for_an_unbound_session(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        self.set_mode("strict")
        command = f"python3 {SCRIPT} --cwd {self.root} enrollment-initialize --harness claude --session {{}}"
        self.assertNotIn("permissionDecision", self.hook("PreToolUse", session=UNBOUND, tool="Bash",
                                                         command=command.format(UNBOUND)))
        self.enroll_owner()
        self.assertEqual(self.hook("PreToolUse", session=OWNER, tool="Bash",
                                   command=command.format(OWNER))["permissionDecision"], "deny")

    def snapshot(self):
        """Bytes, names and timestamps of every file under the worktree git directory and the state home."""
        result = {}
        for base in (self.gitdir, self.state_home):
            for path in sorted(base.rglob("*")):
                info = path.lstat()
                content = path.read_bytes() if path.is_file() and not path.is_symlink() else None
                result[str(path)] = (info.st_mode, info.st_mtime_ns, content)
        return result

    def test_strict_gate_admits_the_documented_settings_argument_for_diagnostics(self):
        self.register()
        self.set_mode("strict")
        settings = self.home / "claude-settings.json"
        check = (f"python3 {SCRIPT} --cwd {self.root} enrollment-check --harness claude "
                 f"--session {UNBOUND} --settings {settings}")
        doctor = (f"python3 {SCRIPT} --cwd {self.root} doctor --harness claude "
                  f"--session {UNBOUND} --settings {settings}")
        self.assertNotIn("permissionDecision", self.hook("PreToolUse", tool="Bash", command=check))
        self.assertNotIn("permissionDecision", self.hook("PreToolUse", tool="Bash", command=doctor))
        unknown = check + " --unknown-flag"
        self.assertEqual(self.hook("PreToolUse", tool="Bash", command=unknown)["permissionDecision"], "deny")

    def test_check_is_read_only_even_with_an_enrolled_owner_and_an_unbound_session(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        self.enroll_owner()
        before = self.snapshot()
        report = json.loads(self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND).stdout)
        self.assertEqual(report["binding"]["status"], "none")
        # Any created, removed or retimed lock or registry file changes the snapshot.
        self.assertEqual(self.snapshot(), before)

    def test_check_never_calls_the_registry_locking_lookup(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        self.enroll_owner()
        sessions = ci.auxiliary("sessions")
        args = type("Args", (), {"harness": "claude", "session": UNBOUND, "settings": None})()
        with mock.patch.object(sessions, "lookup", side_effect=AssertionError("locking lookup used")), \
                mock.patch.object(ci, "session_binding", side_effect=AssertionError("locking binding used")):
            report = ci.enrollment_check(self.root, self.gitdir, args)
        self.assertEqual(report["binding"]["status"], "none")
        self.assertEqual(report["required_reads"]["role"], "designer")

    def test_check_points_a_held_seat_at_the_approved_guidance_without_reading_the_holder(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        self.enroll_owner()
        report = json.loads(self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND).stdout)
        text = " ".join(report["next_actions"])
        self.assertIn("approved worktree guidance", text)
        self.assertIn(report["approved_guidance"], text)
        self.assertNotIn(OWNER, json.dumps(report))
        self.assertNotIn("enrollment-initialize", text)

    def test_check_next_action_is_a_shell_quoted_argument_vector_for_initialization(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        report = json.loads(self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND).stdout)
        action = next(item for item in report["next_actions"] if "enrollment-initialize" in item)
        self.assertEqual(shlex.split(action), ["pattern-buffer", "--cwd", str(self.root), "enrollment-initialize",
                                               "--harness", "claude", "--session", UNBOUND])

    def test_doctor_explains_a_corrupt_binding_with_the_independent_report(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        self.enroll_owner()
        registry = self.gitdir / "context-injector" / "session-enrollments" / "registry.json"
        registry.write_text("{not json", encoding="utf-8")
        result = self.cli("doctor", "--harness", "claude", "--session", UNBOUND, success=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("corrupt", result.stderr)
        header = "Independent enrollment diagnosis (read-only; same report as enrollment-check):\n"
        self.assertIn(header, result.stdout)
        report = json.loads(result.stdout.split(header, 1)[1])
        self.assertEqual(report["binding"]["status"], "error")
        self.assertTrue(report["queried_runtime"]["sha256"])
        self.assertIn("required_reads", report)
        self.assertIn("hook_runtime", report)
        self.assertIn("repair the enrollment registry", " ".join(report["next_actions"]))

    def test_doctor_failure_without_an_exact_session_keeps_its_original_output(self):
        self.cli("init", "--default-role", "designer")
        self.register()
        registry = self.gitdir / "context-injector" / "session-enrollments" / "registry.json"
        self.enroll_owner()
        registry.write_text("{not json", encoding="utf-8")
        result = self.cli("doctor", "--harness", "claude", success=False)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Independent enrollment diagnosis", result.stdout)

    def test_compatible_command_is_admitted_by_the_configured_hook_runtime_gate(self):
        if shutil.which("python3") is None or Path(shutil.which("python3")).resolve() != Path(sys.executable).resolve():
            self.skipTest("python3 on PATH does not resolve to this interpreter")
        settings = self.home / "claude-settings.json"
        other_app = self.home / "other-app"
        shutil.copytree(APP, other_app, ignore=shutil.ignore_patterns("__pycache__", ".context-injector"))
        with (other_app / "pattern_buffer.py").open("a", encoding="utf-8") as handle:
            handle.write("\n# fixture difference for a separately installed hook runtime\n")
        runtime = self.home / "hook-runtime"
        subprocess.run([sys.executable, str(other_app / "pattern_buffer.py"), "install", "--harness", "claude",
                        "--settings", str(settings), "--runtime-dir", str(runtime)],
                       check=True, capture_output=True, text=True, env=self.env)
        self.cli("init", "--default-role", "designer")
        self.register()
        self.set_mode("strict")
        report = json.loads(self.cli("enrollment-check", "--harness", "claude", "--session", UNBOUND,
                                     "--settings", str(settings)).stdout)
        command = report["hook_runtime"]["compatible_command"]
        argv = shlex.split(command)
        self.assertEqual(Path(argv[0]).name, "python3")
        self.assertEqual(argv[1], str(runtime / "pattern_buffer_claude.py"))
        self.assertEqual(argv[2:], ["--cwd", str(self.root), "enrollment-check", "--harness", "claude",
                                    "--session", UNBOUND, "--settings", str(settings)])
        # The configured hook runtime, not the queried CLI, evaluates the diagnostic command it advertised.
        payload = {"hook_event_name": "PreToolUse", "source": "startup", "cwd": str(self.root),
                   "session_id": UNBOUND, "tool_name": "Bash", "tool_input": {"command": command}}
        result = subprocess.run([sys.executable, str(runtime / "pattern_buffer_claude.py"), "hook", "--harness",
                                 "claude"], input=json.dumps(payload), capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)["hookSpecificOutput"] if result.stdout.strip() else {}
        self.assertNotIn("permissionDecision", output)


if __name__ == "__main__":
    unittest.main()
