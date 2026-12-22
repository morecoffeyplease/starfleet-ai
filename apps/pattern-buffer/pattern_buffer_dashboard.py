"""Private loopback editor for exact Pattern Buffer orchestrator context."""
from __future__ import annotations

import hashlib
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import socketserver
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

TEMPLATE_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
WORKTREE_ID = re.compile(r"[a-z][a-z0-9._-]{0,63}\Z")
MAX_TEMPLATES = 64
MAX_WORKTREES = 64
MAX_LABEL_BYTES = 160
API_BODY_LIMIT = 48 * 1024
INSTANCE_CONFIG_LIMIT = 64 * 1024


class StaleDashboardRevision(ValueError):
    """A template changed after the editor loaded it."""


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _templates(config):
    entries = config.get("dashboard_templates", [])
    if not isinstance(entries, list) or len(entries) > MAX_TEMPLATES:
        raise ValueError("dashboard_templates must be a list with at most 64 entries")
    result = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("dashboard template registration is invalid")
        template_id, label = entry.get("id"), entry.get("label")
        if (not isinstance(template_id, str) or not TEMPLATE_ID.fullmatch(template_id)
                or template_id in seen):
            raise ValueError("dashboard template ID is invalid or duplicated")
        if (not isinstance(label, str) or not label.strip() or
                len(label.encode("utf-8")) > MAX_LABEL_BYTES):
            raise ValueError("dashboard template label must be nonempty and at most 160 UTF-8 bytes")
        seen.add(template_id)
        result.append({"id": template_id, "label": label.strip()})
    return result


