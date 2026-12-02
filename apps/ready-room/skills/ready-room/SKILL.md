# Ready Room skill

Use Ready Room to inspect a configured GitHub roadmap, check its contract, manage local maintainer state, handle conversations, or register approved work.
Reuse the existing installation, project config, and local state when available.
Keep state outside Git repositories.

## Setup

Use Node.js 22 or newer and GitHub CLI for commands that read GitHub.
If the command is not installed, run `npm --prefix apps/ready-room run verify` and `node apps/ready-room/install.mjs`.
Print the installed guide with `ready-room guide --print`.

## Operator

Read the saved Trailhead roadmap with `ready-room show --project trailhead`, adding `queue`, `strategy`, `milestone N`, or `item N` when useful.
Read conversations through `ready-room threads --project trailhead [--status STATE]`.
Conversation and acknowledgement state is revision checked and stored outside Git repositories.
Use `ready-room serve --project trailhead` for the local roadmap page, and `ready-room pdf --project trailhead` for a landscape PDF of the saved briefing, Map, Queue, and Proposed views.
In Browse mode, use Ask about this on an attention card to start a conversation.
Choose Comment on anything to comment on a milestone, Queue row, drill-in item or entry, blocker or next step, lane, watch item, briefing section, or proposal.
Open a conversation badge to read its messages, reply, or close it, and use the header's Conversations list to open a thread on its item or close all open threads.
Use Acknowledge on a blocker fix or entry, or Acknowledge all on the new-items card, to clear new markers.
Each proposal keeps its conversation open with a reply box, and each parked item says what it is waiting for with a Comment control.
After discussing a proposal, the roadmap maintainer records the agreed outcome with `ready-room approve`, `ready-room park`, `ready-room decline`, or `ready-room bring-back`.
The page never writes to GitHub; only the roadmap maintainer's outcome commands do.
For an unacknowledged addition, choose `Defer it`, enter a reason, and confirm once to ask the maintainer to defer it.
The page shows `Requested: defer. Waiting for the roadmap maintainer.` and lets the operator withdraw the request.
The maintainer lists defer requests with `ready-room decisions --project trailhead`, previews one with `ready-room decide ID --project trailhead --dry-run`, and carries it out with `ready-room decide ID --project trailhead`.
Use `ready-room decide ID --project trailhead --fail REASON` to resolve a defer request without a GitHub change.
The `readOnly` setting refuses defer requests and GitHub write commands.

## Maintainer

Initialize or inspect Trailhead with `ready-room init --project trailhead --repo example-org/trailhead` and `ready-room doctor --project trailhead`.
Refresh and validate the local roadmap with `ready-room snapshot --project trailhead` and `ready-room check --project trailhead`.
Save next-step context with `ready-room note ISSUE --project trailhead --next TEXT [--blocked TEXT]`.
Save briefing sections with `ready-room briefing set --project trailhead --progress TEXT --focus TEXT --scope TEXT` and render them with `ready-room briefing render --project trailhead`.
Move or confirm Queue positions with `ready-room queue move` and `ready-room queue confirm`, and find available work with `ready-room next --project trailhead [--lane NAME]`.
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
The server does not refresh the snapshot after a defer request because the page does not write to GitHub.

## Orchestrator

Read the [GitHub contract](../../docs/contract.md) before changing roadmap labels, issue hierarchy, entries, or pull request attribution.
Use `ready-room add ISSUE --milestone N --scope fix|investigate --ref TEXT` to register approved work.
Use `ready-room add ISSUE --blocker-fix --blocks N` only for the blocker exception.
Use `ready-room split PARENT --into CHILD --entries N,N` to register a split and receive the parent body edit to apply.
Pass `--dry-run` to inspect a GitHub call plan before a write.
Use `ready-room show --project trailhead` and `ready-room check --project trailhead` to review the resulting roadmap.
Report gap codes without copying private issue text into a handoff.
Continue to register work with the documented GitHub contract and command line.
The operator and maintainer discuss proposal outcomes in conversation, then the maintainer records the agreed outcome with the matching maintainer command.


## Page and PDF

Start the interactive local page with `ready-room serve --project trailhead` and open its one-time local URL on the same computer.
The page reads the saved snapshot and local briefing, notes, queue, acknowledgement, conversation, and decision request state.
The `print=1` mode draws inlined state synchronously and shows the briefing, Map, Queue, and Proposed views for print.
Export those views with `ready-room pdf --project trailhead`.
The command uses the saved state without contacting GitHub and verifies the PDF document title before keeping the export.
Use `--browser PATH`, `READY_ROOM_BROWSER`, or `pdf.browser` in the project config to select the browser.
Run `ready-room doctor --project trailhead` to check browser availability without launching it.
