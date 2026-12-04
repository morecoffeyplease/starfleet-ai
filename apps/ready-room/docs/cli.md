# Ready Room CLI reference

The installed command is `ready-room`.
Every project command accepts `--state DIR` to select a state root and `--project NAME` when it reads or writes project state.
Commands that print data accept `--json` and write one JSON document to standard output.
Errors are written to standard error with a nonzero exit code.

## Commands

| Command | Arguments | Effect |
| --- | --- | --- |
| `ready-room guide --print` | `--print` | Prints the installed guide without reading state. |
| `ready-room doctor` | `[--project NAME] [--browser PATH] [--json]` | Reads installation, GitHub login, local config, snapshot age, prioritization strategy, briefing age, waiting decision requests, browser availability, and command configuration without writing or sending. |
| `ready-room init` | `--project NAME --repo OWNER/REPOSITORY [--json]` | Writes a starter local `config.json` and refuses to replace an existing project config. |
| `ready-room snapshot` | `--project NAME [--json]` | Reads GitHub, the configured asks source, and the optional project board, reconciles the Queue, then saves the snapshot and previous snapshot. |
| `ready-room check` | `--project NAME [--json]` | Reads GitHub and the configured asks source, then reports contract gaps and Queue proposals without writing state. |
| `ready-room show` | `[--project NAME] [milestone N \| item N \| queue \| strategy \| unplaced] [--json]` | Reads the saved snapshot in plain text or JSON. |
| `ready-room note` | `ISSUE --project NAME --next TEXT [--blocked TEXT] [--json]` | Saves the issue's next step and optional blocker wording. |
| `ready-room briefing set` | `--project NAME --progress TEXT --focus TEXT --scope TEXT [--json]` | Saves the three briefing sections and copies the current snapshot to `snapshot.briefing.json`. |
| `ready-room briefing render` | `--project NAME [--json]` | Prints the briefing as Markdown in Progress, Focus, Needs your attention, Scope changes, then lane order. |
| `ready-room queue move` | `ISSUE (--before ISSUE \| --after ISSUE \| --first \| --last) --reason TEXT --project NAME [--json]` | Moves an item in the local Queue when board priority is not configured, and records the required maintainer reason. |
| `ready-room queue confirm` | `ISSUE... --project NAME [--json]` | Accepts a proposed local Queue place when board priority is not configured. |
| `ready-room next` | `--project NAME [--lane NAME] [--json]` | Prints the first eligible item for the requested lane, applying board dispatch when configured. |
| `ready-room strategy show` | `--project NAME [--json]` | Reads the local prioritization strategy. |
| `ready-room strategy path` | `--project NAME [--json]` | Prints the absolute local prioritization strategy path. |
| `ready-room strategy set` | `--project NAME --file FILE --approved-by NAME [--json]` | Saves the approved prioritization strategy and keeps exactly one previous version. |
| `ready-room inbox` | `--project NAME [--json]` | Prints sent operator messages and marks printed threads seen. |
| `ready-room reply` | `THREAD - [--json]` | Adds a maintainer reply from standard input. |
| `ready-room threads` | `--project NAME [--status STATE] [--json]` | Lists conversations, optionally filtered by status. |
| `ready-room decisions` | `--project NAME [--json]` | Lists waiting defer requests, oldest first, with issue titles and reasons. |
| `ready-room decide` | `ID --project NAME [--dry-run] [--json]` | Carries out one waiting defer request through the existing GitHub write executor. |
| `ready-room decide` | `ID --project NAME --fail REASON` | Resolves a waiting defer request with the maintainer's reason and makes no GitHub calls. |
| `ready-room approve` | `ISSUE --milestone N --project NAME [--dry-run] [--json]` | Approves a proposal into a milestone after its conversation. |
| `ready-room park` | `ISSUE --until N\|planning --project NAME [--dry-run] [--json]` | Parks a proposal until a milestone or the next planning. |
| `ready-room decline` | `ISSUE --project NAME [--dry-run] [--json]` | Marks a proposal as not for this roadmap. |
| `ready-room bring-back` | `ISSUE --project NAME [--dry-run] [--json]` | Brings a parked item back as a proposal. |
| `ready-room add` | `ISSUE... --milestone N --scope fix\|investigate --ref TEXT [--parent N] --project NAME [--dry-run] [--json]` | Registers several approved issues under one milestone or parent issue. |
| `ready-room add` | `ISSUE... --blocker-fix --blocks N --project NAME [--dry-run] [--json]` | Registers several blocker-fix issues under the item they block. |
| `ready-room move` | `ISSUE... (--milestone N \| --parent N) --project NAME [--dry-run] [--json]` | Moves approved issues and keeps each issue's own sub-issues attached. |
| `ready-room remove` | `ISSUE... --project NAME [--dry-run] [--json]` | Removes roadmap membership while leaving the issue open and preserving its sub-issues. |
| `ready-room plan start` | `--project NAME --out FILE [--json]` | Writes an undecided plan from board rows and labelled issues outside Git. |
| `ready-room plan preview` | `--project NAME --file FILE [--json]` | Reads live state and reports planned calls, gaps, and links to keep without writing. |
| `ready-room plan page` | `--project NAME --file FILE [--port N] [--json]` | Reads GitHub and local state, simulates a clean plan in memory, and serves it without changing the saved snapshot or Queue; comments use the ordinary conversation store. |
| `ready-room plan apply` | `--project NAME --file FILE [--json]` | Applies a plan only when preview has no errors, then reads back each result. |
| `ready-room split` | `PARENT --into CHILD --entries N,N [--dry-run] [--json]` | Registers a split issue and prints the parent body edit. |
| `ready-room propose` | `ISSUE --suggest MILESTONE [--message TEXT \| -] [--dry-run] [--json]` | Labels a candidate as proposed and returns an opening message for the caller to store. |
| `ready-room baseline` | `MILESTONE [--dry-run] [--json]` | Writes a marker with the milestone's current derived entry total. |
| `ready-room serve` | `--project NAME [--port N]` | Serves the saved roadmap page on this computer. |
| `ready-room pdf` | `--project NAME [--out FILE] [--browser PATH] [--json]` | Prints the saved roadmap page to a local PDF. |
| `ready-room --help` | `--help` | Prints command usage. |

