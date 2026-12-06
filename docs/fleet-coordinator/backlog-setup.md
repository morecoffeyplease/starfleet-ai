# Set up Backlog for a Fleet instance

Use this guide to create or adopt a GitHub Projects board as the roadmap for one Starfleet instance.
The board is the backlog state and Backlog has no service, page, worker, or local database.

## Create or adopt a project

Create an organization or user project, or select an existing project that Fleet is authorized to operate.
Add the repositories whose issues may appear on this roadmap.
Give the Fleet Coordinator the project and repository access required by its role.
Install Node.js 22 or newer and GitHub CLI, then authenticate `gh` for the selected project and repositories.

## Add the fields

Create a single-select `Status` field with the options `Ready`, `In Progress`, and `Done`.
Create a single-select `Priority milestone` field.
Create one option per roadmap milestone, with names beginning `01 `, `02 `, and so on in the approved milestone order.
Put the milestone's `Done means` text in its option description.
Create a number field named `Priority`.
Create a single-select field named `Hold` with the options `Operator` and `Fleet`.
Create text fields named `Notes` and `Lane`.
Keep a `Blocked by` text field for Backlog's compatibility projection and leave it hidden in the canonical view.
Native GitHub issue dependencies are authoritative.
Use one repository label named `tracker` for progress trackers.

## Create the views

Create a table view named `Backlog` with filter `-closed:<@today-7d -label:tracker`.
Use Backlog as the canonical roadmap view for individual delivery issues.
Turn off Show hierarchy so ranked sub-issues display in their own rows.
Show Title, Priority milestone, Priority, Status, Hold, Notes, Lane, and Linked pull requests in the Backlog view.
Create a table view named `Trackers` with filter `-closed:<@today-7d label:tracker`.
Show Title, Priority milestone, Sub-issues progress, and Notes in the Trackers view.
Use Trackers for umbrella records. Leave their numeric Priority empty.
The API can create the views and filters, but one manual step remains.
The Backlog placement order is Priority milestone, numeric Priority, then Status.
If Backlog uses Status groups, keep the milestone and priority sort within each group.
If the Sort by menu supports only two fields, choose Priority milestone first and Priority second and keep Status visible.
Use unique priority numbers within each milestone so a third sort key is unnecessary.
Priority numbers restart in each milestone, so sorting by Priority alone mixes milestones together.
Sort Trackers by Priority milestone.
Changes stay in the browser until **Save view** is clicked and the confirmation that saves them for everyone is accepted.
Confirm through the API that Backlog `sortByFields` starts with Priority milestone and Priority.
Check in the saved table that a ranked sub-issue appears as its own row.

## Configure and check the instance

Copy [the example configuration](../../apps/backlog/config.example.json) to a file selected by the operator.
Set `project.owner` and `project.number` to the project owner and number.
Set `repositories` to the issue repositories used by this instance.
Set each `fields` role name and each single-select option to the exact board name.
Set `trackerLabel` and `views` if this instance uses different names.
Migration preview reads legacy `ready-room:*` issue labels, including `ready-room:milestone` and `ready-room:approved`, to identify milestones and approved issues.
Keep `migration.legacyFields` and `migration.statuses` aligned with the legacy issue data being migrated.
Pass the configuration with `--config FILE` or set `BACKLOG_CONFIG`.
Run `backlog doctor --json` to check local configuration without reading or writing GitHub.
Run `backlog list --json` to confirm board access and inspect configured values.
Run `backlog check --json` as the first hygiene check and resolve its reported issue and field gaps.
Use [Fleet roadmap](skills/fleet-roadmap/SKILL.md) to operate and verify the board.

## Roles and holds

The Fleet Coordinator owns approval, milestone order, priority, dependency links, board status, lane assignment, issue holds, and the periodic hygiene check.
The operator owns roadmap approval and explicit release of Operator holds.
Lane owners remain accountable for implementation, review, verification, and readiness under their existing permissions.
Issue holds are recorded in Hold and Notes on the issue.
Lane, worktree, and all-work holds stay in Fleet's records with their origin, scope, action, evidence, and release condition.
Merge-only and production-only holds stay in Fleet's records and Notes while authorized implementation can continue.
Fleet records process holds such as remote-CI Spot revocations under their existing process.
