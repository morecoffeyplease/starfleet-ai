"""Focused restart guards and native-task ordering."""

from pathlib import Path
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

    def test_restart_record_is_private(self):
        with tempfile.TemporaryDirectory() as root:
            record = Path(root) / "result.json"
            restart.publish_record(record, {"state": "held"})
            self.assertEqual(record.stat().st_mode & 0o777, 0o600)
            self.assertEqual(record.read_text(), '{\n  "state": "held"\n}\n')
