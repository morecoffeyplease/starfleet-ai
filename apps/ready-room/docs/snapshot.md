# Ready Room snapshot

The snapshot is a derived, versioned read of one configured GitHub project.
The command line and later browser views read this file and local state rather than querying GitHub directly.

Each read includes open and closed issues carrying any configured Ready Room label.
It follows sub-issue trees under milestone-labeled issues to any depth, including unlabelled descendants.
It includes pull requests referenced by those issues' cross-reference events or by an entry's blocked-by pull request suffix.
Unlabelled issues outside those trees and pull requests without one of those references are never read.
Blocker issues outside those trees are not queried for their own details.

## Top-level fields

| Field | Meaning |
| --- | --- |
| `version` | Snapshot schema version, currently `1`; the optional item fields documented below are additive. |
| `takenAt` | Time when the GitHub read completed. |
| `project` | The configured project name. |
| `milestones` | Milestone charter, dependency, lane, count, status, and layout records. |
| `items` | Items assigned to their nearest milestone, including entries and blockers. |
| `unplaced` | Approval-labelled issues with no milestone ancestor, including approval, labels, parent, and board facts. |
| `prs` | Candidate pull requests and their derived stages. |
| `asks` | Configured asks with question, options, matching issue, and awaiting state. |
| `lanes` | Lane names in configured order with current activity. |
| `board` | Configured board identity, remembered field IDs, and field availability flags, or `null` when no board is configured. |
| `dispatch` | Configured board lists for all offerable Ready work, unassigned Ready work, decisions, and unclassified items, or `null` when no dispatch field is configured. |
| `strategy` | `null` when no local strategy file exists, otherwise its path, ranking, direction, update time, and approver. |
| `watch` | The five lists `stuck`, `bottleneck`, `quiet`, `idleLane`, and `offStrategy`. |
| `queue` | To do placements with reasons and flags, plus in-progress and recently done issue numbers. |
| `proposed` | Item numbers awaiting an operator decision. |
| `parked` | Parked item numbers and their recorded destination. |
| `changes` | Changes compared with the snapshot captured when the last briefing was set. |
| `gaps` | Contract problems from a fresh read with `code`, `ref`, and `message`. |

## Milestone fields

Each milestone has `number`, `title`, `url`, `kind`, `lane`, and `closed`.
`charter` has `doneMeans`, `belongs`, `doesNotBelong`, and `unlockedBy` text.
`waitsOn` lists open milestone blockers.
`holdsChain` marks an open milestone that other open milestones wait on while it waits on nothing.
`pill` is its first-match status label.
`counts` gives entry counts by stage, and `total` is the sum of those counts.
`baseline` comes from the latest baseline marker, and `growth` is the total minus the baseline.
`column` gives the gate dependency depth.
`span` gives the start and end columns for a gate, workstream, or stretch bar.
`items` lists the item issue numbers in the milestone.

## Item and entry fields

Each item has `number`, `title`, `url`, `milestone`, `parent`, `lane`, `dispatch`, `waitingOn`, `priority`, `boardFields`, `assigned`, `approval`, `pill`, `counts`, `total`, `blockers`, `closedAt`, and `entries`.
`dispatch` is one of `ready`, `owned`, `waiting`, `decision`, `tracker`, or `unclassified`, and is `null` when no dispatch field is configured or available, or when the issue is closed, parked, or proposed.
`waitingOn` is the board's text or an empty string when the field is not configured, unavailable, or blank.
`priority` is the board's number or `null` when the field is not configured, unavailable, or blank.
`boardFields` is a list of `{ name, value }` records for configured extra fields with non-empty values.
Extra field values preserve their board type and are displayed as data without interpretation.
An item may also have `checklistHint` and `mentions`.
`assigned` is true when the configured project lane field contains a lane for the issue.
When the board supplies the lane, `lane` is read from its configured text field; the existing `lanes.source: "project_field"` configuration continues to supply it as before.
`entries` contains `id`, `text`, `stage`, optional `round` and `of`, `unverified`, `blocker`, `prs`, and unresolved `blockers`.
An item without numbered entries has one entry with ID `0`, even when it has plain checkboxes.
Plain checkboxes do not become entries or affect `counts`, `total`, stages, Queue placement, or `changes`.
When an item has plain checkboxes and no numbered entries, `checklistHint` contains `checked` and `total` checkbox counts.
Struck-through checkboxes are excluded from `checklistHint`.
`mentions` is an optional list of pull request numbers referenced by the issue but not attributed to it.
The page shows these pull requests under Mentions, separately from attributed entry pull requests.
Its `counts` contains `not_started`, `building`, `review`, `landing`, `merged_other`, `on_integration`, and `on_main`.
An entry's open pull requests select the least advanced open stage.
With no open pull request, merged pull requests select the most advanced merged stage.
A checked entry without a pull request is `on_main` with `unverified: true`.
Otherwise its stage is `not_started`.
An item is done when every entry is `on_main` or when its issue is closed.
Approval is `approved`, `investigate_only`, `blocker_fix`, `proposed`, `parked`, `declined`, or `unconfirmed`.