`guide` does not accept `--json` because its output is Markdown.
`doctor` exits `0` when its local checks are known, and `4` when a required diagnostic is unknown.
`init`, `snapshot`, `show`, `note`, `briefing`, `queue`, `next`, `strategy`, `inbox`, `reply`, `threads`, `decisions`, `pdf`, and successful write commands exit `0`.
`serve` stays in the foreground and exits successfully after Ctrl-C.
`check` exits `0` when no gaps exist and `3` when one or more gaps exist.
Invalid arguments, invalid config, missing files, and read failures exit nonzero.

## Examples

Create and inspect a Trailhead project with:

```sh
ready-room init --project trailhead --repo example-org/trailhead
ready-room doctor --project trailhead
ready-room snapshot --project trailhead
ready-room check --project trailhead
ready-room show --project trailhead queue
```

A human-readable Queue view includes each issue's milestone and its placement reason:

```text
To do:
  #37 Prepare the Trailhead map (Trailhead quiet workstream) - Why here: New, not yet placed [Proposed]
In progress:
  #18 Verify the sample route (Trailhead entry gate)
Done in the last 24 hours:
  #38 Complete the sample checklist (Trailhead quiet workstream)
```

The structured Queue example is run against the Trailhead fixture snapshot:

<!-- example: ready-room show --project trailhead queue --json -->
```json
{
  "project": "Trailhead",
  "queue": {
    "todo": [
      {
        "number": 37,
        "reason": "New, not yet placed",
        "proposed": true,
        "moved": false
      }
    ],
    "inProgress": [18],
    "done": [38]
  },
  "snapshotRead": {
    "ageHours": 0,
    "latestFailure": null
  }
}
```

Record an issue note, confirm or move an item, and choose the next issue with:

```sh
ready-room note 37 --project trailhead --next "Review the route map" --blocked "Waiting for the sample route"
ready-room queue confirm 37 --project trailhead
ready-room queue move 37 --project trailhead --last --reason "Keep the route map first"
ready-room next --project trailhead --lane "Quiet lane"
```

Set and render a briefing with:

```sh
ready-room briefing set --project trailhead --progress "Mapped the sample route" --focus "Review issue 37" --scope "No scope changes."
ready-room briefing render --project trailhead
```

Read the prioritization strategy and its path, then set an approved file with:

```sh
ready-room strategy show --project trailhead
ready-room strategy path --project trailhead
mkdir -p "$HOME/.config/ready-room"
cat > "$HOME/.config/ready-room/trailhead-priorities.md" <<'EOF'
## Goals in priority order
1. Release path
2. Core
3. Quiet lane
4. Stretch

## Direction
Keep the Trailhead route easy to review and safe to launch.
EOF
ready-room strategy set --project trailhead --file "$HOME/.config/ready-room/trailhead-priorities.md" --approved-by "Trailhead operator"
```

## Snapshot fields

The snapshot includes `version`, `takenAt`, `project`, `milestones`, `items`, `unplaced`, `prs`, `asks`, `lanes`, `strategy`, `watch`, `queue`, `proposed`, `parked`, `changes`, and `gaps`.
`unplaced` lists approval-labelled issues without a milestone ancestor, including their approval kind, parent, labels, and board facts.
`show unplaced` lists those saved records directly.
`strategy` is `null` when no strategy file exists, and otherwise contains `path`, `ranking`, `direction`, `updatedAt`, and `approvedBy`.
An item may include `checklistHint` with checked and total checkbox counts, and `mentions` with pull request numbers that are not attributed to the item.
Plain checklists do not create entries or change progress, while a bare pull request cross-reference appears as a mention without delivery credit.
`watch` contains `stuck`, `bottleneck`, `quiet`, `idleLane`, and `offStrategy` lists.
`queue.todo` contains records with `number`, `reason`, `proposed`, and `moved`.
`queue.inProgress` and `queue.done` contain issue number lists.
`changes` contains `since`, `entriesDone`, `stageMoves`, `added`, `removed`, and `splits`.
The [snapshot reference](snapshot.md) documents every field and derivation rule.

