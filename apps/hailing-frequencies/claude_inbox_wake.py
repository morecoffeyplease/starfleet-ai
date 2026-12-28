"""Exact-session Claude hook support for Hailing inbox reminders."""
import contextlib
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import uuid

HOOK_TIMEOUT_SECONDS = 8 * 60 * 60
HOOK_POLL_SECONDS = 0.5
HOOK_HEARTBEAT_SECONDS = 5
HOOK_MARKER = "# starfleet-hailing-frequencies:claude-inbox-wake:v1"
PROCESS_FIELDS = ("pid", "pid_start_seconds", "pid_start_microseconds")
RECORD_PROCESS_FIELDS = ("pid", "pidStartSeconds", "pidStartMicroseconds")
# The Bun-installed Claude launcher can appear as `claude.exe` in macOS process info.
# Exact PID and process birth evidence remains mandatory for either name.
CLAUDE_PROCESS_COMMANDS = (b"claude", b"claude.exe")


def _process_reader():
    """Read a process's parent, command, and kernel birth tuple on macOS."""
    if sys.platform != "darwin":
        raise ValueError("Exact Claude process birth evidence is available only on macOS")

    import ctypes

    class ProcessInfo(ctypes.Structure):
        _fields_ = [
            ("flags_and_status", ctypes.c_uint32 * 3),
            ("pid", ctypes.c_uint32), ("parent", ctypes.c_uint32),
            ("uids_gids_and_reserved", ctypes.c_uint32 * 7),
            ("command", ctypes.c_char * 16), ("name", ctypes.c_char * 32),
            ("file_group_terminal_and_nice", ctypes.c_uint32 * 6),
            ("birth_seconds", ctypes.c_uint64), ("birth_microseconds", ctypes.c_uint64),
        ]

    try:
        proc_pidinfo = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    except (OSError, AttributeError):
        raise ValueError("Native Claude process evidence is unavailable") from None
    proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                             ctypes.c_void_p, ctypes.c_int]
    proc_pidinfo.restype = ctypes.c_int

    def read(pid):
        info = ProcessInfo()
        size = ctypes.sizeof(info)
        if proc_pidinfo(pid, 3, 0, ctypes.byref(info), size) != size or info.pid != pid:
            return None
        return (info.parent, info.command, info.birth_seconds, info.birth_microseconds)

    return read


def _record_process_tuple(record):
    values = tuple(record.get(key) for key in RECORD_PROCESS_FIELDS)
    if (any(type(value) is not int for value in values) or values[0] <= 1 or values[1] <= 0
            or not 0 <= values[2] < 1_000_000):
        raise ValueError("Exact Claude process birth evidence is unavailable")
    return values


def _target_process_tuple(target):
    process = target.get("claude_inbox_wake")
    if not isinstance(process, dict):
        raise ValueError("Claude inbox wake is not enabled for this exact owner")
    values = tuple(process.get(key) for key in PROCESS_FIELDS)
    if (any(type(value) is not int for value in values) or values[0] <= 1 or values[1] <= 0
            or not 0 <= values[2] < 1_000_000):
        raise ValueError("Exact Claude process generation is unavailable")
    return values


def _require_process_live(target, reader=None):
    expected = _target_process_tuple(target)
    reader = reader or _process_reader()
    record = reader(expected[0])
    if (record is None or record[1] not in CLAUDE_PROCESS_COMMANDS or
            tuple(record[2:]) != expected[1:]):
        raise ValueError("Exact enrolled Claude process is no longer live")
    return expected


def _unique_hook_process(record, sessions):
    expected = _record_process_tuple(record)
    matches = sum(isinstance(candidate, dict)
                  and tuple(candidate.get(key) for key in RECORD_PROCESS_FIELDS) == expected
                  for candidate in sessions.values())
    if matches != 1:
        raise ValueError("Native process is missing or ambiguous across hook sessions")
    return expected


def _require_live_hook_process(target, record, sessions):
    expected = _unique_hook_process(record, sessions)
    if target["harness"] == "claude":
        if not target.get("claude_inbox_wake", {}).get("enabled"):
            target = {**target, "claude_inbox_wake": dict(zip(PROCESS_FIELDS, expected))}
        if _target_process_tuple(target) != expected:
            raise ValueError("Claude process generation changed")
        _require_process_live(target)
    else:
        process = _process_reader()(expected[0])
        if process is None or process[1] != b"codex" or tuple(process[2:]) != expected[1:]:
            raise ValueError("Exact native Codex process is no longer live")


def _require_native_caller(record, sessions, *, starting_pid=None, reader=None, require_nearest_harness=False):
    expected = _unique_hook_process(record, sessions)
    reader = reader or _process_reader()
    pid = os.getppid() if starting_pid is None else starting_pid
    for _ in range(20):
        if pid <= 1:
            break
        process = reader(pid)
        if process is None:
            break
        parent, command, seconds, microseconds = process
        if command in CLAUDE_PROCESS_COMMANDS or (require_nearest_harness and command == b"codex"):
            if command not in CLAUDE_PROCESS_COMMANDS or (pid, seconds, microseconds) != expected:
                raise ValueError("Native Claude caller differs from the exact enrolled process")
            return expected
        pid = parent
    raise ValueError("Native Claude caller process is unavailable")


