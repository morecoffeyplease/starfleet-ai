---
name: fleet-status
description: Collect and publish daytime hourly fleet reports and a night-end recap as the authorized Fleet Coordinator. Use the configured project board or the owning chat and link verified issues and pull requests.
metadata:
  starfleet-owner: fleet-coordinator
---

# Fleet status updates

Use this skill only when the operator or approved standing context identifies the session as the Fleet Coordinator.
An orchestrator reporting on its own lane should use its normal reporting workflow.

Use [Fleet roadmap](../fleet-roadmap/SKILL.md) when reconciling or changing the GitHub roadmap.

## Use the fleet's reporting settings

Read the operator-approved settings from the coordinator's standing context or current instruction:
- Fleet name, lane roster, exact owner bindings, local time zone, and any cross-fleet work to report.
- First and last daytime reporting hours and the night-end recap time.
- Authoritative GitHub project, Backlog configuration path, and the attributes used by its views.
- Project board and its status update destination, owning chat fallback, and human decision channel.

Use the existing cadence when those settings are already agreed.
If a setting is missing, resolve it from the standing plan or ask the operator once.
Use `backlog list --json` as the status source when the instance uses the Backlog project.
Use the owning chat when no board is configured.

## Arm unattended reports

When the operator requests an unattended cadence, inspect and reuse existing timers for the exact coordinator session before scheduling anything.
If the next authorized slot has no covered wake, schedule it through the configured scheduler or use Temporal Beacon if installed.
Follow its maintained guide and use an absolute due time resolved in the fleet's time zone, including the applicable UTC offset.
Use a stable request ID for the dated slot and include its destination and evidence location in the continuation.
If owner collection needs lead time, schedule one prep wake as well.
Check the resolved due time and intended delivery coverage before claiming the report is armed.

At the last daytime report, arm the next night-end recap instead of an overnight hourly timer.
At the recap, resume the configured daytime slots.
Keep continuation receipt separate from report publication.
When a wake is held or unsupported, explain the actual gap and keep the cadence on record.
An ad hoc report needs no timers.

## Collect and publish

1. Start every scheduled and ad hoc report, including the night-end recap, by running `backlog list --json` for the full configured project board.
   Include every board issue and inspect its status, milestone, priority, hold, blockers, lane, and links.
   Use verified lane evidence to report work that is not represented on the board.
   If the board read is incomplete or unavailable, report the gap and use verified lane evidence for the update.
2. Run daytime reports at the top of each configured hour in the fleet's local time zone.
   At night end, give one recap per lane covering the interval since the last daytime report.
   When the recap coincides with the first daytime slot, publish one combined update.
3. Ask each orchestrator what changed, the current issue or PR, the next action, and what is blocking progress.
   Resolve blockers within the coordinator's authority as soon as practical.
   If the coordinator cannot resolve a blocker, ask the orchestrator to flag it to the operator through the configured decision channel.
   Use an owner reply or verified tracker evidence, and mark any stale or missing lane update clearly.
   Describe outcomes and concrete holds, and distinguish a missing reply from a confirmed blocker.
4. Compare `backlog list --json` with current authoritative evidence, including verified tracker records and lane reports.
   Correct verified discrepancies on existing items within your authority and keep the operator's priorities and holds in force.
   For waiting items and pending decisions, show the verified condition beside the accountable lane or owner in Notes.
   Mark an item unassigned when it has no owner, and mark uncertain ownership or conditions as needing confirmation.
   Use the roadmap skill for native issue dependencies and link directly to shareable blocker evidence where available.
   Keep issue-level pickup and implementation holds in Hold and Notes, and keep worktree, lane, all-work, merge-only, and production-only holds in Fleet's records.
   Summarize holds, decisions, proof windows, or external conditions in short text, with private links kept in their approved channels.
   Clear a condition once evidence confirms it has passed, then reassess readiness under existing holds.
   Reconcile every In Progress card during hourly prep and at the night-end recap, including cards absent from owner reports and newly changed on the board.
   Use any existing authorized overnight checkpoint for the same reconciliation.
   Check its owner, current evidence, next action and any active wait against the roadmap skill.
   At the next prep, investigate missing ownership or overdue waits.
   Two missed owner updates or one local working day without confirmed movement also trigger a check.
   A live job, a current merge-queue entry, or a documented decision wait may account for the interval.
   A missing reply alone is insufficient to move or close a card.
   After checking the owner and current evidence, correct verified drift within your authority.
   Keep unresolved cases visible in the next report with an accountable person and next check.
   Report unresolved discrepancies and any supported changes you could not apply.