Unplaced approved and investigate-only issues appear in the Proposed view's Unplaced list and raise `ITEM_APPROVED_UNPLACED` or `ITEM_INVESTIGATE_ONLY_UNPLACED`.
Unplaced proposed issues stay in the Proposed view with `Not yet placed`, and parked issues stay in the parked list.
Unplaced issues do not enter the Queue, milestone lanes, or `ready-room next`.

Read an item with its board fields, checklist hint, and mentions as JSON:

<!-- example: ready-room show --project trailhead item 37 --json -->
```json
{
  "number": 37,
  "title": "Prepare the Trailhead map",
  "url": "https://github.com/example-org/trailhead/issues/37",
  "milestone": 7,
  "parent": 7,
  "lane": "Quiet lane",
  "dispatch": null,
  "waitingOn": "",
  "priority": null,
  "boardFields": [],
  "assigned": true,
  "approval": "approved",
  "pill": "To do",
  "counts": {
    "not_started": 1,
    "building": 0,
    "review": 0,
    "landing": 0,
    "merged_other": 0,
    "on_integration": 0,
    "on_main": 0
  },
  "total": 1,
  "blockers": [],
  "closedAt": null,
  "entries": [
    {
      "id": 0,
      "text": "Prepare the Trailhead map",
      "stage": "not_started",
      "unverified": false,
      "blocker": null,
      "prs": []
    }
  ],
  "checklistHint": {
    "checked": 6,
    "total": 10
  },
  "snapshotRead": {
    "ageHours": 0,
    "latestFailure": null
  }
}
```

List unplaced approval-labelled issues, including board facts when configured:

<!-- example: ready-room show --project trailhead unplaced --json -->
```json
{
  "unplaced": [
    {
      "number": 41,
      "title": "Review the sample route",
      "url": "https://github.com/example-org/trailhead/issues/41",
      "approval": "approved",
      "labels": [
        "ready-room:approved"
      ],
      "parent": null,
      "milestone": null,
      "lane": "Release path",
      "dispatch": null,
      "waitingOn": "",
      "priority": null,
      "boardFields": [],
      "state": "OPEN",
      "pill": "Unplaced",
      "unplaced": true
    }
  ],
  "snapshotRead": {
    "ageHours": 0,
    "latestFailure": null
  }
}
```

## Project board configuration

The optional `projectBoard` configuration tells Ready Room which GitHub Project to read and which fields supply lane, dispatch, waiting-on text, priority, and extra display values.
The board may belong to an organization or a user account; Ready Room resolves either through GitHub's `repositoryOwner` field and only reads its fields.
The roadmap maintainer owns the board's lane, dispatch, waiting-on, and priority fields; GitHub issues continue to own milestones, membership, and approval.
The default dispatch option names are `Ready`, `Owned`, `Waiting`, `Decision`, and `Tracker`.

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

Every field role is optional, and `extra` can be omitted or set to a list of board field names.
The older `lanes.source: "project_field"` configuration continues to work without a `projectBoard` block.
Ready Room remembers resolved field IDs in `snapshot.board.fieldIdsByProject` under the `owner:number` key so that a renamed field is reported by name rather than appearing empty.
An unknown or blank dispatch selection is `unclassified`, while a configured board field that does not exist raises its own gap.
When board priority is configured, lower numbers sort first, unranked Ready work follows in its own section, and ties are sorted by issue number without choosing a winner.
`show queue` prints the Unranked heading only when a priority field is configured.
Queue rows show dispatch as a status chip, and the page shows priority once without repeating it as a placement reason.
The page shows unassigned Ready work once under `Ready for any lane`; lane-specific Ready lists contain only work assigned to that lane.
For `ready-room next --lane NAME`, the lane's Ready list comes first and unassigned Ready work is the fallback, with each list ordered by priority.
The `queue move` and `queue confirm` commands refuse in this mode and direct the maintainer to edit the priority field on the board.
`ready-room note ISSUE --blocked TEXT` also refuses when the board already has waiting-on text for that issue, while `--next` remains available.

## Snapshot freshness

The snapshot remains version `1`; board facts are additive item fields documented in the [snapshot reference](snapshot.md).
When a read of issues, pull requests, or the board fails, the last good `snapshot.json` stays untouched and the local `snapshot.failure.json` records the attempt time, source, query, and error.
The page, `ready-room show`, `ready-room doctor`, and PDF report snapshot age and the latest failure until the next successful snapshot clears it.
The snapshot command still exits nonzero and names the failed query.

## State and safety

