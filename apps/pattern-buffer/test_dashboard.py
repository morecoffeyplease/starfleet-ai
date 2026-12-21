"""Focused isolated-fixture checks for the local Pattern Buffer dashboard."""
import json
import http.cookiejar
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import unittest
from unittest import mock

import pattern_buffer as ci
import pattern_buffer_dashboard as dashboard

SCRIPT = Path(__file__).with_name("pattern_buffer.py")
sessions = ci.auxiliary("sessions")

CONTEXT = ("# shared\nShared café controls.\n"
           "# implementer\nWork on the assigned fixture.\n"
           "# orchestrator\nKeep the fixture isolated.\n")
CHECKPOINT = ("# Working checkpoint\n\n"
              "## Current state\nFixture is initialized.\n\n"
              "## Next action\nInspect the dashboard result.\n\n"
              "## Decisions and uncertainty\nNo production state is involved.\n\n"
              "## Active work\nFocused dashboard regression fixture.\n\n"
              "## Evidence\nNo delivery claim is made.\n\n"
              "## Holds and guidance\nKeep all saves explicit.\n")


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pb-dashboard-fixture-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.state_home = self.base / "state"
        self.state_home.mkdir()
        environment = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state_home),
                                                    "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": "",
                                                    "CMUX_AGENT_LAUNCH_KIND": "codex"})
        environment.start()
        self.addCleanup(environment.stop)
        self.root = self.base / "repo"
        self._init_repo(self.root)
        self.gitdir = Path(self.git("rev-parse", "--absolute-git-dir").stdout.strip())
        self.cli("init", "--default-role", "orchestrator")
        self.cli("enrollment-initialize", "--harness", "codex", "--session", "pilot")
        self.owner, self.binding = dashboard._select_owner(ci, self.root, self.gitdir, "codex", "pilot")

    def _init_repo(self, root):
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, capture_output=True, text=True)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=Dashboard Fixture",
                        "-c", "user.email=dashboard@example.invalid", "commit", "--allow-empty",
                        "-qm", "fixture"], check=True, capture_output=True, text=True)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                              capture_output=True, text=True)

    def cli(self, *args, root=None, owner_session="pilot", ok=True):
        env = {**os.environ, "CODEX_THREAD_ID": owner_session, "CLAUDE_SESSION_ID": ""}
        result = subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(root or self.root), *args],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stdout + result.stderr)
        return result

    def http_json(self, opener, origin, path, method="GET", body=None):
        headers = {}
        data = None
        if method == "POST":
            headers["Origin"] = origin
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(origin + path, data=data, headers=headers, method=method)
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read())
            finally:
                error.close()

    def start_dashboard(self, config_path=None):
        command = [sys.executable, str(SCRIPT), "--cwd", str(self.root), "dashboard", "--port", "0"]
        if config_path is not None:
            command.extend(("--config", str(config_path)))
        process = subprocess.Popen(
            command,
            env={**os.environ, "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": ""},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop_server():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdout.close()

        self.addCleanup(stop_server)
        line = process.stdout.readline()
        self.assertIn("Pattern Buffer dashboard: http://127.0.0.1:", line)
        parts = urllib.parse.urlsplit(line.split(": ", 1)[1].strip())
        origin = f"{parts.scheme}://{parts.netloc}"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, authenticated = self.http_json(opener, origin, "/api/auth", "POST", {"key": parts.fragment})
        self.assertEqual((status, authenticated), (200, {"authenticated": True}))
        return process, origin, opener

    def crash_dashboard_save(self, kind, target, *, revision, text, enrollment_id=""):
        child = r'''import os
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
import pattern_buffer as ci
app, root, gitdir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
kind, target, enrollment_id, revision, text = sys.argv[4:9]
sessions = ci.auxiliary("sessions")
original = sessions._atomic_write
def interrupt_after_write(path, data):
    result = original(path, data)
    if Path(path) == Path(target):
        os._exit(73)
    return result
sessions._atomic_write = interrupt_after_write
if kind == "context":
    validator = ci.context_validator(root, "codex", "pilot")
    sessions.publish_dashboard_context(root, gitdir, "codex", "pilot", enrollment_id,
                                       revision, text, validator)
else:
    ci.checkpoints().dashboard_publish(ci, root, gitdir, "codex", "pilot", revision, text)
raise SystemExit("interruption target was not reached")'''
        return subprocess.run(
            [sys.executable, "-c", child, str(SCRIPT.parent), str(self.root), str(self.gitdir),
             kind, str(target), enrollment_id, revision, text],
            env={**os.environ, "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": ""},
            capture_output=True, text=True, timeout=10)

    def test_dashboard_context_exception_rolls_back_source_marker_and_registry(self):
        snapshot = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        source = Path(snapshot["owner"]["source"])
        meta = sessions._meta_path(self.gitdir)
        marker = sessions._marker_path(meta, "codex", "pilot")
        registry = meta / "registry.json"
        before = {path: path.read_bytes() for path in (source, marker, registry)}
        journal = sessions._dashboard_context_publication(
            meta, self.root, self.gitdir, snapshot["owner"]["enrollment_id"], "codex", "pilot").journal
        original = sessions._atomic_write
        failed = False

        def fail_registry(path, data):
            nonlocal failed
            if Path(path) == registry and not failed:
                failed = True
                raise OSError("synthetic final metadata failure")
            return original(path, data)

        changed = snapshot["text"] + "\nDashboard exception rollback marker.\n"
        with mock.patch.object(sessions, "_atomic_write", side_effect=fail_registry):
            with self.assertRaisesRegex(OSError, "synthetic final metadata failure"):
                sessions.publish_dashboard_context(
                    self.root, self.gitdir, "codex", "pilot", snapshot["owner"]["enrollment_id"],
                    snapshot["revision"], changed, ci.context_validator(self.root, "codex", "pilot"))
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse(journal.exists())

    def test_dashboard_context_process_interruption_recovers_and_retries(self):
        snapshot = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        source = Path(snapshot["owner"]["source"])
        meta = sessions._meta_path(self.gitdir)
        marker = sessions._marker_path(meta, "codex", "pilot")
        registry = meta / "registry.json"
        before = {path: path.read_bytes() for path in (source, marker, registry)}
        transaction = sessions._dashboard_context_publication(
            meta, self.root, self.gitdir, snapshot["owner"]["enrollment_id"], "codex", "pilot")
        changed = snapshot["text"] + "\nDashboard process interruption marker.\n"
        interrupted = self.crash_dashboard_save("context", source, revision=snapshot["revision"],
                                                text=changed, enrollment_id=snapshot["owner"]["enrollment_id"])
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        self.assertTrue(transaction.journal.exists())
        self.assertEqual(source.read_text(encoding="utf-8"), changed)

        recovered = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse(transaction.journal.exists())
        saved = sessions.publish_dashboard_context(
            self.root, self.gitdir, "codex", "pilot", recovered["owner"]["enrollment_id"],
            recovered["revision"], changed, ci.context_validator(self.root, "codex", "pilot"))
        self.assertEqual(Path(saved.path).read_text(encoding="utf-8"), changed)

    def test_dashboard_context_recovery_refuses_an_unrelated_newer_source(self):
        snapshot = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        source = Path(snapshot["owner"]["source"])
        meta = sessions._meta_path(self.gitdir)
        marker = sessions._marker_path(meta, "codex", "pilot")
        registry = meta / "registry.json"
        before_marker, before_registry = marker.read_bytes(), registry.read_bytes()
        transaction = sessions._dashboard_context_publication(
            meta, self.root, self.gitdir, snapshot["owner"]["enrollment_id"], "codex", "pilot")
        published = snapshot["text"] + "\nInterrupted dashboard source.\n"
        interrupted = self.crash_dashboard_save("context", source, revision=snapshot["revision"],
                                                text=published, enrollment_id=snapshot["owner"]["enrollment_id"])
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        newer = snapshot["text"] + "\nExternal newer source.\n"
        source.write_text(newer, encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "recovery refused.*changed outside the transaction"):
            dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertEqual(source.read_text(encoding="utf-8"), newer)
        self.assertEqual(marker.read_bytes(), before_marker)
        self.assertEqual(registry.read_bytes(), before_registry)
        self.assertTrue(transaction.journal.exists())

    def test_dashboard_state_recovers_interrupted_context_before_owner_listing(self):
        snapshot = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        source = Path(snapshot["owner"]["source"])
        meta = sessions._meta_path(self.gitdir)
        marker = sessions._marker_path(meta, "codex", "pilot")
        registry = meta / "registry.json"
        before = {path: path.read_bytes() for path in (source, marker, registry)}
        transaction = sessions._dashboard_context_publication(
            meta, self.root, self.gitdir, snapshot["owner"]["enrollment_id"], "codex", "pilot")
        changed = snapshot["text"] + "\nDashboard HTTP startup recovery marker.\n"
        interrupted = self.crash_dashboard_save(
            "context", marker, revision=snapshot["revision"], text=changed,
            enrollment_id=snapshot["owner"]["enrollment_id"])
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        self.assertTrue(transaction.journal.exists())

        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--cwd", str(self.root), "dashboard", "--port", "0"],
            env={**os.environ, "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": ""},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop_server():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdout.close()

        self.addCleanup(stop_server)
        line = process.stdout.readline()
        self.assertIn("Pattern Buffer dashboard: http://127.0.0.1:", line)
        parts = urllib.parse.urlsplit(line.split(": ", 1)[1].strip())
        origin = f"{parts.scheme}://{parts.netloc}"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, authenticated = self.http_json(opener, origin, "/api/auth", "POST", {"key": parts.fragment})
        self.assertEqual((status, authenticated), (200, {"authenticated": True}))

        status, state = self.http_json(opener, origin, "/api/state")
        self.assertEqual(status, 200, state)
        self.assertEqual([(owner["harness"], owner["session"], owner["source"])
                          for owner in state["owners"]], [("codex", "pilot", str(source))])
        self.assertEqual({path: path.read_bytes() for path in (source, marker, registry)}, before)
        self.assertFalse(transaction.journal.exists())

    def test_dashboard_state_accepts_queryless_request_and_rejects_malformed_query(self):
        reverse_lookup_dir = self.base / "reverse-lookup-shim"
        reverse_lookup_dir.mkdir()
        reverse_lookup_marker = self.base / "reverse-lookup-marker"
        (reverse_lookup_dir / "sitecustomize.py").write_text(
            "import os\n"
            "from pathlib import Path\n"
            "import socket\n"
            "marker = Path(os.environ['PB_REVERSE_LOOKUP_MARKER'])\n"
            "marker.write_text('installed', encoding='ascii')\n"
            "def fail_reverse_lookup(*args, **kwargs):\n"
            "    marker.write_text('called', encoding='ascii')\n"
            "    raise OSError('synthetic reverse lookup deliberately blocked')\n"
            "socket.getfqdn = fail_reverse_lookup\n",
            encoding="utf-8",
        )
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--cwd", str(self.root), "dashboard", "--port", "0"],
            env={**os.environ, "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": "",
                 "PYTHONPATH": str(reverse_lookup_dir),
                 "PB_REVERSE_LOOKUP_MARKER": str(reverse_lookup_marker)},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop_server():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdout.close()

        self.addCleanup(stop_server)
        line = process.stdout.readline()
        self.assertTrue(reverse_lookup_marker.is_file(), "synthetic reverse lookup shim did not load")
        self.assertEqual(reverse_lookup_marker.read_text(encoding="ascii"), "installed",
                         "dashboard called the deliberately failing reverse lookup")
        self.assertIn("Pattern Buffer dashboard: http://127.0.0.1:", line)
        parts = urllib.parse.urlsplit(line.split(": ", 1)[1].strip())
        origin = f"{parts.scheme}://{parts.netloc}"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

        status, unauthenticated = self.http_json(opener, origin, "/api/state")
        self.assertEqual((status, unauthenticated), (
            401, {"error": "local dashboard authentication required"}))
        status, authenticated = self.http_json(opener, origin, "/api/auth", "POST", {"key": parts.fragment})
        self.assertEqual((status, authenticated), (200, {"authenticated": True}))

        status, state = self.http_json(opener, origin, "/api/state")
        self.assertEqual(status, 200, state)
        self.assertEqual([(owner["harness"], owner["session"]) for owner in state["owners"]],
                         [("codex", "pilot")])
        status, malformed = self.http_json(opener, origin, "/api/state?malformed")
        self.assertEqual((status, malformed), (400, {"error": "bad query field: 'malformed'"}))

    def test_dashboard_state_labels_refused_owner_and_keeps_other_worktree_available(self):
        other_root = self.base / "other-repo"
        self._init_repo(other_root)
        other_gitdir = Path(subprocess.run(
            ["git", "-C", str(other_root), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip())
        self.cli("init", "--default-role", "orchestrator", root=other_root, owner_session="other-owner")
        self.cli("enrollment-initialize", "--harness", "codex", "--session", "other-owner",
                 root=other_root, owner_session="other-owner")

        snapshot = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        source = Path(snapshot["owner"]["source"])
        meta = sessions._meta_path(self.gitdir)
        marker = sessions._marker_path(meta, "codex", "pilot")
        registry = meta / "registry.json"
        transaction = sessions._dashboard_context_publication(
            meta, self.root, self.gitdir, snapshot["owner"]["enrollment_id"], "codex", "pilot")
        changed = snapshot["text"] + "\nInterrupted owner source.\n"
        interrupted = self.crash_dashboard_save(
            "context", marker, revision=snapshot["revision"], text=changed,
            enrollment_id=snapshot["owner"]["enrollment_id"])
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        external = snapshot["text"] + "\nNewer external owner source.\n"
        source.write_text(external, encoding="utf-8")
        refused_bytes = {path: path.read_bytes() for path in (source, marker, registry)}

        config = self.base / "dashboard-instance.json"
        config.write_text(json.dumps({"schema_version": 1, "worktrees": [
            {"id": "blocked", "label": "Blocked instance", "path": str(self.root)},
            {"id": "available", "label": "Available instance", "path": str(other_root)},
        ]}))
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--cwd", str(self.root), "dashboard", "--port", "0",
             "--config", str(config)],
            env={**os.environ, "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": ""},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop_server():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdout.close()

        self.addCleanup(stop_server)
        line = process.stdout.readline()
        self.assertIn("Pattern Buffer dashboard: http://127.0.0.1:", line)
        parts = urllib.parse.urlsplit(line.split(": ", 1)[1].strip())
        origin = f"{parts.scheme}://{parts.netloc}"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, authenticated = self.http_json(opener, origin, "/api/auth", "POST", {"key": parts.fragment})
        self.assertEqual((status, authenticated), (200, {"authenticated": True}))

        status, state = self.http_json(opener, origin, "/api/state")
        self.assertEqual(status, 200, state)
        self.assertEqual([(owner["worktree_id"], owner["session"])
                          for owner in state["owners"]], [("available", "other-owner")])
        self.assertEqual(len(state["owner_errors"]), 1)
        self.assertEqual((state["owner_errors"][0]["worktree_id"],
                          state["owner_errors"][0]["harness"],
                          state["owner_errors"][0]["session"]), ("blocked", "codex", "pilot"))
        self.assertIn("recovery refused", state["owner_errors"][0]["error"])
        status, other_owner = self.http_json(
            opener, origin, "/api/owner?" + urllib.parse.urlencode({
                "worktree_id": "available", "harness": "codex", "session": "other-owner"}))
        self.assertEqual(status, 200, other_owner)
        self.assertEqual(other_owner["context"]["owner"]["session"], "other-owner")
        self.assertTrue(other_owner["context"]["source_matches_registry"])
        self.assertEqual({path: path.read_bytes() for path in (source, marker, registry)}, refused_bytes)
        self.assertTrue(transaction.journal.exists())

    def test_checkpoint_http_save_refuses_unseen_direct_draft_until_reload(self):
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        checkpoint_api = ci.checkpoints()
        initial = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(
            ci, self.root, self.gitdir, "codex", "pilot", initial["revision"], CHECKPOINT)
        state_path = checkpoint_api._state_path(self.gitdir, "codex", "pilot")
        state = checkpoint_api._json(state_path, ci)
        draft = Path(state["draft_path"])
        submitted = CHECKPOINT.replace("Fixture is initialized.", "Confirmed operator publication.")
        newer = CHECKPOINT.replace("Fixture is initialized.", "Newer direct agent draft.")
        driver = r'''from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
import pattern_buffer as ci
import pattern_buffer_dashboard as dashboard
sessions = ci.auxiliary("sessions")
app, root, gitdir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
state_path, draft_path, newer = Path(sys.argv[4]), Path(sys.argv[5]), sys.argv[6]
original = sessions.DashboardPublication.write
injected = False
def write(self, path):
    global injected
    result = original(self, path)
    if Path(path) == state_path and not injected:
        draft_path.write_text(newer, encoding="utf-8")
        injected = True
    return result
sessions.DashboardPublication.write = write
gitdir = Path(gitdir)
dashboard.serve(ci, root, gitdir, 0)'''
        process = subprocess.Popen(
            [sys.executable, "-c", driver, str(SCRIPT.parent), str(self.root), str(self.gitdir),
             str(state_path), str(draft), newer],
            env={**os.environ, "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": ""},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop_server():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdout.close()

        self.addCleanup(stop_server)
        line = process.stdout.readline()
        self.assertIn("Pattern Buffer dashboard: http://127.0.0.1:", line)
        parts = urllib.parse.urlsplit(line.split(": ", 1)[1].strip())
        origin = f"{parts.scheme}://{parts.netloc}"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, authenticated = self.http_json(opener, origin, "/api/auth", "POST", {"key": parts.fragment})
        self.assertEqual((status, authenticated), (200, {"authenticated": True}))
        owner_path = "/api/owner?" + urllib.parse.urlencode({
            "worktree_id": "default", "harness": "codex", "session": "pilot"})
        status, owner = self.http_json(opener, origin, owner_path)
        self.assertEqual(status, 200, owner)
        initial_revision = owner["checkpoint"]["revision"]
        status, saved = self.http_json(opener, origin, "/api/checkpoint/publish", "POST", {
            "worktree_id": "default", "harness": "codex", "session": "pilot",
            "revision": initial_revision, "text": submitted})
        self.assertEqual(status, 200, saved)
        self.assertTrue(saved["saved"])
        self.assertTrue(saved["draft_pending"])
        self.assertIsNone(saved["revision"])
        self.assertEqual(saved["published_text"], submitted)
        self.assertNotIn("draft_text", saved)
        self.assertEqual(draft.read_text(encoding="utf-8"), newer)

        status, stale = self.http_json(opener, origin, "/api/checkpoint/publish", "POST", {
            "worktree_id": "default", "harness": "codex", "session": "pilot",
            "revision": initial_revision, "text": "Overwriting unseen draft."})
        self.assertEqual(status, 409, stale)
        self.assertEqual(draft.read_text(encoding="utf-8"), newer)
        status, unusable = self.http_json(opener, origin, "/api/checkpoint/publish", "POST", {
            "worktree_id": "default", "harness": "codex", "session": "pilot",
            "revision": saved["revision"], "text": "Overwriting unseen draft."})
        self.assertEqual(status, 400, unusable)
        self.assertEqual(draft.read_text(encoding="utf-8"), newer)

        status, reloaded = self.http_json(opener, origin, owner_path)
        self.assertEqual(status, 200, reloaded)
        self.assertEqual(reloaded["checkpoint"]["text"], newer)
        self.assertEqual(reloaded["checkpoint"]["published_text"], submitted)
        edited_after_reload = newer.replace("Newer direct agent draft.", "Reviewed after explicit reload.")
        status, saved_after_reload = self.http_json(
            opener, origin, "/api/checkpoint/publish", "POST", {
                "worktree_id": "default", "harness": "codex", "session": "pilot",
                "revision": reloaded["checkpoint"]["revision"], "text": edited_after_reload})
        self.assertEqual(status, 200, saved_after_reload)
        self.assertTrue(saved_after_reload["saved"])
        self.assertFalse(saved_after_reload["draft_pending"])
        self.assertEqual(saved_after_reload["published_text"], edited_after_reload)
        self.assertEqual(draft.read_text(encoding="utf-8"), edited_after_reload)

    def test_checkpoint_exception_rolls_back_note_draft_and_state(self):
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        checkpoint_api = ci.checkpoints()
        initial = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(ci, self.root, self.gitdir, "codex", "pilot",
                                          initial["revision"], CHECKPOINT)
        snapshot = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        state_path = checkpoint_api._state_path(self.gitdir, "codex", "pilot")
        state = checkpoint_api._json(state_path, ci)
        note, previous, draft = (Path(state[key]) for key in ("checkpoint_path", "previous_path", "draft_path"))
        before = {path: path.read_bytes() if path.exists() else None
                  for path in (state_path, note, previous, draft)}
        transaction = checkpoint_api._dashboard_publication(
            ci, self.root, self.gitdir, "codex", "pilot", state)
        original = sessions._atomic_write
        failed = False

        def fail_state(path, data):
            nonlocal failed
            if Path(path) == state_path and not failed:
                failed = True
                raise OSError("synthetic final checkpoint metadata failure")
            return original(path, data)

        changed = CHECKPOINT.replace("Fixture is initialized.", "Rollback after state failure.")
        with mock.patch.object(sessions, "_atomic_write", side_effect=fail_state):
            with self.assertRaisesRegex(OSError, "synthetic final checkpoint metadata failure"):
                checkpoint_api.dashboard_publish(
                    ci, self.root, self.gitdir, "codex", "pilot", snapshot["revision"], changed)
        after = {path: path.read_bytes() if path.exists() else None for path in before}
        self.assertEqual(after, before)
        self.assertFalse(transaction.journal.exists())

    def test_checkpoint_process_interruption_recovers_and_retries(self):
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        checkpoint_api = ci.checkpoints()
        initial = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(ci, self.root, self.gitdir, "codex", "pilot",
                                          initial["revision"], CHECKPOINT)
        snapshot = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        state_path = checkpoint_api._state_path(self.gitdir, "codex", "pilot")
        state = checkpoint_api._json(state_path, ci)
        note, previous, draft = (Path(state[key]) for key in ("checkpoint_path", "previous_path", "draft_path"))
        before = {path: path.read_bytes() if path.exists() else None
                  for path in (state_path, note, previous, draft)}
        transaction = checkpoint_api._dashboard_publication(
            ci, self.root, self.gitdir, "codex", "pilot", state)
        changed = CHECKPOINT.replace("Fixture is initialized.", "Checkpoint interruption marker.")
        interrupted = self.crash_dashboard_save("checkpoint", note, revision=snapshot["revision"], text=changed)
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        self.assertTrue(transaction.journal.exists())
        self.assertIn(b"Checkpoint interruption marker.", note.read_bytes())

        recovered = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        after = {path: path.read_bytes() if path.exists() else None for path in before}
        self.assertEqual(after, before)
        self.assertFalse(transaction.journal.exists())
        self.assertEqual(recovered["published_text"], CHECKPOINT)
        saved = checkpoint_api.dashboard_publish(
            ci, self.root, self.gitdir, "codex", "pilot", recovered["revision"], changed)
        self.assertEqual(saved["published_text"], changed)
        self.assertEqual(checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir,
                                                           "codex", "pilot")["published_text"], changed)

    def test_checkpoint_process_interruption_after_final_state_keeps_confirmed_publication(self):
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        checkpoint_api = ci.checkpoints()
        initial = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(ci, self.root, self.gitdir, "codex", "pilot",
                                          initial["revision"], CHECKPOINT)
        snapshot = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        state_path = checkpoint_api._state_path(self.gitdir, "codex", "pilot")
        state = checkpoint_api._json(state_path, ci)
        transaction = checkpoint_api._dashboard_publication(
            ci, self.root, self.gitdir, "codex", "pilot", state)
        changed = CHECKPOINT.replace("Fixture is initialized.", "Committed before dashboard restart.")
        interrupted = self.crash_dashboard_save(
            "checkpoint", state_path, revision=snapshot["revision"], text=changed)
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        self.assertTrue(transaction.journal.exists())

        recovered = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertEqual(recovered["published_text"], changed)
        self.assertEqual(recovered["text"], changed)
        self.assertFalse(recovered["draft_pending"])
        self.assertFalse(transaction.journal.exists())

    def test_checkpoint_recovery_refuses_newer_published_note_without_overwriting(self):
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        checkpoint_api = ci.checkpoints()
        initial = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(ci, self.root, self.gitdir, "codex", "pilot",
                                          initial["revision"], CHECKPOINT)
        snapshot = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        state_path = checkpoint_api._state_path(self.gitdir, "codex", "pilot")
        state = checkpoint_api._json(state_path, ci)
        note, previous, draft = (Path(state[key]) for key in ("checkpoint_path", "previous_path", "draft_path"))
        transaction = checkpoint_api._dashboard_publication(
            ci, self.root, self.gitdir, "codex", "pilot", state)
        interrupted_text = CHECKPOINT.replace("Fixture is initialized.", "Interrupted dashboard save.")
        interrupted = self.crash_dashboard_save(
            "checkpoint", note, revision=snapshot["revision"], text=interrupted_text)
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        self.assertTrue(transaction.journal.exists())

        external_text = CHECKPOINT.replace("Fixture is initialized.", "Newer direct publication.")
        external_note = checkpoint_api._published_note(external_text, state["identity"], "2026-12-20T00:00:00Z")
        note.write_text(external_note, encoding="utf-8")
        before_refusal = {path: path.read_bytes() if path.exists() else None
                          for path in (state_path, note, previous, draft)}
        with self.assertRaisesRegex(ValueError, "recovery refused.*changed outside the transaction"):
            checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertEqual({path: path.read_bytes() if path.exists() else None
                          for path in before_refusal}, before_refusal)
        self.assertEqual(note.read_text(encoding="utf-8"), external_note)
        self.assertTrue(transaction.journal.exists())

    def test_checkpoint_recovery_preserves_newer_direct_draft_after_interruption(self):
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        checkpoint_api = ci.checkpoints()
        initial = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(ci, self.root, self.gitdir, "codex", "pilot",
                                          initial["revision"], CHECKPOINT)
        snapshot = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        state_path = checkpoint_api._state_path(self.gitdir, "codex", "pilot")
        state = checkpoint_api._json(state_path, ci)
        note, draft = Path(state["checkpoint_path"]), Path(state["draft_path"])
        transaction = checkpoint_api._dashboard_publication(
            ci, self.root, self.gitdir, "codex", "pilot", state)
        interrupted_text = CHECKPOINT.replace("Fixture is initialized.", "Interrupted publication.")
        interrupted = self.crash_dashboard_save(
            "checkpoint", note, revision=snapshot["revision"], text=interrupted_text)
        self.assertEqual(interrupted.returncode, 73, interrupted.stdout + interrupted.stderr)
        newer_draft = CHECKPOINT.replace("Fixture is initialized.", "Newer direct agent draft.")
        draft.write_text(newer_draft, encoding="utf-8")

        recovered = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertEqual(recovered["published_text"], CHECKPOINT)
        self.assertEqual(recovered["text"], newer_draft)
        self.assertTrue(recovered["draft_pending"])
        self.assertEqual(draft.read_text(encoding="utf-8"), newer_draft)
        self.assertFalse(transaction.journal.exists())
        with self.assertRaises(checkpoint_api.StaleDashboardRevision):
            checkpoint_api.dashboard_publish(
                ci, self.root, self.gitdir, "codex", "pilot", snapshot["revision"], interrupted_text)
        saved = checkpoint_api.dashboard_publish(
            ci, self.root, self.gitdir, "codex", "pilot", recovered["revision"], newer_draft)
        self.assertEqual(saved["published_text"], newer_draft)

    def test_exact_orchestrator_selection_and_revision_protected_utf8_publish(self):
        sessions.enroll(self.root, self.gitdir, "codex", "worker",
                        self.root / ".context-injector" / "context.md", "implementer",
                        ci.context_validator(self.root, "codex", "worker"), exclusive_role=True)
        owners = dashboard._owner_list(ci, self.root, self.gitdir)
        self.assertEqual([(item["harness"], item["session"], item["role"])
                          for item in owners], [("codex", "pilot", "orchestrator")])
        with self.assertRaisesRegex(ValueError, "no longer active"):
            dashboard._select_owner(ci, self.root, self.gitdir, "codex", "unregistered")
        snapshot = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertTrue(snapshot["source_matches_registry"])
        self.assertEqual(snapshot["bytes"], len(snapshot["text"].encode("utf-8")))
        budget = snapshot["budgets"]["roles"]["orchestrator"]
        selected = ci.sections_text(snapshot["text"])
        expected_content = selected["shared"] + "\n\n" + selected["orchestrator"]
        if selected.get("confirmation"):
            expected_content += "\n\n" + selected["confirmation"]
        self.assertEqual(budget["content_bytes"], len(expected_content.encode("utf-8")))
        self.assertEqual(budget["bytes_used"], budget["header_bytes"] + budget["content_bytes"])
        self.assertIn(ci.auxiliary_source("dashboard", SCRIPT), ci.runtime_bundle_paths(SCRIPT))
        oversized_context = snapshot["text"] + "x" * (ci.FILE_LIMIT + 1)
        refused_context = dashboard._context_preview(
            ci, self.root, self.gitdir, "codex", "pilot", oversized_context)
        self.assertFalse(refused_context["ok"])
        self.assertIn("32768", refused_context["error"])

        changed = snapshot["text"].replace("# confirmation", "# confirmation\nRetain the café fixture.", 1)
        preview = dashboard._context_preview(ci, self.root, self.gitdir, "codex", "pilot", changed)
        self.assertTrue(preview["ok"], preview)
        before = Path(self.binding.path).read_bytes()
        self.assertNotIn(b"Retain the caf", before)
        validator = ci.context_validator(self.root, "codex", "pilot")
        with self.assertRaises(sessions.StaleDashboardRevision):
            sessions.publish_dashboard_context(
                self.root, self.gitdir, "codex", "pilot", "00000000-0000-4000-8000-000000000000",
                snapshot["revision"], changed, validator)
        self.assertEqual(Path(self.binding.path).read_bytes(), before)
        saved = sessions.publish_dashboard_context(
            self.root, self.gitdir, "codex", "pilot", snapshot["owner"]["enrollment_id"],
            snapshot["revision"], changed, validator)
        self.assertEqual(Path(saved.path).read_text(), changed)
        self.assertEqual(saved.source_bytes, len(changed.encode("utf-8")))
        with self.assertRaises(sessions.StaleDashboardRevision):
            sessions.publish_dashboard_context(
                self.root, self.gitdir, "codex", "pilot", snapshot["owner"]["enrollment_id"],
                snapshot["revision"], CONTEXT, validator)
        self.assertEqual(Path(saved.path).read_text(), changed)

    def test_configured_owner_http_routes_filter_before_recovery_and_preserve_root_only_mode(self):
        alternate = sessions.enroll(
            self.root, self.gitdir, "codex", "alternate-active",
            self.root / ".context-injector" / "context.md", "orchestrator",
            ci.context_validator(self.root, "codex", "alternate-active"))
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        self.cli("checkpoint-init", "--harness", "codex", "--session", "alternate-active",
                 "--compact-at", "95", owner_session="alternate-active")

        alternate_source = Path(alternate.path)
        alternate_meta = sessions._meta_path(self.gitdir)
        alternate_marker = sessions._marker_path(alternate_meta, "codex", "alternate-active")
        alternate_publication = sessions._dashboard_context_publication(
            alternate_meta, self.root, self.gitdir, alternate.enrollment_id, "codex", "alternate-active")
        alternate_before = alternate_source.read_bytes()
        alternate_after = alternate_before + b"\nPending alternate publication.\n"
        alternate_publication.begin({str(alternate_source): alternate_after})
        alternate_publication.write(alternate_source)
        self.assertTrue(alternate_publication.journal.is_file())

        checkpoint_api = ci.checkpoints()
        alternate_checkpoint_state = checkpoint_api._state_path(self.gitdir, "codex", "alternate-active")
        alternate_checkpoint = json.loads(alternate_checkpoint_state.read_text(encoding="utf-8"))
        alternate_checkpoint_paths = [alternate_checkpoint_state, Path(alternate_checkpoint["checkpoint_path"]),
                                      Path(alternate_checkpoint["previous_path"]),
                                      Path(alternate_checkpoint["draft_path"])]
        alternate_checkpoint_before = {
            path: path.read_bytes() for path in alternate_checkpoint_paths if path.is_file()
        }
        alternate_protected_paths = {alternate_source, alternate_marker,
                                     alternate_publication.journal, *alternate_checkpoint_before}
        alternate_protected_before = {
            path: path.read_bytes() for path in alternate_protected_paths if path.is_file()
        }
        alternate_registration = sessions._find_record(
            sessions._read_registry(alternate_meta), "codex", "alternate-active")[0]
        alternate_registration_before = json.dumps(
            alternate_registration, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

        remote_root = self.base / "remote-owner-worktree"
        self._init_repo(remote_root)
        self.cli("init", "--default-role", "orchestrator", root=remote_root, owner_session="remote-owner")
        self.cli("enrollment-initialize", "--harness", "codex", "--session", "remote-owner",
                 root=remote_root, owner_session="remote-owner")

        legacy_root = self.base / "legacy-root-only-worktree"
        self._init_repo(legacy_root)
        self.cli("init", "--default-role", "orchestrator", root=legacy_root, owner_session="legacy-one")
        self.cli("enrollment-initialize", "--harness", "codex", "--session", "legacy-one",
                 root=legacy_root, owner_session="legacy-one")
        legacy_gitdir = Path(subprocess.run(
            ["git", "-C", str(legacy_root), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip())
        sessions.enroll(legacy_root, legacy_gitdir, "codex", "legacy-two",
                        legacy_root / ".context-injector" / "context.md", "orchestrator",
                        ci.context_validator(legacy_root, "codex", "legacy-two"))

        config_path = self.base / "dashboard-instance.json"
        config_path.write_text(json.dumps({"schema_version": 1, "worktrees": [
            {"id": "primary", "label": "Primary", "path": str(self.root),
             "owner": {"harness": "codex", "session": "pilot"}},
            {"id": "remote", "label": "Remote", "path": str(remote_root),
             "owner": {"harness": "codex", "session": "remote-owner"}},
            {"id": "legacy", "label": "Legacy", "path": str(legacy_root)},
        ]}), encoding="utf-8")
        _process, origin, opener = self.start_dashboard(config_path)

        status, state = self.http_json(opener, origin, "/api/state")
        self.assertEqual(status, 200, state)
        self.assertEqual([(item["worktree_id"], item["session"]) for item in state["owners"]], [
            ("legacy", "legacy-one"), ("legacy", "legacy-two"),
            ("primary", "pilot"), ("remote", "remote-owner")])

        def owner_path(worktree_id, session):
            return "/api/owner?" + urllib.parse.urlencode({
                "worktree_id": worktree_id, "harness": "codex", "session": session})

        def injection_path(worktree_id, session):
            return "/api/injection?" + urllib.parse.urlencode({
                "worktree_id": worktree_id, "harness": "codex", "session": session})

        status, selected = self.http_json(opener, origin, owner_path("primary", "pilot"))
        self.assertEqual(status, 200, selected)
        self.assertEqual(selected["context"]["owner"]["session"], "pilot")
        self.assertTrue(selected["checkpoint"]["initialized"])
        status, injection = self.http_json(opener, origin, injection_path("primary", "pilot"))
        self.assertEqual(status, 200, injection)
        self.assertEqual(injection["owner"]["session"], "pilot")

        for route in (owner_path("primary", "alternate-active"),
                      injection_path("primary", "alternate-active"),
                      owner_path("primary", "unknown-session"),
                      owner_path("primary", "remote-owner")):
            status, refusal = self.http_json(opener, origin, route)
            self.assertEqual(status, 400, refusal)
            self.assertIn("configured orchestrator", refusal["error"])
        status, remote = self.http_json(opener, origin, owner_path("remote", "remote-owner"))
        self.assertEqual((status, remote["context"]["owner"]["session"]), (200, "remote-owner"))
        status, legacy = self.http_json(opener, origin, owner_path("legacy", "legacy-two"))
        self.assertEqual((status, legacy["context"]["owner"]["session"]), (200, "legacy-two"))

        selected_owner = {"worktree_id": "primary", "harness": "codex", "session": "pilot"}
        alternate_owner = {**selected_owner, "session": "alternate-active"}
        for route, payload in (
            ("/api/context/preview", {**alternate_owner, "text": CONTEXT}),
            ("/api/context/publish", {**alternate_owner, "enrollment_id": alternate.enrollment_id,
                                      "revision": alternate.source_sha256, "text": CONTEXT}),
            ("/api/checkpoint/preview", {**alternate_owner, "text": CHECKPOINT}),
            ("/api/checkpoint/publish", {**alternate_owner, "revision": "stale", "text": CHECKPOINT}),
        ):
            status, refusal = self.http_json(opener, origin, route, "POST", payload)
            self.assertEqual(status, 400, refusal)
            self.assertIn("configured orchestrator", refusal["error"])

        context_text = selected["context"]["text"].replace(
            "# confirmation", "# confirmation\nSelected owner HTTP publication.", 1)
        status, preview = self.http_json(opener, origin, "/api/context/preview", "POST",
                                         {**selected_owner, "text": context_text})
        self.assertEqual((status, preview["ok"]), (200, True))
        status, saved_context = self.http_json(opener, origin, "/api/context/publish", "POST", {
            **selected_owner, "enrollment_id": selected["context"]["owner"]["enrollment_id"],
            "revision": selected["context"]["revision"], "text": context_text})
        self.assertEqual((status, saved_context["saved"]), (200, True))

        status, checkpoint_preview = self.http_json(opener, origin, "/api/checkpoint/preview", "POST",
                                                   {**selected_owner, "text": CHECKPOINT})
        self.assertEqual((status, checkpoint_preview["ok"]), (200, True))
        status, saved_checkpoint = self.http_json(opener, origin, "/api/checkpoint/publish", "POST", {
            **selected_owner, "revision": selected["checkpoint"]["revision"], "text": CHECKPOINT})
        self.assertEqual(status, 200, saved_checkpoint)
        self.assertEqual(saved_checkpoint["published_text"], CHECKPOINT)

        status, copied_template = self.http_json(opener, origin, "/api/template/copy", "POST", {
            "worktree_id": "primary", "label": "HTTP copied template"})
        self.assertEqual(status, 200, copied_template)
        template_path = "/api/template?" + urllib.parse.urlencode({
            "worktree_id": "primary", "id": copied_template["id"]})
        status, template_snapshot = self.http_json(opener, origin, template_path)
        self.assertEqual(status, 200, template_snapshot)
        template_text = template_snapshot["text"].replace(
            "# confirmation", "# confirmation\nTemplate remains worktree-scoped.", 1)
        template_owner = {"worktree_id": "primary", "id": copied_template["id"]}
        status, template_preview = self.http_json(opener, origin, "/api/template/preview", "POST",
                                                  {**template_owner, "text": template_text})
        self.assertEqual((status, template_preview["ok"]), (200, True))
        status, saved_template = self.http_json(opener, origin, "/api/template/publish", "POST", {
            **template_owner, "revision": template_snapshot["revision"], "text": template_text})
        self.assertEqual((status, saved_template["saved"]), (200, True))

        self.assertEqual(alternate_protected_before[alternate_source], alternate_after)
        self.assertIn(alternate_publication.journal, alternate_protected_before)
        self.assertEqual({path: path.read_bytes() for path in alternate_protected_paths if path.is_file()},
                         alternate_protected_before)
        alternate_registration_after = sessions._find_record(
            sessions._read_registry(alternate_meta), "codex", "alternate-active")[0]
        self.assertEqual(json.dumps(alternate_registration_after, ensure_ascii=False,
                                    sort_keys=True, separators=(",", ":")), alternate_registration_before)

    def test_unavailable_configured_owner_never_falls_back_to_an_active_alternate(self):
        alternate = sessions.enroll(
            self.root, self.gitdir, "codex", "replacement-active",
            self.root / ".context-injector" / "context.md", "orchestrator",
            ci.context_validator(self.root, "codex", "replacement-active"))
        config_path = self.base / "dashboard-stale-owner.json"
        config_path.write_text(json.dumps({"schema_version": 1, "worktrees": [{
            "id": "stale", "label": "Stale owner", "path": str(self.root),
            "owner": {"harness": "codex", "session": "retired-owner"},
        }]}), encoding="utf-8")
        _process, origin, opener = self.start_dashboard(config_path)

        status, state = self.http_json(opener, origin, "/api/state")
        self.assertEqual(status, 200, state)
        self.assertEqual(state["owners"], [])
        self.assertEqual([(item["harness"], item["session"]) for item in state["owner_errors"]],
                         [("codex", "retired-owner")])
        self.assertIn("no other session is selected", state["owner_errors"][0]["error"])
        for session in ("retired-owner", "replacement-active", "unknown-session"):
            status, refusal = self.http_json(opener, origin, "/api/owner?" + urllib.parse.urlencode({
                "worktree_id": "stale", "harness": "codex", "session": session}))
            self.assertEqual(status, 400, refusal)
            if session == "retired-owner":
                self.assertIn("no longer active", refusal["error"])
            else:
                self.assertIn("configured orchestrator", refusal["error"])
        self.assertTrue(Path(alternate.path).is_file())

    def test_exact_eleven_configured_owners_hide_alternate_active_actors_before_journal_recovery(self):
        roots = [("owner-00", self.root, "pilot", self.gitdir)]
        for index in range(1, 11):
            worktree_id = f"owner-{index:02d}"
            owner_session = f"selected-{index:02d}"
            root = self.base / f"synthetic-{worktree_id}"
            self._init_repo(root)
            self.cli("init", "--default-role", "orchestrator", root=root, owner_session=owner_session)
            self.cli("enrollment-initialize", "--harness", "codex", "--session", owner_session,
                     root=root, owner_session=owner_session)
            gitdir = Path(subprocess.run(
                ["git", "-C", str(root), "rev-parse", "--absolute-git-dir"],
                check=True, capture_output=True, text=True).stdout.strip())
            roots.append((worktree_id, root, owner_session, gitdir))

        alternate_records = []
        alternate_counts = (2, 2, 2, 2, 2, 2, 2, 1)
        for root_index, alternate_count in enumerate(alternate_counts):
            _worktree_id, root, _owner_session, gitdir = roots[root_index]
            for alternate_index in range(alternate_count):
                session = f"alternate-{root_index:02d}-{alternate_index:02d}"
                binding = sessions.enroll(
                    root, gitdir, "codex", session, root / ".context-injector" / "context.md",
                    "orchestrator", ci.context_validator(root, "codex", session))
                source = Path(binding.path)
                meta = sessions._meta_path(gitdir)
                publication = sessions._dashboard_context_publication(
                    meta, root, gitdir, binding.enrollment_id, "codex", session)
                before = source.read_bytes()
                publication.begin({str(source): before + b"\nAlternate pending transaction.\n"})
                publication.write(source)
                alternate_records.append((root, gitdir, session, source, publication))

        first_alternate = alternate_records[0]
        first_root, first_gitdir, first_session = first_alternate[:3]
        self.cli("checkpoint-init", "--harness", "codex", "--session", first_session,
                 "--compact-at", "95", root=first_root, owner_session=first_session)
        checkpoint_api = ci.checkpoints()
        checkpoint_state_path = checkpoint_api._state_path(first_gitdir, "codex", first_session)
        checkpoint_state = json.loads(checkpoint_state_path.read_text(encoding="utf-8"))
        checkpoint_paths = [checkpoint_state_path, Path(checkpoint_state["checkpoint_path"]),
                            Path(checkpoint_state["previous_path"]), Path(checkpoint_state["draft_path"])]
        alternate_snapshot = {}
        for _root, gitdir, session, source, publication in alternate_records:
            meta = sessions._meta_path(gitdir)
            marker = sessions._marker_path(meta, "codex", session)
            registry = meta / "registry.json"
            for path in (source, marker, registry, publication.journal):
                alternate_snapshot[path] = path.read_bytes()
        for path in checkpoint_paths:
            if path.is_file():
                alternate_snapshot[path] = path.read_bytes()

        configured = [{"id": worktree_id, "label": f"Configured {worktree_id}", "path": str(root),
                       "owner": {"harness": "codex", "session": session}}
                      for worktree_id, root, session, _gitdir in roots]
        config_path = self.base / "dashboard-eleven-owners.json"
        config_path.write_text(json.dumps({"schema_version": 1, "worktrees": configured}), encoding="utf-8")
        worktrees = dashboard._instance_worktrees(ci, self.root, self.gitdir, config_path)
        state = dashboard._state_snapshot(ci, worktrees)

        self.assertEqual(len(state["owners"]), 11)
        self.assertEqual(state["owner_errors"], [])
        self.assertEqual({(item["worktree_id"], item["session"]) for item in state["owners"]},
                         {(worktree_id, session) for worktree_id, _root, session, _gitdir in roots})
        self.assertTrue(all(item["session"].startswith("selected-") or item["session"] == "pilot"
                            for item in state["owners"]))
        self.assertEqual({path: path.read_bytes() for path in alternate_snapshot}, alternate_snapshot)

    def test_guide_print_and_isolated_installs_accept_the_bounded_guide(self):
        printed = subprocess.run([sys.executable, str(SCRIPT), "guide", "--print"],
                                 env=os.environ, capture_output=True, text=True)
        settings = self.base / "codex-settings.json"
        settings.write_text("{}\n", encoding="utf-8")
        runtime = self.base / "codex-runtime"
        installed = subprocess.run(
            [sys.executable, str(SCRIPT), "install", "--harness", "codex",
             "--settings", str(settings), "--runtime-dir", str(runtime)],
            env=os.environ, capture_output=True, text=True)
        installed_print = subprocess.run([str(runtime / "pattern-buffer"), "guide", "--print"],
                                         env=os.environ, capture_output=True, text=True)
        opencode_settings = self.base / "opencode-settings.json"
        opencode_settings.write_text("{}\n", encoding="utf-8")
        opencode_runtime = self.base / "opencode-runtime"
        opencode_installed = subprocess.run(
            [sys.executable, str(SCRIPT), "install", "--harness", "opencode",
             "--settings", str(opencode_settings), "--runtime-dir", str(opencode_runtime)],
            env=os.environ, capture_output=True, text=True)
        self.assertEqual((printed.returncode, installed.returncode, installed_print.returncode,
                          opencode_installed.returncode), (0, 0, 0, 0),
                         printed.stderr + installed.stderr + installed_print.stderr + opencode_installed.stderr)
        self.assertEqual(printed.stdout, (Path(__file__).with_name("guide.md")).read_text())
        self.assertEqual((runtime / "guide.md").read_text(), printed.stdout)
        self.assertEqual(installed_print.stdout, printed.stdout)
        self.assertEqual((opencode_runtime / "guide.md").read_text(), printed.stdout)
        self.assertLessEqual(len(printed.stdout.encode("utf-8")), 64 * 1024)

    def test_checkpoint_feedback_reports_envelope_bytes_and_oversize(self):
        initialized = json.loads(self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot",
                                          "--compact-at", "95").stdout)
        checkpoint_api = ci.checkpoints()
        snapshot = dashboard._checkpoint_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        preview = checkpoint_api.dashboard_preview(ci, self.root, self.gitdir, "codex", "pilot", CHECKPOINT)
        self.assertTrue(preview["ok"], preview)
        saved = checkpoint_api.dashboard_publish(
            ci, self.root, self.gitdir, "codex", "pilot", snapshot["revision"], CHECKPOINT)
        published = dashboard._checkpoint_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        note_path = Path(initialized["checkpoint_path"])
        self.assertEqual(saved["note_bytes"], len(note_path.read_bytes()))
        self.assertEqual(saved["note_limit_bytes"], checkpoint_api.NOTE_LIMIT)
        self.assertEqual(saved["note_remaining_bytes"], checkpoint_api.NOTE_LIMIT - saved["note_bytes"])
        self.assertEqual(preview["note_bytes"], saved["note_bytes"])
        self.assertEqual(published["note_bytes"], saved["note_bytes"])
        self.assertEqual(published["note_remaining_bytes"],
                         published["note_limit_bytes"] - published["note_bytes"])

        body_limit = checkpoint_api.NOTE_LIMIT
        oversized_envelope = CHECKPOINT + "x" * (body_limit - len(CHECKPOINT.encode("utf-8")))
        refused = checkpoint_api.dashboard_preview(
            ci, self.root, self.gitdir, "codex", "pilot", oversized_envelope)
        self.assertFalse(refused["ok"])
        self.assertGreater(refused["note_bytes"], refused["note_limit_bytes"])
        self.assertLess(refused["note_remaining_bytes"], 0)
        self.assertIn("no larger than", refused["error"])

    def test_invalid_readable_checkpoint_draft_stays_editable_with_reviewed_note(self):
        initialized = json.loads(self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot",
                                          "--compact-at", "95").stdout)
        checkpoint_api = ci.checkpoints()
        snapshot = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(ci, self.root, self.gitdir, "codex", "pilot",
                                         snapshot["revision"], CHECKPOINT)
        draft_path = Path(initialized["draft_path"])
        invalid_draft = "Readable but invalid checkpoint draft.\n"
        ci.atomic(draft_path, invalid_draft)

        current = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertTrue(current["initialized"])
        self.assertEqual(current["text"], invalid_draft)
        self.assertIn("checkpoint must begin with ## Current state", current["draft_error"])
        self.assertEqual(current["published_text"], CHECKPOINT)
        self.assertEqual(len(current["revision"]), 64)
        self.assertEqual(Path(initialized["checkpoint_path"]).read_text().count(CHECKPOINT), 1)

    def test_required_read_state_labels_compact_reset_as_event_dependent(self):
        required_reads = ci.auxiliary("required_reads")
        registered = mock.Mock(entries=[mock.Mock(name="engineering-guide")])
        report = {"integrity_errors": [], "pending_read_count": 0}
        with mock.patch.object(required_reads, "load_list", return_value=registered), \
                mock.patch.object(required_reads, "status", return_value=report):
            snapshot = dashboard._injection_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertEqual(snapshot["sections"]["required_reads"]["status"], "event_dependent")
        self.assertFalse(snapshot["exact_current_state"])
        self.assertIn("compaction resets required-read receipts",
                      snapshot["sections"]["required_reads"]["detail"].casefold())

    def test_registered_context_read_refuses_intermediate_symlink_redirect(self):
        registered_path = Path(self.binding.path)
        registered_parent = registered_path.parent
        outside = self.base / "redirected-sessions"
        outside.mkdir()
        redirected = outside / registered_path.name
        redirected.write_text(CONTEXT + "Outside marker that must not be returned.\n", encoding="utf-8")
        registered_parent.rename(self.base / "original-sessions")
        registered_parent.symlink_to(outside, target_is_directory=True)

        try:
            snapshot = dashboard._context_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        except ValueError as error:
            self.assertIn("symlink", str(error).casefold())
        else:
            self.assertNotIn("Outside marker", snapshot["text"])

    def test_template_copy_skips_occupied_unregistered_id_without_overwriting(self):
        path = dashboard._template_path(self.gitdir, "retry-copy")
        path.parent.mkdir(parents=True, exist_ok=True)
        occupied = b"Unregistered content must remain untouched.\n"
        path.write_bytes(occupied)

        copied = dashboard._template_copy_default(ci, self.root, self.gitdir, "Retry Copy")
        self.assertEqual(copied["id"], "retry-copy-2")
        self.assertEqual(path.read_bytes(), occupied)
        self.assertEqual(dashboard._templates(ci.load(self.root, self.gitdir)[0]),
                         [{"id": "retry-copy-2", "label": "Retry Copy"}])

    def test_template_copy_skips_occupied_unregistered_symlink(self):
        path = dashboard._template_path(self.gitdir, "retry-link")
        path.parent.mkdir(parents=True, exist_ok=True)
        target = self.base / "protected-template.md"
        target.write_text("Protected unregistered content.\n", encoding="utf-8")
        path.symlink_to(target)

        copied = dashboard._template_copy_default(ci, self.root, self.gitdir, "Retry Link")
        self.assertEqual(copied["id"], "retry-link-2")
        self.assertTrue(path.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "Protected unregistered content.\n")

    def test_preview_ui_uses_checkpoint_envelope_and_ignores_stale_editor_response(self):
        node = r'''const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const page = fs.readFileSync(0, "utf8");
const start = page.indexOf("<script nonce=");
const bodyStart = page.indexOf(">", start) + 1;
const end = page.indexOf("for(const button", bodyStart);
if (start < 0 || end < 0) throw new Error("dashboard script was not found");
const elements = new Map();
const timers = [];
const requests = [];
function element(id) {
  if (!elements.has(id)) elements.set(id, {value: "", textContent: "", className: "", disabled: false,
    children: [], replaceChildren(...items) { this.children = [...items]; }, append(...items) { this.children.push(...items); }});
  return elements.get(id);
}
const context = {
  document: {getElementById: element, createElement() { return {textContent: "", className: ""}; }},
  TextEncoder,
  setTimeout(callback) { timers.push(callback); return timers.length; },
  clearTimeout() {},
  fetch(url, options) { return new Promise(resolve => requests.push({url, options, resolve})); },
};
vm.createContext(context);
vm.runInContext(page.slice(bodyStart, end) + "\nglobalThis.__test = {loadOwner, saveCheckpoint, setOwnerOptions, setState: value => state = value, scheduleContextPreview, scheduleCheckpointPreview, scheduleTemplatePreview};", context);
(async () => {
element("owner").value = "alpha\ncodex\npilot";
const loaded = context.__test.loadOwner();
requests[0].resolve({ok: true, json: async () => ({
  context: {owner: {enrollment_id: "enrollment", worktree_label: "Alpha", worktree: "/alpha", source: "/alpha/context"},
    revision: "a".repeat(64), text: "initial context", source_matches_registry: true, budgets: {roles: {}}},
  checkpoint: {initialized: true, revision: "b".repeat(64), text: "working draft", published_text: "reviewed note",
    draft_pending: true, draft_error: null, note_warning: null, note_bytes: 412, note_limit_bytes: 8192,
    note_remaining_bytes: 7780, note_budget_source: "draft", draft_bytes: 15},
  injection: {owner: {worktree_id: "alpha", worktree_label: "Alpha", worktree: "/alpha", harness: "codex", session: "pilot"},
    text: "", bytes: 0, injection_limit_bytes: 24576, exact_current_state: true, sections: {}}
})});
await loaded;
assert.equal(element("checkpoint-published").textContent, "reviewed note");
assert.match(element("checkpoint-publication-size").textContent, /412 \/ 8192 UTF-8 bytes, 7780 remaining/);
const saving = context.__test.saveCheckpoint();
element("checkpoint-editor").value = "newer checkpoint draft while save is pending";
requests[1].resolve({ok: true, json: async () => ({saved: true, revision: "c".repeat(64), note_sha256: "d".repeat(64),
  published_text: "submitted checkpoint draft", draft_pending: false, draft_error: null, draft_bytes: 43,
  note_budget_source: "published", note_bytes: 500, note_limit_bytes: 8192, note_remaining_bytes: 7692})});
await saving;
assert.equal(element("checkpoint-published").textContent, "submitted checkpoint draft");
assert.equal(element("checkpoint-editor").value, "newer checkpoint draft while save is pending");
assert.equal(element("checkpoint-save").disabled, false);
assert.match(element("checkpoint-note").textContent, /newer unpublished working changes/);
assert.equal(element("owner").value, "alpha\ncodex\npilot");
assert.match(element("checkpoint-publication-size").textContent, /500 \/ 8192 UTF-8 bytes, 7692 remaining/);
element("context-editor").value = "old context";
context.__test.scheduleContextPreview();
const oldResponse = timers.shift()();
element("context-editor").value = "new context";
context.__test.scheduleContextPreview();
const newResponse = timers.shift()();
requests[3].resolve({ok: true, json: async () => ({ok: true, bytes: 11, budgets: {roles: {}}})});
await newResponse;
assert.match(element("context-status").textContent, /11 UTF-8 bytes/);
requests[2].resolve({ok: true, json: async () => ({ok: true, bytes: 5, budgets: {roles: {}}})});
await oldResponse;
assert.match(element("context-status").textContent, /11 UTF-8 bytes/);
element("checkpoint-editor").value = "checkpoint draft";
context.__test.scheduleCheckpointPreview();
const oldCheckpointResponse = timers.shift()();
element("checkpoint-editor").value = "new checkpoint draft";
context.__test.scheduleCheckpointPreview();
const checkpointResponse = timers.shift()();
requests[5].resolve({ok: true, json: async () => ({ok: true, note_bytes: 412,
  note_limit_bytes: 8192, note_remaining_bytes: 7780})});
await checkpointResponse;
assert.match(element("checkpoint-publication-size").textContent, /412 \/ 8192 UTF-8 bytes, 7780 remaining/);
requests[4].resolve({ok: false, json: async () => ({ok: false, error: "checkpoint must be Markdown no larger than 8192 bytes",
  note_bytes: 8200, note_limit_bytes: 8192, note_remaining_bytes: -8})});
await oldCheckpointResponse;
assert.match(element("checkpoint-publication-size").textContent, /412 \/ 8192 UTF-8 bytes, 7780 remaining/);
element("checkpoint-editor").value = "oversized checkpoint draft";
context.__test.scheduleCheckpointPreview();
const oversizedCheckpointResponse = timers.shift()();
requests[6].resolve({ok: true, json: async () => ({ok: false, error: "checkpoint must be Markdown no larger than 8192 bytes",
  note_bytes: 8200, note_limit_bytes: 8192, note_remaining_bytes: -8})});
await oversizedCheckpointResponse;
assert.match(element("checkpoint-publication-size").textContent, /8200 \/ 8192 UTF-8 bytes, -8 remaining/);
assert.match(element("checkpoint-status").textContent, /no larger than 8192 bytes/);
element("checkpoint-editor").value = "operator text kept after concurrent draft";
const conflictedSave = context.__test.saveCheckpoint();
requests[7].resolve({ok: true, json: async () => ({saved: true, revision: "e".repeat(64),
  note_sha256: "f".repeat(64), published_text: "submitted reviewed checkpoint",
  draft_pending: true, draft_error: null, draft_bytes: 47, note_budget_source: "published",
  note_bytes: 500, note_limit_bytes: 8192, note_remaining_bytes: 7692})});
await conflictedSave;
assert.equal(element("checkpoint-editor").value, "operator text kept after concurrent draft");
assert.equal(element("checkpoint-published").textContent, "submitted reviewed checkpoint");
assert.equal(element("checkpoint-save").disabled, true);
assert.match(element("checkpoint-status").textContent, /Reload selected owner before publishing again/);
assert.equal(element("owner-reload").disabled, false);
const requestsBeforeBlockedSave = requests.length;
await context.__test.saveCheckpoint();
assert.equal(requests.length, requestsBeforeBlockedSave);
const reloadedOwner = context.__test.loadOwner();
requests[8].resolve({ok: true, json: async () => ({
  context: {owner: {enrollment_id: "enrollment", worktree_label: "Alpha", worktree: "/alpha", source: "/alpha/context"},
    revision: "a".repeat(64), text: "initial context", source_matches_registry: true, budgets: {roles: {}}},
  checkpoint: {initialized: true, revision: "g".repeat(64), text: "newer direct agent draft",
    published_text: "submitted reviewed checkpoint", draft_pending: true, draft_error: null, note_warning: null,
    note_bytes: 500, note_limit_bytes: 8192, note_remaining_bytes: 7692,
    note_budget_source: "draft", draft_bytes: 30},
  injection: {owner: {worktree_id: "alpha", worktree_label: "Alpha", worktree: "/alpha", harness: "codex", session: "pilot"},
    text: "", bytes: 0, injection_limit_bytes: 24576, exact_current_state: true, sections: {}}
})});
await reloadedOwner;
assert.equal(element("checkpoint-editor").value, "newer direct agent draft");
assert.equal(element("checkpoint-published").textContent, "submitted reviewed checkpoint");
assert.equal(element("checkpoint-save").disabled, false);
element("checkpoint-editor").value = "reviewed after explicit reload";
const savedAfterReload = context.__test.saveCheckpoint();
requests[9].resolve({ok: true, json: async () => ({saved: true, revision: "h".repeat(64),
  note_sha256: "i".repeat(64), published_text: "reviewed after explicit reload",
  draft_pending: false, draft_error: null, draft_bytes: 31, note_budget_source: "published",
  note_bytes: 510, note_limit_bytes: 8192, note_remaining_bytes: 7682})});
await savedAfterReload;
assert.equal(element("checkpoint-published").textContent, "reviewed after explicit reload");
assert.equal(element("checkpoint-save").disabled, false);
element("template-worktree").value = "alpha";
element("template").value = "default-copy";
element("template-editor").value = "old template";
context.__test.scheduleTemplatePreview();
const oldTemplateResponse = timers.shift()();
element("template-editor").value = "new template";
context.__test.scheduleTemplatePreview();
const newTemplateResponse = timers.shift()();
requests[11].resolve({ok: true, json: async () => ({ok: true, bytes: 12, budgets: {roles: {}}})});
await newTemplateResponse;
assert.match(element("template-status").textContent, /12 UTF-8 bytes/);
requests[10].resolve({ok: true, json: async () => ({ok: true, bytes: 5, budgets: {roles: {}}})});
await oldTemplateResponse;
assert.match(element("template-status").textContent, /12 UTF-8 bytes/);
context.__test.setState({owners: [{worktree_id: "available", harness: "codex", session: "other-owner",
  worktree_label: "Available", worktree: "/available", source: "/available/context"}],
  owner_errors: [{worktree_id: "blocked", harness: "codex", session: "pilot",
    worktree_label: "Blocked", error: "dashboard publication recovery refused for this owner"}]});
context.__test.setOwnerOptions();
assert.equal(element("owner").children.length, 2);
assert.equal(element("owner").children[1].disabled, true);
assert.match(element("owner").children[1].textContent, /Blocked.*codex\/pilot unavailable: dashboard publication recovery refused/);
assert.equal(element("owner").disabled, false);
})().catch(error => { console.error(error); process.exitCode = 1; });'''
        result = subprocess.run(["node", "-e", node], input=dashboard._page("dashboard-test"),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_checkpoint_publish_is_explicit_validated_and_revision_protected(self):
        initialized = json.loads(self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot",
                                          "--compact-at", "95").stdout)
        snapshot = dashboard._checkpoint_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertTrue(snapshot["initialized"])
        draft_path = Path(initialized["draft_path"])
        original = draft_path.read_bytes()
        preview = ci.checkpoints().dashboard_preview(ci, self.root, self.gitdir, "codex", "pilot", CHECKPOINT)
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(draft_path.read_bytes(), original)
        saved = ci.checkpoints().dashboard_publish(
            ci, self.root, self.gitdir, "codex", "pilot", snapshot["revision"], CHECKPOINT)
        self.assertEqual(draft_path.read_text(), CHECKPOINT)
        published = ci.checkpoints().dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        generated = ci.checkpoints()._published_note(
            CHECKPOINT, ci.checkpoints()._identity(self.root, self.gitdir, "codex", "pilot"),
            published["published_at"])
        self.assertEqual(published["note_bytes"], len(generated.encode("utf-8")))
        state_path = ci.checkpoints()._state_path(self.gitdir, "codex", "pilot")
        state = ci.checkpoints()._json(state_path, ci)
        publication_path = Path(state["checkpoint_path"])
        transaction = ci.checkpoints()._dashboard_publication(
            ci, self.root, self.gitdir, "codex", "pilot", state)
        before_invalid = {path: path.read_bytes() if path.exists() else None
                          for path in (state_path, publication_path, Path(state["previous_path"]), draft_path)}
        with self.assertRaises(ValueError):
            ci.checkpoints().dashboard_publish(
                ci, self.root, self.gitdir, "codex", "pilot", saved["revision"], "invalid note")
        self.assertEqual({path: path.read_bytes() if path.exists() else None for path in before_invalid}, before_invalid)
        self.assertFalse(transaction.journal.exists())
        ci.atomic(draft_path, CHECKPOINT + "\nNewer working draft.\n")
        before_stale = {path: path.read_bytes() if path.exists() else None
                        for path in (state_path, publication_path, Path(state["previous_path"]), draft_path)}
        checkpoint_api = ci.checkpoints()
        with self.assertRaises(checkpoint_api.StaleDashboardRevision):
            checkpoint_api.dashboard_publish(
                ci, self.root, self.gitdir, "codex", "pilot", saved["revision"], CHECKPOINT)
        self.assertEqual({path: path.read_bytes() if path.exists() else None for path in before_stale}, before_stale)
        self.assertFalse(transaction.journal.exists())
        current = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        too_large = CHECKPOINT + "x" * (ci.checkpoints().NOTE_LIMIT + 10)
        refused = ci.checkpoints().dashboard_preview(ci, self.root, self.gitdir, "codex", "pilot", too_large)
        self.assertFalse(refused["ok"])
        with self.assertRaisesRegex(ValueError, "no larger than"):
            checkpoint_api.dashboard_publish(
                ci, self.root, self.gitdir, "codex", "pilot", current["revision"], too_large)
        self.assertEqual({path: path.read_bytes() if path.exists() else None for path in before_stale}, before_stale)
        self.assertFalse(transaction.journal.exists())

    def test_template_copy_save_conflict_refusal_safe_paths_and_instance_isolation(self):
        copied = dashboard._template_copy_default(ci, self.root, self.gitdir, "Fixture Default")
        self.assertEqual(copied["id"], "fixture-default")
        template_path = dashboard._template_path(self.gitdir, copied["id"])
        self.assertTrue(template_path.is_relative_to(self.gitdir / "context-injector" / "templates"))
        snapshot = dashboard._template_snapshot(ci, self.root, self.gitdir, copied["id"])
        self.assertEqual(snapshot["source"], str(template_path))
        self.assertEqual(snapshot["budgets"]["roles"]["orchestrator"]["bytes_used"],
                         snapshot["budgets"]["roles"]["orchestrator"]["header_bytes"] +
                         snapshot["budgets"]["roles"]["orchestrator"]["content_bytes"])
        changed = snapshot["text"].replace("# confirmation", "# confirmation\nInstance café template.", 1)
        preview = dashboard._template_preview(ci, self.root, self.gitdir, changed,
                                              source=template_path)
        self.assertTrue(preview["ok"], preview)
        saved = dashboard._template_publish(ci, self.root, self.gitdir, copied["id"],
                                            snapshot["revision"], changed)
        self.assertEqual(template_path.read_text(), changed)
        self.assertEqual(saved["bytes"], len(changed.encode("utf-8")))
        with self.assertRaises(dashboard.StaleDashboardRevision):
            dashboard._template_publish(ci, self.root, self.gitdir, copied["id"],
                                        snapshot["revision"], snapshot["text"])
        before = template_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "context must begin|missing section|invalid"):
            dashboard._template_publish(ci, self.root, self.gitdir, copied["id"],
                                        saved["revision"], "invalid template")
        self.assertEqual(template_path.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "no larger than"):
            dashboard._template_publish(ci, self.root, self.gitdir, copied["id"],
                                        saved["revision"], "x" * (ci.FILE_LIMIT + 1))
        self.assertEqual(template_path.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "identity is invalid"):
            dashboard._template_path(self.gitdir, "../../outside")
        outside = self.base / "outside.md"
        outside.write_text("outside owner data")
        config_path = dashboard._config_path(self.gitdir)
        config = ci.load(self.root, self.gitdir)[0]
        config["dashboard_templates"].append({"id": "unsafe-link", "label": "Unsafe link"})
        ci.atomic(config_path, json.dumps(config))
        unsafe_path = dashboard._template_path(self.gitdir, "unsafe-link")
        unsafe_path.parent.mkdir(parents=True, exist_ok=True)
        unsafe_path.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "symlinks"):
            dashboard._read_template(ci, self.gitdir, "unsafe-link")

        other = self.base / "other-repo"
        self._init_repo(other)
        other_gitdir = Path(subprocess.run(["git", "-C", str(other), "rev-parse", "--absolute-git-dir"],
                                           check=True, capture_output=True, text=True).stdout.strip())
        self.cli("init", "--default-role", "orchestrator", root=other)
        other_copy = dashboard._template_copy_default(ci, other, other_gitdir, "Other Instance")
        self.assertEqual(other_copy["id"], "other-instance")
        self.assertNotEqual(other_copy["source"], copied["source"])
        self.assertEqual(dashboard._templates(ci.load(self.root, self.gitdir)[0]),
                         [{"id": "fixture-default", "label": "Fixture Default"},
                          {"id": "unsafe-link", "label": "Unsafe link"}])
        self.assertEqual(dashboard._templates(ci.load(other, other_gitdir)[0]),
                         [{"id": "other-instance", "label": "Other Instance"}])

    def test_injection_uses_production_renderer_and_labels_event_dependent_recovery(self):
        self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot", "--compact-at", "95")
        snapshot = dashboard._injection_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        rendered = ci.render(self.root, "codex", "pilot", runtime_policy=ci.STRICT_RENDER_POLICY)
        self.assertEqual(snapshot["text"], rendered.text)
        self.assertIn("Use the installed PStack runtime and Poteto Mode.", snapshot["text"])
        self.assertFalse(snapshot["exact_current_state"])
        self.assertEqual(snapshot["sections"]["checkpoint"]["status"], "event_dependent")
        self.assertEqual(snapshot["sections"]["required_reads"]["status"], "none")
        self.assertIn("unavailable until the hook runs", snapshot["dynamic"])

        checkpoint_api = ci.checkpoints()
        checkpoint = checkpoint_api.dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        checkpoint_api.dashboard_publish(
            ci, self.root, self.gitdir, "codex", "pilot", checkpoint["revision"], CHECKPOINT)
        trace = self.base / "synthetic-session.jsonl"
        trace.write_text('{"type":"compacted"}\n')
        hook_text = checkpoint_api.event(ci, self.root, self.gitdir, "codex", {
            "hook_event_name": "SessionStart", "source": "compact", "session_id": "pilot",
            "cwd": str(self.root), "transcript_path": str(trace)})
        self.assertTrue(hook_text)
        current = checkpoint_api.dashboard_compaction_preview(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertEqual(current["status"], "current_recovery")
        composed = dashboard._injection_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertFalse(composed["exact_current_state"])
        self.assertTrue(composed["sections"]["checkpoint"]["persisted_recovery_included"])
        self.assertIn(current["text"], composed["text"])
        self.assertIn("A later compact SessionStart may advance", composed["dynamic"])
        self.assertIn("full SessionStart checkpoint addendum is event-dependent", composed["dynamic"])

    def test_dashboard_instance_config_rejects_duplicate_ids_roots_and_invalid_labels(self):
        other = self.base / "other-configured-worktree"
        self._init_repo(other)
        self.cli("init", "--default-role", "orchestrator", root=other)
        config_path = self.base / "invalid-dashboard-instance.json"

        def run_config(worktrees):
            config_path.write_text(json.dumps({"schema_version": 1, "worktrees": worktrees}))
            return subprocess.run([sys.executable, str(SCRIPT), "dashboard", "--config", str(config_path)],
                                  env=os.environ, capture_output=True, text=True, timeout=5)

        alpha = {"id": "alpha", "label": "Alpha", "path": str(self.root)}
        duplicate_id = run_config([alpha, {"id": "alpha", "label": "Other", "path": str(other)}])
        self.assertEqual(duplicate_id.returncode, 1)
        self.assertIn("IDs must be unique", duplicate_id.stderr)
        invalid_label = run_config([{**alpha, "label": " "}])
        self.assertEqual(invalid_label.returncode, 1)
        self.assertIn("label must be nonempty", invalid_label.stderr)
        oversized_label = run_config([{**alpha, "label": "x" * 161}])
        self.assertEqual(oversized_label.returncode, 1)
        self.assertIn("at most 160 UTF-8 bytes", oversized_label.stderr)
        duplicate_root = run_config([alpha, {"id": "beta", "label": "Beta", "path": str(self.root)}])
        self.assertEqual(duplicate_root.returncode, 1)
        self.assertIn("roots must be unique", duplicate_root.stderr)
        invalid_id = run_config([{**alpha, "id": "Alpha"}])
        self.assertEqual(invalid_id.returncode, 1)
        self.assertIn("lowercase stable identifier", invalid_id.stderr)
        missing_owner_identity = run_config([{**alpha, "owner": {"harness": "codex"}}])
        self.assertEqual(missing_owner_identity.returncode, 1)
        self.assertIn("exactly harness and session", missing_owner_identity.stderr)
        noncanonical_owner_identity = run_config([{**alpha, "owner": {"harness": "Codex", "session": "pilot"}}])
        self.assertEqual(noncanonical_owner_identity.returncode, 1)
        self.assertIn("canonical harness and session identity", noncanonical_owner_identity.stderr)
        null_owner_identity = run_config([{**alpha, "owner": None}])
        self.assertEqual(null_owner_identity.returncode, 1)
        self.assertIn("exactly harness and session", null_owner_identity.stderr)

    def test_two_worktree_http_routes_bind_same_session_id_to_configured_owner(self):
        roots = {"alpha": self.base / "alpha-worktree", "beta": self.base / "beta-worktree"}
        for worktree_id, root in roots.items():
            self._init_repo(root)
            self.cli("init", "--default-role", "orchestrator", root=root)
            context_path = root / ".context-injector" / "context.md"
            context_path.write_text(context_path.read_text().replace(
                "# orchestrator", "# orchestrator\n" + worktree_id.capitalize() + " owner context", 1))
            self.cli("enrollment-initialize", "--harness", "codex", "--session", "shared-owner",
                     root=root, owner_session="shared-owner")
        alpha_gitdir = Path(subprocess.run(
            ["git", "-C", str(roots["alpha"]), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip())
        beta_gitdir = Path(subprocess.run(
            ["git", "-C", str(roots["beta"]), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip())
        alpha_template = dashboard._template_copy_default(ci, roots["alpha"], alpha_gitdir, "Alpha Template")
        dashboard._template_copy_default(ci, roots["alpha"], alpha_gitdir, "Alpha Extra")
        beta_template = dashboard._template_copy_default(ci, roots["beta"], beta_gitdir, "Beta Template")
        for root in roots.values():
            self.cli("checkpoint-init", "--harness", "codex", "--session", "shared-owner",
                     "--compact-at", "95", root=root, owner_session="shared-owner")

        config_path = self.base / "dashboard-instance.json"
        config_path.write_text(json.dumps({"schema_version": 1, "worktrees": [
            {"id": "alpha", "label": "Alpha instance", "path": str(roots["alpha"])},
            {"id": "beta", "label": "Beta instance", "path": str(roots["beta"])},
        ]}))
        environment = {**os.environ, "CODEX_THREAD_ID": "shared-owner", "CLAUDE_SESSION_ID": ""}
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "dashboard", "--port", "0", "--config", str(config_path)],
            env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop_server():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdout.close()

        self.addCleanup(stop_server)
        line = process.stdout.readline()
        self.assertIn("Pattern Buffer dashboard: http://127.0.0.1:", line)
        url = line.split(": ", 1)[1].strip()
        parts = urllib.parse.urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        key = parts.fragment
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, data = self.http_json(opener, origin, "/api/state")
        self.assertEqual(status, 401)
        status, data = self.http_json(opener, origin, "/api/auth", "POST", {"key": key})
        self.assertEqual((status, data), (200, {"authenticated": True}))

        status, state = self.http_json(opener, origin, "/api/state")
        self.assertEqual(status, 200)
        status, refusal = self.http_json(
            opener, origin, "/api/owner?" + urllib.parse.urlencode({
                "worktree_id": str(roots["beta"]), "harness": "codex", "session": "shared-owner"}))
        self.assertEqual(status, 400)
        self.assertIn("configured dashboard worktree", refusal["error"])
        self.assertEqual([(item["worktree_id"], item["harness"], item["session"])
                          for item in state["owners"]], [
                              ("alpha", "codex", "shared-owner"),
                              ("beta", "codex", "shared-owner")])
        self.assertEqual([(item["id"], item["label"]) for item in state["worktrees"]], [
            ("alpha", "Alpha instance"), ("beta", "Beta instance")])
        self.assertEqual([item["id"] for item in state["worktrees"][0]["templates"]],
                         [alpha_template["id"], "alpha-extra"])
        self.assertEqual([item["id"] for item in state["worktrees"][1]["templates"]],
                         [beta_template["id"]])
        self.assertNotEqual(state["worktrees"][0]["templates"][0]["source"],
                            state["worktrees"][1]["templates"][0]["source"])

        def owner_path(worktree_id):
            return "/api/owner?" + urllib.parse.urlencode({
                "worktree_id": worktree_id, "harness": "codex", "session": "shared-owner"})

        status, alpha = self.http_json(opener, origin, owner_path("alpha"))
        self.assertEqual(status, 200)
        status, beta = self.http_json(opener, origin, owner_path("beta"))
        self.assertEqual(status, 200)
        self.assertIn("Alpha owner context", alpha["context"]["text"])
        self.assertIn("Beta owner context", beta["context"]["text"])
        self.assertNotIn("Beta owner context", alpha["context"]["text"])
        self.assertEqual(alpha["context"]["owner"]["source"],
                         str(roots["alpha"] / ".context-injector/sessions/codex-shared-owner.md"))
        self.assertEqual(beta["context"]["owner"]["source"],
                         str(roots["beta"] / ".context-injector/sessions/codex-shared-owner.md"))
        self.assertTrue(alpha["checkpoint"]["initialized"])
        self.assertTrue(beta["checkpoint"]["initialized"])
        for owner in (alpha, beta):
            checkpoint = owner["checkpoint"]
            self.assertEqual(checkpoint["note_limit_bytes"], ci.checkpoints().NOTE_LIMIT)
            self.assertEqual(checkpoint["note_remaining_bytes"],
                             checkpoint["note_limit_bytes"] - checkpoint["note_bytes"])
        self.assertEqual(alpha["injection"]["owner"]["worktree_label"], "Alpha instance")
        self.assertEqual(beta["injection"]["owner"]["worktree_label"], "Beta instance")
        for worktree_id, owner in (("alpha", alpha), ("beta", beta)):
            status, injection = self.http_json(
                opener, origin, "/api/injection?" + urllib.parse.urlencode({
                    "worktree_id": worktree_id, "harness": "codex", "session": "shared-owner"}))
            self.assertEqual(status, 200)
            self.assertEqual(injection["owner"]["worktree_id"], worktree_id)
            self.assertIn(worktree_id.capitalize() + " owner context", injection["text"])
            self.assertIn(owner["context"]["owner"]["source"], injection["text"])

        context_text = alpha["context"]["text"].replace(
            "Alpha owner context", "Alpha owner context edited through HTTP")
        context_body = {"worktree_id": "alpha", "harness": "codex", "session": "shared-owner",
                        "text": context_text}
        status, preview = self.http_json(opener, origin, "/api/context/preview", "POST", context_body)
        self.assertEqual(status, 200)
        self.assertTrue(preview["ok"], preview)
        publish_body = {**context_body, "enrollment_id": alpha["context"]["owner"]["enrollment_id"],
                        "revision": alpha["context"]["revision"]}
        status, saved_context = self.http_json(opener, origin, "/api/context/publish", "POST", publish_body)
        self.assertEqual(status, 200)
        self.assertTrue(saved_context["saved"])
        alpha_source = Path(alpha["context"]["owner"]["source"])
        beta_source = Path(beta["context"]["owner"]["source"])
        self.assertEqual(alpha_source.read_text(), context_text)
        beta_original = beta_source.read_text()
        self.assertEqual(beta_source.read_text(), beta_original)

        wrong_scope = {**publish_body, "worktree_id": "beta"}
        status, failure = self.http_json(opener, origin, "/api/context/publish", "POST", wrong_scope)
        self.assertEqual(status, 409, failure)
        self.assertEqual(beta_source.read_text(), beta_original)
        oversized = context_text + "x" * (ci.FILE_LIMIT + 1)
        status, preview = self.http_json(opener, origin, "/api/context/preview", "POST",
                                         {**context_body, "text": oversized})
        self.assertEqual(status, 200)
        self.assertFalse(preview["ok"])
        status, failure = self.http_json(opener, origin, "/api/context/publish", "POST",
                                         {**publish_body, "revision": saved_context["revision"],
                                          "text": oversized})
        self.assertEqual(status, 400, failure)
        self.assertEqual(alpha_source.read_text(), context_text)
        newer_text = context_text.replace("edited through HTTP", "newer saved revision")
        status, newer_save = self.http_json(
            opener, origin, "/api/context/publish", "POST",
            {**publish_body, "revision": saved_context["revision"], "text": newer_text})
        self.assertEqual(status, 200)
        self.assertTrue(newer_save["saved"])
        status, failure = self.http_json(opener, origin, "/api/context/publish", "POST",
                                         {**publish_body, "revision": saved_context["revision"],
                                          "text": alpha["context"]["text"]})
        self.assertEqual(status, 409, failure)
        self.assertEqual(alpha_source.read_text(), newer_text)

        checkpoint_body = {"worktree_id": "alpha", "harness": "codex", "session": "shared-owner",
                           "text": CHECKPOINT}
        status, checkpoint = self.http_json(opener, origin, owner_path("alpha"))
        self.assertEqual(status, 200)
        checkpoint_body["revision"] = checkpoint["checkpoint"]["revision"]
        status, checkpoint_saved = self.http_json(
            opener, origin, "/api/checkpoint/publish", "POST", checkpoint_body)
        self.assertEqual(status, 200)
        self.assertTrue(checkpoint_saved["saved"])
        status, reopened = self.http_json(opener, origin, owner_path("alpha"))
        self.assertEqual(status, 200)
        self.assertEqual(reopened["checkpoint"]["text"], CHECKPOINT)

        template_path = "/api/template?" + urllib.parse.urlencode({
            "worktree_id": "alpha", "id": alpha_template["id"]})
        status, template = self.http_json(opener, origin, template_path)
        self.assertEqual(status, 200)
        self.assertEqual(template["worktree_label"], "Alpha instance")
        self.assertEqual(template["source"], alpha_template["source"])
        template_text = template["text"].replace(
            "# confirmation", "# confirmation\nAlpha template edited through HTTP", 1)
        template_body = {"worktree_id": "alpha", "id": template["id"],
                         "revision": template["revision"], "text": template_text}
        status, template_preview = self.http_json(
            opener, origin, "/api/template/preview", "POST", template_body)
        self.assertEqual(status, 200)
        self.assertTrue(template_preview["ok"], template_preview)
        self.assertIn("roles", template_preview["budgets"])
        status, template_saved = self.http_json(
            opener, origin, "/api/template/publish", "POST", template_body)
        self.assertEqual(status, 200)
        self.assertTrue(template_saved["saved"])
        status, failure = self.http_json(
            opener, origin, "/api/template/publish", "POST", template_body)
        self.assertEqual(status, 409, failure)
        self.assertEqual(Path(template["source"]).read_text(), template_text)
        self.assertEqual(Path(beta_template["source"]).read_text(), beta_template["text"])
        status, failure = self.http_json(
            opener, origin, "/api/template?" + urllib.parse.urlencode({
                "worktree_id": "beta", "id": alpha_template["id"]}))
        self.assertEqual(status, 400, failure)
        status, copied = self.http_json(
            opener, origin, "/api/template/copy", "POST",
            {"worktree_id": "beta", "label": "Browser Copy"})
        self.assertEqual(status, 200)
        self.assertEqual(copied["worktree_id"], "beta")
        self.assertEqual(copied["worktree_label"], "Beta instance")
        self.assertEqual(copied["text"], ci.compose_template())
        self.assertEqual(copied["source"], str(beta_gitdir / "context-injector/templates/browser-copy.md"))
        self.assertEqual(Path(copied["source"]).read_text(), ci.compose_template())


if __name__ == "__main__":
    unittest.main()
