"""Owner-bound onboarding, adoption receipts and complete bounded review output."""
import contextlib
import copy
import json
import os
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from test_preferences import mp, SCRIPT


class OnboardingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "config"
        self.state = self.root / "state"
        self.app = mp.App(self.config, self.state)
        self.call("init", "--examples")
        self.call("authority-set", "fixture authority")
        self.activate("Codex-only")
        self.recipient = {"workspace": str(uuid.uuid4()), "surface": str(uuid.uuid4()),
                          "session": "native-owner", "harness": "codex"}

    def call(self, *args):
        return mp.execute(mp.parser().parse_args(["--config-dir", str(self.config), "--state-dir", str(self.state), *args]))

    def activate(self, profile):
        with patch.object(mp.App, "current", return_value={"items": [], "truncated": False}):
            return self.call("activate", profile, "--orchestrators", "future-only")

    def inventory(self, recipient=None):
        r = recipient or self.recipient
        return {"truncated": False, "items": [{"lifecycle": "running", "freshness": {"state": "current"},
                "projections": [{"workspace_id": r["workspace"], "panel_id": r["surface"]}],
                "agents": [{"session_id": r["session"], "kind": r["harness"], "state": "working"}]}]}

    def identify(self, recipient=None):
        r = recipient or self.recipient
        return {"caller": {"surface_type": "terminal", "workspace_id": r["workspace"], "surface_id": r["surface"]}}

    def enroll(self):
        with patch.object(mp, "run_json", return_value=self.identify()), patch.object(mp.App, "current", return_value=self.inventory()):
            return self.call("enroll-self", "lane")

    def adopt(self, token=None):
        token = token or self.call("status")["active"]["selection"]
        with patch.object(mp, "run_json", return_value=self.identify()), patch.object(mp.App, "current", return_value=self.inventory()):
            return self.call("adopt", "lane", "--selection", token)

    def test_startup_compares_intent_without_changing_shared_selection(self):
        before = self.app.config_path.read_bytes()
        report = self.call("startup", "--expect-profile", "Codex-Muse")
        self.assertEqual(report["exit_code"], 2)
        self.assertEqual(report["active_profile"], "Codex-only")
        self.assertTrue(report["profile_mismatch"])
        self.assertEqual([r["harness"] for r in report["roles"]["advanced_review"]], ["codex"])
        self.assertEqual(self.call("startup", "--expect-profile", "Codex-only")["exit_code"], 0)
        self.assertEqual(before, self.app.config_path.read_bytes())
        cli = subprocess.run([sys.executable, str(SCRIPT), "--config-dir", str(self.config), "--state-dir", str(self.state),
                              "startup", "--expect-profile", "Claude-only"], capture_output=True, text=True)
        self.assertEqual(cli.returncode, 2)
        self.assertTrue(json.loads(cli.stdout)["profile_mismatch"])

    def test_no_profile_and_unknown_intent_cannot_claim_dispatch_readiness(self):
        config = self.app.config(); config["active"] = None; mp.write(self.app.config_path, config)
        self.assertFalse(self.call("startup")["ready_for_dispatch"])
        with self.assertRaises(mp.PreferenceError):
            self.call("startup", "--expect-profile", "unknown")

    def test_successor_enrollment_requires_explicit_replacement_and_does_not_send_commands(self):
        outgoing = dict(self.recipient, session="outgoing", surface=str(uuid.uuid4()))
        self.app.save_state("orchestrators", {"lane": outgoing})
        with patch.object(mp, "run_json", return_value=self.identify()) as identity, \
                patch.object(mp.App, "current", return_value=self.inventory()), patch.object(mp, "run_command") as command:
            with self.assertRaises(mp.PreferenceError):
                self.call("enroll-self", "lane")
            self.assertEqual(self.app.state("orchestrators", {})["lane"], outgoing)
            wrong = dict(outgoing, surface=str(uuid.uuid4()))
            with self.assertRaisesRegex(mp.PreferenceError, "Exact previous.*owner changed"):
                self.call("enroll-self", "lane", "--replace", "--expect-owner", json.dumps(wrong))
            self.assertEqual(self.app.state("orchestrators", {})["lane"], outgoing)
            result = self.call("enroll-self", "lane", "--replace", "--expect-owner", json.dumps(outgoing))
        self.assertEqual(result["replaced"], outgoing)
        self.assertEqual(self.app.state("orchestrators", {})["lane"], self.recipient)
        self.assertTrue(all(c.args[0][-1] == "identify" for c in identity.call_args_list))
        command.assert_not_called()

    def test_self_enrollment_rejects_ambiguous_stale_truncated_and_nonterminal_callers(self):
        variants = []
        ambiguous = self.inventory(); ambiguous["items"][0]["agents"].append({"session_id": "worker", "kind": "codex", "state": "working"})
        variants.append(ambiguous)
        stale = self.inventory(); stale["items"][0]["freshness"]["state"] = "stale"; variants.append(stale)
        truncated = self.inventory(); truncated["truncated"] = True; variants.append(truncated)
        for inventory in variants:
            with self.subTest(inventory=inventory), patch.object(mp, "run_json", return_value=self.identify()), \
                    patch.object(mp.App, "current", return_value=inventory), self.assertRaises(mp.PreferenceError):
                self.call("enroll-self", "lane")
        identity = self.identify(); identity["caller"]["surface_type"] = "browser"
        for packet in (identity, {"caller": None}, {"caller": "unverified"}):
            with patch.object(mp, "run_json", return_value=packet), self.assertRaises(mp.PreferenceError):
                self.call("enroll-self", "lane")
        self.assertEqual(self.app.state("orchestrators", {}), {})

    def test_capped_single_visible_owner_preserves_ordinary_paths(self):
        for harness in ("codex", "muse", "claude"):
            with self.subTest(harness=harness):
                self.recipient.update(harness=harness, session=str(uuid.uuid4()))
                inventory = self.inventory()
                item = inventory["items"][0]
                item["omitted"] = {"agents": 2, "projections": 0}
                item["agents"].extend({"session_id": str(uuid.uuid4()), "kind": harness, "state": "ended"}
                                      for _ in range(7))
                with patch.object(mp, "run_json", return_value=self.identify()), \
                        patch.object(mp.App, "current", return_value=inventory), \
                        patch.object(mp, "native_hook_store") as native_store:
                    self.assertEqual(self.app.caller(), self.recipient)
                    self.call("enroll-self", "lane", "--replace")
                    self.assertEqual(mp.capture_dispatch_owner(self.app),
                                     {"status": "verified", "identity": self.recipient})
                    if harness != "claude":
                        self.assertEqual(mp.capture_dispatch_owner(self.app, raise_ambiguous=True),
                                         {"status": "verified", "identity": self.recipient})
                        token = self.call("status")["active"]["selection"]
                        self.assertEqual(self.call("adopt", "lane", "--selection", token)["recipient"], self.recipient)
                    native_store.assert_not_called()

    def test_adoption_is_separate_idempotent_and_invalidated_by_selection_or_owner(self):
        self.enroll()
        self.assertEqual(self.call("status")["adoption"]["lane"]["status"], "not_acknowledged")
        first = self.adopt()
        self.assertEqual(first["at"], self.adopt()["at"])
        self.assertEqual(self.call("status")["adoption"]["lane"]["status"], "acknowledged")
        self.activate("Claude-only")
        self.assertEqual(self.call("status")["adoption"]["lane"]["status"], "stale_selection")
        with self.assertRaises(mp.PreferenceError):
            self.adopt(first["selection"])
        self.app.save_state("orchestrators", {"lane": dict(self.recipient, session="successor")})
        self.assertEqual(self.call("status")["adoption"]["lane"]["status"], "stale_owner")
        with self.assertRaises(mp.PreferenceError):
            self.adopt()

    def test_uuid_case_does_not_change_recipient_ownership(self):
        upper = {**self.recipient, "workspace": self.recipient["workspace"].upper(), "surface": self.recipient["surface"].upper()}
        self.app.save_state("orchestrators", {"lane": upper})
        self.assertIsNone(self.enroll()["replaced"])
        self.adopt()
        self.app.save_state("orchestrators", {"lane": upper})
        self.assertEqual(self.call("status")["adoption"]["lane"]["status"], "acknowledged")

    def test_notification_retry_targets_replacement_even_when_old_owner_was_queued(self):
        self.enroll()
        with patch.object(mp.App, "current", return_value=self.inventory()), \
                patch.object(mp, "run_json", return_value={"id": str(uuid.uuid4()), "state": "queued"}):
            self.call("notify", "--retry")
        notice = self.app.state("notification", {})
        self.assertEqual(notice["recipients"]["lane"]["recipient"], self.recipient)
        successor = dict(self.recipient, surface=str(uuid.uuid4()), session="successor")
        self.app.save_state("orchestrators", {"lane": successor})
        with patch.object(mp.App, "current", return_value=self.inventory(successor)), \
                patch.object(mp, "run_json", return_value={"id": str(uuid.uuid4()), "state": "queued"}) as send:
            result = self.call("notify", "--retry")
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[0][3], successor["surface"])
        self.assertEqual(result["notification"]["recipients"]["lane"]["recipient"], successor)
        self.assertEqual(self.call("status")["adoption"]["lane"]["status"], "not_acknowledged")

    def test_legacy_queue_receipt_is_reconciled_once_without_claiming_adoption(self):
        self.enroll()
        notice = self.app.state("notification", {})
        notice["recipients"]["lane"] = {"status": "queued", "receipt": {"id": str(uuid.uuid4())}}
        self.app.save_state("notification", notice)
        with patch.object(mp.App, "current", return_value=self.inventory()), \
                patch.object(mp, "run_json", return_value={"id": str(uuid.uuid4()), "state": "queued"}) as send:
            self.call("notify", "--retry")
            self.call("notify", "--retry")
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.call("status")["adoption"]["lane"]["status"], "not_acknowledged")

    def test_owner_changed_during_notification_is_not_sent_the_old_notice(self):
        self.enroll()
        def replace_before_send(_app):
            self.app.save_state("orchestrators", {"lane": dict(self.recipient, session="successor")})
            return self.inventory()
        with patch.object(mp.App, "current", replace_before_send), patch.object(mp, "run_json") as send:
            result = self.call("notify", "--retry")
        send.assert_not_called()
        self.assertIn("Registration changed", result["notification"]["recipients"]["lane"]["error"])

    def test_large_untracked_scope_is_bounded_but_artifact_mutation_still_invalidates_approval(self):
        repo = self.root / "repo"; repo.mkdir()
        for argv in (("init", "-q"), ("config", "user.name", "Fixture"), ("config", "user.email", "fixture@example.invalid")):
            subprocess.run(["git", "-C", str(repo), *argv], check=True, capture_output=True)
        (repo / "product.py").write_text("original\n")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "baseline"], check=True)
        (repo / "product.py").write_text("changed\n")
        artifacts = repo / ".planning/administrator/8199"; artifacts.mkdir(parents=True)
        for n in range(150): (artifacts / f"capture-{n}.json").write_text(str(n))
        facts = self.root / "facts.json"; facts.write_text(json.dumps(dict.fromkeys(mp.FLAGS, False)))
        plan = self.call("review-plan", "--cwd", str(repo), "--base", "HEAD", "--facts", str(facts),
                         "--purpose", "later")
        self.assertEqual(plan["paths_count"], 151)
        self.assertEqual(plan["untracked_paths_count"], 150)
        self.assertEqual(len(plan["paths"]), 20)
        self.assertEqual(plan["tracked_paths"], ["product.py"])
        full = self.call("review-inspect", plan["id"], "--full")
        self.assertEqual(len(full["paths"]), 151)
        self.assertEqual(full["scope"], plan["scope"])
        self.assertIn("file_threshold", plan["reasons"])
        approval = self.call("approve-review", plan["id"], "--authorization", "Fixture authorization")
        (artifacts / "capture-0.json").write_text("unrelated capture changed")
        brief = self.root / "brief.md"; brief.write_text("Fixture review")
        with self.assertRaisesRegex(mp.PreferenceError, "scope/profile changed"):
            self.call("dispatch", "--role", "advanced_review", "--slot", "1", "--cwd", str(repo),
                      "--task-file", str(brief), "--review-plan", plan["id"], "--approval", approval["id"])
        self.assertNotEqual(mp.review_scope(self.app.config(), repo, "HEAD", json.loads(facts.read_text()))["scope"], plan["scope"])

    def test_legacy_review_plan_is_readable_without_inventing_path_classification(self):
        record_id = uuid.uuid4().hex
        legacy = {"id": record_id, "paths": ["old.py"], "counted_files": ["old.py"], "scope": "original"}
        self.app.save_state("reviews/" + record_id, legacy)
        result = self.call("review-inspect", record_id)
        self.assertEqual(result["scope"], "original")
        self.assertEqual(result["path_classification"], "unavailable_in_legacy_plan")
        self.assertIsNone(result["untracked_paths_count"])


