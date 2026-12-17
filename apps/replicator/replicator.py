#!/usr/bin/env python3
"""Inspect a handoff or restart a supervised harness session."""

import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time


STATUSES = ("ready", "blocked", "unknown", "skipped")
ACTIVE_CMUX_STATES = ("working", "idle")
MAX_COMMAND_OUTPUT = 2 * 1024 * 1024
MAX_INPUT_BYTES = 1024 * 1024
COMMAND_TIMEOUT_SECONDS = 5
TOOL_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")
RESOURCE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
COMMIT_ID = re.compile(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})\Z")
HANDOFF_ACTIONS = ("checkout_acceptance", "outgoing_retirement")
RESOURCE_COMMANDS = {
    "warp-drive": ("warp-drive", "inspect"),
    "temporal-beacon": ("temporal-beacon", "inspect"),
    "discord-watch": ("discord-watch", "managed"),
}
RESOURCE_STATES = ("active", "pending", "settled", "unknown")


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    source: str
    next_step: str

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError("Unsupported check status")

    def as_dict(self):
        return {
            "name": self.name,
            "status": self.status,
            "source": self.source,
            "next_step": self.next_step,
        }


def aggregate_statuses(statuses):
    statuses = set(statuses) - {"skipped"}
    if "blocked" in statuses:
        return "blocked"
    if "unknown" in statuses or not statuses:
        return "unknown"
    return "ready"


def aggregate(checks):
    return aggregate_statuses(check.status for check in checks)


def build_report(checks, caller=None):
    return {
        "schema_version": 1,
        "caller": caller,
        "operational_readiness": aggregate(checks),
        "custody_acceptance": "not_assessed",
        "predecessor_cleanup": "not_assessed",
        "native_delivery": "not_assessed",
        "pilot": "not_assessed",
        "checks": [check.as_dict() for check in checks],
    }


def read_input_bytes(path):
    with Path(path).expanduser().open("rb") as stream:
        return stream.read(MAX_INPUT_BYTES + 1)


def input_check(name, paths, option):
    if not paths:
        return Check(name, "unknown", "No explicit input was provided.", f"Pass a readable file with {option}.")

    statuses = []
    for path in paths:
        try:
            data = read_input_bytes(path)
        except FileNotFoundError:
            statuses.append("unknown")
        except OSError:
            statuses.append("blocked")
        else:
            statuses.append("ready" if data and len(data) <= MAX_INPUT_BYTES else "unknown")

    status = aggregate_statuses(statuses)
    if status == "ready":
        return Check(
            name,
            status,
            f"Bytes were read from explicit {option} input files.",
            "Keep this input current as the authorized handoff changes.",
        )
    if status == "blocked":
        return Check(
            name,
            status,
            f"A read of an explicit {option} input failed.",
            "Keep dependent work blocked and repeat the same read after access recovers. Do not change permissions from this result.",
        )
    return Check(
        name,
        status,
        f"An explicit {option} input is missing, empty, or exceeds the read limit.",
        f"Provide an existing, non-empty file with {option}. The report omits file paths and contents.",
    )


def run_bounded(argv, cwd=None, *, timeout=COMMAND_TIMEOUT_SECONDS):
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable", None
    if len(result.stdout.encode("utf-8", "replace")) > MAX_COMMAND_OUTPUT:
        return "unavailable", None
    if result.returncode != 0:
        return "failed", None
    return "ready", result.stdout


def identity_problem(source, next_step, status="unknown"):
    return None, None, Check("caller_identity", status, source, next_step)