State defaults to `$XDG_DATA_HOME/starfleet-ai/ready-room` or `~/.local/share/starfleet-ai/ready-room`.
`READY_ROOM_HOME` sets the same state root as `--state`.
State must remain outside a Git repository.
`guide`, `doctor`, `check`, `show`, `briefing render`, strategy reads, and `decisions` do not create locks or state files.
Snapshot, note, briefing set, Queue changes, and strategy set write local state atomically.
The reader commands and page do not write to GitHub.
The `add`, `move`, `remove`, `plan`, `split`, `propose`, `baseline`, and `decide` commands are documented below.

## Checker gap codes


The checker can report `PR_UNATTRIBUTED`, `PR_UNTRUSTED_AUTHOR`, `MARKER_UNTRUSTED_AUTHOR`, `ENTRY_UNNUMBERED`, `ENTRY_DUPLICATE_ID`, `MILESTONE_NO_KIND`, `MILESTONE_CHARTER_EMPTY`, `NO_MILESTONES`, `MILESTONE_NO_LANE`, `MILESTONE_NO_ITEMS`, `ITEM_UNCONFIRMED`, `ITEM_APPROVED_UNPLACED`, `ITEM_INVESTIGATE_ONLY_UNPLACED`, `ASK_NO_ISSUE`, `ROUND_COMMENT_MALFORMED`, `SPLIT_TOOK_NO_ENTRIES`, `DEPENDENCY_CYCLE`, `QUEUE_ORDER_STALE`, `STRATEGY_MISSING`, `STRATEGY_GOAL_UNRANKED`, `STRATEGY_GOAL_FINISHED`, `STRATEGY_NAMES_CLOSED_MILESTONE`, `BOARD_FIELD_MISSING`, `BOARD_FIELD_RENAMED`, `BOARD_PRIORITY_UNRANKED`, and `BOARD_PRIORITY_TIE`.
`MARKER_UNTRUSTED_AUTHOR` means a Ready Room marker or fix-round comment was ignored because its author association was not trusted.
`PR_UNTRUSTED_AUTHOR` means an open pull request by an author outside the trusted associations was not attributed.
`PR_UNATTRIBUTED` means an attribution line names an item with numbered entries but omits the item list.
`ENTRY_UNNUMBERED` means an item mixes numbered entries with unnumbered checkboxes.
`BOARD_FIELD_MISSING` and `BOARD_FIELD_RENAMED` name a configured board field that is absent or renamed.
`BOARD_PRIORITY_UNRANKED` identifies open approved dispatchable work without a configured rank.
`BOARD_PRIORITY_TIE` identifies multiple dispatchable items sharing a priority number.

## Conversations

### `ready-room inbox --project NAME [--json]`

Prints operator messages on `sent` threads and marks seen only threads whose newest message was printed.
It retries once if another conversation write changes the revision while inbox output is being prepared.
Invalid project configuration, state errors, and write errors exit nonzero.
Using `--json` still marks the matching threads seen.

Human output:

```text
Ready Room inbox: 1 new message.
[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa] Map blocker
Please explain the map blocker.
```

The JSON output contains `project` and `messages`.
Each message contains `threadId`, `anchorLabel`, `messageId`, and `text`.

<!-- example: ready-room inbox --project trailhead --json -->
```json
{
  "project": "Trailhead",
  "messages": [
    {
      "threadId": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "anchorLabel": "Map blocker",
      "messageId": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "text": "Please explain the map blocker."
    }
  ]
}
```

### `ready-room reply THREAD - [--json]`

Reads the maintainer's message verbatim from standard input and appends it to the matching thread.
An open thread becomes `answered`.
A closed thread cannot be answered until an operator reopens it.
The command writes local conversation state and exits `0` when successful.
Unknown threads, invalid messages, and state errors exit nonzero.

Human output:

```text
Reply recorded on thread aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.
```

The JSON output contains `threadId`, `state`, and `revision`.

<!-- example: ready-room reply aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa - --json -->
```json
{
  "threadId": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "state": "answered",
  "revision": 1
}
```

### `ready-room threads --project NAME [--status STATE] [--json]`

Lists project conversations, optionally filtered by `--status` set to `sent`, `seen`, `answered`, or `closed`.
The command reads local state and exits `0` when successful.
Invalid project configuration, status values, and read errors exit nonzero.
Pass `--state DIR` separately to select the local state root.

Human output:

```text
Ready Room threads: 1 conversation.
[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa] seen - Map blocker
  operator: Please explain the map blocker.
```

The JSON output contains `project` and `threads`.
Each thread contains `id`, `anchor`, `messages`, `state`, `createdAt`, and `updatedAt`, plus optional `delivery` and `deliveryReason`.
Each anchor contains `kind`, `issue`, `entry`, and `label`.
Each message contains `id`, `author`, `text`, and `createdAt`.

<!-- example: ready-room threads --project trailhead --status seen --json -->
```json
{
  "project": "Trailhead",
  "threads": [
    {
      "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "anchor": {
        "kind": "blocker",
        "issue": 18,
        "entry": 2,
        "label": "Map blocker"
      },
      "messages": [
        {
          "id": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
          "author": "operator",
          "text": "Please explain the map blocker.",
          "createdAt": "2026-12-01T12:00:00.000Z"
        }
      ],
      "state": "seen",
      "createdAt": "2026-12-01T12:00:00.000Z",
      "updatedAt": "2026-12-01T12:00:00.000Z"
    }
  ]
}
```

