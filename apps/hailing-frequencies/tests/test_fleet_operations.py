import contextlib
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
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
        self.cmux = SimpleNamespace(binding=self.bind, command=self.send)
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

    def send(self, agent, message, surface, separator, body):
        self.assertEqual((agent, message, surface, separator), ("agent", "message", self.owner["surface"], "--"))
        self.messages.append(body)
        if self.uncertain:
            raise OSError("lost response")
        return {"id": self.id_string(), "recipient_surface_id": surface, "state": "queued"}

    def tick(self, free, *, send=True, only_sessions=None):
        self.now += 30
        with patch.dict(os.environ, {"CMUX_SURFACE_ID": self.id_string()}):
            fleet.tick(self.app, send, only_sessions, sample=lambda _: SimpleNamespace(free=free))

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