def caller_identity(environment):
    candidates = [
        (harness, environment.get(variable))
        for harness, variable in (
            ("claude", "CLAUDE_CODE_SESSION_ID"),
            ("codex", "CODEX_THREAD_ID"),
        )
        if environment.get(variable)
    ]
    opencode_session = environment.get("OPENCODE_SESSION_ID")
    opencode_launch = environment.get("CMUX_AGENT_LAUNCH_KIND") == "opencode"
    if opencode_session or opencode_launch:
        if not opencode_session or not opencode_launch:
            return identity_problem(
                "The exact OpenCode caller identity is incomplete.",
                "Run preflight from the exact managed OpenCode session with its supported identity.",
            )
        candidates.append(("opencode", opencode_session))
    if len(candidates) != 1:
        return identity_problem(
            "The process does not expose one exact supported native session identity.",
            "Run preflight from the exact live Claude, Codex, or managed OpenCode session.",
        )

    harness, session_id = candidates[0]
    panel_id = environment.get("CMUX_SURFACE_ID")
    workspace_id = environment.get("CMUX_WORKSPACE_ID")
    if not panel_id or not workspace_id:
        return identity_problem(
            "The process does not expose its CMUX panel and workspace identities.",
            "Run preflight from the exact live CMUX panel and workspace.",
        )
    cmux = shutil.which("cmux")
    if cmux is None:
        return identity_problem(
            "The read-only CMUX current command is unavailable.",
            "Use the existing CMUX installation and repeat preflight from the exact live caller.",
        )

    status, output = run_bounded([cmux, "current", "--json", "--limit", "200"])
    if status != "ready":
        return identity_problem(
            "CMUX current did not provide a complete read-only observation.",
            "Repeat the same read-only observation after CMUX access recovers. Do not infer the refusal cause or use another session's identity.",
        )
    try:
        current = json.loads(output)
    except (TypeError, ValueError):
        return identity_problem(
            "CMUX current returned an unreadable identity snapshot.",
            "Repeat the read-only observation and resolve the exact caller identity before handoff.",
        )

    availability = current.get("owner_availability") if isinstance(current, dict) else None
    items = current.get("items") if isinstance(current, dict) else None
    if (
        not isinstance(current, dict)
        or current.get("truncated") is not False
        or not isinstance(availability, dict)
        or availability.get("agent_sessions") != "available"
        or not isinstance(items, list)
    ):
        return identity_problem(
            "CMUX current did not provide complete agent identity evidence.",
            "Resolve the exact live session and panel through supported CMUX evidence.",
        )

    matches = []
    for item in items:
        agents = item.get("agents") if isinstance(item, dict) else None
        projections = item.get("projections") if isinstance(item, dict) else None
        if (
            not isinstance(agents, list)
            or not isinstance(projections, list)
            or any(not isinstance(agent, dict) for agent in agents)
            or any(not isinstance(projection, dict) for projection in projections)
        ):
            return identity_problem(
                "CMUX current identity evidence is incomplete or ambiguous.",
                "Resolve the exact caller session and panel without using a label or sibling session.",
            )
        matches.extend(
            (item, agent, projections)
            for agent in agents
            if agent.get("kind") == harness and agent.get("session_id") == session_id
        )
    if len(matches) != 1:
        return identity_problem(
            "CMUX current identity evidence is missing or ambiguous.",
            "Resolve the exact caller session and panel without using a label or sibling session.",
        )

    item, agent, projections = matches[0]
    placement = item.get("placement")
    if not isinstance(placement, dict) or placement.get("kind") != "local":
        return identity_problem(
            "CMUX current did not confirm a supported local caller projection.",
            "Use the exact supported local caller session and its current panel.",
        )
    panels = [
        projection for projection in projections
        if isinstance(projection.get("panel_id"), str)
        and projection["panel_id"].upper() == panel_id.upper()
    ]
    if len(panels) != 1:
        return identity_problem(
            "CMUX current did not identify one projection for the caller's panel.",
            "Resolve the exact live panel through supported CMUX evidence.",
        )
    observed_workspace = panels[0].get("workspace_id")
    if not isinstance(observed_workspace, str) or observed_workspace.upper() != workspace_id.upper():
        return identity_problem(
            "The live caller panel does not match the current process workspace.",
            "Resolve the exact live panel and workspace before dependent handoff work.",
        )
    if agent.get("state") not in ACTIVE_CMUX_STATES:
        return identity_problem(
            "CMUX current reports that the exact caller is not working or idle.",
            "Resolve the session's native hold or inactive state before dependent handoff work.",
            "blocked",
        )
    native_cwd = item.get("cwd")
    if not isinstance(native_cwd, str) or not native_cwd:
        return identity_problem(
            "CMUX current did not provide the exact caller working directory.",
            "Resolve the caller's current worktree through supported CMUX evidence.",
        )

    caller = {
        "harness": harness,
        "session_id": session_id,
        "panel_id": panels[0]["panel_id"],
        "workspace_id": observed_workspace,
    }
    return native_cwd, caller, Check(
        "caller_identity",
        "ready",
        "The process identity matches one live CMUX session, panel, and workspace.",
        "Continue with the separate custody and acceptance steps in the handoff guide.",
    )