def _instance_worktrees(ci, root, gitdir, config_file=None):
    if config_file is None:
        configured = [{"id": "default", "label": root.name or "Default worktree", "path": str(root)}]
    else:
        path = Path(config_file).expanduser()
        if not path.is_absolute():
            raise ValueError("dashboard instance config path must be absolute")
        try:
            info = path.lstat()
            if path.is_symlink() or not path.is_file() or info.st_size > INSTANCE_CONFIG_LIMIT:
                raise ValueError("dashboard instance config must be a regular file no larger than 65536 bytes")
            data = path.read_bytes()
            if len(data) > INSTANCE_CONFIG_LIMIT:
                raise ValueError("dashboard instance config must be a regular file no larger than 65536 bytes")
            raw = json.loads(data.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(f"dashboard instance config could not be read: {error}") from error
        if (not isinstance(raw, dict) or set(raw) != {"schema_version", "worktrees"}
                or raw.get("schema_version") != 1):
            raise ValueError("dashboard instance config must contain schema_version 1 and worktrees")
        configured = raw.get("worktrees")
        if not isinstance(configured, list) or not configured or len(configured) > MAX_WORKTREES:
            raise ValueError("dashboard instance config must list between 1 and 64 worktrees")

    result = {}
    seen_paths = set()
    for item in configured:
        if (not isinstance(item, dict)
                or set(item) not in ({"id", "label", "path"}, {"id", "label", "path", "owner"})):
            raise ValueError("each dashboard worktree must contain id, label, path, and an optional owner")
        worktree_id, label, value = item.get("id"), item.get("label"), item.get("path")
        if not isinstance(worktree_id, str) or not WORKTREE_ID.fullmatch(worktree_id):
            raise ValueError("dashboard worktree ID must be a lowercase stable identifier")
        if worktree_id in result:
            raise ValueError("dashboard worktree IDs must be unique")
        if not isinstance(label, str):
            raise ValueError("dashboard worktree label must be nonempty and at most 160 UTF-8 bytes")
        try:
            label_bytes = len(label.encode("utf-8"))
        except UnicodeError as error:
            raise ValueError("dashboard worktree label must be valid UTF-8") from error
        if (not label.strip() or label_bytes > MAX_LABEL_BYTES
                or any(ord(character) < 32 or ord(character) == 127 for character in label)):
            raise ValueError("dashboard worktree label must be nonempty and at most 160 UTF-8 bytes")
        if not isinstance(value, str) or not value:
            raise ValueError("dashboard worktree path must be an absolute canonical worktree root")
        candidate = Path(value)
        if not candidate.is_absolute():
            raise ValueError("dashboard worktree path must be an absolute canonical worktree root")
        try:
            canonical = candidate.resolve(strict=True)
            configured_root, configured_gitdir = ci.checkout(canonical)
        except (OSError, ValueError, TypeError) as error:
            raise ValueError(f"dashboard worktree {worktree_id} is unavailable: {error}") from error
        if candidate != canonical or configured_root != canonical:
            raise ValueError("dashboard worktree path must name its canonical Git worktree root")
        identity = (str(configured_root), str(configured_gitdir))
        if identity in seen_paths:
            raise ValueError("dashboard worktree roots must be unique")
        ci.load(configured_root, configured_gitdir)
        owner = (_configured_owner(ci, configured_root, item["owner"])
                 if "owner" in item else None)
        seen_paths.add(identity)
        result[worktree_id] = {"id": worktree_id, "label": label.strip(),
                               "root": configured_root, "gitdir": configured_gitdir,
                               "owner": owner}
    return result


def _configured_owner(ci, root, value):
    if not isinstance(value, dict) or set(value) != {"harness", "session"}:
        raise ValueError("dashboard owner must contain exactly harness and session")
    sessions = ci.auxiliary("sessions")
    identity = sessions._identity(root, value.get("harness"), value.get("session"))
    if (identity["harness"] != value["harness"]
            or identity["session_id"] != value["session"]):
        raise ValueError("dashboard owner must use a canonical harness and session identity")
    return {"harness": identity["harness"], "session": identity["session_id"]}


def _revalidate_worktree(ci, root, gitdir):
    current_root, current_gitdir = ci.checkout(root)
    if current_root != root or current_gitdir != gitdir:
        raise ValueError("configured worktree root or Git directory changed; restart the dashboard")
    return ci.load(root, gitdir)


def _configured_worktree(ci, worktrees, worktree_id):
    if not isinstance(worktree_id, str) or worktree_id not in worktrees:
        raise ValueError("select a configured dashboard worktree")
    entry = worktrees[worktree_id]
    _revalidate_worktree(ci, entry["root"], entry["gitdir"])
    return entry


def _template_inventory(ci, entry):
    config, _source = ci.load(entry["root"], entry["gitdir"])
    return [{"id": item["id"], "label": item["label"], "worktree_id": entry["id"],
             "worktree_label": entry["label"],
             "source": str(_template_path(entry["gitdir"], item["id"]))}
            for item in _templates(config)]


def _state_snapshot(ci, worktrees):
    owners = []
    owner_errors = []
    instances = []
    for worktree_id in worktrees:
        entry = _configured_worktree(ci, worktrees, worktree_id)
        templates = _template_inventory(ci, entry)
        listed_owners, blocked_owners = _owner_listing(
            ci, entry["root"], entry["gitdir"], entry["owner"])
        for owner in listed_owners:
            owners.append({**owner, "worktree_id": worktree_id,
                           "worktree_label": entry["label"]})
        for owner in blocked_owners:
            owner_errors.append({**owner, "worktree_id": worktree_id,
                                 "worktree_label": entry["label"]})
        instances.append({"id": worktree_id, "label": entry["label"],
                          "path": str(entry["root"]), "templates": templates})
    return {"worktrees": instances,
            "owners": sorted(owners, key=lambda item: (item["worktree_id"], item["harness"], item["session"])),
            "owner_errors": sorted(owner_errors,
                                   key=lambda item: (item["worktree_id"], item["harness"], item["session"])),
            "checkpoint_limit_bytes": ci.checkpoints().NOTE_LIMIT,
            "context_file_limit_bytes": ci.FILE_LIMIT,
            "template_file_limit_bytes": ci.FILE_LIMIT}


def _selected_worktree(ci, worktrees, data):
    return _configured_worktree(ci, worktrees, data.get("worktree_id"))


def _query_value(query, name, default=""):
    values = query.get(name)
    if values is None:
        return default
    if len(values) != 1:
        raise ValueError(f"{name} must be supplied once")
    return values[0]


def _config_path(gitdir):
    return gitdir / "context-injector" / "config.json"


def _template_path(gitdir, template_id):
    if not isinstance(template_id, str) or not TEMPLATE_ID.fullmatch(template_id):
        raise ValueError("template identity is invalid")
    return gitdir / "context-injector" / "templates" / (template_id + ".md")


def _template_lock_path(path):
    return path.with_suffix(path.suffix + ".lock")


def _check_template_path(ci, path, *, missing_ok=False):
    checkpoint = ci.checkpoints()
    checkpoint._check_path(path, missing_ok=missing_ok)


def _read_template(ci, gitdir, template_id):
    path = _template_path(gitdir, template_id)
    _check_template_path(ci, path)
    text = ci.bounded(path, ci.FILE_LIMIT)
    return text, _digest(text.encode("utf-8")), path


def _owner_listing(ci, root, gitdir, configured_owner=None):
    store = ci.auxiliary("sessions")
    result = []
    errors = []
    bindings, blocked = store.dashboard_orchestrator_holders(root, gitdir, configured_owner)
    for binding in bindings:
        result.append({"harness": binding.harness, "session": binding.session_id,
                       "role": binding.role, "enrollment_id": binding.enrollment_id,
                       "worktree": str(root), "source": binding.path,
                       "revision": binding.source_sha256, "file_status": binding.file_status})
    for item in blocked:
        errors.append({"enrollment_id": item["enrollment_id"], "harness": item["harness"],
                       "session": item["session_id"], "error": item["error"]})
    if configured_owner is not None:
        matched = any(item["harness"] == configured_owner["harness"]
                      and item["session"] == configured_owner["session"]
                      for item in result + errors)
        if not matched:
            errors.append({"enrollment_id": None, "harness": configured_owner["harness"],
                           "session": configured_owner["session"],
                           "error": "configured orchestrator is no longer active; no other session is selected"})
    return (sorted(result, key=lambda item: (item["harness"], item["session"])),
            sorted(errors, key=lambda item: (item["harness"], item["session"])))


def _owner_list(ci, root, gitdir, configured_owner=None):
    return _owner_listing(ci, root, gitdir, configured_owner)[0]


def _select_owner(ci, root, gitdir, harness, session, configured_owner=None):
    if not isinstance(harness, str) or not isinstance(session, str):
        raise ValueError("select an exact active orchestrator session")
    if (configured_owner is not None
            and (harness != configured_owner["harness"] or session != configured_owner["session"])):
        raise ValueError("request does not match the configured orchestrator")
    owners, errors = _owner_listing(ci, root, gitdir, configured_owner)
    blocked = next((item for item in errors
                    if item["harness"] == harness and item["session"] == session), None)
    if blocked is not None:
        raise ValueError(f"selected orchestrator is unavailable: {blocked['error']}")
    matches = [owner for owner in owners
               if owner["harness"] == harness and owner["session"] == session]
    if len(matches) != 1:
        raise ValueError("the selected orchestrator is no longer active; reload the dashboard")
    binding = ci.auxiliary("sessions").lookup_readonly(root, gitdir, harness, session)
    return matches[0], binding


def _context_snapshot(ci, root, gitdir, harness, session, configured_owner=None):
    owner, binding = _select_owner(ci, root, gitdir, harness, session, configured_owner)
    text = ci.auxiliary("sessions")._source(binding.path)[1]
    current_digest = _digest(text.encode("utf-8"))
    try:
        budgets = ci.standing_context_budgets(
            root, Path(binding.path), harness, session, "", "session enrollment",
            ci.sections_text(text), required_role=binding.role)
        budget_error = None
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        budgets = None
        budget_error = str(error)
    return {"owner": owner, "text": text, "revision": binding.source_sha256,
            "current_digest": current_digest, "bytes": len(text.encode("utf-8")),
            "file_limit_bytes": ci.FILE_LIMIT, "budgets": budgets,
            "budget_error": budget_error,
            "source_matches_registry": binding.file_status == "valid" and current_digest == binding.source_sha256}


def _context_preview(ci, root, gitdir, harness, session, text, configured_owner=None):
    _owner, binding = _select_owner(ci, root, gitdir, harness, session, configured_owner)
    try:
        used = len(text.encode("utf-8")) if isinstance(text, str) else 0
    except UnicodeError:
        used = 0
    try:
        validator = ci.context_validator(root, harness, session)
        validator(text, binding.path, binding.role)
        return {"ok": True, "bytes": used, "file_limit_bytes": ci.FILE_LIMIT,
                "budgets": validator.last_report}
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        validator = ci.context_validator(root, harness, session)
        try:
            content = ci.sections_text(text)
            report = ci.standing_context_budgets(root, Path(binding.path), harness, session,
                                                 "", "session enrollment", content,
                                                 required_role=binding.role)
        except (OSError, ValueError, TypeError, UnicodeError):
            report = None
        return {"ok": False, "error": str(error), "bytes": used,
                "file_limit_bytes": ci.FILE_LIMIT, "budgets": report}


def _template_preview(ci, root, gitdir, text, selected=None, source=None):
    try:
        budgets = _validate_template(ci, root, gitdir, text, selected, source=source)
        used = len(text.encode("utf-8"))
        return {"ok": True, "bytes": used, "file_limit_bytes": ci.FILE_LIMIT, "budgets": budgets}
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        try:
            used = len(text.encode("utf-8")) if isinstance(text, str) else 0
        except UnicodeError:
            used = 0
        try:
            budgets = _template_budget(ci, root, gitdir, text, selected, source=source)
        except (OSError, ValueError, TypeError, UnicodeError):
            budgets = None
        return {"ok": False, "error": str(error), "bytes": used,
                "file_limit_bytes": ci.FILE_LIMIT, "budgets": budgets}


def _checkpoint_snapshot(ci, root, gitdir, harness, session):
    return ci.checkpoints().dashboard_snapshot(ci, root, gitdir, harness, session)


def _template_budget(ci, root, gitdir, text, selected=None, source=None):
    if selected:
        harness, session = selected["harness"], selected["session"]
        basis = f"exact session {harness}/{session}"
    else:
        harness, session = "codex", "dashboard-template-preview"
        basis = "validation placeholder session"
    content = ci.sections_text(text)
    source = Path(source) if source is not None else _template_path(gitdir, "preview")
    report = ci.standing_context_budgets(root, source, harness, session, "",
                                         "instance template preview", content)
    report["session_basis"] = basis
    return report


def _template_snapshot(ci, root, gitdir, template_id, selected=None):
    config, _source = ci.load(root, gitdir)
    registered = next((item for item in _templates(config) if item["id"] == template_id), None)
    if registered is None:
        raise ValueError("template is not registered to this worktree")
    text, revision, path = _read_template(ci, gitdir, template_id)
    try:
        budgets = _template_budget(ci, root, gitdir, text, selected, source=path)
        validation_error = None
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        budgets = None
        validation_error = str(error)
    return {"id": registered["id"], "label": registered["label"], "text": text,
            "revision": revision, "bytes": len(text.encode("utf-8")),
            "file_limit_bytes": ci.FILE_LIMIT, "source": str(path),
            "budgets": budgets, "validation_error": validation_error}


def _validate_template(ci, root, gitdir, text, selected=None, source=None):
    if not isinstance(text, str):
        raise ValueError("template must be Markdown text")
    data = text.encode("utf-8")
    if not data or b"\0" in data or len(data) > ci.FILE_LIMIT:
        raise ValueError(f"template must be nonempty UTF-8 Markdown no larger than {ci.FILE_LIMIT} bytes")
    budgets = _template_budget(ci, root, gitdir, text, selected, source=source)
    failures = [f"{role}: {budget.get('detail', 'rendering failed')}"
                for role, budget in budgets["roles"].items() if not budget.get("ok", False)]
    if failures:
        raise ValueError("template role budget validation failed: " + "; ".join(failures))
    return budgets


def _template_publish(ci, root, gitdir, template_id, expected_revision, text, selected=None):
    if not isinstance(expected_revision, str) or re.fullmatch(r"[0-9a-f]{64}", expected_revision) is None:
        raise ValueError("template revision is invalid")
    data = text.encode("utf-8") if isinstance(text, str) else b""
    path = _template_path(gitdir, template_id)
    with ci.locked(_template_lock_path(path)):
        config, _source = _revalidate_worktree(ci, root, gitdir)
        if not any(item["id"] == template_id for item in _templates(config)):
            raise StaleDashboardRevision("template registration changed; reload the dashboard")
        checkpoint = ci.checkpoints()
        checkpoint._ensure_directory_chain(path.parent)
        _check_template_path(ci, path)
        current = path.read_bytes()
        if _digest(current) != expected_revision:
            raise StaleDashboardRevision("template changed after it was opened; reload before saving")
        budgets = _validate_template(ci, root, gitdir, text, selected, source=path)
        ci.atomic(path, data.decode("utf-8"))
        return {"saved": True, "revision": _digest(data), "bytes": len(data),
                "file_limit_bytes": ci.FILE_LIMIT, "budgets": budgets}


def _template_copy_default(ci, root, gitdir, label, selected=None):
    if not isinstance(label, str) or not label.strip() or len(label.encode("utf-8")) > MAX_LABEL_BYTES:
        raise ValueError("template label must be nonempty and at most 160 UTF-8 bytes")
    label = label.strip()
    text = ci.compose_template()
    slug = re.sub(r"[^a-z0-9]+", "-", label.casefold()).strip("-")[:48] or "template"
    config_path = _config_path(gitdir)
    with ci.locked(config_path.with_suffix(".lock")):
        config, _source = _revalidate_worktree(ci, root, gitdir)
        entries = _templates(config)
        if len(entries) >= MAX_TEMPLATES:
            raise ValueError("worktree already has the maximum number of dashboard templates")
        used = {item["id"] for item in entries}
        template_id = slug
        suffix = 2
        while template_id in used:
            template_id = f"{slug[:58]}-{suffix}"
            suffix += 1
        checkpoint = ci.checkpoints()
        template_root = _template_path(gitdir, template_id).parent
        checkpoint._ensure_directory_chain(template_root)
        while True:
            path = _template_path(gitdir, template_id)
            if template_id not in used and not path.exists() and not path.is_symlink():
                _check_template_path(ci, path, missing_ok=True)
                break
            template_id = f"{slug[:58]}-{suffix}"
            suffix += 1
        budgets = _validate_template(ci, root, gitdir, text, selected, source=path)
        ci.atomic(path, text)
        config["dashboard_templates"] = [*entries, {"id": template_id, "label": label}]
        ci.atomic(config_path, json.dumps(config, ensure_ascii=False, indent=2) + "\n")
        return {"id": template_id, "label": label, "text": text,
                "revision": _digest(text.encode("utf-8")), "bytes": len(text.encode("utf-8")),
                "file_limit_bytes": ci.FILE_LIMIT, "source": str(path), "budgets": budgets}


def _session_start_render_policy(ci, gitdir, harness, session):
    path = ci.state_path(gitdir, harness, session)
    if not path.exists() and not path.is_symlink():
        return ci.ORDINARY_WORKTREE_RENDER_POLICY
    saved = json.loads(ci.bounded(path, ci.FILE_LIMIT))
    dispatched = isinstance(saved, dict) and bool(saved.get("task_id"))
    return ci.STRICT_RENDER_POLICY if dispatched else ci.ORDINARY_WORKTREE_RENDER_POLICY


def _injection_snapshot(ci, root, gitdir, harness, session, configured_owner=None):
    owner, _binding = _select_owner(ci, root, gitdir, harness, session, configured_owner)
    required_reads = ci.auxiliary("required_reads")
    notice = ""
    required_status = "none"
    required_detail = None
    required_error = None
    try:
        required = required_reads.load_list(gitdir)
        if required is not None:
            config, _source = ci.load(root, gitdir)
            role, _origin, _saved = ci.resolve_role(root, gitdir, config, harness, session)
            report = required_reads.status(ci, root, gitdir, harness, session, role,
                                           required_list=required)
            if report and report.get("integrity_errors"):
                required_status = "unavailable"
                required_error = "; ".join(report["integrity_errors"])
            elif required.entries:
                required_status = "event_dependent"
                required_detail = ("Compaction resets required-read receipts before the next SessionStart notice, "
                                   "so persisted current receipts cannot predict that composition.")
                if report and report.get("pending_read_count", 0) > 0:
                    notice = required_reads.session_start_notice(ci, root, gitdir, harness, session)
                if report and report.get("pending_read_count", 0) > 0 and not notice:
                    required_status = "unavailable"
                    required_error = "pending required reads exist, but the SessionStart notice could not be read"
    except (OSError, ValueError, TypeError, UnicodeError, KeyError) as error:
        required_status = "unavailable"
        required_error = str(error)
    try:
        render_policy = _session_start_render_policy(ci, gitdir, harness, session)
        rendered = ci.render(root, harness, session, runtime_policy=render_policy)
        checkpoint = ci.checkpoints().dashboard_compaction_preview(ci, root, gitdir, harness, session)
        extra_parts = [part for part in (checkpoint.get("text"), notice) if part]
        composed = ci.finalize_rendered_context(rendered, "\n\n".join(extra_parts))
    except (OSError, ValueError, TypeError, UnicodeError, KeyError) as error:
        return {"owner": owner, "text": "", "bytes": 0, "injection_limit_bytes": ci.INJECTION_LIMIT,
                "exact_current_state": False, "failure_kind": "unavailable",
                "sections": {"standing_and_task": {"status": "unavailable", "source": "production renderer"},
                             "required_reads": {"status": required_status, "detail": required_error},
                             "checkpoint": {"status": "unavailable"}},
                "dynamic": "Current production injection could not be composed: " + str(error)}
    checkpoint_status = checkpoint["status"]
    checkpoint_exact = checkpoint.get("exact", False) and checkpoint_status in ("not_initialized", "disabled")
    labels = {
        "standing_and_task": {"status": "current", "source": "production renderer",
                              "runtime_policy": render_policy},
        "required_reads": {"status": required_status, "source": "read-only session-start status",
                           "detail": required_error or required_detail},
        "checkpoint": {"status": checkpoint_status, "exact": checkpoint_exact,
                       "persisted_recovery_included": checkpoint_status == "current_recovery"},
    }
    dynamic = checkpoint.get("dynamic")
    if checkpoint_status in ("current_recovery", "event_dependent"):
        checkpoint_detail = ("The full SessionStart checkpoint addendum is event-dependent and is not generated here. "
                             "It reads native transcript provenance and may update checkpoint recovery state; "
                             "this dashboard does not run the hook. The checkpoint editor shows the current note and draft separately.")
        dynamic = " ".join(part for part in (dynamic, checkpoint_detail) if part)
    if required_status == "unavailable":
        dynamic = " ".join(part for part in (dynamic,
                          "Required-read SessionStart guidance is unavailable: " + str(required_error)) if part)
    elif required_status == "event_dependent":
        dynamic = " ".join(part for part in (dynamic, required_detail) if part)
    return {"owner": owner, "text": composed.text, "bytes": len(composed.text.encode("utf-8")),
            "injection_limit_bytes": ci.INJECTION_LIMIT,
            "exact_current_state": checkpoint_exact and required_status == "none",
            "failure_kind": composed.failure_kind, "sections": labels,
            "dynamic": dynamic, "note_warning": checkpoint.get("note_warning")}


def _owner_response(ci, root, gitdir, harness, session, configured_owner=None):
    _select_owner(ci, root, gitdir, harness, session, configured_owner)
    try:
        checkpoint = _checkpoint_snapshot(ci, root, gitdir, harness, session)
    except (OSError, ValueError, TypeError, UnicodeError, KeyError) as error:
        checkpoint = {"initialized": False, "warning": str(error), "note_limit_bytes": ci.checkpoints().NOTE_LIMIT}
    return {"context": _context_snapshot(ci, root, gitdir, harness, session, configured_owner),
            "checkpoint": checkpoint,
            "injection": _injection_snapshot(ci, root, gitdir, harness, session, configured_owner)}


def _page(nonce):
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pattern Buffer dashboard</title>
<style nonce="{nonce}">
:root {{ color-scheme: light dark; font: 16px/1.5 system-ui, sans-serif; }}
body {{ max-width: 1120px; margin: 0 auto; padding: 1.25rem; }}
h1 {{ margin-bottom: .2rem; }} .muted {{ color: #68717d; }}
nav {{ display:flex; flex-wrap:wrap; gap:.5rem; margin:1.2rem 0; }}
button,select,input,textarea {{ font:inherit; }} button {{ padding:.45rem .8rem; cursor:pointer; }}
button[aria-current="page"] {{ font-weight:700; outline:2px solid #3978d4; }}
label {{ display:block; margin:.6rem 0 .25rem; font-weight:650; }}
select,input {{ max-width:100%; padding:.35rem; }}
textarea,pre {{ box-sizing:border-box; width:100%; min-height:16rem; padding:.8rem; border:1px solid #8888; border-radius:.35rem; font: .92rem/1.5 ui-monospace,monospace; tab-size:2; }}
pre {{ white-space:pre-wrap; overflow-wrap:anywhere; }}
.row {{ display:flex; flex-wrap:wrap; align-items:center; gap:.6rem; }}
.status {{ min-height:1.5rem; }} .error {{ color:#bd3030; }} .ok {{ color:#23713e; }}
.panel {{ border-top:1px solid #8885; padding-top:1rem; }} [hidden] {{ display:none!important; }}
code {{ overflow-wrap:anywhere; }} .budget {{ margin:.45rem 0; }} .details {{ border:1px solid #8885; padding:.65rem; border-radius:.35rem; }}
</style></head><body>
<h1>Pattern Buffer dashboard</h1>
<p class="muted">Private local editor for configured worktrees. Saves publish only after validation and a matching revision check.</p>
<p id="instance-summary" class="muted">Loading configured worktrees and active orchestrators…</p>
<label for="owner">Active orchestrator across configured worktrees</label><div class="row"><select id="owner"><option value="">Loading active sessions…</option></select><button id="owner-reload" type="button" disabled>Reload selected owner</button></div>
<nav aria-label="Dashboard sections"><button type="button" data-tab="context" aria-current="page">Session context</button><button type="button" data-tab="templates">Instance templates</button><button type="button" data-tab="injection">Post-compaction injection</button></nav>
<main>
<section class="panel" id="context-panel"><h2>Standing context</h2><p id="context-source" class="muted"></p><label for="context-editor">Markdown</label><textarea id="context-editor" spellcheck="false"></textarea><p id="context-size" class="budget" aria-live="polite"></p><div id="context-budgets" class="details"></div><div class="row"><button id="context-save" type="button">Validate and publish standing context</button><span id="context-status" class="status" role="status"></span></div>
<h2>Working checkpoint</h2><p id="checkpoint-note" class="muted"></p><h3>Last reviewed checkpoint</h3><pre id="checkpoint-published" aria-label="Last reviewed checkpoint publication"></pre><label for="checkpoint-editor">Checkpoint Markdown draft</label><textarea id="checkpoint-editor" spellcheck="false"></textarea><p id="checkpoint-size" class="budget" aria-live="polite"></p><p id="checkpoint-publication-size" class="budget" aria-live="polite"></p><div class="row"><button id="checkpoint-save" type="button">Validate and publish checkpoint</button><span id="checkpoint-status" class="status" role="status"></span></div></section>
<section class="panel" id="templates-panel" hidden><h2>Instance templates</h2><p class="muted">Templates belong to the selected configured worktree. Copying the shipped default creates an editable instance copy.</p><label for="template-worktree">Template worktree</label><select id="template-worktree"><option value="">Loading configured worktrees…</option></select><div class="row"><label for="template">Configured template</label><select id="template"><option value="">No configured templates</option></select><button id="template-reload" type="button" disabled>Reload selected template</button><label for="template-label">Copy label</label><input id="template-label" value="Default copy" maxlength="160"><button id="template-copy" type="button">Copy shipped default into this instance</button></div><p id="template-source" class="muted"></p><label for="template-editor">Markdown</label><textarea id="template-editor" spellcheck="false"></textarea><p id="template-size" class="budget" aria-live="polite"></p><div id="template-budgets" class="details"></div><div class="row"><button id="template-save" type="button">Validate and save template</button><span id="template-status" class="status" role="status"></span></div></section>
<section class="panel" id="injection-panel" hidden><h2>Current production composition</h2><p id="injection-label" class="muted"></p><div id="injection-sections" class="details"></div><pre id="injection-text" tabindex="0"></pre><p id="injection-dynamic" class="muted"></p><button id="injection-refresh" type="button">Refresh inspection</button><span id="injection-status" class="status" role="status"></span></section>
</main>
<script nonce="{nonce}">
const el=id=>document.getElementById(id), enc=new TextEncoder();
let state=null, contextEnrollmentId=null, contextRevision=null, checkpointRevision=null, templateRevision=null;
let ownerGeneration=0, templateGeneration=0, contextTimer=null, checkpointTimer=null, templateTimer=null;
async function request(url,options={{}}){{const response=await fetch(url,{{credentials:'same-origin',...options}});const data=await response.json();if(!response.ok){{const error=new Error(data.error||'Request failed');error.status=response.status;throw error;}}return data;}}
function json(method,body){{return {{method,headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}};}}
function bytes(text){{return enc.encode(text).length;}}
function showStatus(id,text,ok=false){{const node=el(id);node.textContent=text;node.className='status '+(ok?'ok':'error');}}
function renderBudgets(id,report){{const node=el(id);node.replaceChildren();if(!report){{node.textContent='Production role budget unavailable.';return;}}const title=document.createElement('strong');title.textContent='Production-rendered role budgets';node.append(title);for(const [role,budget] of Object.entries(report.roles||{{}})){{const p=document.createElement('p');p.className='budget';p.textContent=role+': '+(budget.detail||`${{budget.bytes_used??'?'}} / ${{budget.limit_bytes??'?'}} bytes, ${{budget.remaining_bytes??'?'}} remaining`);node.append(p);}}if(report.session_basis){{const p=document.createElement('p');p.className='muted';p.textContent='Basis: '+report.session_basis;node.append(p);}}}}
function ownerValue(owner){{return owner.worktree_id+'\\n'+owner.harness+'\\n'+owner.session;}}
function currentOwner(){{const [worktree_id,harness,session]=(el('owner').value||'').split('\\n');return worktree_id&&harness&&session?{{worktree_id,harness,session}}:null;}}
function sameOwner(left,right){{return Boolean(left&&right&&ownerValue(left)===ownerValue(right));}}
function currentWorktree(){{return el('template-worktree').value||'';}}
function worktreeById(id){{return state&&state.worktrees.find(item=>item.id===id);}}
function setOwnerOptions(){{const select=el('owner');select.replaceChildren();for(const owner of state.owners){{const option=document.createElement('option');option.value=ownerValue(owner);option.textContent=owner.worktree_label+' ('+owner.worktree_id+') | '+owner.harness+'/'+owner.session+' | '+owner.worktree+' | '+owner.source;select.append(option);}}for(const owner of state.owner_errors||[]){{const option=document.createElement('option');option.value='';option.disabled=true;option.textContent=owner.worktree_label+' ('+owner.worktree_id+') | '+owner.harness+'/'+owner.session+' unavailable: '+owner.error;select.append(option);}}if(!state.owners.length&&!(state.owner_errors||[]).length){{const option=document.createElement('option');option.textContent='No active orchestrator enrollments in configured worktrees';option.value='';select.append(option);}}select.disabled=!state.owners.length&&!(state.owner_errors||[]).length;}}
function renderCheckpointPublicationSize(label,result){{const size=result.note_bytes==null||result.note_limit_bytes==null||result.note_remaining_bytes==null?'publication envelope size unavailable':result.note_bytes+' / '+result.note_limit_bytes+' UTF-8 bytes, '+result.note_remaining_bytes+' remaining';const source=result.note_budget_source==='draft'?'editable draft':result.note_budget_source==='published'?'last reviewed publication':'checkpoint';const draft=result.draft_bytes==null?'':' | draft file '+result.draft_bytes+' raw UTF-8 bytes';const error=result.error||result.draft_error;el('checkpoint-publication-size').textContent=label+': '+source+' envelope '+size+draft+(error?' | '+error:'');}}
function clearOwnerView(){{contextEnrollmentId=null;contextRevision=null;checkpointRevision=null;el('context-editor').value='';el('checkpoint-editor').value='';el('context-source').textContent='';el('checkpoint-note').textContent='';el('checkpoint-published').textContent='';el('checkpoint-publication-size').textContent='';el('injection-text').textContent='';el('injection-label').textContent='';el('injection-dynamic').textContent='';el('context-save').disabled=true;el('checkpoint-save').disabled=true;el('injection-refresh').disabled=true;el('owner-reload').disabled=true;renderBudgets('context-budgets',null);showStatus('context-status','Select an active orchestrator to load its documents.');showStatus('checkpoint-status','');showStatus('injection-status','');sizeEditors();}}
async function loadOwner(){{const token=++ownerGeneration;const owner=currentOwner();contextEnrollmentId=null;contextRevision=null;checkpointRevision=null;el('context-editor').value='';el('checkpoint-editor').value='';el('context-source').textContent='';el('checkpoint-note').textContent='';el('checkpoint-published').textContent='';el('checkpoint-publication-size').textContent='';el('injection-text').textContent='';el('injection-label').textContent='';el('injection-dynamic').textContent='';el('context-save').disabled=true;el('checkpoint-save').disabled=true;el('injection-refresh').disabled=true;el('owner-reload').disabled=true;renderBudgets('context-budgets',null);if(!owner){{clearOwnerView();return;}}showStatus('context-status','Loading '+owner.worktree_label+' '+owner.harness+'/'+owner.session+'…');showStatus('checkpoint-status','');const query='worktree_id='+encodeURIComponent(owner.worktree_id)+'&harness='+encodeURIComponent(owner.harness)+'&session='+encodeURIComponent(owner.session);try{{const data=await request('/api/owner?'+query);if(token!==ownerGeneration||!sameOwner(owner,currentOwner()))return;contextEnrollmentId=data.context.owner.enrollment_id;contextRevision=data.context.revision;checkpointRevision=data.checkpoint.revision||null;el('context-editor').value=data.context.text;el('context-source').textContent='Exact session '+owner.harness+'/'+owner.session+' | '+data.context.owner.worktree_label+' ('+owner.worktree_id+') | '+data.context.owner.worktree+' | '+data.context.owner.source;if(!data.context.source_matches_registry){{showStatus('context-status','Registered source differs from disk. Reload and inspect before publishing.');}}else if(data.context.budget_error){{showStatus('context-status','Current source could not be rendered: '+data.context.budget_error);}}else{{showStatus('context-status','Loaded registered revision '+data.context.revision.slice(0,12),true);}}renderBudgets('context-budgets',data.context.budgets);el('context-save').disabled=!data.context.source_matches_registry||!data.context.revision;el('checkpoint-editor').value=data.checkpoint.text||'';el('checkpoint-published').textContent=data.checkpoint.published_text||'';el('checkpoint-note').textContent=data.checkpoint.initialized?'Published checkpoint and working draft status: '+(data.checkpoint.draft_pending?'unpublished working changes':'draft matches published note')+(data.checkpoint.draft_error?'; '+data.checkpoint.draft_error:'')+(data.checkpoint.note_warning?'; '+data.checkpoint.note_warning:''): 'Checkpoint is not initialized for this exact session. This dashboard does not initialize session state.'+(data.checkpoint.warning?' Inspection unavailable: '+data.checkpoint.warning:'');el('checkpoint-save').disabled=!data.checkpoint.initialized||!data.checkpoint.revision;renderCheckpointPublicationSize('Loaded',data.checkpoint);el('injection-refresh').disabled=false;el('owner-reload').disabled=false;sizeEditors();renderInjection(data.injection);}}catch(error){{if(token===ownerGeneration&&sameOwner(owner,currentOwner())){{el('owner-reload').disabled=false;showStatus('context-status',error.message);}}}}}}
function sizeEditors(){{el('context-size').textContent='Source: '+bytes(el('context-editor').value)+' / '+(state?state.context_file_limit_bytes:'?')+' UTF-8 bytes';el('checkpoint-size').textContent='Working note: '+bytes(el('checkpoint-editor').value)+' / '+(state?state.checkpoint_limit_bytes:'?')+' UTF-8 bytes';el('template-size').textContent='Template: '+bytes(el('template-editor').value)+' / '+(state?state.template_file_limit_bytes:'?')+' UTF-8 bytes';}}
function renderInjection(data){{el('injection-text').textContent=data.text;el('injection-label').textContent='Exact session '+data.owner.harness+'/'+data.owner.session+' | '+data.owner.worktree_label+' ('+data.owner.worktree_id+') | '+data.owner.worktree+' | '+data.bytes+' / '+data.injection_limit_bytes+' UTF-8 bytes'+(data.exact_current_state?' | persisted current state':' | dynamic section unavailable');const list=el('injection-sections');list.replaceChildren();for(const [name,item] of Object.entries(data.sections||{{}})){{const p=document.createElement('p');p.textContent=name+': '+item.status+(item.source?' ('+item.source+')':'');list.append(p);}}el('injection-dynamic').textContent=data.dynamic||data.note_warning||'';showStatus('injection-status',data.failure_kind?'Production renderer reported '+data.failure_kind:'Inspection is read-only. Dynamic next-compact evidence is not generated here.',!data.failure_kind);}}
function setTemplateOptions(worktree){{const select=el('template');select.replaceChildren();for(const item of worktree.templates){{const option=document.createElement('option');option.value=item.id;option.textContent=item.label+' ('+item.id+') | '+item.source;select.append(option);}}if(!worktree.templates.length){{const option=document.createElement('option');option.value='';option.textContent='No configured templates';select.append(option);}}}}
async function loadTemplateWorktrees(){{const select=el('template-worktree');select.replaceChildren();for(const worktree of state.worktrees){{const option=document.createElement('option');option.value=worktree.id;option.textContent=worktree.label+' ('+worktree.id+') | '+worktree.path;select.append(option);}}if(!state.worktrees.length){{const option=document.createElement('option');option.value='';option.textContent='No configured worktrees';select.append(option);}}select.disabled=!state.worktrees.length;await loadTemplatesForWorktree();}}
async function loadTemplatesForWorktree(){{const token=++templateGeneration;templateRevision=null;const worktree=worktreeById(currentWorktree());const select=el('template');select.replaceChildren();el('template-editor').value='';el('template-source').textContent='';el('template-save').disabled=true;el('template-reload').disabled=true;el('template-copy').disabled=!worktree;renderBudgets('template-budgets',null);if(!worktree){{const option=document.createElement('option');option.value='';option.textContent='No configured templates';select.append(option);sizeEditors();return;}}setTemplateOptions(worktree);sizeEditors();if(worktree.templates.length)await loadTemplate(token);else showStatus('template-status','No templates are registered to this configured worktree.');}}
async function loadTemplate(parentToken){{const worktreeId=currentWorktree(),id=el('template').value;const token=parentToken||++templateGeneration;templateRevision=null;el('template-save').disabled=true;el('template-reload').disabled=true;el('template-editor').value='';el('template-source').textContent='';if(!worktreeId||!id)return;const query='worktree_id='+encodeURIComponent(worktreeId)+'&id='+encodeURIComponent(id);showStatus('template-status','Loading selected instance template…');try{{const data=await request('/api/template?'+query);if(token!==templateGeneration||worktreeId!==currentWorktree()||id!==el('template').value)return;templateRevision=data.revision;el('template-editor').value=data.text;el('template-source').textContent='Instance '+data.worktree_label+' ('+data.worktree_id+') source: '+data.source;renderBudgets('template-budgets',data.budgets);el('template-save').disabled=!data.revision;el('template-reload').disabled=false;if(data.validation_error)showStatus('template-status',data.validation_error);else showStatus('template-status','Loaded '+data.label,true);sizeEditors();}}catch(error){{if(token===templateGeneration&&worktreeId===currentWorktree()&&id===el('template').value){{el('template-reload').disabled=false;showStatus('template-status',error.message);}}}}}}
function scheduleContextPreview(){{clearTimeout(contextTimer);const owner=currentOwner(),token=ownerGeneration,text=el('context-editor').value;if(!owner)return;contextTimer=setTimeout(async()=>{{try{{const result=await request('/api/context/preview',json('POST',{{...owner,text}}));if(token!==ownerGeneration||!sameOwner(owner,currentOwner())||el('context-editor').value!==text)return;renderBudgets('context-budgets',result.budgets);showStatus('context-status',result.ok?'Valid for production renderer ('+result.bytes+' UTF-8 bytes)':result.error,result.ok);}}catch(error){{if(token===ownerGeneration&&sameOwner(owner,currentOwner())&&el('context-editor').value===text)showStatus('context-status',error.message);}}}},180);}}
async function saveContext(){{const owner=currentOwner(),token=ownerGeneration,revision=contextRevision,enrollmentId=contextEnrollmentId,text=el('context-editor').value;if(!owner||!revision||!enrollmentId)return;el('context-save').disabled=true;try{{const result=await request('/api/context/publish',json('POST',{{...owner,enrollment_id:enrollmentId,revision,text}}));if(token!==ownerGeneration||!sameOwner(owner,currentOwner()))return;contextRevision=result.revision;renderBudgets('context-budgets',result.budgets);showStatus('context-status','Published validated revision '+result.revision.slice(0,12),true);}}catch(error){{if(token===ownerGeneration&&sameOwner(owner,currentOwner())){{if(error.status===409){{contextRevision=null;showStatus('context-status',error.message+' Reload this owner before publishing again.');}}else showStatus('context-status',error.message);}}}}finally{{if(token===ownerGeneration&&sameOwner(owner,currentOwner()))el('context-save').disabled=!contextRevision;}}}}
function scheduleCheckpointPreview(){{clearTimeout(checkpointTimer);const owner=currentOwner(),token=ownerGeneration,text=el('checkpoint-editor').value;if(!owner)return;checkpointTimer=setTimeout(async()=>{{try{{const result=await request('/api/checkpoint/preview',json('POST',{{...owner,text}}));if(token!==ownerGeneration||!sameOwner(owner,currentOwner())||el('checkpoint-editor').value!==text)return;renderCheckpointPublicationSize('Preview',result);showStatus('checkpoint-status',result.ok?'Valid production checkpoint publication':result.error,result.ok);}}catch(error){{if(token===ownerGeneration&&sameOwner(owner,currentOwner())&&el('checkpoint-editor').value===text)showStatus('checkpoint-status',error.message);}}}},180);}}
async function saveCheckpoint(){{const owner=currentOwner(),token=ownerGeneration,revision=checkpointRevision,text=el('checkpoint-editor').value;if(!owner||!revision)return;el('checkpoint-save').disabled=true;try{{const result=await request('/api/checkpoint/publish',json('POST',{{...owner,revision,text}}));if(token!==ownerGeneration||!sameOwner(owner,currentOwner()))return;const draftPending=Boolean(result.draft_pending)||el('checkpoint-editor').value!==text;const requireReload=Boolean(result.draft_pending)||Boolean(result.draft_error)||!result.revision;checkpointRevision=requireReload?null:result.revision;el('checkpoint-published').textContent=result.published_text;el('checkpoint-note').textContent='Published checkpoint and working draft status: '+(draftPending?'newer unpublished working changes':'draft matches published note')+(result.draft_error?'; '+result.draft_error:'');renderCheckpointPublicationSize('Published',result);if(requireReload)showStatus('checkpoint-status','Published the confirmed checkpoint. Reload selected owner before publishing again.');else showStatus('checkpoint-status','Published checkpoint revision '+result.note_sha256.slice(0,12),true);}}catch(error){{if(token===ownerGeneration&&sameOwner(owner,currentOwner())){{if(error.status===409){{checkpointRevision=null;showStatus('checkpoint-status',error.message+' Reload this owner before publishing again.');}}else showStatus('checkpoint-status',error.message);}}}}finally{{if(token===ownerGeneration&&sameOwner(owner,currentOwner()))el('checkpoint-save').disabled=!checkpointRevision;}}}}
async function saveTemplate(){{const worktreeId=currentWorktree(),templateId=el('template').value,revision=templateRevision,token=templateGeneration,text=el('template-editor').value;if(!worktreeId||!templateId||!revision)return;el('template-save').disabled=true;try{{const result=await request('/api/template/publish',json('POST',{{worktree_id:worktreeId,id:templateId,revision,text}}));if(token!==templateGeneration||worktreeId!==currentWorktree()||templateId!==el('template').value)return;templateRevision=result.revision;renderBudgets('template-budgets',result.budgets);showStatus('template-status','Saved validated template revision '+result.revision.slice(0,12),true);}}catch(error){{if(token===templateGeneration&&worktreeId===currentWorktree()&&templateId===el('template').value){{if(error.status===409){{templateRevision=null;showStatus('template-status',error.message+' Reload this template before saving again.');}}else showStatus('template-status',error.message);}}}}finally{{if(token===templateGeneration&&worktreeId===currentWorktree()&&templateId===el('template').value)el('template-save').disabled=!templateRevision;}}}}
function scheduleTemplatePreview(){{clearTimeout(templateTimer);const worktreeId=currentWorktree(),templateId=el('template').value,token=templateGeneration,text=el('template-editor').value;if(!worktreeId||!templateId)return;templateTimer=setTimeout(async()=>{{try{{const result=await request('/api/template/preview',json('POST',{{worktree_id:worktreeId,id:templateId,text}}));if(token!==templateGeneration||worktreeId!==currentWorktree()||templateId!==el('template').value||el('template-editor').value!==text)return;renderBudgets('template-budgets',result.budgets);showStatus('template-status',result.ok?'Valid template ('+result.bytes+' UTF-8 bytes)':result.error,result.ok);}}catch(error){{if(token===templateGeneration&&worktreeId===currentWorktree()&&templateId===el('template').value&&el('template-editor').value===text)showStatus('template-status',error.message);}}}},180);}}
async function copyTemplate(){{const worktreeId=currentWorktree(),token=templateGeneration;if(!worktreeId)return;el('template-copy').disabled=true;try{{const result=await request('/api/template/copy',json('POST',{{worktree_id:worktreeId,label:el('template-label').value}}));if(token!==templateGeneration||worktreeId!==currentWorktree())return;const worktree=worktreeById(worktreeId),item={{id:result.id,label:result.label,worktree_id:worktreeId,worktree_label:result.worktree_label,source:result.source}};worktree.templates.push(item);setTemplateOptions(worktree);el('template').value=result.id;templateRevision=result.revision;el('template-editor').value=result.text;el('template-source').textContent='Instance '+result.worktree_label+' ('+worktreeId+') source: '+result.source;renderBudgets('template-budgets',result.budgets);el('template-save').disabled=false;el('template-reload').disabled=false;showStatus('template-status','Copied shipped default to '+result.label,true);sizeEditors();}}catch(error){{if(token===templateGeneration&&worktreeId===currentWorktree())showStatus('template-status',error.message);}}finally{{if(token===templateGeneration&&worktreeId===currentWorktree())el('template-copy').disabled=false;}}}}
async function refreshInjection(){{const owner=currentOwner(),token=ownerGeneration;if(!owner)return;try{{const query='worktree_id='+encodeURIComponent(owner.worktree_id)+'&harness='+encodeURIComponent(owner.harness)+'&session='+encodeURIComponent(owner.session);const data=await request('/api/injection?'+query);if(token===ownerGeneration&&sameOwner(owner,currentOwner()))renderInjection(data);}}catch(error){{if(token===ownerGeneration&&sameOwner(owner,currentOwner()))showStatus('injection-status',error.message);}}}}
for(const button of document.querySelectorAll('[data-tab]'))button.addEventListener('click',()=>{{for(const item of document.querySelectorAll('[data-tab]'))item.removeAttribute('aria-current');button.setAttribute('aria-current','page');for(const name of ['context','templates','injection'])el(name+'-panel').hidden=button.dataset.tab!==name;}});
el('owner').addEventListener('change',()=>loadOwner());el('owner-reload').addEventListener('click',()=>loadOwner());el('template-worktree').addEventListener('change',()=>loadTemplatesForWorktree());el('template').addEventListener('change',()=>loadTemplate());el('template-reload').addEventListener('click',()=>loadTemplate());
el('context-editor').addEventListener('input',()=>{{sizeEditors();scheduleContextPreview();}});el('checkpoint-editor').addEventListener('input',()=>{{sizeEditors();scheduleCheckpointPreview();}});el('template-editor').addEventListener('input',()=>{{sizeEditors();scheduleTemplatePreview();}});
el('context-save').addEventListener('click',saveContext);el('checkpoint-save').addEventListener('click',saveCheckpoint);el('template-save').addEventListener('click',saveTemplate);el('template-copy').addEventListener('click',copyTemplate);el('injection-refresh').addEventListener('click',refreshInjection);
async function boot(){{const key=location.hash.slice(1);history.replaceState(null,'',location.pathname);if(key)await request('/api/auth',json('POST',{{key}}));state=await request('/api/state');const blocked=(state.owner_errors||[]).map(owner=>owner.worktree_label+' ('+owner.worktree_id+') '+owner.harness+'/'+owner.session+' unavailable: '+owner.error).join('; ');el('instance-summary').textContent=state.worktrees.length+' configured worktree'+(state.worktrees.length===1?'':'s')+' | '+state.owners.length+' active orchestrator'+(state.owners.length===1?'':'s')+(blocked?' | Unavailable owners: '+blocked:'');setOwnerOptions();sizeEditors();await Promise.all([loadOwner(),loadTemplateWorktrees()]);}}boot().catch(error=>{{showStatus('context-status',error.message);el('instance-summary').textContent='Unable to load configured worktrees';}});
</script></body></html>'''


def serve(ci, root, gitdir, port=0, config_file=None):
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("dashboard port must be between 0 and 65535")
    worktrees = _instance_worktrees(ci, root, gitdir, config_file)
    key = secrets.token_urlsafe(32)
    cookie = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(18)
    auth_lock = threading.Lock()
    auth_used = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        server_version = "PatternBufferDashboard/1"
        sys_version = ""

        def log_message(self, _format, *_args):
            return

        def _headers_safe(self):
            expected_host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != expected_host:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return False
            return True

        def _authenticated(self):
            actual = self.headers.get("Cookie", "")
            return any(hmac.compare_digest(part.strip(), "pb-dashboard=" + cookie)
                       for part in actual.split(";"))

        def _send_json(self, data, status=HTTPStatus.OK, *, set_cookie=False):
            body = _json_bytes(data)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if set_cookie:
                self.send_header("Set-Cookie", f"pb-dashboard={cookie}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800")
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as error:
                raise ValueError("invalid request size") from error
            if length < 1 or length > API_BODY_LIMIT:
                raise ValueError("request body must be between 1 and 49152 bytes")
            try:
                data = json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, UnicodeError) as error:
                raise ValueError("request body must be UTF-8 JSON") from error
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            return data

        def _selected(self, data):
            return _select_owner(ci, root, gitdir, data.get("harness"), data.get("session"))

        def _template_selected(self, data):
            harness, session = data.get("harness"), data.get("session")
            return _select_owner(ci, root, gitdir, harness, session)[0] if harness and session else None

        def do_GET(self):
            if not self._headers_safe():
                return
            parsed = urlsplit(self.path)
            if parsed.path == "/":
                body = _page(nonce).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)
                return
            if not self._authenticated():
                self._send_json({"error": "local dashboard authentication required"}, HTTPStatus.UNAUTHORIZED)
                return
            try:
                query = (parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                         if parsed.query else {})
                if parsed.path == "/api/state":
                    data = _state_snapshot(ci, worktrees)
                elif parsed.path == "/api/owner":
                    entry = _configured_worktree(ci, worktrees, _query_value(query, "worktree_id"))
                    data = _owner_response(ci, entry["root"], entry["gitdir"],
                                           _query_value(query, "harness"), _query_value(query, "session"),
                                           entry["owner"])
                    data["context"]["owner"].update(worktree_id=entry["id"],
                                                      worktree_label=entry["label"])
                    data["injection"]["owner"].update(worktree_id=entry["id"],
                                                        worktree_label=entry["label"])
                elif parsed.path == "/api/injection":
                    entry = _configured_worktree(ci, worktrees, _query_value(query, "worktree_id"))
                    data = _injection_snapshot(ci, entry["root"], entry["gitdir"],
                                               _query_value(query, "harness"), _query_value(query, "session"),
                                               entry["owner"])
                    data["owner"].update(worktree_id=entry["id"], worktree_label=entry["label"])
                elif parsed.path == "/api/template":
                    entry = _configured_worktree(ci, worktrees, _query_value(query, "worktree_id"))
                    data = _template_snapshot(ci, entry["root"], entry["gitdir"],
                                              _query_value(query, "id"))
                    data.update(worktree_id=entry["id"], worktree_label=entry["label"])
                else:
                    self._send_json({"error": "unknown dashboard endpoint"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(data)
            except (OSError, ValueError, TypeError, UnicodeError, KeyError) as error:
                self._send_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)

        def do_POST(self):
            if not self._headers_safe():
                return
            parsed = urlsplit(self.path)
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if self.headers.get("Origin") != origin:
                self._send_json({"error": "dashboard writes require the exact local origin"}, HTTPStatus.FORBIDDEN)
                return
            try:
                data = self._read_body()
                if parsed.path == "/api/auth":
                    supplied = data.get("key")
                    if not isinstance(supplied, str) or not hmac.compare_digest(supplied, key):
                        self._send_json({"error": "invalid one-time dashboard key"}, HTTPStatus.UNAUTHORIZED)
                        return
                    with auth_lock:
                        if auth_used.is_set():
                            self._send_json({"error": "one-time dashboard key was already used"}, HTTPStatus.UNAUTHORIZED)
                            return
                        auth_used.set()
                    self._send_json({"authenticated": True}, set_cookie=True)
                    return
                if not self._authenticated():
                    self._send_json({"error": "local dashboard authentication required"}, HTTPStatus.UNAUTHORIZED)
                    return
                entry = _selected_worktree(ci, worktrees, data)
                root, gitdir = entry["root"], entry["gitdir"]
                if parsed.path == "/api/context/preview":
                    _select_owner(ci, root, gitdir, data.get("harness"), data.get("session"), entry["owner"])
                    result = _context_preview(ci, root, gitdir, data["harness"], data["session"],
                                              data.get("text"), entry["owner"])
                elif parsed.path == "/api/context/publish":
                    _owner, binding = _select_owner(ci, root, gitdir, data.get("harness"),
                                                    data.get("session"), entry["owner"])
                    validator = ci.context_validator(root, binding.harness, binding.session_id)
                    try:
                        saved = ci.auxiliary("sessions").publish_dashboard_context(
                            root, gitdir, binding.harness, binding.session_id,
                            data.get("enrollment_id"), data.get("revision"), data.get("text"), validator)
                    except ci.auxiliary("sessions").StaleDashboardRevision as error:
                        raise StaleDashboardRevision(str(error)) from error
                    result = {"saved": True, "revision": saved.source_sha256,
                              "bytes": saved.source_bytes, "budgets": validator.last_report}
                elif parsed.path == "/api/checkpoint/preview":
                    _select_owner(ci, root, gitdir, data.get("harness"), data.get("session"), entry["owner"])
                    result = ci.checkpoints().dashboard_preview(
                        ci, root, gitdir, data["harness"], data["session"], data.get("text"))
                elif parsed.path == "/api/checkpoint/publish":
                    _select_owner(ci, root, gitdir, data.get("harness"), data.get("session"), entry["owner"])
                    checkpoint_api = ci.checkpoints()
                    try:
                        result = checkpoint_api.dashboard_publish(
                            ci, root, gitdir, data["harness"], data["session"],
                            data.get("revision"), data.get("text"))
                    except checkpoint_api.StaleDashboardRevision as error:
                        raise StaleDashboardRevision(str(error)) from error
                elif parsed.path == "/api/template/copy":
                    result = _template_copy_default(ci, root, gitdir, data.get("label"))
                    result.update(worktree_id=entry["id"], worktree_label=entry["label"])
                elif parsed.path == "/api/template/preview":
                    template_id = data.get("id")
                    config, _source = ci.load(root, gitdir)
                    if not any(item["id"] == template_id for item in _templates(config)):
                        raise ValueError("template is not registered to this worktree")
                    source = _template_path(gitdir, template_id)
                    result = _template_preview(ci, root, gitdir, data.get("text"), source=source)
                elif parsed.path == "/api/template/publish":
                    result = _template_publish(ci, root, gitdir, data.get("id"),
                                               data.get("revision"), data.get("text"))
                else:
                    self._send_json({"error": "unknown dashboard endpoint"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(result)
            except StaleDashboardRevision as error:
                self._send_json({"error": str(error)}, HTTPStatus.CONFLICT)
            except (OSError, ValueError, TypeError, UnicodeError, KeyError) as error:
                self._send_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)

    class DashboardHTTPServer(ThreadingHTTPServer):
        def server_bind(self):
            # The numeric loopback address needs no reverse hostname lookup.
            socketserver.TCPServer.server_bind(self)
            self.server_name = self.server_address[0]
            self.server_port = self.server_address[1]

    server = DashboardHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.timeout = 1
    server.origin = f"http://127.0.0.1:{server.server_port}"
    url = server.origin + "/#" + key
    print("Pattern Buffer dashboard: " + url, flush=True)
    print("This server is private to loopback. Press Ctrl-C to stop it.", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
