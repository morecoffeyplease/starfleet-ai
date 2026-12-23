---
name: fleet-vercel-queue
description: Inspect Vercel build congestion, identify queued preview deployments that are superseded, belong to closed pull requests, or are configured to skip, and clear approved queued previews during Fleet closeout.
metadata:
  starfleet-owner: fleet-coordinator
---

# Fleet Vercel queue

Use when the Fleet Coordinator manages a GitHub-backed Vercel team with a constrained build queue.
Confirm the operator's team, repository, project list, protected refs, preview retention requirements and cleanup authority from the instance's private configuration.
Keep instance names, credentials and deployment receipts outside maintained skill files.
This skill does not grant deletion, billing, production, or settings authority.

## Inspect

Use the signed-in `vercel` and `gh` CLIs from outside product checkouts.
Run `vercel whoami` if authentication is uncertain, without printing tokens.
Resolve script paths relative to this skill directory.
Create or use a private JSON config with `scope` (team slug), `repository` (`owner/repo`), `projects` (explicit managed project names), `protected_refs` (production, staging and any probe or retained branches), and optional `skip_preview_projects` (projects whose exact preview policy has been verified).
Omit intentionally protected projects from the project list.

```sh
python3 scripts/queue_plan.py --config CONFIG.json --output NEW_PLAN.json
```

The script reads every page of QUEUED, BUILDING and INITIALIZING deployments from the configured projects and verifies PR identity with GitHub.
A partially read queue, unknown PR identity or fork must not supply removal candidates.
The plan partitions removable candidates into these disjoint groups, retaining the exact reason for each.

- B: queued preview with an exact merged or closed pull request.
- A: older queued preview with a newer deployment for the same project, target, branch and PR, while retaining the newest preview and the open PR's exact current head.
- C: queued preview in an explicitly configured project that already skips these previews.
  Check the actual branch/commit's ignore policy before authorizing a C removal; omit the project if uncertain.

Preserve production, main/staging/protected refs, BUILDING and INITIALIZING, unknown identities, current required previews and any environment retained for active validation.
A preview may provision a database or be evidence for a review; the latest API preview for an open PR must remain available when CI depends on it.
Projects with a confirmed no-build preview policy can participate in group C, subject to the operator's exact cleanup authority and retained-preview needs.

## Cleanup after a merge

When an owner reports a PR merged, confirm the PR's `MERGED` state and closeout with the owner; check that no preview, database or evidence remains needed.
Then generate the branch-specific plan as part of normal Fleet closeout:

```sh
python3 scripts/queue_plan.py --config CONFIG.json --merged-pr PR_NUMBER --output NEW_CLOSEOUT_PLAN.json
```

Only queued preview deployments for that exact merged PR appear; unrelated branches and active builds stay out of scope.
This is a lightweight closeout step, not a continuous service or new CI job.
If the operator granted standing authority for this exact post-merge scope, use it; otherwise get approval for the proposed exact IDs.
Record the result with the existing closeout receipt and skip mutation if there are no candidates.

## Apply approved removals

Present the counts, project/PR/branch and exact IDs; confirm that retained preview consumers are unaffected.
Approval applies to the reviewed snapshot's exact IDs, not new arrivals.
Use a new private log path for each invocation.

```sh
python3 scripts/apply.py --config CONFIG.json --plan PLAN.json
python3 scripts/apply.py --config CONFIG.json --plan PLAN.json --apply --id DEPLOYMENT_ID --approval-ref APPROVAL --limit 1 --log NEW_RECEIPT.jsonl
```

The first command is read-only and rechecks the selected IDs against current state.
The second revalidates group/identity, then calls `vercel inspect` immediately before `vercel rm DEPLOYMENT_ID --scope SCOPE --safe --yes` for exactly one approved QUEUED preview.
The CLI removal deletes a deployment record and cannot be undone; `--safe` protects active aliases but is not an atomic queued-state guard.
Queue state can change between readback and removal; stop if current state, identity, approval, or receipt is uncertain.
Check the first removal's exact result and queue readback before proceeding with additional explicitly selected `--id` values and a matching `--limit` from the same approved plan.
Use `--all-approved` only on a fresh plan whose entire exact candidate list the operator authorized.
The limit applies to the original selected IDs before fresh checks, so a stale selected ID can never be replaced by another candidate.
The script stops on changed eligibility, unsuccessful removal, unexpected production queue drift, or absent readback.
Never retry an uncertain removal blindly; inspect the exact ID and report it.
Report the queue size, eligible removals, successful receipts, remaining wait and any protected or unverified cases.

## Recurrence and scope

Use normal merge-closeout reports and existing Fleet sweeps to identify post-merge cleanup, not an always-on process.
Record scope and authorization with the operator's existing Fleet grant.
Investigate avoidable deployments, build concurrency and per-deployment acceleration separately; do not change team/project settings or spend from this workflow.