## Decision requests

The operator can choose `Defer it` on an unacknowledged addition, enter a reason, and confirm once.
The page stores this defer request locally, notifies the maintainer, and never writes to GitHub.
The request remains stored when notification is not configured, fails, or times out.
The page shows `Requested: defer. Waiting for the roadmap maintainer.` and lets the operator withdraw the request.
Use `ready-room decisions --project trailhead` to list waiting defer requests, oldest first.
The list includes each request id, issue number and title, and reason.
Use `ready-room decide ID --project trailhead --dry-run` to print the exact GitHub calls without changing the request state.
Use `ready-room decide ID --project trailhead` to carry out one defer request.
On full success the request becomes `done`.
On failure the request becomes `failed` with a plain reason that states completed and unattempted calls, and the command exits nonzero.
Use `ready-room decide ID --project trailhead --fail REASON` to resolve the request without making GitHub calls.
Unknown and already resolved request ids are refused.
The doctor reports the number of waiting requests and the age of the oldest.

## GitHub write commands

The `add`, `move`, `remove`, `plan apply`, `split`, `propose`, `baseline`, `approve`, `park`, `decline`, `bring-back`, and `decide` commands write to the configured repository.
Each accepts `--dry-run` to print its call list without sending calls to GitHub.
Without `--dry-run`, each completed call is printed, and a failure reports completed and unrun calls.
Pass `--json` to return one document with `dryRun`, `calls`, and any applicable `failed`, `remaining`, `markerComment`, `openingMessage`, or `bodyEdit` fields.
In a real run, `calls` lists the calls that succeeded, while `failed` and `remaining` identify a partial result.
The configured repository is the only accepted target for issue numbers, `OWNER/REPOSITORY#N` references, and GitHub issue URLs.
Project config with `"readOnly": true` refuses every write command.

After discussing a proposal, the roadmap maintainer records the agreed outcome with one of these commands.
Each completed outcome is saved in `decisions.json` for the page to show until a refreshed snapshot moves the item.
The page never writes to GitHub; only the roadmap maintainer's outcome commands record proposal outcomes.
The `approve`, `park`, `decline`, and `bring-back` commands support `--dry-run` and `--json`.
Dry runs print the exact calls and do not change GitHub or local outcome records.
If a call fails, the command says which calls completed, which call failed, and which later calls were not attempted.

| Command | Arguments | Effect |
| --- | --- | --- |
| `ready-room add` | `ISSUE... --milestone N --scope fix\|investigate --ref TEXT [--parent N] [--dry-run] [--json]` | Approves each issue, attaches it under the selected issue when needed, and writes its approval marker. |
| `ready-room add` | `ISSUE... --blocker-fix --blocks N [--dry-run] [--json]` | Adds the blocker-fix label and attaches each issue under the item it blocks. |
| `ready-room move` | `ISSUE... (--milestone N \| --parent N) [--dry-run] [--json]` | Moves each item and keeps its own sub-issues attached. |
| `ready-room remove` | `ISSUE... [--dry-run] [--json]` | Detaches each item from its parent and removes its `ready-room:` labels. |
| `ready-room plan start` | `--project NAME --out FILE [--json]` | Writes a starting plan from current board rows and labelled issues. |
| `ready-room plan preview` | `--project NAME --file FILE [--json]` | Reports all planned changes and validation errors without writes. |
| `ready-room plan page` | `--project NAME --file FILE [--port N] [--json]` | Opens the roadmap page with the clean plan simulated in memory; comments are saved in the ordinary conversation store. |
| `ready-room plan apply` | `--project NAME --file FILE [--json]` | Applies a clean preview and verifies each issue by reading it back. |
| `ready-room split` | `PARENT --into CHILD --entries N,N [--dry-run] [--json]` | Attaches the child, labels it approved, writes a split marker, and prints the body edit for the parent. |
| `ready-room propose` | `ISSUE --suggest MILESTONE [--message TEXT \| -] [--dry-run] [--json]` | Labels an issue proposed and returns the opening message for its caller to store. |
| `ready-room baseline` | `MILESTONE [--dry-run] [--json]` | Writes a marker with the current derived entry total and date. |
| `ready-room approve` | `ISSUE --milestone N --project NAME [--dry-run] [--json]` | Approves a proposal into the selected milestone and records the outcome. |
| `ready-room park` | `ISSUE --until N\|planning --project NAME [--dry-run] [--json]` | Parks a proposal until the selected milestone or the next planning and records the outcome. |
| `ready-room decline` | `ISSUE --project NAME [--dry-run] [--json]` | Marks a proposal as not for this roadmap and records the outcome. |
| `ready-room bring-back` | `ISSUE --project NAME [--dry-run] [--json]` | Brings a parked issue back as a proposal and records the outcome. |
| `ready-room decide` | `ID --project NAME [--dry-run] [--json]` | Carries out a waiting defer request and records its result. |

