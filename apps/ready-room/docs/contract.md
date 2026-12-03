# Ready Room GitHub contract

This document defines the GitHub conventions read by Ready Room.
GitHub remains the source of roadmap work.

## Roadmap project board

The roadmap maintainer edits the GitHub Project board, which owns each item's lane, dispatch state, waiting-on explanation, and optional numeric priority.
GitHub issues continue to own milestones, issue membership, approval labels, and blockers.
Ready Room reads the board during every snapshot and never writes board fields or board items.
Configure the board with `projectBoard.owner` and `projectBoard.number`, then name any available field roles under `projectBoard.fields`.
The board owner can be an organization or user account; Ready Room resolves either through GitHub's `repositoryOwner` field.
Field names are matched exactly on the first read, and resolved field IDs are saved in `snapshot.board.fieldIdsByProject` under the `owner:number` key.
On later reads, the saved ID keeps a rename visible as `BOARD_FIELD_RENAMED` instead of treating the field as blank.
An absent configured field raises `BOARD_FIELD_MISSING`; a blank item value in an existing field remains a valid empty value.

```json
{
  "projectBoard": {
    "owner": "example-org",
    "number": 7,
    "fields": {
      "lane": "Lane",
      "dispatch": "Dispatch",
      "waitingOn": "Waiting on",
      "priority": "Priority",
      "extra": ["Status", "Launch priority"]
    },
    "dispatchOptions": {
      "ready": "Ready",
      "owned": "Owned",
      "waiting": "Waiting",
      "decision": "Decision",
      "tracker": "Tracker"
    }
  }
}
```

All four role fields and `fields.extra` are optional.
Dispatch option names default to `Ready`, `Owned`, `Waiting`, `Decision`, and `Tracker` and may be changed independently.
Unknown and blank dispatch options mean `unclassified`.
Closed, parked, and proposed items do not expect a dispatch state and are excluded from the unclassified list.
Extra fields are copied into the snapshot for display and are not interpreted by Ready Room.
The existing `lanes.source: "project_field"` configuration remains supported without a `projectBoard` block.

When a priority field is configured, lower numbers sort first across eligible project work.
Open, approved, non-parked, non-proposed Ready or Owned work requires a number, except Tracker items.
Closed, parked, proposed, and Tracker items do not require a number.
Dispatchable work without a number raises `BOARD_PRIORITY_UNRANKED` and appears in the Queue's Unranked group after ranked work.
Equal priority numbers raise `BOARD_PRIORITY_TIE` and are displayed by issue number without choosing a winner.
In this mode, maintainers change order by editing the board priority number, and `queue move` and `queue confirm` refuse local ordering changes.
Without a configured priority field, the local Queue and its commands keep their existing behavior.

When a dispatch field is configured, only Ready items that pass approval, parked, proposed, and open-blocker checks can be offered by `ready-room next`.
Owned items appear as current work for their named lane, including when they also have waiting-on text.
Waiting items are not offered, Tracker items remain progress and dependency references, Decision items appear in briefing attention, and unclassified items remain visible without being offered.
Lane cards separate current Owned work from Ready work assigned to that lane, and order both lists by board priority.
Unassigned Ready work appears once under `Ready for any lane` and follows board priority.
Queue rows show the dispatch chip once, show priority once, and place extra board fields and waiting-on text in the details.
For a named lane, `ready-room next` prefers the lane's Ready list, then uses unassigned Ready work in priority order.

The board's waiting-on text is an explanation only and never marks an item blocked.
GitHub blocked-by links and pull-request blockers remain separate blocker evidence.
When an item's board waiting-on field has text, `ready-room note --blocked` refuses and directs the maintainer to edit the board field; `note --next` remains available.

When a GitHub or board snapshot read fails, Ready Room keeps the last good `snapshot.json` unchanged and records the latest attempt in local `snapshot.failure.json` state.
The page, `show`, `doctor`, and PDF report the snapshot age and latest failure source, time, and query until a later successful snapshot clears the failure.

## Labels

| Label | Meaning |
| --- | --- |
| `ready-room:milestone` | The issue is a milestone. |
| `ready-room:gate`, `ready-room:workstream`, or `ready-room:stretch` | The milestone kind. Exactly one kind label is required. |
| `ready-room:on-hold` | The operator paused the milestone. |
| `ready-room:approved` | The operator approved the item. |
| `ready-room:investigate-only` | The operator approved investigation, not a fix. |
| `ready-room:blocker-fix` | The item was added under the blocker exception without prior approval. |
| `ready-room:proposed` | The item is waiting for the operator's decision. |
| `ready-room:parked` | The operator saw the item and set it aside. |
| `ready-room:declined` | The item is outside this roadmap. |

## Milestones

A milestone is an issue with `ready-room:milestone` and exactly one kind label.
Milestones depend on one another through GitHub's native blocked-by links.
A milestone is done only when its issue is closed by its owner.
A zero item count does not close a milestone.

