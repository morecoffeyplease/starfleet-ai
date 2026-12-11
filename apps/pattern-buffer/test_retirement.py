"""Disposable CLI retirement checks for exact session enrollments."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import pattern_buffer as ci
from _test_support import isolate_state_home


SCRIPT = Path(__file__).with_name("pattern_buffer.py")
TARGET = "11111111-1111-4111-8111-111111111111"
SUCCESSOR = "22222222-2222-4222-8222-222222222222"
OTHER = "33333333-3333-4333-8333-333333333333"
COORDINATOR = "44444444-4444-4444-8444-444444444444"
COORDINATOR_SURFACE = "77777777-7777-4777-8777-777777777777"
COORDINATOR_WORKSPACE = "88888888-8888-4888-8888-888888888888"
TARGET_SURFACE = "99999999-9999-4999-8999-999999999999"
TARGET_WORKSPACE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
BASELINE = "541830454e7946d52570e2ec0be2c88e016950af"
NOTE = "# Working checkpoint\n\n## Current state\nDisposable retirement fixture.\n\n" \
       "## Next action\nInspect the exact result.\n\n## Decisions and uncertainty\nNone.\n\n" \
       "## Active work\nNo external work.\n\n## Evidence\nSynthetic fixture only.\n\n" \
       "## Holds and guidance\nPreserve all unrelated state.\n"


class EnrollmentRetirementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pattern-buffer-retirement-")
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
        self.source = self.home / "standing.md"
        self.source.write_text(
            "# shared\nSynthetic retirement fixture.\n"
            "# implementer\nImplement only this test.\n"
            "# orchestrator\nPreserve existing history.\n"
            "# fleet-coordinator\nCoordinate only this disposable fixture.\n"
            "# designer\nReview only this disposable fixture.\n",
            encoding="utf-8")
        self.cmux_path = self.home / "bin" / "cmux"
        self.cmux_path.parent.mkdir()
        self.cmux_path.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "if args == ['current', '--json', '--limit', '200']:\n"
            "    key = 'current'\n"
            "elif args == ['--json', '--id-format', 'uuids', 'identify']:\n"
            "    key = 'identify'\n"
            "else:\n"
            "    raise SystemExit(17)\n"
            "payload = json.loads(Path(os.environ['PB_CMUX_CURRENT']).read_text())\n"
            "sys.stdout.write(json.dumps(payload['identify'] if key == 'identify' else payload))\n",
            encoding="utf-8")
        self.cmux_path.chmod(0o700)
        self.cmux_current = self.home / "cmux-current.json"
        self.write_cmux({})
        self.env = {**os.environ, "HOME": str(self.home), "XDG_STATE_HOME": str(self.state_home),
                    "PATH": str(self.cmux_path.parent) + os.pathsep + os.environ.get("PATH", ""),
                    "PB_CMUX_CURRENT": str(self.cmux_current)}
        for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "CODEX_THREAD_ID",
                     "CMUX_AGENT_LAUNCH_KIND", "STARFLEET_CONTEXT_DISPATCH"):
            self.env.pop(name, None)
        self.cli("init")

    def cli(self, *args, caller=None, success=True, payload=None, target_root=None, process_cwd=None):
        env = dict(self.env)
        if caller:
            harness, session = caller
            env["CMUX_AGENT_LAUNCH_KIND"] = harness
            env["CLAUDE_CODE_SESSION_ID" if harness == "claude" else "CODEX_THREAD_ID"] = session
        target_root = Path(target_root or self.root)
        result = subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(target_root), *args],
                                capture_output=True, text=True, env=env,
                                cwd=str(process_cwd or target_root),
                                input=json.dumps(payload) if payload is not None else None)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def write_cmux(self, *agents, truncated=False, available=True, freshness="current", placement="local",
                   caller_surface=COORDINATOR_SURFACE, caller_workspace=COORDINATOR_WORKSPACE):
        items = []
        for value in agents:
            agent = dict(value)
            if not agent:
                continue
            cwd = agent.pop("_cwd", str(self.root))
            surface = agent.pop("_surface", COORDINATOR_SURFACE)
            workspace = agent.pop("_workspace", COORDINATOR_WORKSPACE)
            item_freshness = agent.pop("_freshness", freshness)
            item_placement = agent.pop("_placement", placement)
            items.append({"freshness": {"state": item_freshness}, "placement": {"kind": item_placement},
                          "cwd": str(cwd), "projections": [{"panel_id": surface,
                          "workspace_id": workspace}], "agents": [agent]})
        payload = {"truncated": truncated,
                   "owner_availability": {"agent_sessions": "available" if available else "unavailable"},
                   "items": items,
                   "identify": {"caller": {"surface_type": "terminal",
                                              "workspace_id": caller_workspace,
                                              "surface_id": caller_surface}}}
        self.cmux_current.write_text(json.dumps(payload), encoding="utf-8")

    def native(self, harness, session):
        return harness, session

    def enroll(self, session, role="orchestrator", harness="codex"):
        result = self.cli("session-enroll", "--harness", harness, "--session", session,
                          "--context-file", str(self.source), "--role", role,
                          caller=self.native(harness, session))
        return json.loads(result.stdout)

    def retirement_args(self, *, target=TARGET, harness="codex", enrollment_id=None,
                        operator=COORDINATOR, operator_worktree=None, mode="ordinary",
                        authorization="issue-233-approved-retirement"):
        enrollment_id = enrollment_id or self.target_enrollment["enrollment_id"]
        args = ["enrollment-retire", "--harness", harness, "--session", target,
                "--enrollment-id", enrollment_id, "--operator-harness", "codex",
                "--operator-session", operator, "--mode", mode,
                "--authorization-ref", authorization]
        if operator_worktree is not None:
            args.extend(("--operator-worktree", str(operator_worktree)))
        return args

    def setUp_bindings(self):
        self.target_enrollment = self.enroll(TARGET)
        self.coordinator_enrollment = self.enroll(COORDINATOR, role="fleet-coordinator")
        self.other_enrollment = self.enroll(OTHER, role="designer")
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})

    def enrollment_retire(self, *, target=TARGET, enrollment_id=None, mode="ordinary",
                          authorization="issue-233-approved-retirement", operator=COORDINATOR,
                          confirm_override=True, apply=None, caller=COORDINATOR, success=True):
        args = self.retirement_args(target=target, enrollment_id=enrollment_id, mode=mode,
                                    authorization=authorization, operator=operator)
        if mode == "coordinator-override" and confirm_override:
            args.append("--confirm-override")
        if apply is not None:
            args.extend(("--apply", "--plan-sha256", apply))
        return self.cli(*args, caller=("codex", caller), success=success)

    def snapshot(self, *bases):
        result = {}
        for base in bases:
            if not base.exists():
                continue
            for path in sorted(base.rglob("*")):
                info = path.lstat()
                content = path.read_bytes() if path.is_file() and not path.is_symlink() else None
                result[str(path)] = (info.st_mode, info.st_mtime_ns, content)
        return result

    def baseline_sessions(self):
        source = subprocess.run(
            ["git", "show", f"{BASELINE}:apps/pattern-buffer/pattern_buffer_sessions.py"],
            check=True, capture_output=True, text=True,
            cwd=SCRIPT.parent.parent.parent).stdout
        path = self.home / "baseline_pattern_buffer_sessions.py"
        path.write_text(source, encoding="utf-8")
        name = "pattern_buffer_sessions_baseline_233"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    def test_retirement_cli_exists(self):
        result = self.cli("enrollment-retire", "--help")
        self.assertIn("exact", result.stdout)

    def test_cross_worktree_retirement_uses_the_native_operator_store_and_target_only_writes(self):
        target_root = self.home / "target-repository"
        target_root.mkdir()
        subprocess.run(["git", "-C", str(target_root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(target_root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Target"],
                       check=True)
        target_gitdir = Path(subprocess.run(
            ["git", "-C", str(target_root), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip())
        self.cli("init", target_root=target_root)
        target = json.loads(self.cli(
            "session-enroll", "--harness", "codex", "--session", TARGET,
            "--context-file", str(self.source), "--role", "orchestrator",
            caller=("codex", TARGET), target_root=target_root).stdout)
        coordinator = self.enroll(COORDINATOR, role="fleet-coordinator")
        self.write_cmux(
            {"kind": "codex", "session_id": TARGET, "state": "ended",
             "_cwd": target_root, "_surface": TARGET_SURFACE, "_workspace": TARGET_WORKSPACE},
            {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})

        target_store = target_gitdir / "context-injector" / "session-enrollments"
        operator_store = self.gitdir / "context-injector" / "session-enrollments"
        target_before = self.snapshot(target_root / ".context-injector", target_store)
        operator_before = self.snapshot(self.root / ".context-injector", operator_store)
        args = self.retirement_args(enrollment_id=target["enrollment_id"],
                                    operator_worktree=self.root)
        planned = self.cli(*args, caller=("codex", COORDINATOR), target_root=target_root,
                           process_cwd=self.root)
        self.assertEqual(self.snapshot(target_root / ".context-injector", target_store), target_before)
        self.assertEqual(self.snapshot(self.root / ".context-injector", operator_store), operator_before)
        plan = json.loads(planned.stdout)["plan"]
        self.assertTrue(plan["decision"]["allowed"])
        self.assertEqual(plan["operator"]["root"], str(self.root))
        self.assertEqual(plan["operator"]["gitdir"], str(self.gitdir))
        self.assertEqual(plan["operator"]["surface"], COORDINATOR_SURFACE)
        self.assertEqual(plan["operator"]["workspace"], COORDINATOR_WORKSPACE)

        store = ci.auxiliary("sessions")
        request = store.RetirementRequest(
            enrollment_id=target["enrollment_id"], target_harness="codex", target_session_id=TARGET,
            operator_root=str(self.root), operator_gitdir=str(self.gitdir),
            operator_harness="codex", operator_session_id=COORDINATOR,
            operator_surface=COORDINATOR_SURFACE, operator_workspace=COORDINATOR_WORKSPACE,
            mode="ordinary", authorization_ref="issue-233-approved-retirement", override_confirmed=False)
        request = store._retirement_request(request)
        with mock.patch.object(store, "_write_registry", side_effect=OSError("simulated target interruption")):
            with self.assertRaisesRegex(OSError, "simulated target interruption"):
                store.apply_retirement(target_root, target_gitdir, request, plan["plan_sha256"],
                                       proof_reader=lambda: plan["proofs"])
        journal_path = target_store / "retirement-journals" / f"{target['enrollment_id']}.json"
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        self.assertEqual(journal["request"]["operator_root"], str(self.root))
        self.assertEqual(journal["request"]["operator_gitdir"], str(self.gitdir))
        applied = self.cli(*args, "--apply", "--plan-sha256", plan["plan_sha256"],
                           caller=("codex", COORDINATOR), target_root=target_root,
                           process_cwd=self.root)
        receipt = json.loads(applied.stdout)["receipt"]
        self.assertEqual(receipt["operator"]["root"], str(self.root))
        self.assertEqual(receipt["operator"]["gitdir"], str(self.gitdir))
        self.assertEqual(receipt["target"]["root"], str(target_root))
        self.assertEqual(receipt["target"]["gitdir"], str(target_gitdir))
        self.assertFalse(journal_path.exists())
        self.assertEqual(self.snapshot(self.root / ".context-injector", operator_store), operator_before)
        self.assertNotEqual(self.snapshot(target_root / ".context-injector", target_store), target_before)
        self.assertEqual(coordinator["role"], "fleet-coordinator")
        self.root.rename(self.home / "coordinator-worktree-removed")
        retired = self.cli("enrollment-status", "--harness", "codex", "--session", TARGET,
                           target_root=target_root, process_cwd=target_root)
        self.assertEqual(json.loads(retired.stdout)["state"], "retired")

    def test_cross_worktree_retirement_rejects_spoofed_caller_and_caller_cwd_mismatch(self):
        target_root = self.home / "target-repository"
        target_root.mkdir()
        subprocess.run(["git", "-C", str(target_root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(target_root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Target"],
                       check=True)
        target_gitdir = Path(subprocess.run(
            ["git", "-C", str(target_root), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip())
        self.cli("init", target_root=target_root)
        target = json.loads(self.cli(
            "session-enroll", "--harness", "codex", "--session", TARGET,
            "--context-file", str(self.source), "--role", "orchestrator",
            caller=("codex", TARGET), target_root=target_root).stdout)
        self.enroll(COORDINATOR, role="fleet-coordinator")
        args = self.retirement_args(enrollment_id=target["enrollment_id"],
                                    operator_worktree=self.root)
        target_store = target_gitdir / "context-injector" / "session-enrollments"
        before = self.snapshot(target_root / ".context-injector", target_store)

        self.write_cmux(
            {"kind": "codex", "session_id": TARGET, "state": "ended",
             "_cwd": target_root, "_surface": TARGET_SURFACE, "_workspace": TARGET_WORKSPACE},
            {"kind": "codex", "session_id": OTHER, "state": "idle"})
        spoofed = self.cli(*args, caller=("codex", COORDINATOR), target_root=target_root,
                           process_cwd=self.root, success=False)
        self.assertIn("CMUX", spoofed.stderr)
        self.assertEqual(self.snapshot(target_root / ".context-injector", target_store), before)

        self.write_cmux(
            {"kind": "codex", "session_id": TARGET, "state": "ended",
             "_cwd": target_root, "_surface": TARGET_SURFACE, "_workspace": TARGET_WORKSPACE},
            {"kind": "codex", "session_id": COORDINATOR, "state": "idle", "_cwd": target_root})
        mismatch = self.cli(*args, caller=("codex", COORDINATOR), target_root=target_root,
                            process_cwd=self.root, success=False)
        self.assertIn("worktree", mismatch.stderr.lower())
        self.assertEqual(self.snapshot(target_root / ".context-injector", target_store), before)

    def test_target_terminal_worktree_mismatch_vetoes_even_coordinator_override(self):
        self.setUp_bindings()
        other_root = self.home / "other-repository"
        other_root.mkdir()
        subprocess.run(["git", "-C", str(other_root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(other_root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Other"],
                       check=True)
        self.write_cmux(
            {"kind": "codex", "session_id": TARGET, "state": "ended", "_cwd": other_root},
            {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        args = self.retirement_args(mode="coordinator-override") + ["--confirm-override"]
        result = self.cli(*args, caller=("codex", COORDINATOR), success=False)
        self.assertIn("identity mismatch", result.stderr.lower())

    def test_proof_backed_retirement_preserves_history_checkpoint_and_other_enrollments(self):
        original = self.enroll(TARGET)
        release = self.cli(
            "enrollment-release", "--harness", "codex", "--session", TARGET,
            "--enrollment-id", original["enrollment_id"], "--next-harness", "codex",
            "--next-session", SUCCESSOR, "--evidence", "synthetic predecessor release",
            caller=("codex", TARGET))
        self.assertEqual(release.returncode, 0, release.stderr)
        checkpoint_note = self.home / "successor-checkpoint.md"
        checkpoint_note.write_text(NOTE, encoding="utf-8")
        adopted = self.cli(
            "enrollment-adopt", "--harness", "codex", "--session", SUCCESSOR,
            "--enrollment-id", original["enrollment_id"], "--context-file", str(self.source),
            "--checkpoint-file", str(checkpoint_note), "--evidence", "synthetic successor adoption",
            caller=("codex", SUCCESSOR))
        self.assertEqual(adopted.returncode, 0, adopted.stderr)
        self.target_enrollment = json.loads(adopted.stdout)["enrollment"]
        self.coordinator_enrollment = self.enroll(COORDINATOR, role="fleet-coordinator")
        self.other_enrollment = self.enroll(OTHER, role="designer")
        self.cli("checkpoint-init", "--harness", "codex", "--session", SUCCESSOR,
                 "--compact-at", "95", caller=("codex", SUCCESSOR))
        self.default = self.root / ".context-injector" / "context.md"
        self.default.write_text(
            "# shared\nDEFAULT_MISSION must not reach the retired identity.\n"
            "# implementer\nImplement only this task.\n# orchestrator\nPreserve the human hold.\n",
            encoding="utf-8")
        self.write_cmux({"kind": "codex", "session_id": SUCCESSOR, "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})

        checkpoint_state = next((self.gitdir / "context-injector" / "checkpoints").glob("*/state.json"))
        checkpoint_before = checkpoint_state.read_bytes()
        target_session_file = self.root / ".context-injector" / "sessions" / f"codex-{SUCCESSOR}.md"
        target_session_before = target_session_file.read_bytes()
        registry_path = self.gitdir / "context-injector" / "session-enrollments" / "registry.json"
        registry_before = json.loads(registry_path.read_text(encoding="utf-8"))
        other_record_before = registry_before["enrollments"][self.other_enrollment["enrollment_id"]]
        other_marker = ci.auxiliary("sessions")._marker_path(
            self.gitdir / "context-injector" / "session-enrollments", "codex", OTHER)
        other_marker_before = other_marker.read_bytes()
        default_before = self.default.read_bytes()
        before_plan = self.snapshot(self.root / ".context-injector", self.gitdir / "context-injector")

        args = self.retirement_args(target=SUCCESSOR, enrollment_id=original["enrollment_id"])
        plan_result = self.cli(*args, caller=("codex", COORDINATOR))
        self.assertEqual(self.snapshot(self.root / ".context-injector", self.gitdir / "context-injector"),
                         before_plan)
        plan = json.loads(plan_result.stdout)["plan"]
        self.assertTrue(plan["decision"]["allowed"])
        self.assertEqual(plan["proofs"]["native_terminal"]["status"], "ended")
        self.assertEqual(plan["proofs"]["checkpoint_timers"]["status"], "no-producer")
        self.assertTrue(plan["proofs"]["checkpoint_timers"]["complete"])

        applied = self.enrollment_retire(target=SUCCESSOR, enrollment_id=original["enrollment_id"],
                                         apply=plan["plan_sha256"])
        first = json.loads(applied.stdout)
        self.assertEqual(first["state"], "retired")
        self.assertEqual(first["receipt"]["authorization"]["reference"],
                         "issue-233-approved-retirement")
        self.assertEqual(first["receipt"]["findings"]["native_terminal"]["status"], "ended")
        self.assertEqual(first["receipt"]["findings"]["checkpoint_timers"]["status"], "no-producer")
        repeated = self.enrollment_retire(target=SUCCESSOR, enrollment_id=original["enrollment_id"],
                                          apply=plan["plan_sha256"])
        self.assertEqual(json.loads(repeated.stdout)["receipt"], first["receipt"])

        status = json.loads(self.cli("enrollment-status", "--harness", "codex",
                                     "--session", SUCCESSOR).stdout)
        self.assertEqual(status["state"], "retired")
        self.assertEqual(status["retirement"], first["receipt"])
        registry_after = json.loads(registry_path.read_text(encoding="utf-8"))
        record = registry_after["enrollments"][original["enrollment_id"]]
        self.assertEqual(record["active_identity"],
                         {"root": str(self.root), "harness": "codex", "session_id": SUCCESSOR})
        self.assertIsNone(record["pending_successor"])
        self.assertEqual([binding["state"] for binding in record["bindings"]], ["retired", "active"])
        self.assertEqual(record["bindings"][0]["successor"]["session_id"], SUCCESSOR)
        self.assertEqual([event["action"] for event in record["events"]],
                         ["enrolled", "released", "adopted", "retired"])
        self.assertEqual(record["retirement"], first["receipt"])
        self.assertEqual(registry_after["enrollments"][self.other_enrollment["enrollment_id"]],
                         other_record_before)
        self.assertEqual(other_marker.read_bytes(), other_marker_before)
        self.assertEqual(checkpoint_state.read_bytes(), checkpoint_before)
        self.assertEqual(target_session_file.read_bytes(), target_session_before)
        self.assertEqual(self.default.read_bytes(), default_before)
        target_marker = ci.auxiliary("sessions")._marker_path(
            self.gitdir / "context-injector" / "session-enrollments", "codex", SUCCESSOR)
        marker_after = json.loads(target_marker.read_text(encoding="utf-8"))
        self.assertEqual(marker_after["state"], "retired")
        self.assertEqual(marker_after["retirement_id"], first["receipt"]["retirement_id"])

        baseline = self.baseline_sessions()
        baseline._validate_registry(registry_after, self.root, self.gitdir)
        self.assertEqual(baseline.lookup_readonly(self.root, self.gitdir, "codex", OTHER).state, "active")
        with self.assertRaisesRegex(ValueError, "marker"):
            baseline.lookup_readonly(self.root, self.gitdir, "codex", SUCCESSOR)

        alarm = self.cli("hook", "--harness", "codex", caller=("codex", SUCCESSOR), payload={
            "hook_event_name": "SessionStart", "source": "startup", "cwd": str(self.root),
            "session_id": SUCCESSOR})
        self.assertIn("STOP:", alarm.stdout)
        self.assertNotIn("DEFAULT_MISSION", alarm.stdout)

    def test_ordinary_retirement_refuses_adverse_or_unavailable_native_proof(self):
        self.setUp_bindings()
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "working"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        args = self.retirement_args()
        plan_result = self.cli(*args, caller=("codex", COORDINATOR))
        plan = json.loads(plan_result.stdout)["plan"]
        self.assertFalse(plan["decision"]["allowed"])
        self.assertEqual(plan["proofs"]["native_terminal"]["status"], "active")
        registry_path = self.gitdir / "context-injector" / "session-enrollments" / "registry.json"
        before_apply = registry_path.read_bytes()
        self.enrollment_retire(apply=plan["plan_sha256"], success=False)
        self.assertEqual(registry_path.read_bytes(), before_apply)
        active = json.loads(self.cli("enrollment-status", "--harness", "codex", "--session", TARGET).stdout)
        self.assertEqual(active["state"], "active")

        self.write_cmux({"kind": "codex", "session_id": COORDINATOR, "state": "idle"}, truncated=True)
        truncated = self.cli(*args, caller=("codex", COORDINATOR), success=False)
        self.assertIn("incomplete", truncated.stderr.lower())

        self.write_cmux({"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        absent = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        self.assertEqual(absent["proofs"]["native_terminal"]["status"], "unavailable")
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "ended",
                         "_freshness": "stale"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        stale = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        self.assertFalse(stale["decision"]["allowed"])
        self.assertEqual(stale["proofs"]["native_terminal"]["status"], "unavailable")
        self.write_cmux({"pid": 44, "process_state": "dead"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        dead_pid = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        self.assertFalse(dead_pid["decision"]["allowed"])
        self.assertEqual(dead_pid["proofs"]["native_terminal"]["status"], "unavailable")

        self.cli("checkpoint-init", "--harness", "codex", "--session", TARGET,
                 "--compact-at", "95", caller=("codex", TARGET))
        checkpoint_state = ci.checkpoints()._state_path(self.gitdir, "codex", TARGET)
        state = json.loads(checkpoint_state.read_text(encoding="utf-8"))
        state["idle_timer"] = {"continuation_body": "PRIVATE_CODEX_TIMER_BODY"}
        checkpoint_state.write_text(json.dumps(state), encoding="utf-8")
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        unexpected_metadata = self.cli(*args, caller=("codex", COORDINATOR)).stdout
        timer_finding = json.loads(unexpected_metadata)["plan"]["proofs"]["checkpoint_timers"]
        self.assertEqual(timer_finding["status"], "unexpected-metadata")
        self.assertFalse(timer_finding["complete"])
        self.assertNotIn("PRIVATE_CODEX_TIMER_BODY", unexpected_metadata)

    def test_claude_timer_metadata_is_reported_without_bodies_and_never_counts_as_complete(self):
        target = self.enroll(TARGET, harness="claude")
        self.coordinator_enrollment = self.enroll(COORDINATOR, role="fleet-coordinator")
        self.cli("checkpoint-init", "--harness", "claude", "--session", TARGET,
                 "--compact-at", "60", caller=("claude", TARGET))
        checkpoint_state = next((self.gitdir / "context-injector" / "checkpoints").glob("*/state.json"))
        state = json.loads(checkpoint_state.read_text(encoding="utf-8"))
        state["idle_timer"] = {"status": "uncertain", "timer_id": "timer-23", "request_id": "request-23",
                               "pending_request_id": "pending-23", "reconciled_request_id": "reconciled-23",
                               "continuation_body": "PRIVATE_CONTINUATION_BODY"}
        checkpoint_state.write_text(json.dumps(state), encoding="utf-8")
        self.write_cmux({"kind": "claude", "session_id": TARGET, "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})

        args = self.retirement_args(harness="claude", enrollment_id=target["enrollment_id"])
        result = self.cli(*args, caller=("codex", COORDINATOR))
        self.assertNotIn("PRIVATE_CONTINUATION_BODY", result.stdout)
        proof = json.loads(result.stdout)["plan"]["proofs"]["checkpoint_timers"]
        self.assertFalse(proof["complete"])
        self.assertEqual(proof["status"], "unavailable")
        self.assertEqual(proof["saved_timer"], {
            "status": "uncertain", "timer_id": "timer-23", "request_id": "request-23",
            "pending_request_id": "pending-23", "reconciled_request_id": "reconciled-23",
            "redacted_extra_fields": True})
        self.assertFalse(json.loads(result.stdout)["plan"]["decision"]["allowed"])

    def test_coordinator_override_requires_exact_caller_and_scoped_authorization(self):
        self.setUp_bindings()
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "working"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        base = self.retirement_args(mode="coordinator-override")
        missing_reference = [item for item in base]
        index = missing_reference.index("--authorization-ref")
        missing_reference[index:index + 2] = []
        self.cli(*missing_reference, "--confirm-override", caller=("codex", COORDINATOR), success=False)
        self.enrollment_retire(mode="coordinator-override", confirm_override=False,
                               success=False)
        self.enrollment_retire(mode="coordinator-override", operator=OTHER,
                               caller=COORDINATOR, success=False)
        self.enrollment_retire(mode="coordinator-override", operator=OTHER,
                               caller=OTHER, success=False)

        plan_result = self.enrollment_retire(mode="coordinator-override")
        plan = json.loads(plan_result.stdout)["plan"]
        self.assertTrue(plan["decision"]["allowed"])
        self.assertEqual(plan["mode"], "coordinator-override")
        self.assertFalse(plan["proofs"]["native_terminal"]["status"] == "ended")
        mismatched_authority = self.retirement_args(
            mode="coordinator-override", authorization="different-scoped-approval")
        mismatched_authority.extend(("--confirm-override", "--apply", "--plan-sha256", plan["plan_sha256"]))
        self.cli(*mismatched_authority, caller=("codex", COORDINATOR), success=False)
        applied = self.enrollment_retire(mode="coordinator-override", apply=plan["plan_sha256"])
        self.assertEqual(json.loads(applied.stdout)["state"], "retired")

    def test_native_identity_mismatch_and_conflicting_transition_veto_override(self):
        self.setUp_bindings()
        self.write_cmux({"kind": "claude", "session_id": TARGET, "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        args = self.retirement_args(mode="coordinator-override") + ["--confirm-override"]
        mismatched = self.cli(*args, caller=("codex", COORDINATOR), success=False)
        self.assertIn("identity mismatch", mismatched.stderr.lower())
        self.write_cmux({"kind": "claude", "session_id": TARGET, "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"},
                       truncated=True, available=False)
        incomplete_mismatch = self.cli(*args, caller=("codex", COORDINATOR), success=False)
        self.assertIn("incomplete", incomplete_mismatch.stderr.lower())

        transition_target = "55555555-5555-4555-8555-555555555555"
        transition_successor = "66666666-6666-4666-8666-666666666666"
        transitioned = self.enroll(transition_target)
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "ended"},
                       {"kind": "codex", "session_id": transition_target, "state": "working"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        self.cli("enrollment-release", "--harness", "codex", "--session", transition_target,
                 "--enrollment-id", transitioned["enrollment_id"], "--next-harness", "codex",
                 "--next-session", transition_successor,
                 "--evidence", "synthetic transition", caller=("codex", transition_target))
        transition_args = self.retirement_args(target=transition_target, enrollment_id=transitioned["enrollment_id"],
                                               mode="coordinator-override") + ["--confirm-override"]
        conflict = self.cli(*transition_args, caller=("codex", COORDINATOR), success=False)
        self.assertIn("transition", conflict.stderr.lower())

    def test_changed_preimage_vetoes_apply_after_a_read_only_plan(self):
        self.setUp_bindings()
        args = self.retirement_args()
        plan = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        self.enroll("55555555-5555-4555-8555-555555555555", role="implementer")
        stale = self.enrollment_retire(apply=plan["plan_sha256"], success=False)
        self.assertIn("preimage", stale.stderr.lower())
        active = json.loads(self.cli("enrollment-status", "--harness", "codex", "--session", TARGET).stdout)
        self.assertEqual(active["state"], "active")

    def test_interrupted_marker_write_recovers_with_the_same_plan_and_receipt(self):
        self.setUp_bindings()
        args = self.retirement_args()
        plan = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        store = ci.auxiliary("sessions")
        request = store.RetirementRequest(
            enrollment_id=self.target_enrollment["enrollment_id"], target_harness="codex",
            target_session_id=TARGET, operator_root=str(self.root), operator_gitdir=str(self.gitdir),
            operator_harness="codex", operator_session_id=COORDINATOR,
            operator_surface=COORDINATOR_SURFACE, operator_workspace=COORDINATOR_WORKSPACE,
            mode="ordinary", authorization_ref="issue-233-approved-retirement", override_confirmed=False)
        with mock.patch.object(store, "_write_registry", side_effect=OSError("simulated interruption")):
            with self.assertRaisesRegex(OSError, "simulated interruption"):
                store.apply_retirement(self.root, self.gitdir, request, plan["plan_sha256"],
                                       proof_reader=lambda: plan["proofs"])
        recovered = self.enrollment_retire(apply=plan["plan_sha256"])
        self.assertEqual(json.loads(recovered.stdout)["state"], "retired")
        self.assertEqual(json.loads(recovered.stdout)["receipt"]["plan_sha256"], plan["plan_sha256"])
        journal_dir = self.gitdir / "context-injector" / "session-enrollments" / "retirement-journals"
        self.assertEqual(list(journal_dir.glob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
