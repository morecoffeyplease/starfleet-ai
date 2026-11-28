---
name: fleet-status
description: Collect and publish daytime hourly fleet reports and a night-end recap as the authorized Fleet Coordinator. Use the configured project board or the owning chat and link verified issues and pull requests.
metadata:
  starfleet-owner: fleet-coordinator
---

# Fleet status updates

Use this skill only when the operator or approved standing context identifies the session as the Fleet Coordinator.
An orchestrator reporting on its own lane should use its normal reporting workflow.

## Use the fleet's reporting settings

Read the operator-approved settings from the coordinator's standing context or current instruction:
- Fleet name, lane roster, exact owner bindings, local time zone, and any cross-fleet work to report.
- First and last daytime reporting hours and the night-end recap time.
- Project board and its status update destination, owning chat fallback, and human decision channel.

Use the existing cadence when those settings are already agreed.
If a setting is missing, resolve it from the standing plan or ask the operator once.
The board is optional.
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

1. Run daytime reports at the top of each configured hour in the fleet's local time zone.
   At night end, give one recap per lane covering the interval since the last daytime report.
   When the recap coincides with the first daytime slot, publish one combined update.
2. Ask each orchestrator what changed, the current issue or PR, the next action, and what is blocking progress.
   Resolve blockers within the coordinator's authority as soon as practical.
   If the coordinator cannot resolve a blocker, ask the orchestrator to flag it to the operator through the configured decision channel.
   Use an owner reply or verified tracker evidence, and mark any stale or missing lane update clearly.
   Describe outcomes and concrete holds, and distinguish a missing reply from a confirmed blocker.
3. Reconcile the configured roadmap with verified lane changes before each report.
   Update the existing items' status, owner, or dispatch state when the evidence and your authority support the change.
   Keep the operator's priorities and holds in force.
   If you cannot write to the roadmap, report any pending changes in the status update.
4. Link each issue and PR on first mention where its URL can be verified.
   Add check-run or evidence links when useful and accessible to the report audience.
   Keep private evidence and decision-thread links in their approved channels.
5. Publish one update for the dated slot on the configured project board if it is available and authorized.
   For example, use GitHub Project Status updates when that destination is configured.
   If board posting is unavailable, give the same report in the owning chat.
   If submission might already have succeeded, check readback before retrying or switching channels.
   Keep timely decisions and pings in the fleet's designated decision channel.
6. Verify the posted update or record chat delivery in the existing reporting record.
   For an authorized unattended cadence, ensure the next wake is armed.

## Report format

```markdown
**[Date, local time and time zone] | [Fleet]**

[Changes since the preceding report, or the overnight window and outcomes.]

**Needs your attention**

[Optional. Include only decisions or requests that are still open and appropriate for this audience.]

**Per Worktree Breakdown**

- **[Lane] [Status]** - [Linked issue or PR and topic].
  [What changed, next action, and any blocker.]

**[Optional configured cross-fleet section]**

[Shared tooling or other work the operator asked to include.]

Next report at [local time and time zone].
```
