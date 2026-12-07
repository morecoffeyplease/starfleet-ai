---
name: fleet-roadmap
description: Maintain an approved GitHub Projects roadmap as the Fleet Coordinator. Use when adding or ordering work, recording issue relationships, checking roadmap fields, or verifying the canonical Backlog view.
metadata:
  starfleet-owner: fleet-coordinator
---

# Fleet roadmap

Use the roadmap and authority identified in the coordinator's standing context.
Resolve the GitHub project, repositories, canonical Backlog view, tracker label, and field and option mappings from the instance's existing Backlog configuration.
Use the configured file with `BACKLOG_CONFIG` or `--config FILE`.
GitHub Projects holds the roadmap state.
The canonical view is the operator's reading surface, and other views can show subsets or different ordering.
If the target or authority is unclear, confirm it before changing GitHub.

## Maintain approved work

- **Place issues.** Verify placement on additions and edits in this order: priority milestone, numeric priority, then status, using the instance's configured field names.
  Set the milestone and numeric priority on each actionable item and follow the requested neighbors regardless of their status.
  Keep unrelated priorities unchanged where there is room.
  Keep status visible. Where the view groups by status, preserve milestone and priority order within each group.
  Preview operations that could renumber other rows.
  Give every deliverable its own ranked Backlog row.
  Put umbrella trackers in the configured Trackers view using its tracker label, and leave their numeric priority unset.
  Keep approval separate from placement and dispatch.
- **Record relationships.** Use native GitHub blocked-by links for actual prerequisites and sub-issues for parentage.
  Record related issues in the issue body so readers can navigate the work.
  Board order alone never creates a dependency.
  Use the repository's existing issue-writing guidance for the rest of the body.
- **Keep ownership and holds current.** Use the configured status and lane fields for verified state.
  If a hold stops pickup or implementation, record the owner and release condition in the configured hold and notes fields.
  Preserve existing operator holds and release authority.
  Ordinary handoff checks and the GO prompt do not need a Hold value.
- **Use In Progress for accepted delivery.** Record an accountable owner, the latest confirmed activity or proof, and the next concrete action.
  An active delivery wait needs a named resolver, a release condition, and a next check in Notes.
  Apply this rule to all In Progress cards, including edits made directly on the board.
  Pending pickups belong in Ready.
  When an item returns to Ready, retain its unfinished scope, links, dependencies and holds.
  Change its priority only as the operator directs.

## Verify the change

- Use `backlog list --json` to check the roadmap rows and `backlog check --json` for hygiene findings such as missing or duplicate priorities, dependency cycles and undocumented holds.
  Check native GitHub dependencies before treating a candidate as unblocked.
  A legacy Blocked by text field is a display projection and may be hidden or stale.
  Surface a partial dependency read as unknown.
- Verify membership in the actual configured saved view as well as project membership.
  If a ranked issue is missing or out of order in the table, check filters, status groups, and Show hierarchy.
  Keep Show hierarchy off in Backlog so native sub-issues appear as individual ranked rows rather than under a collapsed parent.
  Read back the changed fields, the intended neighbors and the native relationships before reporting completion.
  If a write result is uncertain, check GitHub before retrying.
- Use [Fleet handoff](../fleet-handoff/SKILL.md) for lane acceptance and dispatch.
  Use [Fleet status](../fleet-status/SKILL.md) to report roadmap changes and unresolved conditions.