Write commands exit `0` when all calls succeed and nonzero when validation, a GitHub call, or a readback check fails.
The `add`, `move`, and `remove` commands accept several issues in one run.
Plan apply processes every decided row in the plan.
For those commands, JSON reports each issue's calls, readback, and status, plus `ran`, `failed`, and `notAttempted` fields.
An already completed placement is reported as `already done` and makes no calls.
Dry runs show every planned call for every issue and send no GitHub writes.
Move and remove refuse milestone issues.
Remove leaves the issue open, preserves its non-Ready-Room labels and child links, and never touches the board.
The `plan start` command writes one JSON file outside Git and marks every row undecided.
The `plan preview` command exits nonzero when it finds missing issues or milestones, non-milestone milestone targets, conflicts, or other invalid planned records.
The `plan page` command uses the same plan validation and stops with the preview errors before it starts a server.
When the plan is clean, it applies the preview operations to an in-memory copy of the GitHub read and runs the same snapshot derivation used by `snapshot`.
The page does not change the saved snapshot or Queue, and comments are saved in the project's ordinary `threads.json` conversation store.
A plan-page comment records `origin.kind: "plan-preview"` and the plan file name, then uses the configured `maintainer.notify` command and appears in `ready-room inbox` with that origin.
A thread anchored to an item remains attached when the plan is applied and a real snapshot includes the item.
If the item remains unplaced, the conversation stays available from the Conversations list and the Proposed view; if it never appears in a snapshot, it remains available from the Conversations list.
The server accepts conversation actions only and refuses acknowledgement, defer, decision response, proposal outcome, and refresh requests.
The banner says that comments go to the maintainer and nothing is sent to GitHub, and names the plan file with decided, undecided, and omitted counts.
The banner and undecided list are included when the page is printed or saved as a PDF, with no other PDF content change.
Closed issues and closed targets appear in the report for information and do not make preview fail.
The `plan apply` command stops at the first failed call, reports what ran and what was not attempted, and can be rerun to continue from live state.
Parent placements may be decided in the same plan as their children, in any row order; preview resolves the planned hierarchy and apply places each parent before its children.
An existing sub-issue link to the planned parent is kept without another attach call.

### Membership plan format

The plan is one UTF-8 JSON file stored outside every Git repository.
Its `project` and `repo` must match the configured Ready Room project.
The `issues` array contains one record per issue with `number` and `decision`.
Use `decision: null` for an undecided row.
An approved decision needs exactly one of `milestone` or `parent`, plus `scope` set to `fix` or `investigate` and a non-empty `ref`.
An investigate-only decision needs exactly one of `milestone` or `parent` and a non-empty `ref`.
A proposed decision may include `suggestedMilestone`.
The `omitted` array lists issues to leave off the roadmap, each with a positive issue `number` and a reason.
Board membership alone never supplies a decision.
The starting plan also includes read-only title, labels, parent, milestone, and board facts for each row.

This complete Trailhead plan shows each decision type and an omitted issue:

```json
{
  "version": 1,
  "project": "Trailhead",
  "repo": "example-org/trailhead",
  "issues": [
    {
      "number": 41,
      "decision": {
        "kind": "approved",
        "milestone": 7,
        "scope": "fix",
        "ref": "Roadmap intake"
      }
    },
    {
      "number": 42,
      "decision": {
        "kind": "approved",
        "parent": 7,
        "scope": "investigate",
        "ref": "Roadmap intake"
      }
    },
    {
      "number": 43,
      "decision": {
        "kind": "investigate-only",
        "milestone": 7,
        "ref": "Roadmap intake"
      }
    },
    {
      "number": 44,
      "decision": {
        "kind": "proposed",
        "suggestedMilestone": 7
      }
    },
    {
      "number": 45,
      "decision": null
    }
  ],
  "omitted": [
    {
      "number": 46,
      "reason": "Outside the agreed Trailhead roadmap."
    }
  ]
}
```

Create, review, and apply a plan with:

```sh
ready-room plan start --project trailhead --out "$XDG_CONFIG_HOME/trailhead-plan.json"
ready-room plan preview --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"
ready-room plan page --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"
ready-room plan apply --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"
```

The starting plan includes all configured board rows and every issue with a `ready-room:` label.
It does not approve or place any row, including a row present on the board.
Preview reports undecided rows, board issues absent from the plan, missing issues, closed issues and targets, parent and child links it will keep, parent conflicts, every planned call, and all errors.
An existing issue used as a milestone target must carry the configured milestone label, while a missing milestone issue is reported as missing.
Closed issues with decisions are previewed like other issues, and closed milestone targets may still hold items.
The plan must name existing milestone issues because milestone issue creation remains manual.
An omitted row removes membership but leaves the issue open, keeps its other labels and child links, and does not write to the board.
Malformed JSON or fields are refused with the line number and reason.

