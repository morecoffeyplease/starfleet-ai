# Ready Room guide

Ready Room reads GitHub roadmap issues, derives a consistent snapshot, and checks the roadmap contract.
The reader commands and page do not write to GitHub.
The page is for reading the roadmap, commenting, acknowledging additions, and asking the roadmap maintainer to defer one.
For proposal outcomes, the page never writes to GitHub; only the roadmap maintainer's outcome commands do.
The explicit `add`, `move`, `remove`, `plan apply`, `split`, `propose`, `baseline`, `approve`, `park`, `decline`, `bring-back`, and `decide` commands can write approved changes.
Print this guide with `ready-room guide --print` without GitHub login, project state, locks, or writes.
To set up a project from nothing, follow [setup](docs/setup.md) in order.
To keep a roadmap current, including what the maintainer may decide alone, follow [maintenance](docs/maintenance.md).

## Prerequisites and reuse

Use Node.js 22 or newer, Git, GitHub CLI, and an existing authenticated GitHub CLI account for commands that read GitHub.
Reuse an existing installation and project configuration when they are available.
Keep Ready Room state outside Git repositories.

If the command is not installed, use the source checkout:

```sh
npm --prefix apps/ready-room run verify
node apps/ready-room/install.mjs
```

Installation does not log in to GitHub, start a service, or change project settings.
No CMUX registration, session enrollment, or shared worker applies to this local reader.

## Operator

Own the prioritization strategy wording and approve changes to it.
Use the local roadmap page to read the roadmap, discuss proposals and anchored details, reply to conversations, acknowledge additions, and ask to defer an unacknowledged addition.
On a proposed item, write comments in its always-open conversation and use the reply box to respond.
After agreeing on a proposal outcome in conversation, the roadmap maintainer records it with `ready-room approve`, `ready-room park`, `ready-room decline`, or `ready-room bring-back`.
The page stores comments, acknowledgements, and defer requests locally and never writes to GitHub.
Use `ready-room decisions --project trailhead` to review defer requests and `ready-room decide ID --project trailhead` to carry one out.
The strategy lives in local state, outside Git, and has an ordered goal list and a Direction paragraph.
Read the current prioritization strategy and its local path with:

```sh
ready-room strategy show --project trailhead
ready-room strategy path --project trailhead
```

Review a proposed strategy file before approving the maintainer to set it with `ready-room strategy set --project trailhead --file "$XDG_CONFIG_HOME/trailhead-priorities.md" --approved-by "Trailhead operator"`.
The previous strategy file is retained as `prioritization-strategy.prev.md`.

Read a saved roadmap without contacting GitHub:

```sh
ready-room show --project trailhead
ready-room show --project trailhead queue
ready-room show --project trailhead strategy
ready-room show --project trailhead milestone 1
ready-room show --project trailhead item 37
ready-room show --project trailhead unplaced
```

The local snapshot records what the reader observed at its timestamp.
It does not prove that a GitHub user, pull request reviewer, or notification recipient observed anything.
`show unplaced` lists approval-labelled issues that have no milestone ancestor.

## Maintainer

Initialize a local project configuration, then review the generated defaults:

```sh
ready-room init --project trailhead --repo example-org/trailhead
ready-room doctor --project trailhead
```

Configure the default branch, integration branches, lane source, lane order, review rule, watch thresholds, and optional asks or notification commands in `config.json`.
The watch settings include `strategySlack`, which defaults to two available higher-priority To do items.
Use the doctor to inspect installation, GitHub login, config validity, snapshot age, prioritization strategy, briefing age, configured commands, and waiting decision requests.
The doctor does not send a notification or run the asks command.

The roadmap maintainer edits the GitHub Project board, which holds lane, dispatch, waiting-on text, and optional numeric priority for each item.
GitHub issues continue to hold milestones, issue membership, approval labels, and blockers.
Ready Room reads the board on every snapshot and never writes to it.
Set `projectBoard.owner`, `projectBoard.number`, and any optional `projectBoard.fields.lane`, `dispatch`, `waitingOn`, `priority`, or `extra` names in the local project configuration.
The owner can be an organization or user account, and Ready Room resolves either through GitHub's `repositoryOwner` field.
Default dispatch options are Ready, Owned, Waiting, Decision, and Tracker.
The existing `lanes.source: "project_field"` configuration remains supported unchanged.
Ready Room saves resolved field IDs in `snapshot.board.fieldIdsByProject` so a renamed field is reported by name rather than read as empty.
See the [CLI reference](docs/cli.md) for a complete config example and the [snapshot reference](docs/snapshot.md) for the stored shape.

### Hourly routine

Refresh the roadmap and propose stored Queue positions:

```sh
ready-room snapshot --project trailhead
```

