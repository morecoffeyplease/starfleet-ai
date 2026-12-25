import contextlib
import io
import importlib.util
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
from unittest import mock

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import custody_adoption as adoption
import discord_watch as dw
import hailing_frequencies as hf
import temporal_beacon as tb


SESSION = "11111111-1111-4111-8111-111111111111".upper()
SURFACE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".upper()
WORKSPACE = "cccccccc-cccc-4ccc-8ccc-cccccccccccc".upper()
NEW_SURFACE = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb".upper()
THREAD = "100"
OPERATION = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


class FixtureCmux:
    def __init__(self, hook_directory):
        self.hook_directory = Path(hook_directory)
        self.executable = "fixture-cmux"
        self.bindings = []
        self.submissions = []

    def binding(self, target, **_kwargs):
        self.bindings.append(dict(target))
        if target["started_at"] != 200.0:
            raise ValueError("fixture current generation mismatch")

    def owner_identity_binding(self, target):
        self.binding(target)

    def submit(self, target, message):
        self.submissions.append((dict(target), message))
        return {"submitted": True}


class CustodyAdoptionTests(unittest.TestCase):
    def setUp(self, *, discord_owner=None):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.hailing = root / "hailing"
        self.watch_state = root / "watch"
        self.worktree = (root / "worktree").resolve()
        self.hailing.mkdir(mode=0o700)
        self.watch_state.mkdir(mode=0o700)
        self.worktree.mkdir(mode=0o700)
        self.now = time.time()
        self.old = {"harness": "codex", "session": SESSION, "surface": SURFACE,
                    "workspace": WORKSPACE, "started_at": 100.0,
                    "cutoff": 80.0, "label": "fixture-owner",
                    "delivery_transport": "codex_queue"}
        self.current = {"harness": "codex", "session": SESSION, "surface": SURFACE,
                        "workspace": WORKSPACE, "started_at": 200.0,
                        "cutoff": 80.0, "label": "fixture-owner",
                        "delivery_transport": "codex_queue"}
        hook = {"sessions": {SESSION: {"surfaceId": SURFACE, "workspaceId": WORKSPACE,
                                       "startedAt": 200.0, "cwd": str(self.worktree),
                                       "agentLifecycle": "idle"}}}
        hook_path = self.hailing / "codex-hook-sessions.json"
        hf.atomic_json(hook_path, hook)
        hook_path.chmod(0o600)
        config = {"version": 1, "targets": [self.old], "coordinator": None,
                  "remind_after": 300, "escalate_after": 900, "cooldown": 600, "interval": 30}
        hf.atomic_json(self.hailing / "config.json", config)
        self.cmux = FixtureCmux(self.hailing)
        self.app = dw.Watch(self.watch_state, self.hailing, root / "notify", "fixture-cmux",
                            clock=lambda: self.now, cmux_factory=lambda: self.cmux)
        self._seed_hailing()
        self._seed_watch({**self.old, **(discord_owner or {})})
        self.due_timer, self.uncertain_timer = self._seed_timers()
        self.env = {"CMUX_AGENT_LAUNCH_KIND": "codex", "CODEX_THREAD_ID": SESSION,
                    "CMUX_SURFACE_ID": SURFACE, "CMUX_WORKSPACE_ID": WORKSPACE}
        environment = mock.patch.dict(os.environ, self.env)
        environment.start()
        self.addCleanup(environment.stop)

    def _seed_hailing(self):
        monitor = hf.Monitor(self.hailing, cmux=self.cmux, clock=lambda: self.now)
        with contextlib.closing(monitor.database()) as db:
            db.execute("INSERT INTO attempts VALUES(?,?,?,?,?)",
                       (SESSION, "fixture-message", "prompt", self.now - 20, "uncertain"))
            db.execute("INSERT INTO acknowledgements VALUES(?,?,?,?)",
                       (SESSION, "fixture-message", self.now - 10, "explicit"))
            db.execute("INSERT INTO attention_intents VALUES(?,?,?,?,?,?,?,?)",
                       (SESSION, 100.0, "fixture-event", "a" * 64, "uncertain", 0,
                        self.now - 5, "synthetic uncertain attempt"))
            db.commit()

    def _seed_watch(self, owner):
        with contextlib.closing(self.app.database()) as db:
            owner_json = json.dumps(self.app.binding_snapshot(owner), separators=(",", ":"))
            db.execute("INSERT INTO threads(thread_id,owner_json,cursor,initial_cutoff,is_open,registered_at,"
                       "updated_at,last_poll_at,next_poll_at,catchup_before,catchup_max,last_error_json,"
                       "remote_json,owner_generation,subscription_state,last_activity_at,remote_closed) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (THREAD, owner_json, "140", "120", 1, self.now - 500, self.now - 30,
                        self.now - 20, self.now + 5, "160", "180", None,
                        json.dumps({"id": THREAD, "type": 11}, separators=(",", ":")),
                        1, "active", self.now - 25, 0))
            db.execute("INSERT INTO messages(thread_id,message_id,author_id,author_name,body,attachments_json,"
                       "created_at,state,wake_attempts,last_wake_at,submitted_at,received_at,last_error_json,"
                       "groupable,ingested_at,owner_generation,group_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (THREAD, "151", "500", "Fixture", "pending fixture body", "[]", "2026-11-13T12:00:00Z",
                        "pending", 0, None, None, None, None, 1, self.now, 1, None))
            db.execute("INSERT INTO messages(thread_id,message_id,author_id,author_name,body,attachments_json,"
                       "created_at,state,wake_attempts,last_wake_at,submitted_at,received_at,last_error_json,"
                       "groupable,ingested_at,owner_generation,group_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (THREAD, "152", "500", "Fixture", "uncertain fixture body",
                        json.dumps([{"filename": "kept.txt", "url": "https://example.invalid/kept.txt"}]),
                        "2026-11-13T12:01:00Z", "uncertain", 2, self.now - 3, None, None,
                        json.dumps({"uncertain": "preserved"}), 1, self.now - 3, 1, 1))
            db.execute("INSERT INTO delivery_groups(thread_id,owner_generation,owner_json,status,created_at,"
                       "first_message_id,last_message_id,attempt_count,last_wake_at,submitted_at,last_error_json,legacy) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (THREAD, 1, owner_json, "uncertain", self.now - 4, "152", "152", 1,
                        self.now - 3, None, json.dumps({"uncertain": "preserved"}), 0))
            db.execute("INSERT INTO delivery_group_members(group_id,thread_id,message_id,ordinal) VALUES(1,?,?,0)",
                       (THREAD, "152"))
            db.execute("INSERT INTO delivery_group_attempts(group_id,state,created_at,transport_started_at,"
                       "submitted_at,last_error_json,target_owner_json,target_owner_generation) "
                       "VALUES(1,'uncertain',?,?,?,?,?,1)",
                       (self.now - 4, self.now - 3, None, json.dumps({"uncertain": "preserved"}), owner_json))
            db.commit()

    def _seed_timers(self):
        monitor = hf.Monitor(self.hailing, cmux=self.cmux, clock=lambda: self.now)
        beacon = tb.TemporalBeacon(monitor, clock=lambda: self.now)
        due_id, uncertain_id = str(uuid.uuid4()), str(uuid.uuid4())
        owner_key = tb.TemporalBeacon.owner_key(self.old, str(self.worktree))
        with contextlib.closing(beacon.database()) as db:
            for timer_id, due_at, request_id in ((due_id, self.now - 1, "due-request"),
                                                 (uncertain_id, self.now + 100, "uncertain-request")):
                db.execute("INSERT INTO timers(id,owner_key,harness,session,surface,workspace,started_at,"
                           "canonical_worktree,continuation,schedule,interval,due_at,until_at,status,request_id,"
                           "replacement_key,created_at,updated_at,schedule_spec) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (timer_id, owner_key, "codex", SESSION, SURFACE, WORKSPACE, 100.0,
                            str(self.worktree), "private continuation text", "after", None, due_at,
                            None, "active", request_id, None, self.now - 50, self.now - 50,
                            json.dumps({"schedule": "after", "value": 60, "continuation": "private"})))
            occurrence_id = str(uuid.uuid4())
            db.execute("INSERT INTO timer_occurrences(id,timer_id,sequence,due_at,status,continuation,"
                       "attempted_at,received_at,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                       (occurrence_id, uncertain_id, 1, self.now - 10, "uncertain",
                        "uncertain private continuation", self.now - 5, None, "preserve uncertain"))
            db.commit()
        return due_id, uncertain_id

    def _namespace(self, action, **values):
        defaults = {"adoption_action": action, "operation_id": OPERATION,
                    "thread": [THREAD], "timer_id": [self.due_timer, self.uncertain_timer],
                    "approval_reference": "private-fixture-approval-reference",
                    "plan_digest": None, "from_surface": None, "from_workspace": None, "thread_only": False}
        defaults.update(values)
        return type("Args", (), defaults)()

    def _preview(self):
        return adoption.run(self.app, self._namespace("preview"))

    def _prepare_and_accept(self, **scope):
        preview = adoption.run(self.app, self._namespace("preview", **scope))
        prepared = adoption.run(self.app, self._namespace("prepare", plan_digest=preview["plan_digest"], **scope))
        accepted = adoption.run(self.app, self._namespace("accept", plan_digest=preview["plan_digest"]))
        return preview, prepared, accepted

    def test_preview_is_read_only_and_summarizes_without_private_payloads(self):
        config = (self.hailing / "config.json").read_bytes()
        receipt_db = (self.hailing / "receipts.sqlite3").read_bytes()
        watch_db = (self.watch_state / "discord-watch.sqlite3").read_bytes()
        preview = self._preview()
        self.assertTrue(preview["dry_run"])
        self.assertFalse(preview["writes"])
        self.assertEqual(preview["continuity"], "not_established")
        self.assertEqual(preview["old_owner_tuple"]["started_at"], 100.0)
        self.assertEqual(preview["current_owner_tuple"]["started_at"], 200.0)
        uncertain_summary = next(row for row in preview["resource_summaries"]["temporal_timers"]
                                 if row["timer_id"] == self.uncertain_timer)
        self.assertEqual(uncertain_summary["uncertain_occurrences"], 1)
        rendered = json.dumps(preview)
        self.assertNotIn("private continuation text", rendered)
        self.assertNotIn("uncertain fixture body", rendered)
        self.assertEqual((self.hailing / "config.json").read_bytes(), config)
        self.assertEqual((self.hailing / "receipts.sqlite3").read_bytes(), receipt_db)
        self.assertEqual((self.watch_state / "discord-watch.sqlite3").read_bytes(), watch_db)

    def test_missing_approval_wrong_owner_and_stale_plan_refuse(self):
        with self.assertRaisesRegex(ValueError, "Approval reference is required"):
            adoption.run(self.app, self._namespace("preview", approval_reference=None))
        with self.assertRaisesRegex(ValueError, "at most 24"):
            adoption._normalize_inputs(OPERATION, [str(value) for value in range(1, 26)], [], "fixture")
        preview = self._preview()
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "22222222-2222-4222-8222-222222222222".upper()}):
            with self.assertRaisesRegex(ValueError, "no unique Hailing Frequencies registration"):
                adoption.run(self.app, self._namespace("prepare", plan_digest=preview["plan_digest"]))
        with contextlib.closing(self.app.database(create=False)) as db:
            db.execute("UPDATE messages SET body='changed after preview' WHERE thread_id=? AND message_id='151'",
                       (THREAD,))
            db.commit()
        with self.assertRaisesRegex(ValueError, "Exact custody adoption plan digest is required"):
            adoption.run(self.app, self._namespace("prepare", plan_digest=preview["plan_digest"]))

    def test_routine_empty_polls_preserve_the_reviewed_custody_plan(self):
        with contextlib.closing(self.app.database(create=False)) as db:
            db.execute("UPDATE threads SET catchup_before=NULL,catchup_max=NULL WHERE thread_id=?", (THREAD,))
            db.commit()
        api = mock.create_autospec(dw.Discord, instance=True)
        api.deferred_until.return_value = 0
        api.get.side_effect = lambda path, query=None: [] if query else {"id": THREAD, "type": 11}
        credentials = {"closed_tag": None, "user_id": "500"}
        operation = ["--operation-id", OPERATION]
        scope = ["--approval-reference", "fixture-poll-approval", "--thread", THREAD]

        with mock.patch.object(dw, "Watch", return_value=self.app):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                dw.main(["custody-adoption", "preview", *operation, *scope])
            preview = json.loads(output.getvalue())
            digest = ["--plan-digest", preview["plan_digest"]]
            for action in ("prepare", "apply"):
                self.now += dw.ROUTINE_REST_INTERVAL + 1
                with contextlib.closing(self.app.database(create=False)) as db:
                    thread = self.app._thread(db, THREAD, require_open=False)
                    polled = self.app._poll_thread(db, thread, api, credentials, self.now, routine=True)
                self.assertEqual(polled["status"], "polled")
                self.assertEqual(polled["messages_seen"], 0)
                with contextlib.redirect_stdout(io.StringIO()):
                    action_args = scope if action == "prepare" else []
                    dw.main(["custody-adoption", action, *operation, *digest, *action_args])
                    if action == "prepare":
                        dw.main(["custody-adoption", "accept", *operation, *digest])
        with contextlib.closing(self.app.database(create=False)) as db:
            thread = self.app._thread(db, THREAD, require_open=False)
            self.assertEqual(thread["cursor"], "140")
            self.assertEqual(thread["owner_generation"], 2)
            self.assertEqual(thread["last_poll_at"], self.now)
            self.assertEqual(thread["next_poll_at"], self.now + dw.ROUTINE_REST_INTERVAL)

    def test_prepared_version_one_thread_plan_can_still_complete(self):
        reference = "legacy-fixture-approval"
        plan = adoption._build_plan(self.app, OPERATION, [THREAD], [], reference, schema_version=1)
        digest = adoption._digest(plan)
        adoption._record_operation(self.app, plan, digest, reference, [])
        adoption.run(self.app, self._namespace("accept", plan_digest=digest))
        result = adoption.run(self.app, self._namespace("apply", plan_digest=digest))
        self.assertEqual(result["state"], "complete")

    def test_post_accept_snapshot_change_refuses_before_holding_resources(self):
        preview, _prepared, _accepted = self._prepare_and_accept()
        with contextlib.closing(self.app.database(create=False)) as db:
            db.execute("UPDATE messages SET body='changed after acceptance' "
                       "WHERE thread_id=? AND message_id='151'", (THREAD,))
            db.commit()
        with self.assertRaisesRegex(ValueError, "Selected state changed after acceptance"):
            adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        status = adoption.run(self.app, self._namespace("status", plan_digest=preview["plan_digest"]))
        self.assertEqual(status["state"], "accepted")
        with contextlib.closing(hf.Monitor(self.hailing).database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM custody_adoption_holds "
                                        "WHERE operation_id=?", (OPERATION,)).fetchone()[0], 0)
        with contextlib.closing(self.app.database(create=False)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM custody_adoption_holds "
                                        "WHERE operation_id=?", (OPERATION,)).fetchone()[0], 0)

    def test_competing_central_hold_refuses_without_a_partial_local_hold(self):
        preview, _prepared, _accepted = self._prepare_and_accept()
        other_operation = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        other_digest = "b" * 64
        with contextlib.closing(hf.Monitor(self.hailing).database()) as db:
            db.execute("INSERT INTO custody_adoption_operations(operation_id,plan_json,plan_digest,"
                       "approval_reference,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                       (other_operation, "{}", other_digest, "synthetic competing operation",
                        "applying", self.now, self.now))
            db.execute("INSERT INTO custody_adoption_holds(operation_id,resource_kind,resource_id,plan_digest) "
                       "VALUES(?,?,?,?)", (other_operation, "hailing_session", SESSION, other_digest))
            db.commit()
        with self.assertRaisesRegex(ValueError, "hailing_session resource has a competing custody hold"):
            adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        status = adoption.run(self.app, self._namespace("status", plan_digest=preview["plan_digest"]))
        self.assertEqual(status["state"], "accepted")
        with contextlib.closing(self.app.database(create=False)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM custody_adoption_holds "
                                        "WHERE operation_id=?", (OPERATION,)).fetchone()[0], 0)

    def test_installer_packages_the_adoption_and_temporal_sources(self):
        spec = importlib.util.spec_from_file_location("discord_watch_install", APP_DIR / "install.py")
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        root = Path(self.temp.name) / "install-fixture"

        def provisioner(vendor, _lock_file):
            package = Path(vendor) / "websocket"
            package.mkdir()
            (package / "__init__.py").write_text("__version__ = '1.9.2'\n", encoding="utf-8")

        result = installer.install(root / "runtime", root / "bin", provisioner=provisioner)
        runtime = Path(result["runtime"])
        self.assertTrue((runtime / "custody_adoption.py").is_file())
        self.assertTrue((runtime / "temporal_beacon.py").is_file())
        integrity = json.loads((runtime / "runtime-integrity.json").read_text())
        self.assertIn("custody_adoption.py", integrity["files"])
        self.assertIn("temporal_beacon.py", integrity["files"])
        self.assertIn("quota_alert.py", integrity["files"])
        missing_state = root / "unconfigured"
        preview = subprocess.run(
            [result["command"], "--hailing-state", str(missing_state),
             "custody-adoption", "preview", "--operation-id", OPERATION,
             "--approval-reference", "synthetic-install-check", "--thread", THREAD],
            capture_output=True, text=True, cwd=root, env={**os.environ, "PYTHONPATH": ""},
        )
        self.assertEqual(preview.returncode, 1, preview.stderr)
        self.assertIn(str(missing_state / "config.json"), json.loads(preview.stderr)["error"])
        self.assertFalse(missing_state.exists())

    def test_exact_owner_can_receive_an_adopted_frozen_group(self):
        with contextlib.closing(self.app.database()) as db, db:
            db.execute("UPDATE threads SET catchup_before=NULL,catchup_max=NULL WHERE thread_id=?", (THREAD,))
        preview, _, _ = self._prepare_and_accept()
        adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))

        output = io.StringIO()
        receipt = self.app.receive(THREAD, output=output, group_id=1)
        self.assertEqual(receipt["received"], ["152"])
        self.assertIn("uncertain fixture body", output.getvalue())
        with contextlib.closing(self.app.database(create=False)) as db:
            self.assertEqual(db.execute("SELECT status FROM delivery_groups WHERE id=1").fetchone(), ("received",))
            self.assertEqual(db.execute("SELECT state,target_owner_generation FROM delivery_group_attempts "
                                        "WHERE group_id=1").fetchall(), [("uncertain", 1)])

    def _move_to_new_pane(self):
        self.current["surface"] = NEW_SURFACE
        os.environ["CMUX_SURFACE_ID"] = NEW_SURFACE
        hook = self.hailing / "codex-hook-sessions.json"
        store = json.loads(hook.read_text())
        store["sessions"][SESSION]["surfaceId"] = NEW_SURFACE
        hf.atomic_json(hook, store)
        item = {"placement": {"kind": "local"}, "freshness": {"state": "current"},
                "agents": [{"kind": "codex", "session_id": SESSION, "state": "idle"}],
                "projections": [{"panel_id": NEW_SURFACE, "workspace_id": WORKSPACE}]}
        self.cmux.command = mock.Mock(return_value={
            "truncated": False, "owner_availability": {"agent_sessions": "available"}, "items": [item]})
        self.cmux.rpc = mock.Mock(side_effect=ValueError("Error: not_found: Surface not found"))

    def test_retired_pane_requires_an_explicit_old_surface_and_native_absence(self):
        self._move_to_new_pane()
        state = self.hailing / "config.json"
        old_config = state.read_bytes()
        with self.assertRaisesRegex(ValueError, "no unique Hailing Frequencies registration"):
            self._preview()
        preview_args = self._namespace("preview", from_surface=SURFACE)
        self.cmux.rpc.side_effect = None
        with self.assertRaisesRegex(ValueError, "old pane still exists"):
            adoption.run(self.app, preview_args)
        self.cmux.rpc.side_effect = ValueError("socket gone")
        with self.assertRaisesRegex(ValueError, "could not verify"):
            adoption.run(self.app, preview_args)
        self.assertEqual(state.read_bytes(), old_config)

    def test_same_process_workspace_move_preserves_selected_custody(self):
        workspace = str(uuid.uuid4()).upper()
        hook = self.hailing / "codex-hook-sessions.json"
        store = json.loads(hook.read_text())
        store["sessions"][SESSION].update(workspaceId=workspace, startedAt=self.old["started_at"])
        hf.atomic_json(hook, store)
        self.cmux.binding = mock.Mock()
        moved = {"placement": {"kind": "local"}, "freshness": {"state": "current"},
                 "agents": [{"kind": "codex", "session_id": SESSION, "state": "idle"}],
                 "projections": [{"panel_id": SURFACE, "workspace_id": workspace}]}
        self.cmux.command = mock.Mock(return_value={
            "truncated": False, "owner_availability": {"agent_sessions": "available"}, "items": [moved]})
        message = {"id": str(uuid.uuid4()).upper(), "recipient_surface_id": SURFACE,
                   "recipient_workspace_id": WORKSPACE, "sender_surface_id": str(uuid.uuid4()).upper(),
                   "sender_workspace_id": str(uuid.uuid4()).upper(), "sender_name": "fixture-peer",
                   "created_at": 120.0, "body": "synthetic pending native inbox message"}
        self.cmux.messages = mock.Mock(return_value=[message])
        state = self.hailing / "config.json"
        before = state.read_bytes()
        with self.assertRaisesRegex(ValueError, "workspace changed"):
            self._preview()
        preview_args = self._namespace("preview", from_workspace=WORKSPACE)
        self.cmux.command.return_value["items"].append({
            **moved, "projections": [{"panel_id": SURFACE, "workspace_id": WORKSPACE}]})
        with self.assertRaisesRegex(ValueError, "competing live owner"):
            adoption.run(self.app, preview_args)
        self.assertEqual(state.read_bytes(), before)
        self.cmux.command.return_value["items"].pop()
        preview, _, _ = self._prepare_and_accept(from_workspace=WORKSPACE)
        self.assertEqual(preview["old_owner_tuple"]["workspace"], WORKSPACE)
        self.assertEqual(preview["current_owner_tuple"]["workspace"], workspace)
        self.assertEqual(preview["current_owner_tuple"]["started_at"], self.old["started_at"])
        self.assertEqual(preview["resource_summaries"]["hailing"]["recoverable_inbox_messages"], 1)
        applied = adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        self.assertEqual(applied["state"], "complete")
        self.assertEqual(json.loads(state.read_text())["targets"], [{**self.old, "workspace": workspace}])
        self.cmux.binding.assert_called_with(mock.ANY, require_codex_caller=True)
        monitor = hf.Monitor(self.hailing, cmux=self.cmux)
        rebound = {**self.old, "workspace": workspace}
        self.assertEqual(monitor.source_messages(rebound, [message, {**message, "body": "changed"}]),
                         [message])
        with contextlib.closing(adoption._ro(self.hailing / "receipts.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM acknowledgements").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT workspace FROM timers WHERE id=?", (self.due_timer,)).fetchone()[0],
                             workspace)
        with contextlib.closing(adoption._ro(self.watch_state / "discord-watch.sqlite3")) as db:
            owner = db.execute("SELECT owner_json FROM threads WHERE thread_id=?", (THREAD,)).fetchone()[0]
            self.assertEqual(json.loads(owner)["workspace"], workspace)

    def test_cross_workspace_retired_inbox_is_copied_only_with_cutoff_coverage(self):
        self._move_to_new_pane()
        with contextlib.closing(self.app.database()) as db, db:
            db.execute("UPDATE threads SET catchup_before=NULL,catchup_max=NULL WHERE thread_id=?", (THREAD,))
        workspace = str(uuid.uuid4()).upper()
        hook = self.hailing / "codex-hook-sessions.json"
        store = json.loads(hook.read_text())
        store["sessions"][SESSION]["workspaceId"] = workspace
        hf.atomic_json(hook, store)
        self.cmux.command.return_value["items"][0]["projections"][0]["workspace_id"] = workspace
        message = {"id": str(uuid.uuid4()).upper(), "recipient_surface_id": SURFACE,
                   "recipient_workspace_id": WORKSPACE, "sender_surface_id": str(uuid.uuid4()).upper(),
                   "sender_workspace_id": str(uuid.uuid4()).upper(), "sender_name": "fixture-peer",
                   "created_at": 150.0, "body": "queued to the retired pane"}
        unrelated = {**message, "id": str(uuid.uuid4()).upper(),
                     "recipient_surface_id": str(uuid.uuid4()).upper(), "created_at": 99.0}
        inbox = [message]

        def rpc(method, **_kwargs):
            if method == "surface.input_state":
                raise ValueError("Error: not_found: Surface not found")
            self.assertEqual(method, "agent.message.list")
            return {"messages": inbox}

        self.cmux.rpc.side_effect = rpc
        scope = {"from_surface": SURFACE, "from_workspace": WORKSPACE}
        with mock.patch.object(hf, "SCAN_LIMIT", 1):
            with self.assertRaisesRegex(ValueError, "does not cover.*cutoff"):
                adoption.run(self.app, self._namespace("preview", **scope))
        inbox.append(unrelated)
        with mock.patch.object(hf, "SCAN_LIMIT", 2):
            preview, _, _ = self._prepare_and_accept(**scope)
            self.assertEqual(preview["resource_summaries"]["hailing"]["recoverable_inbox_messages"], 1)
            adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        inbox.clear()
        monitor = hf.Monitor(self.hailing, cmux=self.cmux)
        rebound = hf.Monitor(self.hailing).config()["targets"][0]
        self.assertEqual(rebound["cutoff"], self.old["cutoff"])
        self.assertEqual(monitor.source_messages(rebound, []), [message])
        output = io.StringIO()
        receipt = self.app.receive(THREAD, output=output, group_id=1)
        self.assertEqual(receipt["received"], ["152"])
        self.assertIn("uncertain fixture body", output.getvalue())
        with contextlib.closing(self.app.database(create=False)) as db:
            self.assertEqual(db.execute("SELECT state,target_owner_generation FROM delivery_group_attempts "
                                        "WHERE group_id=1").fetchall(), [("uncertain", 1)])

    def test_retired_pane_refuses_an_ambiguous_live_owner_and_unsafe_input(self):
        self._move_to_new_pane()
        preview_args = self._namespace("preview", from_surface=SURFACE)
        self.cmux.command.return_value["items"] *= 2
        with self.assertRaisesRegex(ValueError, "competing live owner"):
            adoption.run(self.app, preview_args)
        with mock.patch.object(self.cmux, "binding", side_effect=ValueError("unknown input state")):
            with self.assertRaisesRegex(ValueError, "unknown input state"):
                adoption.run(self.app, preview_args)

    def test_retired_pane_refuses_an_occupied_destination(self):
        self._move_to_new_pane()
        config_path = self.hailing / "config.json"
        config = json.loads(config_path.read_text())
        config["targets"].append({**self.current, "session": str(uuid.uuid4()).upper()})
        hf.atomic_json(config_path, config)
        with self.assertRaisesRegex(ValueError, "receiving pane already has"):
            adoption.run(self.app, self._namespace("preview", from_surface=SURFACE))

    def test_retired_pane_rechecks_retirement_after_owner_acceptance(self):
        self._move_to_new_pane()
        preview, _, _ = self._prepare_and_accept(from_surface=SURFACE)
        self.cmux.rpc.side_effect = None
        with self.assertRaisesRegex(ValueError, "old pane still exists"):
            adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        self.assertEqual(json.loads((self.hailing / "config.json").read_text())["targets"], [self.old])

    def test_partial_apply_holds_and_resumes_same_operation_without_replaying_uncertain_work(self):
        self._assert_partial_apply()

    def test_retired_pane_partial_apply_resumes_without_replaying_uncertain_work(self):
        self._move_to_new_pane()
        self._assert_partial_apply(from_surface=SURFACE)

    def _assert_partial_apply(self, **scope):
        preview, prepared, accepted = self._prepare_and_accept(**scope)
        self.assertEqual(prepared["state"], "prepared")
        self.assertEqual(accepted["state"], "accepted")
        with mock.patch.object(adoption, "_apply_discord", side_effect=RuntimeError("fixture interruption")):
            with self.assertRaisesRegex(RuntimeError, "fixture interruption"):
                adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        status = adoption.run(self.app, self._namespace("status", plan_digest=preview["plan_digest"]))
        self.assertEqual(status["state"], "applying")
        with contextlib.closing(self.app.database(create=False)) as db:
            hold = self.app._custody_adoption_hold(db, THREAD)
            self.assertEqual(hold["state"], "applying")
            rows = db.execute("SELECT state,wake_attempts,body FROM messages WHERE thread_id=? ORDER BY message_id",
                              (THREAD,)).fetchall()
            self.assertEqual(rows[1], ("uncertain", 2, "uncertain fixture body"))
        monitor = hf.Monitor(self.hailing, self.cmux, clock=lambda: self.now)
        beacon = tb.TemporalBeacon(monitor, clock=lambda: self.now)
        during = beacon.tick(send=True)
        self.assertTrue(any(row.get("status") == "custody_adoption_hold" for row in during["timers"]))
        self.assertEqual(self.cmux.submissions, [])
        with contextlib.closing(beacon.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM timer_occurrences WHERE timer_id=?",
                                        (self.due_timer,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT status FROM timer_occurrences WHERE timer_id=?",
                                        (self.uncertain_timer,)).fetchone()[0], "uncertain")
        output = io.StringIO()
        with self.assertRaisesRegex(ValueError, "held by an explicit custody adoption"):
            self.app.receive(THREAD, output=output, group_id=1)
        self.assertEqual(output.getvalue(), "")
        self.app = dw.Watch(self.watch_state, self.hailing, Path(self.temp.name) / "notify",
                            "fixture-cmux", clock=lambda: self.now,
                            cmux_factory=lambda: self.cmux)
        result = adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        self.assertEqual(result["state"], "complete")
        duplicate = adoption.run(self.app, self._namespace("apply", plan_digest=preview["plan_digest"]))
        self.assertTrue(duplicate["idempotent"])
        with contextlib.closing(self.app.database(create=False)) as db:
            thread = self.app._thread(db, THREAD)
            self.assertEqual(thread["owner"], self.app.binding_snapshot(self.current))
            self.assertEqual(thread["owner"]["delivery_transport"], "codex_queue")
            self.assertEqual(thread["owner_generation"], 2)
            self.assertTrue(self.app._generation_chain_valid(db, thread, 1,
                            json.loads(db.execute("SELECT owner_json FROM delivery_groups WHERE id=1").fetchone()[0])))
            rows = db.execute("SELECT state,wake_attempts FROM messages WHERE thread_id=? ORDER BY message_id",
                              (THREAD,)).fetchall()
            self.assertEqual(rows, [("pending", 0), ("uncertain", 2)])
            events = db.execute("SELECT event_type,continuity,from_worktree,to_worktree "
                                "FROM ownership_events WHERE thread_id=?", (THREAD,)).fetchall()
            event_type = "custody_adoption_retired_pane" if scope else "custody_adoption"
            self.assertEqual(events, [(event_type, "not_established",
                                       "not_recorded_by_hf_or_dw", str(self.worktree))])
            self.assertIsNone(self.app._custody_adoption_hold(db, THREAD))
            wake = self.app._wake_one(db, thread, self.now)
            self.assertEqual((wake["state"], wake["would_wake"]), ("uncertain", False))
            self.assertEqual(self.cmux.submissions, [])
        after = beacon.tick(send=True)
        self.assertTrue(any(row.get("timer_id") == self.due_timer for row in after["timers"]))
        self.assertEqual(len(self.cmux.submissions), 1)
        with contextlib.closing(beacon.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM timer_occurrences WHERE timer_id=?",
                                        (self.due_timer,)).fetchone()[0], 1, after)
            self.assertEqual(db.execute("SELECT status FROM timer_occurrences WHERE timer_id=?",
                                        (self.uncertain_timer,)).fetchone()[0], "uncertain")
            hailing_target = json.loads((self.hailing / "config.json").read_text())["targets"][0]
            self.assertEqual(hailing_target["started_at"], 200.0)
            self.assertEqual(hailing_target["surface"], self.current["surface"])
            self.assertEqual(hailing_target["delivery_transport"], "codex_queue")
            selected = db.execute("SELECT surface,owner_key FROM timers WHERE id=?", (self.due_timer,)).fetchone()
            self.assertEqual(selected, (self.current["surface"], beacon.owner_key(self.current, str(self.worktree))))
            self.assertEqual(hailing_target["cutoff"], 80.0)


