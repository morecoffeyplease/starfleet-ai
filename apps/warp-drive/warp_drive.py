#!/usr/bin/env python3
"""Small local reservation queue for agent-owned CPU work."""

import argparse
import contextlib
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import fcntl
import getpass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import sqlite3
from statistics import median
import subprocess
import sys
import threading
import time
import uuid

import host
import policy


DEFAULT_STATE = Path.home() / ".local/state/starfleet-ai/warp-drive"
DEFAULT_HAILING_STATE = Path.home() / ".local/state/starfleet-ai/hailing-frequencies"
HELPER_HEARTBEAT_SECONDS = 10
HELPER_STALE_SECONDS = 30
PREFLIGHT_TIMEOUT_SECONDS = 2
PREFLIGHT_GIT_ROOT_TIMEOUT_SECONDS = 5
STARFLEET_DIAGNOSTIC_LIMIT = 256 * 1024
SCHEDULER_INTERVAL_SECONDS = 2
ATTRIBUTION_INTERVAL_SECONDS = 30
UNMANAGED_CPU_CORES = 1.0
UNMANAGED_CPU_SECONDS = 300
UNMANAGED_CPU_PREFIX = "unmanaged-cpu:"
WORKTREE_IDENTITY_VERSION = 1
NOT_PROVIDED = object()
ATTACH_RECOVERY_HELP = (
    "Recovery, not observation. Attaching to waiting work can replace its current helper in foreground or detached mode. "
    "Foreground attach starts the command in this CLI, and redirected stdout can lose its output. "
    "With --detach, command output is appended to the private request log. Use status or inspect to observe."
)


class WarpError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise WarpError(message)


def now():
    return time.time()


