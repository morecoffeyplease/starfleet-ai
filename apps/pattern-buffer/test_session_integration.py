"""Exercise session isolation and blocking alarms through the installed CLI/hook path."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from test_checkpoints import NOTE
from _test_support import isolate_state_home


SCRIPT = Path(__file__).with_name("pattern_buffer.py")


class SessionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.state_home = isolate_state_home(self)
        self.root = self.home / "repo"
        self.root.mkdir()
        self.session = str(uuid.uuid4())
        self.other = str(uuid.uuid4())
        self.env = {**os.environ, "HOME": str(self.home), "XDG_STATE_HOME": str(self.state_home),
                    "CODEX_THREAD_ID": self.session, "CMUX_AGENT_LAUNCH_KIND": "codex",
                    "CMUX_SURFACE_ID": str(uuid.uuid4()), "CODEX_HOME": str(self.home / ".codex")}
        for command in (("init", "-q"), ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                         "commit", "--allow-empty", "-qm", "Fixture")):
            subprocess.run(["git", "-C", str(self.root), *command], check=True, capture_output=True)
        self.cli("init")
        self.default = self.root / ".context-injector/context.md"
        self.default.write_text(self.context("DEFAULT_MISSION"))
        self.alpha = self.home / "alpha.md"
        self.alpha.write_text(self.context("ALPHA_MISSION"))
        self.beta = self.home / "beta.md"
        self.beta.write_text(self.context("BETA_MISSION"))

    def context(self, mission):
        return f"# shared\n- Mission: {mission}\n# implementer\n- Implement only assigned work.\n# orchestrator\n- Preserve human holds.\n"

    def cli(self, *args, payload=None, success=True, env=None):
        result = subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(self.root), *args],
                                env={**self.env, **(env or {})}, capture_output=True, text=True,
                                input=json.dumps(payload) if payload else None)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def enroll(self, session=None, source=None):
        return json.loads(self.cli("session-enroll", "--harness", "codex", "--session", session or self.session,
                                   "--context-file", str(source or self.alpha)).stdout)

    def hook(self, session=None, event="SessionStart"):
        session = session or self.session
        result = self.cli("hook", "--harness", "codex", payload={
            "hook_event_name": event, "source": "compact", "cwd": str(self.root), "session_id": session})
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_checkpointed_release_recovers_after_marker_write(self):
        enrollment = self.enroll()
        exact = ("--harness", "codex", "--session", self.session)
        note = self.home / "note.md"
        note.write_text(NOTE)
        self.cli("checkpoint-init", *exact, "--compact-at", "91")
        self.cli("checkpoint-save", *exact, "--file", str(note))
        args = ("enrollment-release", *exact, "--enrollment-id", enrollment["enrollment_id"],
                "--next-harness", "codex", "--next-session", self.other, "--evidence", "reviewed-interruption")
        crashed = self.interrupt_release(args, "registry")
        self.assertEqual(crashed.returncode, 71, crashed.stderr)
        released = json.loads(self.cli(*args).stdout)
        self.assertEqual(released["state"], "released")
        self.assertEqual(json.loads(self.cli(*args).stdout), released)
        successor = self.cli("enrollment-status", "--harness", "codex", "--session", self.other)
        self.assertEqual(json.loads(successor.stdout)["state"], "pending")

    def test_abandonment_keeps_a_release_with_an_incoming_marker_recoverable(self):
        enrollment = self.enroll()
        exact = ("--harness", "codex", "--session", self.session)
        arguments = ("enrollment-release", *exact, "--enrollment-id", enrollment["enrollment_id"],
                     "--next-harness", "codex", "--next-session", self.other)
        canceled = (*arguments, "--evidence", "never-issued")
        first = json.loads(self.cli(*canceled, "--abandon").stdout)
        self.assertEqual(first["state"], "abandoned")
        self.assertEqual(json.loads(self.cli(*canceled, "--abandon").stdout), first)
        self.assertIn("evidence was already abandoned", self.cli(*canceled, success=False).stderr)

        release = (*arguments, "--evidence", "exact-interrupted-release")
        crashed = self.interrupt_release(release, "outgoing-marker")
        self.assertEqual(crashed.returncode, 71, crashed.stderr)
        outgoing = json.loads(self.cli("enrollment-status", *exact).stdout)
        self.assertEqual(outgoing["state"], "active")
        self.assertEqual(outgoing["file_status"], "valid")
        refusal = self.cli(*release, "--abandon", success=False)
        self.assertIn("recover the original operation", refusal.stderr)
        self.assertEqual(json.loads(self.cli("enrollment-status", *exact).stdout), outgoing)
        released = json.loads(self.cli(*release).stdout)
        self.assertEqual(released["state"], "released")
        self.assertEqual([event["action"] for event in released["history"]],
                         ["enrolled", "release_abandoned", "released"])
        receipt = json.loads(self.cli("enrollment-status", "--harness", "codex", "--session", self.other).stdout)
        self.assertEqual(receipt["state"], "pending")

    def test_abandonment_accepts_independently_enrolled_successors(self):
        enrollment = self.enroll()
        self.enroll(self.other, self.beta)
        status = ("enrollment-status", "--harness", "codex", "--session")
        independent = json.loads(self.cli(*status, self.other).stdout)
        outgoing = ("--harness", "codex", "--session", self.session)
        release = ("enrollment-release", *outgoing, "--enrollment-id", enrollment["enrollment_id"],
                   "--next-harness", "codex")

        ineligible = (*release, "--next-session", self.other, "--evidence", "ineligible-successor")
        self.assertIn("already bound", self.cli(*ineligible, success=False).stderr)
        self.assertEqual(json.loads(self.cli(*ineligible, "--abandon").stdout)["state"], "abandoned")

        later_session = str(uuid.uuid4())
        later = (*release, "--next-session", later_session, "--evidence", "lost-abandonment-receipt")
        receipt = json.loads(self.cli(*later, "--abandon").stdout)
        self.enroll(later_session, self.beta)
        later_binding = json.loads(self.cli(*status, later_session).stdout)
        self.assertEqual(json.loads(self.cli(*later, "--abandon").stdout), receipt)
        self.assertIn("evidence was already abandoned", self.cli(*later, success=False).stderr)

        corrected = (*release, "--next-session", str(uuid.uuid4()), "--evidence", "corrected-successor")
        self.assertEqual(json.loads(self.cli(*corrected).stdout)["state"], "released")
        for binding in (independent, later_binding):
            current = self.cli(*status, binding["session_id"])
            self.assertEqual(json.loads(current.stdout), binding)

    def interrupt_release(self, args, boundary):
        interrupt = """