class ClaudeCustodyFixture(unittest.TestCase):
    from_surface = None

    def setUp(self):
        import claude_inbox_wake as wake

        fixture = self.fixture = CustodyAdoptionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(discord_owner={"harness": "claude", "delivery_transport": "claude_cmux_queue",
                                     "surface": self.from_surface or SURFACE})
        fixture.cmux = hf.Cmux("fixture-cmux", hook_directory=fixture.hailing)
        self.inventory = {
            "truncated": False, "owner_availability": {"agent_sessions": "available"},
            "items": [{"placement": {"kind": "local"}, "freshness": {"state": "current"},
                       "agents": [{"kind": "claude", "session_id": SESSION, "state": "idle"}],
                       "projections": [{"panel_id": SURFACE, "workspace_id": WORKSPACE}]}],
        }
        fixture.cmux.command = mock.Mock(return_value=self.inventory)

        def rpc(method, **params):
            if method == "surface.input_state":
                if params["surface_id"] == NEW_SURFACE:
                    raise ValueError("Error: not_found: Surface not found")
                return {"surface_id": SURFACE, "workspace_id": WORKSPACE, "agent": True,
                        "terminal": True, "state": "empty", "blocks_typing": False,
                        "waiting_on_human": False}
            if method == "agent.message.settings":
                return {"messages_enabled": True, "receiving": True, "workspace_receiving": True}
            raise AssertionError(f"Unexpected CMUX RPC: {method}")

        fixture.cmux.rpc = mock.Mock(side_effect=rpc)
        self.monitor = hf.Monitor(fixture.hailing, cmux=fixture.cmux)
        self.config_path = fixture.hailing / "config.json"
        self.hook_path = fixture.hailing / "claude-hook-sessions.json"
        self.old_pin = {"pid": 4321, "pidStartSeconds": 100, "pidStartMicroseconds": 12}
        self.new_pin = {"pid": 5432, "pidStartSeconds": 200, "pidStartMicroseconds": 34}
        fixture.old.update(harness="claude", delivery_transport="claude_cmux_queue",
                           surface=self.from_surface or SURFACE,
                           enrollment_process=self.old_pin,
                           claude_inbox_wake={"enabled": True, "project_root": str(fixture.worktree),
                                              "pid": 4321, "pid_start_seconds": 100,
                                              "pid_start_microseconds": 12},
                           claude_inbox_wake_project=str(fixture.worktree))
        config = self.monitor.config()
        config["targets"] = [fixture.old]
        config["targets"].append({**fixture.current, "session": str(uuid.uuid4()).upper(),
                                  "surface": str(uuid.uuid4()).upper()})
        hf.atomic_json(self.config_path, config)
        self.store = {"sessions": {SESSION: {"surfaceId": SURFACE, "workspaceId": WORKSPACE,
                                              "startedAt": 200.0, "cwd": str(fixture.worktree),
                                              **self.new_pin}},
                      "activeSessionsBySurface": {SURFACE: {"sessionId": SESSION}}}
        hf.atomic_json(self.hook_path, self.store)
        fixture.cmux.claude_inbox_wake_binding = mock.Mock(wraps=fixture.cmux.claude_inbox_wake_binding)
        self.processes = {5432: (1, b"claude", 200, 34), 7000: (5432, b"python", 200, 35)}
        for patcher in (mock.patch.dict(os.environ, {"CMUX_AGENT_LAUNCH_KIND": "claude",
                                                     "CLAUDE_CODE_SESSION_ID": SESSION}),
                        mock.patch.object(hf, "Cmux", return_value=fixture.cmux),
                        mock.patch.object(wake, "_process_reader", return_value=self.processes.get),
                        mock.patch.object(wake.os, "getppid", return_value=7000),
                        mock.patch.object(wake.os, "kill", side_effect=ProcessLookupError)):
            patcher.start()
            self.addCleanup(patcher.stop)