def json_text(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def owner_from_args(args):
    harness = getattr(args, "harness", None)
    session = getattr(args, "session", None)
    surface = getattr(args, "surface", None)
    return canonical_owner(harness, session, surface)


def canonical_owner(harness, session, surface):
    require(harness in ("claude", "codex", "opencode"), "Specify --harness claude|codex|opencode")
    require(session and surface, "Specify the enrolled owner --session and --surface")
    return {"harness": harness, "session": canonical_session(harness, session),
            "surface": canonical_uuid(surface, "--surface")}


def canonical_session(harness, session):
    if harness == "opencode":
        require(isinstance(session, str) and re.fullmatch(r"ses_[A-Za-z0-9]+", session),
                "OpenCode --session must be the exact native ses_ ID")
        return session
    require(harness in ("claude", "codex"), "Unsupported owner harness")
    return canonical_uuid(session, "--session")


def canonical_uuid(value, name):
    try:
        return str(uuid.UUID(str(value))).upper()
    except (ValueError, AttributeError, TypeError) as exc:
        raise WarpError(f"{name} must be an observed UUID") from exc


@contextlib.contextmanager
def immediate_transaction(db):
    """Serialize a state transition before its first read without committing a caller's transaction."""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    else:
        db.commit()


def retry_sqlite_busy(operation):
    while True:
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            if not any(word in str(exc).lower() for word in ("locked", "busy")):
                raise
            time.sleep(0.25)


def safe_state_dir(path):
    path = Path(path).expanduser().absolute()
    require(not path.is_symlink(), f"Refusing symlink state directory: {path}")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def connect(state_dir):
    state_dir = safe_state_dir(state_dir)
    path = state_dir / "warp-drive.sqlite3"
    require(not path.is_symlink(), f"Refusing symlink database: {path}")
    db = sqlite3.connect(path, timeout=10)
    os.chmod(path, 0o600)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS worktrees (
            id TEXT PRIMARY KEY,
            path TEXT NOT NULL,
            device INTEGER NOT NULL,
            inode INTEGER NOT NULL,
            order_position INTEGER NOT NULL,
            served_round INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            UNIQUE(path, device, inode)
        );
        CREATE TABLE IF NOT EXISTS reservations (
            id TEXT PRIMARY KEY,
            request_key TEXT NOT NULL UNIQUE,
            content_sha256 TEXT NOT NULL,
            sequence INTEGER NOT NULL UNIQUE,
            worktree_id TEXT NOT NULL REFERENCES worktrees(id),
            repo TEXT NOT NULL,
            worktree_path TEXT NOT NULL,
            owner_harness TEXT NOT NULL,
            owner_session TEXT NOT NULL,
            owner_surface TEXT NOT NULL,
            size TEXT NOT NULL CHECK(size IN ('light','heavy')),
            family TEXT NOT NULL,
            workers INTEGER NOT NULL,
            requested_cpu_cores REAL,
            cpu_basis TEXT,
            expected_runtime REAL NOT NULL,
            command_json TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('waiting','reserved','finished','cancelled')),
            outcome TEXT,
            created_at REAL NOT NULL,
            eligible_at REAL,
            credit_seconds REAL NOT NULL DEFAULT 0,
            credit_started_at REAL,
            helper_id TEXT,
            helper_generation INTEGER NOT NULL DEFAULT 0,
            heartbeat_at REAL,
            reservation_claim TEXT,
            claim_helper_id TEXT,
            claim_generation INTEGER,
            granted_at REAL,
            started_at REAL,
            launch_intent_at REAL,
            ended_at REAL,
            exit_code INTEGER,
            lease_active INTEGER NOT NULL DEFAULT 0,
            wait_reason TEXT,
            priority INTEGER NOT NULL DEFAULT 0,
            priority_actor TEXT,
            priority_reason TEXT,
            wake_status TEXT,
            wake_detail TEXT
        );
        CREATE INDEX IF NOT EXISTS reservations_waiting ON reservations(state, eligible_at, sequence);
        CREATE INDEX IF NOT EXISTS reservations_worktree ON reservations(worktree_id, state, priority, sequence);
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at REAL NOT NULL,
            reservation_id TEXT,
            kind TEXT NOT NULL,
            data_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS events_reservation ON events(reservation_id, id);
        CREATE TABLE IF NOT EXISTS host_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at REAL NOT NULL,
            logical_cpus INTEGER NOT NULL,
            cpu_busy REAL,
            memory_pressure TEXT,
            swap_used_mb REAL,
            thermal_state TEXT,
            availability_json TEXT NOT NULL,
            source TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS host_samples_at ON host_samples(at);
        CREATE TABLE IF NOT EXISTS incidents (
            id TEXT PRIMARY KEY,
            condition_key TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL,
            opened_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            fingerprint TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            notification_status TEXT,
            notification_detail TEXT,
            notification_at REAL,
            resolved_at REAL
        );
    """)
    with immediate_transaction(db):
        columns = {row["name"] for row in db.execute("PRAGMA table_info(reservations)")}
        if "requested_cpu_cores" not in columns:
            db.execute("ALTER TABLE reservations ADD COLUMN requested_cpu_cores REAL")
        if "cpu_basis" not in columns:
            db.execute("ALTER TABLE reservations ADD COLUMN cpu_basis TEXT")
        for name in ("intent", "retry_of", "retry_reason", "cancel_reason", "preflight_json"):
            if name not in columns:
                db.execute(f"ALTER TABLE reservations ADD COLUMN {name} TEXT")
    defaults = {
        "schema_version": 1,
        "target_cpu_fraction": 0.95,
        "warning_heavy_limit": 1,
        "operator": os.environ.get("USER") or getpass.getuser() or "operator",
        "delegates": [],
        "current_round": 1,
        "last_heavy_grant": None,
        "protected_turn_request_id": None,
        "notifications_enabled": True,
        "idle_unadmitted_since": None,
    }
    with db:
        for key, value in defaults.items():
            db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES (?,?)",
                       (key, json_text(value)))
    return db


def cpu_profile_report(db, at):
    window_start = at - 7 * 86400
    min_duration = 60
    min_samples = 10
    profiles = (get_setting(db, "cpu_profiles") or {}
                if get_setting(db, "policy_version") == policy.POLICY_VERSION else {})
    cohorts = defaultdict(list)
    for row in db.execute("""
        SELECT r.family, r.workers, submitted.data_json AS submitted,
               finished.data_json AS finished, granted.data_json AS granted
        FROM reservations AS r
        LEFT JOIN events AS submitted ON submitted.id = (
            SELECT id FROM events WHERE reservation_id = r.id AND kind = 'submitted'
            ORDER BY id LIMIT 1)
        LEFT JOIN events AS finished ON finished.id = (
            SELECT id FROM events WHERE reservation_id = r.id AND kind = 'finished'
            ORDER BY id DESC LIMIT 1)
        LEFT JOIN events AS granted ON granted.id = (
            SELECT id FROM events WHERE reservation_id = r.id AND kind = 'granted'
            ORDER BY id DESC LIMIT 1)
        WHERE r.size = 'heavy' AND r.state = 'finished' AND r.outcome = 'succeeded'
            AND r.ended_at BETWEEN ? AND ?
    """, (window_start, at)):
        profile = json.loads(row["submitted"] or "{}").get("cpu_profile")
        cohorts[row["family"], row["workers"], profile].append(
            (json.loads(row["finished"] or "{}"), json.loads(row["granted"] or "{}")))

    groups = []
    for (family, workers, profile), runs in sorted(
        cohorts.items(), key=lambda item: (item[0][0], item[0][1], item[0][2] or "")
    ):
        configured = profiles.get(profile, {}).get(str(workers))
        samples, peaks, estimated_seconds, paired_cpu = [], [], [], []
        excluded = {"duration_missing": 0, "short_run": 0, "cpu_missing": 0}
        for finished, granted in runs:
            duration = finished.get("duration_seconds")
            cpu = finished.get("child_cpu_seconds")
            if not valid_cpu_measurement(duration) or duration == 0:
                excluded["duration_missing"] += 1
                continue
            if duration < min_duration:
                excluded["short_run"] += 1
                continue
            if not valid_cpu_measurement(cpu):
                excluded["cpu_missing"] += 1
                continue
            samples.append(cpu / duration)
            peak = finished.get("peak_memory_bytes")
            if valid_cpu_measurement(peak):
                peaks.append(peak)
            estimate = granted.get("estimated_cores")
            if valid_cpu_measurement(estimate) and estimate > 0:
                estimated_seconds.append(estimate * duration)
                paired_cpu.append(cpu)

        samples.sort()
        peaks.sort()
        groups.append({
            "family": family, "workers": workers, "profile": profile,
            "current_estimate_cores_before_host_cap": (
                configured["cores"] if configured else policy.estimated_cores("heavy", workers, math.inf)),
            "current_estimate_source": "profile" if configured else "fallback",
            "successful_runs": len(runs), "cpu_samples": len(samples), "excluded": excluded,
            "median_accounted_average_cores": median(samples) if samples else None,
            "p90_accounted_average_cores": (
                samples[math.ceil(0.9 * len(samples)) - 1] if len(samples) >= min_samples else None),
            "peak_child_rss_samples": len(peaks),
            "p90_peak_child_rss_bytes": (
                peaks[math.ceil(0.9 * len(peaks)) - 1] if len(peaks) >= min_samples else None),
            "paired_core_hour_samples": len(paired_cpu),
            "estimated_core_hours": sum(estimated_seconds) / 3600 if paired_cpu else None,
            "accounted_core_hours": sum(paired_cpu) / 3600 if paired_cpu else None,
        })
    return {
        "window_start": window_start, "window_end": at,
        "minimum_duration_seconds": min_duration, "minimum_percentile_samples": min_samples,
        "accounting": ("Waited-child CPU and peak child RSS exclude Docker, daemons, and orphaned "
                       "processes. Run-average CPU does not measure bursts. Peak RSS is not aggregate."),
        "groups": groups,
    }


def read_cpu_profile_report(state_dir):
    database = state_dir / "warp-drive.sqlite3"
    require(not state_dir.is_symlink() and not database.is_symlink(),
            "Refusing a symlink Warp Drive state directory or database")
    require(database.is_file(), f"No Warp Drive ledger at {database}")
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        return cpu_profile_report(db, now())


def valid_cpu_measurement(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def get_setting(db, key):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def set_setting(db, key, value):
    db.execute("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json_text(value)))


def event(db, kind, reservation_id=None, **data):
    db.execute("INSERT INTO events(at,reservation_id,kind,data_json) VALUES (?,?,?,?)",
               (now(), reservation_id, kind, json_text(data)))


def request_dict(row):
    result = dict(row)
    result["command"] = json.loads(result.pop("command_json"))
    preflight = result.pop("preflight_json", None)
    if preflight is not None:
        result["preflight"] = json.loads(preflight)
    result["owner"] = {"harness": result.pop("owner_harness"),
                       "session": result.pop("owner_session"),
                       "surface": result.pop("owner_surface")}
    return result


def owner_matches(row, owner):
    return (row["owner_harness"] == owner["harness"] and
            row["owner_session"] == owner["session"] and
            row["owner_surface"] == owner["surface"])


def owner_content(owner):
    return {"harness": owner["harness"], "session": owner["session"], "surface": owner["surface"]}


def worktree_identity(db, path):
    resolved = Path(path).expanduser().resolve()
    st = resolved.stat()
    row = db.execute("SELECT * FROM worktrees WHERE path=? AND device=? AND inode=?",
                     (str(resolved), st.st_dev, st.st_ino)).fetchone()
    if row:
        return row["id"]
    next_pos = db.execute("SELECT COALESCE(MAX(order_position),-1)+1 FROM worktrees").fetchone()[0]
    identifier = str(uuid.uuid4())
    current_round = max(1, int(get_setting(db, "current_round") or 1))
    db.execute("INSERT INTO worktrees(id,path,device,inode,order_position,served_round,created_at) VALUES (?,?,?,?,?,?,?)",
               (identifier, str(resolved), st.st_dev, st.st_ino, next_pos,
                current_round - 1, now()))
    event(db, "worktree_registered", None, worktree_id=identifier, path=str(resolved),
          identity_version=WORKTREE_IDENTITY_VERSION)
    return identifier


def current_repo(path):
    try:
        result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=1.5, check=True)
        return str(Path(result.stdout.strip()).resolve())
    except Exception:
        return str(Path(path).expanduser().resolve())


def optional_reason(value, flag):
    if value is None:
        return None
    require(isinstance(value, str) and 0 < len(value.strip()) <= 300 and value.strip().isprintable(),
            f"{flag} must be 1-300 printable characters")
    return value.strip()


def cpu_profile_name(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value),
            "CPU profile name must contain 1-64 lowercase letters, digits or hyphens")
    return value


def preflight_probe(command, cwd, failure, *, timeout=PREFLIGHT_TIMEOUT_SECONDS):
    # Omit user-controlled Git and shell startup settings.
    try:
        result = subprocess.run(
            command, cwd=cwd, env={"PATH": os.defpath, "LC_ALL": "C"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WarpError(f"{failure}: {exc}") from exc
    if result.returncode:
        detail = result.stderr.strip()[:400]
        raise WarpError(f"{failure}: {detail}" if detail else failure)
    return result.stdout.strip()


def check_preflight(preflight, cwd, command):
    worktree = Path(cwd)
    require(worktree.is_dir(), f"Worktree directory is unavailable: {cwd}")
    if preflight.get("check_paths"):
        executable = command[0]
        if (executable in ("/bin/sh", "/bin/bash") and
                len(command) > 1 and not command[1].startswith("-")):
            script = worktree / command[1]
            require(script.is_file() and os.access(script, os.R_OK),
                    f"Shell script is missing or unreadable: {command[1]!r}")
            preflight_probe([executable, "-n", str(script)], cwd,
                            f"Shell syntax check failed for {command[1]!r}")
        else:
            require("/" in command[0],
                    "--check-paths requires an explicit executable path or a supported shell script")
            path = worktree / command[0]
            require(path.is_file() and os.access(path, os.X_OK),
                    f"Executable is missing or lacks execute permission: {command[0]!r}")
    expected = preflight.get("expect_head")
    if expected is not None:
        # Prevent Git from finding a parent checkout after this worktree disappears.
        git = ["/usr/bin/git", "rev-parse"]
        top_level = preflight_probe([*git, "--show-toplevel"], cwd,
                                    "Cannot locate the requested Git worktree",
                                    timeout=PREFLIGHT_GIT_ROOT_TIMEOUT_SECONDS)
        require(Path(top_level).resolve() == worktree, f"Expected a Git worktree root at {cwd}")
        actual = preflight_probe([*git, "--verify", "HEAD"], cwd, "Cannot resolve the worktree's Git HEAD")
        require(actual == expected, f"Git HEAD mismatch: expected {expected}, found {actual}")


def check_new_submission(db, key, content):
    preflight = content.get("preflight")
    # Reservation keys are retained. Idempotent reuse keeps the original request.
    if preflight and not db.execute("SELECT 1 FROM reservations WHERE request_key=?", (key,)).fetchone():
        try:
            check_preflight(preflight, content["worktree_path"], content["command"])
        except (OSError, WarpError) as exc:
            raise WarpError(f"Preflight refused request {key!r}: {exc}") from exc


def request_content(args, owner, command):
    worktree_path = str(Path(args.worktree or os.getcwd()).expanduser().resolve())
    repo = str(Path(args.repo).expanduser().resolve()) if args.repo else current_repo(worktree_path)
    values = {
        "repo": repo,
        "worktree_path": worktree_path,
        "size": args.size,
        "family": args.family.strip(),
        "workers": int(args.workers),
        "expected_runtime": float(args.expected_runtime),
        "command": command,
    }
    requested_cpu_cores = getattr(args, "cpu_cores", None)
    cpu_basis = getattr(args, "cpu_basis", None)
    require((requested_cpu_cores is None) == (cpu_basis is None),
            "--cpu-cores and --cpu-basis must be provided together")
    if requested_cpu_cores is not None:
        require(not isinstance(requested_cpu_cores, bool),
                "--cpu-cores must be a finite positive number")
        try:
            requested_cpu_cores = float(requested_cpu_cores)
        except (TypeError, ValueError) as exc:
            raise WarpError("--cpu-cores must be a finite positive number") from exc
        require(math.isfinite(requested_cpu_cores) and requested_cpu_cores > 0,
                "--cpu-cores must be a finite positive number")
        require(isinstance(cpu_basis, str) and cpu_basis.strip(),
                "--cpu-basis must be nonempty")
        values["requested_cpu_cores"] = requested_cpu_cores
        values["cpu_basis"] = cpu_basis.strip()
    profile = getattr(args, "cpu_profile", None)
    if profile is not None:
        values["cpu_profile"] = cpu_profile_name(profile)
    intent = getattr(args, "intent", None)
    require(intent in (None, "required", "diagnostic"), "--intent must be required or diagnostic")
    if intent is not None:
        values["intent"] = intent
    retry_of = getattr(args, "retry_of", None)
    retry_reason = optional_reason(getattr(args, "retry_reason", None), "--retry-reason")
    require(retry_reason is None or retry_of is not None, "--retry-reason requires --retry-of")
    if retry_of is not None:
        values["retry_of"] = canonical_uuid(retry_of, "--retry-of").lower()
    if retry_reason is not None:
        values["retry_reason"] = retry_reason
    require(values["size"] in ("light", "heavy"), "--size must be light or heavy")
    require(values["family"], "--family must be nonempty")
    require(values["workers"] > 0, "--workers must be positive")
    require(0 < values["expected_runtime"] <= 7 * 24 * 3600,
            "--expected-runtime must be positive and no more than seven days")
    require(isinstance(command, list) and command and all(isinstance(part, str) for part in command),
            "Provide a command after --")
    check_paths = getattr(args, "check_paths", False)
    require(type(check_paths) is bool, "check_paths must be a boolean")
    expect_head = getattr(args, "expect_head", None)
    preflight = {"check_paths": True} if check_paths else {}
    if expect_head is not None:
        require(isinstance(expect_head, str) and re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", expect_head),
                "--expect-head requires a full Git commit ID")
        preflight["expect_head"] = expect_head.lower()
    if preflight:
        require(all("\0" not in arg for arg in command), "Preflight command arguments must not contain NUL")
        values["preflight"] = preflight
    return values


def require_compatible_cpu_policy(db):
    current_policy = get_setting(db, "policy_version")
    require(current_policy == policy.POLICY_VERSION,
            "Explicit CPU estimates require the compatible Warp-drive scheduler policy "
            f"{policy.POLICY_VERSION}; this state reports {current_policy or 'unknown'}. "
            "Wait for the coordinator-authorized compatible scheduler rollout before submitting or resuming this request.")


def submit_one(db, request_key, content, owner, hailing_snapshot):
    require(request_key and len(request_key) <= 200, "--key must be 1-200 characters")
    digest = hashlib.sha256(json_text(content).encode()).hexdigest()
    existing = db.execute("SELECT * FROM reservations WHERE request_key=?", (request_key,)).fetchone()
    if existing:
        worktree_id = worktree_identity(db, content["worktree_path"])
        require(existing["worktree_id"] == worktree_id,
                f"Request key {request_key!r} belongs to a different checkout identity")
        require(existing["content_sha256"] == digest,
                f"Request key {request_key!r} already names different work")
        require(owner_matches(existing, owner),
                "Request already belongs to another owner; use transfer before attaching")
        return existing["id"], False
    require_hailing_enrollment(owner, hailing_snapshot)
    worktree_id = worktree_identity(db, content["worktree_path"])
    # Hash caller input before resolving local defaults, so configuration changes
    # never change the identity or estimate of an existing request.
    profile = content.get("cpu_profile")
    if profile is not None and "requested_cpu_cores" not in content:
        profiles = get_setting(db, "cpu_profiles") or {}
        estimate = profiles.get(profile, {}).get(str(content["workers"]))
        if estimate is not None and get_setting(db, "policy_version") == policy.POLICY_VERSION:
            content = {**content, "requested_cpu_cores": estimate["cores"],
                       "cpu_basis": estimate["basis"]}
    if content.get("requested_cpu_cores") is not None:
        require_compatible_cpu_policy(db)
    if content.get("retry_of") is not None:
        predecessor = db.execute("SELECT * FROM reservations WHERE id=?", (content["retry_of"],)).fetchone()
        require(predecessor is not None and predecessor["worktree_id"] == worktree_id and
                predecessor["family"] == content["family"],
                "--retry-of must reference an existing reservation in this checkout and family")
        require(predecessor["state"] in ("finished", "cancelled") and predecessor["outcome"] != "succeeded",
                "--retry-of must reference a terminal reservation without a successful outcome")
    identifier = str(uuid.uuid4())
    sequence = db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM reservations").fetchone()[0]
    created = now()
    start_at = created
    db.execute("""INSERT INTO reservations
        (id,request_key,content_sha256,sequence,worktree_id,repo,worktree_path,
         owner_harness,owner_session,owner_surface,size,family,workers,requested_cpu_cores,
         cpu_basis,expected_runtime,
         command_json,intent,retry_of,retry_reason,preflight_json,state,created_at,eligible_at,wait_reason)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'waiting',?,?,?)""",
        (identifier, request_key, digest, sequence, worktree_id, content["repo"],
         content["worktree_path"], owner["harness"], owner["session"], owner["surface"],
         content["size"], content["family"], content["workers"],
         content.get("requested_cpu_cores"), content.get("cpu_basis"), content["expected_runtime"],
         json_text(content["command"]), content.get("intent"), content.get("retry_of"),
         content.get("retry_reason"), json_text(content["preflight"]) if "preflight" in content else None,
         created, start_at, "awaiting attached helper"))
    event(db, "submitted", identifier, request_key=request_key, sequence=sequence,
          worktree_id=worktree_id, repo=content["repo"], path=content["worktree_path"],
          size=content["size"], family=content["family"], workers=content["workers"],
          expected_runtime=content["expected_runtime"], command=content["command"],
          policy_version=policy.POLICY_VERSION,
          **{key: content[key] for key in
             ("intent", "retry_of", "retry_reason", "cpu_profile", "preflight") if key in content})
    if content.get("requested_cpu_cores") is not None:
        event(db, "cpu_estimate_declared", identifier,
              requested_cpu_cores=content["requested_cpu_cores"],
              cpu_basis=content["cpu_basis"])
    return identifier, True


def freeze_credit(db, row, at):
    if row["credit_started_at"] is None:
        return
    stop = at
    if row["heartbeat_at"] is not None:
        stop = min(stop, row["heartbeat_at"] + HELPER_STALE_SECONDS)
    start = max(row["credit_started_at"], row["eligible_at"] or at)
    gained = max(0.0, stop - start)
    db.execute("UPDATE reservations SET credit_seconds=credit_seconds+?,credit_started_at=NULL WHERE id=?",
               (gained, row["id"]))


def attach_helper(db, request_id, owner, helper_id):
    at = now()
    with immediate_transaction(db):
        row = db.execute("SELECT * FROM reservations WHERE id=? OR request_key=?",
                         (request_id, request_id)).fetchone()
        require(row is not None, "Reservation not found")
        require(owner_matches(row, owner), "Current owner does not match; transfer this reservation first")
        if (row["requested_cpu_cores"] is not None and
                row["state"] in ("waiting", "reserved") and row["launch_intent_at"] is None):
            require_compatible_cpu_policy(db)
        require(row["state"] not in ("cancelled",), "Reservation is cancelled")
        if row["state"] == "finished":
            return row["id"], row["helper_generation"], "finished"
        freeze_credit(db, row, at)
        generation = row["helper_generation"] + 1
        if row["state"] == "reserved" and row["launch_intent_at"] is not None:
            event(db, "helper_attached_to_running_or_uncertain", row["id"], helper_id=helper_id,
                  existing_claim=row["reservation_claim"], launch_intent_at=row["launch_intent_at"])
            return row["id"], generation - 1, "monitor-only"
        claim = str(uuid.uuid4()) if row["state"] == "reserved" else row["reservation_claim"]
        credit_start = max(at, row["eligible_at"] or at) if row["state"] == "waiting" else None
        cursor = db.execute("""UPDATE reservations SET helper_id=?,helper_generation=?,heartbeat_at=?,
            credit_started_at=?,reservation_claim=COALESCE(?,reservation_claim),
            claim_helper_id=CASE WHEN state='reserved' THEN ? ELSE claim_helper_id END,
            claim_generation=CASE WHEN state='reserved' THEN ? ELSE claim_generation END
            WHERE id=? AND state IN ('waiting','reserved') AND launch_intent_at IS NULL""",
            (helper_id, generation, at, credit_start, claim, helper_id, generation, row["id"]))
        require(cursor.rowcount == 1, "Reservation changed while attaching; retry with current status")
        event(db, "helper_attached", row["id"], helper_id=helper_id, generation=generation,
              preserved_credit_seconds=row["credit_seconds"])
        return row["id"], generation, "attached"


def helper_heartbeat(db, request_id, helper_id, generation):
    at = now()
    with immediate_transaction(db):
        cur = db.execute("UPDATE reservations SET heartbeat_at=? WHERE id=? AND helper_id=? AND helper_generation=? AND state IN ('waiting','reserved')",
                         (at, request_id, helper_id, generation))
        return cur.rowcount == 1


def current_request(db, request_id):
    row = db.execute("SELECT * FROM reservations WHERE id=? OR request_key=?", (request_id, request_id)).fetchone()
    require(row is not None, "Reservation not found")
    return row


def host_sample(db, source="native", fixture=None):
    sample = fixture or host.snapshot()
    at = float(sample.get("at", now()))
    cpus = int(sample.get("logical_cpus") or os.cpu_count() or 1)
    busy = sample.get("cpu_busy")
    pressure = policy.memory_severity(sample.get("memory_pressure"))
    swap_used = sample.get("swap_used_mb")
    thermal = sample.get("thermal_state")
    availability = dict(sample.get("availability") or {
        "cpu": busy is not None, "memory_pressure": pressure != "unknown",
        "swap": swap_used is not None, "thermal": thermal is not None,
    })
    availability["memory_pressure"] = pressure != "unknown"
    if busy is not None:
        busy = max(0.0, min(1.0, float(busy)))
    with immediate_transaction(db):
        db.execute("INSERT INTO host_samples(at,logical_cpus,cpu_busy,memory_pressure,swap_used_mb,thermal_state,availability_json,source) VALUES (?,?,?,?,?,?,?,?)",
                   (at, cpus, busy, pressure, swap_used, thermal, json_text(availability), source))
        if source == "native":
            event(db, "host_sample", None, logical_cpus=cpus, cpu_busy=busy,
                  memory_pressure=pressure, swap_used_mb=swap_used, thermal_state=thermal,
                  availability=availability)
    return {"at": at, "logical_cpus": cpus, "cpu_busy": busy,
            "memory_pressure": pressure, "swap_used_mb": swap_used,
            "thermal_state": thermal, "availability": availability, "source": source}


def fresh_host_window(db, at):
    rows = db.execute("SELECT * FROM host_samples WHERE at>=? ORDER BY at", (at - 30,)).fetchall()
    if not rows:
        return None, None, False
    latest = rows[-1]
    latest_age = max(0.0, at - latest["at"])
    values = [row["cpu_busy"] for row in rows if row["cpu_busy"] is not None]
    mean_busy = sum(values) / len(values) if values else None
    fresh = latest_age <= 6 and latest["cpu_busy"] is not None
    return latest, mean_busy, fresh


def waiting_credit(row, at):
    accrued = row["credit_seconds"]
    if row["credit_started_at"] is not None:
        start = max(row["credit_started_at"], row["eligible_at"] or at)
        accrued += max(0.0, min(at, (row["heartbeat_at"] or at) + HELPER_STALE_SECONDS) - start)
    return accrued


def set_wait_reason(db, row, reason):
    if row["wait_reason"] == reason:
        return
    db.execute("UPDATE reservations SET wait_reason=? WHERE id=?", (reason, row["id"]))
    event(db, "wait_reason_changed", row["id"], old_reason=row["wait_reason"], reason=reason)


def active_aged_escape_request_ids(db, active):
    escaped = []
    for job in active:
        if job["size"] != "heavy":
            continue
        grant = db.execute("""SELECT data_json FROM events WHERE reservation_id=? AND kind='granted'
            ORDER BY id DESC LIMIT 1""", (job["id"],)).fetchone()
        if grant and json.loads(grant["data_json"]).get("decision") == \
                "aged heavy escape with meaningful host headroom":
            escaped.append(job["id"])
    return sorted(escaped)


def reserved_claim_counts(db):
    counts = {"heavy": 0, "light": 0}
    for row in db.execute("SELECT size,count(*) AS count FROM reservations WHERE state='reserved' GROUP BY size"):
        if row["size"] in counts:
            counts[row["size"]] = row["count"]
    return counts


def protected_turn_target(db, ready, unserved, *, at, target_cores, projected_cores,
                          current_projected_cores, light_ready, pressure, sample_fresh,
                          last_heavy_grant, active_heavy_cores, active_managed_cores,
                          active_worktree_ids, active_aged_escape_count):
    """Return (target, continuing, settling) from one live admission view."""
    if policy.memory_restricts_admission(pressure):
        return None, False, False
    if active_aged_escape_count > 0:
        return None, False, False

    def decide(row, grant_at=last_heavy_grant):
        return policy.admission_decision(
            row,
            target_cores=target_cores, projected_cores=projected_cores,
            light_ready=light_ready, pressure=pressure,
            sample_fresh=sample_fresh, now=at, last_heavy_grant=grant_at,
            heavy_wait_seconds=waiting_credit(row, at),
            active_heavy_cores=active_heavy_cores,
            active_managed_cores=active_managed_cores,
            active_aged_escape_count=active_aged_escape_count)

    unserved_by_id = {row["id"]: row for row in unserved}
    stored_id = get_setting(db, "protected_turn_request_id")
    if stored_id:
        candidate = unserved_by_id.get(stored_id)
        if candidate and candidate["size"] == "heavy" and \
                waiting_credit(candidate, at) >= 120 and \
                candidate["worktree_id"] not in active_worktree_ids:
            allowed, reason, _estimate, should_drain = decide(candidate)
            if not sample_fresh:
                return candidate, True, False
            escape_allowed = allowed and reason == "aged heavy escape with meaningful host headroom"
            heavy_budget = target_cores
            if light_ready:
                heavy_budget -= min(1.0, target_cores / 2)
            settling = (current_projected_cores is not None and
                        current_projected_cores <= heavy_budget / 2 and
                        (projected_cores > heavy_budget / 2 or
                         reason == "heavy startup observation interval"))
            if should_drain or escape_allowed or settling:
                return candidate, True, settling and not (escape_allowed or should_drain)

    aged_candidates = sorted((row for row in unserved if row["size"] == "heavy" and
                              waiting_credit(row, at) >= 120 and
                              row["worktree_id"] not in active_worktree_ids),
                             key=lambda row: (-waiting_credit(row, at), row["order_position"],
                                              row["sequence"], row["id"]))
    for candidate in aged_candidates:
        _allowed, reason, _estimate, should_drain = decide(candidate)
        if not should_drain:
            continue
        serviceable_peer = False
        for peer in unserved:
            if peer["id"] == candidate["id"] or peer["size"] != "heavy" or \
                    peer["worktree_id"] == candidate["worktree_id"] or \
                    peer["worktree_id"] in active_worktree_ids:
                continue
            peer_allowed, peer_reason, _peer_estimate, _peer_drain = decide(peer)
            if peer_allowed:
                serviceable_peer = True
                break
            if peer_reason == "heavy startup observation interval":
                allowed_without_spacing, _reason, _estimate, _drain = decide(peer, grant_at=None)
                if allowed_without_spacing:
                    serviceable_peer = True
                    break
        if not serviceable_peer:
            return candidate, False, False
    return None, False, False


def scheduler_pass(db, sample=None, permit_grants=True):
    if get_setting(db, "policy_version") != policy.POLICY_VERSION:
        set_setting(db, "policy_version", policy.POLICY_VERSION)
    at = now()
    if sample is None:
        sample = host_sample(db)
    latest, mean_busy, fresh = fresh_host_window(db, at)
    if latest is not None:
        cpus = latest["logical_cpus"]
        pressure = policy.memory_severity(latest["memory_pressure"])
        current_busy = latest["cpu_busy"]
    else:
        cpus, pressure, current_busy = os.cpu_count() or 1, "unknown", None
    target_cores = cpus * float(get_setting(db, "target_cpu_fraction") or 0.95)
    sample_busy = max(current_busy or 0.0, mean_busy or 0.0) if mean_busy is not None else current_busy
    observed_cores = (sample_busy or 0.0) * cpus
    active = db.execute("SELECT * FROM reservations WHERE state='reserved' AND lease_active=1").fetchall()
    # Keep new grants projected until a later sample has time to reflect command startup.
    unreflected = 0.0
    for job in active:
        start = job["started_at"] or job["granted_at"]
        if latest is None or start is None or latest["at"] < start + 10:
            unreflected += policy.request_estimate(job, target_cores)
    projected = observed_cores + unreflected
    ready = db.execute("""SELECT r.*,w.order_position,w.served_round FROM reservations r
        JOIN worktrees w ON w.id=r.worktree_id
        WHERE r.state='waiting' AND r.eligible_at IS NOT NULL AND r.eligible_at<=?
        AND r.heartbeat_at>=? ORDER BY w.order_position,r.sequence""",
        (at, at - HELPER_STALE_SECONDS)).fetchall()
    eligible = []
    for row in ready:
        if row["credit_started_at"] is None:
            db.execute("UPDATE reservations SET credit_started_at=? WHERE id=?", (max(at, row["eligible_at"]), row["id"]))
            row = db.execute("SELECT r.*,w.order_position,w.served_round FROM reservations r JOIN worktrees w ON w.id=r.worktree_id WHERE r.id=?", (row["id"],)).fetchone()
        eligible.append(row)
    if get_setting(db, "current_round") is None:
        set_setting(db, "current_round", 1)
    current_round = int(get_setting(db, "current_round"))
    eligible_worktrees = {row["worktree_id"] for row in eligible}
    unserved = [row for row in eligible if row["served_round"] < current_round]
    if not unserved and eligible:
        current_round += 1
        set_setting(db, "current_round", current_round)
        unserved = eligible
    request_rows = []
    for row in unserved:
        request_rows.append({"row": row, "boosted": bool(row["priority"]),
                             "credit": waiting_credit(row, at),
                             "sequence": row["sequence"],
                             "position": row["order_position"]})
    request_rows.sort(key=policy.request_order_key)
    light_ready = any(row["size"] == "light" for row in ready)
    active_heavy_cores = sum(policy.request_estimate(job, target_cores)
                             for job in active if job["size"] == "heavy")
    active_managed_cores = sum(policy.request_estimate(job, target_cores)
                               for job in active)
    active_light_jobs = [job for job in active if job["size"] == "light"]
    reserved_counts = reserved_claim_counts(db)
    warning_heavy_limit = get_setting(db, "warning_heavy_limit")
    active_worktree_ids = {job["worktree_id"] for job in active}
    active_aged_escape_count = len(active_aged_escape_request_ids(db, active))
    current_projected = ((current_busy or 0.0) * cpus + unreflected
                         if fresh and current_busy is not None else None)
    stored_target_id = get_setting(db, "protected_turn_request_id")
    protected_target, continuing_protection, settling_protection = protected_turn_target(
        db, ready, unserved, at=at, target_cores=target_cores,
        projected_cores=projected, current_projected_cores=current_projected,
        light_ready=light_ready, pressure=pressure,
        sample_fresh=fresh and mean_busy is not None,
        last_heavy_grant=get_setting(db, "last_heavy_grant"),
        active_heavy_cores=active_heavy_cores,
        active_managed_cores=active_managed_cores,
        active_worktree_ids=active_worktree_ids,
        active_aged_escape_count=active_aged_escape_count)
    if stored_target_id and (protected_target is None or
                             protected_target["id"] != stored_target_id):
        set_setting(db, "protected_turn_request_id", None)
    if continuing_protection:
        target_id = protected_target["id"]
        request_rows.sort(key=lambda item: (0 if item["row"]["id"] == target_id else 1,
                                            *policy.request_order_key(item)))
    granted = None
    decision_log = []
    def try_grant(items):
        nonlocal projected
        for item in items:
            row = item["row"]
            if continuing_protection and row["id"] != protected_target["id"]:
                reason = None
                if row["size"] == "heavy":
                    reason = f"heavy backfill held for aged request {protected_target['id']}"
                elif row["size"] == "light" and active_light_jobs:
                    reason = (f"light backfill held for aged request {protected_target['id']} "
                              "while light work is active")
                elif row["size"] == "light" and settling_protection:
                    reason = (f"light backfill held for aged request {protected_target['id']} "
                              "while the observed CPU window settles")
                if reason is not None:
                    estimate = policy.request_estimate(row, target_cores,
                                                       light_ready=light_ready)
                    set_wait_reason(db, row, reason)
                    decision_log.append({"request_id": row["id"], "reason": reason,
                                         "estimate_cores": estimate, "allowed": False})
                    continue
            allowed, reason, estimate, _draining = policy.admission_decision(
                row,
                target_cores=target_cores, projected_cores=projected,
                light_ready=light_ready, pressure=pressure,
                sample_fresh=fresh and mean_busy is not None, now=at,
                last_heavy_grant=get_setting(db, "last_heavy_grant"),
                heavy_wait_seconds=waiting_credit(row, at),
                active_heavy_cores=active_heavy_cores,
                active_managed_cores=active_managed_cores,
                active_aged_escape_count=active_aged_escape_count,
                reserved_claim_counts=reserved_counts,
                warning_heavy_limit=warning_heavy_limit)
            if allowed and permit_grants:
                claim = str(uuid.uuid4())
                db.execute("UPDATE reservations SET state='reserved',reservation_claim=?,claim_helper_id=helper_id,claim_generation=helper_generation,granted_at=?,lease_active=1,wait_reason=NULL WHERE id=? AND state='waiting'",
                           (claim, at, row["id"]))
                db.execute("UPDATE worktrees SET served_round=? WHERE id=?",
                           (current_round, row["worktree_id"]))
                if row["size"] == "heavy":
                    set_setting(db, "last_heavy_grant", at)
                event(db, "granted", row["id"], claim=claim, worktree_id=row["worktree_id"],
                      round=current_round, estimated_cores=estimate,
                      policy_version=policy.POLICY_VERSION, cpu_busy=current_busy,
                      memory_pressure=pressure,
                      cpu_30s_mean=mean_busy, projected_cores=projected,
                      target_cores=target_cores, decision=reason,
                      requested_cpu_cores=row["requested_cpu_cores"],
                      cpu_basis=row["cpu_basis"])
                projected += estimate
                if row["size"] == "light":
                    active_light_jobs.append(row)
                reserved_counts[row["size"]] += 1
                return row["id"]
            set_wait_reason(db, row, reason)
            decision_log.append({"request_id": row["id"], "reason": reason,
                                 "estimate_cores": estimate, "allowed": allowed})
        return None

    granted = try_grant(request_rows)
    if granted is not None:
        if continuing_protection and protected_target is not None and granted != protected_target["id"]:
            # A light backfill may use its one available slot without erasing the aged turn.
            reason = (f"settling observed CPU window for aged request {protected_target['id']}"
                      if settling_protection else
                      f"draining managed work for aged request {protected_target['id']}")
            set_wait_reason(db, protected_target, reason)
        else:
            protected_target = None
            set_setting(db, "protected_turn_request_id", None)
    if granted is None and protected_target is not None:
        target_id = protected_target["id"]
        set_setting(db, "protected_turn_request_id", target_id)
        target_reason = (f"settling observed CPU window for aged request {target_id}"
                         if settling_protection else
                         f"draining managed work for aged request {target_id}")
        set_wait_reason(db, protected_target, target_reason)
        for row in eligible:
            if row["size"] != "heavy" or row["id"] == target_id:
                continue
            allowed, reason, estimate, _draining = policy.admission_decision(
                row,
                target_cores=target_cores, projected_cores=projected,
                light_ready=light_ready, pressure=pressure,
                sample_fresh=fresh and mean_busy is not None, now=at,
                last_heavy_grant=get_setting(db, "last_heavy_grant"),
                heavy_wait_seconds=waiting_credit(row, at),
                active_heavy_cores=active_heavy_cores,
                active_managed_cores=active_managed_cores,
                active_aged_escape_count=active_aged_escape_count,
                reserved_claim_counts=reserved_counts,
                warning_heavy_limit=warning_heavy_limit)
            if row["size"] == "heavy":
                reason = f"heavy backfill held for aged request {target_id}"
            set_wait_reason(db, row, reason)
            if row["size"] == "heavy" and allowed:
                decision_log.append({"request_id": row["id"], "reason": reason,
                                     "estimate_cores": estimate, "allowed": False})
        light_backfill = [row for row in eligible if row["size"] == "light" and
                          row["served_round"] >= current_round]
        if settling_protection:
            for row in light_backfill:
                set_wait_reason(db, row,
                    f"light backfill held for aged request {target_id} while the observed CPU window settles")
            light_backfill = []
        elif active_light_jobs:
            for row in light_backfill:
                set_wait_reason(db, row,
                    f"light backfill held for aged request {target_id} while light work is active")
            light_backfill = []
        light_items = [{"row": row, "boosted": bool(row["priority"]),
                        "credit": waiting_credit(row, at), "sequence": row["sequence"],
                        "position": row["order_position"]} for row in light_backfill]
        light_items.sort(key=policy.request_order_key)
        granted = try_grant(light_items)
    if (granted is None and protected_target is None and request_rows and
            any(row["served_round"] >= current_round for row in ready)):
        # A worktree skipped for capacity must not pin the round ahead of already-served peers.
        current_round += 1
        set_setting(db, "current_round", current_round)
        event(db, "round_advanced_after_capacity_skip", None, round=current_round,
              skipped_request_ids=[item["row"]["id"] for item in request_rows])
        backfill = [{"row": row, "boosted": bool(row["priority"]),
                     "credit": waiting_credit(row, at), "sequence": row["sequence"],
                     "position": row["order_position"]} for row in eligible]
        backfill.sort(key=policy.request_order_key)
        granted = try_grant(backfill)
    headroom_available = False
    if fresh and mean_busy is not None:
        headroom_available = any(policy.admission_decision(
            row,
            target_cores=target_cores, projected_cores=projected,
            light_ready=light_ready, pressure=pressure,
            sample_fresh=True, now=at, last_heavy_grant=None,
            heavy_wait_seconds=0, active_heavy_cores=active_heavy_cores,
            active_managed_cores=active_managed_cores,
            active_aged_escape_count=active_aged_escape_count,
            reserved_claim_counts=reserved_counts,
            warning_heavy_limit=warning_heavy_limit)[0] for row in ready)
    stalled_candidates = []
    if (granted is None and headroom_available and not active and
            protected_target is None):
        for row in ready:
            allowed, reason, estimate, _draining = policy.admission_decision(
                row,
                target_cores=target_cores, projected_cores=projected,
                light_ready=light_ready, pressure=pressure,
                sample_fresh=fresh and mean_busy is not None, now=at,
                last_heavy_grant=get_setting(db, "last_heavy_grant"),
                heavy_wait_seconds=waiting_credit(row, at),
                active_heavy_cores=active_heavy_cores,
                active_managed_cores=active_managed_cores,
                active_aged_escape_count=active_aged_escape_count,
                reserved_claim_counts=reserved_counts,
                warning_heavy_limit=warning_heavy_limit)
            stalled_candidates.append({"request_id": row["id"],
                "estimate_cores": estimate,
                "reason": ("policy permitted admission but scheduler did not grant"
                           if allowed else reason)})
    incident = db.execute("SELECT * FROM incidents WHERE condition_key='ready-demand-unadmitted' AND status='open'").fetchone()
    continuing_incident = False
    if incident:
        prior_ids = set(json.loads(incident["evidence_json"]).get("ready_request_ids", []))
        if headroom_available and protected_target is None:
            for row in ready:
                if row["id"] not in prior_ids or row["id"] == granted:
                    continue
                allowed, _reason, _estimate, _draining = policy.admission_decision(
                    row,
                    target_cores=target_cores, projected_cores=projected,
                    light_ready=light_ready, pressure=pressure,
                    sample_fresh=fresh and mean_busy is not None, now=at,
                    last_heavy_grant=get_setting(db, "last_heavy_grant"),
                    heavy_wait_seconds=waiting_credit(row, at),
                    active_heavy_cores=active_heavy_cores,
                    active_managed_cores=active_managed_cores,
                    active_aged_escape_count=active_aged_escape_count,
                    reserved_claim_counts=reserved_counts,
                    warning_heavy_limit=warning_heavy_limit)
                if allowed:
                    continuing_incident = True
                    break
    if stalled_candidates:
        started = get_setting(db, "idle_unadmitted_since")
        if started is None:
            set_setting(db, "idle_unadmitted_since", at)
        elif at - float(started) >= 60:
            record_incident(db, "ready-demand-unadmitted", {
                "ready_request_ids": [item["request_id"] for item in stalled_candidates],
                "estimated_cores": {item["request_id"]: item["estimate_cores"]
                                    for item in stalled_candidates},
                "waiting_reasons": {item["request_id"]: item["reason"]
                                    for item in stalled_candidates},
                "protected_target_id": None,
            })
    else:
        if not continuing_incident:
            set_setting(db, "idle_unadmitted_since", None)
            if incident:
                resolve_incident(db, "ready-demand-unadmitted")
    return {"sample": sample, "cpu_30s_mean": mean_busy, "projected_cores": projected,
            "target_cores": target_cores, "ready_count": len(ready), "granted": granted,
            "protected_target_id": protected_target["id"] if protected_target else None,
            "decisions": decision_log}


def record_incident(db, condition_key, evidence):
    at = now()
    fingerprint = hashlib.sha256(json_text(evidence).encode()).hexdigest()
    old = db.execute("SELECT * FROM incidents WHERE condition_key=?", (condition_key,)).fetchone()
    if old and old["status"] == "open":
        if condition_key == "ready-demand-unadmitted" and old["fingerprint"] != fingerprint:
            db.execute("UPDATE incidents SET updated_at=?,fingerprint=?,evidence_json=? WHERE id=?",
                       (at, fingerprint, json_text(evidence), old["id"]))
            event(db, "incident_observation", None, incident_id=old["id"],
                  condition=condition_key, evidence=evidence)
        return old["id"]
    if old:
        db.execute("""UPDATE incidents SET status='open',opened_at=?,updated_at=?,fingerprint=?,
            evidence_json=?,notification_status=NULL,notification_detail=NULL,notification_at=NULL,
            resolved_at=NULL WHERE id=?""",
            (at, at, fingerprint, json_text(evidence), old["id"]))
        event(db, "incident_reopened", None, incident_id=old["id"], condition=condition_key,
              evidence=evidence)
        return old["id"]
    incident_id = str(uuid.uuid4())
    db.execute("INSERT INTO incidents(id,condition_key,status,opened_at,updated_at,fingerprint,evidence_json) VALUES (?,?, 'open',?,?,?,?)",
               (incident_id, condition_key, at, at, fingerprint, json_text(evidence)))
    event(db, "incident_opened", None, incident_id=incident_id, condition=condition_key,
          evidence=evidence)
    return incident_id


def resolve_incident(db, condition_key, detail="condition cleared"):
    old = db.execute("SELECT id FROM incidents WHERE condition_key=? AND status='open'", (condition_key,)).fetchone()
    if old:
        db.execute("UPDATE incidents SET status='resolved',resolved_at=?,updated_at=? WHERE id=?",
                   (now(), now(), old["id"]))
        event(db, "incident_resolved", None, incident_id=old["id"], condition=condition_key, detail=detail)


def admission_diagnostics(db, at=None, focus_request_id=None):
    at = now() if at is None else at
    latest, mean_busy, fresh = fresh_host_window(db, at)
    cpus = int(latest["logical_cpus"]) if latest else os.cpu_count() or 1
    target_cores = cpus * float(get_setting(db, "target_cpu_fraction") or 0.95)
    pressure = policy.memory_severity(latest["memory_pressure"]) if latest else "unknown"
    current_busy = latest["cpu_busy"] if latest else None
    sample_busy = max(current_busy or 0.0, mean_busy or 0.0) if mean_busy is not None else current_busy
    observed_cores = (sample_busy or 0.0) * cpus
    active = db.execute("""SELECT r.*,w.order_position,w.served_round FROM reservations r
        JOIN worktrees w ON w.id=r.worktree_id
        WHERE r.state='reserved' AND r.lease_active=1 ORDER BY r.granted_at,r.id""").fetchall()
    unreflected = 0.0
    active_contributors = []
    for job in active:
        start = job["started_at"] or job["granted_at"]
        estimate = policy.request_estimate(job, target_cores)
        unreflected_job = latest is None or start is None or latest["at"] < start + 10
        unreflected_estimate = estimate if unreflected_job else 0.0
        unreflected += unreflected_estimate
        active_contributors.append({
            "request_id": job["id"], "worktree_id": job["worktree_id"],
            "size": job["size"], "workers": job["workers"],
            "requested_cpu_cores": job["requested_cpu_cores"],
            "estimated_cores": round(estimate, 2),
            "unreflected_cores": round(unreflected_estimate, 2),
            "cpu_basis": job["cpu_basis"],
            "started_at": job["started_at"], "granted_at": job["granted_at"]})
    projected = observed_cores + unreflected
    ready = db.execute("""SELECT r.*,w.order_position,w.served_round FROM reservations r
        JOIN worktrees w ON w.id=r.worktree_id
        WHERE r.state='waiting' AND r.eligible_at IS NOT NULL AND r.eligible_at<=?
        AND r.heartbeat_at>=? ORDER BY w.order_position,r.sequence""",
        (at, at - HELPER_STALE_SECONDS)).fetchall()
    light_ready = any(row["size"] == "light" for row in ready)
    heavy_budget = target_cores
    if light_ready:
        heavy_budget -= min(1.0, target_cores / 2)
    active_heavy_cores = sum(policy.request_estimate(job, target_cores)
                             for job in active if job["size"] == "heavy")
    active_managed_cores = sum(policy.request_estimate(job, target_cores)
                               for job in active)
    active_light_jobs = [job for job in active if job["size"] == "light"]
    reserved_counts = reserved_claim_counts(db)
    warning_heavy_limit = get_setting(db, "warning_heavy_limit")
    active_escape_ids = active_aged_escape_request_ids(db, active)
    active_aged_escape_count = len(active_escape_ids)
    current_projected = ((current_busy or 0.0) * cpus + unreflected
                         if fresh and current_busy is not None else None)
    current_round = int(get_setting(db, "current_round") or 1)
    unserved = [row for row in ready if row["served_round"] < current_round]
    has_unserved = bool(unserved)
    selection_round = current_round
    if not unserved and ready:
        selection_round += 1
        unserved = ready
    protected_target, continuing_protection, settling_protection = protected_turn_target(
        db, ready, unserved, at=at, target_cores=target_cores,
        projected_cores=projected, current_projected_cores=current_projected,
        light_ready=light_ready, pressure=pressure,
        sample_fresh=fresh and mean_busy is not None,
        last_heavy_grant=get_setting(db, "last_heavy_grant"),
        active_heavy_cores=active_heavy_cores,
        active_managed_cores=active_managed_cores,
        active_worktree_ids={job["worktree_id"] for job in active},
        active_aged_escape_count=active_aged_escape_count)
    protected_target_id = protected_target["id"] if protected_target else None

    def diagnostic_order_key(row):
        return policy.request_order_key({"row": row, "boosted": bool(row["priority"]),
            "credit": waiting_credit(row, at), "sequence": row["sequence"],
            "position": row["order_position"]})

    ordered_ready = sorted(ready, key=diagnostic_order_key)
    if continuing_protection:
        ordered_ready.sort(key=lambda row: (0 if row["id"] == protected_target_id else 1,
                                            diagnostic_order_key(row)))
    protected_wait_reason = None
    if protected_target is not None:
        if not fresh or mean_busy is None:
            protected_wait_reason = "host sample stale or unavailable"
        elif settling_protection:
            protected_wait_reason = f"settling observed CPU window for aged request {protected_target_id}"
        else:
            protected_wait_reason = f"draining managed work for aged request {protected_target_id}"
    worktree_turns = {}
    candidates = []
    last_heavy_grant = get_setting(db, "last_heavy_grant")
    for row in ordered_ready:
        worktree_turn = worktree_turns.setdefault(row["worktree_id"], {
            "worktree_id": row["worktree_id"],
            "manual_order_position": row["order_position"],
            "served_round": row["served_round"],
            "ordering_served_round": policy.ordering_served_round(row["served_round"]),
            "eligible_request_ids": [],
            "eligible_this_selection_round": row["served_round"] < selection_round})
        worktree_turn["eligible_request_ids"].append(row["id"])
        estimate = policy.request_estimate(row, target_cores,
                                           light_ready=light_ready)
        _allowed, policy_reason, _estimate, _draining = policy.admission_decision(
            row,
            target_cores=target_cores, projected_cores=projected,
            light_ready=light_ready, pressure=pressure,
            sample_fresh=fresh and mean_busy is not None, now=at,
            last_heavy_grant=last_heavy_grant,
            heavy_wait_seconds=waiting_credit(row, at),
            active_heavy_cores=active_heavy_cores,
            active_managed_cores=active_managed_cores,
            active_aged_escape_count=active_aged_escape_count,
            reserved_claim_counts=reserved_counts,
            warning_heavy_limit=warning_heavy_limit)
        reason = policy_reason
        target_id = None
        if row["id"] == protected_target_id:
            reason = protected_wait_reason
            target_id = protected_target_id
        elif protected_target_id is not None and continuing_protection and (
                row["size"] == "heavy" or
                (row["size"] == "light" and (active_light_jobs or settling_protection))):
            target_id = protected_target_id
            if row["size"] == "heavy":
                reason = f"heavy backfill held for aged request {protected_target_id}"
            elif active_light_jobs:
                reason = (f"light backfill held for aged request {protected_target_id} "
                          "while light work is active")
            else:
                reason = (f"light backfill held for aged request {protected_target_id} "
                          "while the observed CPU window settles")
        elif has_unserved and row["served_round"] >= current_round:
            reason = "worktree already received its turn this round"
        blocker = None
        if target_id is not None and row["id"] != protected_target_id:
            blocker = {"kind": "protected_backfill_target", "request_ids": [target_id]}
        elif reason == "worktree already received its turn this round":
            blocker = {"kind": "worktree_round", "request_ids": []}
        elif reason == "aged escape limit reached":
            blocker = {"kind": "aged_escape_limit", "request_ids": active_escape_ids}
        elif reason == "host target leaves insufficient heavy capacity":
            blocker = {"kind": "host_capacity", "request_ids": []}
        elif policy_reason == "host sample stale or unavailable":
            blocker = {"kind": "host_sample", "request_ids": []}
        elif policy.is_memory_block_reason(policy_reason):
            blocker = {"kind": "memory_pressure", "severity": pressure,
                       "request_ids": []}
        elif policy_reason in ("host target has no room for light work",
                               "host target leaves insufficient heavy capacity"):
            blocker = {"kind": "host_capacity", "request_ids": []}
        elif policy_reason == "heavy startup observation interval":
            blocker = {"kind": "startup_observation", "request_ids": []}
        candidates.append({"request_id": row["id"], "worktree_id": row["worktree_id"],
                           "size": row["size"], "workers": row["workers"],
                           "requested_cpu_cores": row["requested_cpu_cores"],
                           "cpu_basis": row["cpu_basis"],
                           "estimated_cores": estimate, "policy_reason": policy_reason,
                           "blocking_reason": reason, "blocking_target_id": target_id,
                           "diagnostic_blocker": blocker,
                           "selected_protected_target": row["id"] == protected_target_id,
                           "manual_order_position": row["order_position"],
                           "served_round": row["served_round"],
                           "ordering_served_round": policy.ordering_served_round(row["served_round"]),
                           "eligible_this_selection_round": row["served_round"] < selection_round,
                           "priority": row["priority"],
                           "waiting_credit_seconds": round(waiting_credit(row, at), 1)})
    diagnostics = {
        "snapshot_at": at,
        "interpretation": "point-in-time diagnostic snapshot; not a FIFO rank, reservation promise or ETA",
        "logical_cpus": cpus, "cpu_busy": current_busy,
        "cpu_30s_mean": mean_busy, "observed_cpu_cores": round(observed_cores, 2),
        "projected_cores": round(projected, 2), "target_cores": round(target_cores, 2),
        "memory_pressure": pressure, "sample_fresh": fresh,
        "warning_heavy_limit": warning_heavy_limit,
        "protected_target_id": protected_target_id,
        "protected_target_reason": protected_wait_reason,
        "active_aged_escape_request_ids": active_escape_ids,
        "active_aged_escape_count": active_aged_escape_count,
        "aged_escape_limit": policy.MAX_ACTIVE_AGED_ESCAPES,
        "host_constraints": {
            "sample_state": "unavailable" if latest is None else ("fresh" if fresh else "stale"),
            "sample_age_seconds": round(max(0.0, at - latest["at"]), 2) if latest else None,
            "cpu_30s_mean": mean_busy,
            "memory_pressure_restricts_admission": policy.memory_restricts_admission(pressure),
            "heavy_budget_cores": round(heavy_budget, 2),
            "reserved_claims_by_size": reserved_counts,
            "active_managed_heavy_reservations": reserved_counts["heavy"],
            "active_managed_light_reservations": reserved_counts["light"],
            "active_managed_estimated_cores": round(active_managed_cores, 2),
            "unreflected_managed_estimated_cores": round(unreflected, 2),
            "active_managed_contributors": active_contributors,
            "attribution_note": "Host measurements are aggregate and do not prove which command caused observed CPU or memory pressure."},
        "round_context": {
            "current_round": current_round,
            "selection_round_if_scheduler_runs_now": selection_round,
            "ordering": "boosted requests, oldest served round, manual order, waiting credit, sequence, request ID",
            "would_advance_before_selection": bool(ready and not has_unserved),
            "worktrees": list(worktree_turns.values()),
            "note": "This reflects the initial selection round; a capacity skip may advance the round later in a scheduler pass."},
        "candidates": candidates}
    if focus_request_id is not None:
        focus = db.execute("""SELECT r.id,r.state,r.eligible_at,r.heartbeat_at,r.wait_reason,
            r.priority,w.id AS worktree_id,w.order_position,w.served_round
            FROM reservations r JOIN worktrees w ON w.id=r.worktree_id WHERE r.id=?""",
            (focus_request_id,)).fetchone()
        if focus is not None:
            helper_fresh = (focus["heartbeat_at"] is not None and
                            focus["heartbeat_at"] >= at - HELPER_STALE_SECONDS)
            eligible_now = (focus["state"] == "waiting" and focus["eligible_at"] is not None and
                            focus["eligible_at"] <= at and helper_fresh)
            if focus["state"] != "waiting":
                not_eligible_reason = f"request state is {focus['state']}"
            elif focus["eligible_at"] is None:
                not_eligible_reason = "request is held or has no eligibility time"
            elif focus["eligible_at"] > at:
                not_eligible_reason = "eligibility time has not arrived"
            elif not helper_fresh:
                not_eligible_reason = "helper heartbeat is stale or unavailable"
            else:
                not_eligible_reason = None
            diagnostics["request_context"] = {
                "request_id": focus["id"], "state": focus["state"],
                "eligible_now": eligible_now, "not_eligible_reason": not_eligible_reason,
                "wait_reason": focus["wait_reason"],
                "worktree_id": focus["worktree_id"],
                "manual_order_position": focus["order_position"],
                "served_round": focus["served_round"],
                "current_round": current_round,
                "selection_round_if_scheduler_runs_now": selection_round,
                "eligible_this_selection_round": eligible_now and focus["served_round"] < selection_round,
                "priority": focus["priority"]}
    return diagnostics


def completion_route_info(row, targets):
    if row["state"] != "finished" or row["wake_status"] not in (None, "pending", "unavailable"):
        return None
    owner = {"harness": row["owner_harness"], "session": row["owner_session"],
             "surface": row["owner_surface"]}
    if hailing_target_for_owner(owner, targets) is not None:
        return {"status": "enrolled", "request_ids": [row["id"]], "owner": owner}
    enroll = ("hailing-frequencies enroll --harness {harness} --surface {surface} "
              "--session {session} --label warp-drive-owner").format(**owner)
    return {"status": "missing_exact_hailing_route", "request_ids": [row["id"]],
            "owner": owner, "owner_setup_action": enroll,
            "handoff_action": ("The current owner may authorize `warp-drive transfer REQUEST_ID "
                               "--harness claude|codex|opencode --session NEW_SESSION --surface NEW_SURFACE "
                               "--from-session CURRENT_OWNER_SESSION --reason 'completion handoff'` "
                               "to a live enrolled owner.")}


def completion_route_gaps(db, targets=NOT_PROVIDED):
    if targets is NOT_PROVIDED:
        targets = read_hailing_targets()
    rows = db.execute("""SELECT * FROM reservations WHERE state='finished'
        AND wake_status IN ('pending','unavailable') ORDER BY ended_at,sequence""").fetchall()
    gaps = {}
    for row in rows:
        info = completion_route_info(row, targets)
        if info is None or info["status"] != "missing_exact_hailing_route":
            continue
        owner_key = (info["owner"]["harness"], info["owner"]["session"], info["owner"]["surface"])
        group = gaps.get(owner_key)
        if group is None:
            group = dict(info)
            group["request_ids"] = []
            gaps[owner_key] = group
        group["request_ids"].append(row["id"])
    return list(gaps.values())


def singleton_lock(state_dir):
    path = safe_state_dir(state_dir) / "scheduler.lock"
    require(not path.is_symlink(), f"Refusing symlink scheduler lock: {path}")
    stream = path.open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        raise WarpError("Another warp-drive scheduler owns this state directory")
    return stream


def monitor_reservations(db):
    at = now()
    rows = db.execute("SELECT * FROM reservations WHERE state IN ('waiting','reserved')").fetchall()
    for row in rows:
        if row["heartbeat_at"] is not None and at - row["heartbeat_at"] > HELPER_STALE_SECONDS:
            if row["credit_started_at"] is not None:
                freeze_credit(db, row, at)
            if row["state"] == "waiting":
                db.execute("UPDATE reservations SET helper_id=NULL,heartbeat_at=NULL WHERE id=?", (row["id"],))
                set_wait_reason(db, row, "helper heartbeat stale; work is ineligible until reattached")
            elif row["state"] == "reserved" and row["lease_active"]:
                if row["launch_intent_at"] is None:
                    db.execute("UPDATE reservations SET state='waiting',lease_active=0,reservation_claim=NULL,claim_helper_id=NULL,claim_generation=NULL,granted_at=NULL,helper_id=NULL,heartbeat_at=NULL WHERE id=?",
                               (row["id"],))
                    event(db, "unstarted_reservation_released", row["id"], reason="helper heartbeat stale before launch intent")
                    current = current_request(db, row["id"])
                    set_wait_reason(db, current, "helper heartbeat stale before launch; reattach to continue")
                else:
                    db.execute("UPDATE reservations SET lease_active=0,outcome='unknown',wake_status=COALESCE(wake_status,'pending') WHERE id=?",
                               (row["id"],))
                    event(db, "outcome_uncertain", row["id"], reason="helper heartbeat stale after launch intent; command not replayed")
                    event(db, "child_accounting_unavailable", row["id"], **child_accounting_unavailable(
                        "helper heartbeat expired before this helper observed and waited for the child"))
                    record_incident(db, f"command-uncertain:{row['id']}", {
                        "reservation_id": row["id"], "last_heartbeat_at": row["heartbeat_at"],
                        "launch_intent_at": row["launch_intent_at"], "expected_runtime": row["expected_runtime"]})
        if row["state"] == "reserved" and row["launch_intent_at"] is not None and row["started_at"] and \
                at - row["started_at"] > row["expected_runtime"]:
            record_incident(db, f"runtime-overdue:{row['id']}", {
                "reservation_id": row["id"], "started_at": row["started_at"],
                "expected_runtime": row["expected_runtime"], "elapsed_seconds": round(at-row["started_at"], 1),
                "last_heartbeat_at": row["heartbeat_at"], "outcome": row["outcome"] or "unknown"})


def active_launch_roots(db):
    rows = db.execute("""SELECT r.id, r.launch_intent_at, e.data_json FROM reservations r
        LEFT JOIN events e ON e.id=(SELECT id FROM events
            WHERE reservation_id=r.id AND kind='command_started' ORDER BY id DESC LIMIT 1)
        WHERE r.state='reserved' AND r.launch_intent_at IS NOT NULL""")
    roots = {}
    for row in rows:
        launch = json.loads(row["data_json"]) if row["data_json"] else {}
        roots[row["id"]] = (launch.get("pid"), launch.get("process_started_at"), row["launch_intent_at"])
    return roots


class CpuAttribution:
    def __init__(self):
        self.previous = None
        self.sustained = {}
        self.limits = None
        self.owned = None

    def classify(self, processes, roots):
        managed = set()
        unknown_since = []
        owned = {}
        for reservation, (pid, started, intent) in roots.items():
            if pid is None or started is None:
                unknown_since.append(math.floor(intent))
                continue
            prior_roots = self.owned.get(reservation, set())
            tree = host.managed_processes(processes, prior_roots | {(pid, started)})
            owned[reservation] = {(child, processes[child]["started"]) for child in tree}
            managed.update(tree)
        self.owned = owned
        cutoff = min(unknown_since, default=math.inf)
        return {
            pid: "managed" if pid in managed else
                 "unknown" if process["started"] >= cutoff else "unmanaged"
            for pid, process in processes.items()
        }, len(unknown_since)

    def observe(self, db, processes, roots, at, monotonic, threshold, duration):
        previous = self.previous
        self.previous = None
        if self.limits != (threshold, duration):
            self.sustained = {}
            self.limits = threshold, duration
        if processes is None:
            self.sustained = {}
            set_setting(db, "cpu_attribution", {"at": at, "state": "unavailable"})
            return
        present = {f"{UNMANAGED_CPU_PREFIX}{pid}:{process['started']:.0f}" for pid, process in processes.items()}
        for row in db.execute("SELECT condition_key FROM incidents WHERE status='open' AND condition_key LIKE ?",
                              (f"{UNMANAGED_CPU_PREFIX}%",)).fetchall():
            if row["condition_key"] not in present:
                resolve_incident(db, row["condition_key"], "process identity exited")
        if self.owned is None:
            saved = get_setting(db, "cpu_attribution_ownership") or {}
            self.owned = {reservation: {tuple(identity) for identity in identities}
                          for reservation, identities in saved.items()}
        prior_owned = self.owned
        classes, unknown_launches = self.classify(processes, roots)
        if self.owned != prior_owned:
            set_setting(db, "cpu_attribution_ownership",
                        {reservation: sorted(identities) for reservation, identities in self.owned.items()})
        self.previous = monotonic, processes, classes
        elapsed = monotonic - previous[0] if previous else 0
        if not 0 < elapsed <= 2 * ATTRIBUTION_INTERVAL_SECONDS:
            self.sustained = {}
            set_setting(db, "cpu_attribution", {"at": at, "state": "warming_up"})
            return
        _, prior, prior_classes = previous
        sustained = {}
        managed_cores = unmanaged_cores = unknown_cores = 0.0
        unmanaged = []
        for pid, process in processes.items():
            before = prior.get(pid)
            if not before or process["started"] != before["started"]:
                continue
            cores = max(0.0, process["cpu_seconds"] - before["cpu_seconds"]) / elapsed
            classification = classes[pid]
            if classification != prior_classes[pid] or classification == "unknown":
                unknown_cores += cores
                continue
            if classification == "managed":
                managed_cores += cores
                continue
            unmanaged_cores += cores
            identity = f"{UNMANAGED_CPU_PREFIX}{pid}:{process['started']:.0f}"
            span = 0.0
            if cores > threshold:
                span = self.sustained.get(identity, 0.0) + elapsed
                sustained[identity] = span
            item = {"pid": pid, "started_at": process["started"], "command": process["command"],
                    "age_seconds": round(max(0.0, at - process["started"])),
                    "cpu_cores": round(cores, 2), "above_threshold_seconds": round(span)}
            if span >= duration:
                record_incident(db, identity, item)
            if cores > 0:
                unmanaged.append(item)
        self.sustained = sustained
        unmanaged.sort(key=lambda item: (-item["above_threshold_seconds"], -item["cpu_cores"], item["pid"]))
        set_setting(db, "cpu_attribution", {
            "at": at, "state": "measured", "window_seconds": round(elapsed, 2),
            "managed_cores": round(managed_cores, 2), "unmanaged_cores": round(unmanaged_cores, 2),
            "unclassified_cores": round(unknown_cores, 2), "unknown_launches": unknown_launches,
            "top_unmanaged": unmanaged[:10],
        })


def scheduler(state_dir, once=False, send=False):
    lock = singleton_lock(state_dir)
    stopped = threading.Event()
    def stop(*_):
        stopped.set()
    old_handlers = {}
    if not once:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            old_handlers[sig] = signal.signal(sig, stop)
    attribution = CpuAttribution()
    next_attribution = 0.0
    try:
        while not stopped.is_set():
            sample = host.snapshot()
            with contextlib.closing(connect(state_dir)) as db:
                with immediate_transaction(db):
                    host_sample(db, fixture=sample)
                    monitor_reservations(db)
                    result = scheduler_pass(db, sample=sample)
                    notifications_enabled = bool(get_setting(db, "notifications_enabled"))
                if not once and time.monotonic() >= next_attribution:
                    prior_roots = active_launch_roots(db)
                    processes = host.process_snapshot()
                    measured_at = time.monotonic()
                    next_attribution = measured_at + ATTRIBUTION_INTERVAL_SECONDS
                    with immediate_transaction(db):
                        roots = active_launch_roots(db)
                        attribution.observe(
                            db, processes, prior_roots | roots,
                            now(), measured_at,
                            get_setting(db, "unmanaged_cpu_cores") or UNMANAGED_CPU_CORES,
                            get_setting(db, "unmanaged_cpu_seconds") or UNMANAGED_CPU_SECONDS,
                        )
            if send and notifications_enabled:
                try:
                    targets = read_hailing_targets()
                    cmux = cmux_executable()
                    sender_surface = observed_sender_surface()
                except Exception as exc:
                    print(f"warp-drive notification readiness check failed: {exc}", file=sys.stderr)
                    targets, cmux, sender_surface = [], None, None
                try:
                    dispatch_pending_completions(state_dir, targets, cmux, sender_surface)
                except Exception as exc:
                    print(f"warp-drive completion send pass failed: {exc}", file=sys.stderr)
                try:
                    deliver_open_incidents(state_dir, targets, cmux)
                except Exception as exc:
                    print(f"warp-drive incident send pass failed: {exc}", file=sys.stderr)
            if once:
                print(json.dumps(result, indent=2, default=str))
                return result
            stopped.wait(SCHEDULER_INTERVAL_SECONDS)
    finally:
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def claim_launch(db, request_id, helper_id, generation):
    require(not db.in_transaction, "Launch claim must own and commit its transaction before spawning the command")
    at = now()
    with immediate_transaction(db):
        row = current_request(db, request_id)
        require(row["state"] == "reserved", "Reservation has not been granted")
        require(row["launch_intent_at"] is None,
                "Launch intent already exists; command will not be replayed")
        require(row["helper_id"] == helper_id and row["helper_generation"] == generation,
                "Helper was replaced; this claim is fenced")
        require(row["claim_helper_id"] == helper_id and row["claim_generation"] == generation,
                "Reservation claim belongs to another helper")
        token = row["reservation_claim"]
        cursor = db.execute("""UPDATE reservations SET launch_intent_at=?,outcome='unknown'
            WHERE id=? AND state='reserved' AND launch_intent_at IS NULL AND reservation_claim=?
            AND helper_id=? AND helper_generation=? AND claim_helper_id=? AND claim_generation=?""",
            (at, row["id"], token, helper_id, generation, helper_id, generation))
        require(cursor.rowcount == 1, "Reservation claim changed before launch; command will not run")
        event(db, "launch_intent", request_id, claim=token, helper_id=helper_id, generation=generation,
              command=json.loads(row["command_json"]))
    return token, json.loads(row["command_json"]), row["worktree_path"]


def mark_started(db, request_id, claim, pid=None, process_started_at=None):
    at = now()
    with immediate_transaction(db):
        row = current_request(db, request_id)
        if row["reservation_claim"] != claim or row["launch_intent_at"] is None:
            return False
        cur = db.execute("UPDATE reservations SET started_at=COALESCE(started_at,?),lease_active=1 WHERE id=? AND state='reserved' AND reservation_claim=? AND launch_intent_at IS NOT NULL",
                         (at, row["id"], claim))
        if cur.rowcount != 1:
            return False
        event(db, "command_started", request_id, claim=claim,
              pid=pid, process_started_at=process_started_at)
    return True


def child_accounting_unavailable(detail):
    return {"measurement": "unavailable", "child_cpu_seconds": None,
            "peak_memory_bytes": None, "cpu_unit": "seconds", "peak_memory_unit": "bytes",
            "accounting_scope": "direct child plus descendants it waited for; excludes Docker, daemons, and orphaned processes",
            "peak_memory_scope": "peak RSS for direct child plus descendants it waited for; not an aggregate",
            "accounting_detail": detail}


def child_accounting_from_wait4(usage):
    peak = None
    detail = None
    raw_peak = max(0, int(usage.ru_maxrss))
    if sys.platform == "darwin":
        peak = raw_peak
    elif sys.platform.startswith("linux"):
        peak = raw_peak * 1024
    else:
        detail = "wait4 supplied ru_maxrss in platform-specific units that warp-drive does not normalize"
    return {"measurement": "wait4 child accounting",
            "child_cpu_seconds": max(0.0, float(usage.ru_utime) + float(usage.ru_stime)),
            "peak_memory_bytes": peak, "cpu_unit": "seconds", "peak_memory_unit": "bytes",
            "accounting_scope": "direct child plus descendants it waited for; excludes Docker, daemons, and orphaned processes",
            "peak_memory_scope": "peak RSS for direct child plus descendants it waited for; not an aggregate",
            "accounting_detail": detail}


def poll_child_with_accounting(child):
    wait4 = getattr(os, "wait4", None)
    waitstatus_to_exitcode = getattr(os, "waitstatus_to_exitcode", None)
    if wait4 is None or waitstatus_to_exitcode is None:
        code = child.poll()
        if code is None:
            return None, None
        return code, child_accounting_unavailable("os.wait4 child resource accounting is unsupported")
    try:
        waited_pid, status, usage = wait4(child.pid, os.WNOHANG)
    except InterruptedError:
        return None, None
    except (ChildProcessError, OSError) as exc:
        code = child.poll()
        if code is None:
            return None, None
        return code, child_accounting_unavailable(f"os.wait4 could not return child usage: {exc}")
    if waited_pid == 0:
        return None, None
    code = waitstatus_to_exitcode(status)
    child.returncode = code
    return code, child_accounting_from_wait4(usage)


def record_completion(db, request_id, claim, exit_code, accounting=None, *, preflight_error=None):
    if accounting is None:
        accounting = child_accounting_unavailable("completion was recorded without a waited child usage sample")
    at = now()
    with immediate_transaction(db):
        row = current_request(db, request_id)
        require(row["reservation_claim"] == claim and row["launch_intent_at"] is not None,
                "Completion claim is stale or command was never launched")
        if row["state"] == "finished":
            return False
        require(row["state"] == "reserved", "Reservation is no longer completable")
        outcome = "succeeded" if exit_code == 0 else "failed"
        cur = db.execute("UPDATE reservations SET state='finished',outcome=?,exit_code=?,ended_at=?,lease_active=0,wake_status='pending',wake_detail=NULL WHERE id=? AND state='reserved' AND reservation_claim=? AND launch_intent_at IS NOT NULL",
                         (outcome, int(exit_code), at, row["id"], claim))
        require(cur.rowcount == 1, "Reservation changed before completion could be recorded")
        if preflight_error is not None:
            event(db, "launch_preflight_failed", request_id, claim=claim, detail=preflight_error)
        event(db, "finished", request_id, claim=claim, outcome=outcome, exit_code=int(exit_code),
              duration_seconds=max(0, at - (row["started_at"] or at)), **accounting)
        event(db, "completion_wake_pending", request_id, current_owner={
            "harness": row["owner_harness"], "session": row["owner_session"],
            "surface": row["owner_surface"]})
        resolve_incident(db, f"command-uncertain:{request_id}")
        resolve_incident(db, f"runtime-overdue:{request_id}")
    return True


def hailing_launcher():
    configured = os.environ.get("WARP_DRIVE_HAILING")
    if configured:
        return configured
    found = shutil.which("hailing-frequencies")
    default = Path.home() / ".local/bin/hailing-frequencies"
    return found or (str(default) if default.exists() else None)


def hailing_state_dir():
    return Path(os.environ.get("WARP_DRIVE_HAILING_STATE", str(DEFAULT_HAILING_STATE))).expanduser()


def cmux_executable():
    return os.environ.get("WARP_DRIVE_CMUX") or shutil.which("cmux")


def read_hailing_targets():
    return read_hailing_enrollment_snapshot()["targets"]


def valid_hailing_targets(config):
    valid = []
    malformed = 0
    for item in config["targets"]:
        if not isinstance(item, dict):
            malformed += 1
            continue
        try:
            owner = canonical_owner(item.get("harness"), item.get("session"), item.get("surface"))
            require(owner["session"] == item["session"] and owner["surface"] == item["surface"],
                    "Hailing target identity is not canonical")
            workspace = canonical_uuid(item.get("workspace"), "Hailing workspace")
            require(workspace == item["workspace"], "Hailing workspace identity is not canonical")
            for field in ("cutoff", "started_at"):
                value = item.get(field)
                require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
                        f"Hailing target {field} is invalid")
            require("label" not in item or isinstance(item["label"], str),
                    "Hailing target label is invalid")
            valid.append(item)
        except (WarpError, TypeError, ValueError, OverflowError):
            malformed += 1
    return valid, malformed


def read_hailing_enrollment_snapshot():
    path = hailing_state_dir() / "config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"targets": [], "problem": "Hailing enrollment config is missing", "malformed": 0}
    except (OSError, UnicodeError):
        return {"targets": [], "problem": "Hailing enrollment config could not be read", "malformed": 0}
    except json.JSONDecodeError:
        return {"targets": [], "problem": "Hailing enrollment config is malformed JSON", "malformed": 0}
    if (not isinstance(config, dict) or config.get("version") != 1 or
            not isinstance(config.get("targets"), list)):
        return {"targets": [], "problem": "Hailing enrollment config has an invalid format", "malformed": 0}
    valid, malformed = valid_hailing_targets(config)
    return {"targets": valid, "problem": None, "malformed": malformed}


def hailing_target_for_owner(owner, targets):
    return next((item for item in targets
                 if item["harness"] == owner["harness"] and
                 item["session"] == owner["session"] and
                 item["surface"] == owner["surface"]), None)


def completed_workspace_recoveries():
    """Read the approved cross-workspace transitions from Hailing's custody journal."""
    path = hailing_state_dir() / "receipts.sqlite3"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
            return []
        with contextlib.closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro",
                                                uri=True, timeout=0.25)) as db:
            rows = db.execute("SELECT plan_json,plan_digest,apply_started_at "
                              "FROM custody_adoption_operations WHERE state='complete' "
                              "AND apply_started_at IS NOT NULL").fetchall()
    except (OSError, sqlite3.Error):
        return []
    recoveries = []
    for payload, digest, started_at in rows:
        try:
            if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
                continue
            plan = json.loads(payload)
            previous, current = plan["old_owner_tuple"], plan["current_owner_tuple"]
            if (plan.get("from_workspace") != previous["workspace"] or
                    previous["workspace"] == current["workspace"] or
                    (previous["harness"], previous["session"]) != (current["harness"], current["session"])):
                continue
            if type(started_at) in (int, float) and math.isfinite(started_at) and started_at >= 0:
                recoveries.append((previous, current, started_at))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return recoveries