import os
import runpy
import sys

boundary = sys.argv.pop(1)
def trace(frame, event, arg):
    if event == "call":
        name = frame.f_code.co_name
        if boundary == "registry" and name == "_write_registry":
            os._exit(71)
        if boundary == "outgoing-marker" and name == "_write_marker" and frame.f_locals["state"] == "released":
            os._exit(71)
    return trace

sys.settrace(trace)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        return subprocess.run([sys.executable, "-c", interrupt, boundary, str(SCRIPT),
                               "--cwd", str(self.root), *args], env=self.env,
                              capture_output=True, text=True)

    def test_two_sessions_receive_distinct_missions_without_mutating_default(self):
        original = self.default.read_bytes()
        first = self.enroll()
        second = self.enroll(self.other, self.beta)
        self.assertNotEqual(first["enrollment_id"], second["enrollment_id"])
        self.assertIn(self.session, first["path"])
        self.assertIn("ALPHA_MISSION", self.hook())
        self.assertNotIn("BETA_MISSION", self.hook())
        self.assertIn("BETA_MISSION", self.hook(self.other))
        self.assertNotIn("ALPHA_MISSION", self.hook(self.other))
        self.assertEqual(self.default.read_bytes(), original)
        ignored = subprocess.run(["git", "-C", str(self.root), "check-ignore", "-q", first["path"]])
        self.assertEqual(ignored.returncode, 0)

    def test_changed_fleet_session_advises_reviewed_update_and_doctor_checks_skills(self):
        with self.alpha.open("a") as source:
            source.write("# fleet-coordinator\n- Follow the approved roadmap.\n")
        handoff = self.root / ".agents/skills/fleet-handoff/SKILL.md"
        handoff.parent.mkdir(parents=True)
        handoff.write_text("---\nname: fleet-handoff\n---\n")
        args = ("--harness", "codex", "--session", self.session)
        binding = json.loads(self.cli("session-enroll", *args, "--role", "fleet-coordinator",
                                      "--context-file", str(self.alpha)).stdout)
        self.enroll(self.other, self.beta)

        Path(binding["path"]).write_text(self.alpha.read_text() + "- Synthetic hand edit.\n")
        unrelated = self.cli("hook", "--harness", "codex", payload={
            "hook_event_name": "PostToolUse", "cwd": str(self.root), "session_id": self.other})
        self.assertEqual(unrelated.stdout, "")
        warning = self.hook(event="PostToolUse")
        self.assertIn("STOP:", warning)
        self.assertIn(f"--context-file {self.alpha} --reviewed-update --evidence", warning)
        doctor = self.cli("doctor", *args, success=False).stdout
        self.assertIn(f"Fleet skill fleet-handoff: {handoff}", doctor)
        self.assertIn("Fleet skill fleet-status: missing in checked skill directories", doctor)
        self.assertIn(f"--context-file {self.alpha} --reviewed-update --evidence", doctor)

        self.cli("session-enroll", *args, "--role", "fleet-coordinator", "--context-file",
                 str(self.alpha), "--reviewed-update", "--evidence", "synthetic fixture restoration")
        self.assertIn("ALPHA_MISSION", self.hook())
        self.assertIn(f"Fleet skill fleet-handoff: {handoff}", self.cli("doctor", *args).stdout)

    def test_required_file_missing_alarms_once_and_recovers_without_fallback(self):
        binding = self.enroll()
        path = Path(binding["path"])
        text = path.read_text()
        launcher = self.home / ".local/bin/hailing-frequencies"
        launcher.parent.mkdir(parents=True)
        launcher.write_text("#!" + sys.executable + "\n" + '''import json, sys, os
from pathlib import Path
with (Path(os.environ["HOME"])/"attention.jsonl").open("a") as f: f.write(json.dumps(sys.argv)+"\\n")
print(json.dumps({"event_key":sys.argv[-1],"outcome":"submitted","attempted":True,"detail":"fixture"}))
''')
        launcher.chmod(0o700)
        path.unlink()

        fixture_cli = """
import sys
from pathlib import Path

script_dir = sys.argv.pop(1)
sys.path.insert(0, script_dir)
sys.argv[0] = str(Path(script_dir) / "pattern_buffer.py")
import pattern_buffer

checkpoint_module = pattern_buffer.checkpoints()
checkpoint_module.ATTENTION_TIMEOUT_SECONDS = 60
pattern_buffer.checkpoints = lambda: checkpoint_module
pattern_buffer.main()
"""

        def alarm_hook(event):
            result = subprocess.run(
                [sys.executable, "-c", fixture_cli, str(SCRIPT.parent), "--cwd", str(self.root),
                 "hook", "--harness", "codex"],
                env=self.env, capture_output=True, text=True,
                input=json.dumps({"hook_event_name": event, "source": "compact", "cwd": str(self.root),
                                  "session_id": self.session}),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

        for event in ("SessionStart", "PostToolUse", "UserPromptSubmit"):
            alarm = alarm_hook(event)
            self.assertIn("STOP:", alarm)
            self.assertIn(str(path), alarm)
            self.assertNotIn("DEFAULT_MISSION", alarm)
        capture = self.home / "attention.jsonl"
        self.assertTrue(capture.is_file(), "Hailing fixture did not write its capture before the bounded hook deadline")
        self.assertEqual(len(capture.read_text().splitlines()), 1)
        path.write_text(text)
        self.assertIn("ALPHA_MISSION", self.hook())
        report = json.loads(self.cli("reliability", "--since", "7d", "--json").stdout)
        self.assertEqual(report["summary"]["by_event"]["context.missing_alarm"], 1)
        self.assertEqual(report["summary"]["by_event"]["context.recovered"], 1)

    def test_invalid_or_oversized_required_context_never_uses_default(self):
        binding = self.enroll()
        for text in ("# unknown\nwrong\n", self.context("X" * 9000)):
            Path(binding["path"]).write_text(text)
            alarm = self.hook()
            self.assertIn("STOP:", alarm)
            self.assertNotIn("DEFAULT_MISSION", alarm)

    def test_explicit_reviewed_update_repairs_changed_file_without_manual_metadata_edits(self):
        binding = self.enroll()
        Path(binding["path"]).write_text("# invalid\nDamaged published file.\n")
        self.assertIn("STOP:", self.hook())
        repaired = json.loads(self.cli("session-enroll", "--harness", "codex", "--session", self.session,
                                       "--context-file", str(self.alpha), "--reviewed-update",
                                       "--evidence", "approved-context-restoration").stdout)
        self.assertEqual(repaired["enrollment_id"], binding["enrollment_id"])
        self.assertIn("ALPHA_MISSION", self.hook())

    def test_fleet_reviewed_update_preserves_role_when_omitted(self):
        self.alpha.write_text(self.context("INITIAL") + "# fleet-coordinator\nFirst fleet assignment.\n")
        self.beta.write_text(self.context("UPDATED") + "# fleet-coordinator\nNext fleet assignment.\n")
        enrollment = ["session-enroll", "--harness", "codex", "--session", self.session]
        current = json.loads(self.cli(*enrollment, "--context-file", str(self.alpha),
                                      "--role", "fleet-coordinator").stdout)
        update = [*enrollment, "--context-file", str(self.beta), "--reviewed-update",
                  "--evidence", "approved fleet standing context"]

        original = Path(current["path"]).read_bytes()
        self.cli(*update, "--role", "orchestrator", success=False)
        self.assertEqual(Path(current["path"]).read_bytes(), original)
        updated = json.loads(self.cli(*update).stdout)
        self.assertEqual(updated["role"], "fleet-coordinator")
        self.assertEqual(updated["enrollment_id"], current["enrollment_id"])
        self.assertIn("Next fleet assignment.", self.hook())

    def test_explicit_handoff_retires_old_binding_and_preserves_enrollment(self):
        binding = self.enroll()
        self.cli("enrollment-release", "--harness", "codex", "--session", self.session,
                 "--enrollment-id", binding["enrollment_id"], "--next-harness", "codex",
                 "--next-session", self.other, "--evidence", "approved-test-handoff")
        self.assertIn("STOP:", self.hook())
        successor_alarm = self.hook(self.other)
        self.assertIn("STOP:", successor_alarm)
        self.assertIn("named pending successor of an approved release", successor_alarm)
        self.assertIn("enrollment-adopt", successor_alarm)
        self.assertIn("required fresh checkpoint setup", successor_alarm)
        self.assertIn("Do no product work until validation succeeds", successor_alarm)
        self.assertIn("notify the context owner", successor_alarm)
        self.assertNotIn("DEFAULT_MISSION", successor_alarm)
        note = self.home / "fresh-checkpoint.md"
        note.write_text(NOTE)
        adopted = json.loads(self.cli("enrollment-adopt", "--harness", "codex", "--session", self.other,
                                     "--enrollment-id", binding["enrollment_id"], "--context-file", str(self.beta),
                                     "--checkpoint-file", str(note), "--evidence", "reviewed-successor",
                                     env={"CODEX_THREAD_ID": self.other}).stdout)
        self.assertEqual(adopted["enrollment"]["enrollment_id"], binding["enrollment_id"])
        report = json.loads(self.cli("reliability", "--since", "7d", "--json").stdout)
        adoption_events = [event for event in report["events"] if event["event"] == "enrollment.enrollment-adopt"]
        self.assertEqual(len(adoption_events), 1)
        self.assertEqual(adoption_events[0]["session"], self.other)
        self.assertEqual(adoption_events[0]["enrollment_id"], binding["enrollment_id"])
        self.assertIn("BETA_MISSION", self.hook(self.other))
        self.assertIn("STOP:", self.hook())

    def test_reviewed_return_reactivates_only_the_exact_predecessor(self):
        key = self.enroll()["enrollment_id"]
        owner = {"CODEX_THREAD_ID": self.session}
        successor = {"CODEX_THREAD_ID": self.other}
        note = self.home / "handoff.md"
        note.write_text(NOTE)

        def release(source, target, evidence, *extra, success=True):
            return self.cli("enrollment-release", "--harness", "codex",
                            "--session", source["CODEX_THREAD_ID"], "--enrollment-id", key,
                            "--next-harness", "codex", "--next-session", target["CODEX_THREAD_ID"],
                            "--evidence", evidence, *extra, env=source, success=success)

        def adopt(target, source, evidence):
            return json.loads(self.cli("enrollment-adopt", "--harness", "codex",
                                       "--session", target["CODEX_THREAD_ID"], "--enrollment-id", key,
                                       "--context-file", str(source), "--checkpoint-file", str(note),
                                       "--evidence", evidence, env=target).stdout)

        release(owner, successor, "reviewed-outbound")
        adopt(successor, self.beta, "adopt-outbound")
        refused = release(successor, owner, "reviewed-return", success=False)
        self.assertIn("successor identity is already bound or reserved", refused.stderr)
        release(successor, owner, "reviewed-return", "--return-to-predecessor")
        release(successor, owner, "reviewed-return", "--return-to-predecessor")
        self.assertIn("named pending successor", self.hook(self.session))
        self.assertIn("STOP:", self.hook(self.other))
        self.alpha.write_text(self.context("RETURN_MISSION"))
        note.write_text(NOTE + "\nReturn uses the new checkpoint.\n")
        returned = adopt(owner, self.alpha, "adopt-return")
        self.assertEqual(returned["enrollment"]["enrollment_id"], key)
        self.assertEqual(adopt(owner, self.alpha, "adopt-return")["enrollment"], returned["enrollment"])
        self.assertIn("RETURN_MISSION", self.hook(self.session))
        self.assertIn("STOP:", self.hook(self.other))
        stale = release(owner, successor, "reviewed-outbound", success=False)
        self.assertIn("new release requires fresh evidence", stale.stderr)
        self.assertIn("RETURN_MISSION", self.hook(self.session))
        release(owner, successor, "reviewed-next-return", "--return-to-predecessor")
        adopt(successor, self.beta, "adopt-next-return")
        self.assertIn("BETA_MISSION", self.hook(self.other))
        self.assertIn("STOP:", self.hook(self.session))

    def test_designer_exact_session_handoff_preserves_role_and_checkpoint_requirement(self):
        self.alpha.write_text(self.context("INITIAL") + "# designer\nFirst design assignment.\n")
        self.beta.write_text(self.context("UPDATED") + "# designer\nNext design assignment.\n")
        enrollment = json.loads(self.cli(
            "session-enroll", "--harness", "codex", "--session", self.session,
            "--context-file", str(self.alpha), "--role", "designer").stdout)
        self.cli("enrollment-release", "--harness", "codex", "--session", self.session,
                 "--enrollment-id", enrollment["enrollment_id"], "--next-harness", "codex",
                 "--next-session", self.other, "--evidence", "approved designer handoff")
        note = self.home / "designer-checkpoint.md"
        note.write_text(NOTE)
        adopt = ["enrollment-adopt", "--harness", "codex", "--session", self.other,
                 "--enrollment-id", enrollment["enrollment_id"], "--context-file", str(self.beta),
                 "--evidence", "reviewed designer successor"]

        refused = self.cli(*adopt, success=False, env={"CODEX_THREAD_ID": self.other})
        self.assertIn("designer adoption requires a fresh reviewed --checkpoint-file", refused.stderr)
        adopted = json.loads(self.cli(*adopt, "--checkpoint-file", str(note),
                                      env={"CODEX_THREAD_ID": self.other}).stdout)
        self.assertEqual(adopted["enrollment"]["role"], "designer")
        self.assertTrue(adopted["checkpoint_setup_required"])
        self.assertEqual(adopted["reviewed_checkpoint_file"], str(note))
        rendered = self.hook(self.other)
        self.assertIn("Next design assignment.", rendered)
        self.assertNotIn("Orchestrator marker", rendered)
        self.assertNotIn("Implementer marker", rendered)

    def test_unenrolled_session_keeps_default_and_failed_update_preserves_good_file(self):
        self.assertIn("DEFAULT_MISSION", self.hook(self.other))
        binding = self.enroll()
        old = Path(binding["path"]).read_bytes()
        invalid = self.home / "invalid.md"
        invalid.write_text("# invalid\n")
        self.cli("session-enroll", "--harness", "codex", "--session", self.session,
                 "--context-file", str(invalid), "--reviewed-update", success=False)
        self.assertEqual(Path(binding["path"]).read_bytes(), old)
        self.assertIn("ALPHA_MISSION", self.hook())

    def test_reliability_reads_only_owned_idle_receipts_without_continuation_bodies(self):
        self.enroll()
        self.hook()
        database = self.home / ".local/state/starfleet-ai/hailing-frequencies/receipts.sqlite3"
        database.parent.mkdir(parents=True)
        with sqlite3.connect(database) as db:
            db.executescript("CREATE TABLE timers(id,canonical_worktree,replacement_key,harness,session);"
                             "CREATE TABLE timer_occurrences(id,timer_id,status,attempted_at,received_at,due_at);")
            for name, root, key in (("owned", str(self.root), "pattern-buffer-checkpoint-idle"),
                                    ("foreign", str(self.home / "other"), "pattern-buffer-checkpoint-idle"),
                                    ("manual", str(self.root), "unrelated-manual-timer")):
                db.execute("INSERT INTO timers VALUES(?,?,?,?,?)", (name, root, key, "codex", self.session))
                db.execute("INSERT INTO timer_occurrences VALUES(?,?,?,?,?,?)",
                           (name + "-receipt", name, "received", time.time() - 1, time.time(), time.time() - 2))
        before = database.read_bytes()
        report = json.loads(self.cli("reliability", "--json").stdout)
        receipts = report["idle_timer_receipts"]
        self.assertEqual(receipts["counts"], {"received": 1})
        self.assertEqual([row["timer_id"] for row in receipts["receipts"]], ["owned"])
        self.assertNotIn("continuation", json.dumps(receipts))
        self.assertEqual(database.read_bytes(), before)

    def prepare_default_dispatch(self):
        child = self.home / "child"
        subprocess.run(["git", "-C", str(self.root), "worktree", "add", "--detach", str(child)],
                       check=True, capture_output=True)
        task = self.home / "task.md"
        task.write_text("Bounded child task.")
        return subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(child), "dispatch",
                               "--owner-worktree", str(self.root), "--harness", "codex",
                               "--task-file", str(task), "--prepare-only"],
                              env=self.env, capture_output=True, text=True)

    def test_dispatch_uses_approved_default_with_unrelated_session_record(self):
        binding = self.enroll(self.other, self.beta)
        advisor = Path(binding["path"])
        before = advisor.read_bytes()
        result = self.prepare_default_dispatch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(advisor.read_bytes(), before)
        child = self.home / "child"
        child_session = str(uuid.uuid4())
        dispatch_environment = json.loads(result.stdout)["environment"]
        hook = subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(child), "hook", "--harness", "codex"],
                              env={**self.env, **dispatch_environment, "CODEX_THREAD_ID": child_session},
                              input=json.dumps({"hook_event_name": "SessionStart", "source": "startup",
                                                "cwd": str(child), "session_id": child_session}),
                              capture_output=True, text=True)
        self.assertEqual(hook.returncode, 0, hook.stderr)
        output = json.loads(hook.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("DEFAULT_MISSION", output)
        self.assertNotIn("BETA_MISSION", output)

    def test_dispatch_refuses_exact_parent_file_without_enrollment(self):
        session_directory = self.root / ".context-injector" / "sessions"
        session_directory.mkdir()
        (session_directory / f"codex-{self.session}.md").write_text(self.context("PRIVATE_ORPHAN"))
        result = self.prepare_default_dispatch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exact parent context without a registered binding", result.stderr)

    def test_dispatch_refuses_linked_session_directory(self):
        outside = self.home / "outside-sessions"
        outside.mkdir()
        (self.root / ".context-injector" / "sessions").symlink_to(outside, target_is_directory=True)
        result = self.prepare_default_dispatch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("parent session directory safely", result.stderr)

    def test_dispatch_does_not_substitute_default_for_isolated_parent_mission(self):
        self.enroll()
        child = self.home / "child"
        subprocess.run(["git", "-C", str(self.root), "worktree", "add", "-b", "worker", str(child)],
                       check=True, capture_output=True)
        task = self.home / "task.md"
        task.write_text("Bounded child task.")
        result = subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(child), "dispatch",
                                 "--owner-worktree", str(self.root), "--harness", "codex",
                                 "--task-file", str(task), "--prepare-only"],
                                env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot substitute a worktree default", result.stderr)
        gitdir = Path(subprocess.check_output(["git", "-C", str(child), "rev-parse", "--absolute-git-dir"],
                                             text=True).strip())
        self.assertFalse((gitdir / "context-injector/config.json").exists())


if __name__ == "__main__":
    unittest.main()