class ClaudeCustodyRefreshFixture(ClaudeCustodyFixture):
    def setUp(self):
        super().setUp()
        fixture = self.fixture
        with contextlib.closing(self.monitor.database()) as db:
            historical = {**fixture.old, "started_at": 50, "surface": NEW_SURFACE,
                          "claude_inbox_wake": {"pid": 3210, "pid_start_seconds": 50,
                                                "pid_start_microseconds": 1}}
            self.historical_batch = self.monitor.reserve(
                db, historical, [{"id": str(uuid.uuid4()).upper()}], "reminder", 60,
                claude_inbox_wake=True)
        preview, _, _ = fixture._prepare_and_accept(timer_id=[], from_surface=self.from_surface)
        self.digest = preview["plan_digest"]
        done = adoption.run(fixture.app, fixture._namespace("apply", plan_digest=self.digest))
        self.assertEqual(done["state"], "complete")

    def add_event(self, token, generation, pin, surface=SURFACE, status="pending"):
        with contextlib.closing(self.monitor.database()) as db:
            db.execute("INSERT INTO claude_inbox_wake_events(token,batch_token,session,started_at,pid,"
                       "pid_start_seconds,pid_start_microseconds,surface,workspace,message_ids_json,"
                       "created_at,covered_until,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (token, token + "-batch", SESSION, generation, *pin, surface, WORKSPACE,
                        '["fixture-message"]', generation + 10, 0, status))
            db.commit()

    def command(self, action="refresh", digest=None, operation_id=OPERATION):
        args = ["--state-dir", str(self.fixture.hailing), "inbox-wake", action, "--session", SESSION]
        if action == "refresh":
            args.extend(["--operation-id", operation_id, "--plan-digest", digest or self.digest])
        return hf.main(args)

    def assert_refused(self, reason, **args):
        config = self.config_path.read_bytes()
        db = (self.fixture.hailing / "receipts.sqlite3").read_bytes()
        with self.assertRaisesRegex(ValueError, reason):
            self.command(**args)
        self.assertEqual(self.config_path.read_bytes(), config)
        self.assertEqual((self.fixture.hailing / "receipts.sqlite3").read_bytes(), db)