Read `changes`, `watch`, and `gaps` in the saved `snapshot.json` before choosing the next action.
Check the current Queue and prioritization strategy with:

```sh
ready-room show --project trailhead queue
ready-room show --project trailhead strategy
ready-room strategy show --project trailhead
```

Record an issue's next step and optional blocker wording with `ready-room note 37 --project trailhead --next "Review the route map" --blocked "Waiting for the sample route"`.
Confirm a proposed place with `ready-room queue confirm 37 --project trailhead` or move an item with `ready-room queue move 37 --project trailhead --last --reason "Keep the route map first"`.
These local Queue commands are available when no board priority field is configured; otherwise edit the priority number on the board.
Find the next item for a lane with `ready-room next --project trailhead --lane "Release path"`.
For a named lane, Ready Room checks that lane's Ready work first, then unassigned Ready work, with each list ordered by board priority.
Set the three briefing sections and save the current snapshot as the comparison point with `ready-room briefing set --project trailhead --progress "Mapped the route" --focus "Review issue 37" --scope "No scope changes."`.
Render the complete briefing with `ready-room briefing render --project trailhead`.

Refresh and check the roadmap when a GitHub change needs a fresh read:

```sh
ready-room snapshot --project trailhead
ready-room check --project trailhead
ready-room check --project trailhead --json
ready-room show --project trailhead item 37
```

Snapshot reads GitHub and saves `snapshot.json`, preserving the previous snapshot as `snapshot.prev.json`.
It also writes reconciled Queue order to `queue.json`.
When a snapshot read fails, it preserves the last good snapshot and records the failed source, query, time, and message in `snapshot.failure.json`.
The page, CLI, doctor, and PDF show the saved snapshot's age and latest failed read until the next successful snapshot clears that record.
Check performs a fresh read, reports gaps and proposed Queue positions, and writes nothing.
Exit code `0` means no contract gaps were found, and exit code `3` means one or more gaps were found.
Bare pull request cross-references remain visible as mentions without delivery credit, and plain checklists appear as hints without changing item progress.
An explicit attribution to an item with numbered entries still requires an item list, and mixed numbered and unnumbered checkboxes still raise gaps.
When no milestone issue exists, check prints one sentence asking the maintainer to add the `ready-room:milestone` label.
An error reading GitHub exits nonzero and names the failed query when applicable.
Approved and investigate-only items without a milestone ancestor appear in the snapshot's Unplaced list and raise `ITEM_APPROVED_UNPLACED` or `ITEM_INVESTIGATE_ONLY_UNPLACED`.
Proposed items without a milestone stay in Proposed and say `Not yet placed`, while parked items stay in the parked list.
Unplaced issues do not enter the Queue, lane lists, or `ready-room next`.

## Orchestrator

Before registering work, read the [GitHub contract](docs/contract.md) and use its labels, issue hierarchy, entry syntax, and pull request attribution.
Use GitHub as the source of work and use Ready Room to inspect the derived view.
Run `ready-room check --project trailhead` after a roadmap change and report gap codes without copying private issue text into a handoff.
The operator and maintainer discuss proposal outcomes in the page conversation before the maintainer records the agreed outcome with the maintainer commands below.
Agents continue to register work through the documented contract and commands.

Use the reviewed membership commands after the operator and roadmap maintainer agree on each issue and its placement.
Batch approved issues with `ready-room add ISSUE... --milestone N --scope fix|investigate --ref TEXT [--parent N] --project trailhead` or use `ready-room add ISSUE... --blocker-fix --blocks N --project trailhead` for a blocker fix.
Move an existing approved item with `ready-room move ISSUE... --milestone N --project trailhead` or `ready-room move ISSUE... --parent N --project trailhead`.
Remove membership with `ready-room remove ISSUE... --project trailhead`, which leaves the issue open with its other labels and sub-issues.
Pass `--dry-run` to add, move, or remove to preview every call for every issue.
Use `ready-room plan start --project trailhead --out "$XDG_CONFIG_HOME/trailhead-plan.json"` to write an undecided plan from current board rows and labelled issues.
Board rows do not approve a placement.
Edit the plan, review `ready-room plan preview --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"`, and run `ready-room plan apply --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"` only after the preview is error-free.
Run `ready-room plan page --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"` to inspect the clean plan on the ordinary roadmap page before applying it.
The command simulates the plan in memory and does not change the saved snapshot or Queue.
The banner says comments go to the maintainer and nothing is sent to GitHub, and it shows the plan file and decided, undecided, and omitted counts.
Comment mode works on the planned roadmap, strategy, briefing, and issues with no decision yet.
Comments use the ordinary conversation store and notification command, and `ready-room inbox` identifies the plan file.
A comment stays attached to its issue after apply and the next real snapshot; if the issue remains unplaced, it stays available from Conversations or the Proposed view, and if it never appears in a snapshot, it stays available from Conversations.
Acknowledgements, deferrals, decision responses, proposal outcome actions, and refreshes are unavailable on the preview page and refused by its server.
The printed PDF keeps its existing content apart from the banner wording.
Plan files must stay outside Git repositories, and milestone issue creation remains manual.
See the [CLI reference](docs/cli.md) for the complete Trailhead plan format and tested JSON examples.

