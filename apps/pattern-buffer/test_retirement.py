"""Disposable CLI retirement checks for exact session enrollments."""

import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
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

    def cli(self, *args, caller=None, success=True, payload=None, target_root=None, process_cwd=None,
            extra_env=None):
        env = dict(self.env)
        env.update(extra_env or {})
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

    def test_installed_disposable_upgrade_exposes_retirement_and_reads_old_enrollments(self):
        repository = SCRIPT.parent.parent.parent
        archive = subprocess.run(["git", "archive", "--format=tar", BASELINE, "apps/pattern-buffer"],
                                 check=True, capture_output=True, cwd=repository).stdout
        baseline = self.home / "baseline-source"
        baseline.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as bundle:
            for entry in bundle.getmembers():
                if entry.name in ("apps", "apps/pattern-buffer"):
                    continue
                relative = Path(entry.name).relative_to("apps/pattern-buffer")
                destination = baseline / relative
                if entry.isdir():
                    destination.mkdir(parents=True, exist_ok=True)
                elif entry.isfile():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    source = bundle.extractfile(entry)
                    destination.write_bytes(source.read())

        runtime = self.home / "runtime"
        settings = self.home / "codex-settings.json"
        old_cli = baseline / "pattern_buffer.py"
        installed = runtime / "pattern_buffer.py"
        upgrade_root = self.home / "upgrade-repository"
        upgrade_root.mkdir()
        subprocess.run(["git", "-C", str(upgrade_root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(upgrade_root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Upgrade"],
                       check=True)

        def run(script, *args, caller=None, success=True):
            env = dict(self.env)
            if caller:
                env["CMUX_AGENT_LAUNCH_KIND"] = caller[0]
                env["CODEX_THREAD_ID" if caller[0] == "codex" else "CLAUDE_CODE_SESSION_ID"] = caller[1]
            result = subprocess.run([sys.executable, str(script), *args], capture_output=True,
                                    text=True, env=env, cwd=upgrade_root)
            if success:
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            else:
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            return result

        old_install = run(old_cli, "install", "--harness", "codex", "--settings", str(settings),
                          "--runtime-dir", str(runtime))
        self.assertIn("Runtime:", old_install.stdout)
        run(installed, "--cwd", str(upgrade_root), "init")
        enrolled = json.loads(run(installed, "--cwd", str(upgrade_root), "session-enroll",
                                  "--harness", "codex", "--session", TARGET,
                                  "--context-file", str(self.source), "--role", "orchestrator",
                                  caller=("codex", TARGET)).stdout)
        coordinator = json.loads(run(installed, "--cwd", str(upgrade_root), "session-enroll",
                                     "--harness", "codex", "--session", COORDINATOR,
                                     "--context-file", str(self.source), "--role", "fleet-coordinator",
                                     caller=("codex", COORDINATOR)).stdout)
        before = json.loads(run(installed, "--cwd", str(upgrade_root), "enrollment-status",
                                "--harness", "codex", "--session", TARGET).stdout)
        self.assertEqual(before["state"], "active")

        upgraded = run(SCRIPT, "install", "--harness", "codex", "--settings", str(settings),
                       "--runtime-dir", str(runtime))
        self.assertIn("Runtime:", upgraded.stdout)
        self.assertLessEqual(installed.stat().st_size, 256 * 1024)
        self.assertLessEqual((runtime / "pattern_buffer_sessions.py").stat().st_size, 256 * 1024)
        self.assertLessEqual((runtime / "guide.md").stat().st_size, 32 * 1024)

        visible = run(installed, "--help")
        self.assertIn("enrollment-retire", visible.stdout)
        exact_help = run(installed, "--cwd", str(upgrade_root), "enrollment-retire", "--help")
        self.assertIn("--confirm-override", exact_help.stdout)
        after = json.loads(run(installed, "--cwd", str(upgrade_root), "enrollment-status",
                               "--harness", "codex", "--session", TARGET).stdout)
        self.assertEqual(after["state"], "active")
        self.assertEqual(after["enrollment_id"], enrolled["enrollment_id"])
        coordinator_after = json.loads(run(installed, "--cwd", str(upgrade_root), "enrollment-status",
                                           "--harness", "codex", "--session", COORDINATOR).stdout)
        self.assertEqual(coordinator_after["state"], "active")
        self.assertEqual(coordinator_after["enrollment_id"], coordinator["enrollment_id"])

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
        marker_path = store._marker_path(target_store, "codex", TARGET)
        atomic_write = store._atomic_write

        def interrupted_atomic_write(path, data):
            atomic_write(path, data)
            if Path(path) == marker_path:
                raise OSError("simulated interruption after atomic marker write")

        with mock.patch.object(store, "_atomic_write", side_effect=interrupted_atomic_write):
            with self.assertRaisesRegex(OSError, "after atomic marker write"):
                store.apply_retirement(target_root, target_gitdir, request, plan["plan_sha256"],
                                       proof_reader=lambda: plan["proofs"])
        self.assertEqual(json.loads(marker_path.read_text(encoding="utf-8"))["state"], "retired")
        applied = self.cli(*args, "--apply", "--plan-sha256", plan["plan_sha256"],
                           caller=("codex", COORDINATOR), target_root=target_root,
                           process_cwd=self.root)
        receipt = json.loads(applied.stdout)["receipt"]
        self.assertEqual(receipt["operator"]["root"], str(self.root))
        self.assertEqual(receipt["operator"]["gitdir"], str(self.gitdir))
        self.assertEqual(receipt["target"]["root"], str(target_root))
        self.assertEqual(receipt["target"]["gitdir"], str(target_gitdir))
        self.assertFalse((target_store / "retirement-journals").exists())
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
        registry_before_bytes = registry_path.read_bytes()
        registry_before = json.loads(registry_before_bytes)
        other_record_before = registry_before["enrollments"][self.other_enrollment["enrollment_id"]]
        target_record_before = registry_before["enrollments"][original["enrollment_id"]]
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
                         ["enrolled", "released", "adopted"])
        self.assertEqual(record, target_record_before)
        self.assertEqual(registry_path.read_bytes(), registry_before_bytes)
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
        self.assertEqual(marker_after["retirement_receipt"], first["receipt"])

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

    def test_valid_retirement_receipt_releases_role_and_invalid_receipt_fails_closed(self):
        self.cli("init", "--default-role", "orchestrator")
        owner = self.enroll(TARGET, role="orchestrator")
        self.target_enrollment = owner
        self.enroll(COORDINATOR, role="fleet-coordinator")
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "ended"},
                        {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})

        owner_before = json.loads(self.cli("enrollment-status", "--harness", "codex",
                                           "--session", TARGET).stdout)
        active_check = json.loads(self.cli("enrollment-check", "--harness", "codex",
                                           "--session", OTHER).stdout)
        active_actions = " ".join(active_check["next_actions"])
        self.assertIn(owner["enrollment_id"], active_actions)
        self.assertNotIn("enrollment-initialize", active_actions)
        active_refused = self.cli("enrollment-initialize", "--harness", "codex", "--session", OTHER,
                                  caller=("codex", OTHER), success=False)
        self.assertIn("already held by another enrollment", active_refused.stderr)

        plan = json.loads(self.enrollment_retire(caller=COORDINATOR).stdout)["plan"]
        applied = json.loads(self.enrollment_retire(apply=plan["plan_sha256"],
                                                    caller=COORDINATOR).stdout)
        self.assertEqual(applied["state"], "retired")
        owner_after = json.loads(self.cli("enrollment-status", "--harness", "codex",
                                          "--session", TARGET).stdout)
        self.assertEqual(owner_after["state"], "retired")
        self.assertEqual(owner_after["enrollment_id"], owner["enrollment_id"])
        self.assertEqual(owner_after["history"], owner_before["history"])

        retired_check = json.loads(self.cli("enrollment-check", "--harness", "codex",
                                            "--session", OTHER).stdout)
        self.assertTrue(any("enrollment-initialize" in action
                            for action in retired_check["next_actions"]))
        initialized = json.loads(self.cli("enrollment-initialize", "--harness", "codex",
                                          "--session", OTHER, caller=("codex", OTHER)).stdout)
        self.assertEqual(initialized["state"], "initialized")
        self.assertEqual(initialized["enrollment"]["role"], "orchestrator")

        store = ci.auxiliary("sessions")
        marker_path = store._marker_path(store._meta_path(self.gitdir), "codex", TARGET)
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        marker["retirement_receipt"]["target"]["session_id"] = OTHER
        marker_path.write_text(json.dumps(marker), encoding="utf-8")
        later = "55555555-5555-4555-8555-555555555555"
        invalid_check = json.loads(self.cli("enrollment-check", "--harness", "codex",
                                            "--session", later).stdout)
        invalid_action = " ".join(invalid_check["next_actions"])
        self.assertIn("seat could not be checked", invalid_action)
        self.assertIn("retirement receipt targets another binding", invalid_action)
        invalid_initialize = self.cli("enrollment-initialize", "--harness", "codex",
                                      "--session", later, caller=("codex", later), success=False)
        self.assertIn("retirement receipt targets another binding", invalid_initialize.stderr)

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
        result = json.loads(applied.stdout)
        self.assertEqual(result["state"], "retired")
        self.assertEqual(result["receipt"]["authorization"]["reference"],
                         "issue-233-approved-retirement")
        self.assertTrue(result["receipt"]["authorization"]["override_confirmed"])
        self.assertEqual(result["receipt"]["findings"], plan["proofs"])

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

    def test_unrelated_registry_write_does_not_veto_retirement(self):
        self.setUp_bindings()
        args = self.retirement_args()
        plan = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        other = self.enroll("55555555-5555-4555-8555-555555555555", role="implementer")
        result = self.enrollment_retire(apply=plan["plan_sha256"])
        self.assertEqual(json.loads(result.stdout)["state"], "retired")
        retired = json.loads(self.cli("enrollment-status", "--harness", "codex", "--session", TARGET).stdout)
        self.assertEqual(retired["state"], "retired")
        preserved = json.loads(self.cli("enrollment-status", "--harness", "codex",
                                        "--session", "55555555-5555-4555-8555-555555555555").stdout)
        self.assertEqual(preserved["enrollment_id"], other["enrollment_id"])
        self.assertEqual(preserved["state"], "active")

    def test_pending_successor_marker_vetoes_stale_retirement_plan(self):
        self.setUp_bindings()
        args = self.retirement_args()
        plan = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        store = ci.auxiliary("sessions")
        write_marker = store._write_marker
        successor = "55555555-5555-4555-8555-555555555555"

        def interrupted_release(meta, enrollment_id, identity, state, role, digest=None, **kwargs):
            write_marker(meta, enrollment_id, identity, state, role, digest, **kwargs)
            if identity["session_id"] == successor and state == "pending":
                raise OSError("simulated release interruption after pending marker")

        with mock.patch.object(store, "_write_marker", side_effect=interrupted_release):
            with self.assertRaisesRegex(OSError, "pending marker"):
                store.release(self.root, self.gitdir, self.target_enrollment["enrollment_id"],
                              "codex", TARGET, "codex", successor,
                              "synthetic successor handoff", timers_safe=True)
        pending_marker = store._read_marker(
            store._meta_path(self.gitdir), "codex", successor)
        self.assertEqual(pending_marker["state"], "pending")
        self.enrollment_retire(apply=plan["plan_sha256"], success=False)
        active = json.loads(self.cli("enrollment-status", "--harness", "codex", "--session", TARGET).stdout)
        self.assertEqual(active["state"], "active")
        self.assertEqual(pending_marker, store._read_marker(store._meta_path(self.gitdir), "codex", successor))

    def test_retirement_refreshes_proof_before_marker_write_and_retry(self):
        self.setUp_bindings()
        args = self.retirement_args()
        plan = json.loads(self.cli(*args, caller=("codex", COORDINATOR)).stdout)["plan"]
        store = ci.auxiliary("sessions")
        request = store._retirement_request(store.RetirementRequest(
            enrollment_id=self.target_enrollment["enrollment_id"], target_harness="codex",
            target_session_id=TARGET, operator_root=str(self.root), operator_gitdir=str(self.gitdir),
            operator_harness="codex", operator_session_id=COORDINATOR,
            operator_surface=COORDINATOR_SURFACE, operator_workspace=COORDINATOR_WORKSPACE,
            mode="ordinary", authorization_ref="issue-233-approved-retirement", override_confirmed=False))
        marker_path = store._marker_path(store._meta_path(self.gitdir), "codex", TARGET)
        atomic_write = store._atomic_write

        changed_proofs = json.loads(json.dumps(plan["proofs"]))
        changed_proofs["native_terminal"]["observed_state"] = "working"
        proof_reads = 0

        def change_proof_before_write():
            nonlocal proof_reads
            proof_reads += 1
            return plan["proofs"] if proof_reads == 1 else changed_proofs

        with mock.patch.object(store, "_atomic_write", wraps=atomic_write) as write_marker:
            with self.assertRaisesRegex(ValueError, "evidence changed before marker publication"):
                store.apply_retirement(self.root, self.gitdir, request, plan["plan_sha256"],
                                       proof_reader=change_proof_before_write)
        self.assertEqual(proof_reads, 2)
        write_marker.assert_not_called()
        self.assertEqual(store._read_marker(store._meta_path(self.gitdir), "codex", TARGET)["state"],
                         "active")

        def fail_before_marker(path, data):
            if Path(path) == marker_path:
                raise OSError("simulated pre-write interruption")
            return atomic_write(path, data)

        with mock.patch.object(store, "_atomic_write", side_effect=fail_before_marker):
            with self.assertRaisesRegex(OSError, "pre-write interruption"):
                store.apply_retirement(self.root, self.gitdir, request, plan["plan_sha256"],
                                       proof_reader=lambda: plan["proofs"])
        self.write_cmux({"kind": "codex", "session_id": TARGET, "state": "working"},
                        {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        self.enrollment_retire(apply=plan["plan_sha256"], success=False)
        marker = store._read_marker(store._meta_path(self.gitdir), "codex", TARGET)
        self.assertEqual(marker["state"], "active")
        self.assertNotIn("retirement_receipt", marker)

    def test_retirement_git_resolution_ignores_environment_redirection(self):
        self.setUp_bindings()
        redirected = self.home / "redirected-repository"
        redirected.mkdir()
        subprocess.run(["git", "-C", str(redirected), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(redirected), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Redirected"],
                       check=True)
        args = self.retirement_args()
        result = self.cli(*args, caller=("codex", COORDINATOR), extra_env={
            "GIT_DIR": str(redirected / ".git"), "GIT_WORK_TREE": str(redirected),
            "GIT_COMMON_DIR": str(redirected / ".git")})
        plan = json.loads(result.stdout)["plan"]
        self.assertEqual(plan["target"]["root"], str(self.root))
        self.assertEqual(plan["target"]["gitdir"], str(self.gitdir))

    def test_uuid_case_and_checkpoint_identity_mismatch_veto_override(self):
        mixed_target = "abcdefab-1234-4abc-8def-0123456789ab"
        enrollment = self.enroll(mixed_target)
        self.coordinator_enrollment = self.enroll(COORDINATOR, role="fleet-coordinator")
        self.write_cmux({"kind": "claude", "session_id": mixed_target.upper(), "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        for mode in ("ordinary", "coordinator-override"):
            args = self.retirement_args(target=mixed_target, enrollment_id=enrollment["enrollment_id"], mode=mode)
            if mode == "coordinator-override":
                args.append("--confirm-override")
            mismatch = self.cli(*args, caller=("codex", COORDINATOR), success=False)
            self.assertIn("identity mismatch", mismatch.stderr.lower())

        self.cli("checkpoint-init", "--harness", "codex", "--session", mixed_target,
                 "--compact-at", "95", caller=("codex", mixed_target))
        checkpoint = ci.checkpoints()._state_path(self.gitdir, "codex", mixed_target)
        state = json.loads(checkpoint.read_text(encoding="utf-8"))
        state["identity"]["root"] = str(self.home / "different-worktree")
        checkpoint.write_text(json.dumps(state), encoding="utf-8")
        self.write_cmux({"kind": "codex", "session_id": mixed_target, "state": "ended"},
                       {"kind": "codex", "session_id": COORDINATOR, "state": "idle"})
        for mode in ("ordinary", "coordinator-override"):
            args = self.retirement_args(target=mixed_target, enrollment_id=enrollment["enrollment_id"], mode=mode)
            if mode == "coordinator-override":
                args.append("--confirm-override")
            mismatch = self.cli(*args, caller=("codex", COORDINATOR), success=False)
            self.assertIn("checkpoint identity mismatch", mismatch.stderr.lower())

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
        marker_path = store._marker_path(store._meta_path(self.gitdir), "codex", TARGET)
        atomic_write = store._atomic_write

        def interrupted_atomic_write(path, data):
            atomic_write(path, data)
            if Path(path) == marker_path:
                raise OSError("simulated interruption after marker write")

        with mock.patch.object(store, "_atomic_write", side_effect=interrupted_atomic_write):
            with self.assertRaisesRegex(OSError, "simulated interruption"):
                store.apply_retirement(self.root, self.gitdir, request, plan["plan_sha256"],
                                       proof_reader=lambda: plan["proofs"])
        recovered = self.enrollment_retire(apply=plan["plan_sha256"])
        self.assertEqual(json.loads(recovered.stdout)["state"], "retired")
        self.assertEqual(json.loads(recovered.stdout)["receipt"]["plan_sha256"], plan["plan_sha256"])
        journal_dir = self.gitdir / "context-injector" / "session-enrollments" / "retirement-journals"
        self.assertFalse(journal_dir.exists())


if __name__ == "__main__":
    unittest.main()