class ClaudeCustodyRefreshTests(ClaudeCustodyRefreshFixture):
    def test_completed_custody_refreshes_both_pins_and_preserves_historical_event(self):
        with self.assertRaisesRegex(ValueError, "unresolved Claude inbox wake events"):
            self.command("enable")
        before = self.monitor.config()
        receipts = (self.fixture.hailing / "receipts.sqlite3").read_bytes()
        watch = (self.fixture.watch_state / "discord-watch.sqlite3").read_bytes()
        expected = before["targets"][0]
        self.assertEqual(expected["surface"], SURFACE)
        self.assertEqual(expected["enrollment_process"], self.old_pin)
        expected["enrollment_process"] = self.new_pin
        expected["claude_inbox_wake"].update(pid=5432, pid_start_seconds=200, pid_start_microseconds=34)
        result = self.command()
        self.assertTrue(result["changed"])
        self.assertEqual(result["historical_unresolved_events_preserved"], 1)
        self.assertEqual(self.monitor.config(), before)
        config_bytes = self.config_path.read_bytes()
        self.assertFalse(self.command()["changed"])
        self.assertEqual(self.config_path.read_bytes(), config_bytes)
        self.assertEqual((self.fixture.hailing / "receipts.sqlite3").read_bytes(), receipts)
        self.assertEqual((self.fixture.watch_state / "discord-watch.sqlite3").read_bytes(), watch)
        self.assertFalse((self.fixture.worktree / ".claude" / "settings.local.json").exists())

    def test_refresh_requires_absolute_native_worktree_even_from_adopted_directory(self):
        record = self.store["sessions"][SESSION]
        original_cwd = Path.cwd()
        try:
            os.chdir(self.fixture.worktree)
            for evidence in ({}, {"workingDirectory": ""}, {"cwd": "."}, {"workingDirectory": "."}):
                with self.subTest(evidence=evidence):
                    record.pop("cwd", None)
                    record.pop("workingDirectory", None)
                    record.update(evidence)
                    hf.atomic_json(self.hook_path, self.store)
                    self.assert_refused("absolute native Claude worktree")
            record.pop("cwd", None)
            record["workingDirectory"] = str(self.fixture.worktree)
            hf.atomic_json(self.hook_path, self.store)
            self.assertTrue(self.command()["changed"])
        finally:
            os.chdir(original_cwd)

    def test_refresh_refuses_pending_hook_batch_without_matching_event(self):
        with contextlib.closing(self.monitor.database()) as db:
            db.execute("DELETE FROM claude_inbox_wake_events WHERE batch_token=?", (self.historical_batch,))
            db.commit()
        self.assert_refused("event ledger is missing for pending receipts")

    def test_refresh_preserves_existing_project_settings_and_does_not_need_discord_state(self):
        settings_dir = self.fixture.worktree / ".claude"
        settings_dir.mkdir()
        settings = settings_dir / "settings.local.json"
        hf.atomic_json(settings, {"permissions": {"allow": ["fixture"]}, "hooks": {"Stop": []}})
        before = settings.read_bytes()
        self.fixture.watch_state.rename(self.fixture.watch_state.with_name("unavailable-watch"))
        self.assertTrue(self.command()["changed"])
        self.assertEqual(settings.read_bytes(), before)

    def test_refresh_requires_monitor_lock_and_revalidates_native_record(self):
        with self.monitor.locked():
            self.assert_refused("Another Hailing Frequencies operation owns this state")

        def change_native_record(*_args, **_kwargs):
            self.store["sessions"][SESSION]["startedAt"] = 201.0
            hf.atomic_json(self.hook_path, self.store)

        self.fixture.cmux.claude_inbox_wake_binding.side_effect = change_native_record
        self.assert_refused("binding or generation changed")

    def test_missing_or_inconsistent_custody_proof_refuses(self):
        self.assert_refused("completed custody adoption", operation_id=str(uuid.uuid4()))
        self.assert_refused("immutable custody adoption plan digest", digest="0" * 64)
        cases = [
            ("custody_adoption_operations", "state", "accepted", "completed custody adoption"),
            ("custody_adoption_operations", "approval_reference", "", "approval evidence"),
            ("custody_adoption_operations", "accepted_owner_json", "{}", "current-owner acceptance"),
            ("custody_adoption_operations", "plan_json", "{}", "immutable custody adoption plan digest"),
            ("custody_adoption_events", "old_owner_digest", "0" * 64, "committed Hailing custody"),
            ("custody_adoption_events", "after_preserved_digest", "0" * 64, "committed Hailing custody"),
        ]
        for table, column, value, reason in cases:
            with self.subTest(column=column), contextlib.closing(self.monitor.database()) as db:
                original = db.execute(f"SELECT {column} FROM {table} WHERE operation_id=?", (OPERATION,)).fetchone()[0]
                db.execute(f"UPDATE {table} SET {column}=? WHERE operation_id=?", (value, OPERATION))
                db.commit()
                self.assert_refused(reason)
                db.execute(f"UPDATE {table} SET {column}=? WHERE operation_id=?", (original, OPERATION))
                db.commit()
        with contextlib.closing(self.monitor.database()) as db:
            db.execute("DELETE FROM custody_adoption_events WHERE resource_kind='hailing_session'")
            db.commit()
        self.assert_refused("committed Hailing custody")

    def test_current_target_must_match_planned_cutoff_and_both_pins(self):
        original = self.monitor.config()
        changes = [
            {"cutoff": 81.0}, {"delivery_transport": "cmux"}, {"enrollment_process": self.new_pin},
            {"claude_inbox_wake": {**original["targets"][0]["claude_inbox_wake"], "pid": 5432}},
        ]
        for change in changes:
            with self.subTest(change=change):
                config = self.monitor.config()
                config["targets"][0] = {**original["targets"][0], **change}
                hf.atomic_json(self.config_path, config)
                self.assert_refused("Current Hailing target differs")
        hf.atomic_json(self.config_path, original)
        self.assertTrue(self.command()["changed"])

    def test_live_or_unverifiable_predecessor_refuses(self):
        self.processes[4321] = (1, b"claude", 100, 12)
        self.assert_refused("prior Claude inbox-wake process is still live")
        self.processes[4321] = (1, b"claude", 0, 0)
        self.assert_refused("birth evidence is unavailable")
        del self.processes[4321]
        with mock.patch("claude_inbox_wake.os.kill", return_value=None):
            self.assert_refused("Cannot verify that the predecessor Claude process ended")
        self.processes[4321] = (1, b"other", 190, 12)
        self.assertTrue(self.command()["changed"])

    def test_current_native_identity_birth_and_worktree_must_be_exact(self):
        with mock.patch.dict(os.environ, {"CMUX_SURFACE_ID": NEW_SURFACE}):
            self.assert_refused("does not match the enrolled target")
        self.processes[5432] = (1, b"claude", 200, 35)
        self.assert_refused("no longer live")
        self.processes[5432] = (1, b"claude", 200, 34)
        self.store["sessions"]["duplicate"] = dict(self.store["sessions"][SESSION])
        hf.atomic_json(self.hook_path, self.store)
        self.assert_refused("ambiguous")
        del self.store["sessions"]["duplicate"]
        self.store["sessions"][SESSION]["cwd"] = str(self.fixture.hailing)
        hf.atomic_json(self.hook_path, self.store)
        self.assert_refused("worktree differs")
        self.store["sessions"][SESSION]["cwd"] = str(self.fixture.worktree)
        hf.atomic_json(self.hook_path, self.store)
        self.fixture.cmux.claude_inbox_wake_binding.side_effect = ValueError("fixture input hold")
        self.assert_refused("fixture input hold")

    def test_unresolved_current_predecessor_and_ambiguous_older_events_refuse(self):
        cases = [
            (200, (5432, 200, 34), SURFACE),
            (100, (4321, 100, 12), SURFACE),
            (100, (3210, 50, 1), NEW_SURFACE),
            (50, (4321, 100, 12), NEW_SURFACE),
            (50, (5432, 200, 34), NEW_SURFACE),
        ]
        for status in ("pending", "claimed", "uncertain"):
            for generation, process, surface in cases:
                with self.subTest(status=status, generation=generation, process=process, surface=surface):
                    self.add_event("blocking", generation, process, surface, status)
                    self.assert_refused("current, predecessor, or ambiguous provenance")
                    with contextlib.closing(self.monitor.database()) as db:
                        db.execute("DELETE FROM claude_inbox_wake_events WHERE token='blocking'")
                        db.commit()
        self.assertTrue(self.command()["changed"])