def recovered_completion_target(owner, ended_at, targets, recoveries):
    """Follow only unique approved attachments for completions after recovery began."""
    if type(ended_at) not in (int, float) or not math.isfinite(ended_at):
        return None
    fields = ("harness", "session", "surface", "workspace", "started_at")
    current = owner
    last_cutover = -1
    while True:
        matches = [(destination, start) for origin, destination, start in recoveries
                   if last_cutover < start <= ended_at
                   and all(origin.get(key) == value for key, value in current.items() if key in fields)]
        if len(matches) != 1:
            return None
        current, last_cutover = matches[0]
        if any(key not in current for key in fields):
            return None
        exact = [target for target in targets
                 if all(target.get(key) == current[key] for key in fields)]
        if exact:
            return exact[0] if len(exact) == 1 else None


def current_recovered_completion_target(cmux, target):
    try:
        result = subprocess.run([cmux, "--json", "current", "--limit", "200"],
                                capture_output=True, text=True, timeout=15)
        if result.returncode != 0:
            return False
        inventory = json.loads(result.stdout)
        if (inventory.get("truncated", True) or
                inventory.get("owner_availability", {}).get("agent_sessions") != "available"):
            return False
        matching = [(projection["panel_id"].upper(), projection["workspace_id"].upper(),
                     item.get("freshness", {}).get("state"))
                    for item in inventory["items"] if item.get("placement", {}).get("kind") == "local"
                    for agent in item["agents"] if agent.get("kind") == target["harness"]
                    and agent.get("state") != "ended"
                    and str(agent.get("session_id") or "").upper() == target["session"]
                    for projection in item["projections"]]
        return matching == [(target["surface"], target["workspace"], "current")]
    except (OSError, subprocess.SubprocessError, ValueError, WarpError, AttributeError, KeyError, TypeError):
        return False


