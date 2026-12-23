#!/usr/bin/env python3
"""Review a queue plan, or remove approved exact queued preview IDs after fresh checks."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from queue_plan import command_json, load_config, snapshot


def still_queued(row, config, cwd):
    result = command_json(["vercel", "inspect", row["id"], "--scope", config["scope"],
                           "--format", "json", "--non-interactive"], cwd)
    return (result.get("id") == row["id"] and result.get("name") == row["project"] and
            result.get("contextName") == config["scope"] and result.get("readyState") == "QUEUED" and
            result.get("target") == "preview" and not result.get("customEnvironment") and
            not result.get("customEnvironmentId"))



def deployment_api(row, config, token, *, cancel=False):
    version = "v12" if cancel else "v13"
    suffix = "/cancel" if cancel else ""
    query = urlencode({"slug": config["scope"]})
    request = Request(f"https://api.vercel.com/{version}/deployments/{row['id']}{suffix}?{query}",
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                      method="PATCH" if cancel else "GET")
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def cancel_queued(row, config, token):
    current = deployment_api(row, config, token)
    source = current.get("gitSource") or {}
    if not (current.get("id") == row["id"] and current.get("name") == row["project"] and
            current.get("readyState") == "QUEUED" and "target" in current and current["target"] is None and
            not current.get("customEnvironment") and not current.get("customEnvironmentId") and
            current.get("aliasAssigned") is False and not current.get("userAliases") and
            source.get("sha") == row["sha"] and source.get("ref") == row["ref"]):
        return False
    result = deployment_api(row, config, token, cancel=True)
    confirmed = deployment_api(row, config, token)
    return all(item.get("id") == row["id"] and item.get("readyState") == "CANCELED"
               for item in (result, confirmed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--cancel", action="store_true", help="Cancel queued builds using VERCEL_TOKEN; retain deployment records")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--id", action="append", help="Exact approved deployment ID; repeat as needed")
    selection.add_argument("--all-approved", action="store_true", help="The operator approved every candidate ID in the plan")
    parser.add_argument("--approval-ref", help="Operator approval or scoped standing post-merge grant")
    parser.add_argument("--limit", type=int, default=1, help="Maximum approved IDs to remove")
    parser.add_argument("--log", help="New private JSONL receipt file for an apply invocation")
    args = parser.parse_args()
    token = os.environ.get("VERCEL_TOKEN") if args.cancel else None
    if args.apply and args.cancel and not token:
        parser.error("Cancellation requires VERCEL_TOKEN in the environment")
    config = load_config(args.config)
    plan = json.loads(Path(args.plan).read_text())
    if config != plan["config"]:
        parser.error("Config changed; create a new plan")
    if args.limit < 1:
        parser.error("Limit must be positive")
    if args.apply and (not args.approval_ref or not args.log):
        parser.error("Apply requires an approval reference and a new private log")
    approved = {row["id"]: row for row in plan["candidates"]}
    if args.apply and not (args.id or args.all_approved):
        parser.error("Apply requires exact --id selection or explicit --all-approved")
    if args.id and (len(set(args.id)) != len(args.id) or not set(args.id) <= approved.keys()):
        parser.error("Every selected ID must be unique and in the reviewed plan")
    selected_ids = args.id if args.id else list(approved)
    selected = [approved[deployment_id] for deployment_id in selected_ids[:args.limit]]
    with tempfile.TemporaryDirectory(prefix="fleet-vercel-apply-") as cwd:
        fresh = snapshot(config, cwd, plan["merged_pr"])
        eligible = [row for row in selected if row in fresh["candidates"]]
        if not args.apply:
            print(json.dumps({"plan_candidates": len(approved), "selected": len(selected), "still_eligible": len(eligible),
                              "ids": [row["id"] for row in eligible], "dry_run": True}))
            return
        if eligible != selected:
            print("Stopped: the approved selection changed; no substitute IDs were selected")
            return 1
        removed = 0
        with Path(args.log).open("x", buffering=1) as receipt:
            for row in selected:
                # Fresh complete classification and then exact status immediately before deletion.
                latest = snapshot(config, cwd, plan["merged_pr"])
                if row not in latest["candidates"] or not still_queued(row, config, cwd):
                    print(f"Stopped: eligibility changed for {row['id']}")
                    return 1
                receipt.write(json.dumps({"at": time.time(), "approval": args.approval_ref, "row": row,
                                          "operation": "cancel" if args.cancel else "remove", "step": "intent"}) + "\n")
                if args.cancel:
                    try:
                        reported_success = cancel_queued(row, config, token)
                    except (OSError, ValueError):
                        reported_success = False
                    returncode = 0 if reported_success else 1
                else:
                    outcome = subprocess.run(["vercel", "rm", row["id"], "--scope", config["scope"], "--safe", "--yes"],
                                             cwd=cwd, capture_output=True, text=True)
                    reported_success = "removed 1 deployment" in (outcome.stdout + outcome.stderr).lower()
                    returncode = outcome.returncode
                try:
                    readback = snapshot(config, cwd, plan["merged_pr"])
                except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
                    receipt.write(json.dumps({"at": time.time(), "id": row["id"], "step": "result", "operation": "cancel" if args.cancel else "remove",
                                              "returncode": returncode, ("reported_canceled" if args.cancel else "reported_removed"): reported_success,
                                              "readback_uncertain": True}) + "\n")
                    print(f"Stopped: queue readback unavailable for {row['id']}")
                    return 1
                absent = all(item["id"] != row["id"] for item in readback["rows"])
                before_production = {item["id"] for item in latest["rows"] if item["target"] == "production"}
                after_production = {item["id"] for item in readback["rows"] if item["target"] == "production"}
                receipt.write(json.dumps({"at": time.time(), "id": row["id"], "step": "result", "operation": "cancel" if args.cancel else "remove",
                                          "returncode": returncode, ("reported_canceled" if args.cancel else "reported_removed"): reported_success, "absent_from_queue": absent,
                                          "production_queue_changed": before_production != after_production}) + "\n")
                if returncode != 0 or not reported_success or not absent or before_production != after_production:
                    print(f"Stopped: mutation or queue readback uncertain for {row['id']}")
                    return 1
                removed += 1
        print(json.dumps({"canceled" if args.cancel else "removed": removed, "still_eligible_at_start": len(eligible), "log": args.log}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
