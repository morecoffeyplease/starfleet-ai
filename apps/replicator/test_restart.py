"""Focused restart guards and native-task ordering."""

from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch

import restart


class RestartTests(unittest.TestCase):
    def test_active_claude_agents_use_the_native_confirmation(self):
        pane = {"surface_id": "pane"}
        transcript = [
            "Background\n2 background agents\n❯ ⏺ Agent One    running\n"
            "  ⏺ Agent Two    running\nctrl+x ctrl+k to stop all agents",
            "ctrl+x ctrl+k again to stop background agents",
            "No tasks currently running",
        ]
        with patch.object(restart, "paste") as paste, patch.object(restart, "key") as key:
            with patch.object(restart, "screen", side_effect=transcript):
                restart.stop_claude_agents(pane, [{"id": "one", "name": "Agent One"}, {"id": "two", "name": "Agent Two"}])
        paste.assert_called_once_with(pane, "/tasks")
        self.assertEqual([args.args[1] for args in key.call_args_list],
                         ["ctrl+x", "ctrl+k", "ctrl+x", "ctrl+k", "escape"])

    def test_unobserved_tasks_do_not_trigger_stop_all(self):
        with patch.object(restart, "paste"), patch.object(restart, "key") as key:
            with patch.object(restart, "screen", return_value="2 background agents\nto stop all agents"):
                with self.assertRaisesRegex(RuntimeError, "inventory"):
                    restart.stop_claude_agents({}, [{"id": "one", "name": "Agent One"}])
        key.assert_called_once_with({}, "escape")

    def test_residual_signal_never_targets_reused_pid_or_zombie(self):
        base = {"pid": 12, "started": "first", "executable": "job", "state": "S"}
        changed = {**base, "started": "second"}
        zombie = {**base, "state": "Z"}
        self.assertFalse(restart.process_matches(changed, base))
        self.assertFalse(restart.process_matches(zombie, base))
        self.assertTrue(restart.process_matches({**base, "parent_pid": 1}, base))

    def test_multiple_live_bindings_are_ambiguous(self):
        row = {"session_id": "a", "runtime_status": "idle", "stored_pid_exists": True}
        with patch.object(restart, "cmux_json", return_value={"sessions": [row, row]}):
            self.assertIsNone(restart.live_session("a"))

    def test_default_composer_hint_does_not_look_like_a_draft(self):
        with patch.object(restart, "screen", return_value="› Ask Codex to do anything"):
            self.assertTrue(restart.composer_empty({}))
        with patch.object(restart, "screen", return_value="❯ An unsent edit"):
            self.assertFalse(restart.composer_empty({}))

    def test_invalid_restart_directory_does_not_start_worker(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            with patch.object(restart, "live_session") as observe, patch.object(restart.subprocess, "Popen") as spawn:
                with self.assertRaisesRegex(RuntimeError, "Cannot resolve restart directory"):
                    restart.request_restart("session", directory / "records", directory / "missing")
            observe.assert_not_called()
            spawn.assert_not_called()
            self.assertFalse((directory / "records").exists())

    def test_requested_cwd_removes_only_stock_resume_prefix(self):
        with tempfile.TemporaryDirectory(prefix="replicator's original ") as root:
            saved = str(Path(root).resolve())
            quoted = "'" + saved.replace("'", "'\\''") + "'"
            payload = "/bin/sh -c 'claude --resume session --permission-mode default'"
            command = f"cd -- {quoted} 2>/dev/null || [ ! -d {quoted} ] && {payload}"
            row = {"agent": "claude", "pid": 12, "cwd": saved, "workspace_id": "workspace",
                   "surface_id": "surface", "session_id": "session"}
            metadata = {"source": "agent-hook", "execution_location": "local", "kind": "claude",
                        "checkpoint_id": "session", "cwd": saved, "command": command}
            caller = {"caller": {"surface_type": "terminal", "surface_ref": "surface"}}
            panel = {"surfaces": [{"ref": "surface", "pane_ref": "pane", "resume_binding": metadata}]}
            with patch.object(restart, "cmux_json", side_effect=[caller, panel, caller, panel]):
                self.assertEqual(restart.resume_binding(row), ("pane", command))
                self.assertEqual(restart.resume_binding(row, "/requested"), ("pane", payload))

            metadata["command"] = payload
            with patch.object(restart, "cmux_json", side_effect=[caller, panel]):
                with self.assertRaisesRegex(RuntimeError, "Cannot change directories"):
                    restart.resume_binding(row, "/requested")

    def test_codex_receives_explicit_directory_without_replacing_resume_flags(self):
        with tempfile.TemporaryDirectory() as root:
            saved = str(Path(root).resolve())
            executable = "/installed/codex"
            payload = f"{executable} resume session --sandbox workspace-write"
            command = f"cd -- '{saved}' 2>/dev/null || [ ! -d '{saved}' ] && {payload}"
            row = {"agent": "codex", "pid": 12, "cwd": saved, "workspace_id": "workspace",
                   "surface_id": "surface", "session_id": "session"}
            metadata = {"source": "agent-hook", "execution_location": "local", "kind": "codex",
                        "checkpoint_id": "session", "cwd": saved, "command": command,
                        "launch_command": {"launcher": "codex", "executable_path": executable}}
            caller = {"caller": {"surface_type": "terminal", "surface_ref": "surface"}}
            panel = {"surfaces": [{"ref": "surface", "pane_ref": "pane", "resume_binding": metadata}]}
            default = ["codex", "resume", "session", "--sandbox", "workspace-write"]
            with patch.object(restart, "cmux_json", side_effect=[caller, panel, caller, panel]):
                self.assertEqual(shlex.split(restart.resume_binding(row)[1]), default)
                self.assertEqual(shlex.split(restart.resume_binding(row, "/new place")[1]),
                                 default + ["--cd", "/new place"])

    def test_restart_record_is_private(self):
        with tempfile.TemporaryDirectory() as root:
            record = Path(root) / "result.json"
            restart.publish_record(record, {"state": "held"})
            self.assertEqual(record.stat().st_mode & 0o777, 0o600)
            self.assertEqual(record.read_text(), '{\n  "state": "held"\n}\n')
