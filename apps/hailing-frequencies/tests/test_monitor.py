import copy
import hashlib
import io
import json
from contextlib import closing, redirect_stdout
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hailing_frequencies as hf
import install
import service


def uid():
    return str(uuid.uuid4()).upper()


def target(label="lane"):
    return dict(surface=uid(), workspace=uid(), session=uid(), harness="claude", label=label,
                started_at=1, cutoff=1)


def message(recipient, at=100, **changes):
    row = dict(id=uid(), recipient_surface_id=recipient["surface"], recipient_workspace_id=recipient["workspace"],
               sender_surface_id=uid(), sender_workspace_id=uid(), sender_name="peer", created_at=at,
               state="queued", read_at=None, in_reply_to=None, body="message body")
    row.update(changes)
    return row


def compact_message(row):
    return {key: row[key] for key in (
        "id", "sender_name", "sender_surface_id", "sender_workspace_id", "created_at", "in_reply_to", "body"
    )}


def reply(source, recipient, at=200, **changes):
    row = dict(id=uid(), recipient_surface_id=source["sender_surface_id"],
               recipient_workspace_id=source["sender_workspace_id"], sender_surface_id=recipient["surface"],
               sender_workspace_id=recipient["workspace"], sender_name="peer", created_at=at,
               state="delivered", read_at=None, in_reply_to=source["id"])
    row.update(changes)
    return row