def _native_caller_record(app, target, session, *, reader=None, allow_wake_refresh=False,
                          require_nearest_harness=False):
    import hailing_frequencies as hf

    if os.environ.get("CMUX_AGENT_LAUNCH_KIND", "").strip().casefold() not in ("claude", "claudeteams"):
        raise ValueError("Run this command from the exact native Claude session")
    if hf.session_identity(os.environ.get("CLAUDE_CODE_SESSION_ID", ""), "claude") != session:
        raise ValueError("Caller session does not match the exact enrolled Claude target")
    for env, key in (("CMUX_SURFACE_ID", "surface"), ("CMUX_WORKSPACE_ID", "workspace")):
        value = os.environ.get(env)
        if not value or hf.identity(value) != target[key]:
            raise ValueError(f"Caller {env} does not match the enrolled target")
    store_path = app.cmux.hook_directory / "claude-hook-sessions.json"
    raw = hf._read_private_file(str(store_path), "Claude hook store", 2 * 1024 * 1024)
    store = json.loads(raw.decode("utf-8"))
    records = store.get("sessions") if isinstance(store, dict) else None
    if not isinstance(records, dict):
        raise ValueError("Claude native hook session store is unavailable")
    record = next((value for key, value in records.items()
                  if isinstance(key, str) and key.upper() == session), None)
    if not isinstance(record, dict):
        raise ValueError("Exact Claude native hook record is unavailable")
    if (not isinstance(record.get("surfaceId"), str) or
            not isinstance(record.get("workspaceId"), str) or
            record["surfaceId"].upper() != target["surface"] or
            record["workspaceId"].upper() != target["workspace"] or
            record.get("startedAt") != target["started_at"]):
        raise ValueError("Claude session binding or generation changed")
    active_by_surface = store.get("activeSessionsBySurface")
    if not isinstance(active_by_surface, dict):
        raise ValueError("Claude native active-session binding is unavailable")
    active = active_by_surface.get(target["surface"], {})
    if not isinstance(active, dict) or active.get("sessionId", "").upper() != session:
        raise ValueError("Claude session is no longer the active owner of its native surface")
    generation = _record_process_tuple(record)
    if target.get("claude_inbox_wake") and not allow_wake_refresh:
        if _target_process_tuple(target) != generation:
            raise ValueError("Claude process generation changed")
    process_target = {**target, "claude_inbox_wake": {
        "enabled": True, "project_root": target.get("claude_inbox_wake_project", ""),
        "pid": generation[0], "pid_start_seconds": generation[1],
        "pid_start_microseconds": generation[2],
    }}
    _require_process_live(process_target, reader)
    _require_native_caller(record, records, reader=reader, require_nearest_harness=require_nearest_harness)
    return record, records


