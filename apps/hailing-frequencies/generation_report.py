"""Read-only consumer eligibility for an exact same-process generation change."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import subprocess

import claude_inbox_wake as inbox_wake
import hailing_frequencies as hf
from quota_alert import PROVIDER_TABLES
from temporal_beacon import TemporalBeacon


CONSUMERS = ("hailing", "temporal_beacon", "discord_watch", "claude_inbox_wake")
OWNER_FIELDS = ("harness", "session", "surface", "workspace", "started_at")
REPORT_ERRORS = (OSError, ValueError, RuntimeError, sqlite3.Error)


def result(status, reason, **counts):
    return {"status": status, "reason": reason, **counts}


def held(reason):
    return {consumer: result("held", reason) for consumer in CONSUMERS}


@contextmanager
def read_database(path):
    hf.require(not path.is_symlink() and path.is_file(), "state_database_unavailable")
    with path.open("rb") as stream:
        header = stream.read(20)
    hf.require(header.startswith(b"SQLite format 3\x00"), "state_database_invalid")
    # A read-only SQLite WAL connection can create a shared-memory sidecar.
    hf.require(header[18:20] == b"\x01\x01", "state_database_journal_unsupported")
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


def inspect(check, *args):
    try:
        return check(*args)
    except sqlite3.Error:
        return result("held", "state_schema_unavailable")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        reason = str(error)
        if isinstance(error, ValueError) and reason.isidentifier():
            return result("held", reason)
        return result("held", "consumer_evidence_unavailable")


def exact_owner(target):
    owner = {key: target[key] for key in OWNER_FIELDS}
    if target.get("delivery_transport", "cmux") != "cmux":
        owner["delivery_transport"] = target["delivery_transport"]
    return owner


def prior_worktree(db, target, record):
    cwd = record.get("cwd") or record.get("workingDirectory")
    hf.require(isinstance(cwd, str) and Path(cwd).is_absolute(), "current_worktree_unavailable")
    current = Path(cwd).resolve(strict=True)
    hf.require(current.is_dir(), "current_worktree_unavailable")
    values = tuple(target[key] for key in OWNER_FIELDS)
    rows = db.execute(
        "SELECT DISTINCT canonical_worktree,owner_key FROM timers WHERE "
        "harness=? AND session=? AND surface=? AND workspace=? AND started_at=? LIMIT 2", values
    ).fetchall()
    hf.require(len(rows) == 1 and rows[0]["canonical_worktree"], "prior_worktree_unproven")
    old = rows[0]["canonical_worktree"]
    hf.require(rows[0]["owner_key"] == TemporalBeacon.owner_key(target, old), "timer_owner_key_mismatch")
    hf.require(str(current) == old, "canonical_worktree_changed")
    return old


def hailing(app, target, next_target, db):
    hf.require(max(next_target["started_at"], target["cutoff"]) >= max(target["started_at"], target["cutoff"]),
               "hailing_eligibility_boundary_reversed")
    messages = app.cmux.messages(target)
    old_ids = [row["id"].upper() for row in app.source_messages(target, messages)]
    hf.require(len(old_ids) == len(set(old_ids)), "duplicate_source_message")
    new_ids = {row["id"].upper() for row in app.source_messages(next_target, messages)}
    if db.execute(
        "SELECT 1 FROM attention_intents WHERE session=? AND started_at=? "
        "AND outcome IN ('reserved','intent','sending','submitting','uncertain') "
        "UNION ALL SELECT 1 FROM attempts WHERE session=? AND outcome IN ('pending_hook','uncertain') "
        "UNION ALL SELECT 1 FROM batches WHERE session=? AND outcome IN ('pending_hook','uncertain') LIMIT 1",
        (target["session"], target["started_at"], target["session"], target["session"]),
    ).fetchone():
        return result("held", "hailing_delivery_attempt_unresolved",
                      prior_eligible=len(old_ids), requires_preserved_eligibility=len(set(old_ids) - new_ids))
    return result("eligible", "preserve_original_cutoff_source_eligibility_and_receipts",
                  prior_eligible=len(old_ids), requires_preserved_eligibility=len(set(old_ids) - new_ids))


def temporal(db, target, worktree):
    key = TemporalBeacon.owner_key(target, worktree)
    timers = db.execute(
        "SELECT id,owner_key,harness,surface,workspace,started_at,canonical_worktree FROM timers "
        "WHERE session=? AND status='active' LIMIT 101", (target["session"],)
    ).fetchall()
    hf.require(len(timers) <= 100, "timer_inventory_limit")
    for timer in timers:
        hf.require(timer["owner_key"] == key and timer["canonical_worktree"] == worktree
                   and all(timer[field] == target[field] for field in ("harness", "surface", "workspace", "started_at")),
                   "active_timer_owner_mismatch")
        if db.execute(
            "SELECT 1 FROM timer_occurrences WHERE timer_id=? AND status IN ('submitting','submitted','uncertain') "
            "UNION ALL SELECT 1 FROM custody_adoption_holds WHERE resource_kind='temporal_timer' AND resource_id=? "
            "LIMIT 1", (timer["id"], timer["id"]),
        ).fetchone():
            return result("held", "timer_occurrence_or_custody_unresolved", active_timers=len(timers))
    for table in PROVIDER_TABLES.values():
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            if db.execute(f"SELECT 1 FROM {table} WHERE session=? AND active!=0 LIMIT 1", (target["session"],)).fetchone():
                return result("held", "active_quota_watch_outside_scope")
    return (result("eligible", "exact_timer_worktree_and_history", active_timers=len(timers)) if timers
            else result("not_applicable", "no_active_timers"))


def discord(db_path, target):
    with read_database(db_path) as db:
        closed_with_obligations = db.execute(
            "SELECT 1 FROM threads AS t WHERE (is_open=0 OR remote_closed=1) "
            "AND upper(json_extract(owner_json,'$.session'))=? AND ("
            "EXISTS (SELECT 1 FROM messages WHERE thread_id=t.thread_id AND state<>'received') OR "
            "EXISTS (SELECT 1 FROM delivery_groups WHERE thread_id=t.thread_id AND status<>'received') OR "
            "EXISTS (SELECT 1 FROM custody_adoption_holds WHERE thread_id=t.thread_id)) LIMIT 1",
            (target["session"],),
        ).fetchone()
        hf.require(closed_with_obligations is None, "closed_discord_thread_has_unresolved_obligations")
        threads = db.execute(
            "SELECT thread_id,owner_json,owner_generation,catchup_before,catchup_max FROM threads "
            "WHERE is_open=1 AND remote_closed=0 AND upper(json_extract(owner_json,'$.session'))=? LIMIT 101",
            (target["session"],),
        ).fetchall()
        hf.require(len(threads) <= 100, "thread_inventory_limit")
        if not threads:
            return result("not_applicable", "no_active_threads")
        state = db.execute("SELECT recovery_epoch FROM gateway_state WHERE id=1").fetchone()
        hf.require(state is not None and type(state[0]) is int, "discord_gateway_epoch_unavailable")
        epoch = state[0]
        owner = exact_owner(target)
        for thread in threads:
            thread_id = thread["thread_id"]
            generation = thread["owner_generation"]
            hf.require(json.loads(thread["owner_json"]) == owner and type(generation) is int and generation >= 1,
                       "discord_thread_owner_mismatch")
            # Until this diagnostic can verify a transferred ownership chain, keep it held.
            hf.require(generation == 1, "discord_thread_has_ownership_history")
            hf.require(thread["catchup_before"] is None and thread["catchup_max"] is None,
                       "discord_catchup_unresolved")
            if epoch > 0:
                work = db.execute(
                    "SELECT state FROM gateway_recovery_work WHERE epoch=? AND thread_id=? AND owner_generation=?",
                    (epoch, thread_id, generation),
                ).fetchone()
                hf.require(work is not None and work[0] in ("complete", "superseded"),
                           "discord_gateway_recovery_unproven")
            if db.execute(
                "SELECT 1 FROM custody_adoption_holds WHERE thread_id=? "
                "UNION ALL SELECT 1 FROM messages WHERE thread_id=? AND state<>'received' "
                "AND (state NOT IN ('pending','held') OR owner_generation IS NOT ?) "
                "UNION ALL SELECT 1 FROM delivery_groups WHERE thread_id=? AND status<>'received' "
                "AND (status NOT IN ('eligible','held') OR owner_generation IS NOT ? OR json(owner_json)<>json(?) "
                "OR NOT EXISTS (SELECT 1 FROM delivery_group_members WHERE group_id=delivery_groups.id)) "
                "UNION ALL SELECT 1 FROM delivery_group_attempts AS attempt JOIN delivery_groups AS grp "
                "ON grp.id=attempt.group_id WHERE grp.thread_id=? AND grp.status<>'received' "
                "AND attempt.state IN ('intent','transport_started','uncertain','confirmed') LIMIT 1",
                (thread_id, thread_id, generation, thread_id, generation, thread["owner_json"], thread_id),
            ).fetchone():
                return result("held", "discord_group_or_recovery_unresolved", active_threads=len(threads))
        return result("eligible", "exact_thread_owner_and_frozen_history", active_threads=len(threads))


def claude_lease(app, target, next_target, db):
    if target["harness"] != "claude" or not target.get("claude_inbox_wake", {}).get("enabled"):
        return result("not_applicable", "claude_inbox_wake_not_enabled")
    inbox_wake._readiness(app, next_target)
    owner = inbox_wake._owner_values(target)
    lease = inbox_wake.status(app, target, now=app.clock())
    hf.require(lease["coverage"] == "covered", "exact_claude_lease_not_covered")
    matches = db.execute(
        "SELECT lease_token FROM claude_inbox_wake_leases WHERE session=? AND started_at=? AND "
        "pid=? AND pid_start_seconds=? AND pid_start_microseconds=? AND surface=? AND workspace=? "
        "AND status='covered' AND covered_until>? LIMIT 2", (*owner, app.clock()),
    ).fetchall()
    hf.require(len(matches) == 1, "claude_lease_missing_or_ambiguous")
    if db.execute(
        "SELECT 1 FROM claude_inbox_wake_events WHERE session=? AND status IN ('pending','claimed','signaled','uncertain') "
        "AND (started_at<>? OR pid<>? OR pid_start_seconds<>? OR pid_start_microseconds<>? OR surface<>? "
        "OR workspace<>? OR status<>'pending') LIMIT 1", owner,
    ).fetchone():
        return result("held", "claude_wake_event_unresolved")
    return result("eligible", "exact_covered_lease_preserve_token_and_expiry")


def collect(app, target, record, discord_state):
    next_target = {**target, "started_at": record["startedAt"]}
    try:
        with read_database(app.directory / "receipts.sqlite3") as db:
            worktree = prior_worktree(db, target, record)
            if db.execute(
                "SELECT 1 FROM custody_adoption_holds WHERE resource_kind='hailing_session' AND resource_id=? LIMIT 1",
                (target["session"],),
            ).fetchone():
                return held("hailing_custody_held")
            return {
                "hailing": inspect(hailing, app, target, next_target, db),
                "temporal_beacon": inspect(temporal, db, target, worktree),
                "discord_watch": inspect(discord, discord_state / "discord-watch.sqlite3", target),
                "claude_inbox_wake": inspect(claude_lease, app, target, next_target, db),
            }
    except REPORT_ERRORS as error:
        if isinstance(error, ValueError) and str(error).isidentifier():
            return held(str(error))
        return held("worktree_or_state_evidence_unavailable")