## Unplaced issue fields

`unplaced` contains issues with one of the approval-kind labels `ready-room:approved`, `ready-room:investigate-only`, `ready-room:proposed`, or `ready-room:parked` and no milestone ancestor.
Each record has `number`, `title`, `url`, `approval`, `labels`, `parent`, `milestone`, `lane`, `dispatch`, `waitingOn`, `priority`, `boardFields`, `state`, `pill`, and `unplaced`.
`approval` is `approved`, `investigate_only`, `proposed`, or `parked`.
`parent` is the current parent issue number or `null`, and `milestone` is always `null` for this list.
Board fields use the same meaning and availability rules as item board fields.
Approved and investigate-only rows raise `ITEM_APPROVED_UNPLACED` or `ITEM_INVESTIGATE_ONLY_UNPLACED` gaps.
Proposed and parked rows do not raise unplaced gaps.
Unplaced issues stay out of `items`, Queue, lane lists, and `ready-room next`.
Unplaced proposals are included in `proposed`, and unplaced parked rows are included in `parked`.

## Pull request stages

The first matching rule wins for each candidate pull request.
A merged pull request targeting the default branch is `on_main`.
A merged pull request targeting a configured integration branch is `on_integration`.
A merged pull request targeting any other branch is `merged_other`.
An open pull request in the merge queue or not marked draft is `landing`.
An open draft with a matching review signal is `review` and may include `round` and `of`.
An open draft without a review signal is `building`.
A closed pull request without a merge is ignored.
Only an explicit attribution line naming a referenced roadmap item gives delivery credit.
A bare cross-reference or a line naming an issue outside the read is a mention and does not change entry stages or counts.
A line naming an item with numbered entries but no item list raises `PR_UNATTRIBUTED`.
The `github_review` rule uses a submitted review or a review request.
The `comment_prefix` rule uses the configured pull request comment pattern.

## Milestone and item status

Item pill priority is `Done`, `Needs you`, `Blocked`, its most advanced open stage label, then `To do`.
Milestone pill priority is `Done`, `On hold`, `Not started`, `Waiting on you`, `Blocked`, then `In progress`.
An open milestone with open milestone blockers is `Not started`.
An open milestone with no entry beyond `not_started` is `Not started`.
An awaiting ask matching a milestone or one of its items makes it `Waiting on you` when no entry is in an open stage.
The maintainer's blocker note supplies the `Blocked` milestone status.

## Asks, watch list, and Queue

An ask awaits the operator when its urgency is not `fyi` and its latest message is not from the operator.
The first issue reference in the title is used only when the configured repository match string is present.
The ask question is the last non-empty line of the first message.
Answer choices are first-message lines beginning with `A`, `B`, `C`, or `D` followed by `.`, `)`, or `**`.
An unmatched awaiting ask has a null issue.

The watch list contains exactly five signal lists.
`stuck` includes qualifying approved items with repeated merge queue entries or a final fix round.
`bottleneck` contains up to three open items on which at least two other open items transitively depend.
`quiet` identifies approved work with no visible activity for the configured interval.
`idleLane` considers worker lanes from assigned items and identifies a lane with no open-stage item and at least one approved, unblocked, unassigned To do item.
`offStrategy` considers worker lanes from assigned items and asks about an open item from a lower-ranked goal when another lane has more than `strategySlack` available items from a higher-ranked goal.
Goal comparisons use each item's milestone lane, while `item.lane` remains the configured project lane when set and otherwise falls back to the milestone lane.
Every watch row includes the related maintainer note as its next step.

`queue.todo` is a list of `{ number, reason, proposed, moved }` records in pickup order.
`queue.inProgress` contains item numbers with an open-stage entry and places the closest-to-done items last.
The in-progress order uses the fraction of entries on main, then the most advanced open stage.
`queue.done` contains issues closed in the last 24 hours, newest first.
With a configured priority field, `queue.todo` contains ranked work in ascending numeric order, `queue.unranked` contains dispatchable work with no number, and equal values use issue number to stabilize display.
`queue.priorityTies` lists equal numeric priorities as `{ priority, items }`; each tie lists issue numbers in numeric order and does not select a winner.
When dispatch is configured, ranked Queue work is approved, open, not parked or proposed, not a Tracker, and has Ready or Owned dispatch; Unranked includes only Ready work available for dispatch.
The page and CLI show Unranked after ranked work, while Waiting, Decision, Tracker, and unclassified items remain outside the dispatch Queue.
When the configured priority field is missing or renamed, ranked Queue placement is withheld until the board field is fixed.
With no priority field configured, the existing local `queue.json` behavior and Queue shape remain in effect.
Merged entries on an open item remain progress and are not listed as closed work.
The stored `queue.json` order never changes existing positions during a snapshot.
A new To do item goes before the first item it blocks, after other queued items in its milestone, after queued items from the same or a higher-ranked goal, or last, in that order.
An item that leaves To do is removed from the stored order and is proposed again if it returns.
`ready-room next` skips open blockers, parked items, proposed approvals, and unconfirmed Queue placements when no dispatch field is configured.
With dispatch configured, it offers only Ready items that pass approval, parked, proposed, and open-blocker checks, using the shared derived order.
Lane records then include `current` Owned issue numbers and `ready` Ready issue numbers assigned to that lane.
Both lane lists follow the configured board priority order when it is available.
The top-level `dispatch.ready` list contains all offerable Ready items, and `dispatch.unassignedReady` contains its unassigned subset in the same order.
The page shows unassigned Ready work once under `Ready for any lane`.
For a named lane, `ready-room next` checks its assigned Ready list first, then falls back to `dispatch.unassignedReady`.
The top-level `dispatch` record also contains Decision issue numbers for briefing attention and open Unclassified issue numbers for visibility.
Waiting items are not offered, and Tracker items remain visible for progress and dependencies without requiring a rank.