5. Check Warp Drive sequencing before publishing each report, using the steps below.
6. Link each issue and PR on first mention where its URL can be verified.
   Add check-run or evidence links when useful and accessible to the report audience.
   Keep private evidence and decision-thread links in their approved channels.
7. Publish one update for the dated slot on the configured project board if it is available and authorized.
   For example, use GitHub Project Status updates when that destination is configured.
   If board posting is unavailable, give the same report in the owning chat.
   If submission might already have succeeded, check readback before retrying or switching channels.
   Keep timely decisions and pings in the fleet's designated decision channel.
8. Verify the posted update or record chat delivery in the existing reporting record.
   For an authorized unattended cadence, ensure the next wake is armed.

## Optimize Warp Drive sequencing

When the fleet uses Warp Drive, read `warp-drive guide --print` and check `warp-drive status` during report preparation and before acting on a priority change.
Use `warp-drive inspect REQUEST_ID` when the wait reason or request state needs confirmation.
Match queued requests to verified delivery dependencies from the board or owner updates, and distinguish those dependencies from scheduler admission constraints.

Unless the operator directs otherwise, give the highest available queue priority to eligible work that is blocking other queued work.
When several blockers are eligible, prioritize the one expected to advance shipping most across the fleet, considering which deliveries it unlocks, their remaining blockers, and the time each request needs.
Follow dependency chains to the first runnable prerequisite.
If Warp Drive already protects a request for admission, check what it is waiting for before attempting to change order.

Use only supported, authorized boost or order controls and record the dependency and reason.
Preserve active runs, holds, and existing scheduler admission and fairness rules.
When a change needs the Warp owner or only capacity can clear the wait, route the verified blocker to the owner with the exact request IDs and observed wait reason.
Record the action or remaining blocker in the report, and confirm admission or downstream progress at the next check.

## Report format

Include **Needs Your Attention** in every daytime report, night-end recap, and ad hoc report, whether published on the board or in chat.
List only open, actionable items appropriate for the report audience.
When there are none, use `Nothing needs your attention.` as the section's only line.

Use one plain-text label in each lane heading in every report, based on the lane's current work.

- **Active.** Work or reproduction is underway.
- **Verifying.** Tests, audit, or other proof work is underway.
- **In review.** Review is underway or the work is awaiting a reviewer.
- **Waiting.** A known dependency, approval, queue, or scheduled window is pending and no other work is underway.
- **Blocked.** The current scope needs an intervention before work can progress.
- **Available.** The lane has no active assignment.

When useful work continues, label that work and mention narrower holds in the lane's description.
When current evidence is missing, use the last verified label and mark it as stale or unconfirmed in the description.
Use **Unknown** only when no verified evidence supports a label.

```markdown
**[Date, local time and time zone] | [Fleet]**

[Changes since the preceding report, or the overnight window and outcomes.]

**Needs Your Attention**

Nothing needs your attention.

**Per Worktree Breakdown**

- **[Lane] · [Label] | [Linked issue or PR and topic].**
  [What changed, next action, and any blocker.]

**[Optional configured cross-fleet section]**

[Shared tooling or other work the operator asked to include.]

Next report at [local time and time zone].
```
