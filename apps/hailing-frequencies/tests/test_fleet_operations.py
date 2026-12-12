import contextlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import sys
import unittest
from unittest.mock import patch
import uuid

import fleet_operations as fleet


class FleetOperationsTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.owner = {"session": self.id_string(), "surface": self.id_string(),
                      "workspace": self.id_string(), "harness": "codex", "started_at": 10}
        self.environment = patch.dict(os.environ, {"CMUX_SURFACE_ID": self.owner["surface"],
                                                   "CODEX_THREAD_ID": self.owner["session"]})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.record = {"startedAt": 10, "pid": 20, "pidStartSeconds": 30, "pidStartMicroseconds": 40}
        self.processes = {20: (1, b"codex", 30, 40)}
        process_reader = patch("claude_inbox_wake._process_reader", return_value=self.processes.get)
        process_reader.start()
        self.addCleanup(process_reader.stop)
        caller_pid = patch("os.getppid", return_value=20)
        self.caller_pid = caller_pid.start()
        self.addCleanup(caller_pid.stop)
        self.cmux = SimpleNamespace(binding=self.bind, command=self.send,
                                    native_process_snapshot=self.native_process_snapshot)
        self.app = SimpleNamespace(directory=self.directory, config=lambda: self.config,
                                   locked=contextlib.nullcontext, clock=lambda: self.now, cmux=self.cmux)
        self.config = {"targets": [self.owner], "coordinator": self.owner["session"], "interval": 30}
        self.now = 20
        self.messages = []
        self.bound = True
        self.uncertain = False

    @staticmethod
    def id_string():
        return str(uuid.uuid4()).upper()

    def bind(self, target, *, readiness_policy):
        self.assertEqual(target, self.owner)
        self.assertEqual(readiness_policy, fleet.DISCORD_REPLY_READINESS)
        if not self.bound:
            raise ValueError("Exact route unavailable")

    def native_process_snapshot(self, owner):
        self.assertEqual(owner, self.owner)
        return self.record, {owner["session"]: self.record}

    def send(self, agent, message, surface, separator, body):
        self.assertEqual((agent, message, surface, separator), ("agent", "message", self.owner["surface"], "--"))
        self.messages.append(body)
        if self.uncertain:
            raise OSError("lost response")
        return {"id": self.id_string(), "recipient_surface_id": surface,
                "recipient_workspace_id": self.owner["workspace"], "state": "queued"}

    def tick(self, free, *, send=True, only_sessions=None):
        self.now += 30
        with patch.dict(os.environ, {"CMUX_SURFACE_ID": self.id_string()}):
            fleet.tick(self.app, send, only_sessions, sample=lambda _: SimpleNamespace(free=free))

    def test_inventory_protects_live_owner_and_reports_evidence(self):
        ended = self.id_string()
        owner = {"harness": "codex", "session": self.owner["session"]}
        rows = [
            {"id": "live", "started_at": 10, "owner": owner, "worktree": str(self.directory / "missing")},
            {"id": "ended", "started_at": 10, "owner": {**owner, "session": ended}},
            {"id": "missing", "started_at": 10, "worktree": str(self.directory / "missing")},
            {"id": "unresolved", "started_at": 10,
             "owner": {**owner, "session": self.id_string()}, "worktree": str(self.directory / "missing")},
        ]
        path = self.directory / "inventory.json"
        path.write_text(json.dumps({"kind": "fixture", "list_command": [
            sys.executable, "-c", "import sys; print(sys.argv[1])", json.dumps(rows),
        ]}))
        snapshot = {"truncated": False, "owner_availability": {"agent_sessions": "available"}, "items": [
            {"placement": {"kind": "local"}, "freshness": {"state": "current"}, "agents": [
                {"kind": "codex", "session_id": self.owner["session"], "state": "needs_input"},
                {"kind": "codex", "session_id": ended, "state": "ended"},
            ]},
        ]}
        self.cmux.command = lambda *args: snapshot
        result = fleet.resource_inventory(self.app, path)
        self.assertEqual(result["action"], "report")
        self.assertEqual([row["verdict"] for row in result["resources"]],
                         ["protected", "orphan", "orphan", "unresolved"])
        snapshot["truncated"] = True
        result = fleet.resource_inventory(self.app, path)
        self.assertEqual([row["verdict"] for row in result["resources"]],
                         ["protected", "unresolved", "orphan", "unresolved"])
        self.cmux.command = lambda *args: {}
        result = fleet.resource_inventory(self.app, path)
        self.assertEqual([row["verdict"] for row in result["resources"]],
                         ["unresolved", "unresolved", "orphan", "unresolved"])
        self.assertEqual(list(self.directory.iterdir()), [path])

    def test_notify_reports_only_confirmed_orphans_and_preserves_receipts(self):
        now = {"kind": "fixture", "resources": [
            {"id": "live", "started_at": 10, "verdict": "protected", "reason": "owner_observed_present"},
            {"id": "unknown", "started_at": 10, "verdict": "unresolved", "reason": "insufficient_ownership_evidence"},
            {"id": "gone", "started_at": 10, "verdict": "orphan", "reason": "worktree_missing"},
        ]}
        with patch.object(fleet, "resource_inventory", return_value=now):
            for resource in ("live", "unknown", "absent"):
                with self.assertRaises(ValueError):
                    fleet.notify_resource(self.app, self.directory / "unused", resource)
            self.assertEqual(list(self.directory.iterdir()), [])
            with patch.dict(os.environ, {"CMUX_SURFACE_ID": self.id_string()}):
                with self.assertRaises(ValueError):
                    fleet.notify_resource(self.app, self.directory / "unused", "gone")
            self.processes[21] = (1, b"codex", 31, 41)
            self.caller_pid.return_value = 21
            with self.assertRaisesRegex(ValueError, "Native Codex caller process differs"):
                fleet.notify_resource(self.app, self.directory / "unused", "gone")
            self.assertEqual(self.messages, [])
            self.assertEqual(list(self.directory.iterdir()), [])
            self.caller_pid.return_value = 20
            self.assertEqual(fleet.notify_resource(self.app, self.directory / "unused", "gone")["delivery"],
                             "queued")
            self.assertIn("worktree_missing", self.messages[0])
            now["resources"][2]["started_at"] = 10.0
            self.assertTrue(fleet.notify_resource(self.app, self.directory / "unused", "gone")["duplicate"])
            self.assertEqual(len(self.messages), 1)
            now["resources"][2]["started_at"] = 20
            self.uncertain = True
            self.assertEqual(fleet.notify_resource(self.app, self.directory / "unused", "gone")["delivery"],
                             "uncertain")
            self.uncertain = False
            repeat = fleet.notify_resource(self.app, self.directory / "unused", "gone")
            self.assertEqual(repeat["delivery"], "uncertain")
            self.assertTrue(repeat["duplicate"])
            self.assertIn("Inspect the exact coordinator inbox", repeat["next_action"])
            self.assertEqual(len(self.messages), 2)

    def test_threshold_and_recovery(self):
        fleet.configure(self.app, self.directory, fleet.DEFAULT_THRESHOLD_GB)
        self.tick(11 * fleet.GB)
        self.assertEqual(self.messages, [])
        self.assertTrue(fleet.doctor(self.app)["healthy"])
        self.tick(10 * fleet.GB)
        self.tick(1)
        self.assertEqual(len(self.messages), 1)
        self.assertIn("confirmed-safe Docker resources, retired checkouts and rebuildable caches", self.messages[0])
        self.assertIn("exact item and risk", self.messages[0])
        self.assertEqual(fleet.doctor(self.app)["delivery"], "queued")
        self.tick(11 * fleet.GB)
        self.tick(10 * fleet.GB)
        self.assertEqual(len(self.messages), 2)

    def test_instance_override_and_send_scope(self):
        fleet.configure(self.app, self.directory, 20)
        self.tick(19 * fleet.GB, send=False)
        self.tick(19 * fleet.GB, only_sessions=[])
        self.assertFalse(fleet.doctor(self.app)["healthy"])
        self.assertEqual(self.messages, [])
        self.tick(19 * fleet.GB, only_sessions=[self.owner["session"]])
        self.assertEqual(len(self.messages), 1)
        self.assertEqual(fleet.doctor(self.app)["threshold_bytes"], 20 * fleet.GB)

    def test_stale_or_unavailable_and_uncertain_receipt(self):
        fleet.configure(self.app, self.directory, 10)
        self.assertFalse(fleet.doctor(self.app)["healthy"])
        self.bound = False
        self.tick(10 * fleet.GB)
        self.assertFalse(fleet.doctor(self.app)["healthy"])
        self.assertEqual(self.messages, [])
        self.bound, self.uncertain = True, True
        self.tick(10 * fleet.GB)
        self.tick(10 * fleet.GB)
        self.assertEqual(len(self.messages), 1)
        self.assertEqual(fleet.doctor(self.app)["delivery"], "uncertain")
        self.tick(11 * fleet.GB)
        self.assertTrue(fleet.doctor(self.app)["healthy"])
        self.now += 91
        self.assertFalse(fleet.doctor(self.app)["sample_fresh"])

    def test_foreign_caller_cannot_configure(self):
        with patch.dict(os.environ, {"CODEX_THREAD_ID": self.id_string()}):
            with self.assertRaisesRegex(ValueError, "exact enrolled coordinator"):
                fleet.configure(self.app, self.directory, 10)
        self.assertFalse((self.directory / fleet.CONFIG).exists())
