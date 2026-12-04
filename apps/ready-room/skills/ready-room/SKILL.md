# Ready Room skill

Use Ready Room to inspect a configured GitHub roadmap, check its contract, manage local maintainer state, handle conversations, or register approved work.
Reuse the existing installation, project config, and local state when available.
Keep state outside Git repositories.

## Setup

Use Node.js 22 or newer and GitHub CLI for commands that read GitHub.
If the command is not installed, run `npm --prefix apps/ready-room run verify` and `node apps/ready-room/install.mjs`.
Print the installed guide with `ready-room guide --print`.
For a new project, follow [setup](../../docs/setup.md) in order.
For every later update, and for what the maintainer may decide without asking, follow [maintenance](../../docs/maintenance.md).

## Operator

Read the saved Trailhead roadmap with `ready-room show --project trailhead`, adding `queue`, `strategy`, `milestone N`, `item N`, or `unplaced` when useful.
Read conversations through `ready-room threads --project trailhead [--status STATE]`.
Conversation and acknowledgement state is revision checked and stored outside Git repositories.
Use `ready-room serve --project trailhead` for the local roadmap page, and `ready-room pdf --project trailhead` for a PDF of the saved briefing, Map, Queue, Unplaced, and Proposed views with each page sized to its view.
Use `ready-room plan page --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"` to see a clean plan on the same page before applying it.
The command reads GitHub, simulates the result in memory, and does not change the saved snapshot or Queue.
Comments made on the plan page are saved in the ordinary conversation store and sent through the configured maintainer notification command; `ready-room inbox` shows the plan file origin.
After apply and a real snapshot, an item comment stays attached to that issue; an unplaced item remains available from Conversations or Proposed, and an issue absent from later snapshots remains available from Conversations.
Use Comment on anything to comment on a milestone, Queue row, drill-in item or entry, blocker or next step, lane, watch item, strategy, briefing section, proposal, or issue with no decision yet.
Open a conversation badge to read its messages, reply, or close it, and use the header's Conversations list to open a thread on its item or close all open threads.
Use Acknowledge on a blocker fix or entry, or Acknowledge all on the new-items card, to clear new markers.
Map issue lists, item details, and Queue rows show plain checklist hints, while item details show cross-referenced pull requests separately from attributed entry pull requests.
Queue rows show dispatch as a status chip, with priority, extra board fields, and waiting-on text in their details.
Each proposal keeps its conversation open with a reply box, and each parked item says what it is waiting for with a Comment control.
After discussing a proposal, the roadmap maintainer records the agreed outcome with `ready-room approve`, `ready-room park`, `ready-room decline`, or `ready-room bring-back`.
The page never writes to GitHub; only the roadmap maintainer's outcome commands do.
On a plan page, acknowledgement, defer, decision response, proposal outcome, and refresh actions are unavailable and refused by the server.
For an unacknowledged addition on the ordinary roadmap page, choose `Defer it`, enter a reason, and confirm once to ask the maintainer to defer it.
The page shows `Requested: defer. Waiting for the roadmap maintainer.` and lets the operator withdraw the request.
The maintainer lists defer requests with `ready-room decisions --project trailhead`, previews one with `ready-room decide ID --project trailhead --dry-run`, and carries it out with `ready-room decide ID --project trailhead`.
Use `ready-room decide ID --project trailhead --fail REASON` to resolve a defer request without a GitHub change.
The `readOnly` setting refuses defer requests and GitHub write commands.

## Maintainer

The roadmap maintainer edits the GitHub Project board, which holds lane, dispatch, waiting-on text, and optional numeric priority for each issue.
GitHub issues continue to hold milestones, issue membership, approval labels, and blockers.
Ready Room reads the board on every snapshot and never writes to the board.
Configure `projectBoard.owner`, `projectBoard.number`, and the optional `projectBoard.fields.lane`, `dispatch`, `waitingOn`, `priority`, and `extra` names.
The board may belong to an organization or user account; Ready Room resolves either through GitHub's `repositoryOwner` field.
The existing `lanes.source: "project_field"` setting still works unchanged.
Ready Room saves resolved board field IDs in `snapshot.board.fieldIdsByProject` so renames are reported by name.
Unknown and blank dispatch values are unclassified for items that expect a dispatch state, and absent configured fields are reported as gaps.
Closed, parked, and proposed items do not expect a dispatch state and stay out of the unclassified list.
When a priority field is configured, lower numbers sort first, unranked Ready work follows ranked work, and tied items have no chosen winner.
Edit priority on the board because `ready-room queue move` and `ready-room queue confirm` refuse local reordering in this mode.
Lane cards show assigned Ready work under each lane and unassigned Ready work once under `Ready for any lane`.
For a named lane, `ready-room next` checks that lane's Ready work before falling back to unassigned Ready work, in priority order within each list.
The board's waiting-on text explains the wait but does not mark work blocked; `ready-room note ISSUE --blocked` refuses while that board field has text, and `--next` remains available.