def require_hailing_enrollment(owner, snapshot):
    if hailing_target_for_owner(owner, snapshot["targets"]) is not None:
        return
    if snapshot["problem"]:
        detail = snapshot["problem"]
    elif snapshot["malformed"]:
        detail = ("Hailing enrollment contains malformed target entries and has no valid exact match "
                  "for this owner")
    else:
        detail = "No exact Hailing enrollment matches this harness, session, and surface"
    raise WarpError(f"{detail}. Correct the tuple to the observed enrolled recipient, or follow "
                    "`hailing-frequencies guide --print` to enroll the actual intended owner. "
                    "An explicitly delegated parent is accepted when its exact tuple is enrolled; "
                    "Warp-drive does not enroll recipients or start Hailing services.")


def observed_sender_surface():
    value = os.environ.get("CMUX_SURFACE_ID")
    if not value:
        return None
    try:
        return canonical_uuid(value, "CMUX_SURFACE_ID")
    except WarpError:
        return None


def cmux_json(args, action):
    executable = cmux_executable()
    require(executable, "CMUX is unavailable. Run `warp-drive owner-args` from a current native CMUX terminal.")
    try:
        result = subprocess.run([executable, "--json", *args], capture_output=True,
                                text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WarpError(f"CMUX {action} failed. Run `warp-drive owner-args` from a current native CMUX terminal.") from exc
    require(result.returncode == 0,
            f"CMUX {action} failed. Run `warp-drive owner-args` from a current native CMUX terminal.")
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise WarpError(f"CMUX {action} returned invalid JSON; retry from a current native terminal.") from exc
    require(isinstance(value, dict), f"CMUX {action} returned an invalid response; retry from a current native terminal.")
    return value


def cmux_utc_time(value):
    if isinstance(value, str) and value.endswith("Z"):
        try:
            return datetime.fromisoformat(value[:-1] + "+00:00")
        except ValueError:
            pass
    return None


def owner_process_start(pid):
    try:
        observed = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="],
                                  env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
                                  capture_output=True, text=True, timeout=2)
        if observed.returncode == 0:
            return datetime.strptime(observed.stdout.strip(), "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def corroborate_anonymous_codex_feed(active, workspace, surface, omitted):
    if len(active) != 2 or any(row.get("kind") != "codex" or row.get("has_hook_lifecycle_state") is not True
                               for row in active):
        return active
    omitted_agents = omitted.get("agents") if isinstance(omitted, dict) else None
    if type(omitted_agents) is not int or omitted_agents != 0:
        return active
    anonymous = [row for row in active if isinstance(identifier := row.get("session_id"), str)
                 and re.fullmatch(r"fallback-[0-9a-f]{16}", identifier)]
    if len(anonymous) != 1 or anonymous[0].get("state") not in ("working", "idle"):
        return active
    native = next(row for row in active if row is not anonymous[0])
    session = canonical_session("codex", native.get("session_id"))
    feed_activity = cmux_utc_time(anonymous[0].get("last_activity_at"))
    native_activity = cmux_utc_time(native.get("last_activity_at"))
    if feed_activity is None or native_activity is None or feed_activity >= native_activity:
        return active

    saved = cmux_json(["sessions", "list", "--agent", "codex", "--surface", surface, "--all"], "sessions list")
    records = saved.get("sessions")
    count = saved.get("total_matches")
    if type(count) is not int or count != 1 or not isinstance(records, list) or len(records) != 1:
        return active
    record = records[0]
    if (not isinstance(record, dict) or record.get("agent") != "codex" or
            canonical_session("codex", record.get("session_id")) != session or
            canonical_uuid(record.get("workspace_id"), "CMUX saved workspace") != workspace or
            canonical_uuid(record.get("surface_id"), "CMUX saved surface") != surface):
        return active
    pid = record.get("pid")
    if type(pid) is not int or pid <= 0 or record.get("stored_pid_exists") is not True:
        return active

    # CMUX 0.65.2 build 113, stableFallbackFeedSessionId in CLI/cmux.swift.
    seed = f"source=codex\npid={pid}".encode()
    if anonymous[0]["session_id"] != "fallback-" + hashlib.sha256(seed).hexdigest()[:16]:
        return active
    process_start = owner_process_start(pid)
    saved_start = cmux_utc_time(record.get("started_at"))
    saved_activity = cmux_utc_time(record.get("updated_at"))
    if process_start is None or saved_start is None or saved_activity is None:
        return active
    # ps reports whole seconds. A timestamp within that second cannot establish ordering.
    if not process_start + timedelta(seconds=1) <= saved_start <= feed_activity < saved_activity:
        return active
    params = json_text({"pid": pid, "pid_resolution": "controlling_tty"})
    route = cmux_json(["rpc", "agent.resolve_delivery_target", params], "process delivery target")
    routed_pid = route.get("pid")
    if (route.get("source") != "pid" or route.get("pid_resolution") != "controlling_tty" or
            type(routed_pid) is not int or routed_pid != pid or
            canonical_uuid(route.get("workspace_id"), "CMUX process workspace") != workspace or
            canonical_uuid(route.get("surface_id"), "CMUX process surface") != surface or
            owner_process_start(pid) != process_start):
        return active
    return [native]


def discover_native_owner():
    caller_packet = cmux_json(["--id-format", "uuids", "identify"], "identify")
    caller = caller_packet.get("caller")
    require(isinstance(caller, dict) and caller.get("surface_type") == "terminal",
            "CMUX did not identify this as a terminal. Run from the current native agent terminal.")
    try:
        workspace = canonical_uuid(caller.get("workspace_id"), "CMUX caller workspace")
        surface = canonical_uuid(caller.get("surface_id"), "CMUX caller surface")
    except WarpError as exc:
        raise WarpError("CMUX could not identify this terminal's workspace and surface UUIDs.") from exc

    current = cmux_json(["current", "--limit", "200"], "current")
    require(current.get("truncated") is False,
            "CMUX current inventory is truncated. Retry after the complete native inventory is available.")
    availability = current.get("owner_availability")
    require(isinstance(availability, dict) and availability.get("agent_sessions") == "available",
            "CMUX current inventory does not expose agent identities. Retry when native owner inventory is available.")
    items = current.get("items")
    require(isinstance(items, list), "CMUX current inventory has no item list; retry from the current native terminal.")

    matches = []
    for item in items:
        if not isinstance(item, dict):
            continue
        projections = item.get("projections")
        if not isinstance(projections, list):
            continue
        if any(isinstance(projection, dict) and
               isinstance(projection.get("workspace_id"), str) and
               isinstance(projection.get("panel_id"), str) and
               projection["workspace_id"].upper() == workspace and
               projection["panel_id"].upper() == surface
               for projection in projections):
            matches.append(item)
    require(len(matches) == 1,
            "CMUX does not show one unambiguous caller surface. Run from the intended native agent terminal and retry.")
    item = matches[0]
    require(isinstance(item.get("placement"), dict) and item["placement"].get("kind") == "local",
            "CMUX caller surface is not a current local terminal. Retry from the intended native terminal.")
    require(isinstance(item.get("freshness"), dict) and item["freshness"].get("state") == "current",
            "CMUX caller surface is stale or inactive. Retry from the current native agent terminal.")
    agents = item.get("agents")
    require(isinstance(agents, list), "CMUX caller surface has no agent inventory; retry when it is available.")
    active = [agent for agent in agents
              if isinstance(agent, dict) and agent.get("state") != "ended"]
    active = corroborate_anonymous_codex_feed(active, workspace, surface, item.get("omitted"))
    require(len(active) == 1 and active[0].get("state") in ("working", "idle", "needs_input"),
            "CMUX caller needs one unambiguous active native owner. Run from the intended native agent terminal and retry.")
    harness = active[0].get("kind")
    require(harness in ("claude", "codex", "opencode"),
            "CMUX caller harness is unsupported by Warp-drive. Use an enrolled Claude, Codex, or OpenCode terminal.")
    try:
        owner = canonical_owner(harness, active[0].get("session_id"), surface)
    except WarpError as exc:
        raise WarpError("CMUX caller session identity is invalid for Warp-drive. Retry from the current native terminal.") from exc
    return owner, workspace


def require_native_runtime_owner(owner):
    session_env = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID",
                   "opencode": "OPENCODE_SESSION_ID"}
    help_text = ("Run from the actual native agent session, or use the exact owner tuple "
                 "explicitly supplied by the parent for delegated work.")
    launch_kind = os.environ.get("CMUX_AGENT_LAUNCH_KIND", "").strip().lower()
    require(launch_kind in session_env and launch_kind == owner["harness"],
            f"CMUX runtime harness does not match its current native owner. {help_text}")
    hints = [(name, value.strip()) for name in session_env.values()
             if (value := os.environ.get(name, "")).strip()]
    require(len(hints) == 1,
            f"Exactly one native session hint is required to distinguish this caller from an inherited CMUX surface. {help_text}")
    expected_name = session_env[launch_kind]
    require(hints[0][0] == expected_name,
            f"A session hint for another harness is present. {help_text}")
    try:
        hinted_session = canonical_session(launch_kind, hints[0][1])
    except WarpError as exc:
        raise WarpError(f"The current native session hint is invalid for {launch_kind}. {help_text}") from exc
    require(hinted_session == owner["session"],
            f"The native session hint does not match the current CMUX owner. {help_text}")