def git_value(git, cwd, *arguments):
    status, output = run_bounded([git, "-C", str(cwd), *arguments])
    if status != "ready" or output is None:
        return status, None
    lines = output.splitlines()
    return ("ready", lines[0]) if len(lines) == 1 and lines[0] else ("unavailable", None)


def resolve_path(value, base=None, strict=True):
    path = Path(value)
    if not path.is_absolute() and base is not None:
        path = base / path
    return path.resolve(strict=strict)


def git_directories(git, root):
    git_status, git_text = git_value(git, root, "rev-parse", "--absolute-git-dir")
    common_status, common_text = git_value(git, root, "rev-parse", "--git-common-dir")
    if git_status != "ready" or common_status != "ready":
        status = "blocked" if "failed" in (git_status, common_status) else "unknown"
        return status, None
    try:
        git_dir = resolve_path(git_text, root)
        common_dir = resolve_path(common_text, root)
    except (OSError, RuntimeError, ValueError):
        return "unknown", None
    if git_dir != common_dir and common_dir not in git_dir.parents:
        return "blocked", None
    return "ready", (git_dir, common_dir)


def worktree_check(native_cwd):
    def result(status, source, next_step):
        return Check("worktree_git_identity", status, source, next_step)

    try:
        caller_cwd = Path.cwd().resolve(strict=True)
    except (OSError, RuntimeError):
        return result("unknown", "The current process working directory is unavailable.", "Run preflight from the exact requested worktree.")
    if not native_cwd:
        return result("unknown", "The exact native caller working directory is unavailable.", "Resolve the exact caller through CMUX before assessing its Git worktree.")
    try:
        native_path = Path(native_cwd).resolve(strict=True)
    except FileNotFoundError:
        return result("unknown", "The CMUX caller working directory is missing.", "Resolve the caller's current worktree and repeat the read-only Git checks.")
    except PermissionError:
        return result("blocked", "The CMUX caller working directory could not be read.", "Repeat the same access check after access recovers. Do not change permissions or Git metadata.")
    except (OSError, RuntimeError):
        return result("unknown", "The CMUX caller working directory could not be resolved.", "Resolve the exact caller worktree and repeat the read-only Git checks.")

    git = shutil.which("git")
    if git is None:
        return result("unknown", "The read-only Git command is unavailable.", "Use the existing Git installation and repeat preflight from the target worktree.")
    roots = []
    for path in (caller_cwd, native_path):
        status, value = git_value(git, path, "rev-parse", "--show-toplevel")
        if status != "ready":
            if status == "failed":
                return result("blocked", "A required read-only Git root query failed. The cause is unknown.", "Repeat the same bounded checks after access recovers. Do not repair Git metadata from this result.")
            return result("unknown", "A complete read-only Git root observation is unavailable.", "Repeat preflight from the exact requested worktree.")
        try:
            roots.append(resolve_path(value))
        except (OSError, RuntimeError, ValueError):
            return result("unknown", "A Git root path could not be resolved.", "Resolve the exact worktree path and repeat the read-only Git checks.")
    if roots[0] != roots[1]:
        return result("blocked", "The current process and exact CMUX caller resolve to different Git roots.", "Run preflight from the authorized target worktree and retain predecessor custody until the roots match.")

    status, directories = git_directories(git, roots[0])
    if status != "ready":
        if status == "blocked":
            return result("blocked", "A required Git directory consistency check failed. The cause is unknown.", "Repeat the same bounded checks after access recovers. Do not repair Git metadata from this result.")
        return result("unknown", "Git root or common-directory evidence is incomplete.", "Resolve the exact worktree and common repository directory before handoff.")

    status, output = run_bounded([git, "-C", str(roots[0]), "worktree", "list", "--porcelain"])
    if status != "ready" or output is None:
        if status == "failed":
            return result("blocked", "The required read-only Git worktree query failed. The cause is unknown.", "Repeat the same bounded checks after access recovers. Do not repair Git metadata from this result.")
        return result("unknown", "The complete Git worktree list is unavailable.", "Resolve the target worktree identity through the read-only Git commands.")
    listed = []
    for line in output.splitlines():
        if line.startswith("worktree "):
            try:
                listed.append(resolve_path(line[len("worktree "):], strict=False))
            except (OSError, RuntimeError, ValueError):
                continue
    matches = [path for path in listed if path == roots[0]]
    if len(matches) != 1:
        status = "blocked" if not matches else "unknown"
        return result(status, "The Git worktree list did not identify one exact target worktree.", "Resolve the target worktree identity before handoff. Do not run Git repair commands from preflight.")
    return result(
        "ready",
        "Git root, worktree git directory, common directory, and worktree list agree for the exact caller.",
        "Repeat these read-only checks after access recovery or a worktree change.",
    )