### When the operator acts on the page

The page never writes to GitHub, so each operator action below waits for the roadmap maintainer.
A notification names the command to run first; the examples use the Trailhead project.

| The operator does this | The maintainer receives | The maintainer does this |
| --- | --- | --- |
| Starts a conversation or replies, anywhere on the page | `Ready Room: new comment on "...". Run: ready-room inbox --project trailhead` | Run `ready-room inbox --project trailhead`, then answer in the same thread with `ready-room reply THREAD -`. |
| Asks in a comment to reorder the Queue | The same comment notification | Run `ready-room queue move ISSUE (--before ISSUE \| --after ISSUE \| --first \| --last) --reason TEXT --project trailhead`, then reply with what changed. |
| Agrees an outcome for a proposed or parked item in its thread | The same comment notification | Run one of `ready-room approve ISSUE --milestone N`, `ready-room park ISSUE --until N\|planning`, `ready-room decline ISSUE`, or `ready-room bring-back ISSUE`, each with `--project trailhead`; place approved work with `ready-room queue move`; reply with what was recorded. |
| Presses `Defer it` and confirms | `Ready Room: new decision on "...". Run: ready-room decisions --project trailhead` | Run `ready-room decisions --project trailhead`, tell the lane doing that work to stop, then run `ready-room decide ID --project trailhead`. If it should not be deferred, run `ready-room decide ID --project trailhead --fail REASON` so the page shows why. |
| Presses `Withdraw` on a waiting defer request | Nothing | Nothing; the request no longer appears in `ready-room decisions`. |
| Presses `Acknowledge` or `Acknowledge all` | Nothing | Nothing; this only clears the new marker for the operator. |
| Presses `Send again` on an undelivered message | The original notification again | Handle it as a new comment; no duplicate message is added. |

Record an outcome only after the operator has agreed to it in the thread.
Before the first real use of each command that changes GitHub, run it with `--dry-run`, read the listed changes, then run it on one issue before any batch.
After a command changes GitHub, run `ready-room snapshot --project trailhead` so the page shows the new state.
If the maintainer is not running when the operator acts, nothing is lost: comments stay `Sent` and defer requests stay `Requested` until the inbox and decisions commands are run.

Initialize or inspect Trailhead with `ready-room init --project trailhead --repo example-org/trailhead` and `ready-room doctor --project trailhead`.
Refresh and validate the local roadmap with `ready-room snapshot --project trailhead` and `ready-room check --project trailhead`.
Save next-step context with `ready-room note ISSUE --project trailhead --next TEXT [--blocked TEXT]`.
Save briefing sections with `ready-room briefing set --project trailhead --progress TEXT --focus TEXT --scope TEXT` and render them with `ready-room briefing render --project trailhead`.
Move or confirm Queue positions with `ready-room queue move` and `ready-room queue confirm` when no board priority field is configured, and find available work with `ready-room next --project trailhead [--lane NAME]`.
Read or set the prioritization strategy with `ready-room strategy show`, `ready-room strategy path`, and `ready-room strategy set` after operator approval.
Run `ready-room inbox --project trailhead` to print sent operator messages and mark printed messages seen.
Reply through standard input with `ready-room reply THREAD -`.
List conversations with `ready-room threads --project trailhead [--status STATE]`.
Use `ready-room propose ISSUE --suggest MILESTONE --message TEXT` to label a candidate and return an opening message for its caller to store.
Use `ready-room baseline MILESTONE` to record the current milestone entry count.
After agreeing on a proposal outcome in conversation, run `ready-room approve ISSUE --milestone N --project trailhead`, `ready-room park ISSUE --until N|planning --project trailhead`, `ready-room decline ISSUE --project trailhead`, or `ready-room bring-back ISSUE --project trailhead`.
Each outcome command supports `--dry-run` and `--json`, prints each GitHub change as it succeeds, and records the outcome locally until the next snapshot moves the item.
The inbox marks threads seen even when `--json` is used and leaves a thread sent if its newest message was not printed.
Notification delivery requires a configured `maintainer.notify` command and is recorded on the thread when it fails or times out.
Review new operator comments with the inbox command and reply with `ready-room reply THREAD -`.
The page reports Sent, Seen, Answered, or Not delivered with the notification reason, and provides Send again for an undelivered notification without adding a duplicate message.
The plan-page PDF keeps its existing content apart from the updated banner wording.
The server does not refresh the snapshot after a defer request because the page does not write to GitHub.