def verified_owner_arguments():
    owner, workspace = discover_native_owner()
    require_native_runtime_owner(owner)
    snapshot = read_hailing_enrollment_snapshot()
    if snapshot["problem"]:
        raise WarpError(f"{snapshot['problem']}. Follow `hailing-frequencies guide --print` and enroll the actual current owner.")
    require(not snapshot["malformed"],
            "Hailing enrollment contains malformed targets. Inspect it with the Hailing guide before retrying.")
    matches = [target for target in snapshot["targets"]
               if target["harness"] == owner["harness"] and
               target["session"] == owner["session"] and
               target["surface"] == owner["surface"]]
    require(matches,
            "The current CMUX owner has no exact Hailing enrollment. Follow `hailing-frequencies guide --print` and enroll this actual owner; Warp-drive does not enroll it.")
    require(len(matches) == 1,
            "The current owner has multiple matching Hailing enrollments. Resolve the duplicate enrollment before retrying.")
    require(matches[0]["workspace"].upper() == workspace,
            "The current owner's Hailing workspace differs from CMUX. Follow the Hailing guide to inspect its exact current binding.")
    arguments = ["--harness", owner["harness"], "--session", owner["session"],
                 "--surface", owner["surface"]]
    return {"status": "verified", "owner": owner, "arguments": arguments,
            "shell_arguments": shlex.join(arguments),
            "verification": {"native_caller": "current CMUX terminal",
                             "hailing_enrollment": "exact match",
                             "completion_delivery": "not verified"}}


def deliver_completion_wake(db, state_dir, row, target, cmux, sender_surface):
    """Commit one send intent, call CMUX without a write lock, then record its outcome."""
    request_id = row["id"]
    current_owner = {"harness": row["owner_harness"], "session": row["owner_session"],
                     "surface": row["owner_surface"]}
    event_key = "warp-drive-complete-" + request_id.replace("-", "")
    body = (f"Warp-drive completion {event_key}: reservation {request_id} finished "
            f"with outcome {row['outcome']} and exit code {row['exit_code']}. "
            f"Inspect it with: warp-drive --state-dir {shlex.quote(str(state_dir))} inspect {request_id}")
    if row["outcome"] == "failed" and row["intent"] == "required":
        body += " Check the request log before retrying. If repeating this check, use --retry-of with this reservation ID."
    if row["outcome"] == "unknown":
        body = (f"Warp-drive completion {event_key}: reservation {request_id} released capacity "
                "after the workload was verified stopped. The exit result is unknown. "
                f"Inspect it with: warp-drive --state-dir {shlex.quote(str(state_dir))} inspect {request_id}")
    with immediate_transaction(db):
        current = current_request(db, request_id)
        if current["state"] != "finished" or current["wake_status"] not in (None, "pending", "unavailable"):
            return {"outcome": current["wake_status"] or "pending", "detail": current["wake_detail"]}
        if (current["owner_harness"] != current_owner["harness"] or
                current["owner_session"] != current_owner["session"] or
                current["owner_surface"] != current_owner["surface"]):
            return {"outcome": "pending", "detail": "owner changed during dispatch; next scheduler pass will resolve it"}
        if target["surface"] == sender_surface or (target["harness"], target["session"]) != (
                current["owner_harness"], current["owner_session"]):
            return {"outcome": "pending", "detail": "recipient no longer matches an eligible Hailing target"}
        cur = db.execute("""UPDATE reservations SET wake_status='attempting',
            wake_detail='native CMUX queue attempt started'
            WHERE id=? AND state='finished' AND wake_status IN ('pending','unavailable')""",
            (current["id"],))
        if cur.rowcount != 1:
            return {"outcome": current["wake_status"] or "pending", "detail": current["wake_detail"]}
        event(db, "completion_message_intent", current["id"], event_key=event_key,
              sender_surface=sender_surface, target_session=current_owner["session"],
              target_surface=target["surface"])

    try:
        completed = subprocess.run([cmux, "agent", "message", target["surface"], body],
                                   capture_output=True, text=True, timeout=15)
        if completed.returncode == 0:
            result = {"outcome": "queued", "detail": "native CMUX inbox message queued; Hailing prompt and receipt are separate"}
        else:
            result = {"outcome": "uncertain", "detail": completed.stderr.strip()[:400] or
                      "CMUX did not confirm the queue operation; no automatic retry"}
    except (OSError, subprocess.SubprocessError) as exc:
        result = {"outcome": "uncertain", "detail": f"CMUX queue result is uncertain; no automatic retry: {exc}"[:500]}
    with immediate_transaction(db):
        cur = db.execute("UPDATE reservations SET wake_status=?,wake_detail=? WHERE id=? AND wake_status='attempting'",
                         (result["outcome"], str(result.get("detail", ""))[:500], request_id))
        if cur.rowcount == 1:
            event(db, "completion_wake_result", request_id, outcome=result["outcome"],
                  attempted=True, target_session=current_owner["session"],
                  target_surface=target["surface"], detail=result.get("detail"))
    return result


def dispatch_pending_completions(state_dir, targets=NOT_PROVIDED, cmux=NOT_PROVIDED,
                                 sender_surface=NOT_PROVIDED):
    with contextlib.closing(connect(state_dir)) as db:
        if not get_setting(db, "notifications_enabled"):
            return []
        if targets is NOT_PROVIDED:
            targets = read_hailing_targets()
        if cmux is NOT_PROVIDED:
            cmux = cmux_executable()
        if sender_surface is NOT_PROVIDED:
            sender_surface = observed_sender_surface()
        if not targets or not cmux or not sender_surface:
            return []
        target_by_owner = {(item["harness"], item["session"], item["surface"]): item
                           for item in targets}
        rows = db.execute("""SELECT * FROM reservations WHERE state='finished'
            AND wake_status IN ('pending','unavailable') ORDER BY ended_at,sequence""").fetchall()
        results = []
        recoveries = None
        for row in rows:
            owner_key = (row["owner_harness"], row["owner_session"], row["owner_surface"])
            target = target_by_owner.get(owner_key)
            if target is None:
                if recoveries is None:
                    recoveries = completed_workspace_recoveries()
                owner = dict(zip(("harness", "session", "surface"), owner_key))
                target = recovered_completion_target(owner, row["ended_at"], targets, recoveries)
                if target is not None and not current_recovered_completion_target(cmux, target):
                    continue
            if target is None or target["surface"] == sender_surface:
                continue
            results.append(deliver_completion_wake(db, state_dir, row, target, cmux, sender_surface))
            break
        return results