def native_configuration_checks(identity_status):
    source = (
        "CMUX current confirms the exact session but provides no supported setting observation."
        if identity_status == "ready"
        else "The exact native caller could not be scoped to authoritative configuration evidence."
    )
    return [
        Check("native_model", "unknown", source, "Verify the actual provider and model through supported native controls before transferring custody."),
        Check("native_effort", "unknown", source, "Verify the actual reasoning effort through supported native controls before transferring custody."),
        Check("native_permissions", "unknown", source, "Verify the exact session's effective permissions through supported native controls before transferring custody."),
    ]


def skipped_tool_checks(tool_names):
    checks = []
    for name in sorted(set(tool_names)):
        if not TOOL_NAME.fullmatch(name):
            raise ValueError("Tool exclusions must use letters, numbers, dots, underscores, or hyphens")
        checks.append(Check(
            f"tool_exclusion:{name}",
            "skipped",
            "The caller explicitly excluded this tool from preflight.",
            "Keep this exclusion in the handoff record. Do not enroll or auto-register this tool.",
        ))
    return checks


def preflight_report(context_files=(), guidance_files=(), skipped_tools=(), environment=None):
    environment = os.environ if environment is None else environment
    native_cwd, caller, identity_check = caller_identity(environment)
    checks = [
        identity_check,
        worktree_check(native_cwd),
        input_check("context_access", context_files, "--context-file"),
        input_check("guidance_access", guidance_files, "--guidance-file"),
        *native_configuration_checks(identity_check.status),
        *skipped_tool_checks(skipped_tools),
    ]
    return build_report(checks, caller)


def evidence_reference(value):
    if isinstance(value, str) and value.strip() and len(value) <= 512 and value.isprintable():
        return value
    raise ValueError("Handoff evidence references must be nonempty printable text of at most 512 characters")


def handoff_resource(value):
    if not isinstance(value, dict):
        raise ValueError("Each handoff resource must be an object")
    tool, identifier, state = value.get("tool"), value.get("id"), value.get("state", "unknown")
    if (not isinstance(tool, str) or not TOOL_NAME.fullmatch(tool) or
            not isinstance(identifier, str) or not RESOURCE_ID.fullmatch(identifier) or
            state not in RESOURCE_STATES):
        raise ValueError("Each resource needs an exact tool and ID and a supported state")
    affects = value.get("affects")
    if (not isinstance(affects, list) or any(action not in HANDOFF_ACTIONS for action in affects) or
            len(set(affects)) != len(affects)):
        raise ValueError("Each resource needs an affects list of distinct supported handoff actions")
    evidence = value.get("evidence")
    if state != "unknown" or not affects or evidence is not None:
        evidence = evidence_reference(evidence)
    if state == "settled" and affects:
        raise ValueError("A settled resource cannot have remaining dependencies")
    command = RESOURCE_COMMANDS.get(tool)
    return {
        "tool": tool,
        "id": identifier,
        "state": state,
        "affects": affects,
        "evidence": evidence,
        "historical_unknown": state == "unknown" and not affects,
        "inspect_command": shlex.join((*command, identifier)) if command else None,
    }


def handoff_status(resources, action, otherwise):
    outstanding = [r for r in resources if action in r["affects"]]
    if any(r["state"] in ("active", "pending") for r in outstanding):
        return "blocked"
    if outstanding:
        return "unknown"
    return otherwise


