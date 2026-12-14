"""Read weekly provider quotas and persist exact-owner alerts."""

from decimal import Decimal
import json
import math
import os
import select
import stat
import subprocess
import time
import uuid


CACHE_LIMIT = 64 * 1024
MAX_AGE = 180
CODEX_TIMEOUT = 5
CODEX_POLL_INTERVAL = 60
PROVIDER_TABLES = {"claude": "quota_watches", "codex": "codex_quota_watches"}
# Previous workers select active=1 and must not arm a worktree-default watch.
WORKTREE_WATCH = 2
WORKTREE_CONTINUATION = "Recheck Claude weekly quota and prepare the manual Replicator handoff at a safe boundary."
WATCH_COLUMNS = (
    "owner_key", "session", "canonical_worktree", "continuation", "threshold",
    "active", "observed_at", "resets_at", "remaining_percent", "last_alert_reset", "timer_id",
)


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def read_cache(path, now):
    def unavailable(reason):
        return {"available": False, "reason": reason}

    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return unavailable("Claude quota cache is not an owner-held regular file")
            if info.st_mode & 0o022:
                return unavailable("Claude quota cache is writable by other users")
            if info.st_size >= CACHE_LIMIT:
                return unavailable("Claude quota cache exceeds its size limit")
            raw = stream.read(CACHE_LIMIT)
    except OSError:
        return unavailable("Claude quota cache is missing or unreadable")
    if len(raw) >= CACHE_LIMIT:
        return unavailable("Claude quota cache exceeds its size limit")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        return unavailable("Claude quota cache is not valid JSON")
    if not isinstance(payload, dict):
        return unavailable("Claude quota cache must contain an object")
    observed_at = payload.get("ts")
    if not finite_number(observed_at) or not 0 <= now - observed_at <= MAX_AGE:
        return unavailable("Claude quota cache observation is stale or invalid")
    limits = payload.get("rate_limits")
    weekly = limits.get("seven_day") if isinstance(limits, dict) else None
    if not isinstance(weekly, dict):
        return unavailable("Claude weekly quota fields are unavailable")
    used, resets_at = weekly.get("used_percentage"), weekly.get("resets_at")
    if not finite_number(used) or not 0 <= used <= 100:
        return unavailable("Claude weekly usage percentage is invalid")
    if not finite_number(resets_at) or resets_at <= now:
        return unavailable("Claude weekly reset is expired or invalid")
    return {"available": True, "observed_at": float(observed_at), "resets_at": float(resets_at),
            "remaining_percent": float(100 - Decimal(str(used)))}


def codex_sample(result, now):
    if not isinstance(result, dict):
        return {"available": False, "reason": "Codex rate limits are unavailable"}
    by_id = result.get("rateLimitsByLimitId")
    bucket = by_id.get("codex") if isinstance(by_id, dict) else None
    if bucket is None:
        bucket = result.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId") not in (None, "codex"):
        return {"available": False, "reason": "Codex main allowance is unavailable"}
    windows = [window for key in ("primary", "secondary")
               if isinstance(window := bucket.get(key), dict)
               and window.get("windowDurationMins") == 10080]
    if len(windows) != 1:
        return {"available": False, "reason": "Codex weekly window is missing or ambiguous"}
    used, resets_at = windows[0].get("usedPercent"), windows[0].get("resetsAt")
    if not finite_number(used) or not 0 <= used <= 100 or not finite_number(resets_at) or resets_at <= now:
        return {"available": False, "reason": "Codex weekly usage or reset is invalid"}
    return {"available": True, "observed_at": now, "resets_at": float(resets_at),
            "remaining_percent": float(100 - Decimal(str(used)))}