The CLI JSON example previews one approved Trailhead placement:

<!-- example: ready-room plan preview --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json" --json -->
```json
{
  "project": "Trailhead",
  "dryRun": true,
  "alreadyPlanned": [],
  "calls": [
    {
      "issue": 41,
      "kind": "approved",
      "statusLabel": "ready-room:approved",
      "scope": "fix",
      "ref": "Roadmap intake",
      "milestone": 7,
      "parent": 7,
      "keptParent": null,
      "calls": [
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/labels",
          "body": {
            "name": "ready-room:approved",
            "color": "ededed"
          }
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/41/labels",
          "body": {
            "labels": [
              "ready-room:approved"
            ]
          }
        },
        {
          "method": "GET",
          "path": "/repos/example-org/trailhead/issues/41"
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/7/sub_issues",
          "body": {
            "sub_issue_id": {
              "issueNumber": 41
            },
            "replace_parent": false
          }
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/41/comments",
          "body": {
            "body": "ready-room: approved\nby: Roadmap operator\non: 2026-12-01\nscope: fix\nref: Roadmap intake"
          }
        }
      ]
    }
  ],
  "boardUnmentioned": [],
  "missing": [],
  "closed": [],
  "keptLinks": [],
  "keptChildLinks": [],
  "parentConflicts": [],
  "undecided": [],
  "undecidedIssues": [],
  "errors": []
}
```

An add preview looks like this in human output:

```text
Dry run: no GitHub writes made.
POST /repos/example-org/trailhead/labels
{
  "name": "ready-room:approved",
  "color": "ededed"
}
```

The proposed-item preview is produced by the write command against the Trailhead project config:

<!-- example: ready-room propose 997 --suggest 1 --message "Review this Trailhead item." --project trailhead --dry-run --json -->
```json
{
  "dryRun": true,
  "calls": [
    {
      "method": "POST",
      "path": "/repos/example-org/trailhead/labels",
      "body": {
        "name": "ready-room:proposed",
        "color": "ededed"
      }
    },
    {
      "method": "POST",
      "path": "/repos/example-org/trailhead/issues/997/labels",
      "body": {
        "labels": [
          "ready-room:proposed"
        ]
      }
    }
  ],
  "openingMessage": "Review this Trailhead item."
}
```

The batch add preview reads each issue and lists all calls for both issues:

<!-- example: ready-room add 999 1000 --milestone 1 --scope fix --ref "Roadmap intake" --project trailhead --dry-run --json -->
```json
{
  "dryRun": true,
  "issues": [
    {
      "number": 999,
      "status": "planned",
      "calls": [
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/labels",
          "body": {
            "name": "ready-room:approved",
            "color": "ededed"
          }
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/999/labels",
          "body": {
            "labels": [
              "ready-room:approved"
            ]
          }
        },
        {
          "method": "GET",
          "path": "/repos/example-org/trailhead/issues/999"
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/1/sub_issues",
          "body": {
            "sub_issue_id": {
              "issueNumber": 999
            },
            "replace_parent": false
          }
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/999/comments",
          "body": {
            "body": "ready-room: approved\nby: Roadmap operator\non: 2026-12-01\nscope: fix\nref: Roadmap intake"
          }
        }
      ]
    },
    {
      "number": 1000,
      "status": "planned",
      "calls": [
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/labels",
          "body": {
            "name": "ready-room:approved",
            "color": "ededed"
          }
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/1000/labels",
          "body": {
            "labels": [
              "ready-room:approved"
            ]
          }
        },
        {
          "method": "GET",
          "path": "/repos/example-org/trailhead/issues/1000"
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/1/sub_issues",
          "body": {
            "sub_issue_id": {
              "issueNumber": 1000
            },
            "replace_parent": false
          }
        },
        {
          "method": "POST",
          "path": "/repos/example-org/trailhead/issues/1000/comments",
          "body": {
            "body": "ready-room: approved\nby: Roadmap operator\non: 2026-12-01\nscope: fix\nref: Roadmap intake"
          }
        }
      ]
    }
  ],
  "ran": [],
  "failed": null,
  "notAttempted": []
}
```

The split preview includes the parent body lines for the caller to strike:

<!-- example: ready-room split 18 --into 998 --entries 13,14 --project trailhead --dry-run --json -->
```json
{
  "dryRun": true,
  "calls": [
    {
      "method": "POST",
      "path": "/repos/example-org/trailhead/labels",
      "body": {
        "name": "ready-room:approved",
        "color": "ededed"
      }
    },
    {
      "method": "GET",
      "path": "/repos/example-org/trailhead/issues/998"
    },
    {
      "method": "POST",
      "path": "/repos/example-org/trailhead/issues/18/sub_issues",
      "body": {
        "sub_issue_id": {
          "issueNumber": 998
        },
        "replace_parent": false
      }
    },
    {
      "method": "POST",
      "path": "/repos/example-org/trailhead/issues/998/labels",
      "body": {
        "labels": [
          "ready-room:approved"
        ]
      }
    },
    {
      "method": "POST",
      "path": "/repos/example-org/trailhead/issues/998/comments",
      "body": {
        "body": "ready-room: split from #18, entries 13, 14"
      }
    }
  ],
  "markerComment": "ready-room: split from #18, entries 13, 14",
  "bodyEdit": {
    "parent": 18,
    "lines": [
      "- [ ] 13. ~~Land the queued route update~~",
      "- [ ] 14. ~~Publish the route preview~~"
    ]
  }
}
```