The milestone body carries these level-two headings, read verbatim: `## Done means`, `## Belongs here`, `## Does not belong`, and `## Lane`.
It may also include `## Unlocked by` and `## Starts around`.
The `## Lane` section contains one line with the goal name.
The `## Starts around` section contains one issue reference such as `#N`.
That reference positions a workstream or stretch bar and is not a dependency.
A roadmap may have several goals at once.

## Items and entries

An item is any open or closed issue at any depth below a milestone issue.
An item belongs to its nearest milestone ancestor.

An entry is a body line matching `^\s*- \[( |x|X)\] (\d+)\. (.+)$`.
Entry numbers are never reused.
A struck entry whose text is wrapped in `~~` is dropped and is not counted.
An item with no entries counts as one entry with ID `0`.
Plain checkboxes on an item with no numbered entries remain progress hints and do not become entries.
If an item mixes numbered entries with plain checkboxes, the checker reports `ENTRY_UNNUMBERED`.
Struck-through checkboxes are ignored for entry and checklist-hint counts.
An entry may end with `(blocked by #N)` or `(blocked by PR #N on BRANCH)`.
Item-level blockers use GitHub's native blocked-by links, which connect issues only.
A pull request cannot be the target of a native issue link.
A pull request blocker is satisfied when that pull request is merged into the named branch.

## Pull requests

A pull request is attributed to entries only by an explicit body line such as `Part of #N: items 6, 7`.
A `Part of #N` or `Closes #N` line without an item list attributes the pull request to entry `0` only when the item has no entries.
When that line names an item with numbered entries but no item list, the checker reports `PR_UNATTRIBUTED` for missing delivery evidence.
Ready Room finds candidate pull requests from the issue's cross-reference events.
A cross-reference without a body line naming the same roadmap item is a mention, not delivery attribution, and does not raise a gap.
The snapshot records the pull request number in the referenced item's `mentions` field.
An open pull request is attributed only when its author association is `OWNER`, `MEMBER`, or `COLLABORATOR`.
An open pull request with another or missing association is not attributed and raises `PR_UNTRUSTED_AUTHOR`.
A merged pull request is attributed by its body regardless of author association, because a maintainer merged it.

## Marker comments

A marker comment is an issue comment whose first line starts with `ready-room:`.
Only the Ready Room command line writes marker comments in later slices.
The latest marker of each kind wins.
Ready Room trusts a marker only when its author's GitHub association is `OWNER`, `MEMBER`, or `COLLABORATOR`.
An ignored marker from another association, including a missing association, raises `MARKER_UNTRUSTED_AUTHOR` for the issue.

An approval marker has `ready-room: approved` on its first line, then `by:`, `on:`, `scope: fix|investigate`, and `ref:` lines.
A parked marker is `ready-room: parked until milestone #N` or `ready-room: parked until planning`.
A baseline marker on a milestone issue is `ready-room: baseline N entries on YYYY-MM-DD`.
A split marker is `ready-room: split from #N, entries 3, 4`.
A deferred marker has `ready-room: deferred` on its first line, then `by:` and `reason:` lines.

## Fix-round comments

When the project review rule is `comment_prefix`, a pull request comment whose first line matches the configured pattern puts the pull request in the review stage.
The default pattern is `^\**Round (\d+) of (\d+)`.
Only comments by `OWNER`, `MEMBER`, or `COLLABORATOR` authors count as fix-round comments.
An ignored fix-round comment raises `MARKER_UNTRUSTED_AUTHOR` for its linked item issue.

## Local prioritization strategy

The prioritization strategy is one Markdown file in the project's Ready Room state directory.
It is not stored in GitHub and must stay outside Git repositories.
Its `## Goals in priority order` section lists goal lane names exactly as they appear under milestone `## Lane` headings.
Its `## Direction` section contains the operator's paragraph.
The operator owns the wording, and the maintainer saves a change only after the operator approves it.
When the ranking and Direction paragraph disagree, the paragraph wins and the maintainer raises the mismatch.

## Stored Queue

Without a configured board priority field, the Queue order is local state in `queue.json`, and index zero is the next item to assign.
The first snapshot proposes a position for each newly eligible approved To do item.
A snapshot removes items that leave To do and never reorders other items.
Each placement has a reason, a proposed flag, and a moved flag.
The proposal checks the item it blocks, its milestone's other queued items, the prioritization strategy ranking, and then the end of the Queue, in that order.
`ready-room queue confirm` accepts a proposed place, while `ready-room queue move` records the maintainer's reason.
When board priority is configured, the board field supplies order and these two commands refuse instead.

## Write access

The optional project config field `readOnly` disables Ready Room GitHub write commands when its value is `true`.
If omitted, `readOnly` defaults to `false`.
The `add`, `split`, `propose`, and `baseline` commands accept `--dry-run` to show their planned calls without sending them.
Ready Room does not edit board fields or board items.
Ready Room does not edit issue bodies, close issues, reopen issues, or delete GitHub resources.
Removing a label from an issue is the only delete operation supported.