def ensure_schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS claude_inbox_wake_leases (
          session TEXT NOT NULL, started_at REAL NOT NULL,
          pid INTEGER NOT NULL, pid_start_seconds INTEGER NOT NULL, pid_start_microseconds INTEGER NOT NULL,
          surface TEXT NOT NULL, workspace TEXT NOT NULL, lease_token TEXT NOT NULL PRIMARY KEY,
          hook_pid INTEGER NOT NULL, hook_start_seconds INTEGER NOT NULL, hook_start_microseconds INTEGER NOT NULL,
          opened_at REAL NOT NULL, covered_until REAL NOT NULL, heartbeat_at REAL NOT NULL,
          status TEXT NOT NULL, detail TEXT
        );
        CREATE INDEX IF NOT EXISTS claude_inbox_wake_live_leases
          ON claude_inbox_wake_leases(session,started_at,status,covered_until);
        CREATE TABLE IF NOT EXISTS claude_inbox_wake_events (
          token TEXT PRIMARY KEY, batch_token TEXT NOT NULL UNIQUE,
          session TEXT NOT NULL, started_at REAL NOT NULL,
          pid INTEGER NOT NULL, pid_start_seconds INTEGER NOT NULL, pid_start_microseconds INTEGER NOT NULL,
          surface TEXT NOT NULL, workspace TEXT NOT NULL, message_ids_json TEXT NOT NULL,
          created_at REAL NOT NULL, covered_until REAL NOT NULL,
          status TEXT NOT NULL, lease_token TEXT, claimed_at REAL, signaled_at REAL, detail TEXT
        );
        CREATE INDEX IF NOT EXISTS claude_inbox_wake_pending
          ON claude_inbox_wake_events(session,started_at,status,created_at);
    """)


def _owner_values(target):
    pid, seconds, micros = _target_process_tuple(target)
    return (target["session"], target["started_at"], pid, seconds, micros,
            target["surface"], target["workspace"])


def _private_db(app):
    db = app.database()
    ensure_schema(db)
    db.commit()
    return db


def _settings_path(project_root, *, create=True):
    root = Path(project_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Claude project directory is unavailable")
    claude_dir = root / ".claude"
    if claude_dir.is_symlink():
        raise ValueError("Refusing symlink Claude project settings directory")
    if not claude_dir.exists():
        if not create:
            return root, claude_dir / "settings.local.json"
        claude_dir.mkdir(mode=0o700)
    info = claude_dir.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise ValueError("Claude project settings directory must be owned and not group or world writable")
    return root, claude_dir / "settings.local.json"


def _read_settings(path):
    if path.is_symlink():
        raise ValueError("Refusing symlink Claude project settings file")
    try:
        info = path.stat()
    except FileNotFoundError:
        return {}, 0o600
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("Claude project settings must be a regular file owned by this user")
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        raise ValueError("Claude project settings are not valid JSON") from None
    if not isinstance(settings, dict):
        raise ValueError("Claude project settings must contain a JSON object")
    return settings, stat.S_IMODE(info.st_mode)


def _atomic_settings(path, settings, mode):
    temporary = path.with_name(".settings.local.json." + uuid.uuid4().hex)
    try:
        payload = json.dumps(settings, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(mode)
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def _hook_command(app):
    launcher = app.installed_launcher()
    if launcher is None:
        raise ValueError("Install the versioned Hailing Frequencies runtime before enabling Claude inbox wakes")
    args = [str(launcher), "--state-dir", str(app.directory), "--cmux", app.cmux.executable,
            "claude-inbox-wake-hook"]
    return shlex.join(args) + " " + HOOK_MARKER


def _hook_entries(settings):
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("Claude project hooks settings are malformed")
    return hooks


def _add_hook(settings, event, command, *, async_rewake=False):
    hooks = _hook_entries(settings)
    entries = hooks.setdefault(event, [])
    if not isinstance(entries, list):
        raise ValueError(f"Claude {event} hook settings are malformed")
    for entry in entries:
        if isinstance(entry, dict):
            handlers = entry.get("hooks", [])
            if not isinstance(handlers, list):
                raise ValueError(f"Claude {event} hook handlers are malformed")
            for handler in handlers:
                if isinstance(handler, dict) and handler.get("command") == command:
                    expected = {"type": "command", "command": command}
                    expected.update({"asyncRewake": True, "timeout": HOOK_TIMEOUT_SECONDS}
                                    if async_rewake else {"timeout": 10})
                    if handler != expected:
                        raise ValueError(f"Existing Claude {event} Hailing hook settings differ")
                    return
    handler = {"type": "command", "command": command}
    if async_rewake:
        handler.update(asyncRewake=True, timeout=HOOK_TIMEOUT_SECONDS)
    else:
        handler["timeout"] = 10
    entries.append({"hooks": [handler]})


def _remove_hook(settings, event):
    hooks = settings.get("hooks")
    if hooks is None:
        return
    if not isinstance(hooks, dict):
        raise ValueError("Claude project hooks settings are malformed")
    entries = hooks.get(event)
    if entries is None:
        return
    if not isinstance(entries, list):
        raise ValueError(f"Claude {event} hook settings are malformed")
    retained = []
    for entry in entries:
        if not isinstance(entry, dict) or "hooks" not in entry:
            retained.append(entry)
            continue
        if not isinstance(entry["hooks"], list):
            raise ValueError(f"Claude {event} hook handlers are malformed")
        handlers = [handler for handler in entry["hooks"]
                    if not isinstance(handler, dict) or not isinstance(handler.get("command"), str) or
                    HOOK_MARKER not in handler["command"]]
        if handlers:
            retained.append({**entry, "hooks": handlers})
    if retained:
        hooks[event] = retained
    else:
        hooks.pop(event, None)
    if not hooks:
        settings.pop("hooks", None)


def set_enabled(app, session, enabled, *, project_root=None, reader=None):
    """Explicitly enroll or disable the exact caller's Hailing inbox hook."""
    import hailing_frequencies as hf

    session = hf.session_identity(session, "claude")
    config = app.config()
    target = next((item for item in config["targets"] if item["session"] == session), None)
    if target is None or target.get("harness") != "claude":
        raise ValueError("Session is not an enrolled Claude target")
    if app.custody_adoption_hold("hailing_session", session):
        raise ValueError("Session is held by an explicit custody adoption")
    if not enabled:
        stored = target.get("claude_inbox_wake_project") or \
            (target.get("claude_inbox_wake") or {}).get("project_root")
        if not stored:
            return {"session": session, "enabled": False, "changed": False,
                    "pending_events_preserved": True, "receipts_preserved": True}
        _native_caller_record(app, target, session, reader=reader)
        root, path = _settings_path(stored, create=False)
        other_targets = [item for item in config["targets"] if item["session"] != session and
                         isinstance(item.get("claude_inbox_wake"), dict) and
                         item["claude_inbox_wake"].get("enabled") is True and
                         item["claude_inbox_wake"].get("project_root") == str(root)]
        settings = None
        mode = None
        original_settings = None
        if not other_targets and path.exists():
            settings, mode = _read_settings(path)
            original_settings = copy.deepcopy(settings)
            for event in ("Stop", "StopFailure", "SessionEnd"):
                _remove_hook(settings, event)
        with contextlib.closing(_private_db(app)) as db:
            db.execute("BEGIN IMMEDIATE")
            target.pop("claude_inbox_wake", None)
            hf.atomic_json(app.directory / "config.json", app.config(config))
            owner = (session, target["started_at"])
            db.execute("UPDATE claude_inbox_wake_leases SET status='disabled',detail='Explicitly disabled' "
                       "WHERE session=? AND started_at=? AND status='covered'", owner)
            db.commit()
        if settings is not None and settings != original_settings:
            _atomic_settings(path, settings, mode)
        return {"session": session, "enabled": False, "pending_events_preserved": True,
                "receipts_preserved": True, "shared_project_hook_preserved": bool(other_targets)}

    record, _records = _native_caller_record(app, target, session, reader=reader, allow_wake_refresh=True)
    generation = _record_process_tuple(record)
    process = {"enabled": True, "pid": generation[0],
               "pid_start_seconds": generation[1], "pid_start_microseconds": generation[2]}
    app.cmux.claude_inbox_wake_binding({**target, "claude_inbox_wake": process}, allow_draft=False)

    explicit_project_root = project_root or os.environ.get("CLAUDE_PROJECT_DIR")
    current_root = explicit_project_root or record.get("cwd") or os.getcwd()
    root, settings_path = _settings_path(current_root)
    native_cwd = record.get("cwd")
    if isinstance(native_cwd, str) and Path(native_cwd).expanduser().resolve(strict=True) != root:
        raise ValueError("Claude project directory does not match the exact native hook record")
    if not isinstance(native_cwd, str) and explicit_project_root is None:
        raise ValueError("Exact Claude project directory is unavailable; pass --project-dir")
    process["project_root"] = str(root)
    existing = target.get("claude_inbox_wake")
    if existing is not None and existing != process:
        previous = _target_process_tuple(target)
        if previous == generation or existing.get("project_root") != str(root):
            raise ValueError("Claude inbox wake uses different settings; disable before changing them")
        previous_process = (reader or _process_reader())(previous[0])
        if previous_process is not None and tuple(previous_process[2:]) == previous[1:]:
            raise ValueError("The prior Claude inbox-wake process is still live")
        events = _event_summary(app, target, all_generations=True)
        if events["pending_events"] is None:
            raise ValueError(events["detail"])
        if any(events["event_counts"].get(state) for state in ("pending", "claimed", "uncertain")):
            raise ValueError("Reconcile unresolved Claude inbox wake events before refreshing this owner")

    command = _hook_command(app)
    settings, mode = _read_settings(settings_path)
    original_settings = copy.deepcopy(settings)
    for event in ("Stop", "StopFailure"):
        _add_hook(settings, event, command, async_rewake=True)
    _add_hook(settings, "SessionEnd", command)

    original_config = copy.deepcopy(config)
    target["claude_inbox_wake"] = process
    target["claude_inbox_wake_project"] = str(root)
    app.config(config)
    hf.atomic_json(app.directory / "config.json", config)
    try:
        if settings != original_settings:
            _atomic_settings(settings_path, settings, mode)
    except BaseException:
        hf.atomic_json(app.directory / "config.json", original_config)
        raise
    return {"session": session, "enabled": True, "project_settings": str(settings_path),
            "covered_until": None, "native_consent_required": True}