The baseline preview uses the saved Trailhead milestone total:

<!-- example: ready-room baseline 1 --project trailhead --dry-run --json -->
```json
{
  "dryRun": true,
  "calls": [
    {
      "method": "POST",
      "path": "/repos/example-org/trailhead/issues/1/comments",
      "body": {
        "body": "ready-room: baseline 16 entries on 2026-12-01"
      }
    }
  ],
  "markerComment": "ready-room: baseline 16 entries on 2026-12-01"
}
```

## Serve the interactive page

`ready-room serve --project trailhead [--port N]` starts the local roadmap page for an initialized project.
The server binds to `127.0.0.1` and chooses an available port when `--port` is omitted.
It prints a one-time URL with a random per-start credential and holds a project lock until stopped with Ctrl-C.
The command reads the saved snapshot and local state without contacting GitHub for page decisions.
An explicit `POST /api/refresh` runs a fresh snapshot and is limited to one request every 60 seconds.
The command does not accept `--json` and stays in the foreground until stopped.
It exits successfully after Ctrl-C and nonzero if it cannot load the project or bind its local port.
The operator can read the Map, Queue, and Proposed views, comment on an anchored detail, reply to conversations, close conversations, and acknowledge additions.
The page shows message delivery as Sent, Seen, Answered, or Not delivered with the reason and a Send again action when notification delivery fails.
Each proposed item keeps its conversation open with a reply box.
A proposal without messages says `No message yet. Write the first one.` above the reply box.
Each parked item says what it is waiting for and has a Comment control that opens its conversation.
After agreeing on an outcome in conversation, the roadmap maintainer records it with `ready-room approve`, `ready-room park`, `ready-room decline`, or `ready-room bring-back`.
The page shows that recorded outcome until a refreshed snapshot moves the item.
The page never writes to GitHub; only the roadmap maintainer's outcome commands record proposal outcomes.
On an unacknowledged addition, `Defer it` asks for a reason and presents one confirmation.
The page shows `Requested: defer. Waiting for the roadmap maintainer.` with Withdraw while the request waits.
The maintainer receives defer requests through the configured `maintainer.notify` command, lists them with `ready-room decisions`, and carries one out with `ready-room decide`.
The `readOnly` setting refuses defer requests and GitHub write commands.
The maintainer receives page comments through the configured notification command and reviews or answers them with `ready-room inbox` and `ready-room reply`.
The orchestrator continues to inspect and register work with the documented GitHub contract and commands.
See [page actions](page-actions.md) for HTTP routes, request bodies, response shapes, and server guards.

Example human output:

```text
Ready Room is running at http://127.0.0.1:<port>/?key=<one-time-credential>
```


## Export a PDF

Run `ready-room pdf --project trailhead [--out FILE] [--browser PATH] [--json]` to print the saved roadmap page as a multi-page PDF.
The command reads the saved snapshot and state files without contacting GitHub or refreshing the snapshot.
It opens a local print page that inlines authenticated state and draws synchronously before Chrome prints.
The briefing, Map, Queue, and Proposed views use one print scale, with each page sized to its view and the same 10 mm margin.
Wide Maps use wider pages, and tall views continue on pages of the same width between cards or rows without shrinking content.
Pages stay under 199 inches in either direction.
The browser selection order is `--browser PATH`, `READY_ROOM_BROWSER`, `pdf.browser` in `config.json`, then standard application paths for Google Chrome, Chromium, Microsoft Edge, and Brave Browser.
Set `pdf.browser` to a browser executable path when the standard application paths do not fit the installation.
The default output is `exports/ready-room-trailhead-<timestamp>.pdf` inside the project state directory, with the configured time zone or local time used for the timestamp.
After a default export, only the three newest matching PDF files are kept.
Pass `--out FILE` to choose an absolute output path or a path relative to the current directory, and to skip export pruning.
The command verifies that the PDF document title is exactly `Ready Room roadmap` before keeping the export.
It prints the absolute PDF path as its only standard output line, or prints a JSON object with `path`, `bytes`, `takenAt`, and `project` when `--json` is used.
The PDF contains private roadmap information, so handle it like other private project state.
The browser executable can also be checked without launching it with `ready-room doctor --project trailhead`.

Example JSON output uses the Trailhead fixture snapshot:

<!-- example: ready-room pdf --project trailhead --json -->
```json
{
  "path": "<absolute path to PDF>",
  "bytes": 1200,
  "takenAt": "2026-12-01T22:00:00.000Z",
  "project": "Trailhead"
}
```