def handoff_report(path):
    try:
        file = Path(path).expanduser()
        if not file.is_file():
            raise ValueError("Use an existing regular file for --handoff-file")
        data = read_input_bytes(file)
        if len(data) > MAX_INPUT_BYTES:
            raise ValueError("Handoff input exceeds the read limit")
        record = json.loads(data)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Could not read a valid handoff JSON file") from exc
    if not isinstance(record, dict):
        raise ValueError("Handoff input must be a JSON object")
    checkout, rows = record.get("checkout", {}), record.get("resources", [])
    complete = record.get("resources_complete", False)
    if not isinstance(checkout, dict) or not isinstance(rows, list) or type(complete) is not bool:
        raise ValueError("Handoff checkout, resources, or inventory completeness has the wrong type")
    worktree, head = checkout.get("worktree"), checkout.get("head")
    acceptance, evidence = checkout.get("acceptance", "unknown"), checkout.get("evidence")
    if worktree is not None and (not isinstance(worktree, str) or not worktree.isprintable() or
                                 not Path(worktree).is_absolute()):
        raise ValueError("Use an absolute checkout worktree path")
    if head is not None and (not isinstance(head, str) or not COMMIT_ID.fullmatch(head)):
        raise ValueError("Use the full checkout commit ID")
    if acceptance not in ("accepted", "pending", "unknown"):
        raise ValueError("Use accepted, pending, or unknown checkout acceptance")
    if acceptance == "accepted" and (worktree is None or head is None or evidence is None):
        raise ValueError("Accepted checkout evidence needs the exact worktree, full head, and receipt reference")
    if evidence is not None:
        evidence = evidence_reference(evidence)
    resources = [handoff_resource(row) for row in rows]
    if len({(row["tool"], row["id"]) for row in resources}) != len(resources):
        raise ValueError("Handoff resources must have distinct tool and ID pairs")
    recorded = "recorded_accepted" if acceptance == "accepted" else acceptance
    checkout_status = handoff_status(resources, "checkout_acceptance", recorded)
    retirement = handoff_status(resources, "outgoing_retirement",
                                "review" if complete and checkout_status == "recorded_accepted" else "unknown")
    return {
        "source": "explicit_owner_record",
        "resources_complete": complete,
        "checkout_acceptance": {"status": checkout_status, "recorded": acceptance,
                                "worktree": worktree, "head": head, "evidence": evidence},
        "outgoing_retirement": {"status": retirement,
                                "next_step": "Verify remaining obligations and the exact outgoing session's exit through the handoff guide."},
        "resources": resources,
    }


def snapshot_json(path):
    try:
        if not path.is_file():
            raise ValueError(f"Snapshot must be a regular file: {path.name}")
        data = read_input_bytes(path)
        if len(data) > MAX_INPUT_BYTES:
            raise ValueError(f"Snapshot exceeds the read limit: {path.name}")
        result = json.loads(data)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"Could not read snapshot: {path.name}") from exc
    if not isinstance(result, dict):
        raise ValueError(f"Snapshot must contain a JSON object: {path.name}")
    return result


def owner_key(row, session_field="session", harness_field="harness"):
    session, harness = row.get(session_field), row.get(harness_field)
    if not isinstance(session, str) or not RESOURCE_ID.fullmatch(session):
        return None
    if harness not in ("claude", "codex", "opencode"):
        return None
    return harness, session if harness == "opencode" else session.upper()


def binding_key(row):
    owner = owner_key(row)
    panel, workspace, generation = (row.get(field) for field in ("surface", "workspace", "started_at"))
    if (owner is None or any(not isinstance(v, str) or not RESOURCE_ID.fullmatch(v) for v in (panel, workspace))
            or type(generation) not in (int, float) or not math.isfinite(generation) or generation <= 0):
        return None
    return (*owner, panel.upper(), workspace.upper(), generation)