def _custody_digest(value):
    # The shared custody journal uses this canonical JSON encoding.
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _completed_custody(db, session, operation_id, digest):
    import hailing_frequencies as hf

    row = db.execute(
        "SELECT plan_json,plan_digest,approval_reference,state,accepted_owner_json,accepted_at "
        "FROM custody_adoption_operations WHERE operation_id=?", (operation_id,)).fetchone()
    hf.require(row is not None and row[3] == "complete",
               "A completed custody adoption operation is required")
    raw, stored_digest, approval, _, accepted_raw, accepted_at = row
    try:
        plan = json.loads(raw)
        accepted = json.loads(accepted_raw)
        hf.require(_custody_digest(plan) == stored_digest == digest and
                   plan["operation_id"] == operation_id,
                   "Exact immutable custody adoption plan digest is required")
        hf.require(plan["operation"] == "explicit_current_generation_custody_adoption" and
                   plan["schema_version"] in (1, 2) and plan["continuity"] == "not_established" and
                   isinstance(approval, str) and approval.strip() and approval == plan["approval_reference"],
                   "Custody adoption approval evidence is inconsistent")
        old_owner, current_owner = plan["old_owner"], plan["current_owner"]
        hailing = plan["hailing"]
        old, new = hailing["old_target"], hailing["new_target"]
        worktree = plan["current_owner_tuple"]["worktree"]
        hf.require(type(accepted_at) in (int, float) and math.isfinite(accepted_at) and accepted == {
            "owner": current_owner, "worktree": worktree,
            "guard": "existing exact native CMUX and hook binding", "continuity": "not_established"},
            "Completed custody adoption lacks matching current-owner acceptance")
        keys = ("harness", "session", "surface", "workspace", "started_at")
        for owner, target, owner_tuple in ((old_owner, old, plan["old_owner_tuple"]),
                                           (current_owner, new, plan["current_owner_tuple"])):
            expected = {key: target[key] for key in keys}
            hf.require(expected["harness"] == "claude" and expected["session"] == session and
                       {key: owner_tuple[key] for key in keys} == expected,
                       "Custody adoption does not name this exact Claude owner")
            if target.get("delivery_transport", "cmux") != "cmux":
                expected["delivery_transport"] = target["delivery_transport"]
            hf.require(owner == expected, "Custody adoption owner and Hailing target differ")
        hf.require(hailing["resource_id"] == session and old["cutoff"] == new["cutoff"] == hailing["cutoff"] and
                   new == {**old, **{key: current_owner[key] for key in ("surface", "workspace", "started_at")}} and
                   old["started_at"] < new["started_at"],
                   "Custody adoption does not preserve the predecessor's Hailing target")
        event = db.execute(
            "SELECT plan_digest,old_owner_digest,new_owner_digest,before_digest,after_preserved_digest,committed_at "
            "FROM custody_adoption_events WHERE operation_id=? AND resource_kind='hailing_session' AND resource_id=?",
            (operation_id, session)).fetchone()
        hf.require(event is not None and event[:5] == (
                   digest, _custody_digest(old_owner), _custody_digest(current_owner),
                   hailing["before_digest"], hailing["after_preserved_digest"]) and
                   type(event[5]) in (int, float) and math.isfinite(event[5]) and event[5] >= accepted_at,
                   "Matching committed Hailing custody adoption event is required")
        hf.require(isinstance(worktree, str) and old["claude_inbox_wake_project"] == worktree and
                   old["claude_inbox_wake"]["project_root"] == worktree and
                   old["claude_inbox_wake"]["enabled"] is True,
                   "Custody adoption does not preserve the exact opted-in Claude project")
        predecessor = _target_process_tuple(old)
        hf.require(_record_process_tuple(old["enrollment_process"]) == predecessor,
                   "Custody adoption predecessor process pins differ")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Completed custody adoption evidence is malformed") from exc
    return old, new, worktree, predecessor


