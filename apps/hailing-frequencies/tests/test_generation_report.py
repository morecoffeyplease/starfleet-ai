import hashlib
import json
import os
from contextlib import ExitStack, closing
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import test_monitor as fixtures
import hailing_frequencies as hf
import generation_report
import quota_alert
import temporal_beacon


class GenerationReportTests(unittest.TestCase):
    def setUp(self):
        binding = fixtures.BindingTests()
        binding.setUp()
        self.addCleanup(binding.doCleanups)
        self.binding = binding
        self.target = binding.t
        self.root = Path(binding.temp.name)
        self.config_path = self.root / "config.json"
        self.app = hf.Monitor(self.root, binding.cmux, clock=lambda: 5)
        self.discord = self.root / "discord"
        self.discord.mkdir()
        self.record = binding.store["sessions"][self.target["session"]]
        self.record.update(pid=23, pidStartSeconds=5, pidStartMicroseconds=6, cwd=str(self.root))
        self.target.update(cutoff=2, enrollment_process={
            field: self.record[field] for field in ("pid", "pidStartSeconds", "pidStartMicroseconds")
        })
        self.write_config()
        self.save_hook()
        self.env = {"CMUX_AGENT_LAUNCH_KIND": "claude", "CLAUDE_CODE_SESSION_ID": self.target["session"],
                    "CMUX_WORKSPACE_ID": self.target["workspace"], "CMUX_SURFACE_ID": self.target["surface"]}
        self.source = [fixtures.message(self.target, at=timestamp) for timestamp in (1.5, 2.5, 4.5)]
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.dict(os.environ, self.env, clear=True))
        patches.enter_context(patch.object(hf, "Cmux", return_value=binding.cmux))
        patches.enter_context(patch.object(binding.cmux, "messages", return_value=self.source))
        patches.enter_context(patch("claude_inbox_wake._process_reader", return_value=self.process))
        patches.enter_context(patch("claude_inbox_wake.os.getppid", side_effect=lambda: self.record["pid"]))
        with closing(self.app.database()) as db, db:
            db.execute("INSERT INTO acknowledgements VALUES (?,?,?,?)",
                       (self.target["session"], self.source[1]["id"], 3, "fixture"))
        beacon = temporal_beacon.TemporalBeacon(self.app, clock=lambda: 5)
        self.timer = beacon.set(after="15s", continuation="fixture", request_id="fixture")["timer"]
        self.record["startedAt"] = 4
        self.save_hook()

    def save_hook(self):
        self.binding.save()
        (self.root / "claude-hook-sessions.json").chmod(0o600)

    def write_config(self):
        hf.atomic_json(self.config_path, dict(version=1, targets=[self.target], coordinator=None,
                                            remind_after=5, escalate_after=10, cooldown=5, interval=5))

    def process(self, pid):
        if pid == self.record["pid"]:
            return 1, b"claude", self.record["pidStartSeconds"], self.record["pidStartMicroseconds"]
        return (1, b"python", 7, 8) if pid == 24 else None

    def snapshots(self):
        return {str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).digest()
                for path in self.root.rglob("*") if path.is_file()}

    def report(self, *flags):
        before = self.snapshots()
        report = hf.main(["--state-dir", str(self.root), "generation-check", "--session",
                          self.target["session"], *flags])
        self.assertEqual(self.snapshots(), before)
        self.assertTrue(report["report_only"])
        self.assertFalse(report["changed"])
        self.assertNotIn("paste", [call[0] for call in self.binding.calls])
        return report

    def test_opt_in_checks_prior_eligibility_and_requires_worktree(self):
        self.assertNotIn("consumers", self.report())
        report = self.report("--consumer-report", "--discord-state-dir", str(self.discord))
        self.assertEqual(report["result"], "same_process_changed_generation")
        self.assertEqual(report["consumers"]["hailing"], {
            "status": "eligible", "reason": "preserve_original_cutoff_source_eligibility_and_receipts",
            "prior_eligible": 2, "requires_preserved_eligibility": 1,
        })
        self.assertEqual(report["consumers"]["temporal_beacon"]["status"], "eligible")
        self.assertEqual(report["consumers"]["discord_watch"]["reason"], "state_database_unavailable")
        self.assertEqual(report["consumers"]["claude_inbox_wake"]["status"], "not_applicable")
        self.assertEqual(self.report("--consumer-report", "--discord-state-dir", str(self.discord)), report)

        self.record["cwd"] = str(self.discord)
        self.save_hook()
        self.assertEqual({row["reason"] for row in self.report("--consumer-report")["consumers"].values()},
                         {"canonical_worktree_changed"})

    def test_replacement_missing_pin_and_native_hold_never_inspect_consumers(self):
        self.record["pidStartMicroseconds"] += 1
        self.save_hook()
        before_replacement = self.report("--consumer-report")
        self.assertEqual({row["reason"] for row in before_replacement["consumers"].values()},
                         {"different_process"})
        self.record["pidStartMicroseconds"] -= 1
        self.save_hook()
        self.binding.guard["waiting_on_human"] = True
        self.assertEqual({row["reason"] for row in self.report("--consumer-report")["consumers"].values()},
                         {"held"})
        self.binding.guard["waiting_on_human"] = False
        del self.target["enrollment_process"]
        self.write_config()
        self.assertEqual({row["reason"] for row in self.report("--consumer-report")["consumers"].values()},
                         {"missing_enrollment_process"})
        self.binding.cmux.messages.assert_not_called()

    def test_active_outcomes_are_held_without_rewriting_history(self):
        with closing(self.app.database()) as db, db:
            db.execute("INSERT INTO attention_intents VALUES (?,?,?,?,?,?,?,?)",
                       (self.target["session"], 1, "uncertain", "fixture-digest", "uncertain", 1, 5, "fixture"))
            db.execute("INSERT INTO timer_occurrences(id,timer_id,sequence,due_at,status,continuation) "
                       "VALUES (?,?,?,?,?,?)", (fixtures.uid(), self.timer["id"], 1, 20, "uncertain", "fixture"))
        report = self.report("--consumer-report")["consumers"]
        self.assertEqual(report["hailing"]["reason"], "hailing_delivery_attempt_unresolved")
        self.assertEqual(report["hailing"]["requires_preserved_eligibility"], 1)
        self.assertEqual(report["temporal_beacon"]["reason"], "timer_occurrence_or_custody_unresolved")

    def test_hailing_reminder_reservation_holds_without_attention_intent(self):
        for outcome in ("pending_hook", "uncertain"):
            with self.subTest(outcome=outcome):
                with closing(self.app.database()) as db, db:
                    db.execute("DELETE FROM batches")
                    db.execute("INSERT INTO batches VALUES (?,?,?,?,?)",
                               (outcome, self.target["session"], 5, outcome, "reminder"))
                self.assertEqual(self.report("--consumer-report")["consumers"]["hailing"]["reason"],
                                 "hailing_delivery_attempt_unresolved")

    def test_backwards_generation_cannot_widen_prior_hailing_eligibility(self):
        with closing(self.app.database()) as db, db:
            db.execute("UPDATE timers SET started_at=3,owner_key=?",
                       (temporal_beacon.TemporalBeacon.owner_key({**self.target, "started_at": 3}, str(self.root.resolve())),))
        self.target["started_at"] = 3
        self.write_config()
        self.record["startedAt"] = 1.5
        self.save_hook()
        self.assertEqual(self.report("--consumer-report")["consumers"]["hailing"]["reason"],
                         "hailing_eligibility_boundary_reversed")
        self.binding.cmux.messages.assert_not_called()

    def test_worktree_quota_watch_holds_generation_report_before_any_alert(self):
        worktree = str(self.root.resolve())
        beacon = temporal_beacon.TemporalBeacon(self.app, clock=lambda: 5)
        owner_key = beacon.owner_key(self.target, worktree)
        with closing(beacon.database()) as db, db:
            quota_alert.activate_watch(db, quota_alert.PROVIDER_TABLES["claude"], owner_key,
                                       self.target["session"], worktree, "fixture", 5,
                                       quota_alert.WORKTREE_WATCH)
        self.assertEqual(self.report("--consumer-report")["consumers"]["temporal_beacon"]["reason"],
                         "active_quota_watch_outside_scope")

    def test_discord_current_gateway_epoch_needs_exact_thread_work(self):
        path = self.discord / "discord-watch.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                "CREATE TABLE threads(thread_id,owner_json,is_open,remote_closed,owner_generation,"
                "catchup_before,catchup_max); CREATE TABLE messages(thread_id,state); "
                "CREATE TABLE delivery_groups(thread_id,status); CREATE TABLE custody_adoption_holds(thread_id); "
                "CREATE TABLE gateway_state(id,recovery_epoch); INSERT INTO gateway_state VALUES (1,2); "
                "CREATE TABLE gateway_recovery_work(epoch,thread_id,owner_generation,state);")
            db.execute("INSERT INTO threads VALUES ('test-thread',?,1,0,1,NULL,NULL)",
                       (json.dumps(generation_report.exact_owner(self.target)),))
            db.execute("INSERT INTO gateway_recovery_work VALUES (1,'test-thread',1,'complete')")
        flags = ("--consumer-report", "--discord-state-dir", str(self.discord))
        self.assertEqual(self.report(*flags)["consumers"]["discord_watch"]["reason"],
                         "discord_gateway_recovery_unproven")

    def test_closed_discord_thread_still_reports_unreceived_reply(self):
        path = self.discord / "discord-watch.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                "CREATE TABLE threads(thread_id,owner_json,is_open,remote_closed,owner_generation,"
                "catchup_before,catchup_max); CREATE TABLE messages(thread_id,state); "
                "CREATE TABLE delivery_groups(thread_id,status); CREATE TABLE custody_adoption_holds(thread_id);")
            db.execute("INSERT INTO threads VALUES ('test-thread',json_object('session',?),0,1,1,NULL,NULL)",
                       (self.target["session"],))
            db.execute("INSERT INTO messages VALUES ('test-thread','pending')")
        flags = ("--consumer-report", "--discord-state-dir", str(self.discord))
        self.assertEqual(self.report(*flags)["consumers"]["discord_watch"]["reason"],
                         "closed_discord_thread_has_unresolved_obligations")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE messages SET state='received'")
        self.assertEqual(self.report(*flags)["consumers"]["discord_watch"]["status"], "not_applicable")

    def test_wal_database_is_held_without_opening_sqlite_sidecars(self):
        path = self.discord / "discord-watch.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE fixture(value)")
        self.assertFalse(Path(f"{path}-shm").exists())
        self.assertEqual(generation_report.inspect(generation_report.discord, path, self.target)["reason"],
                         "state_database_journal_unsupported")
        self.assertFalse(Path(f"{path}-shm").exists())