def retirement_preview(directory, evidence_path=None):
    hailing, cmux, discord, warp = [
        snapshot_json(directory / name) for name in ("hailing.json", "cmux.json", "discord.json", "warp.json")
    ]
    scan = hailing["last_scan"]
    age = time.time() - scan["completed_at"]
    threshold = hailing["health"]["stale_after"]
    if (not math.isfinite(age) or not math.isfinite(threshold) or not 0 <= age <= threshold):
        raise ValueError("Capture a fresh Hailing scan before previewing retirement")
    if cmux["truncated"] is not False or cmux["owner_availability"]["agent_sessions"] != "available":
        raise ValueError("Capture a complete CMUX agent snapshot before previewing retirement")

    missing = {row["session"].upper() for row in scan["target_errors"]
               if row.get("stage") == "initial_scan" and "not_found:" in row["error"]}
    incomplete = {key for row in scan["targets"] if row["inbox_status"] == "incomplete"
                  and (key := binding_key(row)) is not None and key[1].upper() in missing}
    evidence = {}
    if evidence_path:
        for row in snapshot_json(evidence_path)["retirements"]:
            key = binding_key(row["binding"])
            if key is None or key in evidence:
                raise ValueError("Retirement evidence requires distinct exact bindings and generations")
            evidence[key] = {
                "exit": evidence_reference(row["exit_evidence"]),
                "obligations": evidence_reference(row["obligations_evidence"]),
            }

    rows = []
    for target in hailing["config"]["targets"]:
        key = binding_key(target)
        if key not in incomplete:
            continue
        owner = key[:2]
        live = [(item, agent) for item in cmux["items"] for agent in item["agents"]
                if owner_key(agent, "session_id", "kind") == owner]
        replies = [{"thread": thread["thread"], "pending": thread["queue"].get("pending", 0)}
                   for thread in discord["threads"]
                   if owner_key(thread["owner"]) == owner and thread["queue"].get("pending", 0) > 0]
        jobs = [job["id"] for job in warp["reservations"]
                if owner_key(job, "owner_session", "owner_harness") == owner
                and job["state"] in ("waiting", "reserved")]
        gaps = [request for gap in warp["completion_route_gaps"] if owner_key(gap["owner"]) == owner
                for request in gap["request_ids"]]
        conflicts = []
        for gap in warp["completion_route_gaps"]:
            gap_owner = owner_key(gap["owner"])
            if (gap_owner is not None and gap_owner[0] != owner[0] and gap_owner[1] == owner[1]
                    and gap["owner"].get("surface", "").upper() == key[2]):
                conflicts.extend(gap["request_ids"])
        reasons = []
        if replies:
            reasons.append("Discord replies are pending")
        if jobs:
            reasons.append("Warp has a waiting or reserved request")
        if gaps:
            reasons.append("Warp has terminal completions without an exact route")
        if conflicts:
            reasons.append("Warp has terminal completions for the same session and surface under another harness")

        disposition = "hold"
        current_panel = None
        if live:
            reasons.append("CMUX still projects the exact session")
            if len(live) == 1:
                item, agent = live[0]
                projections = item["projections"]
                if (item["placement"]["kind"] == "local"
                        and item.get("freshness", {}).get("state") == "current"
                        and agent["state"] in ACTIVE_CMUX_STATES and len(projections) == 1
                        and projections[0].get("panel_id") and projections[0].get("workspace_id")):
                    disposition = "recover"
                    current_panel = {field: projections[0][field] for field in ("panel_id", "workspace_id")}
        elif not reasons and key in evidence:
            disposition = "review_retirement"
            reasons.append("Explicit exit and obligation evidence provided for this binding")
        elif key not in evidence:
            reasons.append("Exact exit and disposition of timers, inbox and other obligations are unverified")

        rows.append({"binding": dict(zip(("harness", "session", "surface", "workspace", "started_at"), key)),
                     "label": target.get("label"), "disposition": disposition, "reasons": reasons,
                     "current_panel": current_panel,
                     "discord_pending": replies, "warp_requests": jobs, "warp_route_gaps": gaps,
                     "warp_identity_conflicts": conflicts,
                     "retirement_evidence": evidence.get(key)})
    return {"schema_version": 1, "hailing_scan_completed_at": scan["completed_at"], "registrations": rows}


