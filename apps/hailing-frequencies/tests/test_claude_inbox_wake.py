import copy
from contextlib import closing, contextmanager, redirect_stdout
import fcntl
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import hailing_frequencies as hf
import claude_inbox_wake as wake
import install


def uid():
    return str(uuid.uuid4()).upper()


class Host:
    def __init__(self):
        self.executable = "cmux"
        self.rows = []
        self.sent = []
        self.binding_error = None

    def messages(self, _target):
        return copy.deepcopy(self.rows)

    def claude_inbox_wake_binding(self, _target, *, allow_draft=True):
        if self.binding_error:
            raise ValueError(self.binding_error)
        return True

    def binding(self, _target):
        return True

    def submit(self, destination, text):
        self.sent.append((destination, text))


class ClaudeInboxWakeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.host = Host()
        self.now = 500
        self.app = hf.Monitor(self.root / "state", self.host, clock=lambda: self.now)
        self.app.directory.mkdir(parents=True)
        self.target = {
            "surface": uid(), "workspace": uid(), "session": uid(), "harness": "claude",
            "label": "claude-test", "started_at": 1, "cutoff": 1,
            "claude_inbox_wake": {
                "enabled": True, "project_root": str(self.root / "project"),
                "pid": 4321, "pid_start_seconds": 100, "pid_start_microseconds": 12,
            },
            "claude_inbox_wake_project": str(self.root / "project"),
        }
        self.config = {
            "version": 1, "targets": [self.target], "coordinator": None,
            "remind_after": 300, "escalate_after": 900, "cooldown": 600, "interval": 30,
        }
        hf.atomic_json(self.app.directory / "config.json", self.config)

    def make_message(self, **changes):
        row = {
            "id": uid(), "recipient_surface_id": self.target["surface"],
            "recipient_workspace_id": self.target["workspace"], "sender_surface_id": uid(),
            "sender_workspace_id": uid(), "sender_name": "peer", "created_at": 100,
            "state": "queued", "read_at": None, "in_reply_to": None, "body": "synthetic",
        }
        row.update(changes)
        return row

    def test_reminder_is_durably_queued_without_cmux_submit_or_source_ack(self):
        message = self.make_message()
        self.host.rows = [message]

        report = self.app.scan(send=True, only_sessions=[self.target["session"]])
        attempt = report["targets"][0]["attempts"][0]
        self.assertEqual(attempt["outcome"], "pending_hook")
        self.assertEqual(attempt["coverage"], "unarmed")
        self.assertIsNone(attempt["covered_until"])
        self.assertEqual(self.host.sent, [])

        with closing(self.app.database()) as db:
            event = db.execute("SELECT status,message_ids_json FROM claude_inbox_wake_events").fetchone()
            ack_count = db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0]
            attempt_state = db.execute("SELECT outcome FROM attempts WHERE message=?", (message["id"],)).fetchone()[0]
        self.assertEqual(event[0], "pending")
        self.assertEqual(json.loads(event[1]), [message["id"]])
        self.assertEqual(ack_count, 0)
        self.assertEqual(attempt_state, "pending_hook")

        self.now += 1
        self.app.scan(send=True, only_sessions=[self.target["session"]])
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM claude_inbox_wake_events").fetchone()[0], 1)

    def test_failed_native_projection_holds_without_reserving_an_event(self):
        self.host.rows = [self.make_message()]
        self.host.binding_error = "Claude session lifecycle is unknown or inactive"

        report = self.app.scan(send=True, only_sessions=[self.target["session"]])

        self.assertIn("lifecycle is unknown", report["targets"][0]["hold"])
        self.assertEqual(self.host.sent, [])
        with closing(self.app.database()) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                         "AND name='claude_inbox_wake_events'").fetchone())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 0)

    def test_status_distinguishes_unarmed_pending_from_unarmed_empty_and_preserves_disabled_work(self):
        message = self.make_message()
        with closing(self.app.database()) as db:
            self.app.reserve(db, self.target, [message], "reminder", self.now, claude_inbox_wake=True)

        armed_without_lease = wake.status(self.app, self.target, now=self.now)
        self.assertEqual(armed_without_lease["coverage"], "unarmed")
        self.assertEqual(armed_without_lease["pending_events"], 1)

        empty_target = copy.deepcopy(self.target)
        empty_target["session"] = uid()
        empty_target["started_at"] = 2
        empty_target.pop("claude_inbox_wake")
        empty_target.pop("claude_inbox_wake_project")
        empty_status = wake.status(self.app, empty_target, now=self.now)
        self.assertEqual(empty_status["coverage"], "not_opted_in")
        self.assertEqual(empty_status["pending_events"], 0)

        disabled = copy.deepcopy(self.target)
        disabled.pop("claude_inbox_wake")
        disabled_status = wake.status(self.app, disabled, now=self.now)
        self.assertEqual(disabled_status["coverage"], "disabled")
        self.assertEqual(disabled_status["pending_events"], 1)

    def test_status_command_does_not_create_a_lock_or_database(self):
        state = self.root / "read-only-status"
        state.mkdir()
        hf.atomic_json(state / "config.json", self.config)

        report = hf.main(["--state-dir", str(state), "inbox-wake", "status",
                          "--session", self.target["session"]])

        self.assertEqual(report["coverage"], "unarmed")
        self.assertFalse((state / "monitor.lock").exists())
        self.assertFalse((state / "receipts.sqlite3").exists())

    def test_project_hook_add_remove_preserves_unrelated_hooks_and_permissions(self):
        command = "/private/hailing-frequencies claude-inbox-wake-hook " + wake.HOOK_MARKER
        settings = {
            "permissions": {"allow": ["Read"]},
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other-hook"}]}]},
        }
        wake._add_hook(settings, "Stop", command, async_rewake=True)
        wake._add_hook(settings, "StopFailure", command, async_rewake=True)
        wake._add_hook(settings, "SessionEnd", command)
        before = copy.deepcopy(settings["permissions"])
        for event in ("Stop", "StopFailure", "SessionEnd"):
            wake._remove_hook(settings, event)

        self.assertEqual(settings["permissions"], before)
        self.assertEqual(settings["hooks"], {"Stop": [{"hooks": [{"type": "command", "command": "other-hook"}]}]})

    def test_hook_caller_requires_exact_session_surface_workspace_and_process_birth(self):
        hook_dir = self.root / "caller-hooks"
        hook_dir.mkdir()
        self.host.hook_directory = hook_dir
        record = {
            "surfaceId": self.target["surface"], "workspaceId": self.target["workspace"],
            "startedAt": self.target["started_at"], "pid": 4321,
            "pidStartSeconds": 100, "pidStartMicroseconds": 12, "agentLifecycle": "idle",
        }
        store_path = hook_dir / "claude-hook-sessions.json"
        store_path.write_text(json.dumps({
            "sessions": {self.target["session"]: record},
            "activeSessionsBySurface": {self.target["surface"]: {"sessionId": self.target["session"]}},
        }), encoding="utf-8")
        store_path.chmod(0o600)

        def reader(pid):
            if pid == 4321:
                return (1, b"claude", 100, 12)
            if pid == 7000:
                return (4321, b"python", 1, 0)
            return None

        environ = {
            "CMUX_AGENT_LAUNCH_KIND": "claude",
            "CLAUDE_CODE_SESSION_ID": self.target["session"],
            "CMUX_SURFACE_ID": self.target["surface"],
            "CMUX_WORKSPACE_ID": self.target["workspace"],
        }
        with patch.dict(os.environ, environ), patch("claude_inbox_wake.os.getppid", return_value=7000):
            got, _sessions = wake._native_caller_record(
                self.app, self.target, self.target["session"], reader=reader)
            self.assertEqual(got, record)
            with patch.dict(os.environ, {"CMUX_SURFACE_ID": uid()}):
                with self.assertRaisesRegex(ValueError, "CMUX_SURFACE_ID"):
                    wake._native_caller_record(self.app, self.target, self.target["session"], reader=reader)

    def test_hook_caller_accepts_exact_bun_claude_exe_process(self):
        hook_dir = self.root / "claude-exe-hooks"
        hook_dir.mkdir()
        self.host.hook_directory = hook_dir
        record = {
            "surfaceId": self.target["surface"], "workspaceId": self.target["workspace"],
            "startedAt": self.target["started_at"], "pid": 4321,
            "pidStartSeconds": 100, "pidStartMicroseconds": 12, "agentLifecycle": "idle",
        }
        store_path = hook_dir / "claude-hook-sessions.json"
        store_path.write_text(json.dumps({
            "sessions": {self.target["session"]: record},
            "activeSessionsBySurface": {self.target["surface"]: {"sessionId": self.target["session"]}},
        }), encoding="utf-8")
        store_path.chmod(0o600)

        def reader(pid):
            if pid == 4321:
                return (1, b"claude.exe", 100, 12)
            if pid == 7000:
                return (4321, b"python", 1, 0)
            return None

        environ = {
            "CMUX_AGENT_LAUNCH_KIND": "claude",
            "CLAUDE_CODE_SESSION_ID": self.target["session"],
            "CMUX_SURFACE_ID": self.target["surface"],
            "CMUX_WORKSPACE_ID": self.target["workspace"],
        }
        with patch.dict(os.environ, environ), patch("claude_inbox_wake.os.getppid", return_value=7000):
            got, _sessions = wake._native_caller_record(
                self.app, self.target, self.target["session"], reader=reader)

        self.assertEqual(got, record)

    def test_process_name_alias_still_requires_exact_claude_birth_and_caller(self):
        expected = (4321, 100, 12)
        for process in ((1, b"python", 100, 12), (1, b"claude.exe", 101, 12)):
            with self.subTest(process=process), self.assertRaisesRegex(
                    ValueError, "Exact enrolled Claude process is no longer live"):
                wake._require_process_live(self.target, lambda _pid, process=process: process)

        hook_dir = self.root / "replacement-hooks"
        hook_dir.mkdir()
        self.host.hook_directory = hook_dir
        record = {
            "surfaceId": self.target["surface"], "workspaceId": self.target["workspace"],
            "startedAt": self.target["started_at"], "pid": expected[0],
            "pidStartSeconds": expected[1], "pidStartMicroseconds": expected[2],
            "agentLifecycle": "idle",
        }
        store_path = hook_dir / "claude-hook-sessions.json"
        store_path.write_text(json.dumps({
            "sessions": {self.target["session"]: record},
            "activeSessionsBySurface": {self.target["surface"]: {"sessionId": self.target["session"]}},
        }), encoding="utf-8")
        store_path.chmod(0o600)

        def reader(pid):
            if pid == expected[0]:
                return (1, b"claude.exe", *expected[1:])
            if pid == 7000:
                return (9999, b"python", 1, 0)
            if pid == 9999:
                return (expected[0], b"claude.exe", 200, 13)
            return None

        environ = {
            "CMUX_AGENT_LAUNCH_KIND": "claude",
            "CLAUDE_CODE_SESSION_ID": self.target["session"],
            "CMUX_SURFACE_ID": self.target["surface"],
            "CMUX_WORKSPACE_ID": self.target["workspace"],
        }
        with patch.dict(os.environ, environ), patch("claude_inbox_wake.os.getppid", return_value=7000):
            with self.assertRaisesRegex(ValueError, "differs from the exact enrolled process"):
                wake._native_caller_record(self.app, self.target, self.target["session"], reader=reader)

    def test_enable_disable_preserves_other_project_settings(self):
        project = self.root / "project"
        project.mkdir()
        claude_dir = project / ".claude"
        claude_dir.mkdir()
        settings_path = claude_dir / "settings.local.json"
        settings_path.write_text(json.dumps({
            "permissions": {"allow": ["Read"]},
            "hooks": {"UserPromptSubmit": [{"hooks": [
                {"type": "command", "command": "other-hook"},
            ]}]},
        }), encoding="utf-8")
        settings_path.chmod(0o600)
        self.target.pop("claude_inbox_wake")
        self.target.pop("claude_inbox_wake_project")
        hf.atomic_json(self.app.directory / "config.json", self.config)
        installation = install.install(self.root / "runtime", self.root / "bin")
        record = {
            "surfaceId": self.target["surface"], "workspaceId": self.target["workspace"],
            "startedAt": self.target["started_at"], "pid": 4321,
            "pidStartSeconds": 100, "pidStartMicroseconds": 12, "cwd": str(project),
        }
        environ = {
            "CMUX_AGENT_LAUNCH_KIND": "claude",
            "CLAUDE_CODE_SESSION_ID": self.target["session"],
            "CMUX_SURFACE_ID": self.target["surface"],
            "CMUX_WORKSPACE_ID": self.target["workspace"],
        }
        with patch.object(self.app, "installed_launcher", return_value=installation["command"]), \
                patch("claude_inbox_wake._native_caller_record", return_value=(record, {})), \
                patch.dict(os.environ, environ):
            enabled = wake.set_enabled(self.app, self.target["session"], True, project_root=project)
            self.assertTrue(enabled["native_consent_required"])
            enabled_config = self.app.config()
            self.assertEqual(enabled_config["targets"][0]["claude_inbox_wake"]["pid"], 4321)
            enabled_settings = json.loads(settings_path.read_text())
            self.assertEqual(enabled_settings["permissions"], {"allow": ["Read"]})
            self.assertIn("Stop", enabled_settings["hooks"])
            self.assertIn("StopFailure", enabled_settings["hooks"])
            self.assertIn("SessionEnd", enabled_settings["hooks"])

            second_target = copy.deepcopy(enabled_config["targets"][0])
            second_target.update(surface=uid(), workspace=uid(), session=uid(), label="second",
                                 started_at=2, cutoff=2)
            second_target["claude_inbox_wake"] = {**second_target["claude_inbox_wake"], "pid": 4322}
            enabled_config["targets"].append(second_target)
            hf.atomic_json(self.app.directory / "config.json", enabled_config)
            disabled = wake.set_enabled(self.app, self.target["session"], False)
            self.assertFalse(disabled["enabled"])
            self.assertTrue(disabled["shared_project_hook_preserved"])
            shared_settings = json.loads(settings_path.read_text())
            self.assertIn("Stop", shared_settings["hooks"])

            second_environ = {"CLAUDE_CODE_SESSION_ID": second_target["session"],
                              "CMUX_SURFACE_ID": second_target["surface"],
                              "CMUX_WORKSPACE_ID": second_target["workspace"]}
            with patch.dict(os.environ, second_environ):
                second_disabled = wake.set_enabled(self.app, second_target["session"], False)
            self.assertFalse(second_disabled["shared_project_hook_preserved"])
            disabled_settings = json.loads(settings_path.read_text())
            self.assertEqual(disabled_settings["permissions"], {"allow": ["Read"]})
            self.assertEqual(disabled_settings["hooks"], {
                "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "other-hook"}]}]
            })

    def test_enable_refreshes_only_a_retired_process_for_the_exact_owner(self):
        project = self.root / "project"
        project.mkdir()
        project = project.resolve()
        self.target["claude_inbox_wake"]["project_root"] = str(project)
        self.target["claude_inbox_wake_project"] = str(project)
        hf.atomic_json(self.app.directory / "config.json", self.config)
        hook_dir = self.root / "cmux-hooks"
        hook_dir.mkdir()
        self.host.hook_directory = hook_dir
        session = self.target["session"]
        record = {
            "surfaceId": self.target["surface"], "workspaceId": self.target["workspace"],
            "startedAt": self.target["started_at"], "pid": 5432,
            "pidStartSeconds": 200, "pidStartMicroseconds": 34, "cwd": str(project),
        }
        store = {
            "sessions": {session: record},
            "activeSessionsBySurface": {self.target["surface"]: {"sessionId": session}},
        }
        (hook_dir / "claude-hook-sessions.json").write_text(json.dumps(store))
        (hook_dir / "claude-hook-sessions.json").chmod(0o600)
        environ = {
            "CMUX_AGENT_LAUNCH_KIND": "claude", "CLAUDE_CODE_SESSION_ID": session,
            "CMUX_SURFACE_ID": self.target["surface"], "CMUX_WORKSPACE_ID": self.target["workspace"],
        }
        processes = {4321: (1, b"claude", 100, 12), 5432: (1, b"claude", 200, 34),
                     7000: (5432, b"python", 200, 35)}
        installation = install.install(self.root / "runtime", self.root / "bin")
        with patch.dict(os.environ, environ), patch("claude_inbox_wake.os.getppid", return_value=7000), \
                patch.object(self.app, "installed_launcher", return_value=installation["command"]):
            with self.assertRaisesRegex(ValueError, "still live"):
                wake.set_enabled(self.app, session, True, project_root=project, reader=processes.get)
            processes.pop(4321)
            with self.assertRaisesRegex(ValueError, "Claude process generation changed"):
                wake.set_enabled(self.app, session, False, reader=processes.get)
            with patch.dict(os.environ, {"CMUX_SURFACE_ID": uid()}):
                with self.assertRaisesRegex(ValueError, "CMUX_SURFACE_ID"):
                    wake.set_enabled(self.app, session, True, project_root=project, reader=processes.get)
            message = self.make_message()
            self.host.rows = [message]
            self.app.scan(send=True, only_sessions=[session])
            with self.assertRaisesRegex(ValueError, "unresolved Claude inbox wake events"):
                wake.set_enabled(self.app, session, True, project_root=project, reader=processes.get)
            self.assertEqual(self.app.config(), self.config)
            with closing(self.app.database()) as db:
                db.execute("UPDATE claude_inbox_wake_events SET status='signaled'")
                db.commit()
            result = wake.set_enabled(self.app, session, True, project_root=project, reader=processes.get)

        self.assertTrue(result["native_consent_required"])
        self.assertIsNone(result["covered_until"])
        expected_target = copy.deepcopy(self.target)
        expected_target["claude_inbox_wake"].update(
            pid=5432, pid_start_seconds=200, pid_start_microseconds=34)
        self.assertEqual(self.app.config()["targets"], [expected_target])
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT pid,status FROM claude_inbox_wake_events").fetchall(),
                             [(4321, "signaled")])

    def test_installer_packages_the_finite_hook_runtime_module(self):
        result = install.install(self.root / "runtime", self.root / "bin")
        installed_module = Path(result["runtime"]) / "claude_inbox_wake.py"
        self.assertTrue(installed_module.is_file())
        self.assertEqual(installed_module.stat().st_mode & 0o222, 0)
        help_text = __import__("subprocess").check_output(
            [result["command"], "inbox-wake", "--help"], text=True)
        self.assertIn("project-local hooks", help_text)

    def test_native_binding_accepts_known_empty_or_draft_and_refuses_unknown_or_human_wait(self):
        hook_dir = self.root / "cmux-hooks"
        hook_dir.mkdir()
        cmux = hf.Cmux("cmux", hook_dir)
        session = self.target["session"]
        surface = self.target["surface"]
        workspace = self.target["workspace"]
        record = {
            "surfaceId": surface, "workspaceId": workspace, "startedAt": self.target["started_at"],
            "pid": 4321, "pidStartSeconds": 100, "pidStartMicroseconds": 12,
            "agentLifecycle": "idle",
        }
        store = {
            "sessions": {session: record},
            "activeSessionsBySurface": {surface: {"sessionId": session}},
        }
        store_path = hook_dir / "claude-hook-sessions.json"
        store_path.write_text(json.dumps(store), encoding="utf-8")
        store_path.chmod(0o600)
        guard = {
            "surface_id": surface, "workspace_id": workspace, "agent": True, "terminal": True,
            "state": "draft", "draft_length": 11, "blocks_typing": True,
            "waiting_on_human": False, "lifecycle": "idle",
        }
        current = {
            "truncated": False, "owner_availability": {"agent_sessions": "available"},
            "items": [{"placement": {"kind": "local"},
                       "projections": [{"panel_id": surface, "workspace_id": workspace}],
                       "agents": [{"session_id": session, "kind": "claude", "state": "idle"}]}],
        }

        def command(*args):
            if args[0] == "current":
                return current
            params = json.loads(args[2])
            if args[1] == "surface.input_state":
                return guard
            if args[1] == "agent.message.settings":
                return {"messages_enabled": True, "receiving": True, "workspace_receiving": True}
            raise AssertionError(args)

        with patch.object(cmux, "command", side_effect=command), \
                patch("claude_inbox_wake._require_process_live", return_value=(4321, 100, 12)):
            self.assertTrue(cmux.claude_inbox_wake_binding(self.target))
            guard.update(state="empty", draft_length=0, blocks_typing=False)
            self.assertTrue(cmux.claude_inbox_wake_binding(self.target))
            guard.update(agent=False, lifecycle="unknown")
            with self.subTest(composer="empty", lifecycle="unknown"):
                self.assertTrue(cmux.claude_inbox_wake_binding(self.target))

            app = hf.Monitor(self.app.directory, cmux, clock=lambda: self.now)
            project = self.root / "project"
            project.mkdir()
            installation = install.install(self.root / "runtime", self.root / "bin")
            opted_out = copy.deepcopy(self.config)
            opted_out["targets"][0].pop("claude_inbox_wake")
            hf.atomic_json(app.directory / "config.json", opted_out)
            record["cwd"] = str(project)
            with patch.object(app, "installed_launcher", return_value=installation["command"]), \
                    patch("claude_inbox_wake._native_caller_record", return_value=(record, {})):
                with self.subTest(action="opt-in"):
                    with patch.dict(guard, {"state": "draft", "draft_length": 11}):
                        with self.assertRaisesRegex(ValueError, "Unknown input"):
                            wake.set_enabled(app, session, True, project_root=project)
                    enabled = wake.set_enabled(app, session, True, project_root=project)
                    self.assertTrue(enabled["native_consent_required"])

            guard.update(state="draft", draft_length=11)
            with self.subTest(composer="draft", lifecycle="unknown"):
                self.assertTrue(cmux.claude_inbox_wake_binding(self.target))
            guard.pop("lifecycle")
            record.pop("agentLifecycle")
            store_path.write_text(json.dumps(store), encoding="utf-8")
            self.assertTrue(cmux.claude_inbox_wake_binding(self.target))
            message = self.make_message()
            output = io.StringIO()
            with patch.object(cmux, "messages", return_value=[message]):
                with self.subTest(action="receipt"):
                    receipt = app.consume_inbox(session, [message["id"]], surface, output)
                    self.assertTrue(receipt["acknowledged"])
                    self.assertEqual(json.loads(output.getvalue())["messages"][0]["id"], message["id"])
            for rejected in (
                {"state": "unknown", "draft_length": None},
                {"state": "dialog", "draft_length": None},
                {"waiting_on_human": True},
                {"draft_length": 0},
                {"blocks_typing": True},
                {"agent": True},
                {"terminal": False},
            ):
                with self.subTest(rejected=rejected), patch.dict(guard, rejected):
                    with self.assertRaisesRegex(ValueError, "Unknown input"):
                        cmux.claude_inbox_wake_binding(self.target)
            with patch.dict(record, {"startedAt": "different-generation"}):
                store_path.write_text(json.dumps(store), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "session generation changed"):
                    cmux.claude_inbox_wake_binding(self.target)
            store_path.write_text(json.dumps(store), encoding="utf-8")
            guard.update(agent=True, lifecycle="idle")
            guard.update(state="unknown", draft_length=0, blocks_typing=False)
            with self.assertRaisesRegex(ValueError, "Unknown input"):
                cmux.claude_inbox_wake_binding(self.target)
            guard.update(state="draft", draft_length=11, blocks_typing=True, waiting_on_human=True)
            with self.assertRaisesRegex(ValueError, "Unknown input"):
                cmux.claude_inbox_wake_binding(self.target)

    def test_finite_stop_waiter_reports_coverage_then_expiry_without_pending_work(self):
        payload = {"session_id": self.target["session"], "hook_event_name": "Stop"}
        clock_value = [100.0]
        observations = []
        hook_pid = __import__("os").getpid()

        def clock():
            return clock_value[0]

        def sleep(delay):
            observations.append(wake.status(self.app, self.target, now=clock_value[0]))
            clock_value[0] += delay

        def process_reader(pid):
            if pid == self.target["claude_inbox_wake"]["pid"]:
                return (1, b"claude", 100, 12)
            return (1, b"python", 500, 5)

        with patch("claude_inbox_wake._hook_store", return_value=({}, {})), \
                patch("claude_inbox_wake._require_native_caller"), \
                patch("claude_inbox_wake._readiness"), \
                patch("claude_inbox_wake._process_reader", return_value=process_reader):
            result, exit_code = wake.run_hook(
                self.app, io.BytesIO(json.dumps(payload).encode()), io.StringIO(),
                clock=clock, sleep=sleep, timeout=1,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(result["outcome"], "expired")
        self.assertEqual(len(observations), 2)
        self.assertEqual(observations[0]["coverage"], "covered")
        self.assertGreater(observations[0]["covered_until"], 100)
        self.assertEqual(observations[0]["pending_events"], 0)
        final = wake.status(self.app, self.target, now=clock_value[0])
        self.assertEqual(final["coverage"], "expired")
        self.assertEqual(final["pending_events"], 0)
        self.assertEqual(final["event_counts"], {})

    def test_hook_guard_failure_is_visible_as_held_coverage(self):
        payload = {"session_id": self.target["session"], "hook_event_name": "Stop"}

        with patch("claude_inbox_wake._hook_store", side_effect=ValueError("Session generation changed")), \
                patch("claude_inbox_wake._process_reader",
                      return_value=lambda _pid: (1, b"python", 500, 5)):
            result, exit_code = wake.run_hook(
                self.app, io.BytesIO(json.dumps(payload).encode()), io.StringIO(), clock=lambda: self.now,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(result["outcome"], "held")
        status = wake.status(self.app, self.target, now=self.now)
        self.assertEqual(status["coverage"], "held")
        self.assertIn("Session generation changed", status["detail"])
        self.assertEqual(status["pending_events"], 0)

    def test_entrypoint_hook_retries_busy_lock_and_signals_without_acknowledging_source(self):
        message = self.make_message()
        self.host.rows = [message]
        with closing(self.app.database()) as db:
            batch = self.app.reserve(db, self.target, [message], "reminder", self.now,
                                     claude_inbox_wake=True)
        payload = {"session_id": self.target["session"], "hook_event_name": "Stop"}
        error_stream = io.StringIO()

        module_binding = patch.dict(sys.modules, {"hailing_frequencies": hf})
        module_binding.start()
        self.addCleanup(module_binding.stop)
        launcher = str(APP / "hailing_frequencies.py")
        with patch.object(sys, "argv", [launcher, "guide", "--print"]), redirect_stdout(io.StringIO()):
            entrypoint = runpy.run_path(launcher, run_name="__main__")
        app = entrypoint["Monitor"](self.app.directory, self.host, clock=lambda: self.now)
        original_lock = app.locked
        calls = 0
        sleeps = []

        @contextmanager
        def overlap_scan(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                with (app.directory / "monitor.lock").open("a") as scanner_lock:
                    fcntl.flock(scanner_lock, fcntl.LOCK_EX)
                    with original_lock(*args, **kwargs):
                        yield
            else:
                with original_lock(*args, **kwargs):
                    yield

        def sleep(delay):
            self.assertFalse(sleeps, "Lock contention should clear after one retry")
            sleeps.append(delay)

        def process_reader(pid):
            if pid == self.target["claude_inbox_wake"]["pid"]:
                return (1, b"claude", 100, 12)
            return (1, b"python", 500, 5)

        with patch("claude_inbox_wake._hook_store", return_value=({}, {})), \
                patch("claude_inbox_wake._require_native_caller"), \
                patch("claude_inbox_wake._readiness"), \
                patch("claude_inbox_wake._process_reader", return_value=process_reader), \
                patch.object(app, "locked", side_effect=overlap_scan):
            result, exit_code = wake.run_hook(
                app, io.BytesIO(json.dumps(payload).encode()), error_stream,
                clock=lambda: self.now, sleep=sleep,
            )

        exact_command = self.app.native_wake_ack_command(self.target, [message["id"]])
        self.assertEqual(sleeps, [wake.HOOK_POLL_SECONDS])
        self.assertEqual(exit_code, 2)
        self.assertEqual(result["outcome"], "signaled")
        self.assertIn(exact_command, error_stream.getvalue())
        self.assertIn(" ack --session", exact_command)
        self.assertIn("--native-delivery", exact_command)
        self.assertNotIn(" inbox --session", error_stream.getvalue())
        self.assertNotIn(message["body"], error_stream.getvalue())
        self.assertIn(message["id"], result["message_ids"])
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT status FROM claude_inbox_wake_events WHERE token=?",
                                        (batch,)).fetchone()[0], "signaled")
            self.assertEqual(db.execute("SELECT outcome FROM batches WHERE token=?",
                                        (batch,)).fetchone()[0], "signaled")
            self.assertEqual(db.execute("SELECT outcome FROM attempts WHERE message=?",
                                        (message["id"],)).fetchone()[0], "signaled")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)

    def test_native_ack_requires_exact_cmux_delivery_and_keeps_body_out_of_receipt(self):
        message = self.make_message()
        owner = (self.target["session"], message["id"], self.target["surface"])
        for changes in (
            {},
            {"state": "read", "read_at": 101},
            {"state": "delivered", "delivered_via": "unknown", "delivered_at": 101},
            {"state": "delivered", "delivered_via": "claude.prompt-submit", "delivered_at": 99},
        ):
            with self.subTest(row=changes):
                self.host.rows = [{**message, **changes}]
                with self.assertRaisesRegex(ValueError, "Exact native Claude delivery is not recorded"):
                    self.app.acknowledge(*owner, native_delivery=True)
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)

        self.host.rows = [{**message, "state": "delivered", "delivered_via": "claude.prompt-submit",
                           "delivered_at": 101}]
        self.host.binding_error = "Claude generation changed"
        with self.assertRaisesRegex(ValueError, "Claude generation changed"):
            self.app.acknowledge(*owner, native_delivery=True)
        self.host.binding_error = None
        receipt = self.app.acknowledge(*owner, native_delivery=True)
        self.assertEqual(receipt["message"], message["id"])
        self.assertTrue(receipt["acknowledged"])
        self.assertNotIn("body", receipt)

    def test_uncertain_hook_feedback_is_not_replayed(self):
        message = self.make_message()
        self.host.rows = [message]
        with closing(self.app.database()) as db:
            batch = self.app.reserve(db, self.target, [message], "reminder", self.now,
                                     claude_inbox_wake=True)
        payload = {"session_id": self.target["session"], "hook_event_name": "Stop"}

        class BrokenFeedback:
            def write(self, _text):
                raise OSError("feedback channel failed")

            def flush(self):
                raise OSError("feedback channel failed")

        def process_reader(pid):
            if pid == self.target["claude_inbox_wake"]["pid"]:
                return (1, b"claude", 100, 12)
            return (1, b"python", 500, 5)

        with patch("claude_inbox_wake._hook_store", return_value=({}, {})), \
                patch("claude_inbox_wake._require_native_caller"), \
                patch("claude_inbox_wake._readiness"), \
                patch("claude_inbox_wake._process_reader", return_value=process_reader):
            result, exit_code = wake.run_hook(
                self.app, io.BytesIO(json.dumps(payload).encode()), BrokenFeedback(),
                clock=lambda: self.now,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(result["outcome"], "uncertain")
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT status FROM claude_inbox_wake_events WHERE token=?",
                                        (batch,)).fetchone()[0], "uncertain")
            self.assertEqual(db.execute("SELECT outcome FROM attempts WHERE message=?",
                                        (message["id"],)).fetchone()[0], "uncertain")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