def run_helper(state_dir, request_id, owner, timeout=None, product_umask=0o077):
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGCHLD"):
        # This helper owns the product child and must retain its wait status.
        signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    helper_id = str(uuid.uuid4())
    with contextlib.closing(connect(state_dir)) as db:
        request_id, generation, attach_state = attach_helper(db, request_id, owner, helper_id)
    if attach_state == "finished":
        with contextlib.closing(connect(state_dir)) as db:
            row = current_request(db, request_id)
            result = {"request_id": request_id, "state": "finished", "outcome": row["outcome"],
                      "exit_code": row["exit_code"], "wake_status": row["wake_status"]}
        print(json.dumps(result, indent=2))
        return result
    deadline = None if timeout is None else now() + timeout
    claim = None
    child = None
    last_heartbeat = 0.0
    monitor_only = attach_state == "monitor-only"
    while True:
        at = now()
        try:
            with contextlib.closing(connect(state_dir)) as db:
                row = current_request(db, request_id)
                if row["state"] == "finished":
                    result = {"request_id": request_id, "state": "finished", "outcome": row["outcome"],
                              "exit_code": row["exit_code"], "wake_status": row["wake_status"]}
                    print(json.dumps(result, indent=2))
                    return result
                if row["state"] == "cancelled":
                    result = {"request_id": request_id, "state": "cancelled"}
                    print(json.dumps(result, indent=2))
                    return result
                if monitor_only and row["state"] == "reserved" and not row["lease_active"]:
                    result = {"request_id": request_id, "state": "reserved", "outcome": row["outcome"] or "unknown",
                              "detail": "launch intent exists and the accounting lease expired; inspect and reconcile, do not replay"}
                    print(json.dumps(result, indent=2))
                    return result
                if row["state"] == "reserved" and row["launch_intent_at"] is None and not monitor_only:
                    try:
                        claim, command, cwd = claim_launch(db, request_id, helper_id, generation)
                    except WarpError:
                        command = None
                    if command is not None:
                        if row["preflight_json"] is not None:
                            try:
                                check_preflight(json.loads(row["preflight_json"]), cwd, command)
                            except (OSError, WarpError) as exc:
                                detail = str(exc)[:500]
                                accounting = child_accounting_unavailable(
                                    "launch preflight refused the request before spawning a child")
                                retry_sqlite_busy(lambda: record_completion(
                                    db, request_id, claim, 126, accounting, preflight_error=detail))
                                with contextlib.suppress(OSError):
                                    print(f"Launch preflight refused request {request_id}: {detail}",
                                          file=sys.stderr, flush=True)
                                continue
                        try:
                            child = subprocess.Popen(command, cwd=cwd, close_fds=True,
                                                     umask=product_umask)
                        except OSError as exc:
                            missing_accounting = child_accounting_unavailable(
                                "command spawn failed before a child process could be measured")
                            def record_spawn_failure_event():
                                with immediate_transaction(db):
                                    event(db, "launch_spawn_failed", request_id, claim=claim, detail=str(exc)[:500])
                            retry_sqlite_busy(record_spawn_failure_event)
                            retry_sqlite_busy(lambda: record_completion(db, request_id, claim, 127,
                                                                         missing_accounting))
                            continue
                        process = (host.process_snapshot(child.pid) or {}).get(child.pid, {})
                        retry_sqlite_busy(lambda: mark_started(
                            db, request_id, claim, child.pid, process.get("started"),
                        ))
                if at - last_heartbeat >= HELPER_HEARTBEAT_SECONDS and not monitor_only:
                    if helper_heartbeat(db, request_id, helper_id, generation):
                        last_heartbeat = at
                    elif row["state"] == "waiting":
                        raise WarpError("Helper was replaced while waiting; this helper is fenced")
        except sqlite3.OperationalError as exc:
            if child is None or not any(word in str(exc).lower() for word in ("locked", "busy")):
                raise
            time.sleep(0.25)
            continue
        if child is not None:
            code, accounting = poll_child_with_accounting(child)
            if code is not None:
                def record_child_exit():
                    with contextlib.closing(connect(state_dir)) as db:
                        record_completion(db, request_id, claim, code, accounting)
                retry_sqlite_busy(record_child_exit)
                child = None
            else:
                # Continue heartbeating while the agent-owned foreground command runs.
                time.sleep(1)
        elif deadline is not None and at >= deadline:
            result = {"request_id": request_id, "state": "waiting",
                      "detail": "attach timeout; reservation remains intact"}
            print(json.dumps(result, indent=2))
            return result
        else:
            time.sleep(1)


def detach_helper(args, state_dir, request_id, owner, product_umask=0o077):
    with contextlib.closing(connect(state_dir)) as db:
        row = current_request(db, request_id)
        require(owner_matches(row, owner), "Current owner does not match; transfer this reservation first")
        if (row["requested_cpu_cores"] is not None and
                row["state"] in ("waiting", "reserved") and row["launch_intent_at"] is None):
            require_compatible_cpu_policy(db)
    logs = safe_state_dir(Path(state_dir) / "logs")
    log_path = logs / f"{request_id}.log"
    argv = [sys.executable, str(Path(__file__).resolve()), "--state-dir", str(state_dir),
            "attach", request_id, "--harness", owner["harness"],
            "--session", owner["session"], "--surface", owner["surface"]]
    with log_path.open("ab", buffering=0) as log:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    close_fds=True, start_new_session=True, umask=product_umask)
    print(json.dumps({"request_id": request_id, "helper_pid": process.pid, "log": str(log_path),
                      "survival": "separate POSIX session; verify in the target harness"}, indent=2))
    return {"request_id": request_id, "helper_pid": process.pid, "log": str(log_path)}


def cli_submit(args, state_dir, detach=False, product_umask=0o077):
    owner = owner_from_args(args)
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    content = request_content(args, owner, command)
    hailing_snapshot = read_hailing_enrollment_snapshot()
    with contextlib.closing(connect(state_dir)) as db:
        check_new_submission(db, args.key, content)
        with immediate_transaction(db):
            request_id, created = submit_one(db, args.key, content, owner, hailing_snapshot)
    print(json.dumps({"request_id": request_id, "request_key": args.key,
                      "created": created, "state": "waiting"}, indent=2))
    if detach:
        return detach_helper(args, state_dir, request_id, owner, product_umask=product_umask)
    return run_helper(state_dir, request_id, owner, timeout=args.attach_timeout,
                      product_umask=product_umask)


def cli_attach(args, state_dir, product_umask=0o077):
    owner = owner_from_args(args)
    if args.detach:
        return detach_helper(args, state_dir, args.request_id, owner,
                             product_umask=product_umask)
    return run_helper(state_dir, args.request_id, owner, timeout=args.timeout,
                      product_umask=product_umask)


def helper_exit_code(result):
    if result.get("state") == "finished":
        if result.get("exit_code") is None:
            return 0 if result.get("outcome") == "succeeded" else 1
        code = int(result["exit_code"])
        return code if code >= 0 else min(255, 128 + abs(code))
    return 4


def resolve_actor(db, actor):
    require(actor, "Priority and manual order changes require --actor")
    authorized = {get_setting(db, "operator"), *get_setting(db, "delegates")}
    require(actor in authorized, f"{actor!r} is not the configured operator or an explicit delegate")


def update_order(db, worktree_id, before=None, after=None, expected_revision=None, actor=None):
    revision = int(get_setting(db, "order_revision") or 0)
    if expected_revision is not None:
        require(expected_revision == revision, f"Stale order revision {expected_revision}; current revision is {revision}")
    def find_worktree(value):
        row = db.execute("SELECT * FROM worktrees WHERE id=?", (value,)).fetchone()
        if row:
            return row
        return db.execute("SELECT * FROM worktrees WHERE path=? ORDER BY created_at DESC LIMIT 1",
                          (str(Path(value).expanduser().resolve()),)).fetchone()

    row = find_worktree(worktree_id)
    require(row is not None, "Worktree ID or path not found")
    anchor = None
    if before or after:
        target = before or after
        anchor = find_worktree(target)
        require(anchor is not None and anchor["id"] != row["id"], "Order target not found or identical")
    rows = db.execute("SELECT id FROM worktrees ORDER BY order_position,id").fetchall()
    ordered = [item["id"] for item in rows if item["id"] != row["id"]]
    if anchor is None:
        ordered.append(row["id"])
    else:
        index = ordered.index(anchor["id"])
        ordered.insert(index if before else index + 1, row["id"])
    for position, identifier in enumerate(ordered):
        db.execute("UPDATE worktrees SET order_position=? WHERE id=?", (position, identifier))
    revision += 1
    set_setting(db, "order_revision", revision)
    event(db, "worktree_reordered", None, worktree_id=row["id"], before=before, after=after,
          actor=actor, order_revision=revision, order=ordered)
    return revision


def hailing_engineer_target(targets=NOT_PROVIDED):
    if targets is NOT_PROVIDED:
        targets = read_hailing_targets()
    return next((item for item in targets if item.get("label") == "warp-drive-engineer"), None)


def queue_engineer_message(incident_id, condition_key, evidence, target=NOT_PROVIDED,
                           cmux=NOT_PROVIDED):
    if target is NOT_PROVIDED:
        target = hailing_engineer_target()
    if target is None:
        return {"status": "unavailable", "detail": "warp-drive-engineer is not enrolled in Hailing Frequencies"}
    if cmux is NOT_PROVIDED:
        cmux = cmux_executable()
    if not cmux:
        return {"status": "unavailable", "detail": "cmux executable not found"}
    body = (f"Warp-drive incident {incident_id} ({condition_key}) needs bounded review. "
            f"Evidence: {json_text(evidence)[:1800]}. Inspect with `warp-drive incident {incident_id}`. "
            "Do not kill or replay commands; record evidence, action and outcome.")
    try:
        result = subprocess.run([cmux, "agent", "message", target["surface"], body],
                                capture_output=True, text=True, timeout=15)
        if result.returncode != 0:
            return {"status": "uncertain", "detail": result.stderr.strip()[:400] or
                    "CMUX did not confirm the queue operation; no automatic retry"}
        return {"status": "queued", "detail": "native CMUX message queued; Hailing prompt and receipt are separate"}
    except OSError as exc:
        return {"status": "unavailable", "detail": str(exc)[:400]}
    except subprocess.SubprocessError as exc:
        return {"status": "uncertain", "detail": f"CMUX queue result is uncertain; no automatic retry: {exc}"[:400]}


def deliver_open_incidents(state_dir, targets=NOT_PROVIDED, cmux=NOT_PROVIDED):
    if targets is NOT_PROVIDED:
        targets = read_hailing_targets()
    target = hailing_engineer_target(targets)
    if cmux is NOT_PROVIDED:
        cmux = cmux_executable()
    if target is None or not cmux:
        return []
    results = []
    with contextlib.closing(connect(state_dir)) as db:
        if not get_setting(db, "notifications_enabled"):
            return []
        incidents = [dict(row) for row in db.execute("""SELECT * FROM incidents WHERE status='open'
            AND (notification_status IS NULL OR notification_status='unavailable') ORDER BY opened_at LIMIT 1""")]
        for item in incidents:
            with immediate_transaction(db):
                cur = db.execute("""UPDATE incidents SET notification_status='attempting',
                    notification_detail='native CMUX queue attempt started'
                    WHERE id=? AND status='open' AND (notification_status IS NULL OR notification_status='unavailable')""",
                    (item["id"],))
                if cur.rowcount != 1:
                    continue
                event(db, "incident_notification_intent", None, incident_id=item["id"])
            result = queue_engineer_message(item["id"], item["condition_key"],
                                            json.loads(item["evidence_json"]), target, cmux)
            with immediate_transaction(db):
                cur = db.execute("""UPDATE incidents SET notification_status=?,notification_detail=?,notification_at=?
                    WHERE id=? AND status='open' AND notification_status='attempting'""",
                    (result["status"], result["detail"], now(), item["id"]))
                if cur.rowcount == 1:
                    event(db, "incident_notification", None, incident_id=item["id"], **result)
            results.append(result)
    return results


def command_batch(args, state_dir):
    raw = json.loads(Path(args.file).read_text())
    require(isinstance(raw, list) and raw, "Batch file must contain a nonempty JSON array")
    prepared = []
    for item in raw:
        require(isinstance(item, dict), "Each batch item must be an object")
        required = {"key", "harness", "session", "surface", "size", "family", "workers",
                    "expected_runtime", "worktree", "command"}
        require(required <= set(item), f"Each item needs: {', '.join(sorted(required))}")
        owner = canonical_owner(item["harness"], item["session"], item["surface"])
        entry = argparse.Namespace(
            intent=item.get("intent"), retry_of=item.get("retry_of"), retry_reason=item.get("retry_reason"))
        entry.repo = item.get("repo")
        entry.worktree = item["worktree"]
        entry.size = item["size"]
        entry.family = item["family"]
        entry.workers = item["workers"]
        entry.cpu_cores = item.get("cpu_cores")
        entry.cpu_basis = item.get("cpu_basis")
        entry.cpu_profile = item.get("cpu_profile")
        entry.check_paths = item.get("check_paths", False)
        entry.expect_head = item.get("expect_head")
        entry.expected_runtime = item["expected_runtime"]
        content = request_content(entry, owner, item["command"])
        prepared.append((item["key"], content, owner))
    require(len({entry[0] for entry in prepared}) == len(prepared), "Batch contains duplicate request keys")
    hailing_snapshot = read_hailing_enrollment_snapshot()
    results = []
    with contextlib.closing(connect(state_dir)) as db:
        for key, content, _owner in prepared:
            check_new_submission(db, key, content)
        with immediate_transaction(db):
            # Validate all existing keys before committing any new member.
            for key, content, owner in prepared:
                existing = db.execute("SELECT * FROM reservations WHERE request_key=?", (key,)).fetchone()
                if existing:
                    digest = hashlib.sha256(json_text(content).encode()).hexdigest()
                    require(existing["content_sha256"] == digest and owner_matches(existing, owner),
                            f"Batch conflicts with existing request key {key!r}; no rows inserted")
                else:
                    require_hailing_enrollment(owner, hailing_snapshot)
            for key, content, owner in prepared:
                identifier, created = submit_one(db, key, content, owner, hailing_snapshot)
                results.append({"request_id": identifier, "request_key": key, "created": created})
    print(json.dumps({"requests": results}, indent=2))
    return results


def helper_attachment_evidence(db, reservation_ids):
    result = {identifier: {"present": False, "generation": None, "valid": True}
              for identifier in reservation_ids}
    for offset in range(0, len(reservation_ids), 500):
        chunk = reservation_ids[offset:offset + 500]
        placeholders = ",".join("?" for _ in chunk)
        rows = db.execute(f"""SELECT e.reservation_id,e.data_json FROM events e
            WHERE e.kind='helper_attached' AND e.reservation_id IN ({placeholders})
            AND e.id=(SELECT MAX(prior.id) FROM events prior
                      WHERE prior.reservation_id=e.reservation_id AND prior.kind='helper_attached')""",
            chunk).fetchall()
        for row in rows:
            try:
                data = json.loads(row["data_json"])
            except (TypeError, json.JSONDecodeError):
                data = None
            generation = data.get("generation") if isinstance(data, dict) else None
            result[row["reservation_id"]] = {
                "present": True,
                "generation": generation if type(generation) is int and generation > 0 else None,
                "valid": type(generation) is int and generation > 0}
    return result


def helper_diagnostic(row, attachment_evidence, state_dir, hailing_snapshot, at=None):
    at = now() if at is None else at
    generation = row.get("helper_generation")
    event_generation = attachment_evidence["generation"]
    history_basis = "unknown"
    attachment_state = "unknown"
    if type(generation) is int and generation > 0:
        if event_generation is not None and event_generation > generation:
            history_basis = "contradictory"
        else:
            history_basis = "generation_counter"
            attachment_state = "attached"
    elif type(generation) is int and generation == 0:
        if (attachment_evidence["present"] or row.get("helper_id") is not None or
                row.get("heartbeat_at") is not None):
            history_basis = "contradictory"
        else:
            history_basis = "generation_counter"
            attachment_state = "never_attached"
    elif event_generation is not None:
        history_basis = "retained_attachment_event"
        attachment_state = "attached"
    elif (not attachment_evidence["present"] and
          (row.get("helper_id") is not None or row.get("heartbeat_at") is not None)):
        history_basis = "current_helper_fields"
        attachment_state = "attached"
    history_known = attachment_state != "unknown"

    heartbeat = row.get("heartbeat_at")
    heartbeat_fresh = (row.get("helper_id") is not None and
                       isinstance(heartbeat, (int, float)) and math.isfinite(heartbeat) and
                       heartbeat >= at - HELPER_STALE_SECONDS)
    launch_intent = row.get("launch_intent_at") is not None
    lease_active = row.get("lease_active") == 1
    state = row.get("state")
    eligibility = ("held" if row.get("eligible_at") is None else
                   "delayed" if row["eligible_at"] > at else "eligible")
    evidence = {"helper_generation": generation,
                "helper_attached_event_present": attachment_evidence["present"],
                "latest_helper_attached_generation": event_generation,
                "latest_helper_attached_event_valid": attachment_evidence["valid"],
                "history_basis": history_basis,
                "helper_id_present": row.get("helper_id") is not None,
                "heartbeat_fresh": heartbeat_fresh,
                "launch_intent_recorded": launch_intent,
                "started_at_present": row.get("started_at") is not None,
                "lease_active": lease_active,
                "outcome": row.get("outcome"),
                "eligibility": eligibility,
                "wait_reason": row.get("wait_reason")}

    classification = "unknown"
    next_action = "Helper history is incomplete or contradictory. Inspect the reservation and do not attach until its launch state is clear."
    recovery_command = None
    if state == "finished":
        classification = "finished"
        if row.get("outcome") == "unknown":
            next_action = ("Inspect the stop evidence and preserve the unknown exit result. "
                           "If the owner is retiring and delivery is still pending, transfer the same reservation "
                           "to the accepted enrolled successor.")
        else:
            next_action = f"The command finished with recorded outcome {row.get('outcome') or 'unknown'}; inspect its result."
    elif state == "cancelled":
        classification = "cancelled"
        next_action = "This reservation was cancelled. Inspect its recorded event history."
    elif row.get("started_at") is not None and not launch_intent:
        classification = "unknown_after_launch"
        next_action = "A start timestamp exists without a launch intent. Inspect and obtain owner evidence; do not attach or replay."
    elif launch_intent:
        if state == "reserved" and lease_active and heartbeat_fresh:
            classification = "active_after_launch"
            next_action = "The launch intent, active lease, and fresh helper heartbeat indicate current command handling. Continue observing with inspect; do not attach or replay."
        elif state == "reserved":
            classification = "uncertain_after_launch"
            next_action = ("Inspect the exact workload and obtain owner evidence. "
                           "If the workload and its descendants have stopped, reconcile with "
                           "--outcome unknown --stopped-generation and record the stop evidence. "
                           "An inactive lease alone cannot establish a stop. Keep the request for inspection without replaying it.")
        else:
            classification = "unknown_after_launch"
            next_action = "A launch intent exists in an unexpected reservation state. Inspect and obtain owner evidence; do not attach or replay."
    elif not history_known:
        classification = "unknown_history"
    elif state == "waiting" and heartbeat_fresh:
        classification = "healthy_helper"
        next_action = "The existing helper heartbeat is fresh. Keep observing; do not replace a healthy helper."
    elif state == "waiting" and attachment_state == "never_attached":
        classification = "never_attached"
    elif state == "waiting" and attachment_state == "attached":
        classification = "stale_attached_helper"
    elif state == "reserved" and heartbeat_fresh:
        classification = "healthy_helper"
        next_action = "The existing helper heartbeat is fresh and the reservation has not recorded launch intent. Keep observing; do not replace a healthy helper."
    elif state == "reserved":
        classification = "reserved_without_fresh_helper"
        next_action = "The reservation is still reserved before launch. Inspect scheduler state; no attach command is printed until it returns to waiting."
    else:
        classification = "inactive"
        next_action = "Inspect the reservation state before taking action."

    if classification in ("never_attached", "stale_attached_helper"):
        owner = None
        owner_problem = None
        generation_valid = type(generation) is int and generation >= 0
        try:
            owner = canonical_owner(row.get("owner_harness"), row.get("owner_session"),
                                   row.get("owner_surface"))
        except WarpError as exc:
            owner_problem = str(exc)
        matches = ([target for target in hailing_snapshot["targets"]
                    if target["harness"] == owner["harness"] and
                    target["session"] == owner["session"] and
                    target["surface"] == owner["surface"]] if owner else [])
        owner_route_ok = (generation_valid and owner is not None and not hailing_snapshot["problem"] and
                          not hailing_snapshot["malformed"] and len(matches) == 1)
        if owner_route_ok:
            command = ["warp-drive", "--state-dir", str(Path(state_dir).expanduser().absolute()),
                       "attach", row["id"], "--harness", owner["harness"],
                       "--session", owner["session"], "--surface", owner["surface"], "--detach"]
            recovery_command = shlex.join(command)
            next_action = ("Attach a helper to this existing request. Any current hold or delay remains in force, "
                           "and admission is not guaranteed.")
        else:
            if not generation_valid:
                route_detail = "The helper generation counter is invalid."
            elif owner_problem:
                route_detail = "The stored owner identity is invalid."
            elif hailing_snapshot["problem"] or hailing_snapshot["malformed"]:
                route_detail = "The Hailing enrollment snapshot is unavailable or malformed."
            elif not matches:
                route_detail = "The stored owner has no exact Hailing enrollment."
            else:
                route_detail = "The stored owner has duplicate Hailing enrollments."
            if not generation_valid:
                next_action = f"{route_detail} Inspect the reservation and obtain owner evidence before recovery; no recovery command is printed."
            else:
                next_action = f"{route_detail} Follow `hailing-frequencies guide --print` and inspect again; no recovery command is printed."

    return {"classification": classification, "evidence": evidence,
            "next_action": next_action, "recovery_command": recovery_command}