def _require_predecessor_ended(predecessor, reader):
    import hailing_frequencies as hf

    previous = reader(predecessor[0])
    if previous is None:
        # A failed kernel birth lookup alone cannot distinguish absence from unreadable identity.
        try:
            os.kill(predecessor[0], 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        raise ValueError("Cannot verify that the predecessor Claude process ended")
    hf.require(len(previous) == 4, "Predecessor process birth evidence is unavailable")
    observed = _record_process_tuple(dict(zip(RECORD_PROCESS_FIELDS, (predecessor[0], *previous[2:]))))
    hf.require(observed[1:] != predecessor[1:], "The prior Claude inbox-wake process is still live")
    hf.require(observed[1:] > predecessor[1:], "Predecessor process birth evidence is ambiguous")


def _historical_events(db, session, old, predecessor):
    import hailing_frequencies as hf

    # Only strictly earlier, independently pinned events can be left held across the refresh.
    # Custody adoption does not assign a predecessor generation's unresolved wake events.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='claude_inbox_wake_events'").fetchone() is None:
        # Opt-in alone does not create a wake event table.
        hf.require(db.execute("SELECT 1 FROM batches WHERE session=? AND outcome='pending_hook' LIMIT 1",
                              (session,)).fetchone() is None,
                   "Claude inbox wake event ledger is missing for pending receipts")
        return 0
    hf.require(db.execute(
        "SELECT 1 FROM batches AS b WHERE b.session=? AND b.outcome='pending_hook' "
        "AND NOT EXISTS (SELECT 1 FROM claude_inbox_wake_events AS e "
        "WHERE e.batch_token=b.token AND e.session=b.session) LIMIT 1",
        (session,)).fetchone() is None,
        "Claude inbox wake event ledger is missing for pending receipts")
    rows = db.execute(
        "SELECT started_at,pid,pid_start_seconds,pid_start_microseconds,surface,workspace,created_at,status "
        "FROM claude_inbox_wake_events WHERE session=? AND status NOT IN ('signaled','resolved')",
        (session,)).fetchall()
    for started, pid, seconds, micros, surface, workspace, created, status in rows:
        birth = _record_process_tuple(dict(zip(RECORD_PROCESS_FIELDS, (pid, seconds, micros))))
        hf.require(status in ("pending", "claimed", "uncertain") and
                   type(started) in (int, float) and type(created) in (int, float) and
                   math.isfinite(started) and math.isfinite(created) and
                   0 <= started <= created < old["started_at"] and birth[1:] < predecessor[1:] and
                   seconds + micros / 1_000_000 <= created and
                   isinstance(surface, str) and isinstance(workspace, str) and
                   hf.identity(surface) == surface and hf.identity(workspace) == workspace,
                   "Unresolved Claude inbox wake event has current, predecessor, or ambiguous provenance")
    return len(rows)


def refresh_after_custody(app, session, operation_id, digest):
    """Refresh both exact process pins under the caller's monitor lock, without touching the ledger."""
    import hailing_frequencies as hf

    path = app.directory / "receipts.sqlite3"
    config_path = app.directory / "config.json"
    hf.require(path.is_file() and not path.is_symlink(), "Completed custody adoption journal is unavailable")
    hf.require(not config_path.is_symlink(), "Refusing symlink Hailing config")
    operation_id = str(uuid.UUID(operation_id))
    reader = _process_reader()
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("BEGIN IMMEDIATE")
        old, planned, worktree, predecessor = _completed_custody(db, session, operation_id, digest)
        hf.require(not app.custody_adoption_hold("hailing_session", session),
                   "Session is held by an explicit custody adoption")
        config = app.config()
        target = next((item for item in config["targets"] if item["session"] == session), None)
        hf.require(target is not None and target.get("harness") == "claude",
                   "Session is not an enrolled Claude target")
        record, records = _native_caller_record(app, target, session, reader=reader, allow_wake_refresh=True)
        generation = _unique_hook_process(record, records)
        hf.require(generation[1:] > predecessor[1:], "Current Claude process birth does not follow the predecessor")
        updated = copy.deepcopy(planned)
        updated["enrollment_process"] = dict(zip(RECORD_PROCESS_FIELDS, generation))
        updated["claude_inbox_wake"].update(zip(PROCESS_FIELDS, generation))
        hf.require(target in (planned, updated), "Current Hailing target differs from completed custody adoption")
        app.cmux.claude_inbox_wake_binding(updated, allow_draft=False)
        hf.verify_unique_projection(app.cmux, updated)
        # Re-read after checking CMUX input/receiving: the hook identity may have changed.
        record, records = _native_caller_record(app, target, session, reader=reader, allow_wake_refresh=True)
        hf.require(sum(isinstance(key, str) and key.upper() == session for key in records) == 1 and
                   _record_process_tuple(record) == generation,
                   "Current native Claude process is ambiguous or changed")
        cwd = record.get("cwd") or record.get("workingDirectory")
        hf.require(isinstance(cwd, str) and bool(cwd) and Path(cwd).is_absolute(),
                   "Current absolute native Claude worktree is unavailable")
        hf.require(str(Path(cwd).resolve(strict=True)) == worktree,
                   "Current native Claude worktree differs from completed custody adoption")
        _require_predecessor_ended(predecessor, reader)
        held = _historical_events(db, session, old, predecessor)
        changed = target != updated
        if changed:
            target.update(updated)
            hf.atomic_json(config_path, app.config(config))
        # No database writes: retain every receipt, lease, event, and custody record.
        db.rollback()
    return {"session": session, "enabled": True, "changed": changed, "operation_id": operation_id,
            "plan_digest": digest, "historical_unresolved_events_preserved": held}


def queue_event(db, target, messages, batch_token, now):
    import hailing_frequencies as hf

    owner = _owner_values(target)
    message_ids = [hf.identity(message["id"]) for message in messages]
    token = batch_token
    db.execute("INSERT INTO claude_inbox_wake_events(token,batch_token,session,started_at,pid,"
               "pid_start_seconds,pid_start_microseconds,surface,workspace,message_ids_json,created_at,"
               "covered_until,status,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (token, batch_token, *owner, json.dumps(message_ids), now, 0,
                "pending", "Queued for the exact Claude Stop hook; source receipt remains pending"))
    db.execute("UPDATE batches SET outcome='pending_hook',detail=? WHERE token=?",
               ("Durable exact-session Claude hook event queued; source receipt remains pending", batch_token))
    return token


def _lease_row(db, target, lease_token):
    return db.execute("SELECT status,covered_until,heartbeat_at FROM claude_inbox_wake_leases "
                      "WHERE lease_token=? AND session=? AND started_at=?",
                      (lease_token, target["session"], target["started_at"])).fetchone()


def _current_target(app, session):
    import hailing_frequencies as hf

    config = app.config()
    target = next((item for item in config["targets"] if item["session"] == session), None)
    if target is None or target.get("harness") != "claude" or not target.get("claude_inbox_wake"):
        raise ValueError("Exact Claude inbox wake opt-in is unavailable")
    if app.custody_adoption_hold("hailing_session", session):
        raise ValueError("Session is held by an explicit custody adoption")
    return target


def _pending_event(db, target):
    owner = _owner_values(target)
    row = db.execute("SELECT token,message_ids_json,created_at,covered_until,status,lease_token "
                     "FROM claude_inbox_wake_events WHERE session=? AND started_at=? AND pid=? "
                     "AND pid_start_seconds=? AND pid_start_microseconds=? AND surface=? AND workspace=? "
                     "AND status='pending' ORDER BY created_at,token LIMIT 1", owner).fetchone()
    return row


def _unread_message_ids(app, target, message_ids):
    import hailing_frequencies as hf

    rows = app.target_messages(target)
    sources = app.source_messages(target, rows)
    unread = {hf.identity(message["id"]) for message in sources
              if message.get("state") in ("queued", "delivered") and message.get("read_at") is None}
    with contextlib.closing(app.database()) as db:
        acknowledged = {row[0] for row in db.execute(
            "SELECT message FROM acknowledgements WHERE session=?", (target["session"],))}
    return [message_id for message_id in message_ids if message_id in unread and message_id not in acknowledged]


def _hook_store(app, target):
    import hailing_frequencies as hf

    path = app.cmux.hook_directory / "claude-hook-sessions.json"
    try:
        raw = hf._read_private_file(str(path), "Claude hook store", 2 * 1024 * 1024)
        store = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        raise ValueError("Claude native hook identity is unavailable") from None
    sessions = store.get("sessions") if isinstance(store, dict) else None
    if not isinstance(sessions, dict):
        raise ValueError("Claude native hook session store is unavailable")
    record = next((value for key, value in sessions.items()
                   if isinstance(key, str) and key.upper() == target["session"]), None)
    if not isinstance(record, dict):
        raise ValueError("Exact Claude native hook record is unavailable")
    if record.get("startedAt") != target["started_at"]:
        raise ValueError("Claude session generation changed")
    active_by_surface = store.get("activeSessionsBySurface")
    if not isinstance(active_by_surface, dict):
        raise ValueError("Claude native active-session binding is unavailable")
    active = active_by_surface.get(target["surface"], {})
    if not isinstance(active, dict) or active.get("sessionId", "").upper() != target["session"]:
        raise ValueError("Claude session was replaced on its native surface")
    if _unique_hook_process(record, sessions) != _target_process_tuple(target):
        raise ValueError("Native Claude process generation changed")
    return record, sessions


