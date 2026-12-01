# Ready Room snapshot

The snapshot is a derived, versioned read of one configured GitHub project.
The browser and local views read this file and local state rather than querying GitHub directly.

Each read includes open and closed issues carrying any configured Ready Room label.
It follows sub-issue trees under milestone-labeled issues to any depth, including unlabelled descendants.
It includes pull requests referenced by those issues' cross-reference events or by an entry's blocked-by pull request suffix.
Unlabelled issues outside those trees and pull requests without one of those references are never read.
Blocker issues outside those trees are not queried for their own details.

## Top-level fields

| Field | Meaning |
| --- | --- |
| `version` | Snapshot schema version, currently `1`. |
| `takenAt` | Time when the GitHub read completed. |
| `project` | The configured project name. |
| `milestones` | Milestone charter, dependency, lane, count, status, and layout records. |
| `items` | Items assigned to their nearest milestone, including entries and blockers. |
| `prs` | Candidate pull requests and their derived stage. |
| `asks` | Configured asks with question, options, matching issue, and awaiting state. |
| `lanes` | Lane names in configured order with current activity. |
| `watch` | The four lists `stuck`, `bottleneck`, `quiet`, and `idleLane`. |
| `queue` | Ordered issue lists `todo`, `inProgress`, and `done`. |
| `proposed` | Item numbers awaiting an operator decision. |
| `parked` | Parked item numbers and their recorded destination. |
| `changes` | Changes compared with the snapshot captured at the last briefing. |
| `gaps` | Contract problems from a fresh read. |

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

Each item has `number`, `title`, `url`, `milestone`, `parent`, `lane`, `approval`, `pill`, `counts`, `total`, `blockers`, `closedAt`, and `entries`.
`entries` contains `id`, `text`, `stage`, optional `round` and `of`, `unverified`, `blocker`, `prs`, and unresolved `blockers`.
An item without checkboxes has one entry with ID `0`.
Its `counts` contains `not_started`, `building`, `review`, `landing`, `merged_other`, `on_integration`, and `on_main`.
An entry's open pull requests select the least advanced open stage.
With no open pull request, merged pull requests select the most advanced merged stage.
A checked entry without a pull request is `on_main` with `unverified: true`.
Otherwise its stage is `not_started`.
An item is done when every entry is `on_main` or when its issue is closed.
Approval is `approved`, `investigate_only`, `blocker_fix`, `proposed`, `parked`, `declined`, or `unconfirmed`.

## Pull request stages

The first matching rule wins for each candidate pull request.
A merged pull request targeting the default branch is `on_main`.
A merged pull request targeting a configured integration branch is `on_integration`.
A merged pull request targeting any other branch is `merged_other`.
An open pull request in the merge queue or not marked draft is `landing`.
An open draft with a matching review signal is `review` and may include `round` and `of`.
An open draft without a review signal is `building`.
A closed pull request without a merge is ignored.
The `github_review` rule uses a submitted review or a review request.
The `comment_prefix` rule uses the configured pull request comment pattern.

## Milestone and item status

Item pill priority is `Done`, `Needs you`, `Blocked`, its most advanced open stage label, then `To do`.
Milestone pill priority is `Done`, `On hold`, `Not started`, `Waiting on you`, `Blocked`, then `In progress`.
An open milestone with open milestone blockers is `Not started`.
An open milestone with no entry beyond `not_started` is `Not started`.
An awaiting ask matching a milestone or one of its items makes it `Waiting on you` when no entry is in an open stage.
The maintainer's blocker note supplies the `Blocked` milestone status.

## Asks, watch list, and queue

An ask awaits the operator when its urgency is not `fyi` and its latest message is not from the operator.
The first issue reference in the title is used only when the configured repository match string is present.
The ask question is the last non-empty line of the first message.
Answer choices are first-message lines beginning with `A`, `B`, `C`, or `D` followed by `.`, `)`, or `**`.
An unmatched awaiting ask has a null issue.

The watch list contains exactly four signal lists.
`stuck` includes qualifying approved items with repeated merge queue entries or a final fix round.
`bottleneck` contains up to three open items on which at least two other open items transitively depend.
`quiet` identifies approved work with no visible activity for the configured interval.
`idleLane` identifies a lane with no open-stage item and at least one approved, unblocked, unassigned item.
Each watch row includes the related maintainer note as its next step.

The to-do queue contains approved items without an open-stage entry.
Its automatic rank favors no open blocker, milestones on the terminal path, items that free more work, and older issue numbers.
The displayed to-do list reverses that rank so the next assignment is last.
A maintainer queue move can override the automatic position and carries a reason in later slices.
The in-progress queue contains items with an open-stage entry and places the closest-to-done items last.
The done queue contains issues closed in the last 24 hours, newest first.
Merged entries on an open item remain progress and are not listed as closed work.

## Map layout

Lanes are distinct milestone `## Lane` values ordered by `laneOrder`.
A gate column is the length of its longest blocked-by chain below it.
A workstream or stretch starts at its `## Starts around` milestone's column or column zero.
Its end is the column before its first dependent milestone, or the last map column when it has no dependents.
Each gate is one card with an arrow to each dependent milestone.
An arrow leaving a `holdsChain` milestone is amber and says `holding the chain`.

## Write and retention behavior

`ready-room snapshot` writes one `snapshot.json` and atomically copies the previous current file to `snapshot.prev.json`.
The snapshot contains derived GitHub data and is local state, not a change to GitHub.
`ready-room check` derives the same data in memory and writes nothing.