## Changes and gaps

`changes` has `since`, `entriesDone`, `stageMoves`, `added`, `removed`, and `splits`.
When `snapshot.briefing.json` exists, `since` and the comparisons use that snapshot.
`NO_MILESTONES` means no issue carries the `ready-room:milestone` label.
`QUEUE_ORDER_STALE` means a blocked item is ahead of at least three unblocked items in the stored order.
`STRATEGY_MISSING` means the project has no local prioritization strategy.
`STRATEGY_GOAL_UNRANKED` means an open goal lane is missing from the ranking.
`STRATEGY_GOAL_FINISHED` means a ranked lane has no open milestone.
`STRATEGY_NAMES_CLOSED_MILESTONE` means the Direction paragraph refers to a closed milestone.
`PR_UNATTRIBUTED` means an attribution line names an item with numbered entries but does not include an item list.
`ENTRY_UNNUMBERED` means an item has at least one numbered entry and at least one unnumbered checkbox.
The other gap codes are `ENTRY_DUPLICATE_ID`, `MILESTONE_NO_KIND`, `MILESTONE_CHARTER_EMPTY`, `MILESTONE_NO_LANE`, `MILESTONE_NO_ITEMS`, `ITEM_UNCONFIRMED`, `ITEM_APPROVED_UNPLACED`, `ITEM_INVESTIGATE_ONLY_UNPLACED`, `ASK_NO_ISSUE`, `ROUND_COMMENT_MALFORMED`, `SPLIT_TOOK_NO_ENTRIES`, and `DEPENDENCY_CYCLE`.
`BOARD_FIELD_MISSING` names a configured board field that does not exist.
`BOARD_FIELD_RENAMED` names a configured board field whose saved GitHub field ID now has another name.
`BOARD_PRIORITY_UNRANKED` names open approved dispatchable work without a number in the configured priority field.
`BOARD_PRIORITY_TIE` names a priority number shared by multiple dispatchable items.
Blank values in existing fields do not raise a missing-field gap.

## Board configuration and remembered fields

The optional config object `projectBoard` has `owner`, `number`, optional `fields.lane`, `fields.dispatch`, `fields.waitingOn`, `fields.priority`, `fields.extra`, and optional `dispatchOptions` mappings for `ready`, `owned`, `waiting`, `decision`, and `tracker`.
The board can be owned by a GitHub organization or user account; Ready Room resolves either through GitHub's `repositoryOwner` field.
Field names resolve to GitHub IDs on the first successful read, and the snapshot stores those IDs in `board.fieldIds` plus `board.fieldIdsByProject` keyed by `owner:number`.
The ID map keeps a renamed field identifiable across snapshots and reports the rename rather than silently displaying empty values.
The snapshot version remains `1` because these board records and item fields are additive and older readers can ignore them.

## Snapshot read failures

The last good `snapshot.json` is left untouched when the issues, pull requests, or project board read fails.
The attempt is recorded outside the snapshot in local `snapshot.failure.json` as `{ attemptedAt, source, query, message }`.
`show`, `doctor`, the page, and PDF display the age of the saved snapshot and the latest failure details.
A successful snapshot clears `snapshot.failure.json`.

## Map layout

Lanes are distinct milestone `## Lane` values ordered by `laneOrder`.
A gate column is the length of its longest blocked-by chain below it.
A workstream or stretch starts at its `## Starts around` milestone's column or column zero.
Its end is the column before its first dependent milestone, or the last map column when it has no dependents.
Each gate is one card with an arrow to each dependent milestone.
An arrow leaving a `holdsChain` milestone is amber and says `holding the chain`.

## Write and retention behavior

`ready-room snapshot` writes one `snapshot.json` and atomically copies the previous current file to `snapshot.prev.json`.
It also saves the reconciled Queue order in `queue.json`.
`ready-room check` derives the same data in memory and writes nothing.
`ready-room briefing set` saves the three prose sections and copies the current snapshot to `snapshot.briefing.json`.
The prioritization strategy, local Queue, notes, and briefing are local state and are never written to the GitHub Project board.
The maintainer edits board lane, dispatch, waiting-on, and priority fields directly, while GitHub issues continue to hold milestones, membership, and approval.