def _readiness(app, target):
    app.cmux.claude_inbox_wake_binding(target)
    _hook_store(app, target)


def _event_summary(app, target, owner=None, *, all_generations=False):
    path = Path(app.directory) / "receipts.sqlite3"
    if path.is_symlink():
        return {"pending_events": None, "event_counts": {},
                "detail": "Refusing symlink Hailing state database"}
    if not path.is_file():
        return {"pending_events": 0, "event_counts": {}}
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('claude_inbox_wake_leases','claude_inbox_wake_events')")}
            if "claude_inbox_wake_events" not in tables:
                return {"pending_events": 0, "event_counts": {}}
            if all_generations:
                where = "session=?"
                values = (target["session"],)
            elif owner is None:
                where = "session=? AND started_at=?"
                values = (target["session"], target["started_at"])
            else:
                where = ("session=? AND started_at=? AND pid=? AND pid_start_seconds=? "
                         "AND pid_start_microseconds=? AND surface=? AND workspace=?")
                values = owner
            pending = db.execute(
                f"SELECT COUNT(*) FROM claude_inbox_wake_events WHERE {where} AND status='pending'",
                values).fetchone()[0]
            events = db.execute(
                f"SELECT status,COUNT(*) FROM claude_inbox_wake_events WHERE {where} GROUP BY status",
                values).fetchall()
    except sqlite3.Error as exc:
        return {"pending_events": None, "event_counts": {},
                "detail": f"Could not inspect wake ledger: {type(exc).__name__}"}
    return {"pending_events": pending, "event_counts": dict(events)}


def status(app, target, now=None, *, verify_native=False):
    now = time.time() if now is None else now
    if not target.get("claude_inbox_wake"):
        return {"enabled": False,
                "coverage": "disabled" if target.get("claude_inbox_wake_project") else "not_opted_in",
                **_event_summary(app, target)}
    try:
        owner = _owner_values(target)
    except ValueError as exc:
        return {"enabled": True, "coverage": "invalid_binding", "reason": str(exc), "pending_events": 0}
    path = Path(app.directory) / "receipts.sqlite3"
    if path.is_symlink():
        return {"enabled": True, "coverage": "blocked", "reason": "Refusing symlink Hailing state database",
                "pending_events": None, "event_counts": {}}
    if not path.is_file():
        return {"enabled": True, "coverage": "unarmed", "covered_until": None,
                **_event_summary(app, target, owner)}
    uri = path.resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        tables = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
            "('claude_inbox_wake_leases','claude_inbox_wake_events')")}
        if tables != {"claude_inbox_wake_leases", "claude_inbox_wake_events"}:
            return {"enabled": True, "coverage": "unarmed", "covered_until": None,
                    **_event_summary(app, target, owner)}
        lease = db.execute("SELECT covered_until,heartbeat_at,status,detail,hook_pid,hook_start_seconds,"
                           "hook_start_microseconds FROM claude_inbox_wake_leases "
                           "WHERE session=? AND started_at=? AND pid=? AND pid_start_seconds=? "
                           "AND pid_start_microseconds=? AND surface=? AND workspace=? "
                           "ORDER BY opened_at DESC LIMIT 1", owner).fetchone()
        pending = db.execute("SELECT COUNT(*) FROM claude_inbox_wake_events WHERE session=? AND started_at=? "
                             "AND pid=? AND pid_start_seconds=? AND pid_start_microseconds=? AND surface=? "
                             "AND workspace=? AND status='pending'", owner).fetchone()[0]
        events = db.execute("SELECT status,COUNT(*) FROM claude_inbox_wake_events WHERE session=? AND started_at=? "
                            "AND pid=? AND pid_start_seconds=? AND pid_start_microseconds=? AND surface=? "
                            "AND workspace=? GROUP BY status", owner).fetchall()
    coverage = "unarmed"
    covered_until = None
    detail = None
    if lease:
        covered_until, heartbeat_at, stored_status, detail, hook_pid, hook_seconds, hook_micros = lease
        if stored_status == "covered" and covered_until <= now:
            coverage = "expired"
        elif stored_status == "covered" and 0 <= now - heartbeat_at <= HOOK_HEARTBEAT_SECONDS * 3:
            try:
                hook_process = _process_reader()(hook_pid)
                _require_process_live(target)
                if verify_native:
                    _hook_store(app, target)
            except (AttributeError, KeyError, OSError, TypeError, ValueError):
                hook_process = None
            coverage = ("covered" if hook_process is not None and
                        hook_process[2:] == (hook_seconds, hook_micros) else "stale")
        elif stored_status == "covered":
            coverage = "stale"
        else:
            coverage = stored_status
    return {"enabled": True, "coverage": coverage, "covered_until": covered_until,
            "pending_events": pending, "event_counts": dict(events), "detail": detail}