## Orchestrator

Read the [GitHub contract](../../docs/contract.md) before changing roadmap labels, issue hierarchy, entries, or pull request attribution.
Use `ready-room add ISSUE... --milestone N --scope fix|investigate --ref TEXT [--parent N] --project trailhead` to register a batch of approved work.
Use `ready-room add ISSUE... --blocker-fix --blocks N --project trailhead` only for the blocker exception.
Use `ready-room move ISSUE... --milestone N --project trailhead` or `ready-room move ISSUE... --parent N --project trailhead` to move approved work while keeping child links.
Use `ready-room remove ISSUE... --project trailhead` to remove roadmap membership while keeping issues open and their child links.
Use `ready-room plan start --project trailhead --out "$XDG_CONFIG_HOME/trailhead-plan.json"`, then preview and apply the reviewed plan with the plan file commands.
Splitting an issue needs the operator's agreement first.
After that agreement, use `ready-room split PARENT --into CHILD --entries N,N` to register the split and receive the parent body edit to apply.
Pass `--dry-run` to inspect a GitHub call plan before a write.
Use `ready-room show --project trailhead` and `ready-room check --project trailhead` to review the resulting roadmap.
Report gap codes without copying private issue text into a handoff.
Continue to register work with the documented GitHub contract and command line.
The operator and maintainer discuss proposal outcomes in conversation, then the maintainer records the agreed outcome with the matching maintainer command.
Approved and investigate-only issues without a milestone ancestor appear in Unplaced and raise `ITEM_APPROVED_UNPLACED` or `ITEM_INVESTIGATE_ONLY_UNPLACED`.
An unplaced proposal stays in Proposed marked `Not yet placed`, and a parked issue stays in the parked list.
Unplaced issues never enter the Queue, lane lists, or `ready-room next`.
Register agreed placements with `ready-room add ISSUE... --milestone N --scope fix|investigate --ref TEXT [--parent N] --project trailhead`.
Use `ready-room add ISSUE... --blocker-fix --blocks N --project trailhead` for blocker-fix issues.
Move an existing approved issue with `ready-room move ISSUE... --milestone N --project trailhead` or `ready-room move ISSUE... --parent N --project trailhead`.
Use `ready-room remove ISSUE... --project trailhead` to remove roadmap labels and parent membership while leaving the issue open and its sub-issues attached.
Preview `add`, `move`, and `remove` with `--dry-run` before applying them; `plan preview` is read-only.
Start a reviewed plan with `ready-room plan start --project trailhead --out "$XDG_CONFIG_HOME/trailhead-plan.json"`.
After filling in decisions, run `ready-room plan preview --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"` and apply only when it has no errors.
Use `ready-room plan page --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"` to show the simulated result and undecided issues on the roadmap page.
Apply a reviewed plan with `ready-room plan apply --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"`.
The plan file format and complete Trailhead example are in the [CLI reference](../../docs/cli.md).
The board never approves placement, and plan files must be outside Git repositories.


## Page and PDF

Start the interactive local page with `ready-room serve --project trailhead` and open its one-time local URL on the same computer.
The page reads the saved snapshot and local briefing, notes, queue, acknowledgement, conversation, and decision request state.
If the latest board or GitHub read failed, the page and PDF show snapshot age and the failed source, query, and time until a successful snapshot clears the failure record.
The `print=1` mode draws inlined state synchronously and shows the briefing, Map, Queue, Unplaced, and Proposed views for print.
Export those views with `ready-room pdf --project trailhead`.
The command uses the saved state without contacting GitHub and verifies the PDF document title before keeping the export.
Use `--browser PATH`, `READY_ROOM_BROWSER`, or `pdf.browser` in the project config to select the browser.
Run `ready-room doctor --project trailhead` to check browser availability without launching it.