class Host:
    def __init__(self):
        self.executable = "cmux"
        self.rows = []
        self.rows_by_surface = {}
        self.message_failures = {}
        self.message_failure_after = {}
        self.message_calls = {}
        self.sent = []
        self.bindings = []
        self.hold = None
        self.failure = None
        self.idle = False
        self.active_turn = None

    def messages(self, target):
        surface = target["surface"]
        self.message_calls[surface] = self.message_calls.get(surface, 0) + 1
        if self.message_calls[surface] > self.message_failure_after.get(surface, 0) and \
                surface in self.message_failures:
            raise self.message_failures[surface]
        rows = self.rows_by_surface.get(surface, self.rows)
        return copy.deepcopy(rows)

    def idle_attention_ready(self, target):
        return self.idle

    def active_codex_turn(self, target):
        return self.active_turn

    def binding(self, target, *, readiness_policy=None):
        self.bindings.append(target)
        if self.hold:
            raise ValueError(self.hold)

    def submit(self, destination, text):
        self.sent.append((destination, text))
        if self.failure:
            raise self.failure
        return {"submitted": True}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.host = Host()
        self.now = 500
        self.app = hf.Monitor(self.directory, self.host, clock=lambda: self.now)
        self.lane = target()
        self.config = dict(version=1, targets=[self.lane], coordinator=None, remind_after=300,
                           escalate_after=900, cooldown=600, interval=30)
        self.save()

    def save(self):
        hf.atomic_json(self.directory / "config.json", self.config)

    def test_busy_codex_turn_defers_escalation_until_ceiling_or_turn_end(self):
        self.lane.update(harness="codex", delivery_transport="codex_queue")
        coord = target("coordinator")
        self.config.update(targets=[self.lane, coord], coordinator=coord["session"],
                           escalate_after=300, busy_escalation_after=30)
        self.save()
        self.host.rows_by_surface[self.lane["surface"]] = [message(self.lane)]
        self.host.active_turn = "first turn"

        report = self.app.scan(send=True)["targets"][0]
        self.assertEqual(report["escalation_hold"], "busy_codex_turn")
        self.assertEqual([a["kind"] for a in report["attempts"]], ["reminder"])
        self.app = hf.Monitor(self.directory, self.host, clock=lambda: self.now)
        self.now += 29
        self.assertEqual(self.app.scan(send=True)["targets"][0]["busy_turn"]["seconds"], 29)
        self.now += 1
        report = self.app.scan(send=True)["targets"][0]
        self.assertEqual([a["kind"] for a in report["attempts"]], ["escalation"])
        self.assertEqual(self.host.sent[-1][0], coord)

        self.host.rows_by_surface[self.lane["surface"]] = [message(self.lane)]
        self.now += self.config["cooldown"]
        self.host.active_turn = "second turn"
        self.assertEqual(self.app.scan(send=True)["targets"][0]["busy_turn"]["seconds"], 0)
        self.host.active_turn = None
        report = self.app.scan(send=True)["targets"][0]
        self.assertEqual([a["kind"] for a in report["attempts"]], ["escalation"])

    def test_missing_pane_doctor_requires_complete_uuid_inventory(self):
        live = target("live")
        gone = target("gone")
        self.config["targets"] = [live, gone]
        self.save()
        cmux = hf.Cmux(hook_directory=self.directory)
        self.app.cmux = cmux
        snapshot = {"windows": [{"workspace_count": 1, "workspaces": [{"panes": [
            {"surface_count": 1, "surfaces": [{"id": live["surface"], "ref": "surface:1"}]}
        ]}]}]}
        record = {gone["session"].lower(): {
            "surfaceId": gone["surface"], "workspaceId": gone["workspace"],
            "startedAt": gone["started_at"], "updatedAt": 50,
        }}
        hf.atomic_json(self.directory / "claude-hook-sessions.json", {"sessions": record})
        with patch.object(cmux, "command", return_value=snapshot) as inventory:
            self.assertEqual(hf.missing_target_panes(self.app), {"state": "checked", "targets": [{
                "label": "gone", "session": gone["session"], "surface": gone["surface"], "last_activity_at": 50,
            }]})
            inventory.assert_called_once_with("--id-format", "both", "tree", "--all")
            snapshot["windows"][0]["workspace_count"] = 2
            self.assertEqual(hf.missing_target_panes(self.app), {"state": "unavailable", "targets": []})

    def test_observe_does_not_submit_or_consume_intent(self):
        self.host.rows = [message(self.lane)]
        self.assertEqual(self.app.scan()["targets"][0]["attempts"][0]["outcome"], "would_submit")
        self.assertEqual(self.host.sent, [])
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 1)
        prompt = self.host.sent[0][1]
        self.assertIn("CMUX still records these messages as unread", prompt)
        self.assertIn("not task completion or authority", prompt)
        self.assertIn(self.app.inbox_command(self.lane, [self.host.rows[0]["id"]]), prompt)
        self.assertEqual(prompt.count(self.host.rows[0]["id"]), 1)
        self.assertEqual(len(prompt.splitlines()), 2)

    def test_claude_native_reminder_uses_receipt_for_delivered_source_and_ignores_service_message(self):
        self.lane["delivery_transport"] = hf.CLAUDE_QUEUE_TRANSPORT
        self.save()
        delivered = message(self.lane, state="delivered", delivered_via="claude.wake", delivered_at=101)
        unread = message(self.lane)
        reminder = message(self.lane, sender_name=hf.CLAUDE_QUEUE_SENDER)
        self.host.rows = [delivered, unread, reminder]

        self.app.scan(send=True)

        _, prompt = self.host.sent[0]
        self.assertIn(self.app.native_wake_ack_command(self.lane, [delivered["id"]]), prompt)
        self.assertIn(self.app.inbox_command(self.lane, [unread["id"]]), prompt)
        self.assertNotIn(reminder["id"], prompt)

    def test_prompt_batches_reader_commands_without_repeating_message_ids(self):
        self.host.rows = [message(self.lane) for _ in range(21)]
        self.app.scan(send=True)
        prompt = self.host.sent[0][1]
        lines = prompt.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[1].count("--message"), 20)
        self.assertEqual(lines[2].count("--message"), 1)
        for source in self.host.rows:
            self.assertEqual(prompt.count(source["id"]), 1)

    def test_canary_scope_keeps_other_enrolled_sessions_observe_only(self):
        other = target("other")
        self.config["targets"].append(other)
        self.config["coordinator"] = other["session"]
        self.save()
        self.now = 1100
        self.host.rows = [message(self.lane), message(other)]
        report = self.app.scan(send=True, only_sessions=[self.lane["session"].lower()])
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.host.sent[0][0]["session"], self.lane["session"])
        self.assertTrue(report["targets"][0]["sending_enabled"])
        self.assertFalse(report["targets"][1]["sending_enabled"])
        self.assertIn("outside", report["targets"][0]["escalation_hold"])
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 3)  # Previously observed messages still eligible.

    def test_unknown_canary_scope_refuses_all_sends(self):
        self.host.rows = [message(self.lane)]
        with self.assertRaisesRegex(ValueError, "not enrolled"):
            self.app.scan(send=True, only_sessions=[uid()])
        self.assertFalse(self.host.sent)

    def test_restart_never_replays_a_submitted_batch(self):
        self.host.rows = [message(self.lane)]
        self.app.scan(send=True)
        self.now += 1000
        restarted = hf.Monitor(self.directory, self.host, clock=lambda: self.now)
        restarted.scan(send=True)
        self.assertEqual(len(self.host.sent), 1)

    def test_uncertain_timeout_is_not_retried(self):
        self.host.rows = [message(self.lane)]
        self.host.failure = subprocess.TimeoutExpired("cmux", 15)
        report = self.app.scan(send=True)
        self.assertEqual(report["targets"][0]["attempts"][0]["outcome"], "uncertain")
        self.now += 1000
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 1)

    def test_intent_is_durable_before_transport(self):
        self.host.rows = [message(self.lane)]

        def crash(*_args):
            raise KeyboardInterrupt()

        self.host.submit = crash
        with self.assertRaises(KeyboardInterrupt):
            self.app.scan(send=True)
        self.host.submit = lambda *args: self.fail("Crash intent must suppress replay")
        self.now += 1000
        self.app.scan(send=True)

    def test_source_read_resolves_backlog_without_marking_anything(self):
        self.host.rows = [message(self.lane)]
        self.host.rows[0]["read_at"] = 450
        result = self.app.scan(send=True)["targets"][0]
        self.assertEqual(result["native_unread"], 0)
        self.assertEqual(result["overdue"], 0)
        self.assertFalse(self.host.sent)

    def test_idle_claude_and_codex_get_an_early_reminder_without_replay(self):
        for harness in ("claude", "codex"):
            with self.subTest(harness=harness):
                self.lane = target()
                self.lane["harness"] = harness
                self.config["targets"] = [self.lane]
                self.save()
                self.host.rows = [message(self.lane, at=self.now - 1)]
                self.host.idle = True
                before = len(self.host.sent)
                result = self.app.scan(send=True)["targets"][0]
                self.assertEqual(result["overdue"], 0)
                self.assertEqual(result["attempts"][0]["outcome"], "submitted")
                self.now += self.config["remind_after"]
                self.app.scan(send=True)
                self.assertEqual(len(self.host.sent), before + 1)

    def test_idle_race_reserves_nothing_and_keeps_the_five_minute_fallback(self):
        self.host.rows = [message(self.lane, at=self.now - 1)]
        states = iter((True, False))
        self.host.idle_attention_ready = lambda _: next(states)
        self.assertEqual(self.app.scan(send=True)["targets"][0]["attempts"][0]["outcome"], "held")
        self.assertFalse(self.host.sent)
        self.host.idle_attention_ready = lambda _: False
        self.now += self.config["remind_after"] - 2
        self.app.scan(send=True)
        self.assertFalse(self.host.sent)
        self.now += 1
        self.assertEqual(self.app.scan(send=True)["targets"][0]["attempts"][0]["outcome"], "submitted")
        self.assertEqual(len(self.host.sent), 1)

    def test_early_idle_reminder_preserves_a_binding_hold(self):
        self.host.rows = [message(self.lane, at=self.now - 1)]
        self.host.idle = True
        self.host.hold = "Human input required"
        self.assertEqual(self.app.scan(send=True)["targets"][0]["hold"], self.host.hold)
        self.assertFalse(self.host.sent)

    def test_delivered_unread_also_gets_a_reminder(self):
        self.host.rows = [message(self.lane)]
        self.host.rows[0]["state"] = "delivered"
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 1)

    def test_current_identity_and_human_holds_prevent_send(self):
        self.host.rows = [message(self.lane)]
        for reason in ("Human draft", "Session replaced", "Unknown input state", "Permission dialog"):
            self.host.hold = reason
            self.assertEqual(self.app.scan(send=True)["targets"][0]["hold"], reason)
        self.assertFalse(self.host.sent)
        self.host.hold = None
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 1)

    def test_new_messages_wait_out_cooldown(self):
        self.host.rows = [message(self.lane)]
        self.app.scan(send=True)
        self.host.rows.append(message(self.lane))
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 1)
        self.now += 601
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 2)

    def test_escalation_goes_to_exact_distinct_enrolled_coordinator_once(self):
        coordinator = target("coordinator")
        self.config["targets"].append(coordinator)
        self.config["coordinator"] = coordinator["session"]
        self.save()
        self.now = 1100
        self.host.rows = [message(self.lane)]
        self.app.scan(send=True)
        self.assertEqual([x[0]["session"] for x in self.host.sent], [self.lane["session"], coordinator["session"]])
        escalation = self.host.sent[1][1]
        self.assertIn("Investigate source metadata and current binding", escalation)
        self.assertIn("Do not read or consume messages as the recipient", escalation)
        self.assertEqual(escalation.count(self.host.rows[0]["id"]), 1)
        self.assertNotIn("inbox --session", escalation)
        self.assertNotIn("ack --session", escalation)
        self.now += 1000
        self.app.scan(send=True)
        self.assertEqual(len(self.host.sent), 2)

    def test_unrelated_outbound_old_and_monitor_messages_are_not_nudged(self):
        other = target()
        self.lane["cutoff"] = 90
        self.save()
        self.host.rows = [message(other), message(self.lane, at=80), message(self.lane, at=0), message(self.lane)]
        self.host.rows[-1]["sender_name"] = "hailing-frequencies"
        self.assertEqual(self.app.scan(send=True)["targets"][0]["overdue"], 0)
        self.assertFalse(self.host.sent)

    def test_saturation_holds_only_the_affected_target(self):
        healthy = target("healthy")
        self.config["targets"] = [self.lane, healthy]
        self.save()
        self.now = 1100
        self.host.rows_by_surface[self.lane["surface"]] = [message(self.lane)] * hf.SCAN_LIMIT
        self.host.rows_by_surface[healthy["surface"]] = [message(healthy)]

        report = self.app.scan(send=True)

        self.assertFalse(report["coverage_complete"])
        self.assertEqual(report["target_errors"][0]["session"], self.lane["session"])
        self.assertIn("saturated", report["target_errors"][0]["error"])
        self.assertEqual(report["targets"][0]["inbox_status"], "incomplete")
        self.assertEqual(report["targets"][0]["attempts"], [])
        self.assertEqual(report["targets"][1]["attempts"][0]["outcome"], "submitted")
        self.assertEqual([target["session"] for target, _ in self.host.sent], [healthy["session"]])
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts WHERE session=?",
                                        (self.lane["session"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements WHERE session=?",
                                        (self.lane["session"],)).fetchone()[0], 0)
        self.assertFalse(service.health(self.directory, self.now)["healthy"])

    def test_cmux_saturation_reports_incomplete_coverage(self):
        cmux = hf.Cmux()
        cmux.command = lambda *_args: {"messages": [message(self.lane)] * hf.SCAN_LIMIT}
        self.app.cmux = cmux
        report = self.app.scan(send=True)
        self.assertFalse(report["coverage_complete"])
        self.assertEqual(report["targets"][0]["attempts"], [])
        self.assertIn("saturated", report["target_errors"][0]["error"])

    def test_saturation_during_delivery_recheck_holds_only_that_target(self):
        healthy = target("healthy")
        self.config["targets"] = [self.lane, healthy]
        self.save()
        self.now = 1100
        self.host.rows_by_surface[self.lane["surface"]] = [message(self.lane)]
        self.host.rows_by_surface[healthy["surface"]] = [message(healthy)]
        self.host.message_failures[self.lane["surface"]] = hf.InboxScanSaturatedError("Inbox scan saturated")
        self.host.message_failure_after[self.lane["surface"]] = 1

        report = self.app.scan(send=True)

        self.assertEqual(report["target_errors"][0]["stage"], "delivery_recheck")
        self.assertEqual(report["targets"][0]["inbox_status"], "incomplete")
        self.assertEqual(report["targets"][0]["attempts"][0]["outcome"], "held")
        self.assertEqual([target["session"] for target, _ in self.host.sent], [healthy["session"]])

    def test_missing_first_target_keeps_healthy_delivery_and_recovers_health(self):
        missing = target("missing-first")
        healthy = target("healthy")
        self.config["targets"] = [missing, healthy]
        self.save()
        self.now = 1100
        source = message(missing, at=100)
        self.host.rows_by_surface[healthy["surface"]] = [
            source,
            reply(source, missing, at=200),
            message(healthy, at=100),
        ]
        self.host.message_failures[missing["surface"]] = ValueError("not_found: surface is unavailable")

        report = self.app.scan(send=True)

        self.assertFalse(report["coverage_complete"])
        self.assertEqual(report["target_errors"][0]["session"], missing["session"])
        self.assertEqual(report["target_errors"][0]["stage"], "initial_scan")
        self.assertEqual(report["targets"][0]["inbox_status"], "incomplete")
        self.assertNotIn("native_unread", report["targets"][0])
        self.assertIn("not_found", report["targets"][0]["error"])
        self.assertEqual(report["targets"][1]["attempts"][0]["outcome"], "submitted")
        self.assertEqual([target["session"] for target, _ in self.host.sent], [healthy["session"]])
        self.assertIn(healthy, self.host.bindings)
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements WHERE session=?",
                                        (missing["session"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts WHERE session=?",
                                        (missing["session"],)).fetchone()[0], 0)

        partial_health = service.health(self.directory, self.now)
        self.assertFalse(partial_health["healthy"])
        self.assertEqual(partial_health["target_errors"], 1)
        self.host.message_failures.pop(missing["surface"])
        self.host.rows_by_surface[missing["surface"]] = [message(missing, at=100)]
        recovered = self.app.scan()
        self.assertTrue(recovered["coverage_complete"])
        self.assertTrue(service.health(self.directory, self.now)["healthy"])

    def test_missing_later_target_does_not_abort_healthy_target(self):
        healthy = target("healthy-first")
        missing = target("missing-later")
        self.config["targets"] = [healthy, missing]
        self.save()
        self.now = 1100
        self.host.rows_by_surface[healthy["surface"]] = [message(healthy, at=100)]
        self.host.message_failures[missing["surface"]] = TimeoutError("CMUX lookup timed out")

        report = self.app.scan(send=True)

        self.assertEqual(report["targets"][0]["attempts"][0]["outcome"], "submitted")
        self.assertEqual(report["target_errors"][0]["session"], missing["session"])
        self.assertEqual([target["session"] for target, _ in self.host.sent], [healthy["session"]])

    def test_delivery_recheck_failure_does_not_abort_later_target(self):
        disappearing = target("disappearing")
        healthy = target("healthy-later")
        self.config["targets"] = [disappearing, healthy]
        self.save()
        self.now = 1100
        self.host.rows_by_surface[disappearing["surface"]] = [message(disappearing, at=100)]
        self.host.rows_by_surface[healthy["surface"]] = [message(healthy, at=100)]
        self.host.message_failures[disappearing["surface"]] = ValueError("not_found: surface disappeared")
        self.host.message_failure_after[disappearing["surface"]] = 1

        report = self.app.scan(send=True)

        self.assertEqual(report["target_errors"][0]["session"], disappearing["session"])
        self.assertEqual(report["target_errors"][0]["stage"], "delivery_recheck")
        self.assertEqual(report["targets"][0]["inbox_status"], "incomplete")
        self.assertEqual(report["targets"][0]["attempts"][0]["outcome"], "held")
        self.assertEqual(report["targets"][1]["attempts"][0]["outcome"], "submitted")
        self.assertEqual([target["session"] for target, _ in self.host.sent], [healthy["session"]])
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts WHERE session=?",
                                        (disappearing["session"],)).fetchone()[0], 0)

    def test_young_messages_are_not_overdue(self):
        self.host.rows = [message(self.lane, at=499)]
        self.assertEqual(self.app.scan(send=True)["targets"][0]["overdue"], 0)

    def test_read_race_between_planning_and_transport_sends_nothing(self):
        self.host.rows = [message(self.lane)]
        calls = 0
        original = self.host.messages

        def messages(target):
            nonlocal calls
            calls += 1
            return original(target) if calls == 1 else []

        self.host.messages = messages
        report = self.app.scan(send=True)
        self.assertEqual(report["targets"][0]["attempts"][0]["outcome"], "already_read")
        self.assertFalse(self.host.sent)

    def test_reply_race_before_submit_records_ack_and_sends_nothing(self):
        source = message(self.lane)
        answer = reply(source, self.lane)
        calls = 0

        def messages(_target):
            nonlocal calls
            calls += 1
            return copy.deepcopy([source] if calls == 1 else [source, answer])

        self.host.messages = messages
        result = self.app.scan(send=True)["targets"][0]
        self.assertEqual(result["attempts"][0]["outcome"], "already_acknowledged")
        self.assertEqual(result["native_unread"], 1)
        self.assertEqual(result["acknowledged"], 1)
        self.assertEqual(result["overdue"], 0)
        self.assertFalse(self.host.sent)

    def test_explicit_ack_is_recipient_owned_repeatable_and_persistent(self):
        source = message(self.lane)
        self.host.rows = [source]
        first = self.app.acknowledge(self.lane["session"], source["id"], self.lane["surface"])
        second = self.app.acknowledge(self.lane["session"].lower(), source["id"].lower(), self.lane["surface"].lower())
        self.assertEqual(first["evidence"], "explicit")
        self.assertEqual(second["message"], source["id"])
        report = self.app.scan(send=True)["targets"][0]
        self.assertEqual((report["native_unread"], report["acknowledged"], report["overdue"]), (1, 1, 0))
        restarted = hf.Monitor(self.directory, self.host, clock=lambda: self.now)
        report = restarted.scan(send=True)["targets"][0]
        self.assertEqual((report["native_unread"], report["acknowledged"], report["overdue"]), (1, 1, 0))
        self.assertIsNone(self.host.rows[0]["read_at"])
        self.assertEqual(self.host.rows[0]["state"], "queued")
        self.assertFalse(self.host.sent)

    def test_inbox_outputs_and_acknowledges_only_exact_selected_messages(self):
        selected = message(self.lane)
        unrelated = message(self.lane)
        self.host.rows = [selected, unrelated]
        output = io.StringIO()
        result = self.app.consume_inbox(
            self.lane["session"], [selected["id"]], self.lane["surface"], output
        )
        self.assertEqual(json.loads(output.getvalue()), {"messages": [compact_message(selected)]})
        self.assertEqual(result["evidence"], "inbox")
        report = self.app.scan()["targets"][0]
        self.assertEqual((report["native_unread"], report["acknowledged"], report["overdue"]), (2, 1, 1))
        self.assertIsNone(selected["read_at"])
        self.assertEqual(selected["state"], "queued")
        with closing(self.app.database()) as db:
            saved = db.execute("SELECT message,evidence FROM acknowledgements").fetchall()
            columns = {row[1] for row in db.execute("PRAGMA table_info(acknowledgements)")}
        self.assertEqual(saved, [(selected["id"], "inbox")])
        self.assertNotIn("body", columns)
        self.assertFalse(self.host.sent)

    def test_inbox_validates_all_recipients_and_generations_before_output(self):
        other = target("coordinator")
        self.config["targets"].append(other)
        self.config["coordinator"] = other["session"]
        self.save()
        selected = message(self.lane)
        foreign = message(other)
        old = message(self.lane, at=0)
        self.host.rows = [selected, foreign, old]
        for message_ids in ([selected["id"], foreign["id"]], [selected["id"], old["id"]]):
            output = io.StringIO()
            with self.assertRaisesRegex(ValueError, "missing, ambiguous, or outside"):
                self.app.consume_inbox(self.lane["session"], list(message_ids), self.lane["surface"], output)
            self.assertEqual(output.getvalue(), "")
        coordinator_output = io.StringIO()
        with self.assertRaisesRegex(ValueError, "missing, ambiguous, or outside"):
            self.app.consume_inbox(other["session"], [selected["id"]], other["surface"], coordinator_output)
        self.assertEqual(coordinator_output.getvalue(), "")
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)

    def test_inbox_broken_stdout_flush_does_not_acknowledge(self):
        source = message(self.lane)
        self.host.rows = [source]

        class BrokenOutput:
            def write(self, payload):
                self.payload = payload
                return len(payload)

            def flush(self):
                raise BrokenPipeError("reader closed")

        output = BrokenOutput()
        with self.assertRaises(BrokenPipeError):
            self.app.consume_inbox(self.lane["session"], [source["id"]], self.lane["surface"], output)
        self.assertIn(source["body"], output.payload)
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)
        self.assertEqual(self.app.scan()["targets"][0]["overdue"], 1)

    def test_inbox_rechecks_current_binding_after_output_before_ack(self):
        source = message(self.lane)
        self.host.rows = [source]
        original_messages = self.host.messages
        calls = 0

        def replace_binding(target):
            nonlocal calls
            calls += 1
            rows = original_messages(target)
            if calls == 2:
                self.host.hold = "Session replaced"
            return rows

        self.host.messages = replace_binding
        output = io.StringIO()
        with self.assertRaisesRegex(ValueError, "Session replaced"):
            self.app.consume_inbox(self.lane["session"], [source["id"]], self.lane["surface"], output)
        self.assertEqual(json.loads(output.getvalue()), {"messages": [compact_message(source)]})
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)

    def test_inbox_refuses_changed_source_after_output(self):
        source = message(self.lane)
        self.host.rows = [source]
        calls = 0

        def changed_source(_target):
            nonlocal calls
            calls += 1
            current = copy.deepcopy(source)
            if calls > 1:
                current["body"] = "changed after selection"
            return [current]

        self.host.messages = changed_source
        output = io.StringIO()
        with self.assertRaisesRegex(ValueError, "Message changed during output"):
            self.app.consume_inbox(self.lane["session"], [source["id"]], self.lane["surface"], output)
        self.assertEqual(json.loads(output.getvalue()), {"messages": [compact_message(source)]})
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)

    def test_inbox_bounds_ids_and_json_output_before_acknowledging(self):
        source = message(self.lane, body="x" * hf.INBOX_OUTPUT_LIMIT)
        self.host.rows = [source]
        output = io.StringIO()
        with self.assertRaisesRegex(ValueError, "exceeds 64 KiB"):
            self.app.consume_inbox(self.lane["session"], [source["id"]], self.lane["surface"], output)
        self.assertEqual(output.getvalue(), "")
        ids = [uid() for _ in range(hf.INBOX_MESSAGE_LIMIT + 1)]
        with self.assertRaisesRegex(ValueError, "between 1 and 20"):
            self.app.consume_inbox(self.lane["session"], ids, self.lane["surface"], output)
        with self.assertRaisesRegex(ValueError, "Duplicate message IDs"):
            self.app.consume_inbox(self.lane["session"], [source["id"], source["id"]],
                                   self.lane["surface"], output)
        with closing(self.app.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM acknowledgements").fetchone()[0], 0)

    def test_cli_inbox_outputs_one_json_document_and_uses_bounded_lock(self):
        source = message(self.lane)
        self.host.rows = [source]
        original_locked = hf.Monitor.locked
        selected_timeouts = []

        @hf.contextlib.contextmanager
        def capture_timeout(app, timeout=0):
            selected_timeouts.append(timeout)
            with original_locked(app, timeout=timeout):
                yield

        with patch.object(hf.Monitor, "locked", capture_timeout), \
                patch.object(hf, "Cmux", side_effect=lambda _executable: self.host), \
                patch.dict("os.environ", {"CMUX_SURFACE_ID": self.lane["surface"]}):
            output = io.StringIO()
            with redirect_stdout(output):
                result = hf.main(["--state-dir", str(self.directory), "inbox", "--session",
                                  self.lane["session"], "--message", source["id"]])
        self.assertIsNone(result)
        self.assertEqual(selected_timeouts, [30])
        self.assertEqual(json.loads(output.getvalue()), {"messages": [compact_message(source)]})
        self.assertEqual(output.getvalue().count("\"messages\""), 1)
        self.assertEqual(self.app.scan()["targets"][0]["overdue"], 0)

    def test_cli_inbox_details_option_preserves_full_records(self):
        source = message(self.lane)
        self.host.rows = [source]
        with patch.object(hf, "Cmux", side_effect=lambda _executable: self.host), \
                patch.dict("os.environ", {"CMUX_SURFACE_ID": self.lane["surface"]}):
            output = io.StringIO()
            with redirect_stdout(output):
                result = hf.main(["--state-dir", str(self.directory), "inbox", "--session",
                                  self.lane["session"], "--message", source["id"], "--details"])
        self.assertIsNone(result)
        self.assertEqual(json.loads(output.getvalue()), {"messages": [source]})
        self.assertEqual(self.app.scan()["targets"][0]["overdue"], 0)

    def test_prompt_reader_command_uses_active_runtime_and_custom_state_path(self):
        custom_state = self.directory / "private state with spaces"
        custom_state.mkdir()
        hf.atomic_json(custom_state / "config.json", copy.deepcopy(self.config))
        app = hf.Monitor(custom_state, self.host, clock=lambda: self.now)
        source = message(self.lane)
        self.host.rows = [source]
        app.scan(send=True)
        expected = shlex.join([
            sys.executable, str(Path(hf.__file__).resolve()), "--state-dir", str(custom_state),
            "--cmux", "cmux", "inbox", "--session", self.lane["session"],
            "--message", source["id"],
        ])
        prompt = self.host.sent[-1][1]
        self.assertIn(expected, prompt)
        self.assertEqual(shlex.split(expected)[2:6], ["--state-dir", str(custom_state), "--cmux", "cmux"])

    def test_prompt_uses_owned_installed_launcher_only_for_matching_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve() / "home with spaces"
            runtime_root = home / ".local/share/starfleet-ai/hailing-frequencies"
            installation = install.install(runtime_root, home / ".local/bin")
            runtime = Path(installation["runtime"])
            script = runtime / "hailing_frequencies.py"
            launcher = Path(installation["command"])
            default_state = home / ".local/state/starfleet-ai/hailing-frequencies"
            app = hf.Monitor(default_state, self.host)
            message_id = uid()
            with patch("pathlib.Path.home", return_value=home), patch.object(hf, "DEFAULT_STATE", default_state), \
                    patch.object(hf, "__file__", str(script)), \
                    patch.dict("os.environ", {"STARFLEET_HAILING_LAUNCHER": str(launcher)}):
                command = app.inbox_command(self.lane, [message_id])
                expected = shlex.join([str(launcher), "--state-dir", str(default_state), "inbox",
                                       "--session", self.lane["session"], "--message", message_id])
                self.assertEqual(command, expected)
                launcher.write_text(launcher.read_text().replace(str(script.resolve()), str(runtime / "other.py")))
                fallback = app.inbox_command(self.lane, [uid()])
                self.assertIn(shlex.quote(str(script.resolve())), fallback)
                app.cmux.executable = "custom cmux"
                custom_cmux = app.inbox_command(self.lane, [uid()])
                self.assertIn("--cmux 'custom cmux'", custom_cmux)

    def test_legacy_default_launcher_without_path_environment_remains_recognized(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve() / "home"
            runtime_root = home / ".local/share/starfleet-ai/hailing-frequencies"
            installation = install.install(runtime_root, home / ".local/bin")
            runtime = Path(installation["runtime"])
            script = runtime / "hailing_frequencies.py"
            launcher = Path(installation["command"])
            legacy = ("#!/bin/sh\n" + hf.INSTALL_MARKER + "\nexec " + shlex.quote(sys.executable) + " " +
                      shlex.quote(str(script.resolve())) + ' "$@"\n')
            launcher.write_text(legacy, encoding="utf-8")
            app = hf.Monitor(home / ".local/state/starfleet-ai/hailing-frequencies", self.host)

            with patch("pathlib.Path.home", return_value=home), \
                    patch.object(hf, "DEFAULT_STATE", home / ".local/state/starfleet-ai/hailing-frequencies"), \
                    patch.object(hf, "__file__", str(script)), \
                    patch.dict("os.environ", {}, clear=True):
                self.assertEqual(app.installed_launcher(), launcher)

    def test_legacy_default_launcher_accepts_its_exact_lexical_script_alias(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            alias = root / "lexical home alias"
            alias.symlink_to(root, target_is_directory=True)
            home = root / "home"
            runtime_root = home / ".local/share/starfleet-ai/hailing-frequencies"
            installation = install.install(runtime_root, home / ".local/bin")
            runtime = Path(installation["runtime"])
            script = runtime / "hailing_frequencies.py"
            lexical_script = alias / "home/.local/share/starfleet-ai/hailing-frequencies" / runtime.name / \
                "hailing_frequencies.py"
            launcher = Path(installation["command"])
            legacy = ("#!/bin/sh\n" + hf.INSTALL_MARKER + "\nexec " + shlex.quote(sys.executable) + " " +
                      shlex.quote(str(lexical_script)) + ' "$@"\n')
            launcher.write_text(legacy, encoding="utf-8")
            app = hf.Monitor(home / ".local/state/starfleet-ai/hailing-frequencies", self.host)

            with patch("pathlib.Path.home", return_value=home), \
                    patch.object(hf, "DEFAULT_STATE", home / ".local/state/starfleet-ai/hailing-frequencies"), \
                    patch.object(hf, "__file__", str(lexical_script)), \
                    patch.dict("os.environ", {}, clear=True):
                self.assertEqual(app.installed_launcher(), launcher)

    def test_prompt_uses_owned_installed_launcher_for_isolated_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            home = root / "home with spaces"
            runtime_root = root / "private runtime with spaces"
            bin_dir = root / "private bin with spaces"
            state_dir = root / "private state with spaces"
            installation = install.install(runtime_root, bin_dir)
            launcher = Path(installation["command"])
            script = Path(installation["runtime"]) / "hailing_frequencies.py"
            app = hf.Monitor(state_dir, self.host)
            message_id = uid()

            with patch("pathlib.Path.home", return_value=home), \
                    patch.object(hf, "__file__", str(script)), \
                    patch.dict("os.environ", {"STARFLEET_HAILING_LAUNCHER": str(launcher)}):
                command = app.inbox_command(self.lane, [message_id])

            expected = shlex.join([str(launcher), "--state-dir", str(state_dir), "inbox",
                                   "--session", self.lane["session"], "--message", message_id])
            self.assertEqual(command, expected)
            self.assertIn("STARFLEET_HAILING_LAUNCHER=", launcher.read_text())
            self.assertIn(str(script.resolve()), launcher.read_text())

    def test_prompt_uses_installed_launcher_for_each_independent_path_override(self):
        layouts = (
            ("state", True, False, False),
            ("runtime", False, True, False),
            ("bin", False, False, True),
        )
        for name, private_state, private_runtime, private_bin in layouts:
            with self.subTest(layout=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                home = root / "home"
                default_state = home / ".local/state/starfleet-ai/hailing-frequencies"
                runtime_root = (root / "private runtime" if private_runtime else
                                home / ".local/share/starfleet-ai/hailing-frequencies")
                bin_dir = root / "private bin" if private_bin else home / ".local/bin"
                state_dir = root / "private state" if private_state else default_state
                installation = install.install(runtime_root, bin_dir)
                launcher = Path(installation["command"])
                script = Path(installation["runtime"]) / "hailing_frequencies.py"
                app = hf.Monitor(state_dir, self.host)

                with patch("pathlib.Path.home", return_value=home), \
                        patch.object(hf, "DEFAULT_STATE", default_state), \
                        patch.object(hf, "__file__", str(script)), \
                        patch.dict("os.environ", {"STARFLEET_HAILING_LAUNCHER": str(launcher)}):
                    command = app.inbox_command(self.lane, [uid()])

                self.assertIn(shlex.quote(str(launcher)), command)
                self.assertIn(shlex.quote(str(state_dir)), command)

    def test_prompt_uses_installed_launcher_through_lexical_path_alias(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            alias = root / "lexical alias"
            alias.symlink_to(root, target_is_directory=True)
            installation = install.install(alias / "private runtime", alias / "private bin")
            launcher = Path(installation["command"])
            runtime = Path(installation["runtime"])
            lexical_script = alias / "private runtime" / runtime.name / "hailing_frequencies.py"
            lexical_launcher = alias / "private bin" / "hailing-frequencies"
            state_dir = alias / "private state"
            app = hf.Monitor(state_dir, self.host)

            with patch.object(hf, "__file__", str(lexical_script)), \
                    patch.dict("os.environ", {"STARFLEET_HAILING_LAUNCHER": str(lexical_launcher)}):
                command = app.inbox_command(self.lane, [uid()])

            self.assertEqual(launcher, launcher.resolve())
            self.assertEqual(Path(installation["runtime"]), runtime.resolve())
            self.assertIn(shlex.quote(str(launcher)), command)
            self.assertIn(shlex.quote(str(state_dir)), command)

    def test_installed_launcher_rejects_tampered_wrapper_and_runtime_digest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            installation = install.install(root / "runtime", root / "bin")
            runtime = Path(installation["runtime"])
            script = runtime / "hailing_frequencies.py"
            launcher = Path(installation["command"])
            app = hf.Monitor(root / "state", self.host)
            original_wrapper = launcher.read_bytes()
            metadata_path = runtime / "installation.json"
            original_metadata = metadata_path.read_bytes()
            guide_path = runtime / "guide.md"
            original_guide = guide_path.read_bytes()

            with patch.object(hf, "__file__", str(script)), \
                    patch.dict("os.environ", {"STARFLEET_HAILING_LAUNCHER": str(launcher)}):
                self.assertEqual(app.installed_launcher(), launcher)

                launcher.write_bytes(original_wrapper + b"# tampered\n")
                self.assertIsNone(app.installed_launcher())
                launcher.write_bytes(original_wrapper)

                metadata = json.loads(original_metadata)
                metadata["sha256"] = "0" * 64
                metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
                self.assertIsNone(app.installed_launcher())
                metadata_path.write_bytes(original_metadata)

                guide_path.chmod(0o644)
                guide_path.write_bytes(original_guide + b"tampered\n")
                self.assertIsNone(app.installed_launcher())
                guide_path.write_bytes(original_guide)
                guide_path.chmod(0o444)

    def test_installed_launcher_wrong_state_refuses_a_foreign_session_without_consumption(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            installation = install.install(root / "runtime", root / "bin")
            launcher = Path(installation["command"])
            wrong_state = root / "wrong state"
            wrong_state.mkdir()
            wrong_config = copy.deepcopy(self.config)
            wrong_config["targets"] = [target("different owner")]
            config_path = wrong_state / "config.json"
            hf.atomic_json(config_path, wrong_config)
            before = config_path.read_bytes()
            command = [str(launcher), "--state-dir", str(wrong_state), "inbox",
                       "--session", self.lane["session"], "--message", uid()]
            result = subprocess.run(command, capture_output=True, text=True,
                                    env={"HOME": str(root / "home"),
                                         "CMUX_SURFACE_ID": self.lane["surface"],
                                         "PATH": "/usr/bin:/bin"})

            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("Session is not enrolled", result.stderr)
            self.assertEqual(config_path.read_bytes(), before)
            # The guarded inbox may create its private lock, but must not open the message database.
            self.assertTrue((wrong_state / "monitor.lock").is_file())
            self.assertFalse((wrong_state / "hailing.sqlite3").exists())

            owner_state = root / "wrong surface state"
            owner_state.mkdir()
            owner_config = copy.deepcopy(self.config)
            hf.atomic_json(owner_state / "config.json", owner_config)
            owner_before = (owner_state / "config.json").read_bytes()
            wrong_surface = uid()
            owner_command = [str(launcher), "--state-dir", str(owner_state), "inbox",
                             "--session", self.lane["session"], "--message", uid()]
            owner_result = subprocess.run(owner_command, capture_output=True, text=True,
                                          env={"HOME": str(root / "home"),
                                               "CMUX_SURFACE_ID": wrong_surface,
                                               "PATH": "/usr/bin:/bin"})
            self.assertEqual(owner_result.returncode, 1)
            self.assertEqual(owner_result.stdout, "")
            self.assertIn("CMUX_SURFACE_ID does not match the enrolled surface", owner_result.stderr)
            self.assertEqual((owner_state / "config.json").read_bytes(), owner_before)
            self.assertFalse((owner_state / "hailing.sqlite3").exists())

    def test_ack_requires_exact_enrolled_recipient_metadata_and_generation(self):
        source = message(self.lane)
        cases = (
            {"recipient_surface_id": uid()},
            {"recipient_workspace_id": uid()},
            {"created_at": 0},
        )
        for changes in cases:
            row = dict(source)
            row.update(changes)
            self.host.rows = [row]
            with self.assertRaisesRegex(ValueError, "missing, ambiguous, or outside"):
                self.app.acknowledge(self.lane["session"], source["id"], self.lane["surface"])

    def test_coordinator_surface_cannot_ack_another_recipients_message(self):
        coordinator = target("coordinator")
        self.config["targets"].append(coordinator)
        self.config["coordinator"] = coordinator["session"]
        self.save()
        source = message(self.lane)
        self.host.rows = [source]
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.app.acknowledge(self.lane["session"], source["id"], coordinator["surface"])
        with self.assertRaisesRegex(ValueError, "missing, ambiguous, or outside"):
            self.app.acknowledge(coordinator["session"], source["id"], coordinator["surface"])

    def test_only_exact_post_source_reply_from_current_target_acknowledges(self):
        source = message(self.lane)
        answer = reply(source, self.lane)
        self.host.rows = [source, answer]
        result = self.app.scan()["targets"][0]
        self.assertEqual((result["native_unread"], result["acknowledged"], result["overdue"]), (1, 1, 0))

        wrong_replies = (
            {"sender_surface_id": uid()},
            {"sender_workspace_id": uid()},
            {"recipient_surface_id": uid()},
            {"recipient_workspace_id": uid()},
            {"created_at": source["created_at"]},
            {"created_at": 0},
            {"in_reply_to": uid()},
        )
        for changes in wrong_replies:
            source = message(self.lane)
            self.host.rows = [source, reply(source, self.lane, **changes)]
            result = self.app.scan()["targets"][0]
            self.assertEqual(result["acknowledged"], 0, changes)
            self.assertEqual(result["overdue"], 1, changes)

    def test_reply_ack_requires_the_current_enrolled_binding(self):
        source = message(self.lane)
        self.host.rows = [source, reply(source, self.lane)]
        self.host.hold = "Session replaced"
        result = self.app.scan()["targets"][0]
        self.assertEqual(result["acknowledged"], 0)
        self.assertEqual(result["overdue"], 1)
        self.assertEqual(result["acknowledgment_hold"], "Session replaced")
        self.host.hold = None
        result = self.app.scan()["targets"][0]
        self.assertEqual(result["acknowledged"], 1)
        self.assertEqual(result["overdue"], 0)

    def test_duplicate_enrollment_and_dangling_coordinator_fail_closed(self):
        self.config["targets"].append(copy.deepcopy(self.lane))
        self.save()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.app.config()
        self.config["targets"].pop()
        self.config["coordinator"] = uid()
        self.save()
        with self.assertRaisesRegex(ValueError, "not enrolled"):
            self.app.config()

    def test_invalid_timing_configuration_is_rejected(self):
        for key, value in (("interval", 0), ("remind_after", float("nan")), ("escalate_after", 2)):
            config = copy.deepcopy(self.config)
            config[key] = value
            hf.atomic_json(self.directory / "config.json", config)
            with self.assertRaises(ValueError):
                self.app.config()

    def test_conflicting_operation_cannot_send(self):
        with self.app.locked():
            with self.assertRaisesRegex(ValueError, "owns this state"):
                with hf.Monitor(self.directory).locked():
                    self.fail("Second lock acquired")

    def test_ack_waits_for_scan_lock_then_completes(self):
        source = message(self.lane)
        self.host.rows = [source]
        lock_stream = (self.directory / "monitor.lock").open("a")
        hf.fcntl.flock(lock_stream, hf.fcntl.LOCK_EX | hf.fcntl.LOCK_NB)
        releaser = threading.Thread(target=lambda: (time.sleep(0.2), hf.fcntl.flock(lock_stream, hf.fcntl.LOCK_UN), lock_stream.close()))
        releaser.start()
        try:
            with self.app.locked(timeout=1):
                result = self.app.acknowledge(self.lane["session"], source["id"], self.lane["surface"])
            self.assertEqual(result["evidence"], "explicit")
        finally:
            releaser.join()

    def test_bounded_lock_timeout_requests_next_checkpoint_retry(self):
        lock_stream = (self.directory / "monitor.lock").open("a")
        hf.fcntl.flock(lock_stream, hf.fcntl.LOCK_EX | hf.fcntl.LOCK_NB)
        try:
            with self.assertRaisesRegex(hf.LockBusyError, "retry at the next checkpoint"):
                with self.app.locked(timeout=0.05):
                    self.fail("Contended lock unexpectedly acquired")
        finally:
            hf.fcntl.flock(lock_stream, hf.fcntl.LOCK_UN)
            lock_stream.close()

    def test_cli_ack_selects_bounded_lock_wait(self):
        original_locked = hf.Monitor.locked
        selected = []

        @hf.contextlib.contextmanager
        def capture_timeout(app, timeout=0):
            selected.append(timeout)
            with original_locked(app, timeout=timeout):
                yield

        with patch.object(hf.Monitor, "locked", capture_timeout), \
             patch.object(hf.Monitor, "acknowledge", return_value={"acknowledged": True}), \
             patch.dict("os.environ", {"CMUX_SURFACE_ID": self.lane["surface"]}):
            result = hf.main(["--state-dir", str(self.directory), "ack", "--session", self.lane["session"],
                              "--message", uid()])
        self.assertEqual(selected, [30])
        self.assertTrue(result["acknowledgments"][0]["acknowledged"])


class AttentionHost(Host):
    def __init__(self):
        super().__init__()
        self.binding_calls = 0
        self.hold_on_binding_call = None

    def binding(self, _target):
        self.binding_calls += 1
        if self.hold_on_binding_call == self.binding_calls:
            self.hold = "Human draft appeared"
        if self.hold:
            raise ValueError(self.hold)

    def submit(self, destination, text, on_transport_start=None):
        try:
            self.binding(destination)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            raise hf.DeliveryHoldError(str(error)) from error
        if on_transport_start is not None:
            on_transport_start()
        self.sent.append((destination, text))
        if self.failure:
            raise self.failure
        return {"submitted": True}


class AttentionOnceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.host = AttentionHost()
        self.now = 1000
        self.app = hf.Monitor(self.directory, self.host, clock=lambda: self.now)
        self.lane = target()
        self.config = dict(version=1, targets=[self.lane], coordinator=None, remind_after=300,
                           escalate_after=900, cooldown=600, interval=30)
        hf.atomic_json(self.directory / "config.json", self.config)

    def cli(self, body=b"Review the current checkpoint now.", session=None, surface=None, event_key="checkpoint-1",
            caller_session=True, launch_kind=True):
        session = session or self.lane["session"]
        surface = self.lane["surface"] if surface is None else surface
        stdin = io.TextIOWrapper(io.BytesIO(body), encoding="utf-8")
        session_env = "CLAUDE_CODE_SESSION_ID" if self.lane["harness"] == "claude" else "CODEX_THREAD_ID"
        env = {"CMUX_SURFACE_ID": surface, "CMUX_AGENT_LAUNCH_KIND": "",
               "CLAUDE_CODE_SESSION_ID": "", "CODEX_THREAD_ID": ""}
        if caller_session is True:
            env[session_env] = session
        elif caller_session:
            env[session_env] = caller_session
        if launch_kind is True:
            env["CMUX_AGENT_LAUNCH_KIND"] = self.lane["harness"]
        elif launch_kind:
            env["CMUX_AGENT_LAUNCH_KIND"] = launch_kind
        with patch.object(hf, "Cmux", return_value=self.host), \
             patch.dict("os.environ", env, clear=False), \
             patch("sys.stdin", stdin):
            return hf.main(["--state-dir", str(self.directory), "attention-once",
                            "--session", session, "--event-key", event_key])

    def intent(self, event_key="checkpoint-1"):
        with hf.contextlib.closing(self.app.database()) as db:
            return db.execute("SELECT body_sha256,outcome,attempted,detail FROM attention_intents "
                              "WHERE session=? AND started_at=? AND event_key=?",
                              (self.lane["session"], self.lane["started_at"], event_key)).fetchone()

    def test_submits_only_to_callers_enrolled_session_and_deduplicates_after_restart(self):
        body = b"Review the current checkpoint now."
        result = self.cli(body=body)
        self.assertEqual(result["outcome"], "submitted")
        self.assertTrue(result["attempted"])
        self.assertEqual(set(result), {"outcome", "attempted", "detail", "event_key"})
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.host.sent[0], (self.lane, body.decode()))
        row = self.intent()
        self.assertEqual(row[:3], (hashlib.sha256(body).hexdigest(), "submitted", 1))
        self.assertNotIn(body.decode(), row[3])

        duplicate = self.cli(body=body)
        self.assertEqual(duplicate, result)
        self.assertEqual(len(self.host.sent), 1)

        changed = self.cli(body=b"A different prompt", event_key="checkpoint-1")
        self.assertEqual(changed["outcome"], "rejected")
        self.assertFalse(changed["attempted"])
        self.assertEqual(len(self.host.sent), 1)

    def test_missing_enrollment_or_wrong_surface_is_unavailable_without_writes(self):
        missing = self.cli(session=uid())
        self.assertEqual((missing["outcome"], missing["attempted"]), ("unavailable", False))
        wrong_surface = self.cli(event_key="wrong-surface", surface=uid())
        self.assertEqual((wrong_surface["outcome"], wrong_surface["attempted"]), ("unavailable", False))
        missing_surface = self.cli(event_key="missing-surface", surface="")
        self.assertEqual((missing_surface["outcome"], missing_surface["attempted"]), ("unavailable", False))
        self.assertEqual(self.host.binding_calls, 0)
        self.assertFalse((self.directory / "receipts.sqlite3").exists())
        self.assertFalse(self.host.sent)

    def test_present_caller_session_and_launch_kind_must_match_but_are_optional(self):
        for result in (self.cli(event_key="wrong-session", caller_session=uid()),
                       self.cli(event_key="wrong-harness", launch_kind="codex")):
            self.assertEqual((result["outcome"], result["attempted"]), ("unavailable", False))
        self.assertFalse((self.directory / "receipts.sqlite3").exists())
        result = self.cli(event_key="no-optional-env", caller_session=False, launch_kind=False)
        self.assertEqual((result["outcome"], result["attempted"]), ("submitted", True))
        self.assertEqual(len(self.host.sent), 1)

    def test_native_claude_teams_launch_kind_matches_claude_target(self):
        result = self.cli(event_key="claude-teams", launch_kind="claudeTeams")
        self.assertEqual((result["outcome"], result["attempted"]), ("submitted", True))
        self.assertEqual(len(self.host.sent), 1)

    def test_preflight_human_hold_writes_no_intent_and_returns_held(self):
        self.host.hold = "Human draft or approval is active"
        result = self.cli()
        self.assertEqual((result["outcome"], result["attempted"]), ("held", False))
        self.assertIn("Human draft", result["detail"])
        self.assertFalse((self.directory / "receipts.sqlite3").exists())
        self.assertFalse(self.host.sent)

    def test_second_binding_hold_is_persisted_and_never_replayed(self):
        self.host.hold_on_binding_call = 2
        first = self.cli()
        self.assertEqual((first["outcome"], first["attempted"]), ("held", False))
        self.assertEqual(self.intent()[1:3], ("held", 0))
        self.host.hold = None
        self.host.hold_on_binding_call = None
        repeated = self.cli()
        self.assertEqual(repeated, first)
        self.assertFalse(self.host.sent)

    def test_uncertain_transport_is_not_replayed_and_does_not_store_body(self):
        self.host.failure = RuntimeError("failure must not echo the private message")
        result = self.cli(body=b"private checkpoint body")
        self.assertEqual((result["outcome"], result["attempted"]), ("uncertain", True))
        self.assertNotIn("private checkpoint body", result["detail"])
        row = self.intent()
        self.assertEqual(row[1:3], ("uncertain", 1))
        self.assertNotIn("private checkpoint body", row[3])
        self.host.failure = None
        self.assertEqual(self.cli(body=b"private checkpoint body"), result)
        self.assertEqual(len(self.host.sent), 1)

    def test_crash_after_intent_commit_suppresses_retry(self):
        def crash_before_submit(_target, _message, on_transport_start=None):
            raise KeyboardInterrupt()

        self.host.submit = crash_before_submit
        with self.assertRaises(KeyboardInterrupt):
            self.cli(body=b"crash before transport", event_key="crash-key")
        row = self.intent("crash-key")
        self.assertEqual(row[1:3], ("uncertain", 0))
        self.host.submit = AttentionHost.submit.__get__(self.host, AttentionHost)
        result = self.cli(body=b"crash before transport", event_key="crash-key")
        self.assertEqual((result["outcome"], result["attempted"]), ("uncertain", False))
        self.assertFalse(self.host.sent)

    def test_busy_lock_and_oversized_input_are_bounded_results_without_submit(self):
        with self.app.locked():
            busy = self.cli()
        self.assertEqual((busy["outcome"], busy["attempted"]), ("held", False))
        too_large = self.cli(body=b"x" * (hf.ATTENTION_MESSAGE_LIMIT + 1), event_key="oversized")
        self.assertEqual((too_large["outcome"], too_large["attempted"]), ("rejected", False))
        self.assertIn("4096", too_large["detail"])
        self.assertFalse((self.directory / "receipts.sqlite3").exists())
        self.assertFalse(self.host.sent)

    def test_accepts_exactly_4096_utf8_bytes(self):
        result = self.cli(body=b"x" * hf.ATTENTION_MESSAGE_LIMIT, event_key="exact-boundary")
        self.assertEqual((result["outcome"], result["attempted"]), ("submitted", True))
        self.assertEqual(len(self.host.sent[0][1].encode("utf-8")), hf.ATTENTION_MESSAGE_LIMIT)

    def test_rejection_cli_exit_matches_structured_result(self):
        result = subprocess.run(
            [sys.executable, str(Path(hf.__file__)), "--state-dir", str(self.directory),
             "attention-once", "--session", self.lane["session"], "--event-key", "oversized"],
            input=b"x" * (hf.ATTENTION_MESSAGE_LIMIT + 1), capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr, b"")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["outcome"], "rejected")
        self.assertEqual(set(payload), {"outcome", "attempted", "detail", "event_key"})

    def test_event_key_is_scoped_to_session_generation(self):
        first = self.cli(body=b"First generation prompt")
        self.assertEqual(first["outcome"], "submitted")
        self.config["targets"][0]["started_at"] = 2
        self.lane["started_at"] = 2
        hf.atomic_json(self.directory / "config.json", self.config)
        second = self.cli(body=b"Replacement generation prompt")
        self.assertEqual(second["outcome"], "submitted")
        self.assertEqual(len(self.host.sent), 2)

    def test_codex_native_queue_records_admission_and_never_replays_uncertain_send(self):
        self.lane.update(harness="codex", delivery_transport=hf.CODEX_QUEUE_TRANSPORT)
        self.config["targets"] = [self.lane]
        hf.atomic_json(self.directory / "config.json", self.config)
        current = {"truncated": False, "owner_availability": {"agent_sessions": "available"}, "items": [{
            "placement": {"kind": "local"},
            "projections": [{"panel_id": self.lane["surface"], "workspace_id": self.lane["workspace"]}],
            "agents": [{"session_id": self.lane["session"], "kind": "codex", "state": "idle"}]}]}
        guard = {"surface_id": self.lane["surface"], "workspace_id": self.lane["workspace"],
                 "state": "draft", "agent": True, "terminal": True, "blocks_typing": False,
                 "waiting_on_human": False, "lifecycle": "idle"}
        settings = {"messages_enabled": True, "receiving": True, "workspace_receiving": True}
        hook = {"sessions": {self.lane["session"]: {"surfaceId": self.lane["surface"],
                "workspaceId": self.lane["workspace"], "agentLifecycle": "idle",
                "startedAt": self.lane["started_at"]}}}
        (self.directory / "codex-hook-sessions.json").write_text(json.dumps(hook), encoding="utf-8")
        cmux = hf.Cmux(hook_directory=self.directory)

        def command(*args):
            if args[0] == "current":
                return current
            return {"surface.input_state": guard, "agent.message.settings": settings}[args[1]]

        cmux.command = command
        self.host = cmux
        self.app = hf.Monitor(self.directory, cmux, clock=lambda: self.now)
        queue_calls = []

        def run(args, **_kwargs):
            if args == ["codex", "queue", "--help"]:
                return subprocess.CompletedProcess(args, 0,
                    "Usage: codex queue --thread UUID --message TEXT", "")
            queue_calls.append(args)
            thread = uid() if "uncertain event" in args[-1] else self.lane["session"]
            return subprocess.CompletedProcess(args, 0,
                f"Queued message {uid()} for thread {thread}.", "")

        with patch.object(hf.subprocess, "run", side_effect=run):
            accepted = self.cli(body=b"accepted event", event_key="accepted-event")
            self.assertEqual((accepted["outcome"], accepted["attempted"]), ("submitted", True))
            self.assertIn("queue admission", accepted["detail"])
            self.assertIn("receipt is unconfirmed", accepted["detail"])
            self.assertEqual(self.cli(body=b"accepted event", event_key="accepted-event"), accepted)

            uncertain = self.cli(body=b"uncertain event", event_key="uncertain-event")
            self.assertEqual((uncertain["outcome"], uncertain["attempted"]), ("uncertain", True))
            self.assertEqual(self.cli(body=b"uncertain event", event_key="uncertain-event"), uncertain)

        self.assertEqual(len(queue_calls), 2)
        self.assertEqual(self.intent("accepted-event")[1:3], ("submitted", 1))
        self.assertEqual(self.intent("uncertain-event")[1:3], ("uncertain", 1))


class BindingFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.t = target()
        self.cmux = hf.Cmux(hook_directory=self.temp.name)
        self.current = dict(truncated=False, owner_availability={"agent_sessions": "available"}, items=[{
            "placement": {"kind": "local"}, "projections": [{"panel_id": self.t["surface"], "workspace_id": self.t["workspace"]}],
            "agents": [{"session_id": self.t["session"], "kind": "claude", "state": "working"}]}])
        self.store = {"sessions": {self.t["session"]: dict(surfaceId=self.t["surface"], workspaceId=self.t["workspace"],
                      agentLifecycle="running", startedAt=1)},
                      "activeSessionsBySurface": {self.t["surface"]: {"sessionId": self.t["session"]}}}
        self.guard = dict(surface_id=self.t["surface"], workspace_id=self.t["workspace"], state="empty", agent=True,
                          terminal=True, blocks_typing=False, waiting_on_human=False, lifecycle="running")
        self.settings = dict(messages_enabled=True, receiving=True, workspace_receiving=True)
        self.calls = []

        def command(*args):
            self.calls.append(args)
            if args[0] == "current":
                return self.current
            if args[0] == "paste":
                return {"submitted": True}
            return {"surface.input_state": self.guard, "agent.message.settings": self.settings}[args[1]]

        self.cmux.command = command
        self.save()

    def save(self):
        Path(self.temp.name, self.t["harness"] + "-hook-sessions.json").write_text(json.dumps(self.store))


class BindingTests(BindingFixture):
    def test_generation_report_uses_enrollment_process_without_changing_state(self):
        record = self.store["sessions"][self.t["session"]]
        pin = {"pid": 23, "pidStartSeconds": 5, "pidStartMicroseconds": 6}
        record.update(pin)
        self.save()
        app = hf.Monitor(self.temp.name, self.cmux)
        config_path = app.directory / "config.json"
        config = dict(version=1, targets=[self.t], coordinator=None, remind_after=5,
                      escalate_after=10, cooldown=5, interval=5)
        env = {"CMUX_AGENT_LAUNCH_KIND": "claude", "CLAUDE_CODE_SESSION_ID": self.t["session"],
               "CMUX_WORKSPACE_ID": self.t["workspace"], "CMUX_SURFACE_ID": self.t["surface"]}

        def live_process(pid):
            if pid == record["pid"]:
                return 1, b"claude", record["pidStartSeconds"], record["pidStartMicroseconds"]
            return None

        argv = ["--state-dir", self.temp.name, "generation-check", "--session", self.t["session"]]
        with (patch.dict("os.environ", env), patch.object(hf, "Cmux", return_value=self.cmux),
              patch("claude_inbox_wake._process_reader", return_value=live_process),
              patch("claude_inbox_wake.os.getppid", return_value=23)):
            hf.atomic_json(config_path, config)
            self.assertEqual(hf.main(argv)["result"], "missing_enrollment_process")
            self.assertNotIn("enrollment_process", app.config()["targets"][0])
            app.pin_enrollment_process(self.t)
            self.assertEqual(self.t["enrollment_process"], pin)
            hf.atomic_json(config_path, config)
            before = config_path.read_bytes()
            self.assertEqual(hf.main(argv)["result"], "same_process")

            record["startedAt"] = 2
            self.save()
            result = hf.main(argv)
            self.assertEqual(result["result"], "same_process_changed_generation")
            self.assertFalse(result["changed"])
            self.assertTrue(result["report_only"])
            with self.assertRaisesRegex(ValueError, "Session generation changed"):
                self.cmux.binding(self.t)

            self.guard["waiting_on_human"] = True
            self.assertEqual(hf.main(argv)["result"], "held")
            self.guard["waiting_on_human"] = False
            record["pidStartMicroseconds"] += 1
            self.save()
            self.assertEqual(hf.main(argv)["result"], "different_process")

            with patch.dict("os.environ", {"CLAUDE_CODE_SESSION_ID": uid()}):
                with self.assertRaisesRegex(ValueError, "exact enrolled session"):
                    hf.main(argv)
            self.assertEqual(config_path.read_bytes(), before)
            self.assertFalse((app.directory / "receipts.sqlite3").exists())

    def test_native_enrollment_pins_new_rows_without_backfilling_legacy_rows(self):
        app = hf.Monitor(self.temp.name, self.cmux)
        path = app.directory / "config.json"
        config = dict(version=1, targets=[], coordinator=None, remind_after=5,
                      escalate_after=10, cooldown=5, interval=5)
        hf.atomic_json(path, config)
        record = self.store["sessions"][self.t["session"]]
        pin = {"pid": 23, "pidStartSeconds": 5, "pidStartMicroseconds": 6}
        record.update(pin)
        self.save()
        argv = ["--state-dir", self.temp.name, "enroll", "--harness", "claude",
                "--surface", self.t["surface"], "--session", self.t["session"], "--label", self.t["label"]]
        with (patch.object(hf, "Cmux", return_value=self.cmux),
              patch("claude_inbox_wake._process_reader", return_value=lambda pid: (1, b"claude", 5, 6))):
            enrolled = hf.main(argv)["enrolled"]
            self.assertEqual(enrolled["enrollment_process"], pin)
            self.assertEqual(hf.main(argv)["enrolled"], enrolled)
            legacy = app.config()
            legacy["targets"][0].pop("enrollment_process")
            hf.atomic_json(path, legacy)
            self.assertNotIn("enrollment_process", hf.main(argv)["enrolled"])

    def prepare_replacement(self, harness="claude"):
        self.t["harness"] = harness
        successor = {**self.t, "session": uid(), "started_at": 10}
        persisted = dict(version=1, targets=[self.t, target("other")], coordinator=None,
                         remind_after=5, escalate_after=10, cooldown=5, interval=5)
        directory = Path(self.temp.name)
        hf.atomic_json(directory / "config.json", persisted)
        self.store["sessions"] = {successor["session"]: dict(
            surfaceId=successor["surface"], workspaceId=successor["workspace"],
            agentLifecycle="running", startedAt=10)}
        self.store["activeSessionsBySurface"][self.t["surface"]]["sessionId"] = successor["session"]
        self.save()
        self.current["items"][0]["agents"] = [
            dict(session_id=self.t["session"], kind=harness, state="ended"),
            dict(session_id=successor["session"], kind=harness, state="working")]
        args = hf.parser().parse_args([
            "--state-dir", str(directory), "replace", "--from-session", self.t["session"],
            "--surface", successor["surface"], "--session", successor["session"],
            "--harness", harness, "--label", successor["label"]])
        for patcher in (patch.dict("os.environ", {"CMUX_SURFACE_ID": successor["surface"],
                                                  "CMUX_WORKSPACE_ID": successor["workspace"],
                                                  "CMUX_AGENT_LAUNCH_KIND": harness,
                                                  "CLAUDE_CODE_SESSION_ID": successor["session"],
                                                  "CODEX_THREAD_ID": successor["session"]}),
                        patch("replacement_custody.Path.home", return_value=directory)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cmux.messages = lambda target: []
        return hf.Monitor(directory, self.cmux, clock=lambda: 20), args, persisted

    def test_same_surface_replacement_preserves_history_and_retry_cutoff(self):
        app, args, original = self.prepare_replacement("codex")
        with closing(app.database()) as db, db:
            db.execute("INSERT INTO acknowledgements VALUES (?,?,?,?)", (self.t["session"], uid(), 1, "inbox"))
        with patch.object(hf, "Cmux", return_value=self.cmux), patch.object(hf, "Monitor", return_value=app):
            receipt = hf.main(["--state-dir", str(app.directory), "replace", "--from-session", args.from_session,
                               "--surface", args.surface, "--session", args.session, "--harness", args.harness,
                               "--label", args.label])
        self.assertEqual(receipt["replaced"], self.t["session"])
        self.assertEqual(receipt["enrolled"]["cutoff"], 20)
        self.assertEqual(app.config()["targets"], [receipt["enrolled"], original["targets"][1]])
        app.clock = lambda: 30
        with app.locked():
            self.assertEqual(app.replace_enrollment(app.config(), args), receipt)
        with closing(app.database()) as db:
            self.assertEqual(db.execute("SELECT session FROM acknowledgements").fetchall(), [(self.t["session"],)])

    def test_replacement_refusals_leave_enrollments_unchanged(self):
        app, args, original = self.prepare_replacement()
        agents = self.current["items"][0]["agents"]
        predecessor = agents[0]
        for state in ("idle", "working", "unknown"):
            with self.subTest(state=state):
                predecessor["state"] = state
                with self.assertRaisesRegex(ValueError, "predecessor ended"):
                    app.replace_enrollment(app.config(), args)
        agents.pop(0)
        with self.assertRaisesRegex(ValueError, "activity is unavailable"):
            app.replace_enrollment(app.config(), args)
        predecessor["state"] = "ended"
        agents.append(predecessor)
        with patch.dict("os.environ", {"CMUX_SURFACE_ID": uid()}):
            with self.assertRaisesRegex(ValueError, "exact successor CMUX surface"):
                app.replace_enrollment(app.config(), args)
        with self.assertRaisesRegex(ValueError, "Coordinator enrollment"):
            app.replace_enrollment({**app.config(), "coordinator": self.t["session"]}, args)
        self.cmux.messages = lambda target: [message(target, at=5)]
        with self.assertRaisesRegex(ValueError, "unread native CMUX messages"):
            app.replace_enrollment(app.config(), args)
        self.assertEqual(app.config(), original)

    def test_exact_current_binding_and_single_agent_aware_submit(self):
        self.cmux.submit(self.t, "Monitor\nRead queue")
        pastes = [args for args in self.calls if args[0] == "paste"]
        self.assertEqual(pastes, [("paste", "--surface", self.t["surface"], "--submit", "--", "Monitor\nRead queue")])
        self.assertFalse(any("--force" in args for args in self.calls))

    def test_submit_callback_runs_only_after_fresh_binding(self):
        started = []
        self.cmux.submit(self.t, "nudge", on_transport_start=lambda: started.append(True))
        self.assertEqual(started, [True])
        self.guard["state"] = "draft"
        started.clear()
        with self.assertRaises(hf.DeliveryHoldError):
            self.cmux.submit(self.t, "nudge", on_transport_start=lambda: started.append(True))
        self.assertFalse(started)
        self.assertEqual(len([args for args in self.calls if args[0] == "paste"]), 1)

    def test_message_scan_requests_all_native_states(self):
        self.cmux.command = lambda *args: self.calls.append(args) or {"messages": []}
        self.cmux.messages(self.t)
        self.assertEqual(self.calls, [(
            "rpc", "agent.message.list", json.dumps({"surface": self.t["surface"], "limit": hf.SCAN_LIMIT})
        )])

    def test_replaced_claude_binding_is_refused(self):
        self.store["activeSessionsBySurface"][self.t["surface"]]["sessionId"] = uid()
        self.save()
        with self.assertRaisesRegex(ValueError, "replaced"):
            self.cmux.submit(self.t, "nudge")
        self.assertFalse(any(args[0] == "paste" for args in self.calls))

    def test_human_draft_permission_and_unknown_guards_fail_closed(self):
        for change in ({"state": "draft"}, {"waiting_on_human": True}, {"blocks_typing": True},
                       {"state": "unknown"}, {"agent": False}, {"workspace_id": uid()}):
            original = dict(self.guard)
            self.guard.update(change)
            with self.assertRaises(ValueError):
                self.cmux.submit(self.t, "nudge")
            self.guard = original

    def test_missing_pane_agent_requires_a_live_exclusive_process_and_empty_composer(self):
        self.guard.update(agent=False, lifecycle="unknown")
        record = self.store["sessions"][self.t["session"]]
        record.pop("agentLifecycle")
        self.guard.pop("lifecycle")
        record.update(pid=4321, pidStartSeconds=100, pidStartMicroseconds=12)
        for harness, command in (("claude", b"claude.exe"), ("codex", b"codex")):
            with self.subTest(harness=harness):
                self.t["harness"] = harness
                self.current["items"][0]["agents"][0]["kind"] = harness
                path = Path(self.temp.name, harness + "-hook-sessions.json")
                self.save()
                path.chmod(0o600)
                with patch("claude_inbox_wake._process_reader", return_value=lambda pid: (1, command, 100, 12)):
                    self.assertTrue(self.cmux.binding(self.t))
                    with patch.dict(self.guard, {"agent": True}):
                        self.assertTrue(self.cmux.binding(self.t))
                    for changes in ({"state": "draft"}, {"state": "unknown"}, {"draft_length": 3},
                                    {"waiting_on_human": True}, {"blocks_typing": True}):
                        with patch.dict(self.guard, changes), self.assertRaisesRegex(ValueError, "Human draft"):
                            self.cmux.binding(self.t)
                    with patch.dict(self.store["sessions"], {uid(): {**record}}):
                        self.save()
                        with self.assertRaisesRegex(ValueError, "ambiguous"):
                            self.cmux.binding(self.t)
                    self.save()
                with patch("claude_inbox_wake._process_reader", return_value=lambda pid: (1, command, 100, 13)):
                    with self.assertRaisesRegex(ValueError, "no longer live"):
                        self.cmux.binding(self.t)

    def test_exact_inbox_receipt_preserves_a_draft_for_claude_and_codex(self):
        directory = Path(self.temp.name)
        app = hf.Monitor(directory, self.cmux, clock=lambda: 500)
        self.guard.update(state="draft", blocks_typing=True, draft_length=33)
        for harness in ("claude", "codex"):
            with self.subTest(harness=harness):
                self.t["harness"] = harness
                self.current["items"][0]["agents"][0]["kind"] = harness
                self.save()
                hf.atomic_json(directory / "config.json", dict(
                    version=1, targets=[self.t], coordinator=None, remind_after=5,
                    escalate_after=10, cooldown=5, interval=5))
                received = message(self.t)
                held = message(self.t)
                self.cmux.messages = lambda _target: [received, held]
                output = io.StringIO()
                app.consume_inbox(self.t["session"], [received["id"]], self.t["surface"], output)
                self.assertEqual(json.loads(output.getvalue())["messages"][0]["id"], received["id"])
                self.guard["waiting_on_human"] = True
                try:
                    with self.assertRaises(ValueError):
                        app.consume_inbox(self.t["session"], [held["id"]], self.t["surface"], io.StringIO())
                finally:
                    self.guard["waiting_on_human"] = False
                with closing(app.database()) as db:
                    self.assertEqual(db.execute("SELECT evidence FROM acknowledgements WHERE message=?",
                                                (received["id"],)).fetchone(), ("inbox",))
                    self.assertIsNone(db.execute("SELECT evidence FROM acknowledgements WHERE message=?",
                                                 (held["id"],)).fetchone())
        self.assertFalse(any(args[0] == "paste" for args in self.calls))

    def test_missing_guard_fields_fail_closed(self):
        self.guard.pop("blocks_typing")
        with self.assertRaises(ValueError):
            self.cmux.binding(self.t)

    def test_disabled_native_messages_are_not_bypassed(self):
        self.settings["receiving"] = False
        with self.assertRaisesRegex(ValueError, "disabled"):
            self.cmux.submit(self.t, "nudge")

    def test_incomplete_projection_is_refused(self):
        self.current["truncated"] = True
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.cmux.binding(self.t)

    def test_omitted_history_is_safe_when_exact_active_owner_is_present(self):
        self.current["items"][0]["omitted"] = {"agents": 20}
        self.cmux.binding(self.t)
        self.current["items"][0]["agents"] = []
        with self.assertRaisesRegex(ValueError, "absent"):
            self.cmux.binding(self.t)

    def test_background_work_does_not_mean_a_human_input_hold(self):
        self.store["sessions"][self.t["session"]]["agentLifecycle"] = "backgroundWorkPending"
        self.current["items"][0]["agents"][0]["state"] = "idle"
        self.guard["lifecycle"] = "backgroundWorkPending"
        self.save()
        self.cmux.binding(self.t)
        self.guard["waiting_on_human"] = True
        with self.assertRaisesRegex(ValueError, "Human draft"):
            self.cmux.binding(self.t)

    def test_non_submission_is_uncertain_not_success(self):
        original = self.cmux.command
        self.cmux.command = lambda *args: {"submitted": False} if args[0] == "paste" else original(*args)
        with self.assertRaisesRegex(ValueError, "uncertain"):
            self.cmux.submit(self.t, "nudge")

    def test_codex_binding_needs_its_own_current_identity(self):
        self.t["harness"] = "codex"
        self.current["items"][0]["agents"][0]["kind"] = "codex"
        self.save()
        self.cmux.binding(self.t)
        self.current["items"][0]["agents"][0]["state"] = "ended"
        with self.assertRaisesRegex(ValueError, "ended"):
            self.cmux.binding(self.t)

    def test_claude_native_queue_preserves_draft_and_requires_exact_admission(self):
        self.t["delivery_transport"] = hf.CLAUDE_QUEUE_TRANSPORT
        self.guard.update(state="draft", blocks_typing=True, draft_length=8)
        self.save()
        message_id = uid()
        result = {"id": message_id, "state": "queued", "recipient_has_agent": True,
                  "recipient_surface_id": self.t["surface"],
                  "recipient_workspace_id": self.t["workspace"]}
        command = self.cmux.command
        calls = []

        def native_command(*args):
            if args[:2] == ("agent", "message"):
                calls.append(args)
                return result
            return command(*args)

        self.cmux.command = native_command
        started = []
        with patch("claude_inbox_wake._require_live_hook_process") as process:
            admission = self.cmux.submit(self.t, "one native event",
                                         on_transport_start=lambda: started.append(True))
            self.assertEqual(admission["message_id"], message_id)
            self.assertTrue(admission["submitted"])
            self.assertEqual(calls, [("agent", "message", self.t["surface"], "--from",
                                      hf.CLAUDE_QUEUE_SENDER, "--", "one native event")])
            self.assertEqual(started, [True])
            process.assert_called_once()
            self.guard["waiting_on_human"] = True
            with self.assertRaises(hf.DeliveryHoldError):
                self.cmux.submit(self.t, "held", on_transport_start=lambda: started.append(True))
            self.assertEqual(started, [True])
            self.assertEqual(len(calls), 1)
            self.guard["waiting_on_human"] = False
            result["recipient_surface_id"] = uid()
            with self.assertRaisesRegex(ValueError, "admission was not confirmed"):
                self.cmux.submit(self.t, "wrong recipient")

    def test_codex_native_queue_preserves_known_draft_and_holds_unknown_input(self):
        self.t.update(harness="codex", delivery_transport=hf.CODEX_QUEUE_TRANSPORT)
        self.current["items"][0]["agents"][0]["kind"] = "codex"
        self.guard.update(state="draft", blocks_typing=True)
        self.save()
        message_id = uid()
        queue_calls = []

        def run(args, **_kwargs):
            if args == ["codex", "queue", "--help"]:
                return subprocess.CompletedProcess(args, 0,
                    "Usage: codex queue --thread UUID --message TEXT", "")
            queue_calls.append(args)
            return subprocess.CompletedProcess(args, 0,
                f"Queued message {message_id} for thread {self.t['session']}.", "")

        started = []
        with patch.object(hf.subprocess, "run", side_effect=run):
            result = self.cmux.submit(self.t, "one native event",
                                      on_transport_start=lambda: started.append(True))
            self.assertEqual(result, {"submitted": True, "transport": "codex_queue", "admission": "confirmed",
                                      "message_id": message_id, "thread_id": self.t["session"]})
            self.assertEqual(started, [True])
            self.assertEqual(queue_calls, [["codex", "queue", "--thread", self.t["session"],
                                            "--message", "one native event"]])
            for change in ({"state": "unknown"}, {"state": "dialog"}, {"waiting_on_human": True},
                           {"state": "empty"}, {"blocks_typing": None}):
                original = dict(self.guard)
                self.guard.update(change)
                started.clear()
                with self.assertRaises(hf.DeliveryHoldError):
                    self.cmux.submit(self.t, "must stay pending",
                                     on_transport_start=lambda: started.append(True))
                self.guard = original
        self.assertFalse(started)
        self.assertEqual(len(queue_calls), 1)
        self.assertFalse(any(args[0] == "paste" for args in self.calls))

    def test_codex_transport_change_still_requires_an_empty_composer(self):
        self.t.update(harness="codex", delivery_transport=hf.CODEX_QUEUE_TRANSPORT)
        self.current["items"][0]["agents"][0]["kind"] = "codex"
        self.guard.update(state="draft", blocks_typing=True)
        self.save()
        app = hf.Monitor(self.temp.name, self.cmux, clock=lambda: 20)
        config = {"version": 1, "targets": [self.t], "coordinator": None,
                  "remind_after": 5, "escalate_after": 10, "cooldown": 5, "interval": 5}
        env = {"CMUX_AGENT_LAUNCH_KIND": "codex", "CODEX_THREAD_ID": self.t["session"],
               "CMUX_SURFACE_ID": self.t["surface"], "CMUX_WORKSPACE_ID": self.t["workspace"]}
        with patch.dict("os.environ", env):
            with self.assertRaisesRegex(ValueError, "Human draft"):
                app.set_delivery_transport(config, self.t["session"], "cmux")
        self.assertEqual(self.t["delivery_transport"], hf.CODEX_QUEUE_TRANSPORT)

    def test_codex_native_queue_rejects_acceptance_for_another_thread(self):
        self.t.update(harness="codex", delivery_transport=hf.CODEX_QUEUE_TRANSPORT)
        self.current["items"][0]["agents"][0]["kind"] = "codex"
        self.save()
        started = []

        def run(args, *, env, **_kwargs):
            self.assertEqual(env["CMUX_CODEX_HOOKS_DISABLED"], "1")
            if args == ["codex", "queue", "--help"]:
                return subprocess.CompletedProcess(args, 0,
                    "Usage: codex queue --thread UUID --message TEXT", "")
            return subprocess.CompletedProcess(args, 0,
                f"Queued message {uid()} for thread {uid()}.", "")

        with patch.dict(hf.os.environ, {"CMUX_CODEX_HOOKS_DISABLED": "0"}), \
                patch.object(hf.subprocess, "run", side_effect=run):
            with self.assertRaisesRegex(ValueError, "different thread"):
                self.cmux.submit(self.t, "one native event",
                                 on_transport_start=lambda: started.append(True))
            self.assertEqual(hf.os.environ["CMUX_CODEX_HOOKS_DISABLED"], "0")
        self.assertEqual(started, [True])
        self.assertFalse(any(args[0] == "paste" for args in self.calls))

    def test_transport_opt_in_and_rollback_preserve_durable_state(self):
        self.t["harness"] = "codex"
        self.current["items"][0]["agents"][0]["kind"] = "codex"
        self.save()
        app = hf.Monitor(self.temp.name, self.cmux, clock=lambda: 20)
        config = {"version": 1, "targets": [self.t], "coordinator": None,
                  "remind_after": 5, "escalate_after": 10, "cooldown": 5, "interval": 5}
        env = {"CMUX_AGENT_LAUNCH_KIND": "codex", "CODEX_THREAD_ID": self.t["session"],
               "CMUX_SURFACE_ID": self.t["surface"], "CMUX_WORKSPACE_ID": self.t["workspace"]}

        def run(args, **_kwargs):
            self.assertEqual(args, ["codex", "queue", "--help"])
            return subprocess.CompletedProcess(args, 0,
                "Usage: codex queue --thread UUID --message TEXT", "")

        with patch.dict("os.environ", env), patch.object(hf.subprocess, "run", side_effect=run):
            enabled = app.set_delivery_transport(config, self.t["session"], "codex_queue")
            self.assertEqual(enabled["delivery_transport"], "codex_queue")
            self.assertTrue(enabled["pending_events_preserved"])
            self.assertTrue(enabled["receipts_preserved"])
            self.assertEqual(app.config()["targets"][0]["delivery_transport"], "codex_queue")
            disabled = app.set_delivery_transport(config, self.t["session"], "cmux")
        self.assertEqual(disabled["previous_transport"], "codex_queue")
        self.assertEqual(app.config()["targets"][0], self.t)

    def test_transport_opt_in_requires_exact_live_caller_binding(self):
        self.t["harness"] = "codex"
        self.current["items"][0]["agents"][0]["kind"] = "codex"
        self.save()
        app = hf.Monitor(self.temp.name, self.cmux, clock=lambda: 20)
        config = {"version": 1, "targets": [self.t], "coordinator": None,
                  "remind_after": 5, "escalate_after": 10, "cooldown": 5, "interval": 5}
        wrong = {"CMUX_AGENT_LAUNCH_KIND": "codex", "CODEX_THREAD_ID": uid(),
                 "CMUX_SURFACE_ID": self.t["surface"], "CMUX_WORKSPACE_ID": self.t["workspace"]}
        with patch.dict("os.environ", wrong):
            with self.assertRaisesRegex(ValueError, "does not match the enrolled target"):
                app.set_delivery_transport(config, self.t["session"], "codex_queue")
        self.assertNotIn("delivery_transport", config["targets"][0])

    def test_transport_stale_workspace_hint_checks_native_process_and_live_guards(self):
        self.t["harness"] = "codex"
        item = self.current["items"][0]
        item["agents"][0]["kind"] = "codex"
        record = self.store["sessions"][self.t["session"]]
        record.update(pid=11, pidStartSeconds=100, pidStartMicroseconds=123)
        record.pop("agentLifecycle")
        self.guard.pop("lifecycle")
        self.save()
        app = hf.Monitor(self.temp.name, self.cmux, clock=lambda: 20)
        config = {"version": 1, "targets": [self.t], "coordinator": None,
                  "remind_after": 5, "escalate_after": 10, "cooldown": 5, "interval": 5}
        config_path = Path(self.temp.name) / "config.json"
        hf.atomic_json(config_path, config)
        before = config_path.read_bytes()
        env = {"CMUX_AGENT_LAUNCH_KIND": "codex", "CODEX_THREAD_ID": self.t["session"],
               "CMUX_SURFACE_ID": self.t["surface"], "CMUX_WORKSPACE_ID": uid()}
        ancestry = {42: (11, b"bash", 101, 1), 11: (2, b"codex", 100, 123)}

        with patch.dict("os.environ", env), patch.object(hf.os, "getppid", return_value=42), \
                patch("claude_inbox_wake._process_reader", return_value=ancestry.get), \
                patch.object(self.cmux, "codex_queue_available", return_value=True) as queue:
            changes = (
                (ancestry, 42, (11, b"codex", 102, 5), "caller process differs"),
                (ancestry, 11, (2, b"codex", 100, 124), "caller process differs"),
                (item["projections"][0], "workspace_id", uid(), "Workspace changed"),
                (record, "startedAt", 2, "Session generation changed"),
                (self.guard, "state", "unknown", "unknown input state"),
            )
            for mapping, key, value, error in changes:
                with self.subTest(error=error):
                    previous = mapping[key]
                    mapping[key] = value
                    self.save()
                    with self.assertRaisesRegex(ValueError, error):
                        app.set_delivery_transport(config, self.t["session"], "codex_queue")
                    self.assertEqual(config_path.read_bytes(), before)
                    mapping[key] = previous
            competing_session = uid()
            self.store["sessions"][competing_session] = dict(record)
            self.save()
            with self.assertRaisesRegex(ValueError, "ambiguous across hook sessions"):
                app.set_delivery_transport(config, self.t["session"], "codex_queue")
            self.assertEqual(config_path.read_bytes(), before)
            del self.store["sessions"][competing_session]
            self.save()
            queue.assert_not_called()
            result = app.set_delivery_transport(config, self.t["session"], "codex_queue")
            self.assertTrue(result["changed"])
            self.assertEqual(app.config()["targets"][0]["delivery_transport"], "codex_queue")
            app.set_delivery_transport(config, self.t["session"], "cmux")
        self.assertEqual(config_path.read_bytes(), before)

    def test_stop_prevents_starting_another_host_operation(self):
        cmux = hf.Cmux()
        cmux.stopping = lambda: True
        with patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "stopping"):
                cmux.command("current")
            run.assert_not_called()


class CoordinatorHandoffTests(BindingFixture):
    def prepare(self, harness="codex"):
        self.app = hf.Monitor(self.temp.name, self.cmux)
        self.config_path = self.app.directory / "config.json"
        self.outgoing = target("outgoing")
        transport = hf.CODEX_QUEUE_TRANSPORT if harness == "codex" else hf.CLAUDE_QUEUE_TRANSPORT
        self.t.update(harness=harness, delivery_transport=transport, cutoff=42)
        self.current["items"][0]["agents"][0]["kind"] = harness
        self.record = self.store["sessions"][self.t["session"]]
        self.record.update(pid=23, pidStartSeconds=5, pidStartMicroseconds=6)
        self.save()
        (self.app.directory / f"{harness}-hook-sessions.json").chmod(0o600)
        self.config = dict(version=1, targets=[self.outgoing, self.t], coordinator=self.outgoing["session"],
                           remind_after=5, escalate_after=10, cooldown=15, interval=5, busy_escalation_after=120)
        hf.atomic_json(self.config_path, self.config)
        session_env = "CODEX_THREAD_ID" if harness == "codex" else "CLAUDE_CODE_SESSION_ID"
        self.env = {"CMUX_AGENT_LAUNCH_KIND": harness, session_env: self.t["session"],
                    "CMUX_SURFACE_ID": self.t["surface"], "CMUX_WORKSPACE_ID": self.t["workspace"]}
        self.processes = {42: (23, b"bash", 5, 7), 23: (1, harness.encode(), 5, 6)}
        self.queue_help = "Usage: codex queue --thread UUID --message TEXT"
        self.queue_calls = []

    def handoff(self):
        def queue(args, **_kwargs):
            self.assertEqual(args, ["codex", "queue", "--help"])
            self.queue_calls.append(args)
            return subprocess.CompletedProcess(args, 0, self.queue_help, "")

        with (patch.object(hf, "Cmux", return_value=self.cmux),
              patch.dict("os.environ", self.env),
              patch("claude_inbox_wake._process_reader", return_value=self.processes.get),
              patch.object(hf.os, "getppid", return_value=42),
              patch.object(hf.subprocess, "run", side_effect=queue)):
            return hf.main(["--state-dir", self.temp.name, "coordinator-handoff",
                            "--from-session", self.outgoing["session"], "--session", self.t["session"]])

    def test_codex_queue_handoff_preserves_state_without_a_saved_process_pin(self):
        self.prepare()
        self.assertNotIn("enrollment_process", self.t)
        before_config = self.config_path.read_bytes()
        cli = ["--state-dir", self.temp.name]
        with patch.object(hf, "Cmux", return_value=self.cmux):
            with self.assertRaisesRegex(ValueError, "Session enrollment differs"):
                hf.main([*cli, "enroll", "--harness", "codex", "--session", self.t["session"],
                         "--surface", self.t["surface"], "--label", self.t["label"], "--coordinator"])
        self.assertEqual(self.config_path.read_bytes(), before_config)
        self.guard.update(state="draft", blocks_typing=True)
        with closing(self.app.database()) as db, db:
            db.execute("INSERT INTO attempts VALUES (?,?,?,?,?)",
                       (self.outgoing["session"], uid(), "reminder", 23, "submitted"))
        (self.app.directory / "last-scan.json").write_text('{"mode":"observe"}')

        def other_state():
            return {path.name: path.read_bytes() for path in self.app.directory.iterdir()
                    if path.name not in ("config.json", "monitor.lock")}

        before = other_state()
        expected = {**self.config, "coordinator": self.t["session"]}
        self.assertEqual(self.handoff(), {"coordinator": self.t["session"], "changed": True})
        self.assertEqual(self.app.config(), expected)
        self.assertEqual(other_state(), before)
        with patch.object(hf, "Cmux", return_value=self.cmux):
            self.assertEqual(hf.main([*cli, "status"])["config"], expected)
        self.assertEqual(len(self.queue_calls), 1)
        self.assertFalse(any(call[0] == "paste" for call in self.calls))

    def test_refuses_stale_pointer(self):
        self.prepare()
        another = target("other coordinator")
        self.config["targets"].append(another)
        for current in (another["session"], None):
            with self.subTest(current=current):
                self.config["coordinator"] = current
                hf.atomic_json(self.config_path, self.config)
                before = self.config_path.read_bytes()
                with self.assertRaisesRegex(ValueError, "does not match the expected outgoing session"):
                    self.handoff()
                self.assertEqual(self.config_path.read_bytes(), before)

    def test_refuses_wrong_codex_owner_and_stale_generation(self):
        self.prepare()
        before = self.config_path.read_bytes()
        changes = (
            (self.env, "CMUX_AGENT_LAUNCH_KIND", "claude", "exact native Codex"),
            (self.env, "CODEX_THREAD_ID", uid(), "Caller CODEX_THREAD_ID"),
            (self.env, "CMUX_SURFACE_ID", uid(), "Caller CMUX_SURFACE_ID"),
            (self.env, "CMUX_WORKSPACE_ID", uid(), "Caller CMUX_WORKSPACE_ID"),
            (self.processes, 42, (23, b"codex", 5, 7), "caller process differs"),
            (self.record, "startedAt", 2, "Session generation changed"),
        )
        for mapping, key, value, error in changes:
            with self.subTest(error=error), patch.dict(mapping, {key: value}):
                self.save()
                with self.assertRaisesRegex(ValueError, error):
                    self.handoff()
                self.assertEqual(self.config_path.read_bytes(), before)
        self.assertFalse(self.queue_calls)

    def test_refuses_unready_codex_queue(self):
        self.prepare()
        before = self.config_path.read_bytes()
        with patch.dict(self.guard, {"waiting_on_human": True}):
            with self.assertRaisesRegex(ValueError, "Human draft, approval, unknown input state"):
                self.handoff()
        self.queue_help = "Unsupported command"
        with self.assertRaisesRegex(ValueError, "does not advertise the supported native queue"):
            self.handoff()
        self.assertEqual(self.config_path.read_bytes(), before)

    def test_refuses_custody_holds_on_either_enrollment(self):
        self.prepare()
        before = self.config_path.read_bytes()
        for role, owner in (("Outgoing", self.outgoing), ("Incoming", self.t)):
            with self.subTest(role=role), closing(self.app.database()) as db:
                operation_id = uid()
                with db:
                    db.execute("DELETE FROM custody_adoption_holds")
                    db.execute("INSERT INTO custody_adoption_operations "
                               "(operation_id,plan_json,plan_digest,approval_reference,state,created_at,updated_at) "
                               "VALUES (?,'{}','digest','fixture','accepted',0,0)", (operation_id,))
                    db.execute("INSERT INTO custody_adoption_holds VALUES (?,?,?,?)",
                               (operation_id, "hailing_session", owner["session"], "digest"))
                receipts = self.app.directory / "receipts.sqlite3"
                before_receipts = receipts.read_bytes()
                with self.assertRaisesRegex(ValueError, f"{role} coordinator is held"):
                    self.handoff()
                self.assertEqual(receipts.read_bytes(), before_receipts)
                self.assertEqual(self.config_path.read_bytes(), before)

    def test_retry_verifies_caller_without_rewriting_config(self):
        self.prepare()
        self.assertTrue(self.handoff()["changed"])
        self.assertFalse((self.app.directory / "receipts.sqlite3").exists())
        with patch.object(hf, "atomic_json", wraps=hf.atomic_json) as write:
            self.assertEqual(self.handoff(), {"coordinator": self.t["session"], "changed": False})
            self.processes[42] = (23, b"codex", 5, 7)
            with self.assertRaisesRegex(ValueError, "caller process differs"):
                self.handoff()
            write.assert_not_called()

    def test_requires_monitor_lock(self):
        self.prepare()
        before = self.config_path.read_bytes()
        with self.app.locked():
            with self.assertRaises(hf.LockBusyError):
                self.handoff()
        self.assertEqual(self.config_path.read_bytes(), before)

    def test_claude_queue_handoff_verifies_exact_caller_and_native_binding(self):
        self.prepare(harness="claude")
        self.env["CMUX_AGENT_LAUNCH_KIND"] = "claudeTeams"
        before = self.config_path.read_bytes()
        with patch.dict(self.processes, {42: (23, b"claude", 5, 7)}):
            with self.assertRaisesRegex(ValueError, "Native Claude caller differs"):
                self.handoff()
        with patch.dict(self.processes, {42: (23, b"codex", 5, 7)}):
            with self.assertRaisesRegex(ValueError, "Native Claude caller differs"):
                self.handoff()
        with patch.dict(self.settings, {"receiving": False}):
            with self.assertRaisesRegex(ValueError, "Native inbox receiving is disabled"):
                self.handoff()
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertTrue(self.handoff()["changed"])
        self.assertEqual(self.app.config(), {**self.config, "coordinator": self.t["session"]})
        self.assertFalse(self.queue_calls)


class InstallationTests(unittest.TestCase):
    def test_source_guide_print_is_state_free_outside_a_git_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "uninitialized-home"
            cwd = root / "not-a-git-checkout"
            cwd.mkdir()
            guide = Path(hf.__file__).resolve().with_name("guide.md").read_text()
            command = [sys.executable, str(Path(hf.__file__).resolve()), "--state-dir",
                       str(root / "missing-state"), "guide", "--print"]
            with patch.dict("os.environ", {"HOME": str(home)}, clear=False):
                result = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, guide)
            self.assertEqual(result.stderr, "")
            self.assertFalse(home.exists())
            self.assertFalse((root / "missing-state").exists())

    def test_installed_guide_print_survives_source_removal_without_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "staging-source"
            source.mkdir()
            source_app = Path(hf.__file__).resolve().parent
            for name in install.SOURCE_NAMES:
                if name == "opencode_adapter.py":
                    adapter_dir = root / "opencode-adapter"
                    adapter_dir.mkdir()
                    shutil.copyfile(source_app.parent / "opencode-adapter" / name,
                                    adapter_dir / name)
                else:
                    shutil.copyfile(source_app / name, source / name)
            for skill_name in install.SKILL_NAMES:
                skill = source / skill_name
                skill.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_app / skill_name, skill)
            staged_installer = source / "install.py"
            staged_installer.write_text("")
            expected = (source / "guide.md").read_text()
            self.assertIn("Receive an authorized handoff", expected)
            self.assertIn("discord-watch transfer THREAD_ID --from-session OUTGOING_SESSION_UUID", expected)
            agent_notify_guide = (source / "agent-notify-guide.md").read_text()
            with patch.object(install, "__file__", str(staged_installer)):
                result = install.install(root / "runtime", root / "bin")
            shutil.rmtree(source)

            home = root / "uninitialized-home"
            cwd = root / "not-a-git-checkout"
            cwd.mkdir()
            launcher = result["command"]
            agent_notify_launcher = result["agent_notify_command"]
            for arguments in (("guide", "--print"), ("guide",)):
                with patch.dict("os.environ", {"HOME": str(home)}, clear=False):
                    printed = subprocess.run([launcher, *arguments], cwd=cwd,
                                             capture_output=True, text=True)
                self.assertEqual(printed.returncode, 0, printed.stderr)
                self.assertEqual(printed.stdout, expected)
                self.assertEqual(printed.stderr, "")
            self.assertFalse(home.exists())
            self.assertEqual(Path(result["runtime"], "guide.md").read_text(), expected)
            with patch.dict("os.environ", {"HOME": str(home), "AGENT_NOTIFY_HOME": str(home / "config")}, clear=False):
                printed = subprocess.run([agent_notify_launcher, "guide", "--print"], cwd=cwd,
                                         capture_output=True, text=True)
            self.assertEqual(printed.returncode, 0, printed.stderr)
            self.assertEqual(printed.stdout, agent_notify_guide)
            self.assertEqual(printed.stderr, "")
            self.assertFalse(home.exists())
            self.assertFalse((home / "config").exists())
            self.assertEqual(Path(result["agent_notify_skill"]).read_bytes(),
                             (source_app / install.AGENT_NOTIFY_SKILL_NAME).read_bytes())
            self.assertEqual(Path(result["agent_notify_skill"]).stat().st_mode & 0o222, 0)

    def test_install_survives_checkout_and_uninstall_preserves_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = install.install(root / "runtime", root / "bin")
            launcher = Path(result["command"])
            agent_notify = Path(result["agent_notify_command"])
            self.assertIn("usage:", subprocess.check_output([str(launcher), "--help"], text=True))
            self.assertEqual(subprocess.check_output([str(agent_notify), "guide", "--print"], text=True),
                             Path(result["runtime"], "agent-notify-guide.md").read_text())
            self.assertEqual(install.install(root / "runtime", root / "bin")["runtime"], result["runtime"])
            install.install(root / "runtime", root / "bin", uninstall=True)
            self.assertFalse(launcher.exists())
            self.assertFalse(agent_notify.exists())
            self.assertTrue(Path(result["runtime"]).is_dir())

    def test_skip_agent_notify_updates_only_selected_launchers_and_preserves_it_on_uninstall(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bindir = root / "bin"
            bindir.mkdir()
            runtime_root = root / "runtime"
            installer = Path(install.__file__).resolve()
            hailing = bindir / "hailing-frequencies"
            temporal = bindir / "temporal-beacon"
            hailing.write_text("#!/bin/sh\n" + hf.INSTALL_MARKER + "\nexit 0\n")
            temporal.write_text("#!/bin/sh\n" + install.BEACON_MARKER + "\nexit 0\n")
            hailing.chmod(0o755)
            temporal.chmod(0o755)
            standalone_target = root / "standalone-agent-notify"
            standalone_target.write_text("#!/bin/sh\nprintf 'standalone-active\\n'\n")
            standalone_target.chmod(0o755)
            agent_notify = bindir / "agent-notify"
            agent_notify.symlink_to(standalone_target)

            def metadata(path, follow=False):
                info = path.stat() if follow else path.lstat()
                return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
                        info.st_mtime_ns, info.st_ctime_ns)

            def companion_state():
                return (agent_notify.readlink(), metadata(agent_notify), metadata(standalone_target, True),
                        agent_notify.read_bytes(), standalone_target.read_bytes())

            def selected_state(path):
                info = path.lstat()
                return (path.is_symlink(), path.readlink() if path.is_symlink() else path.read_bytes(),
                        metadata(path))

            old_launchers = {path: selected_state(path) for path in (hailing, temporal)}
            companion_before = companion_state()

            default = subprocess.run([sys.executable, str(installer), "--runtime-root", str(runtime_root),
                                      "--bin-dir", str(bindir)], capture_output=True, text=True)
            self.assertEqual(default.returncode, 1)
            self.assertEqual(default.stdout, "")
            self.assertIn("Refusing symlink agent-notify launcher", default.stderr)
            self.assertEqual({path: selected_state(path) for path in (hailing, temporal)}, old_launchers)
            self.assertEqual(companion_state(), companion_before)
            self.assertFalse(runtime_root.exists())

            installed = subprocess.run([sys.executable, str(installer), "--runtime-root", str(runtime_root),
                                        "--bin-dir", str(bindir), "--skip-agent-notify"],
                                       capture_output=True, text=True)
            self.assertEqual(installed.returncode, 0, installed.stderr)
            self.assertEqual(installed.stderr, "")
            result = json.loads(installed.stdout)
            self.assertTrue(result["agent_notify_skipped"])
            self.assertIsNone(result["agent_notify_command"])
            runtime = Path(result["runtime"])
            self.assertIn(str(runtime / "hailing_frequencies.py"), hailing.read_text())
            self.assertIn(str(runtime / "hailing_frequencies.py"), temporal.read_text())
            self.assertIn(" temporal", temporal.read_text())
            self.assertTrue((runtime / "hailing_frequencies.py").is_file())
            self.assertEqual(subprocess.run([str(hailing), "--help"], capture_output=True, text=True).returncode, 0)
            self.assertEqual(subprocess.run([str(temporal), "--help"], capture_output=True, text=True).returncode, 0)
            self.assertEqual(companion_state(), companion_before)

            removed = subprocess.run([sys.executable, str(installer), "--runtime-root", str(runtime_root),
                                      "--bin-dir", str(bindir), "--uninstall", "--skip-agent-notify"],
                                     capture_output=True, text=True)
            self.assertEqual(removed.returncode, 0, removed.stderr)
            self.assertEqual(removed.stderr, "")
            removal = json.loads(removed.stdout)
            self.assertTrue(removal["agent_notify_skipped"])
            self.assertIsNone(removal["agent_notify_removed"])
            self.assertFalse(hailing.exists())
            self.assertFalse(temporal.exists())
            self.assertEqual(companion_state(), companion_before)
            self.assertTrue(runtime.is_dir())

    def test_skip_agent_notify_keeps_hf_and_temporal_ownership_checks(self):
        for launcher_name in ("hailing-frequencies", "temporal-beacon"):
            for shape in ("unowned", "symlink"):
                with self.subTest(launcher=launcher_name, shape=shape), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    target = root / "foreign-target"
                    target.write_text("foreign target")
                    launcher = root / launcher_name
                    if shape == "symlink":
                        launcher.symlink_to(target)
                    else:
                        launcher.write_text("foreign")
                    standalone_target = root / "standalone-agent-notify"
                    standalone_target.write_text("standalone")
                    companion = root / "agent-notify"
                    companion.symlink_to(standalone_target)
                    original_link = companion.readlink()
                    original_target = standalone_target.read_bytes()
                    with self.assertRaises(ValueError):
                        install.install(root / "runtime", root, skip_agent_notify=True)
                    self.assertTrue(launcher.is_symlink() if shape == "symlink" else launcher.read_text() == "foreign")
                    self.assertEqual(companion.readlink(), original_link)
                    self.assertEqual(standalone_target.read_bytes(), original_target)
                    self.assertFalse((root / "runtime").exists())

    def test_foreign_launcher_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "hailing-frequencies").write_text("foreign")
            with self.assertRaisesRegex(ValueError, "not owned"):
                install.install(root / "runtime", root)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "agent-notify").write_text("foreign")
            with self.assertRaisesRegex(ValueError, "not owned"):
                install.install(root / "runtime", root)


class ServiceTests(unittest.TestCase):
    def test_foreground_service_status_singleton_and_graceful_stop(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = Path(hf.__file__)
            args = [sys.executable, str(app), "--state-dir", temporary]
            subprocess.run([*args, "init", "--interval", "5"], check=True, capture_output=True)
            # No recipients: this must never contact CMUX or submit a prompt.
            process = subprocess.Popen([*args, "serve"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 5
                while not Path(temporary, "last-scan.json").exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(Path(temporary, "last-scan.json").exists())
                duplicate = subprocess.run([*args, "serve"], capture_output=True, text=True, timeout=5)
                self.assertNotEqual(duplicate.returncode, 0)
                self.assertIn("already serves", duplicate.stderr)
                status = json.loads(subprocess.check_output([*args, "status"], text=True))
                self.assertEqual(status["last_scan"]["mode"], "observe")
                process.terminate()
                stdout, stderr = process.communicate(timeout=4)
                self.assertEqual(process.returncode, 0, stderr)
                self.assertIn('"stopped": true', stdout)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
