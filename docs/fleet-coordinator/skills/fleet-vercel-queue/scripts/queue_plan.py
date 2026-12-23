#!/usr/bin/env python3
"""Inspect an explicitly configured Vercel queue and write a reviewable plan."""
import argparse
import collections
import json
from pathlib import Path
import subprocess
import tempfile
import time

STATES = "QUEUED,BUILDING,INITIALIZING"
PR_FIELDS = "number,state,headRefName,headRefOid,headRepository,isCrossRepository"


def command_json(args, cwd):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def load_config(path):
    config = json.loads(Path(path).read_text())
    for key in ("scope", "repository", "projects", "protected_refs"):
        if not config.get(key):
            raise ValueError(f"Missing explicit config: {key}")
    if not isinstance(config["projects"], list) or not isinstance(config["protected_refs"], list):
        raise ValueError("Projects and protected refs must be lists")
    if not set(config.get("skip_preview_projects", [])) <= set(config["projects"]):
        raise ValueError("Skip-preview projects must be in the explicit project list")
    return config


def read_queue(config, cwd):
    rows = []
    seen_ids = set()
    for project in config["projects"]:
        next_page = None
        cursors = set()
        while True:
            args = ["vercel", "ls", project, "--scope", config["scope"], "--status", STATES,
                    "--format", "json", "--non-interactive"]
            if next_page is not None:
                args += ["--next", str(next_page)]
            page = command_json(args, cwd)
            if page.get("contextName") != config["scope"]:
                raise ValueError("Unexpected Vercel scope")
            for raw in page["deployments"]:
                if raw.get("name") != project:
                    raise ValueError("Unexpected Vercel project")
                if raw["id"] in seen_ids:
                    raise ValueError("Queue changed during pagination; take a new snapshot")
                seen_ids.add(raw["id"])
                metadata = raw.get("meta") or {}
                target = raw.get("target")
                if raw.get("customEnvironment") or raw.get("customEnvironmentId"):
                    target = "custom"
                elif target is None and "target" in raw:
                    target = "preview"
                owner = metadata.get("githubCommitOrg")
                name = metadata.get("githubCommitRepo")
                rows.append({"project": project, "id": raw["id"], "state": raw["state"],
                             "target": target,
                             "created": raw["createdAt"], "ref": metadata.get("githubCommitRef"),
                             "sha": metadata.get("githubCommitSha"), "pr": metadata.get("githubPrId"),
                             "repository": f"{owner}/{name}" if owner and name else None})
            next_page = page["pagination"].get("next")
            if next_page is None:
                break
            if next_page in cursors or not page["deployments"]:
                raise ValueError("Incomplete Vercel pagination")
            cursors.add(next_page)
    return rows


def read_pr(config, number, cwd):
    return command_json(["gh", "pr", "view", str(number), "-R", config["repository"],
                         "--json", PR_FIELDS], cwd)


def known_preview(row, config):
    return (row["target"] == "preview" and row["ref"] and row["sha"] and
            str(row["pr"]).isdigit() and str(row["repository"]).lower() == config["repository"].lower() and
            row["ref"] not in set(config["protected_refs"]) | {"main", "staging", "master"})


def matches_pr(row, pr, config):
    return bool(pr and str(pr.get("number")) == str(row["pr"]) and
                row["ref"] == pr.get("headRefName") and not pr.get("isCrossRepository", True) and
                str((pr.get("headRepository") or {}).get("nameWithOwner")).lower() == config["repository"].lower())


def classify(rows, prs, config, merged_pr=None):
    groups = collections.defaultdict(list)
    for row in rows:
        if known_preview(row, config):
            groups[(row["project"], row["target"], row["ref"], str(row["pr"]))].append(row)
    chosen = []
    for group in groups.values():
        group.sort(key=lambda row: row["created"], reverse=True)
        for row in group:
            if row["state"] != "QUEUED" or not row["id"].startswith("dpl_"):
                continue
            pr = prs.get(str(row["pr"]))
            if not matches_pr(row, pr, config):
                continue
            if merged_pr is not None:
                if str(row["pr"]) == str(merged_pr) and pr["state"] == "MERGED":
                    chosen.append(dict(row, reason="B"))
                continue
            if pr["state"] in {"MERGED", "CLOSED"}:
                chosen.append(dict(row, reason="B"))
            elif pr["state"] == "OPEN":
                # Keep the exact current PR head and the newest row for active previews.
                if row["created"] < group[0]["created"] and row["sha"] != pr["headRefOid"]:
                    chosen.append(dict(row, reason="A"))
                elif row["project"] in config.get("skip_preview_projects", []):
                    chosen.append(dict(row, reason="C"))
    return sorted(chosen, key=lambda row: (row["created"], row["id"]))


def snapshot(config, cwd, merged_pr=None):
    rows = read_queue(config, cwd)
    numbers = {str(row["pr"]) for row in rows if known_preview(row, config)}
    if merged_pr is not None:
        numbers = {str(merged_pr)}
    prs = {number: read_pr(config, number, cwd) for number in sorted(numbers)}
    if merged_pr is not None and prs[str(merged_pr)]["state"] != "MERGED":
        raise ValueError(f"PR {merged_pr} is not merged")
    candidates = classify(rows, prs, config, merged_pr)
    return {"config": config, "created_at": time.time(), "merged_pr": merged_pr,
            "rows": rows, "prs": prs, "candidates": candidates,
            "counts": dict(collections.Counter(row["reason"] for row in candidates))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--merged-pr", type=int, help="Only queued previews of this verified merged PR")
    args = parser.parse_args()
    config = load_config(args.config)
    with tempfile.TemporaryDirectory(prefix="fleet-vercel-read-") as cwd:
        plan = snapshot(config, cwd, args.merged_pr)
    with Path(args.output).open("x") as stream:
        json.dump(plan, stream, indent=2)
        stream.write("\n")
    print(json.dumps({"rows": len(plan["rows"]), "states": dict(collections.Counter(row["state"] for row in plan["rows"])),
                      "candidates": len(plan["candidates"]), "counts": plan["counts"], "output": args.output}))


if __name__ == "__main__":
    main()