## Read-only diagnostics

Use `ready-room doctor --project trailhead --json` for a structured local setup report.
The report distinguishes a configured command from observed GitHub or notification delivery.
It includes the age of the current snapshot and briefing, and whether a prioritization strategy exists.
If a check is unknown, follow its `next` instruction.
Neither `guide --print` nor `doctor` creates state, takes a lock, starts a service, or writes to GitHub.

See the adjacent [README](README.md), [CLI reference](docs/cli.md), [contract](docs/contract.md), and [snapshot guide](docs/snapshot.md) for the complete behavior and schema.


## Conversations and acknowledgement

Use Ready Room to inspect the saved Trailhead roadmap, discuss an anchored roadmap detail, or answer an operator comment.
Conversation messages are untrusted text and are stored verbatim.
Conversation and acknowledgement files are local state outside Git repositories.

### Operator

Read a saved roadmap with `ready-room show --project trailhead`, or use the local page to browse the Map, Queue, Proposed items, and parked items.
Use the page to start comments, acknowledge additions, and defer unacknowledged additions.

### Maintainer

Initialize or inspect the project, refresh its snapshot, and check the roadmap contract with the maintainer commands above.
Run `ready-room inbox --project trailhead` to print sent operator messages and mark their threads seen.
The `--json` option also marks those threads seen.
Reply by piping the response into `ready-room reply THREAD -`.
List conversations with `ready-room threads --project trailhead`, optionally adding `--status sent`, `--status seen`, `--status answered`, or `--status closed`.
Configure `maintainer.notify` in the project config to enable notifications from the page integration.
A configured command is not proof that a notification was delivered.
Failed or timed out notification attempts keep the operator message and record a delivery reason on its thread.

## Decision requests

The operator can choose `Defer it` on an unacknowledged addition and confirm once.
The page stores this defer request in `decisions.json` and notifies the roadmap maintainer through the configured notification command.
The request remains stored when notification is missing, fails, or times out.
The page shows `Requested: defer. Waiting for the roadmap maintainer.` and lets the operator withdraw the request or resend an undelivered notification.
Use `ready-room decisions --project trailhead` to list waiting defer requests, oldest first.
Use `ready-room decide ID --project trailhead --dry-run` to inspect the exact GitHub calls without changing the request.
Use `ready-room decide ID --project trailhead` to carry out one defer request through the existing write executor.
Use `ready-room decide ID --project trailhead --fail "The request needs more detail"` to decline to carry it out.
The command marks a fully completed request Done and records partial failures with a plain account of completed and unattempted calls.
The doctor reports how many requests are waiting and how old the oldest one is.
The page never writes to GitHub; the maintainer's `decide` command carries out defer requests in GitHub.

### Orchestrator

Read the [GitHub contract](docs/contract.md), then use `ready-room show --project trailhead` and `ready-room check --project trailhead` to inspect the roadmap.
Report contract gap codes without copying private issue text into a handoff.

## GitHub write commands

Use `ready-room add ISSUE --milestone N --scope fix --ref TEXT --project trailhead --dry-run` to inspect calls before registering approved work.
Use `ready-room add ISSUE --blocker-fix --blocks N --project trailhead --dry-run` for the blocker exception, and attach the new issue under the item it blocks.
Use `ready-room split PARENT --into CHILD --entries 3,4 --project trailhead --dry-run` when checklist entries need their own issue.
Use `ready-room propose ISSUE --suggest MILESTONE --message TEXT --project trailhead --dry-run` to label a candidate and return an opening message for the caller to store.
Use `ready-room baseline MILESTONE --project trailhead --dry-run` to preview a milestone baseline marker.
The `add`, `split`, `propose`, and `baseline` commands write to GitHub only when `--dry-run` is omitted and the project config does not set `readOnly` to true.
The orchestrator registers approved work with `add`, while the maintainer uses `propose` and `baseline`.
Splitting an issue needs the operator's agreement first; `split` records a split that was agreed.
After discussing a proposal, the maintainer records the agreed outcome with one of these commands:

```sh
ready-room approve ISSUE --milestone N --project trailhead [--dry-run] [--json]
ready-room park ISSUE --until N|planning --project trailhead [--dry-run] [--json]
ready-room decline ISSUE --project trailhead [--dry-run] [--json]
ready-room bring-back ISSUE --project trailhead [--dry-run] [--json]
```