def attribution_status(db, at):
    observation = get_setting(db, "cpu_attribution")
    if not observation:
        return {"state": "unavailable"}
    if at - observation["at"] > 2 * ATTRIBUTION_INTERVAL_SECONDS:
        return {"at": observation["at"], "state": "stale"}
    return observation


def status_data(db, state_dir=DEFAULT_STATE):
    at = now()
    latest, mean, fresh = fresh_host_window(db, at)
    hailing_snapshot = read_hailing_enrollment_snapshot()
    targets = hailing_snapshot["targets"]
    rows = db.execute("""SELECT r.id,r.request_key,r.repo,r.worktree_path,r.owner_harness,
        r.owner_session,r.owner_surface,r.size,r.family,r.workers,r.requested_cpu_cores,r.cpu_basis,
        r.expected_runtime,r.state,r.outcome,
        r.exit_code,r.created_at,r.eligible_at,r.credit_seconds,r.heartbeat_at,
        r.helper_id,r.helper_generation,r.granted_at,r.started_at,r.launch_intent_at,
        r.lease_active,r.ended_at,r.wait_reason,r.priority,r.wake_status,
        r.worktree_id,w.order_position,w.served_round
        FROM reservations r JOIN worktrees w ON w.id=r.worktree_id
        WHERE r.state IN ('waiting','reserved') ORDER BY w.order_position,r.sequence""").fetchall()
    rows = [dict(item) for item in rows]
    attachments = helper_attachment_evidence(db, [item["id"] for item in rows])
    for item in rows:
        item["helper_diagnostic"] = helper_diagnostic(
            item, attachments[item["id"]], state_dir, hailing_snapshot, at)
        for key in ("owner_surface", "helper_id", "helper_generation", "launch_intent_at", "lease_active", "started_at"):
            item.pop(key, None)
    return {"at": at, "target_cpu_fraction": get_setting(db, "target_cpu_fraction"),
            "logical_cpus": latest["logical_cpus"] if latest else os.cpu_count(),
            "cpu_busy": latest["cpu_busy"] if latest else None,
            "cpu_30s_mean": mean, "sample_age_seconds": round(at-latest["at"], 2) if latest else None,
            "memory_pressure": policy.memory_severity(latest["memory_pressure"]) if latest else "unknown",
            "sample_fresh": fresh, "round": get_setting(db, "current_round"),
            "worktrees": [dict(item) for item in db.execute("SELECT id,path,order_position,served_round FROM worktrees ORDER BY order_position")],
            "reservations": rows,
            "admission": admission_diagnostics(db, at),
            "cpu_attribution": attribution_status(db, at),
            "completion_route_gaps": completion_route_gaps(db, targets),
            "open_incidents": [dict(item) for item in db.execute("SELECT id,condition_key,opened_at,updated_at,notification_status FROM incidents WHERE status='open' ORDER BY opened_at")],
            "notifications_enabled": get_setting(db, "notifications_enabled"),
            "policy_version": get_setting(db, "policy_version"),
            "order_revision": int(get_setting(db, "order_revision") or 0)}


def inspect_data(db, key, state_dir=DEFAULT_STATE):
    row = current_request(db, key)
    hailing_snapshot = read_hailing_enrollment_snapshot()
    targets = hailing_snapshot["targets"]
    value = request_dict(row)
    events = []
    attachment_summary = {"present": False, "generation": None, "valid": True}
    for item in db.execute("SELECT * FROM events WHERE reservation_id=? ORDER BY id", (row["id"],)):
        try:
            data = json.loads(item["data_json"])
        except (TypeError, json.JSONDecodeError):
            data = None
        events.append({"at": item["at"], "kind": item["kind"], "data": data})
        if item["kind"] == "helper_attached":
            event_generation = data.get("generation") if isinstance(data, dict) else None
            attachment_summary = {"present": True,
                                 "generation": event_generation if type(event_generation) is int and event_generation > 0 else None,
                                 "valid": type(event_generation) is int and event_generation > 0}
    value["helper_diagnostic"] = helper_diagnostic(
        dict(row), attachment_summary, state_dir, hailing_snapshot)
    route = completion_route_info(row, targets)
    if route is not None:
        value["completion_route"] = route
    return {"reservation": value,
            "admission": admission_diagnostics(db, focus_request_id=row["id"]),
            "events": events}


def doctor_data(db):
    at = now()
    latest, mean, fresh = fresh_host_window(db, at)
    hailing = hailing_launcher()
    targets = read_hailing_targets()
    stale = [dict(row) for row in db.execute("SELECT id,state,heartbeat_at,launch_intent_at,outcome FROM reservations WHERE state IN ('waiting','reserved') AND heartbeat_at IS NOT NULL AND heartbeat_at<?",
                                             (now()-HELPER_STALE_SECONDS,))]
    lock_path = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent / "scheduler.lock"
    scheduler_state = "not_running"
    if lock_path.exists() and not lock_path.is_symlink():
        with lock_path.open("a") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(stream, fcntl.LOCK_UN)
            except BlockingIOError:
                scheduler_state = "running"
    return {"ok": True, "database": "ok", "scheduler": scheduler_state,
            "sample_fresh": fresh, "sample_age_seconds": round(now()-latest["at"], 2) if latest else None,
            "sample_count": db.execute("SELECT count(*) FROM host_samples").fetchone()[0],
            "stale_helpers": stale, "hailing_launcher": hailing,
            "hailing_engineer_enrolled": hailing_engineer_target(targets) is not None,
            "admission": admission_diagnostics(db, at),
            "cpu_attribution": attribution_status(db, at),
            "completion_route_gaps": completion_route_gaps(db, targets),
            "open_incidents": db.execute("SELECT count(*) FROM incidents WHERE status='open'").fetchone()[0],
            "pending_completion_wakes": db.execute("SELECT count(*) FROM reservations WHERE state='finished' AND wake_status IN ('pending','unavailable')").fetchone()[0],
            "uncertain_completion_wakes": db.execute("SELECT count(*) FROM reservations WHERE state='finished' AND wake_status IN ('attempting','uncertain')").fetchone()[0],
            "configured_notifications_enabled": get_setting(db, "notifications_enabled"),
            "delivery_receipt_tracking": "not provided; actual prompt reception requires native pilot observation"}


def read_starfleet_caller(stream):
    raw = stream.read(16 * 1024 + 1)
    if not isinstance(raw, bytes) or len(raw) > 16 * 1024:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        return None
    if (not isinstance(value, dict) or set(value) != {"schema_version", "caller"}
            or value.get("schema_version") != 1 or not isinstance(value.get("caller"), dict)
            or set(value["caller"]) != {"harness", "session", "workspace", "surface"}):
        return None
    caller = value["caller"]
    if (caller.get("harness") not in ("claude", "codex", "muse", "opencode")
            or any(not isinstance(caller.get(key), str) or not caller[key]
                   for key in ("session", "workspace", "surface"))):
        return None
    return caller


def _read_star_fleet_file(path, maximum=STARFLEET_DIAGNOSTIC_LIMIT):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("diagnostic file is unavailable") from None
    try:
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            value = stream.read(maximum + 1)
        require(len(value) <= maximum, "diagnostic file exceeds its size limit")
        return value
    except OSError:
        raise ValueError("diagnostic file is unreadable") from None
    finally:
        os.close(descriptor)


def _starfleet_hailing_route(caller):
    if caller is None:
        return "unknown"
    try:
        raw = _read_star_fleet_file(hailing_state_dir() / "config.json")
        if raw is None:
            return "missing"
        config = json.loads(raw.decode("utf-8"))
        require(isinstance(config, dict) and config.get("version") == 1
                and isinstance(config.get("targets"), list), "Hailing config is invalid")
        targets, malformed = valid_hailing_targets(config)
        owner = canonical_owner(caller["harness"], caller["session"], caller["surface"])
        workspace = canonical_uuid(caller["workspace"], "caller workspace")
        exact = [target for target in targets if target["harness"] == owner["harness"]
                 and target["session"] == owner["session"] and target["surface"] == owner["surface"]
                 and target["workspace"] == workspace]
        return "ready" if len(exact) == 1 else "blocked" if malformed else "missing"
    except (OSError, ValueError, KeyError, TypeError, UnicodeError):
        return "unknown"


def warp_drive_diagnostic_report(state_dir, caller=None):
    checks = {"configuration": "unknown", "registration": "not_applicable", "worker": "unknown",
              "intended_delivery": "unknown", "observed_delivery": "unknown"}
    directory = Path(state_dir).expanduser().absolute()
    database_path = directory / "warp-drive.sqlite3"
    if directory.is_symlink() or database_path.is_symlink():
        checks["configuration"] = "blocked"
        return {"schema_version": 1, "checks": checks}
    if not database_path.exists():
        checks["configuration"] = "missing"
        return {"schema_version": 1, "checks": checks}
    if any(Path(str(database_path) + suffix).exists() or Path(str(database_path) + suffix).is_symlink()
           for suffix in ("-wal", "-shm", "-journal")):
        return {"schema_version": 1, "checks": checks}
    db = None
    settings = {}
    try:
        uri = database_path.as_uri() + "?mode=ro&immutable=1"
        db = sqlite3.connect(uri, uri=True, timeout=0.1)
        db.execute("PRAGMA query_only=ON")
        tables = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        required_tables = {"settings", "worktrees", "reservations", "events", "host_samples", "incidents"}
        require(required_tables.issubset(tables), "Warp-drive schema is incomplete")
        settings_columns = {row[1] for row in db.execute("PRAGMA table_info(settings)")}
        require({"key", "value"}.issubset(settings_columns), "Warp-drive settings schema is incomplete")
        columns = {row[1] for row in db.execute("PRAGMA table_info(reservations)")}
        require({"requested_cpu_cores", "cpu_basis", "heartbeat_at", "state"}.issubset(columns),
                "Warp-drive schema requires a migration")
        setting_keys = ("schema_version", "notifications_enabled", "operator", "delegates",
                        "target_cpu_fraction", "warning_heavy_limit")
        setting_rows = db.execute(
            "SELECT key,substr(value,1,4097),length(value) FROM settings WHERE key IN (" +
            ",".join("?" for _ in setting_keys) + ")", setting_keys).fetchall()
        require(all(size <= 4096 for _key, _value, size in setting_rows),
                "Warp-drive setting exceeds the diagnostic size limit")
        settings = {key: json.loads(value) for key, value, _size in setting_rows}
        require(settings.get("schema_version") == 1 and
                type(settings.get("notifications_enabled")) is bool and
                isinstance(settings.get("operator"), str) and bool(settings["operator"]) and
                isinstance(settings.get("delegates"), list) and
                type(settings.get("target_cpu_fraction")) in (int, float) and
                0 < settings["target_cpu_fraction"] <= 1 and
                type(settings.get("warning_heavy_limit")) is int and settings["warning_heavy_limit"] >= 0,
                "Warp-drive setup settings are incomplete")
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        checks["configuration"] = "blocked"
        return {"schema_version": 1, "checks": checks}
    finally:
        if db is not None:
            db.close()
    checks["configuration"] = "ready"
    route = _starfleet_hailing_route(caller)
    if settings["notifications_enabled"] is False:
        checks["intended_delivery"] = "blocked"
    else:
        checks["intended_delivery"] = route
    return {"schema_version": 1, "checks": checks}


def build_parser():
    parser = argparse.ArgumentParser(prog="warp-drive", description="Deterministic local CPU reservations for agent-owned work")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE,
                        help=f"private state directory (default: {DEFAULT_STATE})")
    sub = parser.add_subparsers(dest="command_name", required=True)

    sub.add_parser("init", help="initialize private local state")
    guide = sub.add_parser("guide", help="print the agent guide without opening state")
    guide.add_argument("--print", dest="print_guide", action="store_true", required=True)
    owner_args = sub.add_parser("owner-args",
                                help="print arguments for the current native owner with an exact Hailing enrollment")
    owner_args.add_argument("--format", choices=("human", "json", "shell"), default="human")
    submit = sub.add_parser("submit", help="create or reuse one stable request for a CPU phase")
    _add_request_args(submit)
    run = sub.add_parser("run", help="submit and attach a CPU phase; use status or inspect for current wait diagnostics",
                         description="Run output cannot predict a later scheduler decision; use status or inspect for a passive point-in-time wait snapshot.")
    _add_request_args(run)
    run.add_argument("--detach", action="store_true", help="launch helper in a separate POSIX session and write a log")
    run.add_argument("--attach-timeout", type=float, help="stop waiting after this many seconds; reservation remains intact")
    attach = sub.add_parser("attach", help=ATTACH_RECOVERY_HELP,
                            description=ATTACH_RECOVERY_HELP)
    attach.add_argument("request_id")
    attach.add_argument("--harness", choices=("claude", "codex", "opencode"), required=True)
    attach.add_argument("--session", required=True)
    attach.add_argument("--surface", required=True)
    attach.add_argument("--timeout", type=float,
                        help="stop this recovery helper's wait; the reservation remains for later recovery")
    attach.add_argument("--detach", action="store_true",
                        help="run this recovery helper in a separate session and append output to its private log")
    batch = sub.add_parser("batch", help="atomically submit independent CPU-phase requests from a JSON array")
    batch.add_argument("--file", required=True)
    scheduler_parser = sub.add_parser("scheduler", help="run the single periodic sampler, fair grant and observation loop")
    scheduler_parser.add_argument("--once", action="store_true")
    scheduler_parser.add_argument("--send", action="store_true",
                                  help="send pending completion and engineer messages from this native terminal")
    sub.add_parser("status", help="passively show reservation and admission snapshots without attaching",
                   description="Passively show queue and host observations without attaching or replacing a helper. Admission diagnostics are a point-in-time snapshot, not a FIFO rank or ETA.")
    inspect = sub.add_parser("inspect", help="passively show one reservation and admission snapshot without attaching",
                             description="Passively show one reservation, its event history and current admission context without attaching or replacing a helper. Diagnostics are a point-in-time snapshot, not a FIFO rank or ETA.")
    inspect.add_argument("request_id")
    cancel = sub.add_parser("cancel", help="cancel a waiting or not-yet-started reservation")
    cancel.add_argument("request_id")
    cancel.add_argument("--reason", help="optional reason for cancelling before launch")
    delay = sub.add_parser("delay", help="set or clear eligibility time")
    delay.add_argument("request_id")
    group = delay.add_mutually_exclusive_group(required=True)
    group.add_argument("--seconds", type=float)
    group.add_argument("--until", type=float)
    group.add_argument("--hold", action="store_true")
    group.add_argument("--resume", action="store_true")
    transfer = sub.add_parser("transfer", help="transfer current owner without replaying work")
    transfer.add_argument("request_id")
    transfer.add_argument("--harness", choices=("claude", "codex", "opencode"), required=True)
    transfer.add_argument("--session", required=True)
    transfer.add_argument("--surface", required=True)
    transfer.add_argument("--reason", required=True)
    transfer.add_argument("--from-session", required=True,
                          help="the exact current owner session authorizing this transfer")
    transfer.add_argument("--completion-only", action="store_true",
                          help="move only launched work or an unsent completion under an exact handoff")
    transfer.add_argument("--from-harness", choices=("claude", "codex", "opencode"))
    transfer.add_argument("--from-surface")
    transfer.add_argument("--from-worktree", type=Path)
    transfer.add_argument("--operation-id", help="stable handoff operation UUID for reconciliation")
    order = sub.add_parser("order", help="place a worktree in manual service order")
    order.add_argument("worktree")
    anchor = order.add_mutually_exclusive_group()
    anchor.add_argument("--before")
    anchor.add_argument("--after")
    order.add_argument("--actor", required=True)
    order.add_argument("--revision", type=int, required=True)
    boost = sub.add_parser("boost", help="set or remove one bounded worktree turn preference")
    boost.add_argument("request_id")
    boost.add_argument("--actor", required=True)
    boost.add_argument("--reason", required=True)
    boost.add_argument("--remove", action="store_true")
    config = sub.add_parser("config", help="configure target, warning admission, authority, delegates and notifications")
    config_sub = config.add_subparsers(dest="config_action", required=True)
    target = config_sub.add_parser("target")
    target.add_argument("cpu_fraction", type=float)
    target.add_argument("--actor", required=True)
    warning_heavy_limit = config_sub.add_parser("warning-heavy-limit",
        help="set the maximum reserved heavy claims allowed during warning pressure")
    warning_heavy_limit.add_argument("limit", type=int)
    warning_heavy_limit.add_argument("--actor", required=True)
    unmanaged_cpu = config_sub.add_parser("unmanaged-cpu", help="set sustained unmanaged CPU notification thresholds")
    unmanaged_cpu.add_argument("--cores", type=float, required=True)
    unmanaged_cpu.add_argument("--seconds", type=int, required=True)
    unmanaged_cpu.add_argument("--actor", required=True)
    operator = config_sub.add_parser("operator")
    operator.add_argument("identity")
    operator.add_argument("--actor", required=True)
    delegate = config_sub.add_parser("delegate")
    delegate.add_argument("action", choices=("add", "remove", "list"))
    delegate.add_argument("identity", nargs="?")
    delegate.add_argument("--actor", required=True)
    notifications = config_sub.add_parser("notifications")
    notifications.add_argument("mode", choices=("on", "off"))
    notifications.add_argument("--actor", required=True)
    profile = config_sub.add_parser("cpu-profile", help="configure a machine-local CPU estimate")
    profile_modes = profile.add_subparsers(dest="profile_action", required=True)
    for name in ("set", "remove"):
        action = profile_modes.add_parser(name)
        action.add_argument("name")
        action.add_argument("workers", type=int)
        action.add_argument("--actor", required=True)
        if name == "set":
            action.add_argument("cores", type=float)
            action.add_argument("--basis", required=True)
    profile_modes.add_parser("suggest", help="report measured CPU for recent heavy jobs")
    config_sub.add_parser("show")
    doctor = sub.add_parser("doctor", help="inspect local scheduler, sample and Hailing readiness")
    doctor.add_argument("--starfleet-json", action="store_true",
                        help="emit normalized read-only setup states for Starfleet Doctor")
    incident = sub.add_parser("incident", help="inspect or record evidence for an exceptional condition")
    incident.add_argument("incident_id")
    incident.add_argument("--evidence")
    incident.add_argument("--action")
    incident.add_argument("--outcome")
    incident.add_argument("--resolve", action="store_true")
    reconcile = sub.add_parser("reconcile", help="record owner evidence for an uncertain command")
    reconcile.add_argument("request_id")
    reconcile.add_argument("--harness", choices=("claude", "codex", "opencode"), required=True)
    reconcile.add_argument("--session", required=True)
    reconcile.add_argument("--surface", required=True)
    reconcile.add_argument("--outcome", choices=("unknown", "succeeded", "failed"), required=True)
    reconcile.add_argument("--evidence", required=True)
    reconcile.add_argument("--exit-code", type=int)
    reconcile.add_argument("--stopped-generation", type=int,
                           help="release an unknown reservation after verifying its exact workload stopped")
    reconcile.add_argument("--actor", help="configured operator or delegate for a verified stop")
    return parser