def _codex_limits(process):
    deadline = time.monotonic() + CODEX_TIMEOUT
    buffer = b""
    total = 0

    def send(message):
        process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        process.stdin.flush()

    def response(request_id):
        nonlocal buffer, total
        while True:
            if b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                message = json.loads(line)
                if isinstance(message, dict) and message.get("id") == request_id:
                    return message.get("result")
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                raise TimeoutError
            chunk = os.read(process.stdout.fileno(), 8192)
            total += len(chunk)
            if not chunk or total >= CACHE_LIMIT:
                raise ValueError("Incomplete or oversized app-server response")
            buffer += chunk

    send({"method": "initialize", "id": 1,
          "params": {"clientInfo": {"name": "starfleet-quota", "version": "1.0.0"}}})
    if not isinstance(response(1), dict):
        return None
    send({"method": "initialized"})
    send({"method": "account/rateLimits/read", "id": 2})
    return response(2)


def read_codex(clock=time.time):
    try:
        # This starts a short-lived RPC client, never an interactive Codex session.
        env = dict(os.environ, CMUX_CODEX_HOOKS_DISABLED="1")
        with subprocess.Popen(["codex", "app-server", "--listen", "stdio://"], env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            try:
                result = _codex_limits(process)
            finally:
                # Exit even if a CLI or local integration refuses the protocol.
                if process.poll() is None:
                    process.kill()
        return codex_sample(result, clock())
    except (OSError, ValueError, UnicodeError, RecursionError, subprocess.SubprocessError):
        return {"available": False, "reason": "Codex app-server rate limit read failed"}


def read_provider(provider, cache_path, clock):
    if provider == "claude":
        return read_cache(cache_path, clock())
    return read_codex(clock)


def worktree_delivery_hold(cache_path, now, spec):
    sample = read_cache(cache_path, now)
    if not sample["available"]:
        return "held", "Worktree quota threshold no longer verified"
    if sample["resets_at"] != spec["quota_observation"]["resets_at"]:
        return "expired", "Weekly quota reset changed"
    if sample["remaining_percent"] > spec["worktree_quota_threshold"]:
        return "held", "Worktree quota has risen above its threshold"
    return None


def initialize(db):
    # Keep the existing Claude schema readable by a previous installed worker.
    for table in PROVIDER_TABLES.values():
        db.execute(f"""
            CREATE TABLE IF NOT EXISTS {table} (
                owner_key TEXT PRIMARY KEY, session TEXT NOT NULL, canonical_worktree TEXT,
                continuation TEXT NOT NULL, threshold REAL, active INTEGER NOT NULL,
                observed_at REAL, resets_at REAL, remaining_percent REAL,
                last_alert_reset REAL, timer_id TEXT REFERENCES timers(id)
            )
        """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS claude_worktree_quota (
            canonical_worktree TEXT PRIMARY KEY,
            owner_key TEXT NOT NULL UNIQUE,
            threshold REAL NOT NULL
        )
    """)


def watch_dict(row):
    if row is None:
        return None
    watch = dict(zip(WATCH_COLUMNS, row))
    if watch["active"] == WORKTREE_WATCH:
        watch["worktree_default"] = True
    watch["active"] = bool(watch["active"])
    return watch


def get_watch(db, owner_key, provider="claude"):
    table = PROVIDER_TABLES[provider]
    return watch_dict(db.execute(f"SELECT * FROM {table} WHERE owner_key=?", (owner_key,)).fetchone())


def worktree_policy(db, worktree):
    row = db.execute("SELECT owner_key,threshold FROM claude_worktree_quota WHERE canonical_worktree=?",
                     (worktree,)).fetchone()
    if row is None:
        return None
    return {"canonical_worktree": worktree, "owner_key": row[0], "threshold": row[1],
            "provider": "claude", "window_minutes": 10080}


def activate_watch(db, table, owner_key, session, worktree, continuation, threshold, mode=1):
    db.execute(f"""
        INSERT INTO {table} (owner_key, session, canonical_worktree, continuation, threshold, active)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(owner_key) DO UPDATE SET continuation=excluded.continuation,
            threshold=excluded.threshold, active=excluded.active, observed_at=NULL,
            resets_at=NULL, remaining_percent=NULL
    """, (owner_key, session, worktree, continuation, threshold, mode))


def timer_active(db, timer_id):
    return timer_id is not None and db.execute(
        "SELECT 1 FROM timers WHERE id=? AND status='active'", (timer_id,),
    ).fetchone() is not None


def should_alert(watch, sample):
    threshold = watch["threshold"]
    if threshold is not None:
        last_reset = watch["last_alert_reset"]
        return (sample["remaining_percent"] <= threshold
                and (last_reset is None or sample["resets_at"] > last_reset))
    return watch["observed_at"] is not None and (
        sample["remaining_percent"], sample["resets_at"]
    ) != (watch["remaining_percent"], watch["resets_at"])


def confirmed_ended(beacon, target):
    try:
        activity = beacon.app.cmux.activity(target)
        return isinstance(activity, dict) and activity.get("state") == "ended"
    except (AttributeError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        return False


def enqueue(beacon, db, now, allowed, provider="claude", sample=None):
    table = PROVIDER_TABLES[provider]
    modes = (1, WORKTREE_WATCH) if provider == "claude" else (1, 1)
    watches = [watch_dict(row) for row in db.execute(f"SELECT * FROM {table} WHERE active IN (?,?)", modes)]
    if not watches:
        return
    if provider == "claude":
        sample = read_cache(beacon.quota_cache, now)
    if sample is None or not sample["available"] or sample["resets_at"] <= now:
        return
    targets = {target["session"]: target for target in beacon.app.config()["targets"]}
    for watch in watches:
        session = watch["session"]
        target = targets.get(session)
        if target is None or (allowed is not None and session not in allowed):
            continue
        worktree = watch["canonical_worktree"]
        if beacon.owner_key(target, worktree) != watch["owner_key"]:
            continue
        uses_worktree_policy = watch.get("worktree_default", False)
        if uses_worktree_policy:
            policy = worktree_policy(db, worktree)
            if (policy is None or policy["owner_key"] != watch["owner_key"]
                    or policy["threshold"] != watch["threshold"]):
                continue
        if timer_active(db, watch["timer_id"]):
            continue
        last_observed = watch["observed_at"]
        if last_observed is not None and sample["observed_at"] <= last_observed:
            continue
        timer_id = watch["timer_id"]
        alert_reset = watch["last_alert_reset"]
        if watch["threshold"] is not None:
            watch["last_alert_reset"] = db.execute(
                f"SELECT max(last_alert_reset) FROM {table} WHERE session=?", (session,)
            ).fetchone()[0]
        if should_alert(watch, sample):
            if confirmed_ended(beacon, target):
                continue
            timer_id = str(uuid.uuid4())
            schedule = "idle" if uses_worktree_policy else "at"
            spec = {"quota_observation": sample, "quota_provider": provider}
            if uses_worktree_policy:
                spec["value"] = 1
                spec["worktree_quota_threshold"] = watch["threshold"]
            db.execute("""
                INSERT INTO timers (
                    id, owner_key, harness, session, surface, workspace, started_at,
                    canonical_worktree, continuation, schedule, due_at, status, created_at, updated_at,
                    schedule_spec
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """, (timer_id, watch["owner_key"], target["harness"], session, target["surface"],
                  target["workspace"], target["started_at"], worktree, watch["continuation"],
                  schedule, now, now, now, json.dumps(spec)))
            if watch["threshold"] is not None:
                alert_reset = sample["resets_at"]
        db.execute(f"""
            UPDATE {table} SET observed_at=?, resets_at=?, remaining_percent=?,
                last_alert_reset=?, timer_id=? WHERE owner_key=?
        """, (sample["observed_at"], sample["resets_at"], sample["remaining_percent"],
              alert_reset, timer_id, watch["owner_key"]))
