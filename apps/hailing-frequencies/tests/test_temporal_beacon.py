import io
import json
import os
import contextlib
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hailing_frequencies as hf
import quota_alert
import temporal_beacon as tb


def uid():
    return str(uuid.uuid4()).upper()


class Clock:
    def __init__(self, value=1_800_000_000):
        self.value = value

    def __call__(self):
        return self.value


class Host:
    def __init__(self, root):
        self.executable = "cmux"
        self.hook_directory = Path(root)
        self.hold = None
        self.sent = []
        self.before_submit = None
        self.failure = None
        self.activity_value = None

    def binding(self, _target):
        if self.hold:
            raise ValueError(self.hold)

    def activity(self, target):
        if isinstance(self.activity_value, Exception):
            raise self.activity_value
        return self.activity_value

    def submit(self, target, text, on_transport_start=None):
        if self.before_submit:
            self.before_submit()
        if on_transport_start:
            on_transport_start()
        self.sent.append((target, text))
        if self.failure:
            raise self.failure
        return {"submitted": True}


class TemporalBeaconTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.clock = Clock()
        self.target = {"surface": uid(), "workspace": uid(), "session": uid(), "harness": "claude",
                       "label": "pilot", "started_at": 100.0, "cutoff": 100.0}
        self.host = Host(self.root)
        self.app = hf.Monitor(self.root, self.host, clock=self.clock)
        hf.atomic_json(self.root / "config.json", {"version": 1, "targets": [self.target], "coordinator": None,
            "remind_after": 300, "escalate_after": 900, "cooldown": 600, "interval": 5})
        hf.atomic_json(self.root / "claude-hook-sessions.json", {"sessions": {self.target["session"]: {
            "surfaceId": self.target["surface"], "workspaceId": self.target["workspace"],
            "startedAt": self.target["started_at"], "cwd": str(self.root)}},
            "activeSessionsBySurface": {self.target["surface"]: {"sessionId": self.target["session"]}}})
        self.beacon = tb.TemporalBeacon(self.app, self.clock)
        hf.atomic_json(self.root / "timer-last-scan.json", {"at": self.clock.value, "supports_idle": True,
                       "worker_pid": 123, "worker_token": "unit-worker"})
        hf.atomic_json(self.root / "service.json", {"at": self.clock.value, "state": "running",
                       "worker_pid": 123, "worker_token": "unit-worker"})
        leases = patch.object(self.beacon, "worker_leases_held", return_value=True)
        leases.start()
        self.addCleanup(leases.stop)
        self.env = {"CMUX_AGENT_LAUNCH_KIND": "claude", "CLAUDE_CODE_SESSION_ID": self.target["session"],
                    "CMUX_SURFACE_ID": self.target["surface"]}

    def set_timer(self, **kwargs):
        with patch.dict("os.environ", self.env):
            return self.beacon.set(continuation="Continue the bounded task", **kwargs)

    def test_handoff_keeps_due_timer_and_retains_submitted_occurrence(self):
        ordinary = self.set_timer(after="1s")["timer"]
        submitted = self.set_timer(after="1s")["timer"]
        successor = {**self.target, "surface": uid(), "session": uid(), "harness": "codex"}
        config = self.app.config()
        config["targets"].append(successor)
        hf.atomic_json(self.root / "config.json", config)
        hf.atomic_json(self.root / "codex-hook-sessions.json", {"sessions": {successor["session"]: {
            "surfaceId": successor["surface"], "workspaceId": successor["workspace"],
            "startedAt": successor["started_at"], "cwd": str(self.root)}}})
        self.clock.value += 2
        self.beacon.tick(send=False)
        with contextlib.closing(self.beacon.database()) as db:
            db.execute("INSERT INTO timer_occurrences(id,timer_id,sequence,due_at,status,continuation) "
                       "VALUES(?,?,?,?,?,?)", (str(uuid.uuid4()), submitted["id"], 1,
                                               self.clock.value, "submitted", submitted["continuation"]))
        env = {"CMUX_AGENT_LAUNCH_KIND": "codex", "CODEX_THREAD_ID": successor["session"],
               "CMUX_SURFACE_ID": successor["surface"]}
        operation = str(uuid.uuid4())
        old = (self.target["session"], self.target["surface"], self.target["workspace"])
        with patch.dict(os.environ, env):
            moved = self.beacon.transfer(ordinary["id"], *old, operation, "approved fixture")
            self.assertEqual(moved["state"], "moved")
            self.assertTrue(self.beacon.transfer(ordinary["id"], *old, operation, "approved fixture")["idempotent"])
            retained = self.beacon.transfer(submitted["id"], *old, operation, "approved fixture")
            self.assertEqual(retained["state"], "retained")
        self.assertEqual(self.status(submitted["id"]), ("active", ["submitted"]))
        with contextlib.closing(self.beacon.database()) as db:
            db.execute("UPDATE timer_occurrences SET status='received' WHERE timer_id=?", (submitted["id"],))
        with patch.dict(os.environ, env):
            repeated = self.beacon.transfer(submitted["id"], *old, operation, "approved fixture")
        self.assertEqual(repeated, {**retained, "idempotent": True})
        # Keep the old occurrence blocked so the send below isolates the moved timer.
        with contextlib.closing(self.beacon.database()) as db:
            db.execute("UPDATE timer_occurrences SET status='submitted' WHERE timer_id=?", (submitted["id"],))
        self.beacon.tick()
        self.assertEqual([target["session"] for target, _ in self.host.sent], [successor["session"]])
        with patch.dict(os.environ, env):
            target, key, _ = self.beacon.owner()
            observed = self.beacon.inspect(key, ordinary["id"])
        self.assertEqual(observed["timer"]["id"], ordinary["id"])
        self.assertEqual(observed["timer"]["due_at"], ordinary["due_at"])
        self.assertEqual(target["session"], successor["session"])

    def status(self, timer_id):
        with self.beacon.locked(), contextlib.closing(self.beacon.database()) as db:
            db.execute("BEGIN")
            timer = db.execute("SELECT status FROM timers WHERE id=?", (timer_id,)).fetchone()[0]
            occurrences = db.execute("SELECT status FROM timer_occurrences WHERE timer_id=? ORDER BY sequence", (timer_id,)).fetchall()
            db.commit()
            return timer, [row[0] for row in occurrences]

    def activity(self, at=None, state="idle"):
        self.host.activity_value = {"state": state, "last_activity_at":
            datetime.fromtimestamp(self.clock.value if at is None else at, timezone.utc).isoformat()}

    def test_idle_activity_resets_deadline_and_one_receipt_completes_episode(self):
        self.activity()
        timer = self.set_timer(after_idle="50m")["timer"]
        self.clock.value += 2400
        self.activity()
        self.clock.value += 601
        self.assertEqual(self.beacon.tick()["timers"][0]["status"], "waiting_for_idle")
        self.assertFalse(self.host.sent)
        self.clock.value += 2400
        self.beacon.tick()
        self.assertEqual(len(self.host.sent), 1)
        with patch.dict("os.environ", self.env):
            self.beacon.receive(self.beacon.owner()[1], io.StringIO(), timer["id"])
        self.assertEqual(self.status(timer["id"])[0], "completed")
        self.activity()  # The reminder's own response must not create another occurrence.
        self.clock.value += 7200
        self.beacon.tick()
        self.assertEqual(len(self.host.sent), 1)

    def test_doctor_distinguishes_active_holds_from_preserved_history(self):
        active = self.set_timer(after="10s")["timer"]["id"]
        held_history = self.set_timer(after="20s")["timer"]["id"]
        uncertain_history = self.set_timer(after="30s")["timer"]["id"]
        hf.atomic_json(self.root / "last-scan.json", {"mode": "send"})
        with contextlib.closing(self.beacon.database()) as db, db:
            db.executemany("UPDATE timers SET status='canceled' WHERE id=?",
                           [(held_history,), (uncertain_history,)])
            db.executemany(
                "INSERT INTO timer_occurrences(id,timer_id,sequence,due_at,status,continuation) "
                "VALUES(?,?,1,?,?,?)",
                [(uid(), timer_id, self.clock.value, state, "Private pilot continuation")
                 for timer_id, state in (
                     (active, "held"), (held_history, "held"), (uncertain_history, "uncertain"))])

        with patch.dict(os.environ, self.env), patch("service.health", return_value={"healthy": True}):
            report = self.beacon.doctor()
            self.assertFalse(report["healthy"])
            self.assertEqual(report["active_occurrences"], {"held": 1})
            self.assertEqual(report["occurrences"], {"held": 2, "uncertain": 1})
            self.assertEqual(len(report["issues"]), 1)
            self.beacon.cancel(self.beacon.owner()[1], active)
            report = self.beacon.doctor()
            self.assertTrue(report["healthy"])
            self.assertEqual(report["active_occurrences"], {})
            self.assertEqual(report["occurrences"], {"canceled": 1, "held": 1, "uncertain": 1})
            self.assertEqual(self.status(uncertain_history), ("canceled", ["uncertain"]))

    def test_timer_creation_holds_if_enrollment_changes_before_lock(self):
        lock = self.beacon.locked

        @contextlib.contextmanager
        def changed_enrollment():
            config = self.app.config()
            config["targets"] = []
            hf.atomic_json(self.root / "config.json", config)
            with lock():
                yield

        with patch.object(self.beacon, "locked", changed_enrollment):
            with self.assertRaisesRegex(ValueError, "owner enrollment changed"):
                self.set_timer(after="1m")
        with contextlib.closing(self.beacon.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM timers").fetchone()[0], 0)

    def test_activity_reader_matches_exact_session_and_rejects_incomplete_snapshot(self):
        current = {"truncated": False, "owner_availability": {"agent_sessions": "available"}, "items": [
            {"placement": {"kind": "local"}, "projections": [{"panel_id": self.target["surface"],
             "workspace_id": self.target["workspace"]}], "agents": [
                {"kind": "claude", "session_id": uid(), "state": "working", "last_activity_at": "other"},
                {"kind": "claude", "session_id": self.target["session"], "state": "idle",
                 "last_activity_at": "2027-01-01T00:00:00Z"}]}]}
        host = hf.Cmux()
        with patch.object(host, "command", return_value=current):
            self.assertEqual(host.activity(self.target)["last_activity_at"], "2027-01-01T00:00:00Z")
            current["truncated"] = True
            with self.assertRaisesRegex(ValueError, "incomplete"):
                host.activity(self.target)
            current["truncated"] = False
            current["items"][0]["agents"] = current["items"][0]["agents"][:1]
            with self.assertRaisesRegex(ValueError, "unavailable"):
                host.activity(self.target)

    def test_idle_timer_rejects_old_or_stopped_worker_without_breaking_fixed_timers(self):
        self.activity()
        hf.atomic_json(self.root / "timer-last-scan.json", {"at": self.clock.value})
        with self.assertRaisesRegex(ValueError, "Idle-aware worker"):
            self.set_timer(after_idle="1m")
        self.set_timer(after="1m")
        hf.atomic_json(self.root / "timer-last-scan.json", {"at": self.clock.value - 300, "supports_idle": True})
        with self.assertRaisesRegex(ValueError, "Idle-aware worker"):
            self.set_timer(after_idle="1m")

    def test_fresh_marker_rejects_replaced_generation_and_released_lifetime_locks(self):
        self.activity()
        hf.atomic_json(self.root / "service.json", {"at": self.clock.value, "state": "running",
                       "worker_pid": 456, "worker_token": "replacement"})
        with self.assertRaisesRegex(ValueError, "Idle-aware worker"):
            self.set_timer(after_idle="1m")
        hf.atomic_json(self.root / "service.json", {"at": self.clock.value, "state": "running",
                       "worker_pid": 123, "worker_token": "unit-worker"})
        self.beacon.worker_leases_held.return_value = False
        with self.assertRaisesRegex(ValueError, "Idle-aware worker"):
            self.set_timer(after_idle="1m")

    def test_working_session_never_gets_idle_warning_with_old_activity_stamp(self):
        self.activity(state="working")
        timer = self.set_timer(after_idle="1m")["timer"]
        self.clock.value += 70
        self.assertEqual(self.beacon.tick()["timers"][0]["status"], "waiting_for_idle")
        self.assertEqual(self.status(timer["id"]), ("active", []))
        self.assertFalse(self.host.sent)

    def test_idle_rechecks_activity_at_transport_boundary(self):
        self.activity()
        timer = self.set_timer(after_idle="1m")["timer"]
        self.clock.value += 61
        self.host.before_submit = lambda: self.activity()
        self.beacon.tick()
        self.assertEqual(self.status(timer["id"])[1], ["held"])
        self.assertFalse(self.host.sent)

    def test_activity_cancels_stale_held_occurrence_without_canceling_timer(self):
        self.activity()
        timer = self.set_timer(after_idle="1m")["timer"]
        self.clock.value += 61
        self.host.hold = "human draft"
        self.beacon.tick()
        self.host.hold = None
        self.activity()
        self.beacon.tick()
        self.assertEqual(self.status(timer["id"]), ("active", ["canceled"]))
        self.clock.value += 61
        self.beacon.tick()
        self.assertEqual(self.status(timer["id"])[1], ["canceled", "submitted"])

    def test_unknown_future_or_missing_idle_activity_fails_closed(self):
        for activity in [None, {"state": "idle", "last_activity_at": "invalid"},
                         {"state": "ended", "last_activity_at": "2027-01-01T00:00:00Z"}]:
            self.host.activity_value = activity
            with self.subTest(activity=activity), self.assertRaises(ValueError):
                self.set_timer(after_idle="1m")
        self.activity(at=self.clock.value + 300)
        with self.assertRaisesRegex(ValueError, "future"):
            self.set_timer(after_idle="1m")

    def test_idle_observe_scope_cancellation_and_uncertainty_preserve_no_replay(self):
        self.activity()
        timer = self.set_timer(after_idle="1m")["timer"]
        self.clock.value += 61
        self.beacon.tick(send=False)
        self.beacon.tick(only_sessions=[uid()])
        self.assertFalse(self.host.sent)
        self.host.failure = ValueError("transport outcome unknown")
        self.beacon.tick()
        self.beacon.tick()
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.status(timer["id"])[1], ["uncertain"])

    def test_parsers_reject_bad_durations_and_missing_offsets(self):
        for value in ("", "0s", "-1m", "12x", "1e308d"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tb.duration(value)
        for value in ("2027-01-01T12:00:00", "tomorrow", "2027-01-01"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tb.offset_datetime(value)

    def test_offsets_normalize_to_the_same_instant(self):
        left, _ = tb.offset_datetime("2027-01-01T12:00:00-08:00")
        right, _ = tb.offset_datetime("2027-01-01T20:00:00Z")
        self.assertEqual(left, right)

    def test_request_id_is_idempotent_after_relative_and_absolute_deadline_passes(self):
        first = self.set_timer(after="10m", request_id="stable-1")["timer"]
        self.clock.value += 1200
        retry = self.set_timer(after="600s", request_id="stable-1")
        self.assertTrue(retry["idempotent"])
        self.assertEqual(retry["timer"]["id"], first["id"])
        absolute = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(self.clock.value + 60))
        second = self.set_timer(at=absolute, request_id="stable-2")["timer"]
        self.clock.value += 120
        retry_absolute = self.set_timer(at=absolute, request_id="stable-2")
        self.assertTrue(retry_absolute["idempotent"])
        self.assertEqual(retry_absolute["timer"]["id"], second["id"])

    def test_same_request_id_with_different_continuation_is_rejected(self):
        with patch.dict("os.environ", self.env):
            self.beacon.set(after="10m", continuation="first", request_id="stable")
            with self.assertRaisesRegex(ValueError, "different timer parameters"):
                self.beacon.set(after="10m", continuation="second", request_id="stable")

    def test_unrepresentable_finite_duration_fails_before_persisting_timer(self):
        with patch.dict("os.environ", self.env), self.assertRaisesRegex(ValueError, "supported range"):
            self.beacon.set(after="1e100d", continuation="never persisted")
        with contextlib.closing(self.beacon.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM timers").fetchone()[0], 0)

    def test_replacement_cancels_old_live_generation_for_same_owner(self):
        old = self.set_timer(after="10m", replacement_key="checkpoint")["timer"]
        new = self.set_timer(after="20m", replacement_key="checkpoint")["timer"]
        self.assertEqual(self.status(old["id"])[0], "canceled")
        self.assertEqual(self.status(new["id"])[0], "active")

    def test_worker_observe_mode_does_not_consume_timer(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        report = self.beacon.tick(send=False)
        self.assertEqual(report["timers"], [{"timer_id": timer["id"], "status": "would_submit"}])
        self.assertEqual(self.status(timer["id"]), ("active", []))
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"])[1], ["submitted"])

    def test_send_scope_does_not_consume_an_out_of_scope_timer(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        self.beacon.tick(send=True, only_sessions=[uid()])
        self.assertEqual(self.status(timer["id"]), ("active", []))
        self.assertEqual(self.host.sent, [])

    def test_submission_intent_is_visible_before_cmux_submit(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        def observe_intent():
            with contextlib.closing(sqlite3.connect(self.root / "receipts.sqlite3")) as other:
                state = other.execute("SELECT status,attempted_at FROM timer_occurrences WHERE timer_id=?", (timer["id"],)).fetchone()
            self.assertEqual(state, ("uncertain", self.clock.value))
        self.host.before_submit = observe_intent
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"])[1], ["submitted"])

    def test_uncertain_submit_is_never_automatically_replayed(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        self.host.failure = TimeoutError("outcome unknown")
        self.beacon.tick(send=True)
        self.host.failure = None
        self.clock.value += 50
        self.beacon.tick(send=True)
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.status(timer["id"])[1], ["uncertain"])

    def test_held_occurrence_retries_once_safe_and_expires_at_until(self):
        timer = self.set_timer(every="10s", until="2027-01-15T10:00:00Z")["timer"]
        self.clock.value += 11
        self.host.hold = "Human draft"
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"])[1], ["held"])
        self.host.hold = None
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"])[1], ["submitted"])
        self.assertEqual(len(self.host.sent), 1)

        held = self.set_timer(every="10s", until="2027-01-15T10:00:00Z")["timer"]
        self.clock.value += 11
        self.host.hold = "permission prompt"
        self.beacon.tick(send=True)
        self.clock.value = tb.offset_datetime("2027-01-15T10:00:00Z")[0]
        self.beacon.tick(send=True)
        self.assertEqual(self.status(held["id"]), ("expired", ["expired"]))

    def test_restart_catches_up_one_missed_recurrence_after_receipt(self):
        timer = self.set_timer(every="10s")["timer"]
        self.clock.value += 101
        self.beacon.tick(send=True)
        self.beacon.tick(send=True)
        self.assertEqual(len(self.host.sent), 1)
        output = io.StringIO()
        with patch.dict("os.environ", self.env):
            self.beacon.receive(timer["owner_key"], output, timer["id"])
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["continuation"], "Continue the bounded task")
        self.beacon.tick(send=True)
        self.assertEqual(len(self.host.sent), 1)
        with self.beacon.locked(), contextlib.closing(self.beacon.database()) as db:
            next_due = db.execute("SELECT due_at FROM timers WHERE id=?", (timer["id"],)).fetchone()[0]
        self.assertGreater(next_due, self.clock.value)
        self.clock.value = next_due
        self.beacon.tick(send=True)
        self.assertEqual(len(self.host.sent), 2)
        self.assertEqual(self.status(timer["id"])[1], ["received", "submitted"])

    def test_first_recurrence_missed_past_until_expires_without_dispatch(self):
        until = self.clock.value + 20
        until_text = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(until))
        timer = self.set_timer(every="10s", until=until_text)["timer"]
        self.clock.value = until + 10
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"]), ("expired", []))
        self.assertEqual(self.host.sent, [])

    def test_until_expiration_preserves_prior_received_occurrence(self):
        until = self.clock.value + 35
        until_text = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(until))
        timer = self.set_timer(every="10s", until=until_text)["timer"]
        self.clock.value += 11
        self.beacon.tick(send=True)
        with patch.dict("os.environ", self.env):
            self.beacon.receive(timer["owner_key"], io.StringIO(), timer["id"])
        self.clock.value = until + 1
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"]), ("expired", ["received"]))
        self.assertEqual(len(self.host.sent), 1)

    def test_receipt_is_written_only_after_complete_output_and_binding_recheck(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        self.beacon.tick(send=True)
        class BrokenOutput:
            def write(self, _value):
                return 0
            def flush(self):
                self.fail("flush must not run after a short write")
        with patch.dict("os.environ", self.env), self.assertRaisesRegex(ValueError, "incomplete"):
            self.beacon.receive(timer["owner_key"], BrokenOutput(), timer["id"])
        self.assertEqual(self.status(timer["id"])[1], ["submitted"])

        class ChangedBinding(Host):
            def __init__(self, root):
                super().__init__(root)
                self.checks = 0
            def binding(self, target):
                self.checks += 1
                if self.checks == 2:
                    raise ValueError("generation changed")
        changed = ChangedBinding(self.root)
        self.app.cmux = changed
        with patch.dict("os.environ", self.env), self.assertRaisesRegex(ValueError, "generation changed"):
            self.beacon.receive(timer["owner_key"], io.StringIO(), timer["id"])
        self.assertEqual(self.status(timer["id"])[1], ["submitted"])

    def test_cancel_blocks_old_receive_and_generation_change_holds_delivery(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        self.beacon.tick(send=True)
        self.beacon.cancel(timer["owner_key"], timer["id"])
        with patch.dict("os.environ", self.env), self.assertRaisesRegex(ValueError, "canceled"):
            self.beacon.receive(timer["owner_key"], io.StringIO(), timer["id"])

        stale = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        self.host.hold = "Session generation changed"
        self.beacon.tick(send=True)
        self.assertEqual(self.status(stale["id"]), ("active", ["held"]))
        self.assertEqual(len(self.host.sent), 1)

    def test_native_worktree_change_holds_pre_dispatch(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        hook_path = self.root / "claude-hook-sessions.json"
        store = json.loads(hook_path.read_text())
        store["sessions"][self.target["session"]]["cwd"] = str(self.root.parent)
        hf.atomic_json(hook_path, store)
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"]), ("active", ["held"]))
        self.assertEqual(self.host.sent, [])

    def test_final_guard_race_is_held_before_paste_and_retries_safely(self):
        timer = self.set_timer(after="10s")["timer"]
        self.clock.value += 11
        cmux = hf.Cmux(hook_directory=self.root)
        checks = [0]
        pastes = []
        def guard(_target):
            checks[0] += 1
            if checks[0] == 2:
                raise ValueError("Human draft appeared before final submit")
        cmux.binding = guard
        cmux.command = lambda *args: pastes.append(args) or {"submitted": True}
        self.app.cmux = cmux
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"]), ("active", ["held"]))
        self.assertEqual(pastes, [])
        cmux.binding = lambda _target: True
        self.beacon.tick(send=True)
        self.assertEqual(self.status(timer["id"])[1], ["submitted"])
        self.assertEqual(pastes[0][0], "paste")

    def test_exact_owner_inference_refuses_mismatched_harness_and_surface(self):
        with patch.dict("os.environ", {**self.env, "CMUX_SURFACE_ID": uid()}):
            with self.assertRaisesRegex(ValueError, "differs from its enrolled"):
                self.beacon.owner()
        with patch.dict("os.environ", {"CMUX_AGENT_LAUNCH_KIND": "codex", "CMUX_SURFACE_ID": self.target["surface"]}, clear=True):
            with self.assertRaisesRegex(ValueError, "Missing verified CODEX_THREAD_ID"):
                self.beacon.owner()

    def test_opencode_timer_owner_requires_exact_seeded_session_and_workspace(self):
        target = {**self.target, "session": "ses_TemporalFixture42", "harness": "opencode",
                  "api_url": "http://127.0.0.1:4096", "password_file": str(self.root / "password"),
                  "expected_server_pid": 12345, "session_directory": str(self.root),
                  "worktree_directory": str(self.root), "parent_task_id": "task:temporal-fixture"}
        hf.atomic_json(self.root / "config.json", {"version": 1, "targets": [target], "coordinator": None,
            "remind_after": 300, "escalate_after": 900, "cooldown": 600, "interval": 5})
        hf.atomic_json(self.root / "opencode-hook-sessions.json", {"sessions": {target["session"]: {
            "surfaceId": target["surface"], "workspaceId": target["workspace"],
            "startedAt": target["started_at"], "cwd": str(self.root)}}})
        env = {"CMUX_AGENT_LAUNCH_KIND": "opencode", "CMUX_SURFACE_ID": target["surface"],
               "CMUX_WORKSPACE_ID": target["workspace"]}
        with patch.dict("os.environ", env, clear=True):
            with self.assertRaisesRegex(ValueError, "OPENCODE_SESSION_ID"):
                self.beacon.owner(verify=False)
        env["OPENCODE_SESSION_ID"] = target["session"]
        with patch.dict("os.environ", env, clear=True):
            owner, _key, _worktree = self.beacon.owner(verify=False)
        self.assertEqual(owner["session"], target["session"])

    def test_opencode_cli_set_allows_busy_identity_but_delivery_stays_strict(self):
        target = {**self.target, "session": "ses_TemporalBusyFixture42", "harness": "opencode",
                  "api_url": "http://127.0.0.1:4096", "password_file": str(self.root / "password"),
                  "expected_server_pid": 12345, "session_directory": str(self.root),
                  "worktree_directory": str(self.root), "parent_task_id": "task:temporal-busy-fixture",
                  "delivery_policy": "native_empty_composer"}
        hf.atomic_json(self.root / "config.json", {"version": 1, "targets": [target], "coordinator": None,
            "remind_after": 300, "escalate_after": 900, "cooldown": 600, "interval": 5})
        hf.atomic_json(self.root / "opencode-hook-sessions.json", {"sessions": {target["session"]: {
            "surfaceId": target["surface"], "workspaceId": target["workspace"],
            "startedAt": target["started_at"], "cwd": str(self.root), "agentLifecycle": "running"}}})
        current = {"truncated": False, "owner_availability": {"agent_sessions": "available"}, "items": [{
            "placement": {"kind": "local"},
            "projections": [{"panel_id": target["surface"], "workspace_id": target["workspace"]}],
            "agents": [{"kind": "opencode", "session_id": target["session"], "state": "working"}]}]}
        cmux = hf.Cmux(hook_directory=self.root)

        def command(*args):
            if args == ("current", "--limit", "200"):
                return current
            if len(args) == 3 and args[0] == "rpc" and args[1] == "agent.message.settings":
                return {"messages_enabled": True, "receiving": True, "workspace_receiving": True}
            raise AssertionError(f"Unexpected CMUX command: {args!r}")

        cmux.command = command
        env = {"CMUX_AGENT_LAUNCH_KIND": "opencode", "OPENCODE_SESSION_ID": target["session"],
               "CMUX_SURFACE_ID": target["surface"], "CMUX_WORKSPACE_ID": target["workspace"]}
        args = ["--state-dir", str(self.root), "temporal", "set", "--after", "2m",
                "--message", "Resume the bounded task"]

        with patch.object(hf, "Cmux", return_value=cmux), \
             patch.object(hf, "opencode_identity_binding", return_value=object()), \
             patch.object(hf, "opencode_binding", side_effect=ValueError("session_busy")), \
             patch.dict("os.environ", env, clear=True):
            result = hf.main(args)

            # The caller must still match the exact enrolled session, surface, and workspace.
            for key, value in (("OPENCODE_SESSION_ID", "ses_WrongOwnerFixture42"),
                               ("CMUX_SURFACE_ID", uid()), ("CMUX_WORKSPACE_ID", uid())):
                wrong_env = {**env, key: value}
                with patch.dict("os.environ", wrong_env, clear=True), self.assertRaises(ValueError):
                    hf.main(args)

            # Native generation and API identity remain mandatory for creation.
            hf.atomic_json(self.root / "opencode-hook-sessions.json", {"sessions": {target["session"]: {
                "surfaceId": target["surface"], "workspaceId": target["workspace"],
                "startedAt": target["started_at"] + 1, "cwd": str(self.root), "agentLifecycle": "running"}}})
            with self.assertRaisesRegex(ValueError, "generation changed"):
                hf.main(args)
            hf.atomic_json(self.root / "opencode-hook-sessions.json", {"sessions": {target["session"]: {
                "surfaceId": target["surface"], "workspaceId": target["workspace"],
                "startedAt": target["started_at"], "cwd": str(self.root), "agentLifecycle": "running"}}})
            with patch.object(hf, "opencode_identity_binding", side_effect=ValueError("session_id_mismatch")), \
                 self.assertRaisesRegex(ValueError, "session_id_mismatch"):
                hf.main(args)

            self.assertEqual(result["timer"]["session"], target["session"])
            self.assertEqual(result["timer"]["started_at"], target["started_at"])
            self.assertEqual(len(self.beacon.list(result["timer"]["owner_key"])["timers"]), 1)

            # A busy API session remains a hard hold when the due timer reaches delivery.
            self.beacon.app.cmux = cmux
            self.clock.value += 121
            with patch.object(cmux, "submit", wraps=cmux.submit) as submit:
                report = self.beacon.tick(send=True)
            self.assertEqual(report["timers"][0]["status"], "held")
            self.assertIn("session_busy", report["timers"][0]["detail"])
            submit.assert_not_called()
            self.assertEqual(self.status(result["timer"]["id"])[1], ["held"])

    def test_concurrent_timer_mutation_fails_with_actionable_retry(self):
        stream = (self.root / "timers.lock").open("a")
        hf.fcntl.flock(stream, hf.fcntl.LOCK_EX | hf.fcntl.LOCK_NB)
        try:
            with self.assertRaisesRegex(ValueError, "retry shortly"):
                self.beacon.list(":")
        finally:
            hf.fcntl.flock(stream, hf.fcntl.LOCK_UN)
            stream.close()

    def test_cli_set_list_inspect_cancel_and_receive_use_the_exact_owner(self):
        class CliHost(Host):
            pass
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(hf, "Cmux", return_value=CliHost(self.root)), patch.dict("os.environ", self.env):
            with redirect_stdout(output), redirect_stderr(errors):
                set_result = hf.main(["--state-dir", str(self.root), "temporal", "set", "--after", "10s",
                                      "--request-id", "cli-request", "--message", "Resume the issue"])
                timer_id = set_result["timer"]["id"]
                self.assertIn("due_at_local", set_result["timer"])
                self.assertEqual(set_result["delivery_capability"]["transport"], "guarded_cmux")
                self.assertEqual(len(hf.main(["--state-dir", str(self.root), "temporal", "list"])["timers"]), 1)
                self.assertEqual(hf.main(["--state-dir", str(self.root), "temporal", "inspect", timer_id])["timer"]["id"], timer_id)
                self.beacon.clock.value += 11
                self.beacon.tick(send=True)
                hf.main(["--state-dir", str(self.root), "temporal", "receive", "--timer-id", timer_id])
                self.assertEqual(json.loads(output.getvalue())["continuation"], "Resume the issue")
                self.assertIn('"received"', errors.getvalue())
                canceled = hf.main(["--state-dir", str(self.root), "temporal", "cancel", timer_id])
                self.assertEqual(canceled["status"], "completed")

    def test_coordinator_cli_cancels_one_exact_foreign_timer_with_audited_reason(self):
        timer_id = self.set_timer(after="10s")["timer"]["id"]
        other_id = self.set_timer(after="20s")["timer"]["id"]
        actor = dict(self.target, session=uid(), surface=uid(), label="coordinator")
        actor_env = dict(self.env, CLAUDE_CODE_SESSION_ID=actor["session"], CMUX_SURFACE_ID=actor["surface"])
        config = self.app.config()
        config["targets"].append(actor)
        config_path = self.root / "config.json"
        hf.atomic_json(config_path, config)
        store_path = self.root / "claude-hook-sessions.json"
        store = json.loads(store_path.read_text())
        store["sessions"][actor["session"]] = {"surfaceId": actor["surface"], "workspaceId": actor["workspace"],
                                               "startedAt": actor["started_at"], "cwd": str(self.root)}
        store["activeSessionsBySurface"][actor["surface"]] = {"sessionId": actor["session"]}
        hf.atomic_json(store_path, store)
        states = ["pending", "held", "submitted", "uncertain", "received", "canceled", "expired"]
        with self.beacon.locked(), contextlib.closing(self.beacon.database()) as db:
            with db:
                db.executemany("INSERT INTO timer_occurrences(id,timer_id,sequence,due_at,status,continuation) "
                               "VALUES(?,?,?,?,?,?)",
                               [(uid(), timer_id, index, float(index), status, "Private continuation")
                                for index, status in enumerate(states, 1)])
        command = ["--state-dir", str(self.root), "temporal", "cancel", timer_id]
        preflight = ["--state-dir", str(self.root), "temporal", "cancel-preflight", timer_id]
        reason = "Idle reminder belongs to an ended session"
        approval = ["--reason", reason, "--approval-reference", "fixture exact timer approval"]
        with patch.object(hf, "Cmux", return_value=self.host), patch.dict("os.environ", actor_env):
            with self.assertRaisesRegex(ValueError, "currently enrolled Hailing Frequencies coordinator"):
                hf.main(preflight)
            with self.assertRaisesRegex(ValueError, "currently enrolled Hailing Frequencies coordinator"):
                hf.main([*command, *approval])
            config["coordinator"] = actor["session"]
            hf.atomic_json(config_path, config)
            for args in ([], ["--reason", " 	"]):
                with self.assertRaisesRegex(ValueError, "nonblank --reason"):
                    hf.main([*command, *args])
            self.host.hold = "Session generation changed"
            with self.assertRaisesRegex(ValueError, "Session generation changed"):
                hf.main(preflight)
            self.host.hold = None
            with self.assertRaisesRegex(ValueError, "Timer belongs to another exact owner"):
                hf.main([*preflight[:3], "inspect", timer_id])
            unknown_id = uid().lower()
            self.assertEqual(hf.main([*preflight[:-1], unknown_id]),
                             {"timer_id": unknown_id, "status": "unknown"})
            preview = hf.main(preflight)
            self.assertEqual(preview["status"], "active")
            self.assertEqual(preview["owner_session"], self.target["session"])
            self.assertNotIn("Private continuation", json.dumps(preview))
            self.assertNotIn("occurrences", preview)
            with self.assertRaisesRegex(ValueError, "approval-reference"):
                hf.main([*command, "--reason", reason, "--preflight-digest", preview["preflight_digest"]])
            with self.assertRaisesRegex(ValueError, "preflight-digest"):
                hf.main([*command, *approval])
            with contextlib.closing(self.beacon.database()) as db:
                self.assertEqual(db.execute("SELECT status FROM timers WHERE id=?", (timer_id,)).fetchone(),
                                 ("active",))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM timer_cancellations").fetchone(), (0,))
                with db:
                    db.execute("UPDATE timers SET updated_at=updated_at+1 WHERE id=?", (timer_id,))
            with self.assertRaisesRegex(ValueError, "changed after preflight"):
                hf.main([*command, *approval, "--preflight-digest", preview["preflight_digest"]])
            reviewed = hf.main(preflight)
            arguments = [*command, *approval, "--preflight-digest", reviewed["preflight_digest"]]
            result = hf.main(arguments)
            self.assertEqual(result["status"], "canceled")
            self.assertFalse(result["submitted_input_recallable"])
            audit = result["coordinator_cancellation"]
            self.assertEqual(audit["canceled_by_session"], actor["session"])
            self.assertEqual(audit["reason"], reason)
            self.assertEqual(audit["preflight_digest"], reviewed["preflight_digest"])
            self.assertEqual(hf.main(arguments)["coordinator_cancellation"], audit)
            inactive = hf.main(preflight)
            self.assertEqual(inactive["status"], "canceled")
            self.assertEqual(hf.main([*command, *approval, "--preflight-digest", inactive["preflight_digest"]])
                             ["coordinator_cancellation"], audit)
        with patch.object(hf, "Cmux", return_value=self.host), patch.dict("os.environ", self.env):
            inspection = hf.main(["--state-dir", str(self.root), "temporal", "inspect", timer_id])
            self.assertEqual(inspection["coordinator_cancellation"], audit)
            self.assertEqual([item["status"] for item in inspection["occurrences"]],
                             ["canceled", "canceled", *states[2:]])
            self.assertEqual(hf.main(["--state-dir", str(self.root), "temporal", "inspect", other_id])
                             ["timer"]["status"], "active")
            self.assertEqual(self.set_timer(after="30s")["timer"]["status"], "active")

    def publish_quota(self, remaining, reset_at, *, observed_at=None):
        self.beacon.quota_cache = self.root / "rate-limits.json"
        payload = {"ts": self.clock.value if observed_at is None else observed_at,
                   "rate_limits": {"seven_day": {"used_percentage": 100 - remaining,
                                                "resets_at": reset_at}}}
        hf.atomic_json(self.beacon.quota_cache, payload)
        return self.beacon.quota_cache

    def watch_quota(self, threshold=None):
        with patch.dict("os.environ", self.env):
            return self.beacon.quota_watch("Save the checkpoint", threshold=threshold)

    def receive_quota(self, timer_id):
        output = io.StringIO()
        with patch.dict("os.environ", self.env):
            self.beacon.receive(self.beacon.owner()[1], output, timer_id)
        return json.loads(output.getvalue())

    def test_worktree_quota_cli_default_off_defers_busy_owner_and_receipts_once(self):
        cli = ["--state-dir", str(self.root), "temporal"]
        reset = self.clock.value + 3600
        self.publish_quota(5, reset)
        self.activity(state="working")
        with patch.object(hf, "Cmux", return_value=self.host), \
             patch.object(tb, "TemporalBeacon", return_value=self.beacon), \
             patch.dict("os.environ", self.env):
            self.assertEqual(self.beacon.tick()["timers"], [])
            policy = hf.main([*cli, "quota-worktree", "--at-or-below", "5"])
            self.assertEqual(policy["worktree_policy"]["canonical_worktree"], str(self.root.resolve()))
            self.assertTrue(policy["watch"]["worktree_default"])
            self.assertFalse(policy["delivery_capability"]["supports_worktree_quota"])
            self.publish_quota(6, reset)
            self.assertEqual(self.beacon.tick()["timers"], [])
            self.clock.value += 1
            self.publish_quota(5, reset)
            deferred = self.beacon.tick()["timers"][0]
            self.assertEqual(deferred["status"], "waiting_for_idle")
            self.assertEqual(self.host.sent, [])
            self.clock.value += 181
            self.activity(at=self.clock.value - 2)
            self.assertEqual(self.beacon.tick()["timers"][0]["status"], "held")
            self.assertEqual(self.host.sent, [])
            self.publish_quota(5, reset)
            sent = self.beacon.tick()["timers"][0]
            self.assertEqual(sent["status"], "submitted")
            self.assertEqual(sent["timer_id"], deferred["timer_id"])
            self.assertEqual(self.host.sent[0][0], self.target)
            receipt = self.receive_quota(sent["timer_id"])
            self.assertEqual(receipt["quota_observation"]["remaining_percent"], 5)
            self.assertIn("manual Replicator handoff", receipt["continuation"])
            self.assertFalse(receipt["receipt_means_task_completed"])
            self.clock.value += 1
            self.publish_quota(4, reset)
            self.assertEqual(self.beacon.tick()["timers"], [])
            self.assertEqual(len(self.host.sent), 1)
            self.clock.value = reset + 1
            self.publish_quota(4, reset + 7 * 86400)
            next_week = self.beacon.tick()["timers"][0]
            self.assertEqual(next_week["status"], "submitted")
            self.assertNotEqual(next_week["timer_id"], sent["timer_id"])

    def test_worktree_quota_override_and_disable_preserve_exact_uncertain_alert(self):
        reset = self.clock.value + 3600
        self.activity(at=self.clock.value - 2)
        self.publish_quota(3, reset)
        with patch.dict("os.environ", self.env):
            self.beacon.quota_worktree(5)
            override = self.beacon.quota_watch("Owner threshold", 2)
            self.assertEqual(override["watch"]["threshold"], 2)
            self.assertEqual(self.beacon.quota_status()["worktree_policy"]["threshold"], 5)
            self.assertEqual(self.beacon.tick()["timers"], [])
            self.beacon.quota_stop()
            self.beacon.quota_worktree(5)
            self.host.failure = ValueError("native result unknown")
            uncertain = self.beacon.tick()["timers"][0]
            self.assertEqual(uncertain["status"], "uncertain")
            with self.assertRaisesRegex(ValueError, "Settle the active worktree quota alert"):
                self.beacon.quota_watch("Owner threshold", 2)
            disabled = self.beacon.quota_worktree(None)
            self.assertIsNone(disabled["worktree_policy"])
            self.assertFalse(disabled["watch"]["active"])
            self.assertEqual(self.status(uncertain["timer_id"]), ("active", ["uncertain"]))
            self.host.failure = None
            self.beacon.quota_worktree(5)
            self.assertEqual(self.beacon.tick()["timers"], [])
            self.assertEqual(len(self.host.sent), 1)
            self.assertEqual(self.receive_quota(uncertain["timer_id"])["quota_observation"]["remaining_percent"], 3)

    def worktree_quota_successor(self):
        other = {**self.target, "session": uid(), "surface": uid()}
        config = self.app.config()
        config["targets"].append(other)
        hf.atomic_json(self.root / "config.json", config)
        hooks = self.root / "claude-hook-sessions.json"
        records = json.loads(hooks.read_text())
        records["sessions"][other["session"]] = {
            "surfaceId": other["surface"], "workspaceId": other["workspace"],
            "startedAt": other["started_at"], "cwd": str(self.root),
        }
        hf.atomic_json(hooks, records)
        return other, config, {**self.env, "CLAUDE_CODE_SESSION_ID": other["session"],
                               "CMUX_SURFACE_ID": other["surface"]}

    def test_worktree_quota_successor_must_wait_for_retirement_and_receipt(self):
        reset = self.clock.value + 3600
        self.publish_quota(5, reset)
        self.activity(at=self.clock.value - 2)
        with patch.dict("os.environ", self.env):
            self.beacon.quota_worktree(5)
        other, config, successor_env = self.worktree_quota_successor()
        with patch.dict("os.environ", successor_env):
            with self.assertRaisesRegex(ValueError, "belongs to another exact enrolled owner"):
                self.beacon.quota_worktree(6)
            self.assertNotIn("worktree_policy", self.beacon.quota_status())
        alert = self.beacon.tick()["timers"][0]
        self.assertEqual(alert["status"], "submitted")
        hf.atomic_json(self.root / "config.json", {**config, "targets": [other]})
        with patch.dict("os.environ", successor_env):
            with self.assertRaisesRegex(ValueError, "Settle the predecessor"):
                self.beacon.quota_worktree(6)
        self.assertEqual(self.status(alert["timer_id"]), ("active", ["submitted"]))
        hf.atomic_json(self.root / "config.json", config)
        self.receive_quota(alert["timer_id"])
        hf.atomic_json(self.root / "config.json", {**config, "targets": [other]})
        with patch.dict("os.environ", successor_env):
            successor = self.beacon.quota_worktree(6)
        self.assertEqual(successor["watch"]["last_alert_reset"], reset)
        self.clock.value += 1
        self.publish_quota(5, reset)
        self.assertEqual(self.beacon.tick()["timers"], [])
        self.assertEqual(self.status(alert["timer_id"]), ("completed", ["received"]))

    def test_worktree_quota_can_rearm_for_successor_before_first_alert(self):
        with patch.dict("os.environ", self.env):
            old = self.beacon.quota_worktree(5)
        other, config, successor_env = self.worktree_quota_successor()
        hf.atomic_json(self.root / "config.json", {**config, "targets": [other]})
        with patch.dict("os.environ", successor_env):
            self.assertEqual(self.beacon.quota_worktree(4)["watch"]["threshold"], 4)
        with contextlib.closing(self.beacon.database()) as db:
            self.assertFalse(tb.quota_alert.get_watch(db, old["watch"]["owner_key"])["active"])

    def test_worktree_quota_holds_enrollment_lock_through_successor_rearm(self):
        with patch.dict("os.environ", self.env):
            self.beacon.quota_worktree(5)
        other, config, successor_env = self.worktree_quota_successor()
        hf.atomic_json(self.root / "config.json", {**config, "targets": [other]})
        competitor = hf.Monitor(self.root, self.host, clock=self.clock)
        activate = tb.quota_alert.activate_watch

        def activate_while_enrollment_is_attempted(*args):
            with self.assertRaises(hf.LockBusyError):
                with competitor.locked():
                    hf.atomic_json(self.root / "config.json", config)
            return activate(*args)

        with patch.dict("os.environ", successor_env), patch.object(
                tb.quota_alert, "activate_watch", side_effect=activate_while_enrollment_is_attempted):
            successor = self.beacon.quota_worktree(4)
        self.assertEqual(successor["watch"]["session"], other["session"])
        self.assertEqual(self.app.config()["targets"], [other])

    def test_worktree_quota_rechecks_threshold_and_reset_at_native_submission(self):
        reset = self.clock.value + 3600
        self.activity(at=self.clock.value - 2)
        self.publish_quota(5, reset)
        with patch.dict("os.environ", self.env):
            self.beacon.quota_worktree(5)
        self.host.before_submit = lambda: self.publish_quota(6, reset)
        moved = self.beacon.tick()["timers"][0]
        self.assertEqual(moved["status"], "held")
        self.assertIn("above its threshold", moved["detail"])
        self.clock.value += 1
        self.publish_quota(5, reset)
        self.host.before_submit = lambda: self.publish_quota(5, reset + 7 * 86400)
        rotated = self.beacon.tick()["timers"][0]
        self.assertEqual(rotated["occurrence_id"], moved["occurrence_id"])
        self.assertEqual(rotated["status"], "held")
        self.assertIn("reset changed", rotated["detail"])
        self.assertEqual(self.host.sent, [])
        self.host.before_submit = None
        self.assertEqual(self.beacon.tick()["timers"][0]["status"], "expired")
        self.assertEqual(self.beacon.tick()["timers"][0]["status"], "submitted")
        self.assertEqual(len(self.host.sent), 1)

    def test_quota_cli_setup_status_receive_and_stop(self):
        reset = self.clock.value + 3600
        cache = self.publish_quota(2, reset, observed_at=self.clock.value - 181)
        cli = ["--state-dir", str(self.root), "temporal"]
        with patch.object(hf, "Cmux", return_value=self.host), \
             patch.object(tb, "TemporalBeacon", return_value=self.beacon), \
             patch.dict("os.environ", self.env):
            self.assertIsNone(hf.main([*cli, "quota-status"])["watch"])
            self.assertFalse((self.root / "receipts.sqlite3").exists())
            watch = hf.main([*cli, "quota-watch", "--at-or-below", "3", "--message", "Save checkpoints"])
            self.assertEqual(watch["watch"]["threshold"], 3)
            self.assertFalse(hf.main([*cli, "quota-status"])["sample"]["available"])
            self.beacon.tick()
            self.assertEqual(self.host.sent, [])

            self.publish_quota(2, reset)
            before = cache.read_bytes()
            event = self.beacon.tick()["timers"][0]
            self.assertIn("temporal receive --timer-id " + event["timer_id"], self.host.sent[0][1])
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(io.StringIO()):
                hf.main([*cli, "receive", "--timer-id", event["timer_id"]])
            self.assertEqual(json.loads(output.getvalue())["quota_observation"]["remaining_percent"], 2)
            self.assertTrue(hf.main([*cli, "quota-stop"])["stopped"])
            self.assertEqual(cache.read_bytes(), before)

    def test_quota_change_watch_baselines_and_coalesces_while_awaiting_receipt(self):
        reset = self.clock.value + 3600
        cache = self.publish_quota(12, reset)
        self.watch_quota()
        self.assertTrue(self.watch_quota()["idempotent"])
        self.beacon.tick()
        self.clock.value += 1
        self.publish_quota(12, reset)
        self.beacon.tick()
        self.assertEqual(self.host.sent, [])

        self.clock.value += 1
        self.publish_quota(11, reset)
        update = self.beacon.tick()["timers"][0]
        self.assertEqual(update["status"], "submitted")
        self.assertEqual(self.host.sent[0][0]["session"], self.target["session"])
        self.clock.value += 1
        self.publish_quota(10, reset)
        self.clock.value += 1
        self.publish_quota(9, reset)
        before = cache.read_bytes()
        self.beacon.tick()
        self.assertEqual(len(self.host.sent), 1)

        receipt = self.receive_quota(update["timer_id"])
        self.assertEqual(receipt["quota_observation"]["remaining_percent"], 11)
        self.assertIn("Save the checkpoint", receipt["continuation"])
        self.assertFalse(receipt["receipt_means_task_completed"])

        next_update = self.beacon.tick()["timers"][0]
        self.assertEqual(next_update["status"], "submitted")
        self.assertEqual(self.receive_quota(next_update["timer_id"])["quota_observation"]["remaining_percent"], 9)
        self.assertEqual(cache.read_bytes(), before)

        self.clock.value = reset + 1
        new_reset = reset + 7 * 86400
        self.publish_quota(9, new_reset)
        event = self.beacon.tick()["timers"][0]
        self.assertEqual(self.receive_quota(event["timer_id"])["quota_observation"]["resets_at"], new_reset)

    def test_quota_threshold_holds_deduplicates_and_rearms_next_week_after_restart(self):
        reset = self.clock.value + 3600
        cache = self.publish_quota(3, reset)
        self.watch_quota(3)
        self.host.hold = "Human draft"
        held = self.beacon.tick()["timers"][0]
        self.assertEqual(held["status"], "held")
        self.assertEqual(self.host.sent, [])

        self.beacon = tb.TemporalBeacon(self.app, self.clock)
        self.beacon.quota_cache = cache
        self.clock.value += 181
        self.host.hold = None
        sent = self.beacon.tick()["timers"][0]
        self.assertEqual(sent["occurrence_id"], held["occurrence_id"])
        receipt = self.receive_quota(sent["timer_id"])
        self.assertEqual(receipt["quota_observation"]["resets_at"], reset)
        self.assertEqual(receipt["quota_observation"]["remaining_percent"], 3)

        with patch.dict("os.environ", self.env):
            self.assertTrue(self.beacon.quota_stop()["stopped"])
        self.assertFalse(self.watch_quota(3)["idempotent"])
        self.publish_quota(2, reset)
        self.beacon.tick()
        self.assertEqual(len(self.host.sent), 1)

        self.clock.value = reset + 1
        new_reset = reset + 7 * 86400
        self.publish_quota(40, new_reset)
        self.beacon.tick()
        self.assertEqual(len(self.host.sent), 1)
        self.clock.value += 1
        self.publish_quota(2.5, new_reset)
        latest = self.beacon.tick()["timers"][0]
        self.assertEqual(latest["status"], "submitted")
        self.assertEqual(self.receive_quota(latest["timer_id"])["quota_observation"]["resets_at"], new_reset)

    def test_quota_uncertain_send_is_not_replayed_or_discarded_on_stop(self):
        reset = self.clock.value + 3600
        cache = self.publish_quota(2, reset)
        self.watch_quota(3)
        self.beacon.tick(send=False)
        self.beacon.tick(only_sessions=[uid()])
        self.assertEqual(self.host.sent, [])

        self.host.failure = TimeoutError("unknown paste outcome")
        event = self.beacon.tick(only_sessions=[self.target["session"]])["timers"][0]
        self.assertEqual(event["status"], "uncertain")
        self.host.failure = None
        self.beacon = tb.TemporalBeacon(self.app, self.clock)
        self.beacon.quota_cache = cache
        self.clock.value += 1
        self.publish_quota(1, reset)
        self.beacon.tick()
        self.assertEqual(self.status(event["timer_id"]), ("active", ["uncertain"]))
        self.assertEqual(len(self.host.sent), 1)
        with patch.dict("os.environ", self.env):
            self.assertTrue(self.beacon.quota_stop()["stopped"])
        self.assertEqual(self.receive_quota(event["timer_id"])["quota_observation"]["remaining_percent"], 2)
        self.beacon.tick()
        self.assertEqual(len(self.host.sent), 1)

    def test_quota_watch_does_not_enqueue_for_a_confirmed_ended_owner(self):
        self.publish_quota(2, self.clock.value + 3600)
        self.watch_quota(3)
        self.activity(state="ended")
        self.assertEqual(self.beacon.tick()["timers"], [])
        self.assertEqual(self.host.sent, [])
        with patch.dict("os.environ", self.env):
            self.assertIsNone(self.beacon.quota_status()["timer"])

    def test_quota_stop_cancels_unsent_held_alert_and_owner_status_is_exact(self):
        reset = self.clock.value + 3600
        self.publish_quota(3, reset)
        self.watch_quota(3)
        with patch.dict("os.environ", {**self.env, "CMUX_SURFACE_ID": uid()}), self.assertRaises(ValueError):
            self.beacon.quota_status()
        with patch.dict("os.environ", self.env):
            status = self.beacon.quota_status()
        self.assertEqual(status["watch"]["threshold"], 3)
        self.assertEqual(status["sample"]["remaining_percent"], 3)
        self.host.hold = "Human draft"
        event = self.beacon.tick()["timers"][0]
        self.assertEqual(event["status"], "held")
        self.host.hold = None
        with patch.dict("os.environ", self.env):
            self.assertTrue(self.beacon.quota_stop()["pending_canceled"])
        self.assertEqual(self.status(event["timer_id"]), ("canceled", ["canceled"]))
        self.beacon.tick()
        self.assertEqual(self.host.sent, [])

    def test_main_codex_weekly_window_is_selected_by_duration(self):
        now = self.clock.value
        weekly = {"usedPercent": 82.5, "windowDurationMins": 10080, "resetsAt": now + 3600}
        short = {"usedPercent": 99, "windowDurationMins": 300, "resetsAt": now + 10}
        for primary, secondary in ((weekly, short), (short, weekly)):
            result = {"rateLimits": {"limitId": "codex", "primary": primary, "secondary": secondary}}
            self.assertEqual(quota_alert.codex_sample(result, now)["remaining_percent"], 17.5)
        result = {"rateLimitsByLimitId": {"codex_other": {"primary": weekly}}}
        self.assertFalse(quota_alert.codex_sample(result, now)["available"])

    def test_status_keeps_claude_when_codex_is_unavailable(self):
        self.publish_quota(42, self.clock.value + 3600)
        with patch.object(quota_alert, "read_codex", return_value={"available": False}) as codex:
            self.assertEqual(self.beacon.quota("claude")["claude"]["remaining_percent"], 42)
            codex.assert_not_called()
            result = self.beacon.quota()
        self.assertFalse(result["codex"]["available"])
        self.assertTrue(result["claude"]["available"])

    def test_codex_watch_is_independent_and_sends_once_per_week(self):
        reset = self.clock.value + 3600
        self.publish_quota(40, reset)
        self.watch_quota(3)
        with patch.dict("os.environ", self.env):
            with self.assertRaisesRegex(ValueError, "--at-or-below"):
                self.beacon.quota_watch("Codex quota", provider="codex")
            self.beacon.quota_watch("Codex quota", threshold=10, provider="codex")

        def codex(clock):
            return {"available": True, "observed_at": clock(), "resets_at": reset, "remaining_percent": 9}

        with patch.object(quota_alert, "read_codex", side_effect=codex) as read:
            self.beacon.tick(send=False)
            read.assert_not_called()
            event, = self.beacon.tick()["timers"]
            receipt = self.receive_quota(event["timer_id"])
            self.assertEqual(receipt["quota_provider"], "codex")
            self.assertEqual(receipt["continuation"], "Codex quota")
            self.clock.value += 1
            self.app.codex_quota_sample = None
            self.assertEqual(self.beacon.tick()["timers"], [])
            with patch.dict("os.environ", self.env):
                self.assertTrue(self.beacon.quota_stop("codex")["stopped"])
            self.assertEqual(len(self.host.sent), 1)
        with patch.dict("os.environ", self.env):
            self.assertTrue(self.beacon.quota_status()["watch"]["active"])

    def test_quota_cache_unavailable_for_stale_malformed_or_unsafe_inputs(self):
        now = self.clock.value
        reset = now + 3600
        cache = self.publish_quota(2.5, reset, observed_at=now - 180)
        self.assertEqual(quota_alert.read_cache(cache, now), {
            "available": True, "observed_at": now - 180, "resets_at": reset, "remaining_percent": 2.5,
        })
        self.assertFalse(quota_alert.read_cache(cache, now + 1)["available"])
        self.publish_quota(2.5, reset, observed_at=now + 1)
        self.assertFalse(quota_alert.read_cache(cache, now)["available"])
        self.publish_quota(2.5, now)
        self.assertFalse(quota_alert.read_cache(cache, now)["available"])

        for sample in (b"{broken", b" " * 65536, b'{"ts": true}', b'{"ts": 1800000000, "rate_limits": null}'):
            with self.subTest(sample=sample[:30]):
                cache.write_bytes(sample)
                self.assertFalse(quota_alert.read_cache(cache, now)["available"])

        self.publish_quota(2.5, reset)
        cache.chmod(0o666)
        self.assertFalse(quota_alert.read_cache(cache, now)["available"])
        cache.chmod(0o644)
        self.assertTrue(quota_alert.read_cache(cache, now)["available"])
        symlink = cache.with_name("symlink.json")
        symlink.symlink_to(cache)
        self.assertFalse(quota_alert.read_cache(symlink, now)["available"])
        pipe = cache.with_name("quota-pipe")
        os.mkfifo(pipe)
        self.assertFalse(quota_alert.read_cache(pipe, now)["available"])
        self.assertFalse(quota_alert.read_cache(cache.with_name("missing.json"), now)["available"])

    def test_installer_publishes_three_owned_commands_and_immutable_skills(self):
        import install
        app_dir = Path(__file__).resolve().parents[1]
        beacon_skill = app_dir / install.SKILL_NAME
        agent_notify_skill = app_dir / install.AGENT_NOTIFY_SKILL_NAME
        self.assertTrue(beacon_skill.is_file())
        self.assertTrue(agent_notify_skill.is_file())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = install.install(root / "runtime", root / "bin")
            hailing = Path(result["command"])
            temporal = Path(result["temporal_beacon_command"])
            agent_notify = Path(result["agent_notify_command"])
            self.assertIn("quota-watch", subprocess.check_output([str(temporal), "--help"], text=True))
            self.assertTrue((Path(result["runtime"]) / "quota_alert.py").is_file())
            self.assertEqual(Path(result["skill"]).read_bytes(), beacon_skill.read_bytes())
            self.assertEqual(Path(result["skill"]).stat().st_mode & 0o222, 0)
            self.assertEqual(Path(result["agent_notify_skill"]).read_bytes(), agent_notify_skill.read_bytes())
            self.assertEqual(Path(result["agent_notify_skill"]).stat().st_mode & 0o222, 0)
            self.assertEqual(subprocess.check_output([str(agent_notify), "guide", "--print"], text=True),
                             (Path(result["runtime"]) / "agent-notify-guide.md").read_text())
            self.assertTrue(hailing.exists())
            state = root / "state"
            state.mkdir()
            hf.atomic_json(state / "config.json", {"version": 1, "targets": [], "coordinator": None,
                "remind_after": 300, "escalate_after": 900, "cooldown": 600, "interval": 30})
            doctor = subprocess.run([str(temporal), "--state-dir", str(root / "state"), "doctor"],
                                    capture_output=True, text=True, check=True)
            self.assertFalse(json.loads(doctor.stdout)["healthy"])
            install.install(root / "runtime", root / "bin", uninstall=True)
            self.assertFalse(hailing.exists())
            self.assertFalse(temporal.exists())
            self.assertFalse(agent_notify.exists())
            self.assertTrue(Path(result["runtime"]).is_dir())


if __name__ == "__main__":
    unittest.main()