def _add_request_args(parser):
    parser.add_argument("--key", required=True)
    parser.add_argument("--harness", choices=("claude", "codex", "opencode"), required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--surface", required=True)
    parser.add_argument("--size", choices=("light", "heavy"), required=True,
                        help="bounded demand category for this CPU phase")
    parser.add_argument("--family", required=True,
                        help="workload family for later raw-data classification")
    parser.add_argument("--workers", type=int, required=True,
                        help="independent simultaneous workload slots, not internal backend threads or serial phases")
    parser.add_argument("--cpu-cores", type=float,
                        help=f"optional positive CPU admission estimate; requires scheduler policy {policy.POLICY_VERSION}")
    parser.add_argument("--cpu-basis",
                        help="nonempty evidence or bound basis required with --cpu-cores")
    parser.add_argument("--cpu-profile", help="optional local profile for this known workload")
    parser.add_argument("--intent", choices=("required", "diagnostic"),
                        help="optional purpose for first-attempt reporting")
    parser.add_argument("--retry-of", help="terminal reservation ID being retried")
    parser.add_argument("--check-paths", action="store_true",
                        help="check an explicit executable path or supported shell script before queueing and launch")
    parser.add_argument("--expect-head", metavar="SHA",
                        help="require the full Git HEAD commit ID before queueing and launch")
    parser.add_argument("--retry-reason", help="optional reason for this retry")
    parser.add_argument("--expected-runtime", type=float, required=True,
                        help="expected duration of this command phase in seconds")
    parser.add_argument("--repo")
    parser.add_argument("--worktree")
    parser.add_argument("command", nargs=argparse.REMAINDER)


def main(argv=None):
    product_umask = os.umask(0o077)
    try:
        return _main(argv, product_umask)
    finally:
        os.umask(product_umask)


def _main(argv, product_umask):
    args = build_parser().parse_args(argv)
    state_dir = Path(args.state_dir).expanduser().absolute()
    if args.command_name == "guide":
        guide_path = Path(__file__).with_name("guide.md")
        sys.stdout.write(guide_path.read_text(encoding="utf-8"))
        return 0
    if args.command_name == "doctor" and args.starfleet_json:
        caller = None if sys.stdin.isatty() else read_starfleet_caller(sys.stdin.buffer)
        report = warp_drive_diagnostic_report(state_dir, caller)
        print(json.dumps(report, separators=(",", ":")))
        return 0
    if args.command_name == "owner-args":
        result = verified_owner_arguments()
        if args.format == "json":
            print(json.dumps(result, indent=2))
        elif args.format == "shell":
            print(result["shell_arguments"])
        else:
            owner = result["owner"]
            print("Verified current native owner with one exact Hailing enrollment:")
            print(f"  harness: {owner['harness']}")
            print(f"  session: {owner['session']}")
            print(f"  surface: {owner['surface']}")
            print(f"  arguments: {result['shell_arguments']}")
            print("Completion delivery is not verified by this check.")
        return 0
    if (args.command_name == "config" and args.config_action == "cpu-profile"
            and args.profile_action == "suggest"):
        print(json.dumps(read_cpu_profile_report(state_dir), indent=2))
        return 0
    if args.command_name == "init":
        with contextlib.closing(connect(state_dir)) as db:
            print(json.dumps({"initialized": str(state_dir), "operator": get_setting(db, "operator")}, indent=2))
        return 0
    if args.command_name == "submit":
        owner = owner_from_args(args)
        command = args.command[1:] if args.command and args.command[0] == "--" else args.command
        content = request_content(args, owner, list(command))
        hailing_snapshot = read_hailing_enrollment_snapshot()
        with contextlib.closing(connect(state_dir)) as db:
            check_new_submission(db, args.key, content)
            with immediate_transaction(db):
                request_id, created = submit_one(db, args.key, content, owner, hailing_snapshot)
        print(json.dumps({"request_id": request_id, "request_key": args.key, "created": created}, indent=2))
        return 0
    if args.command_name == "run":
        owner = owner_from_args(args)
        result = cli_submit(args, state_dir, detach=args.detach, product_umask=product_umask)
        return 0 if args.detach else helper_exit_code(result)
    if args.command_name == "attach":
        request_id = args.request_id
        owner = owner_from_args(args)
        if args.detach:
            return detach_helper(args, state_dir, request_id, owner,
                                 product_umask=product_umask)
        return helper_exit_code(run_helper(state_dir, request_id, owner, timeout=args.timeout,
                                           product_umask=product_umask))
    if args.command_name == "batch":
        command_batch(args, state_dir)
        return 0
    if args.command_name == "scheduler":
        scheduler(state_dir, once=args.once, send=args.send)
        return 0
    with contextlib.closing(connect(state_dir)) as db:
        if args.command_name == "status":
            print(json.dumps(status_data(db, state_dir), indent=2, default=str))
        elif args.command_name == "inspect":
            print(json.dumps(inspect_data(db, args.request_id, state_dir), indent=2, default=str))
        elif args.command_name == "doctor":
            print(json.dumps(doctor_data(db), indent=2, default=str))
        elif args.command_name == "incident":
            with immediate_transaction(db):
                row = db.execute("SELECT * FROM incidents WHERE id=? OR condition_key=? ORDER BY CASE WHEN status='open' THEN 0 ELSE 1 END,opened_at DESC LIMIT 1",
                                 (args.incident_id, args.incident_id)).fetchone()
                require(row is not None, "Incident not found")
                if args.evidence is not None or args.action is not None or args.outcome is not None:
                    require(args.evidence and args.action and args.outcome,
                            "Recording incident work requires --evidence, --action, and --outcome")
                    evidence = json.loads(row["evidence_json"])
                    observations = evidence.setdefault("engineer_observations", [])
                    observation = {"at": now(), "evidence": args.evidence,
                                   "action": args.action, "outcome": args.outcome}
                    observations.append(observation)
                    db.execute("UPDATE incidents SET evidence_json=?,updated_at=? WHERE id=?",
                               (json_text(evidence), now(), row["id"]))
                    event(db, "incident_observation", None, incident_id=row["id"], **observation)
                if args.resolve and row["status"] == "open":
                    db.execute("UPDATE incidents SET status='resolved',resolved_at=?,updated_at=? WHERE id=?",
                               (now(), now(), row["id"]))
                    event(db, "incident_resolved", None, incident_id=row["id"], detail=args.outcome or "operator resolved")
                row = db.execute("SELECT * FROM incidents WHERE id=?", (row["id"],)).fetchone()
            value = dict(row)
            value["evidence"] = json.loads(value.pop("evidence_json"))
            print(json.dumps(value, indent=2, default=str))
        elif args.command_name == "reconcile":
            owner = owner_from_args(args)
            stopped = args.stopped_generation is not None
            require(args.actor is None or stopped, "--actor requires --stopped-generation")
            if stopped:
                require(args.outcome == "unknown" and args.exit_code is None and args.evidence.strip(),
                        "Stopped-workload reconciliation requires unknown outcome and stop evidence, with no exit code")
            with immediate_transaction(db):
                row = current_request(db, args.request_id)
                require(owner_matches(row, owner), "Only the current owner may reconcile this reservation"
                        if args.actor is None else "The recorded owner changed; inspect the reservation again")
                if args.actor is not None:
                    resolve_actor(db, args.actor)
                require(row["state"] == "reserved" and row["launch_intent_at"] is not None,
                        "Only a launched reservation can be reconciled")
                if stopped:
                    require(row["helper_generation"] == args.stopped_generation,
                            "Helper generation changed; inspect the workload again")
                    require(row["outcome"] == "unknown" and not row["lease_active"] and
                            row["heartbeat_at"] is not None and now() - row["heartbeat_at"] > HELPER_STALE_SECONDS and
                            row["exit_code"] is None and row["ended_at"] is None,
                            "Stopped-workload reconciliation requires an expired unknown claim without an exit receipt")
                    db.execute("""UPDATE reservations SET state='finished',wake_status='pending',wake_detail=NULL
                        WHERE id=?""", (row["id"],))
                elif args.outcome == "unknown":
                    db.execute("UPDATE reservations SET outcome='unknown',lease_active=0 WHERE id=?",
                               (row["id"],))
                else:
                    db.execute("UPDATE reservations SET state='finished',outcome=?,exit_code=?,ended_at=?,lease_active=0,wake_status='pending' WHERE id=?",
                               (args.outcome, args.exit_code, now(), row["id"]))
                event(db, "stopped_workload_released" if stopped else "owner_reconciled",
                      row["id"], outcome=args.outcome,
                      exit_code=args.exit_code, evidence=args.evidence,
                      **({"helper_generation": args.stopped_generation, "actor": args.actor} if stopped else {}),
                      **child_accounting_unavailable(
                          "owner reconciliation has no helper-observed wait4 sample"))
                finished = stopped or args.outcome != "unknown"
                if finished:
                    resolve_incident(db, f"command-uncertain:{row['id']}")
                    resolve_incident(db, f"runtime-overdue:{row['id']}")
            print(json.dumps({"request_id": row["id"], "outcome": args.outcome,
                              "state": "finished" if finished else "reserved",
                              "evidence_recorded": True,
                              "wake_status": "pending" if finished else None}, indent=2))
        elif args.command_name == "cancel":
            reason = optional_reason(args.reason, "--reason")
            with immediate_transaction(db):
                row = current_request(db, args.request_id)
                if row["state"] == "cancelled":
                    pass
                else:
                    require(row["state"] == "waiting" or (row["state"] == "reserved" and row["launch_intent_at"] is None),
                            "Started work is not stopped by warp-drive; the owner remains responsible")
                    cur = db.execute("UPDATE reservations SET state='cancelled',outcome='cancelled',ended_at=?,lease_active=0,cancel_reason=? WHERE id=? AND state=? AND launch_intent_at IS ?",
                                     (now(), reason, row["id"], row["state"], row["launch_intent_at"]))
                    require(cur.rowcount == 1, "Reservation changed while cancelling; inspect current status")
                    event(db, "cancelled", row["id"], idempotent=False,
                          **({"reason": reason} if reason is not None else {}))
            print(json.dumps({"request_id": row["id"], "state": "cancelled"}, indent=2))
        elif args.command_name == "delay":
            with immediate_transaction(db):
                row = current_request(db, args.request_id)
                require(row["state"] == "waiting", "Only waiting reservations can be delayed or held")
                freeze_credit(db, row, now())
                if args.hold:
                    eligible_at = None
                    label = "held by owner"
                elif args.resume:
                    eligible_at = now()
                    label = "eligible after hold"
                elif args.seconds is not None:
                    require(args.seconds >= 0, "--seconds must be nonnegative")
                    eligible_at = now() + args.seconds
                    label = "delayed until requested time"
                else:
                    eligible_at = args.until
                    require(eligible_at >= now(), "--until must be a future Unix timestamp")
                    label = "delayed until requested time"
                db.execute("UPDATE reservations SET eligible_at=?,credit_started_at=?,wait_reason=? WHERE id=?",
                           (eligible_at, max(now(), eligible_at) if eligible_at is not None else None,
                            label, row["id"]))
                event(db, "eligibility_changed", row["id"], eligible_at=eligible_at,
                      held=eligible_at is None, preserved_credit_seconds=row["credit_seconds"])
            print(json.dumps({"request_id": row["id"], "eligible_at": eligible_at,
                              "credit_seconds": row["credit_seconds"]}, indent=2))
        elif args.command_name == "transfer":
            owner = owner_from_args(args)
            exact_options = (args.from_harness, args.from_surface, args.from_worktree, args.operation_id)
            require(all(exact_options) if args.completion_only else not any(exact_options),
                    "--completion-only requires --from-harness, --from-surface, --from-worktree and --operation-id")
            operation = None
            if args.completion_only:
                predecessor = canonical_owner(args.from_harness, args.from_session, args.from_surface)
                operation = canonical_uuid(args.operation_id, "--operation-id")
                require(predecessor != owner, "Handoff requires a different owner")
            with immediate_transaction(db):
                if operation is None:
                    row = current_request(db, args.request_id)
                else:
                    request_id = canonical_uuid(args.request_id, "reservation ID").lower()
                    row = db.execute("SELECT * FROM reservations WHERE id=?", (request_id,)).fetchone()
                    require(row is not None, "Completion transfer requires the exact reservation ID")
                old = {"harness": row["owner_harness"], "session": row["owner_session"], "surface": row["owner_surface"]}
                if operation is not None:
                    require(args.from_worktree.is_absolute() and
                            str(args.from_worktree.resolve(strict=True)) == row["worktree_path"],
                            "Reservation is outside the exact handoff checkout")
                    transition = db.execute("""SELECT data_json FROM events
                        WHERE reservation_id=? AND kind='owner_transferred' ORDER BY id DESC LIMIT 1""",
                        (row["id"],)).fetchone()
                    last = json.loads(transition["data_json"]) if transition else {}
                    if last.get("operation_id") == operation:
                        require(old == owner and last.get("old_owner") == predecessor
                                and last.get("new_owner") == owner and last.get("reason") == args.reason,
                                "Recorded transfer conflicts with this handoff")
                        print(json.dumps({"request_id": row["id"], "from": predecessor, "to": owner,
                                          "operation_id": operation, "idempotent": True}, indent=2))
                        return 0
                    prior_operation = db.execute("""SELECT 1 FROM events
                        WHERE reservation_id=? AND kind='owner_transferred'
                        AND json_extract(data_json, '$.operation_id')=? LIMIT 1""",
                        (row["id"], operation)).fetchone()
                    require(prior_operation is None, "A later transition superseded this handoff")
                    require(old == predecessor, "Exact predecessor no longer owns this reservation")
                    require(
                        (row["state"] == "reserved" and row["launch_intent_at"] is not None
                         and row["wake_status"] is None)
                        or (row["state"] == "finished" and row["wake_status"] in ("pending", "unavailable")),
                        "Work is unlaunched or completion dispatch has begun; retain the recorded owner",
                    )
                else:
                    require(row["owner_session"] == canonical_session(row["owner_harness"], args.from_session),
                            "--from-session must be the current reservation owner")
                if row["state"] == "waiting":
                    freeze_credit(db, row, now())
                    db.execute("UPDATE reservations SET helper_id=NULL,heartbeat_at=NULL,credit_started_at=NULL WHERE id=?",
                               (row["id"],))
                    event(db, "waiting_helper_fenced_on_transfer", row["id"], old_session=old["session"])
                elif row["state"] == "reserved" and row["launch_intent_at"] is None:
                    freeze_credit(db, row, now())
                    db.execute("""UPDATE reservations SET state='waiting',lease_active=0,
                        reservation_claim=NULL,claim_helper_id=NULL,claim_generation=NULL,
                        granted_at=NULL,helper_id=NULL,heartbeat_at=NULL,credit_started_at=NULL,
                        wait_reason='owner transferred before launch; new owner must attach'
                        WHERE id=?""", (row["id"],))
                    event(db, "unstarted_reservation_requeued_on_transfer", row["id"], old_session=old["session"])
                cur = db.execute("UPDATE reservations SET owner_harness=?,owner_session=?,owner_surface=? WHERE id=? AND owner_harness=? AND owner_session=? AND owner_surface=?",
                                 (owner["harness"], owner["session"], owner["surface"], row["id"],
                                  old["harness"], old["session"], old["surface"]))
                require(cur.rowcount == 1, "Reservation owner changed during transfer; inspect current status")
                receipt = {"operation_id": operation, "idempotent": False} if operation else {}
                event(db, "owner_transferred", row["id"], old_owner=old, new_owner=owner,
                      reason=args.reason, **receipt)
            print(json.dumps({"request_id": row["id"], "from": old, "to": owner, **receipt}, indent=2))
        elif args.command_name == "order":
            with immediate_transaction(db):
                resolve_actor(db, args.actor)
                revision = update_order(db, args.worktree, args.before, args.after, args.revision,
                                        actor=args.actor)
                event(db, "order_authorized", None, actor=args.actor, revision=revision)
            print(json.dumps({"order_revision": revision}, indent=2))
        elif args.command_name == "boost":
            with immediate_transaction(db):
                resolve_actor(db, args.actor)
                row = current_request(db, args.request_id)
                priority = 0 if args.remove else 1
                db.execute("UPDATE reservations SET priority=?,priority_actor=?,priority_reason=? WHERE id=?",
                           (priority, args.actor, args.reason, row["id"]))
                event(db, "boost_changed", row["id"], priority=priority, actor=args.actor, reason=args.reason)
            print(json.dumps({"request_id": row["id"], "priority": priority}, indent=2))
        elif args.command_name == "config":
            with immediate_transaction(db):
                action = args.config_action
                if action == "target":
                    resolve_actor(db, args.actor)
                    require(0.1 <= args.cpu_fraction <= 1.0, "CPU target must be in 0.10..1.00")
                    set_setting(db, "target_cpu_fraction", args.cpu_fraction)
                    event(db, "target_changed", None, cpu_fraction=args.cpu_fraction)
                elif action == "warning-heavy-limit":
                    resolve_actor(db, args.actor)
                    require(type(args.limit) is int and args.limit >= 0,
                            "warning heavy reservation limit must be a nonnegative integer")
                    set_setting(db, "warning_heavy_limit", args.limit)
                    event(db, "warning_heavy_limit_changed", None,
                          limit=args.limit, actor=args.actor)
                elif action == "unmanaged-cpu":
                    resolve_actor(db, args.actor)
                    require(math.isfinite(args.cores) and args.cores > 0 and args.seconds >= ATTRIBUTION_INTERVAL_SECONDS,
                            "Use positive finite cores and a duration of at least 30 seconds")
                    set_setting(db, "unmanaged_cpu_cores", args.cores)
                    set_setting(db, "unmanaged_cpu_seconds", args.seconds)
                    event(db, "unmanaged_cpu_threshold_changed", cores=args.cores, seconds=args.seconds, actor=args.actor)
                elif action == "operator":
                    resolve_actor(db, args.actor)
                    set_setting(db, "operator", args.identity)
                    event(db, "operator_changed", None, identity=args.identity)
                elif action == "delegate":
                    if args.action != "list":
                        resolve_actor(db, args.actor)
                    delegates = list(get_setting(db, "delegates"))
                    if args.action == "list":
                        pass
                    else:
                        require(args.identity, "delegate add/remove requires an identity")
                        if args.action == "add" and args.identity not in delegates:
                            delegates.append(args.identity)
                        elif args.action == "remove":
                            delegates = [item for item in delegates if item != args.identity]
                        set_setting(db, "delegates", delegates)
                        event(db, "delegate_changed", None, action=args.action, identity=args.identity)
                elif action == "notifications":
                    resolve_actor(db, args.actor)
                    enabled = args.mode == "on"
                    set_setting(db, "notifications_enabled", enabled)
                    event(db, "notifications_changed", None, enabled=enabled)
                elif action == "cpu-profile":
                    resolve_actor(db, args.actor)
                    name = cpu_profile_name(args.name)
                    require(args.workers > 0, "Profile workers must be positive")
                    profiles = get_setting(db, "cpu_profiles") or {}
                    slots = profiles.setdefault(name, {})
                    workers = str(args.workers)
                    if args.profile_action == "set":
                        require(math.isfinite(args.cores) and args.cores > 0,
                                "Profile cores must be a finite positive number")
                        basis = optional_reason(args.basis, "--basis")
                        slots[workers] = {"cores": args.cores, "basis": basis}
                    else:
                        slots.pop(workers, None)
                        if not slots:
                            del profiles[name]
                    set_setting(db, "cpu_profiles", profiles)
                    event(db, "cpu_profile_changed", name=name, workers=args.workers,
                          action=args.profile_action, actor=args.actor)
                elif action == "show":
                    print(json.dumps({key: get_setting(db, key) for key in
                                      ("target_cpu_fraction", "operator", "delegates", "notifications_enabled",
                                       "warning_heavy_limit", "policy_version", "current_round",
                                       "order_revision")} | {
                                      "cpu_profiles": get_setting(db, "cpu_profiles") or {},
                                      "unmanaged_cpu_cores": get_setting(db, "unmanaged_cpu_cores") or UNMANAGED_CPU_CORES,
                                      "unmanaged_cpu_seconds": get_setting(db, "unmanaged_cpu_seconds") or UNMANAGED_CPU_SECONDS,
                                      }, indent=2))
                    return 0
            if args.config_action != "show":
                print(json.dumps({"action": args.config_action, "updated": True}, indent=2))
        else:
            raise WarpError(f"Unsupported command: {args.command_name}")
    return 0


if __name__ == "__main__":
    try:
        result = main()
        sys.exit(result if isinstance(result, int) else 0)
    except (WarpError, OSError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(f"warp-drive: {exc}", file=sys.stderr)
        sys.exit(2)
