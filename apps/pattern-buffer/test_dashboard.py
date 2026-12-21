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
                                                    "CODEX_THREAD_ID": "pilot", "CLAUDE_SESSION_ID": ""})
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

    def test_checkpoint_publish_is_explicit_validated_and_revision_protected(self):
        initialized = json.loads(self.cli("checkpoint-init", "--harness", "codex", "--session", "pilot",
                                          "--compact-at", "95").stdout)
        snapshot = dashboard._checkpoint_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        self.assertTrue(snapshot["initialized"])
        note_path = Path(initialized["draft_path"])
        original = note_path.read_bytes()
        preview = ci.checkpoints().dashboard_preview(ci, self.root, self.gitdir, "codex", "pilot", CHECKPOINT)
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(note_path.read_bytes(), original)
        saved = ci.checkpoints().dashboard_publish(
            ci, self.root, self.gitdir, "codex", "pilot", snapshot["revision"], CHECKPOINT)
        self.assertEqual(note_path.read_text(), CHECKPOINT)
        published = ci.checkpoints().dashboard_snapshot(ci, self.root, self.gitdir, "codex", "pilot")
        generated = ci.checkpoints()._published_note(
            CHECKPOINT, ci.checkpoints()._identity(self.root, self.gitdir, "codex", "pilot"),
            published["published_at"])
        self.assertEqual(published["note_bytes"], len(generated.encode("utf-8")))
        with self.assertRaises(ValueError):
            ci.checkpoints().dashboard_publish(
                ci, self.root, self.gitdir, "codex", "pilot", saved["revision"], "invalid note")
        self.assertEqual(note_path.read_text(), CHECKPOINT)
        ci.atomic(note_path, CHECKPOINT + "\nNewer working draft.\n")
        checkpoint_api = ci.checkpoints()
        with self.assertRaises(checkpoint_api.StaleDashboardRevision):
            checkpoint_api.dashboard_publish(
                ci, self.root, self.gitdir, "codex", "pilot", saved["revision"], CHECKPOINT)
        self.assertIn("Newer working draft", note_path.read_text())
        too_large = CHECKPOINT + "x" * (ci.checkpoints().NOTE_LIMIT + 10)
        refused = ci.checkpoints().dashboard_preview(ci, self.root, self.gitdir, "codex", "pilot", too_large)
        self.assertFalse(refused["ok"])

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
        self.cli("checkpoint-init", "--harness", "codex", "--session", "shared-owner",
                 "--compact-at", "95", root=roots["alpha"], owner_session="shared-owner")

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
        self.assertTrue(alpha["checkpoint"]["initialized"])
        self.assertFalse(beta["checkpoint"]["initialized"])
        self.assertEqual(alpha["context"]["owner"]["source"],
                         str(roots["alpha"] / ".context-injector/sessions/codex-shared-owner.md"))
        self.assertEqual(beta["context"]["owner"]["source"],
                         str(roots["beta"] / ".context-injector/sessions/codex-shared-owner.md"))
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
