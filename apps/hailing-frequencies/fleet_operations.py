"""Disk monitoring and on-demand resource inventory for Fleet Operations."""

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess

from hailing_frequencies import (
    DISCORD_REPLY_READINESS, _read_diagnostic_json, _require_native_codex_caller, atomic_json, identity,
    require, session_identity,
)

GB = 1_000_000_000
DEFAULT_THRESHOLD_GB = 10
CONFIG = "fleet-operations-disk.json"
STATUS = "fleet-operations-disk-status.json"
OWNER_FIELDS = ("harness", "session", "surface", "workspace", "started_at")
BINDING_ERRORS = (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError)


def coordinator(app, expected=None):
    config = app.config()
    target = next((row for row in config["targets"] if row["session"] == config["coordinator"]), None)
    require(target and target["harness"] in ("claude", "codex"),
            "An exact Claude or Codex Hailing coordinator enrollment is required")
    owner = {key: target[key] for key in OWNER_FIELDS}
    require(expected is None or owner == expected,
            "Fleet coordinator binding changed; configure monitoring from the current coordinator")
    app.cmux.binding(target, readiness_policy=DISCORD_REPLY_READINESS)
    return owner


def require_coordinator_caller(owner):
    hinted = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}[owner["harness"]]
    require(identity(os.environ.get(hinted, "")) == owner["session"] and
            identity(os.environ.get("CMUX_SURFACE_ID", "")) == owner["surface"],
            "Run from the exact enrolled coordinator")


def configure(app, path, threshold_gb):
    require(type(threshold_gb) is int and threshold_gb > 0, "Threshold must be a positive whole number of GB")
    watched = path.expanduser().resolve(strict=True)
    require(watched.is_dir(), "Choose an existing directory on the filesystem used by Fleet")
    with app.locked():
        owner = coordinator(app)
        require_coordinator_caller(owner)
        value = {"path": str(watched), "threshold_bytes": threshold_gb * GB, "owner": owner}
        previous = _read_diagnostic_json(app.directory / CONFIG)
        if previous != value:
            atomic_json(app.directory / CONFIG, value)
        return value


def read_state(app):
    config = _read_diagnostic_json(app.directory / CONFIG)
    state = _read_diagnostic_json(app.directory / STATUS)
    return config, state if state and state.get("config") == config else {}


def tick(app, send=False, only_sessions=None, sample=shutil.disk_usage):
    """Sample under the caller's Hailing monitor lock."""
    config, previous = read_state(app)
    if config is None:
        return
    now = app.clock()
    state = {**previous, "config": config, "checked_at": now}
    try:
        free = sample(config["path"]).free
    except OSError:
        state.update(free_bytes=None, sample_error="Watched filesystem could not be read")
        atomic_json(app.directory / STATUS, state)
        return

    state.update(free_bytes=free, sampled_at=now, sample_error=None)
    if free > config["threshold_bytes"]:
        state.update(episode=None, delivery="not_needed", message_id=None)
    elif previous.get("episode") is None:
        state.update(episode=now, delivery="pending", message_id=None)

    try:
        owner = coordinator(app, config["owner"])
        require(send and (only_sessions is None or owner["session"] in only_sessions),
                "The existing Hailing worker is not sending to this coordinator")
        sender = identity(os.environ.get("CMUX_SURFACE_ID", ""))
        require(sender != owner["surface"], "Run the sending worker from its separate CMUX terminal")
    except BINDING_ERRORS as error:
        state["delivery_error"] = str(error)
    else:
        state["delivery_error"] = None
        if state["delivery"] == "pending":
            state["delivery"] = "uncertain"
            atomic_json(app.directory / STATUS, state)
            message = (
                f"Fleet Operations low disk space. {free / GB:.2f} GB free on the filesystem for "
                f"{config['path']} (threshold {config['threshold_bytes'] / GB:g} GB). "
                "Inspect and clean confirmed-safe Docker resources, retired checkouts and rebuildable caches. "
                "Preserve active workloads, data, unpushed work and required proof. "
                "Send Tyler the exact item and risk for ambiguous cleanup, then verify recovered free space."
            )
            try:
                queued = app.cmux.command("agent", "message", owner["surface"], "--", message)
                require(identity(queued["recipient_surface_id"]) == owner["surface"] and
                        queued["state"] == "queued", "Exact CMUX inbox submission was not confirmed")
                state.update(delivery="queued", message_id=identity(queued["id"]))
            except BINDING_ERRORS:
                state["delivery_error"] = "CMUX result uncertain; inspect the inbox before retrying"
    atomic_json(app.directory / STATUS, state)