class ClaudeThreadOnlyAdoptionTests(ClaudeCustodyFixture):
    scope = ["--thread-only", "--thread", THREAD]

    def setUp(self):
        super().setUp()
        fixture = self.fixture
        self.config = self.monitor.config()
        self.config["targets"][0]["started_at"] = 200.0
        hf.atomic_json(self.config_path, self.config)
        with contextlib.closing(fixture.app.database(create=False)) as db, db:
            db.execute("INSERT INTO messages(thread_id,message_id,author_id,author_name,body,attachments_json,"
                       "created_at,state,received_at,ingested_at,owner_generation) VALUES(?,?,?,?,?,?,?,'received',?,?,1)",
                       (THREAD, "150", "500", "Fixture", "earlier receipt", "[]",
                        "2026-11-13T11:59:00Z", fixture.now - 10, fixture.now - 20))
        self.paths = [self.config_path, fixture.hailing / "receipts.sqlite3",
                      fixture.watch_state / "discord-watch.sqlite3"]
        self.cli = ["--state-dir", str(fixture.watch_state), "--hailing-state", str(fixture.hailing),
                    "--notify-home", str(fixture.app.notify_home), "--cmux", "fixture-cmux"]

    def adopt(self, action, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(dw.main([*self.cli, "custody-adoption", action,
                                      "--operation-id", OPERATION, *args]), 0)
        return json.loads(output.getvalue())

    def preview(self, scope=None):
        return self.adopt("preview", "--approval-reference", "fixture approval",
                          *(self.scope if scope is None else scope))

    def accept(self, preview):
        digest = ["--plan-digest", preview["plan_digest"]]
        self.adopt("prepare", "--approval-reference", "fixture approval", *self.scope, *digest)
        with self.assertRaisesRegex(ValueError, "Current-owner acceptance is required"):
            self.adopt("apply", *digest)
        self.adopt("accept", *digest)
        return digest

    def snapshot(self):
        with contextlib.closing(adoption._ro(self.paths[2])) as db:
            return adoption._dw_snapshot(db, THREAD, 2)

    def hailing_history(self):
        with contextlib.closing(adoption._ro(self.paths[1])) as db:
            return {table: adoption._rows(db, table, "1", ()) for table in adoption._tables(db)
                    if not table.startswith("custody_adoption_")}

    def test_thread_only_preview_and_exact_frozen_group_receipt(self):
        original = [path.read_bytes() for path in self.paths]
        directories = [set(path.parent.iterdir()) for path in self.paths]
        with self.assertRaisesRegex(ValueError, "Current owner still matches the enrolled generation"):
            self.preview(["--thread", THREAD])
        preview = self.preview()
        self.assertEqual(preview["old_owner_tuple"]["started_at"], 100.0)
        self.assertEqual(preview["current_owner_tuple"]["started_at"], 200.0)
        self.assertEqual([path.read_bytes() for path in self.paths], original)
        self.assertEqual([set(path.parent.iterdir()) for path in self.paths], directories)
        self.assertNotIn("uncertain fixture body", json.dumps(preview))
        history = self.hailing_history()
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "Exact custody adoption plan digest is required"):
            self.adopt("prepare", "--approval-reference", "different approval", *self.scope,
                       "--plan-digest", preview["plan_digest"])
        digest = self.accept(preview)
        self.assertEqual(self.adopt("apply", *digest)["state"], "complete")
        after = self.snapshot()
        self.assertEqual(after["thread"]["owner_generation"], 2)
        self.assertEqual(after["messages"][0], before["messages"][0])
        self.assertEqual(after["messages"][1]["owner_generation"], 2)
        self.assertEqual(after["messages"][2], before["messages"][2])
        self.assertEqual(adoption._dw_preserved_digest(after, OPERATION),
                         adoption._dw_preserved_digest(before))
        self.assertEqual(self.hailing_history(), history)
        self.assertEqual(self.config_path.read_bytes(), original[0])
        app = self.fixture.app
        with mock.patch.object(self.fixture.cmux, "submit") as submit:
            with contextlib.closing(app.database(create=False)) as db:
                wake = app._wake_one(db, app._thread(db, THREAD), self.fixture.now)
            self.assertEqual((wake["state"], wake["would_wake"]), ("uncertain", False))
            submit.assert_not_called()
        self.fixture.now += 10
        api = mock.create_autospec(dw.Discord, instance=True)
        api.deferred_until.return_value = 0
        api.get.side_effect = lambda path, query=None: [] if query else {"id": THREAD, "type": 11}
        with (mock.patch.object(dw, "Watch", return_value=app),
              mock.patch.object(app, "read_credentials",
                                return_value=({"closed_tag": None, "user_id": "500"}, api)),
              contextlib.redirect_stdout(io.StringIO()) as scan_output):
            self.assertEqual(dw.main([*self.cli, "scan", "--only-thread", THREAD]), 0)
        result, = json.loads(scan_output.getvalue())["threads"]
        self.assertEqual(result["status"], "polled")
        self.assertFalse(result["catchup_pending"])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(dw.main([*self.cli, "receive", "--thread", THREAD, "--group", "1"]), 0)
        self.assertIn("uncertain fixture body", output.getvalue())
        self.assertNotIn("pending fixture body", output.getvalue())
        self.assertEqual([row["state"] for row in self.snapshot()["messages"]],
                         ["received", "pending", "received"])

    def test_thread_only_refuses_stale_hailing_and_discord_before_first_write(self):
        digest = self.accept(self.preview())
        owner = self.snapshot()["thread"]["owner_json"]
        changed = self.monitor.config()
        changed["targets"][0]["label"] = "changed after acceptance"
        hf.atomic_json(self.config_path, changed)
        with self.assertRaisesRegex(ValueError, "Hailing Frequencies.*changed"):
            self.adopt("apply", *digest)
        self.assertEqual(self.snapshot()["thread"]["owner_json"], owner)
        hf.atomic_json(self.config_path, self.config)
        with contextlib.closing(self.fixture.app.database(create=False)) as db, db:
            db.execute("UPDATE threads SET cursor='141' WHERE thread_id=?", (THREAD,))
        with self.assertRaisesRegex(ValueError, "Selected state changed"):
            self.adopt("apply", *digest)
        self.assertEqual(self.snapshot()["thread"]["owner_json"], owner)
        self.assertEqual(self.adopt("status", *digest)["state"], "accepted")

    def test_thread_only_rejects_scope_and_owner_mismatches(self):
        for scope in (["--thread-only"], [*self.scope, "--thread", "101"],
                      [*self.scope, "--timer-id", self.fixture.due_timer],
                      [*self.scope, "--from-surface", NEW_SURFACE],
                      [*self.scope, "--from-workspace", NEW_SURFACE]):
            with self.subTest(scope=scope), self.assertRaisesRegex(ValueError, "exactly one Discord"):
                self.preview(scope)
        before = self.snapshot()["thread"]
        owner = json.loads(before["owner_json"])
        with contextlib.closing(self.fixture.app.database(create=False)) as db:
            for changes, reason in (({"session": NEW_SURFACE}, "exact current Claude binding"),
                                    ({"surface": NEW_SURFACE}, "exact current Claude binding"),
                                    ({"workspace": NEW_SURFACE}, "exact current Claude binding"),
                                    ({"delivery_transport": "cmux"}, "exact current Claude binding"),
                                    ({"started_at": 200.0}, "strictly older"),
                                    ({"started_at": 300.0}, "strictly older")):
                with self.subTest(changes=changes):
                    with db:
                        db.execute("UPDATE threads SET owner_json=?", (json.dumps({**owner, **changes}),))
                    with self.assertRaisesRegex(ValueError, reason):
                        self.preview()
            for closed in ("is_open=0,remote_closed=0", "is_open=1,remote_closed=1"):
                with db:
                    db.execute(f"UPDATE threads SET owner_json=?,{closed}", (before["owner_json"],))
                with self.assertRaisesRegex(ValueError, "open Discord Watch thread"):
                    self.preview()
            with db:
                db.execute("UPDATE threads SET remote_closed=0")
                db.execute("UPDATE messages SET state='uncertain' WHERE message_id='151'")
            with self.assertRaisesRegex(ValueError, "legacy delivery evidence"):
                self.preview()
            with db:
                db.execute("UPDATE messages SET state='pending' WHERE message_id='151'")
        self.inventory["items"].append({**self.inventory["items"][0], "projections": [
            {"panel_id": NEW_SURFACE, "workspace_id": WORKSPACE}]})
        with self.assertRaisesRegex(ValueError, "competing live owner"):
            self.preview()
        self.inventory["items"].pop()
        changed = self.monitor.config()
        changed["targets"][0]["started_at"] = 100.0
        hf.atomic_json(self.config_path, changed)
        with self.assertRaisesRegex(ValueError, "Hailing Frequencies.*live Claude generation"):
            self.preview()

    def test_thread_only_retry_after_gateway_reconnect_before_discord_commit(self):
        app = self.fixture.app
        app.begin_gateway_recovery("initial recovery")
        digest = self.accept(self.preview())
        with mock.patch.object(adoption, "_apply_discord", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.adopt("apply", *digest)
        interrupted = self.snapshot()
        self.assertEqual(interrupted["thread"]["owner_generation"], 1)
        self.assertEqual(self.adopt("status", *digest)["state"], "applying")
        app.begin_gateway_recovery("reconnect")
        recovered = self.snapshot()["gateway_recovery"]
        self.assertNotEqual(recovered, interrupted["gateway_recovery"])
        self.assertEqual(self.adopt("apply", *digest)["state"], "complete")
        self.assertEqual(self.snapshot()["gateway_recovery"], recovered)

    def test_thread_only_partial_retry_rechecks_hailing_without_holding_it(self):
        app = self.fixture.app
        app.begin_gateway_recovery("initial recovery")
        digest = self.accept(self.preview())
        with mock.patch.object(adoption, "_record_journal_event", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.adopt("apply", *digest)
        after_discord_commit = self.snapshot()
        self.assertEqual(len(after_discord_commit["ownership_events"]), 1)
        self.assertEqual(self.adopt("status", *digest)["state"], "applying")
        self.assertIsNone(self.monitor.custody_adoption_hold("hailing_session", SESSION))
        self.assertIsNone(self.monitor.custody_adoption_hold("temporal_timer", self.fixture.due_timer))
        with contextlib.closing(self.fixture.app.database(create=False)) as db:
            self.assertEqual(self.fixture.app._custody_adoption_hold(db, THREAD)["state"], "applying")
        changed = self.monitor.config()
        changed["targets"][0]["enrollment_process"] = self.new_pin
        hf.atomic_json(self.config_path, changed)
        with self.assertRaisesRegex(ValueError, "Hailing Frequencies.*changed"):
            self.adopt("apply", *digest)
        self.assertEqual(self.snapshot(), after_discord_commit)
        hf.atomic_json(self.config_path, self.config)
        api = mock.create_autospec(dw.Discord, instance=True)
        api.deferred_until.return_value = 0
        api.get.side_effect = AssertionError("held thread must not poll")
        with mock.patch.object(app, "read_credentials",
                               return_value=({"closed_tag": None, "user_id": "500"}, api)):
            app._rest_recovery_turn(only_thread=THREAD)
        after_worker = self.snapshot()
        self.assertNotEqual(after_worker["gateway_recovery"], after_discord_commit["gateway_recovery"])
        with contextlib.closing(self.monitor.database()) as db, db:
            db.execute("INSERT INTO attempts VALUES(?,?,?,?,?)",
                       (SESSION, "new-fixture-message", "prompt", self.fixture.now, "submitted"))
        history = self.hailing_history()
        self.assertEqual(self.adopt("apply", *digest)["state"], "complete")
        hf.atomic_json(self.config_path, changed)
        self.assertTrue(self.adopt("apply", *digest)["idempotent"])
        self.assertEqual(self.snapshot(), after_worker)
        self.assertEqual(self.hailing_history(), history)
        with contextlib.closing(adoption._ro(self.paths[1])) as db:
            self.assertEqual(db.execute("SELECT resource_kind,resource_id FROM custody_adoption_events "
                                        "WHERE operation_id=?", (OPERATION,)).fetchall(),
                             [("discord_thread", THREAD)])
        with contextlib.closing(self.fixture.app.database(create=False)) as db:
            self.assertIsNone(self.fixture.app._custody_adoption_hold(db, THREAD))


class ClaudeMovedCustodyRefreshTests(ClaudeCustodyRefreshFixture):
    from_surface = NEW_SURFACE

    def test_refresh_refuses_stale_or_competing_projection_after_moved_pane_adoption(self):
        item = self.inventory["items"][0]
        item["freshness"]["state"] = "stale"
        with self.subTest(inventory="stale"):
            self.assert_refused("missing, stale or competing live owner")
        item["freshness"]["state"] = "current"
        self.inventory["items"].append({
            **item, "projections": [{"panel_id": str(uuid.uuid4()).upper(), "workspace_id": WORKSPACE}]})
        with self.subTest(inventory="competing"):
            self.assert_refused("missing, stale or competing live owner")
        self.inventory["items"].pop()
        expected = self.monitor.config()
        self.assertEqual(expected["targets"][0]["surface"], SURFACE)
        expected["targets"][0]["enrollment_process"] = self.new_pin
        expected["targets"][0]["claude_inbox_wake"].update(
            pid=5432, pid_start_seconds=200, pid_start_microseconds=34)
        receipts = (self.fixture.hailing / "receipts.sqlite3").read_bytes()
        result = self.command()
        self.assertTrue(result["changed"])
        self.assertEqual(result["historical_unresolved_events_preserved"], 1)
        self.assertEqual(self.monitor.config(), expected)
        self.assertEqual((self.fixture.hailing / "receipts.sqlite3").read_bytes(), receipts)


if __name__ == "__main__":
    unittest.main()