class NativeCallerRecoveryTest(unittest.TestCase):
    call = OnboardingTest.call
    activate = OnboardingTest.activate
    inventory = OnboardingTest.inventory
    identify = OnboardingTest.identify
    enroll = OnboardingTest.enroll

    def setUp(self):
        OnboardingTest.setUp(self)
        self.recipient.update(session=str(uuid.uuid4()), harness="claude")
        self.activate("Claude-Codex")
        self.enroll()
        self.current = self.inventory()
        self.current["owner_availability"] = {"agent_sessions": "available"}
        self.item = self.current["items"][0]
        self.item.update(placement={"kind": "local"}, omitted={"agents": 0, "projections": 0})
        self.helper = {"session_id": str(uuid.uuid4()), "kind": "codex", "state": "idle",
                       "has_hook_lifecycle_state": True}
        self.item["agents"].append(self.helper)
        self.identification = self.identify()
        self.worktree = (self.root / "owner").resolve()
        self.worktree.mkdir()
        self.hooks = self.root / ".cmuxterm"
        self.hooks.mkdir()
        self.record = {"surfaceId": self.recipient["surface"].upper(),
                       "workspaceId": self.recipient["workspace"].upper(), "startedAt": 101,
                       "pid": 42, "pidStartSeconds": 100, "pidStartMicroseconds": 5,
                       "cwd": str(self.worktree), "agentLifecycle": "working"}
        self.store = {"sessions": {self.recipient["session"].upper(): self.record},
                      "activeSessionsBySurface": {self.recipient["surface"].upper():
                                                  {"sessionId": self.recipient["session"]}}}
        self.processes = {43: (42, b"bash", 102, 7), 42: (1, b"claude", 100, 5)}
        self.route = {"source": "pid", "pid_resolution": "controlling_tty", "pid": 42,
                      "workspace_id": self.recipient["workspace"], "surface_id": self.recipient["surface"]}
        self.env = {"CMUX_AGENT_LAUNCH_KIND": "claude", "CLAUDE_CODE_SESSION_ID": self.recipient["session"],
                    "CMUX_SURFACE_ID": self.recipient["surface"], "CMUX_WORKSPACE_ID": self.recipient["workspace"]}
        self.token = self.call("status")["active"]["selection"]

    def save_hooks(self, harness, value):
        path = self.hooks / f"{harness}-hook-sessions.json"
        mp.write(path, value)
        return path

    def cmux(self, argv, stdin=None):
        if argv[-1] == "identify":
            return copy.deepcopy(self.identification)
        if "agent.resolve_delivery_target" in argv:
            self.assertEqual(json.loads(argv[-1]), {"pid": 42, "pid_resolution": "controlling_tty"})
            return copy.deepcopy(self.route)
        self.fail(f"Unexpected CMUX operation {argv}")

    @contextlib.contextmanager
    def native(self):
        self.save_hooks("claude", self.store)
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, self.env, clear=True))
            stack.enter_context(patch.object(mp.Path, "home", return_value=self.root))
            stack.enter_context(patch.object(mp.Path, "cwd", return_value=self.worktree))
            stack.enter_context(patch.object(mp.os, "getppid", return_value=43))
            stack.enter_context(patch.object(mp, "native_process_reader", return_value=self.processes.get))
            stack.enter_context(patch.object(mp, "native_process_worktree", return_value=self.worktree))
            stack.enter_context(patch.object(mp, "run_json", side_effect=self.cmux))
            stack.enter_context(patch.object(mp.App, "current", side_effect=lambda app=None: copy.deepcopy(self.current)))
            yield

    def adopt(self, name="lane", token=None):
        return self.call("adopt", name, "--selection", token or self.token)

    def saved_bytes(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for directory in (self.config, self.state, self.hooks)
                for path in directory.rglob("*") if path.is_file() and path.name != ".lock"}

    @contextlib.contextmanager
    def dispatch_fixture(self):
        task = self.root / "task.md"
        task.write_text("Do the fixture task.")
        with patch.object(mp.shutil, "which", return_value="codex"), \
                patch.object(mp, "stream_codex", return_value=subprocess.CompletedProcess([], 0)) as stream, \
                patch.object(mp, "process_birth_identity", return_value="fixture dispatch birth"):
            yield (lambda: self.call("dispatch", "--role", "implementer", "--cwd", str(self.worktree),
                                     "--task-file", str(task))), stream

    def test_final_inventory_revalidates_directory_and_ended_sibling_uniqueness(self):
        historical_id = str(uuid.uuid4())
        historical = {"session_id": historical_id, "kind": "codex", "state": "ended"}
        self.item["agents"].append(historical)
        alias = self.root / "owner-link"
        self.item.update(cwd=str(alias), working_directory=str(self.worktree))
        self.item["agents"][0]["evidence"] = {"owner": "AgentChatSessionRegistry", "reference": "stable"}

        def duplicate_ended(current, item):
            other = copy.deepcopy(item)
            other["projections"][0]["panel_id"] = str(uuid.uuid4())
            other["agents"] = [dict(historical, state="working")]
            current["items"].append(other)

        def retarget_directory(current, item):
            alias.unlink()
            alias.symlink_to(self.root)

        with self.native(), self.dispatch_fixture() as (dispatch, stream), \
                patch.object(mp.os, "kill", side_effect=ProcessLookupError):
            self.save_hooks("codex", {"sessions": {historical_id: dict(self.record, pid=199,
                             pidStartSeconds=80, agentLifecycle="idle")}})
            for name, command in (("adopt", self.adopt), ("dispatch", dispatch)):
                for label, change in (
                    ("cwd", lambda current, item: item.update(cwd=str(self.root))),
                    ("working_directory", lambda current, item: item.update(working_directory=str(self.root))),
                    ("removed cwd", lambda current, item: item.pop("cwd")),
                    ("retargeted canonical cwd", retarget_directory),
                    ("duplicate ended sibling", duplicate_ended),
                    ("reference", lambda current, item: item["agents"][0]["evidence"].update(reference="changed")),
                ):
                    with self.subTest(command=name, change=label):
                        alias.unlink(missing_ok=True)
                        alias.symlink_to(self.worktree)
                        observed = 0

                        def inventory():
                            nonlocal observed
                            observed += 1
                            current = copy.deepcopy(self.current)
                            item = current["items"][0]
                            item["agents"][0]["evidence"]["observed_at"] = str(observed)
                            if observed == 3:
                                change(current, item)
                            return current

                        before = self.saved_bytes()
                        with patch.object(mp.App, "current", side_effect=inventory), self.assertRaises(mp.PreferenceError):
                            command()
                        self.assertEqual(observed, 3)
                        self.assertEqual(self.saved_bytes(), before)
                        stream.assert_not_called()

    def test_final_inventory_rechecks_unique_enrollment_after_concurrent_enroll(self):
        other_config = self.root / "other-config"
        mp.write(other_config / "profiles.json", self.app.config())
        competing = dict(self.recipient, surface=str(uuid.uuid4()))
        with self.native(), self.dispatch_fixture() as (dispatch, stream):
            for name, command in (("adopt", self.adopt), ("dispatch", dispatch)):
                with self.subTest(command=name):
                    self.app.save_state("orchestrators", {"lane": self.recipient})
                    before = self.saved_bytes()
                    observed = 0
                    concurrent_bytes = None

                    def inventory():
                        nonlocal observed, concurrent_bytes
                        observed += 1
                        if observed == 3:
                            args = ["--config-dir", str(other_config), "--state-dir", str(self.state), "enroll", "second"]
                            for key, value in competing.items():
                                args.extend(["--" + key, value])
                            with patch.object(mp.App, "current", return_value=self.inventory(competing)):
                                mp.execute(mp.parser().parse_args(args))
                            concurrent_bytes = self.saved_bytes()
                        return copy.deepcopy(self.current)

                    with patch.object(mp.App, "current", side_effect=inventory), self.assertRaises(mp.PreferenceError):
                        command()
                    self.assertEqual(observed, 3)
                    self.assertEqual(self.app.state("orchestrators", {}), {"lane": self.recipient, "second": competing})
                    self.assertEqual(self.saved_bytes(), concurrent_bytes)
                    self.assertEqual({key: value for key, value in concurrent_bytes.items() if key != "state/orchestrators.json"},
                                     {key: value for key, value in before.items() if key != "state/orchestrators.json"})
                    stream.assert_not_called()

    @contextlib.contextmanager
    def login_fixture(self):
        self.processes.update({42: (41, b"claude", 100, 5), 41: (40, b"zsh", 90, 1)})
        # PID 40 is root-owned login, unreadable through the kernel reader.
        metadata = {42: (41, 501, "s004", 100, "/bin/claude"),
                    40: (39, 0, "s004", 80, "/usr/bin/login")}

        def ps(argv, **kwargs):
            pid = int(argv[argv.index("-p") + 1])
            self.assertEqual(argv, ["/bin/ps", "-ww", "-p", str(pid), "-o", "pid=", "-o", "ppid=",
                                    "-o", "uid=", "-o", "tty=", "-o", "lstart=", "-o", "comm="])
            self.assertEqual(kwargs["timeout"], 2)
            if pid not in metadata:
                return subprocess.CompletedProcess(argv, 1, "", "")
            ppid, uid, tty, seconds, command = metadata[pid]
            birth = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(seconds))
            return subprocess.CompletedProcess(argv, 0, f"{pid} {ppid} {uid} {tty} {birth} {command}\n", "")

        with self.native(), patch.object(mp.subprocess, "run", side_effect=ps), \
                patch.object(mp.os, "kill", return_value=None):
            yield metadata

    def test_root_login_boundary_recovers_adopt_and_dispatch(self):
        historical = {}
        for index in range(6):
            session = str(uuid.uuid4())
            self.item["agents"].append({"session_id": session, "kind": "codex", "state": "ended"})
            historical[session] = dict(self.record, pid=199 + index, pidStartSeconds=80 + index,
                                       agentLifecycle="idle" if index < 5 else "running")
        self.item["cwd"] = str(self.worktree)
        observed = 0

        def inventory():
            nonlocal observed
            observed += 1
            current = copy.deepcopy(self.current)
            for row in current["items"][0]["agents"]:
                row["evidence"] = {"owner": "AgentChatSessionRegistry", "reference": row["session_id"],
                                   "observed_at": str(observed)}
            return current

        def process_signal(pid, signal):
            self.assertEqual(signal, 0)
            if pid == 40:
                return None  # Actual root login can respond successfully to signal zero.
            self.assertIn(pid, range(199, 205))
            raise ProcessLookupError

        with self.login_fixture(), self.dispatch_fixture() as (dispatch, stream), \
                patch.object(mp.App, "current", side_effect=inventory), patch.object(mp.os, "kill", side_effect=process_signal):
            self.save_hooks("codex", {"sessions": historical, "activeSessionsBySurface": {}})
            before = self.saved_bytes()
            adopted = self.adopt()
            self.assertEqual(adopted["recipient"], self.recipient)
            after = self.saved_bytes()
            self.assertEqual(set(after) - set(before), {"state/adoptions.json"})
            self.assertEqual({key: after[key] for key in before}, before)
            self.assertEqual(self.adopt(), adopted)
            self.assertEqual(self.saved_bytes(), after)
            result = dispatch()
            launch = self.app.state(f"launches/{result['launch']}", None)
            self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "verified", "identity": self.recipient})
            finished = self.saved_bytes()
            self.assertEqual(set(finished) - set(after), {f"state/launches/{result['launch']}.json"})
            self.assertEqual({key: finished[key] for key in after}, after)
            stream.assert_called_once()

    @contextlib.contextmanager
    def capped_inventory(self):
        historical = {}
        for index in range(8):
            session = str(uuid.uuid4())
            if index < 6:
                self.item["agents"].append({"session_id": session, "kind": "codex", "state": "ended"})
            historical[session] = dict(self.record, pid=199 + index, pidStartSeconds=80 + index,
                                       agentLifecycle="idle" if index < 7 else "running")
        self.item["omitted"]["agents"] = 2
        self.processes.update({42: (41, b"claude", 100, 5), 41: (40, b"zsh", 90, 1),
                               44: (43, b"python3", 103, 9)})
        metadata = {42: {"pid": 42, "parent": 41, "uid": 501, "tty": "ttys004",
                         "birth": time.localtime(100)[:6], "command": "/bin/claude"},
                    40: {"pid": 40, "parent": 39, "uid": 0, "tty": "ttys004",
                         "birth": time.localtime(80)[:6], "command": "/usr/bin/login"}}
        pids = {40, 41, 42, 43, 44}
        with self.native(), patch.object(mp.os, "getpid", return_value=44), \
                patch.object(mp, "native_ps_identity", side_effect=lambda pid: copy.deepcopy(metadata[pid])), \
                patch.object(mp, "native_tty_pids", side_effect=lambda tty: set(pids)), \
                patch.object(mp.os, "kill", side_effect=ProcessLookupError):
            self.save_hooks("codex", {"sessions": historical, "activeSessionsBySurface": {}})
            yield historical, pids, metadata

    def test_capped_inventory_recovers_adoption_and_ordinary_dispatch(self):
        with self.capped_inventory() as (_, pids, _), self.dispatch_fixture() as (dispatch, stream):
            self.processes.update({43: (42, b"node", 102, 7), 55: (41, b"node", 103, 1),
                                   56: (41, b"cmux", 103, 2), 57: (41, b"cmux-cua", 103, 3),
                                   58: (41, b"zsh", 103, 4)})
            pids.update({55, 56, 57, 58})
            before = self.saved_bytes()
            adopted = self.adopt()
            self.assertEqual(adopted["recipient"], self.recipient)
            after = self.saved_bytes()
            self.assertEqual(set(after) - set(before), {"state/adoptions.json"})
            self.assertEqual({key: after[key] for key in before}, before)
            result = dispatch()
            launch_path = f"launches/{result['launch']}"
            self.assertEqual(self.app.state(launch_path, None)["recovery_provenance"]["owner"],
                             {"status": "verified", "identity": self.recipient})
            finished = self.saved_bytes()
            self.assertEqual(set(finished) - set(after), {f"state/{launch_path}.json"})
            self.assertEqual({key: finished[key] for key in after}, after)
            stream.assert_called_once()

    def test_capped_inventory_refuses_competing_or_unknown_terminal_process(self):
        with self.capped_inventory() as (_, pids, metadata), self.dispatch_fixture() as (dispatch, stream):
            original = dict(self.processes)
            original_pids = set(pids)
            for label, change in (
                ("unreadable extra", lambda: pids.add(55)),
                ("live Codex", lambda: (pids.add(55), self.processes.update({55: (41, b"codex", 103, 1)}))),
                ("platform Codex", lambda: (pids.add(55), self.processes.update({55: (41, b"codex-aarch64-a", 103, 1)}))),
                ("live Claude", lambda: (pids.add(55), self.processes.update({55: (41, b"claude", 103, 1)}))),
                ("live OpenCode", lambda: (pids.add(55), self.processes.update({55: (41, b"opencode", 103, 1)}))),
                ("live Muse", lambda: (pids.add(55), self.processes.update({55: (41, b"muse", 103, 1)}))),
                ("missing executable", lambda: (pids.add(55), self.processes.update({55: (41, b"", 103, 1)}))),
                ("owner missing", lambda: pids.remove(42)),
                ("login missing", lambda: pids.remove(40)),
                ("caller birth mismatch", lambda: self.processes.update({44: (43, b"python3", 101, 9)})),
                ("owner birth mismatch", lambda: self.processes.update({42: (41, b"claude", 100, 6)})),
                ("tty birth mismatch", lambda: metadata[42].update(birth=time.localtime(101)[:6])),
            ):
                with self.subTest(case=label):
                    self.processes.clear(); self.processes.update(original)
                    pids.clear(); pids.update(original_pids)
                    metadata[42].update(birth=time.localtime(100)[:6])
                    change()
                    self.assert_refusal()
                    result = dispatch()
                    launch = self.app.state(f"launches/{result['launch']}", None)
                    self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "unavailable"})
                    stream.assert_called()

    def test_capped_inventory_ignores_only_kernel_verified_zombie(self):
        import ctypes
        from types import SimpleNamespace

        native_reader = mp.native_process_reader
        fields = {"pid": 55, "status": 5, "parent": 41, "command": b"codex",
                  "birth_seconds": 103, "birth_microseconds": 1}
        returned_size = None

        def proc_pidinfo(pid, flavor, arg, buffer, size):
            self.assertEqual((pid, flavor), (55, 3))
            if arg == 0:
                return 0  # The default lookup excludes zombies.
            self.assertEqual(arg, 1)
            for key, value in fields.items():
                setattr(buffer._obj, key, value)
            return size if returned_size is None else returned_size

        with patch.object(mp.sys, "platform", "darwin"), \
                patch.object(ctypes, "CDLL", return_value=SimpleNamespace(proc_pidinfo=proc_pidinfo)):
            reader = native_reader()
        with self.capped_inventory() as (_, pids, _), self.dispatch_fixture() as (dispatch, stream):
            pids.add(55)
            self.assert_refusal()  # An unreadable census member still blocks recovery.
            original = dict(fields)
            for changed, returned_size in (({}, 0), ({}, 8), ({"pid": 56}, None), ({"status": 0}, None),
                                           ({"birth_seconds": 0}, None), ({"birth_microseconds": 1000000}, None),
                                           ({"parent": 0}, None), ({"command": b""}, None)):
                with self.subTest(fields=changed, returned_size=returned_size):
                    fields.clear(); fields.update(original); fields.update(changed)
                    self.processes[55] = reader(55)
                    self.assert_refusal()
            returned_size = None
            fields.clear(); fields.update(original)
            zombie = reader(55)
            self.processes[55] = zombie
            self.assertEqual(self.adopt()["recipient"], self.recipient)
            result = dispatch()
            launch = self.app.state(f"launches/{result['launch']}", None)
            self.assertEqual(launch["recovery_provenance"]["owner"],
                             {"status": "verified", "identity": self.recipient})
            stream.assert_called_once()

            # A zombie generation still participates in saved hook checks.
            other = dict(self.record, surfaceId=str(uuid.uuid4()), pid=55, pidStartSeconds=103, pidStartMicroseconds=1)
            self.save_hooks("opencode", {"sessions": {"ses_other": other}})
            self.assert_refusal()
            self.save_hooks("opencode", {"sessions": {}})

            # An actual live harness with the same PID is never excused.
            fields["status"] = 2
            self.processes[55] = reader(55)
            self.assert_refusal()

            # Every identity-bearing process must remain live, including the
            # special login boundary that normally uses independent ps evidence.
            self.processes[55] = zombie
            expected = (42, 100, 5)
            ancestry = mp.native_caller_ancestry(self.processes.get, expected)
            for pid in (40, 41, 42, 43, 44):
                with self.subTest(identity_pid=pid):
                    previous = self.processes.get(pid)
                    self.processes[pid] = zombie
                    with self.assertRaises(mp.PreferenceError):
                        mp.native_terminal_census(self.processes.get, expected, ancestry)
                    self.assert_refusal()
                    self.processes[pid] = previous

    def test_capped_inventory_rechecks_after_zombie_reaped(self):
        with self.capped_inventory() as (_, pids, _), self.dispatch_fixture() as (dispatch, stream):
            zombie = mp.NativeZombieProcess((41, b"node", 103, 1))
            for command in (self.adopt, dispatch):
                for changed in (None, (41, b"codex", 104, 1)):
                    with self.subTest(command=command.__name__, changed=changed):
                        pids.add(55)
                        self.processes[55] = zombie
                        observed = 0

                        def raced_inventory():
                            nonlocal observed
                            observed += 1
                            if observed == 3:
                                self.processes[55] = changed
                            return copy.deepcopy(self.current)

                        before = self.saved_bytes()
                        with patch.object(mp.App, "current", side_effect=raced_inventory), self.assertRaises(mp.PreferenceError):
                            command()
                        self.assertEqual(observed, 3)
                        self.assertEqual(self.saved_bytes(), before)
                        stream.assert_not_called()
            for command in (self.adopt, dispatch):
                with self.subTest(command=command.__name__):
                    pids.add(55)
                    self.processes[55] = zombie
                    observed = 0

                    def inventory():
                        nonlocal observed
                        observed += 1
                        if observed == 3:
                            pids.remove(55)
                            self.processes.pop(55)
                        return copy.deepcopy(self.current)

                    with patch.object(mp.App, "current", side_effect=inventory):
                        result = command()
                    self.assertGreaterEqual(observed, 3)
                    self.assertNotIn(55, pids)
                    if command == self.adopt:
                        self.assertEqual(result["recipient"], self.recipient)
                    else:
                        launch = self.app.state(f"launches/{result['launch']}", None)
                        self.assertEqual(launch["recovery_provenance"]["owner"],
                                         {"status": "verified", "identity": self.recipient})
            stream.assert_called_once()

    def test_capped_inventory_refuses_unverified_saved_bindings(self):
        with self.capped_inventory() as (historical, _, _), self.dispatch_fixture() as (dispatch, stream):
            original = copy.deepcopy(historical)
            hidden = list(historical)[-1]
            record = original[hidden]
            for label, change in (
                ("live hidden birth", lambda: self.processes.update({record["pid"]: (1, b"codex", record["pidStartSeconds"], 5)})),
                ("earlier hidden birth", lambda: self.processes.update({record["pid"]: (1, b"codex", 1, 1)})),
                ("missing hidden birth", lambda: historical[hidden].pop("pidStartSeconds")),
                ("competing workspace", lambda: historical[hidden].update(workspaceId=str(uuid.uuid4()))),
                ("unbound visible", lambda: historical.pop(next(iter(historical)))),
            ):
                with self.subTest(case=label):
                    historical.clear(); historical.update(copy.deepcopy(original))
                    self.processes.pop(record["pid"], None)
                    change()
                    self.save_hooks("codex", {"sessions": historical, "activeSessionsBySurface": {}})
                    self.assert_refusal()
                    result = dispatch()
                    launch = self.app.state(f"launches/{result['launch']}", None)
                    self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "unavailable"})
            self.processes.pop(record["pid"], None)
            self.save_hooks("codex", {"sessions": original, "activeSessionsBySurface": {
                str(uuid.uuid4()): {"sessionId": hidden}}})
            self.assert_refusal()
            self.save_hooks("codex", {"sessions": original})
            self.assertEqual(self.adopt()["recipient"], self.recipient)
            for lifecycle in ("unknown", "needsInput"):
                original[hidden]["agentLifecycle"] = lifecycle
                original[next(iter(original))]["agentLifecycle"] = lifecycle
                self.save_hooks("codex", {"sessions": original})
                self.assertEqual(self.adopt()["recipient"], self.recipient)
                self.processes[record["pid"]] = (1, b"codex", record["pidStartSeconds"], 5)
                self.assert_refusal()
                self.processes.pop(record["pid"])
            self.save_hooks("codex", {"sessions": original, "activeSessionsBySurface": None})
            self.assert_refusal()
            self.save_hooks("codex", {"sessions": original, "activeSessionsBySurface": {}})
            with patch.object(mp.os, "kill", return_value=None):
                self.assert_refusal()  # A missing kernel read alone is no death proof.

    def test_capped_inventory_checks_other_saved_harness_bindings(self):
        with self.capped_inventory():
            unrelated = str(uuid.uuid4())
            record = {"surfaceId": unrelated, "pid": 500, "pidStartSeconds": 99, "pidStartMicroseconds": 1}
            self.save_hooks("opencode", {"sessions": {"ses_other": record}})
            self.assertEqual(self.adopt()["recipient"], self.recipient)
            for store in (
                {"sessions": {"ses_other": dict(record, surfaceId=self.recipient["surface"])}, "activeSessionsBySurface": {}},
                {"sessions": {"ses_other": {}}, "activeSessionsBySurface": {}},
                {"sessions": {"ses_other": record}, "activeSessionsBySurface": None},
                {"sessions": {}, "activeSessionsBySurface": {self.recipient["surface"]: {"sessionId": "ses_other"}}},
                {"sessions": {self.recipient["session"]: record}, "activeSessionsBySurface": {}},
            ):
                self.save_hooks("opencode", store)
                self.assert_refusal()

    def test_capped_terminal_process_with_conflicting_hook_elsewhere_refuses(self):
        with self.capped_inventory() as (_, pids, _):
            pids.add(55)
            self.processes[55] = (41, b"node", 103, 1)
            unrelated = str(uuid.uuid4())
            record = dict(self.record, surfaceId=unrelated, pid=55, pidStartSeconds=103, pidStartMicroseconds=1)
            for harness in ("claude", "codex", "opencode"):
                with self.subTest(harness=harness):
                    original = mp.native_hook_store(harness, optional=True)
                    for competing in (record, dict(record, pidStartSeconds=104), dict(record, pidStartSeconds=None)):
                        changed = copy.deepcopy(original)
                        changed["sessions"][str(uuid.uuid4())] = competing
                        self.save_hooks(harness, changed)
                        self.assert_refusal()
                    changed["sessions"] = {**original["sessions"], str(uuid.uuid4()): dict(record, pidStartSeconds=102)}
                    self.save_hooks(harness, changed)
                    self.assertEqual(self.adopt()["recipient"], self.recipient)
                    self.save_hooks(harness, original)
            self.assertEqual(self.adopt()["recipient"], self.recipient)

    def test_capped_inventory_refuses_malformed_projection(self):
        with self.capped_inventory():
            baseline = copy.deepcopy(self.current)
            for change in (
                lambda item: item["agents"].pop(),
                lambda item: item["agents"][2].update(session_id="unknown"),
                lambda item: item["agents"][2].update(state="working"),
                lambda item: item["agents"][2].update(session_id=item["agents"][3]["session_id"]),
                lambda item: item["omitted"].update(agents=True),
                lambda item: item["omitted"].update(projections=1),
                lambda item: item["agents"][1].update(state="ended"),
            ):
                self.current = copy.deepcopy(baseline)
                change(self.current["items"][0])
                self.assert_refusal()

    def test_capped_sole_visible_claude_requires_exact_native_proof(self):
        with self.capped_inventory() as (historical, _, _), self.dispatch_fixture() as (dispatch, stream):
            # Replace the idle helper with an independently bound ended Codex row.
            hidden = next(key for key in historical if key not in {row["session_id"] for row in self.item["agents"]})
            self.item["agents"][1] = {"session_id": hidden, "kind": "codex", "state": "ended"}
            self.assertEqual(self.adopt()["recipient"], self.recipient)
            result = dispatch()
            launch = self.app.state(f"launches/{result['launch']}", None)
            self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "verified", "identity": self.recipient})
            stream.assert_called_once()
            with patch.object(mp, "native_process_reader", side_effect=mp.PreferenceError("unavailable")):
                self.assert_refusal()

    def test_helper_active_pointer_without_saved_session_refuses_both_paths(self):
        for fixture in (self.native, self.capped_inventory):
            with self.subTest(fixture=fixture.__name__), fixture():
                for harness in ("claude", "codex", "opencode"):
                    original = mp.native_hook_store(harness, optional=True)
                    changed = copy.deepcopy(original)
                    changed.setdefault("activeSessionsBySurface", {})[str(uuid.uuid4())] = {
                        "sessionId": self.helper["session_id"]}
                    self.save_hooks(harness, changed)
                    self.assert_refusal()
                    for malformed in (None, [], {str(uuid.uuid4()): {}}, {str(uuid.uuid4()): None}):
                        self.save_hooks(harness, {**original, "activeSessionsBySurface": malformed})
                        self.assert_refusal()
                    self.save_hooks(harness, original)

    def test_capped_ordinary_processes_may_change_during_final_recheck(self):
        with self.capped_inventory() as (_, pids, _), self.dispatch_fixture() as (dispatch, stream):
            pids.add(55)
            self.processes[55] = (41, b"node", 103, 1)
            observed = 0

            def inventory():
                nonlocal observed
                observed += 1
                if observed in (3, 6):
                    pids.discard(55)
                    pids.add(56)
                    self.processes[56] = (41, b"cmux-cua", 104, 1)
                return copy.deepcopy(self.current)

            with patch.object(mp.App, "current", side_effect=inventory):
                self.assertEqual(self.adopt()["recipient"], self.recipient)
                pids.remove(56)
                pids.add(55)
                result = dispatch()
                launch = self.app.state(f"launches/{result['launch']}", None)
                self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "verified", "identity": self.recipient})
                stream.assert_called_once()

    def test_capped_inventory_does_not_match_omitted_count_to_saved_identities(self):
        with self.capped_inventory() as (historical, _, _):
            # There need not be one saved hook per omitted row. Process and hook
            # generation evidence is independent of the hidden projection history.
            self.item["omitted"]["agents"] = 3
            self.assertEqual(self.adopt()["recipient"], self.recipient)
            # A hidden saved generation independently proven reused also suffices.
            record = list(historical.values())[-1]
            self.processes[record["pid"]] = (1, b"other", 300, 1)
            self.assertEqual(self.adopt()["recipient"], self.recipient)

    def test_capped_inventory_rechecks_census_and_hook_birth_at_final_write(self):
        with self.capped_inventory() as (historical, pids, _), self.dispatch_fixture() as (dispatch, stream):
            hidden = list(historical.values())[-1]
            original_processes = dict(self.processes)
            original_pids = set(pids)
            for command in (self.adopt, dispatch):
                for change in (
                    lambda: pids.add(55),
                    lambda: (pids.add(55), self.processes.update({55: (41, b"codex", 103, 1)})),
                    lambda: self.processes.update({44: (43, b"python3", 104, 9)}),
                    lambda: self.processes.update({hidden["pid"]: (1, b"codex", hidden["pidStartSeconds"], 5)}),
                ):
                    self.processes.clear(); self.processes.update(original_processes)
                    pids.clear(); pids.update(original_pids)
                    observed = 0

                    def inventory():
                        nonlocal observed
                        observed += 1
                        if observed == 3:
                            change()
                        return copy.deepcopy(self.current)

                    before = self.saved_bytes()
                    with patch.object(mp.App, "current", side_effect=inventory), self.assertRaises(mp.PreferenceError):
                        command()
                    self.assertEqual(observed, 3)
                    self.assertEqual(self.saved_bytes(), before)
                    stream.assert_not_called()

    def test_terminal_census_requires_complete_agreeing_kernel_and_ps_observations(self):
        import ctypes
        from types import SimpleNamespace

        kernel = [40, 42]
        byte_count = 8

        def proc_listpids(kind, device, rows, capacity):
            self.assertEqual((kind, device), (3, 123))
            self.assertGreater(capacity, 8)
            for index, pid in enumerate(kernel):
                rows[index] = pid
            return byte_count

        with patch.object(mp.sys, "platform", "darwin"), \
                patch.object(mp.os, "stat", return_value=SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=123)), \
                patch.object(ctypes, "CDLL", return_value=SimpleNamespace(proc_listpids=proc_listpids)), \
                patch.object(mp.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "40\n42\n", "")
            self.assertEqual(mp.native_tty_pids("ttys004"), {40, 42})
            self.assertEqual(run.call_args.args[0], ["/bin/ps", "-t", "/dev/ttys004", "-o", "pid="])
            self.assertTrue(run.call_args.kwargs["start_new_session"])
            birth = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(100))
            run.side_effect = [subprocess.CompletedProcess([], 0, f"42 41 501 ttys004 {birth} /bin/claude\n", ""),
                               subprocess.CompletedProcess([], 0, "40\n42\n", "")]
            self.assertEqual(mp.native_tty_pids(mp.native_ps_identity(42)["tty"]), {40, 42})
            run.side_effect = None
            for byte_count in (0, 7, 4096 * 4, -1):
                with self.subTest(byte_count=byte_count), self.assertRaises(mp.PreferenceError):
                    mp.native_tty_pids("s004")
            byte_count = 8
            for kernel in ([40, 40], [40, 0], [40, 43]):
                with self.subTest(kernel=kernel), self.assertRaises(mp.PreferenceError):
                    mp.native_tty_pids("s004")
            kernel = [40, 42]
            for result in (subprocess.CompletedProcess([], 0, "40\n42\n", "warning"),
                           subprocess.CompletedProcess([], 1, "40\n42\n", ""),
                           subprocess.CompletedProcess([], 0, "40\n42\n42\n", ""),
                           subprocess.CompletedProcess([], 0, "40\n?\n", ""),
                           subprocess.CompletedProcess([], 0, "40\n", "")):
                run.return_value = result
                with self.assertRaises(mp.PreferenceError):
                    mp.native_tty_pids("s004")

    def test_root_login_boundary_refuses_unproven_or_competing_ancestry(self):
        with self.login_fixture() as metadata, self.dispatch_fixture() as (dispatch, stream):
            original = dict(metadata)
            original_processes = dict(self.processes)
            for label, change in (
                ("missing login", lambda: metadata.pop(40)),
                ("wrong command", lambda: metadata.update({40: (39, 0, "s004", 80, "/usr/bin/other")})),
                ("wrong uid", lambda: metadata.update({40: (39, 501, "s004", 80, "/usr/bin/login")})),
                ("wrong tty", lambda: metadata.update({40: (39, 0, "s005", 80, "/usr/bin/login")})),
                ("no tty", lambda: metadata.update({40: (39, 0, "??", 80, "/usr/bin/login"),
                                                    42: (41, 501, "??", 100, "/bin/claude")})),
                ("missing Claude tty evidence", lambda: metadata.pop(42)),
                ("Claude birth mismatch", lambda: metadata.update({42: (41, 501, "s004", 101, "/bin/claude")})),
                ("login younger than shell", lambda: metadata.update({40: (39, 0, "s004", 91, "/usr/bin/login")})),
                ("unreadable before Claude", lambda: self.processes.pop(42)),
                ("nested agent", lambda: self.processes.update({41: (40, b"codex", 90, 1)})),
            ):
                with self.subTest(case=label):
                    metadata.clear(); metadata.update(original)
                    self.processes.clear(); self.processes.update(original_processes)
                    change()
                    self.assert_refusal()
                    result = dispatch()
                    launch = self.app.state(f"launches/{result['launch']}", None)
                    self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "unavailable"})
                    stream.assert_called()

    def test_root_login_boundary_birth_and_identity_change_hold_at_final_read(self):
        with self.login_fixture() as metadata, self.dispatch_fixture() as (dispatch, stream):
            original = metadata[40]
            for name, command in (("adopt", self.adopt), ("dispatch", dispatch)):
                for changed in ((39, 0, "s004", 81, "/usr/bin/login"), (38, 0, "s004", 80, "/usr/bin/login")):
                    with self.subTest(command=name, changed=changed):
                        metadata[40] = original
                        observed = 0

                        def inventory():
                            nonlocal observed
                            observed += 1
                            if observed == 3:
                                metadata[40] = changed
                            return copy.deepcopy(self.current)

                        before = self.saved_bytes()
                        with patch.object(mp.App, "current", side_effect=inventory), self.assertRaises(mp.PreferenceError):
                            command()
                        self.assertEqual(observed, 3)
                        self.assertEqual(self.saved_bytes(), before)
                        stream.assert_not_called()

    def test_supported_adopt_recovers_exact_owner_and_is_idempotent(self):
        with self.native():
            before = self.saved_bytes()
            original_inventory = copy.deepcopy(self.current)
            result = self.adopt()
            self.assertEqual(result["recipient"], self.recipient)
            self.assertEqual(result["selection"], self.token)
            after = self.saved_bytes()
            self.assertEqual(set(after) - set(before), {"state/adoptions.json"})
            self.assertEqual({key: after[key] for key in before}, before)
            self.assertEqual(self.adopt(), result)
            self.assertEqual(self.saved_bytes(), after)
            self.assertEqual(self.current, original_inventory)


    def test_adopt_preserves_ended_sibling_with_stale_saved_hook(self):
        historical_id = str(uuid.uuid4())
        historical = dict(self.record, pid=199, pidStartSeconds=80,
                          pidStartMicroseconds=1, agentLifecycle="idle")
        self.item["agents"].append({"session_id": historical_id, "kind": "codex", "state": "ended"})
        with self.native(), patch.object(mp.os, "kill", side_effect=ProcessLookupError):
            self.save_hooks("codex", {"sessions": {historical_id: historical}})
            before = self.saved_bytes()
            self.processes[199] = (1, b"codex", 80, 1)
            self.assert_refusal()
            del self.processes[199]
            original_row = self.item["agents"].pop()
            self.assert_refusal()
            self.item["agents"].append(original_row)
            result = self.adopt()
            self.assertEqual(result["recipient"], self.recipient)
            after = self.saved_bytes()
            self.assertEqual({key: after[key] for key in before}, before)
            self.assertEqual(self.adopt(), result)

    def test_projection_observation_clock_can_advance_without_identity_change(self):
        observed = 0

        def inventory(app=None):
            nonlocal observed
            observed += 1
            current = copy.deepcopy(self.current)
            for agent in current["items"][0]["agents"]:
                agent["evidence"] = {"owner": "AgentChatSessionRegistry",
                                     "reference": agent["session_id"] + "@14",
                                     "observed_at": f"2026-01-01T00:00:{observed:02d}Z"}
            return current

        with self.native(), patch.object(mp.App, "current", side_effect=inventory):
            result = self.adopt()
            self.assertEqual(result["recipient"], self.recipient)
            self.assertGreater(observed, 1)

    def test_projection_reference_change_still_refuses(self):
        observed = 0

        def inventory(app=None):
            nonlocal observed
            observed += 1
            current = copy.deepcopy(self.current)
            current["items"][0]["agents"][0]["evidence"] = {
                "owner": "AgentChatSessionRegistry", "reference": f"changed-{observed}",
                "observed_at": f"2026-01-01T00:00:{observed:02d}Z"}
            return current

        with self.native(), patch.object(mp.App, "current", side_effect=inventory):
            self.assert_refusal()

    def assert_refusal(self, name="lane", token=None):
        before = self.saved_bytes()
        with self.assertRaises(mp.PreferenceError):
            self.adopt(name, token)
        self.assertEqual(self.saved_bytes(), before)

    def test_refuses_inventory_competition_and_incomplete_projection(self):
        baseline = copy.deepcopy(self.current)
        for label, change in (
            ("truncated", lambda current, item: current.update(truncated=True)),
            ("owner availability", lambda current, item: current.pop("owner_availability")),
            ("stale", lambda current, item: item["freshness"].update(state="stale")),
            ("remote", lambda current, item: item["placement"].update(kind="remote")),
            ("omitted", lambda current, item: item["omitted"].update(agents=1)),
            ("unknown omissions", lambda current, item: item.pop("omitted")),
            ("duplicate projection", lambda current, item: item["projections"].append(copy.deepcopy(item["projections"][0]))),
            ("duplicate owner row", lambda current, item: item["agents"].append(copy.deepcopy(item["agents"][0]))),
            ("duplicate other surface", lambda current, item: current["items"].append({**copy.deepcopy(item),
                "projections": [{"workspace_id": self.recipient["workspace"], "panel_id": str(uuid.uuid4())}]})),
            ("stale same surface", lambda current, item: current["items"].append({**copy.deepcopy(item),
                "freshness": {"state": "stale"}})),
            ("competing Claude", lambda current, item: item["agents"].append({"session_id": str(uuid.uuid4()),
                "kind": "claude", "state": "working"})),
            ("working Codex", lambda current, item: item["agents"][1].update(state="working")),
            ("anonymous helper", lambda current, item: item["agents"][1].update(session_id="fallback-1234")),
            ("non-Claude owner", lambda current, item: item["agents"][0].update(kind="codex")),
        ):
            with self.subTest(label=label), self.native():
                self.current = copy.deepcopy(baseline)
                change(self.current, self.current["items"][0])
                self.assert_refusal()

    def test_refuses_wrong_selection_owner_and_native_environment(self):
        with self.native():
            self.assert_refusal(token="obsolete-selection")
            self.assert_refusal(name="unknown-owner")
            for key, wrong in (("CLAUDE_CODE_SESSION_ID", str(uuid.uuid4())),
                               ("CMUX_SURFACE_ID", str(uuid.uuid4())),
                               ("CMUX_WORKSPACE_ID", str(uuid.uuid4())),
                               ("CMUX_AGENT_LAUNCH_KIND", "codex"),
                               ("CODEX_THREAD_ID", str(uuid.uuid4()))):
                with self.subTest(key=key), patch.dict(os.environ, {key: wrong}):
                    self.assert_refusal()
            self.app.save_state("orchestrators", {"lane": dict(self.recipient, session=str(uuid.uuid4()))})
            self.assert_refusal()
            self.app.save_state("orchestrators", {"lane": self.recipient, "duplicate": self.recipient})
            self.assert_refusal()

    def test_refuses_missing_conflicting_and_malformed_hook_records(self):
        hook_file = self.hooks / "claude-hook-sessions.json"
        with self.native():
            hook_file.unlink()
            self.assert_refusal()
            cases = (
                ("missing session", {**self.store, "sessions": {}}),
                ("missing active map", {"sessions": self.store["sessions"]}),
                ("wrong active session", {**self.store, "activeSessionsBySurface": {
                    self.recipient["surface"]: {"sessionId": str(uuid.uuid4())}}}),
                ("duplicate active surface", {**self.store, "activeSessionsBySurface": {
                    **self.store["activeSessionsBySurface"], self.recipient["surface"]: {"sessionId": self.recipient["session"]}}}),
                ("duplicate active session", {**self.store, "activeSessionsBySurface": {
                    **self.store["activeSessionsBySurface"], str(uuid.uuid4()): {"sessionId": self.recipient["session"]}}}),
                ("case duplicate session", {**self.store, "sessions": {
                    **self.store["sessions"], self.recipient["session"]: self.record}}),
                ("duplicate process", {**self.store, "sessions": {
                    **self.store["sessions"], str(uuid.uuid4()): dict(self.record, surfaceId=str(uuid.uuid4()))}}),
                ("competing active hook", {**self.store, "sessions": {
                    **self.store["sessions"], str(uuid.uuid4()): dict(self.record, pid=999)}}),
            )
            for label, data in cases:
                with self.subTest(label=label):
                    self.save_hooks("claude", data)
                    self.assert_refusal()
            for key, value in (("surfaceId", str(uuid.uuid4())), ("workspaceId", str(uuid.uuid4())),
                               ("startedAt", None), ("pid", None), ("pidStartSeconds", 99),
                               ("pidStartMicroseconds", 6), ("agentLifecycle", "ended"),
                               ("cwd", str(self.root)), ("cwd", ""), ("cwd", "relative")):
                with self.subTest(record_field=key, value=value):
                    self.save_hooks("claude", {**self.store, "sessions": {
                        self.recipient["session"]: dict(self.record, **{key: value})}})
                    self.assert_refusal()
            self.save_hooks("claude", self.store)
            path = self.save_hooks("codex", {"sessions": {self.helper["session_id"]: dict(self.record, pid=199)}})
            self.assert_refusal()
            path.unlink()
            self.save_hooks("codex", {"sessions": {str(uuid.uuid4()): dict(self.record, pid=199)}})
            self.assert_refusal()
            path.unlink()
            hook_file.write_text('{"sessions": {}, "sessions": {}}')
            self.assert_refusal()
            self.save_hooks("claude", self.store).chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP)
            self.assert_refusal()

    def test_refuses_process_ancestry_birth_worktree_and_native_routing_failures(self):
        with self.native():
            for label, processes in (
                ("missing", {43: self.processes[43]}),
                ("reused pid", {43: self.processes[43], 42: (1, b"claude", 100, 6)}),
                ("wrong command", {43: self.processes[43], 42: (1, b"codex", 100, 5)}),
                ("nearest is Codex", {43: (42, b"codex", 102, 7), 42: self.processes[42]}),
                ("nearest is another Claude", {43: (42, b"claude", 102, 7), 42: self.processes[42]}),
                ("competing Claude above owner", {43: self.processes[43], 42: (41, b"claude", 100, 5),
                                                  41: (1, b"claude", 99, 4)}),
                ("broken chain", {43: (43, b"bash", 102, 7), 42: self.processes[42]}),
            ):
                with self.subTest(label=label), patch.object(mp, "native_process_reader", return_value=processes.get):
                    self.assert_refusal()
            with patch.object(mp, "native_process_reader", side_effect=mp.PreferenceError("native unavailable")):
                self.assert_refusal()
            with patch.object(mp, "native_process_worktree", side_effect=OSError("unavailable")):
                self.assert_refusal()
            with patch.object(mp, "native_process_worktree", return_value=self.root):
                self.assert_refusal()
            with patch.object(mp.Path, "cwd", return_value=self.root):
                self.assert_refusal()
            with patch.dict(self.identification["caller"], {"working_directory": str(self.root)}):
                self.assert_refusal()
            with patch.dict(self.route, {"surface_id": str(uuid.uuid4())}):
                self.assert_refusal()
            with patch.dict(self.route, {"pid_resolution": "environment"}):
                self.assert_refusal()

    def test_rechecks_hook_process_projection_selection_and_registration_before_adoption(self):
        with self.native():
            original = copy.deepcopy(self.current)
            changed = copy.deepcopy(original)
            changed["items"][0]["agents"][1]["session_id"] = str(uuid.uuid4())
            with patch.object(mp.App, "current", side_effect=[original, changed]):
                self.assert_refusal()
            with patch.object(mp.App, "current", side_effect=[original, original, changed]):
                self.assert_refusal()
            # The first proof reads ancestry twice. Change only the final proof's process.
            changed_processes = {**self.processes, 42: (1, b"claude", 100, 6)}
            with patch.object(mp, "native_process_reader", side_effect=[self.processes.get, changed_processes.get]):
                self.assert_refusal()
            original_store = copy.deepcopy(self.store)
            calls = 0
            def changed_hook(argv, stdin=None):
                nonlocal calls
                packet = self.cmux(argv, stdin)
                if "agent.resolve_delivery_target" in argv:
                    calls += 1
                    if calls == 2:
                        # A literal hook change during the final route request must be noticed.
                        self.save_hooks("claude", {**original_store, "sessions": {
                            self.recipient["session"].upper(): dict(self.record, startedAt=102)}})
                return packet
            with patch.object(mp, "run_json", side_effect=changed_hook), self.assertRaises(mp.PreferenceError):
                self.adopt()
            self.assertFalse((self.state / "adoptions.json").exists())
            self.assertEqual(self.app.state("orchestrators", {}), {"lane": self.recipient})
            self.save_hooks("claude", original_store)
            recheck = mp.recheck_native_claude_caller
            def changed_selection(*args, **kwargs):
                recheck(*args, **kwargs)
                config = self.app.config(); config["active"] = "Claude-only"
                mp.write(self.app.config_path, config)
            with patch.object(mp, "recheck_native_claude_caller", side_effect=changed_selection), self.assertRaises(mp.PreferenceError):
                self.adopt()
            self.assertFalse((self.state / "adoptions.json").exists())
            config = self.app.config(); config["active"] = "Claude-Codex"
            mp.write(self.app.config_path, config)
            def changed_registration(*args, **kwargs):
                recheck(*args, **kwargs)
                self.app.save_state("orchestrators", {"lane": dict(self.recipient, session=str(uuid.uuid4()))})
            with patch.object(mp, "recheck_native_claude_caller", side_effect=changed_registration), self.assertRaises(mp.PreferenceError):
                self.adopt()
            self.assertFalse((self.state / "adoptions.json").exists())

    def test_non_claude_and_enrollment_paths_retain_sole_owner_guard(self):
        with self.native(), patch.object(mp, "native_hook_store") as native_store:
            with self.assertRaisesRegex(mp.PreferenceError, "one unambiguous active native owner"):
                self.call("enroll-self", "lane", "--replace")
            self.app.save_state("orchestrators", {"lane": dict(self.recipient, harness="codex")})
            self.assert_refusal()
            native_store.assert_not_called()

    def test_ordinary_saved_codex_dispatch_captures_verified_claude_owner(self):
        task = self.root / "task.md"; task.write_text("Do the fixture task.")
        child = self.root / "child"; child.mkdir()
        with self.native(), patch.object(mp.shutil, "which", return_value="codex"), \
                patch.object(mp, "stream_codex", return_value=subprocess.CompletedProcess([], 0)) as stream, \
                patch.object(mp, "process_birth_identity", return_value="fixture dispatch birth"):
            result = self.call("dispatch", "--role", "implementer", "--cwd", str(child), "--task-file", str(task))
            launch = self.app.state(f"launches/{result['launch']}", None)
            self.assertEqual(launch["choice"]["harness"], "codex")
            self.assertEqual(launch["choice"]["selection"], self.token)
            self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "verified", "identity": self.recipient})
            self.assertEqual(launch["cwd"], str(child.resolve()))
            stream.assert_called_once()
            self.assertEqual(self.app.state("orchestrators", {}), {"lane": self.recipient})

    def test_single_owner_claude_and_absent_hints(self):
        with self.native(), patch.object(mp.App, "current", return_value=self.inventory()), \
                patch.object(mp, "native_hook_store") as native_store:
            first = self.adopt()
            self.assertEqual(first["recipient"], self.recipient)
            native_store.assert_not_called()
        with self.native(), patch.dict(os.environ, {}, clear=True):
            # The hook and actual ancestor select the recipient without session hints.
            self.assertEqual(self.adopt(), first)

    def test_dispatch_without_native_proof_keeps_optional_owner_capture_and_other_roles_unchanged(self):
        task = self.root / "task.md"; task.write_text("Do the fixture task.")
        with self.native(), patch.object(mp.shutil, "which", return_value="codex"), \
                patch.object(mp, "stream_codex", return_value=subprocess.CompletedProcess([], 0)), \
                patch.object(mp, "process_birth_identity", return_value="fixture dispatch birth"), \
                patch.object(mp, "native_process_reader", side_effect=mp.PreferenceError("fixture unavailable")):
            result = self.call("dispatch", "--role", "implementer", "--cwd", str(self.worktree), "--task-file", str(task))
            launch = self.app.state(f"launches/{result['launch']}", None)
            self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "unavailable"})
        # Non-ordinary choices still use the original optional capture path.
        with self.native(), patch.object(mp.shutil, "which", return_value="codex"), \
                patch.object(mp, "stream_codex", return_value=subprocess.CompletedProcess([], 0)), \
                patch.object(mp, "process_birth_identity", return_value="fixture dispatch birth"), \
                patch.object(mp, "native_hook_store") as native_store:
            result = self.call("dispatch", "--role", "implementer", "--cwd", str(self.worktree), "--task-file", str(task),
                               "--effort-override", "high", "--operator-authorization", "Fixture override")
            launch = self.app.state(f"launches/{result['launch']}", None)
            self.assertEqual(launch["recovery_provenance"]["owner"], {"status": "unavailable"})
            native_store.assert_not_called()

    def test_dispatch_final_recheck_refuses_changed_owner_proof_before_launch(self):
        task = self.root / "task.md"; task.write_text("Do the fixture task.")
        changed = copy.deepcopy(self.current)
        changed["items"][0]["agents"][1]["session_id"] = str(uuid.uuid4())
        with self.native(), patch.object(mp.shutil, "which", return_value="codex"), \
                patch.object(mp, "stream_codex") as stream, \
                patch.object(mp, "process_birth_identity", return_value="fixture dispatch birth"), \
                patch.object(mp.App, "current", side_effect=[self.current, changed]):
            before = self.saved_bytes()
            with self.assertRaises(mp.PreferenceError):
                self.call("dispatch", "--role", "implementer", "--cwd", str(self.worktree), "--task-file", str(task))
            self.assertEqual(before, self.saved_bytes())
            stream.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "macOS kernel process evidence")
    def test_kernel_reader_and_cwd_on_disposable_local_process(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                                 cwd=self.worktree, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "ready")
            reader = mp.native_process_reader()
            process = reader(child.pid)
            self.assertIsNotNone(process)
            self.assertEqual(process[0], os.getpid())
            self.assertGreater(process[2], 0)
            self.assertIn(process[3], range(1_000_000))
            self.assertEqual(mp.native_process_worktree(child.pid), self.worktree)
            self.assertEqual(reader(child.pid), process)
        finally:
            child.terminate()
            child.wait(timeout=5)
            child.stdout.close()
        self.assertIsNone(reader(child.pid))

    @unittest.skipUnless(sys.platform == "darwin", "macOS controlling terminal process evidence")
    def test_native_tty_census_on_disposable_terminal(self):
        import pty

        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        device = os.ttyname(slave)
        self.assertTrue(device.startswith("/dev/ttys"))
        child = subprocess.Popen([sys.executable, "-c", "import fcntl, termios, time; "
                                  "fcntl.ioctl(0, termios.TIOCSCTTY, 0); print('ready', flush=True); time.sleep(30)"],
                                 stdin=slave, stdout=subprocess.PIPE, text=True, start_new_session=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "ready")
            tty = mp.native_ps_identity(child.pid)["tty"]
            self.assertEqual(mp.native_tty_pids(tty), {child.pid})
            for stdout in ("", f"{child.pid}\n{child.pid}\n", f"{child.pid}\n999999\n", "unknown\n"):
                with self.subTest(stdout=stdout), patch.object(mp.subprocess, "run", return_value=
                        subprocess.CompletedProcess([], 0, stdout, "")), self.assertRaises(mp.PreferenceError):
                    mp.native_tty_pids(tty)
        finally:
            child.terminate()
            child.wait(timeout=5)
            child.stdout.close()

    @unittest.skipUnless(sys.platform == "darwin", "macOS controlling terminal process evidence")
    def test_native_terminal_census_with_unreaped_child(self):
        import pty

        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        script = """
import fcntl, os, sys, termios
fcntl.ioctl(int(sys.argv[1]), termios.TIOCSCTTY, 0)
pid = os.fork()
if pid == 0:
    os._exit(0)
if hasattr(os, 'waitid'):
    os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
print(pid, flush=True)
sys.stdin.readline()
os.waitpid(pid, 0)
print('reaped', flush=True)
sys.stdin.readline()
"""
        child = subprocess.Popen([sys.executable, "-c", script, str(slave)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 pass_fds=(slave,), start_new_session=True)
        try:
            zombie = int(child.stdout.readline())
            # Synchronize the fixture on actual exit without reaping the child.
            if not hasattr(os, "waitid"):
                deadline = time.monotonic() + 5
                while True:
                    status = subprocess.check_output(["/bin/ps", "-p", str(zombie), "-o", "stat="], text=True)
                    if status.strip().startswith("Z"):
                        break
                    self.assertLess(time.monotonic(), deadline, "Disposable child did not exit")
                    time.sleep(0.01)
            reader = mp.native_process_reader()
            zombie_process = reader(zombie)
            self.assertIsInstance(zombie_process, mp.NativeZombieProcess)
            self.assertTrue(mp.valid_native_process(zombie_process.process))
            self.assertEqual(zombie_process.process[0], child.pid)
            owner = reader(child.pid)
            self.assertTrue(mp.valid_native_process(owner))
            expected = (child.pid, *owner[2:])
            ancestry = {"chain": [(child.pid, *owner)], "login_boundary": None}
            tty = mp.native_ps_identity(child.pid)["tty"]
            self.assertEqual(mp.native_tty_pids(tty), {child.pid, zombie})
            census, generations = mp.native_terminal_census(reader, expected, ancestry)
            self.assertEqual(generations, {child.pid: expected[1:], zombie: zombie_process.process[2:]})

            child.stdin.write("reap\n")
            child.stdin.flush()
            self.assertEqual(child.stdout.readline().strip(), "reaped")
            self.assertIsNone(reader(zombie))
            self.assertEqual(mp.native_tty_pids(tty), {child.pid})
            confirmed, generations = mp.native_terminal_census(reader, expected, ancestry)
            self.assertEqual(confirmed, census)
            self.assertEqual(generations, {child.pid: expected[1:]})
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
            child.stdout.close()


if __name__ == "__main__":
    unittest.main()