def doctor(app):
    config, state = read_state(app)
    if config is None:
        return {"tool": "Fleet Operations", "state": "not_configured", "healthy": False}
    interval = app.config()["interval"]
    sampled_at = state.get("sampled_at")
    fresh = sampled_at is not None and 0 <= app.clock() - sampled_at <= max(90, 3 * interval)
    try:
        coordinator(app, config["owner"])
        route_error = state.get("delivery_error")
    except BINDING_ERRORS as error:
        route_error = str(error)
    healthy = bool(fresh and not state.get("sample_error") and not route_error and
                   state.get("delivery") not in ("pending", "uncertain"))
    return {"tool": "Fleet Operations", "state": "ready" if healthy else "unhealthy",
            "healthy": healthy, "path": config["path"], "threshold_bytes": config["threshold_bytes"],
            "sample_fresh": fresh, "free_bytes": state.get("free_bytes"),
            "sample_error": state.get("sample_error"), "delivery_error": route_error,
            "delivery": state.get("delivery", "unknown"), "message_id": state.get("message_id")}


def resource_inventory(app, config_path):
    """Run one locally configured list adapter and report exact owner evidence."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    require(isinstance(config, dict) and set(config) == {"kind", "list_command"},
            "Inventory config requires kind and list_command")
    kind, command = config["kind"], config["list_command"]
    require(isinstance(kind, str) and kind.strip(), "Resource kind must be nonempty")
    require(isinstance(command, list) and command and
            all(isinstance(arg, str) and "\0" not in arg for arg in command) and
            Path(command[0]).is_absolute(), "List adapter must be an absolute executable and an argument array")
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False)
    require(result.returncode == 0, f"List adapter exited with code {result.returncode}")
    require(len(result.stdout) <= 1024 * 1024, "List adapter output exceeds 1 MiB")
    rows = json.loads(result.stdout)
    require(isinstance(rows, list), "List adapter must return a JSON array")
    resources = {}
    for row in rows:
        require(isinstance(row, dict) and set(row) <= {"id", "started_at", "owner", "worktree"},
                "Invalid resource row fields")
        key, started = row.get("id"), row.get("started_at")
        require(isinstance(key, str) and key.strip() and key not in resources,
                "Resource IDs must be nonempty and unique")
        require(type(started) in (int, float) and 0 <= started <= 253402300799 and math.isfinite(started),
                "Resource started_at must be a Unix timestamp")
        owner = row.get("owner")
        if owner is not None:
            require(isinstance(owner, dict) and set(owner) == {"harness", "session"} and
                    owner["harness"] in ("claude", "codex", "opencode") and isinstance(owner["session"], str),
                    "Owner must supply an exact harness and session")
            owner = (owner["harness"], session_identity(owner["session"], owner["harness"]))
        worktree = row.get("worktree")
        require(worktree is None or isinstance(worktree, str) and "\0" not in worktree and Path(worktree).is_absolute(),
                "Worktree must be an absolute path")
        resources[key] = (row, owner, worktree)

    observed = {}
    complete = False
    if any(owner is not None for _, owner, _ in resources.values()):
        try:
            snapshot = app.cmux.command("current", "--limit", "200")
            if snapshot["owner_availability"]["agent_sessions"] == "available":
                complete = snapshot.get("truncated") is False
                for item in snapshot["items"]:
                    if item.get("placement", {}).get("kind") != "local" or item.get("freshness", {}).get("state") != "current":
                        continue
                    for agent in item.get("agents", []):
                        harness = agent.get("kind")
                        if harness not in ("claude", "codex", "opencode") or not agent.get("session_id"):
                            continue
                        try:
                            session = session_identity(agent["session_id"], harness)
                        except (ValueError, TypeError, AttributeError):
                            continue
                        observed.setdefault((harness, session), set()).add(agent.get("state"))
        except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError, AttributeError):
            complete = False

    verdicts = []
    for row, owner, worktree in resources.values():
        states = observed.get(owner, set())
        missing = False
        if worktree is not None:
            try:
                Path(worktree).stat()
            except (FileNotFoundError, NotADirectoryError):
                missing = True
            except OSError:
                pass
        if states - {"ended", None}:
            verdict, reason = "protected", "owner_observed_present"
        elif complete and states == {"ended"}:
            verdict, reason = "orphan", "owner_observed_ended"
        elif owner is None and missing:
            verdict, reason = "orphan", "worktree_missing"
        else:
            verdict, reason = "unresolved", "insufficient_ownership_evidence"
        verdicts.append({**row, "verdict": verdict, "reason": reason})
    return {"kind": kind, "action": "report", "resources": verdicts}

def notification_coordinator(app, expected=None):
    owner = coordinator(app, expected)
    require_coordinator_caller(owner)
    record, sessions = app.cmux.native_process_snapshot(owner)
    require(record["startedAt"] == owner["started_at"], "Fleet coordinator session generation changed")
    if owner["harness"] == "codex":
        _require_native_codex_caller(record, sessions)
    else:
        from claude_inbox_wake import _require_native_caller

        _require_native_caller(record, sessions)
    return owner


def notify_resource(app, config_path, resource_id):
    """Queue one explicit orphan notice and preserve an uncertain send receipt."""
    owner = notification_coordinator(app)
    inventory = resource_inventory(app, config_path)
    resource = next((row for row in inventory["resources"] if row["id"] == resource_id), None)
    require(resource is not None, "Resource ID was not returned by the list adapter")
    require(resource["verdict"] == "orphan", "Resource does not have a confirmed orphan verdict")
    event = [inventory["kind"], resource["id"], float(resource["started_at"])]
    digest = hashlib.sha256(json.dumps(event, separators=(",", ":")).encode()).hexdigest()
    with app.locked():
        notification_coordinator(app, owner)
        receipts = app.directory / "fleet-resource-notifications"
        require(not receipts.is_symlink(), "Refusing symlink notification receipt directory")
        receipts.mkdir(mode=0o700, exist_ok=True)
        path = receipts / f"{digest}.json"
        require(not path.is_symlink(), "Refusing symlink notification receipt")
        if path.exists():
            receipt = json.loads(path.read_text(encoding="utf-8"))
            require(receipt["delivery"] in ("queued", "uncertain") and receipt["identity"] == event,
                    "Notification receipt is invalid")
            return {**receipt, "duplicate": True}

        receipt = {"identity": event, "resource": resource, "recipient": owner,
                   "at": app.clock(), "delivery": "uncertain", "message_id": None}
        receipt["next_action"] = "Inspect the exact coordinator inbox before deciding what to do next"
        payload = json.dumps({"kind": inventory["kind"], **resource}, ensure_ascii=True)
        require(len(payload) <= 1500, "Resource evidence is too large for an inbox notice")
        atomic_json(path, receipt)
        message = f"Fleet Operations orphan report. Review the resource evidence before taking action. {payload}"
        try:
            queued = app.cmux.command("agent", "message", owner["surface"], "--", message)
            require(isinstance(queued, dict) and
                    str(queued.get("recipient_surface_id", "")).upper() == owner["surface"] and
                    str(queued.get("recipient_workspace_id", "")).upper() == owner["workspace"] and
                    queued.get("state") in ("queued", "delivered", "read") and isinstance(queued.get("id"), str),
                    "Exact CMUX inbox submission was not confirmed")
            receipt.update(delivery="queued", message_id=identity(queued["id"]))
        except BINDING_ERRORS:
            return receipt
        del receipt["next_action"]
        atomic_json(path, receipt)
        return receipt