def build_parser():
    parser = argparse.ArgumentParser(
        prog="replicator",
        description="Print the handoff guide or a read-only operational readiness report.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    guide = commands.add_parser("guide", help="print the maintained handoff guide")
    guide.add_argument("--print", dest="print_guide", action="store_true", required=True)
    preflight = commands.add_parser("preflight", help="inspect the current caller and worktree without writes")
    preflight.add_argument("--context-file", action="append", default=[], metavar="PATH")
    preflight.add_argument("--guidance-file", action="append", default=[], metavar="PATH")
    preflight.add_argument("--skip-tool", action="append", default=[], metavar="NAME")
    preflight.add_argument("--json", action="store_true", help="print the report as JSON")
    preflight.add_argument("--handoff-file", metavar="PATH", help="include advisory owner-supplied handoff evidence")
    retirement = commands.add_parser("retirement-preview", help="review missing Hailing bindings from private snapshots")
    retirement.add_argument("--snapshot-dir", type=Path, required=True)
    retirement.add_argument("--retirement-evidence", type=Path, help="optional exact exit and obligation evidence")
    retirement.add_argument("--json", action="store_true", help="print exact bindings and evidence as JSON")
    handoff = commands.add_parser("handoff", help="review and record an exact session handoff")
    handoff_actions = handoff.add_subparsers(dest="handoff_action", required=True)
    for action in ("preview", "release", "accept", "apply", "refresh", "retain", "abandon", "status"):
        step = handoff_actions.add_parser(action)
        if action == "status":
            lookup = step.add_mutually_exclusive_group(required=True)
            lookup.add_argument("--scope", type=Path)
            lookup.add_argument("--operation-id")
        else:
            step.add_argument("--scope", type=Path, required=True)
        if action not in ("preview", "status"):
            step.add_argument("--plan-sha256", required=True)
        if action in ("refresh", "retain", "abandon"):
            step.add_argument("--recovery-reference", required=True)
        if action == "refresh":
            step.add_argument("--previous-plan-sha256", required=True)
        if action == "retain":
            step.add_argument("--resource", required=True)
    restart = commands.add_parser("restart", help="restart an existing local Claude or Codex session in a new CMUX tab")
    restart.add_argument("--session", required=True, metavar="UUID")
    restart.add_argument("--cwd", type=Path, metavar="PATH", help="restart in a different local working directory")
    restart.add_argument("--state-dir", type=Path, metavar="PATH")
    return parser


def print_human_report(report):
    print(f"Operational readiness: {report['operational_readiness']}")
    print(f"Custody acceptance: {report['custody_acceptance'].replace('_', ' ')}")
    print(f"Predecessor cleanup: {report['predecessor_cleanup'].replace('_', ' ')}")
    print(f"Native delivery: {report['native_delivery'].replace('_', ' ')}")
    print(f"Pilot: {report['pilot'].replace('_', ' ')}")
    for check in report["checks"]:
        print()
        print(f"{check['name']}: {check['status']}")
        print(f"  Source: {check['source']}")
        print(f"  Next step: {check['next_step']}")
    if "handoff" in report:
        handoff = report["handoff"]
        checkout = handoff["checkout_acceptance"]
        retirement = handoff["outgoing_retirement"]
        print()
        print("Handoff record supplied by the owner")
        print(f"  Checkout acceptance: {checkout['status'].replace('_', ' ')}")
        if checkout["worktree"] is not None and checkout["head"] is not None:
            print(f"  Checkout: {checkout['worktree']} at {checkout['head']}")
        if checkout["evidence"]:
            print(f"  Evidence: {checkout['evidence']}")
        print(f"  Outgoing retirement: {retirement['status']}")
        print(f"  Next step: {retirement['next_step']}")
        for resource in handoff["resources"]:
            affects = ", ".join(action.replace("_", " ") for action in resource["affects"])
            state = "historical (outcome unknown)" if resource["historical_unknown"] else resource["state"]
            print(f"  - {resource['tool']} {resource['id']}: {state}")
            print(f"    Remaining dependencies: {affects or 'none recorded'}")
            if resource["evidence"]:
                print(f"    Evidence: {resource['evidence']}")
            if resource["inspect_command"]:
                print(f"    Inspect: {resource['inspect_command']}")


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "guide" and args.print_guide:
        sys.stdout.buffer.write(Path(__file__).with_name("guide.md").read_bytes())
        return 0
    if args.command == "handoff":
        import handoff

        try:
            report = handoff.execute(sys.modules[__name__], args)
        except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
            parser.exit(1, f"Replicator: {exc}\n")
        print(json.dumps(report, indent=2))
        return 0
    if args.command == "restart":
        import restart

        try:
            session = restart.session_uuid(args.session)
            state_dir = args.state_dir or restart.DEFAULT_STATE
            return restart.request_restart(session, state_dir, args.cwd)
        except (ValueError, OSError, RuntimeError) as exc:
            parser.exit(1, f"Replicator: {exc}\n")
    if args.command == "retirement-preview":
        try:
            report = retirement_preview(args.snapshot_dir, args.retirement_evidence)
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
            parser.error(f"Invalid or incomplete retirement inputs ({exc})")
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for row in report["registrations"]:
                print(f"{row['binding']['session']} {row['disposition']}")
                for reason in row["reasons"]:
                    print(f"  {reason}")
            print(f"Missing registrations reviewed: {len(report['registrations'])}")
        return 0
    if args.command == "preflight":
        try:
            report = preflight_report(args.context_file, args.guidance_file, args.skip_tool)
            if args.handoff_file:
                report["handoff"] = handoff_report(args.handoff_file)
        except ValueError as exc:
            parser.error(str(exc))
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print_human_report(report)
        return 0 if report["operational_readiness"] == "ready" else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
