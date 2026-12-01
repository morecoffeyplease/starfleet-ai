# Ready Room GitHub contract

This document defines the GitHub conventions read by Ready Room.
GitHub remains the source of roadmap work.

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
The `## Lane` section contains one line with the swim-lane name.
The `## Starts around` section contains one issue reference such as `#N`.
That reference positions a workstream or stretch bar and is not a dependency.

## Items and entries

An item is any open or closed issue at any depth below a milestone issue.
An item belongs to its nearest milestone ancestor.

An entry is a body line matching `^\s*- \[( |x|X)\] (\d+)\. (.+)$`.
Entry numbers are never reused.
A struck entry whose text is wrapped in `~~` is dropped and is not counted.
An item with no entries counts as one entry with ID `0`.
An entry may end with `(blocked by #N)` or `(blocked by PR #N on BRANCH)`.
Item-level blockers use GitHub's native blocked-by links, which connect issues only.
A pull request cannot be the target of a native issue link.
A pull request blocker is satisfied when that pull request is merged into the named branch.

## Pull requests

A pull request is attributed to entries only by an explicit body line such as `Part of #N: items 6, 7`.
A `Part of #N` or `Closes #N` line without an item list attributes the pull request to entry `0` only when the item has no entries.
When the item has entries, the pull request is unattributed and the checker reports it.
Ready Room finds candidate pull requests from the issue's cross-reference events.
A cross-reference alone never attributes a pull request.

## Marker comments

A marker comment is an issue comment whose first line starts with `ready-room:`.
Only the Ready Room command line writes marker comments in later slices.
The latest marker of each kind wins.

An approval marker has `ready-room: approved` on its first line, then `by:`, `on:`, `scope: fix|investigate`, and `ref:` lines.
A parked marker is `ready-room: parked until milestone #N` or `ready-room: parked until planning`.
A baseline marker on a milestone issue is `ready-room: baseline N entries on YYYY-MM-DD`.
A split marker is `ready-room: split from #N, entries 3, 4`.
A deferred marker has `ready-room: deferred` on its first line, then `by:` and `reason:` lines.

## Fix-round comments

When the project review rule is `comment_prefix`, a pull request comment whose first line matches the configured pattern puts the pull request in the review stage.
The default pattern is `^\**Round (\d+) of (\d+)`.