These maintainer commands use the existing GitHub write functions and executor, print changes as they succeed, and save an outcome for the page until its next snapshot moves the item.
They write to GitHub only when `--dry-run` is omitted and the project config does not set `readOnly` to true.

## Interactive roadmap page

Start the page for an initialized project with `ready-room serve --project trailhead`.
Pass `--port N` to choose a local port, or omit it to let the system select an available port.
Open the one-time local URL printed by the command in a browser on the same computer.
Keep that URL local because it contains the random credential for the running server.
The server reads the saved snapshot and local state files, and it stops when you press Ctrl-C.
While any text entry has text or focus, a dialog, popover, or confirmation is open, or an action error is visible, a server update waits and the page shows `Roadmap updated.` with `Refresh`.
Refresh applies the held update while preserving text in every text entry, and the page applies it automatically when none of those conditions remain.
The page shows the briefing and attention items above the Map, Queue, and Proposed views.
Select a milestone on the Map to see its charter and item details.
Map gate, workstream, and stretch cards list their issues with status marks and links, ordered with unfinished work first in Queue order and finished work last.
With board priority configured, Queue, Map issue lists, and `ready-room show queue` follow ascending board priority, with unranked Ready work shown after ranked work.
Tied issues are shown in stable issue-number order without marking one as the winner.
Lane cards separate Owned current work from Ready work assigned to that lane, and unassigned Ready work appears once under `Ready for any lane`.
Closed, parked, and proposed items do not expect dispatch marks, while open unclassified items stay visible without being offered.
Queue rows show dispatch as a status chip and show priority, extra board fields, and waiting-on text in their details.
Waiting-on text is an explanation only; only GitHub blocked-by links and pull-request blockers mark blocked work.
Map issue lists, item details, and Queue rows show plain checklist hints, while item details show cross-referenced pull requests separately from attributed entry pull requests.
Cards show up to eight issues and expand in place to show the rest, while the PDF always includes the full list.
Issue and pull request references link to their GitHub records across the Map, drill-in, Queue, attention, watch list, lanes, conversations, proposals, parked items, and blocker or wait text.
Outside Comment mode, these links open GitHub in a new tab without opening the drill-in; in Comment mode, clicking one starts a comment on that item without navigating.
Choose Comment on anything to hover-highlight and comment on milestones, Queue rows, drill-in items and entries, blocker or next-step lines, lanes, watch cards, strategy, briefing sections, proposals, and issues with no decision yet.
Open the message-count badge on an anchored element to read or reply to its thread, or choose Conversations in the header to open or close threads.
Ask about this starts a conversation from an attention card while Browse mode is active.
The maintainer reviews operator messages with `ready-room inbox --project trailhead` and replies with `ready-room reply THREAD -`.
The page reports operator message delivery as Sent, Seen, Answered, or Not delivered with its reason, and the operator can send an undelivered notification again.
Use Acknowledge on a blocker-fix card or entry, and Acknowledge all on the new-items card, to clear new markers.
Each proposed item keeps its conversation open and shows a reply box; an item with no messages says `No message yet. Write the first one.`.
Each parked item says what it is waiting for, and its Comment control opens the conversation.
The maintainer records an agreed proposal outcome with `approve`, `park`, `decline`, or `bring-back`.
For an unacknowledged addition, `Defer it` asks for a reason and presents one confirmation.
The page shows `Requested: defer. Waiting for the roadmap maintainer.` with Withdraw while that request waits.
The page never writes to GitHub; only the maintainer's outcome commands do.
The `readOnly` setting refuses defer requests and GitHub write commands.
The maintainer receives comments through the inbox, and the orchestrator continues to register work through the documented GitHub contract and commands.
Use `ready-room snapshot --project trailhead` to refresh the saved snapshot before starting the page.
A `print=1` page load draws the briefing, Map, Queue, and Proposed views synchronously from the authenticated state.

## PDF export

Run `ready-room pdf --project trailhead` to print the saved page as a multi-page PDF.
The command reads local state and does not contact GitHub or refresh the snapshot.
The print page draws its inlined state before the browser prints, and the command checks that the PDF title confirms a complete draw.
Text and cards keep one physical scale across views, with each page sized to its view and the same 10 mm margin.
Wide Maps use wider pages, and tall views continue between cards or rows without shrinking content.
The PDF includes every issue listed on each Map card, with working GitHub links.
Pages stay under 199 inches in either direction.
Choose a browser with `--browser PATH`, `READY_ROOM_BROWSER`, or the optional `pdf.browser` path in `config.json`.
Run `ready-room doctor --project trailhead` to inspect browser availability without launching it.
The PDF contains private roadmap information, so share it only through the usual private channel.
