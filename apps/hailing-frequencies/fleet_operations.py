"""Disk-space monitoring for one opted-in Fleet Operations instance."""

import os
from pathlib import Path
import shutil
import subprocess

from hailing_frequencies import (
    DISCORD_REPLY_READINESS, _read_diagnostic_json, atomic_json, identity, require,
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


def configure(app, path, threshold_gb):
    require(type(threshold_gb) is int and threshold_gb > 0, "Threshold must be a positive whole number of GB")
    watched = path.expanduser().resolve(strict=True)
    require(watched.is_dir(), "Choose an existing directory on the filesystem used by Fleet")
    with app.locked():
        owner = coordinator(app)
        hinted = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}[owner["harness"]]
        require(identity(os.environ.get(hinted, "")) == owner["session"] and
                identity(os.environ.get("CMUX_SURFACE_ID", "")) == owner["surface"],
                "Configure disk monitoring from the exact enrolled coordinator")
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