def run_hook(app, input_stream=None, error_stream=None, *, clock=time.time, sleep=time.sleep,
             timeout=HOOK_TIMEOUT_SECONDS):
    """Handle exactly one native Stop, StopFailure, or SessionEnd callback."""
    input_stream = input_stream or getattr(sys.stdin, "buffer", sys.stdin)
    error_stream = error_stream or sys.stderr
    raw = input_stream.read(64 * 1024 + 1)
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return {"outcome": "refused", "detail": "Hook payload is not valid UTF-8"}, 0
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 64 * 1024:
        return {"outcome": "refused", "detail": "Hook payload is invalid"}, 0
    try:
        payload = json.loads(raw)
    except ValueError:
        return {"outcome": "refused", "detail": "Hook payload is invalid"}, 0
    if not isinstance(payload, dict) or not isinstance(payload.get("session_id"), str):
        return {"outcome": "refused", "detail": "Exact Claude session identity is missing"}, 0
    try:
        import hailing_frequencies as hf
        session = hf.session_identity(payload["session_id"], "claude")
        target = _current_target(app, session)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return {"outcome": "refused", "detail": str(exc)[:300]}, 0

    event_name = payload.get("hook_event_name")
    now = clock()
    owner = _owner_values(target)
    if event_name == "SessionEnd":
        try:
            import hailing_frequencies as hf

            store_path = app.cmux.hook_directory / "claude-hook-sessions.json"
            raw_store = hf._read_private_file(str(store_path), "Claude hook store", 2 * 1024 * 1024)
            store = json.loads(raw_store.decode("utf-8"))
            records = store.get("sessions") if isinstance(store, dict) else None
            if not isinstance(records, dict):
                raise ValueError("Claude native hook session store is unavailable")
            record = next((value for key, value in records.items()
                           if isinstance(key, str) and key.upper() == session), None)
            if (not isinstance(record, dict) or record.get("startedAt") != target["started_at"] or
                    record.get("surfaceId", "").upper() != target["surface"] or
                    record.get("workspaceId", "").upper() != target["workspace"] or
                    _record_process_tuple(record) != _target_process_tuple(target)):
                raise ValueError("SessionEnd does not match the exact enrolled process generation")
            _require_native_caller(record, records)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            detail = str(exc)[:300]
            try:
                _record_hook_outcome(app, target, "held", detail, now)
            except (OSError, ValueError, sqlite3.Error):
                pass
            return {"outcome": "held", "detail": detail}, 0
        with app.locked(timeout=2), contextlib.closing(_private_db(app)) as db:
            changed = db.execute("UPDATE claude_inbox_wake_leases SET status='session_ended',heartbeat_at=?,detail=? "
                                 "WHERE session=? AND started_at=? AND pid=? AND pid_start_seconds=? "
                                 "AND pid_start_microseconds=? AND surface=? AND workspace=? AND status='covered'",
                                 (now, "Native Claude session ended", *owner)).rowcount
            db.commit()
        if not changed:
            _record_hook_outcome(app, target, "session_ended", "Native Claude session ended", now)
        return {"outcome": "session_ended", "session": session}, 0
    if event_name not in ("Stop", "StopFailure"):
        return {"outcome": "ignored", "detail": "Unsupported Claude hook event"}, 0
    try:
        record, sessions = _hook_store(app, target)
        _require_native_caller(record, sessions)
        _readiness(app, target)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        detail = str(exc)[:300]
        try:
            _record_hook_outcome(app, target, "held", detail, now)
        except (OSError, ValueError, sqlite3.Error):
            pass
        return {"outcome": "held", "detail": detail}, 0

    lease_token = uuid.uuid4().hex
    hook_process = os.getpid()
    try:
        process = _process_reader()(hook_process)
        if process is None:
            raise ValueError("Hook process birth evidence is unavailable")
        hook_started_seconds, hook_started_microseconds = process[2:]
        with app.locked(timeout=2), contextlib.closing(_private_db(app)) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT lease_token,covered_until,heartbeat_at,hook_pid,"
                                  "hook_start_seconds,hook_start_microseconds FROM "
                                  "claude_inbox_wake_leases WHERE session=? AND started_at=? AND pid=? "
                                  "AND pid_start_seconds=? AND pid_start_microseconds=? AND surface=? "
                                  "AND workspace=? AND status='covered' ORDER BY opened_at DESC LIMIT 1", owner).fetchone()
            existing_process = None
            if existing:
                try:
                    existing_process = _process_reader()(existing[3])
                except (OSError, ValueError):
                    pass
            if (existing and existing[1] > now and
                    0 <= now - existing[2] <= HOOK_HEARTBEAT_SECONDS * 3 and
                    existing_process is not None and
                    existing_process[2:] == (existing[4], existing[5])):
                db.commit()
                return {"outcome": "already_covered", "covered_until": existing[1]}, 0
            db.execute("UPDATE claude_inbox_wake_leases SET status='expired',detail='Coverage lease expired' "
                       "WHERE session=? AND started_at=? AND pid=? AND pid_start_seconds=? "
                       "AND pid_start_microseconds=? AND surface=? AND workspace=? AND status='covered'",
                       owner)
            covered_until = now + timeout
            db.execute("INSERT INTO claude_inbox_wake_leases(session,started_at,pid,pid_start_seconds,"
                       "pid_start_microseconds,surface,workspace,lease_token,hook_pid,hook_start_seconds,"
                       "hook_start_microseconds,opened_at,covered_until,heartbeat_at,status,detail) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (*owner, lease_token, hook_process, hook_started_seconds, hook_started_microseconds,
                        now, covered_until, now, "covered",
                        f"Armed by native {event_name}; coverage ends at {covered_until:.3f}"))
            db.commit()
    except (OSError, ValueError, sqlite3.Error) as exc:
        return {"outcome": "unavailable", "detail": str(exc)[:300]}, 0

    interrupted = {"value": False}
    previous_handlers = {}

    def stop_wait(_signal, _frame):
        interrupted["value"] = True

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            previous_handlers[sig] = signal.signal(sig, stop_wait)
        except (ValueError, OSError):
            pass
    deadline = covered_until
    last_heartbeat = now
    try:
        while clock() < deadline and not interrupted["value"]:
            now = clock()
            try:
                target = _current_target(app, session)
                with app.locked():
                    with contextlib.closing(_private_db(app)) as db:
                        db.execute("BEGIN IMMEDIATE")
                        current_lease = _lease_row(db, target, lease_token)
                        if not current_lease or current_lease[0] != "covered" or current_lease[1] <= now:
                            db.commit()
                            return {"outcome": "coverage_lost"}, 0
                        if now - last_heartbeat >= HOOK_HEARTBEAT_SECONDS:
                            db.execute("UPDATE claude_inbox_wake_leases SET heartbeat_at=? WHERE lease_token=? "
                                       "AND status='covered'", (now, lease_token))
                            last_heartbeat = now
                        event = _pending_event(db, target)
                        db.commit()
                    if event is not None:
                        event_id, ids_json, _created_at, _covered_until, _event_status, _old_lease = event
                        message_ids = json.loads(ids_json)
                        _readiness(app, target)
                        remaining = _unread_message_ids(app, target, message_ids)
                        if not remaining:
                            with contextlib.closing(_private_db(app)) as db:
                                _update_event_db(db, event_id, "resolved",
                                                 "Source messages are no longer unread or were acknowledged")
                                db.commit()
                            event = None
                        else:
                            _readiness(app, target)
                            remaining = _unread_message_ids(app, target, remaining)
                            if not remaining:
                                with contextlib.closing(_private_db(app)) as db:
                                    _update_event_db(db, event_id, "resolved",
                                                     "Source messages are no longer unread or were acknowledged")
                                    db.commit()
                                event = None
                        if event is not None:
                            now = clock()
                            with contextlib.closing(_private_db(app)) as db:
                                db.execute("BEGIN IMMEDIATE")
                                current_lease = _lease_row(db, target, lease_token)
                                if (not current_lease or current_lease[0] != "covered"
                                        or current_lease[1] <= now):
                                    db.commit()
                                    return {"outcome": "coverage_lost"}, 0
                                db.execute("UPDATE claude_inbox_wake_events SET status='claimed',lease_token=?,"
                                           "claimed_at=?,covered_until=?,message_ids_json=?,detail=? "
                                           "WHERE token=? AND status='pending'",
                                           (lease_token, now, deadline, json.dumps(remaining),
                                            "Claimed by exact native Claude hook; source receipt remains pending",
                                            event_id))
                                claimed = db.execute("SELECT changes()").fetchone()[0] == 1
                                db.commit()
                            if not claimed:
                                event = None
                if event is None:
                    sleep(HOOK_POLL_SECONDS)
                    continue
                command = app.native_wake_ack_command(target, remaining)
                notice = ("Hailing Frequencies woke this session for CMUX inbox messages. "
                          "Use the message content supplied by Claude's native CMUX hook. "
                          "At a safe checkpoint, after seeing the corresponding native messages, "
                          "acknowledge only their IDs with:\n" + command + "\n"
                          "Leave any message you did not receive unacknowledged.\n")
                try:
                    output = notice
                    written = error_stream.write(output)
                    if written != len(output):
                        raise OSError("Hook feedback write was incomplete")
                    error_stream.flush()
                except (BrokenPipeError, OSError, TypeError) as exc:
                    detail = f"Hook feedback outcome uncertain: {type(exc).__name__}"
                    _finish_event_and_lease(app, event_id, lease_token, "uncertain", detail, clock())
                    return {"outcome": "uncertain", "event": event_id}, 0
                if not _finish_event_and_lease(
                        app, event_id, lease_token, "signaled",
                        "Exact native hook feedback flushed; source receipt remains pending", clock()):
                    return {"outcome": "uncertain", "event": event_id}, 0
                return {"outcome": "signaled", "event": event_id, "message_ids": remaining}, 2
            except hf.LockBusyError:
                sleep(HOOK_POLL_SECONDS)
                continue
            except (ValueError, OSError, subprocess.SubprocessError, sqlite3.Error, KeyError, TypeError) as exc:
                _set_lease_status(app, lease_token, "held", str(exc)[:300])
                return {"outcome": "held", "detail": str(exc)[:300]}, 0
        final_state = "expired" if clock() >= deadline - 1 else "interrupted"
        _set_lease_status(app, lease_token, final_state,
                          "Finite native hook coverage ended without an event" if final_state == "expired"
                          else "Native hook waiter was interrupted")
        return {"outcome": final_state, "covered_until": deadline}, 0
    finally:
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass


def _set_lease_status(app, lease_token, status, detail):
    with app.locked(timeout=10), contextlib.closing(_private_db(app)) as db:
        db.execute("UPDATE claude_inbox_wake_leases SET status=?,heartbeat_at=?,detail=? "
                   "WHERE lease_token=? AND status='covered'", (status, time.time(), detail, lease_token))
        db.commit()


def _finish_event_and_lease(app, event_id, lease_token, status, detail, now):
    with app.locked(timeout=10), contextlib.closing(_private_db(app)) as db:
        db.execute("BEGIN IMMEDIATE")
        if not _update_event_db(db, event_id, status, detail, now=now):
            db.rollback()
            return False
        changed = db.execute("UPDATE claude_inbox_wake_leases SET status=?,heartbeat_at=?,detail=? "
                             "WHERE lease_token=? AND status='covered'",
                             (status, now, detail, lease_token)).rowcount
        if changed != 1:
            db.rollback()
            return False
        db.commit()
    return True


def _record_hook_outcome(app, target, status, detail, now):
    owner = _owner_values(target)
    hook_pid = os.getpid()
    try:
        process = _process_reader()(hook_pid)
    except (OSError, ValueError):
        process = None
    hook_seconds, hook_micros = process[2:] if process else (0, 0)
    with app.locked(timeout=2), contextlib.closing(_private_db(app)) as db:
        db.execute("INSERT INTO claude_inbox_wake_leases(session,started_at,pid,pid_start_seconds,"
                   "pid_start_microseconds,surface,workspace,lease_token,hook_pid,hook_start_seconds,"
                   "hook_start_microseconds,opened_at,covered_until,heartbeat_at,status,detail) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (*owner, uuid.uuid4().hex, hook_pid, hook_seconds, hook_micros, now, 0, now,
                    status, detail[:300]))
        db.commit()


def _update_event_db(db, event_id, status, detail, now=None):
    import hailing_frequencies as hf

    row = db.execute("SELECT session,batch_token,message_ids_json FROM claude_inbox_wake_events "
                     "WHERE token=? AND status IN ('pending','claimed')", (event_id,)).fetchone()
    if row is None:
        return False
    session, batch_token, ids_json = row
    updated = db.execute("UPDATE claude_inbox_wake_events SET status=?,signaled_at=?,detail=? "
                         "WHERE token=? AND status IN ('pending','claimed')",
                         (status, (time.time() if now is None else now) if status == "signaled" else None,
                          detail, event_id))
    if updated.rowcount != 1:
        return False
    db.execute("UPDATE batches SET outcome=?,detail=? WHERE token=?", (status, detail, batch_token))
    for message_id in json.loads(ids_json):
        db.execute("UPDATE attempts SET outcome=? WHERE session=? AND UPPER(message)=? AND kind='reminder'",
                   (status, session, hf.identity(message_id)))
    return True
