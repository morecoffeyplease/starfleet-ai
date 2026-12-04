# Ready Room

Ready Room reads a GitHub roadmap and saves a local snapshot for the command line and interactive roadmap page.
Its snapshot keeps a maintainer-owned Queue order and prioritization strategy beside the GitHub facts.
Reader commands and the page do not write to GitHub.
The local page is for reading the roadmap, commenting, acknowledging additions, and asking the roadmap maintainer to defer one.
For proposal outcomes, the page never writes to GitHub; only the roadmap maintainer's commands do.
The `add`, `move`, `remove`, `plan apply`, `split`, `propose`, `baseline`, `approve`, `park`, `decline`, `bring-back`, and `decide` commands carry out explicit GitHub writes.

## Start here

- [Setup](docs/setup.md) takes a project from nothing to a working roadmap page, in order.
- [Maintenance](docs/maintenance.md) lists what to do for each kind of change, and what the roadmap maintainer may decide alone.

## Roles

Operators own the prioritization strategy, browse the roadmap, discuss proposals and anchored details, acknowledge additions, and ask to defer an unacknowledged addition.
The page saves comments, acknowledgements, and defer requests in local state.
After discussing a proposal, the roadmap maintainer records its outcome with `ready-room approve`, `ready-room park`, `ready-room decline`, or `ready-room bring-back`.
The maintainer reviews defer requests with `ready-room decisions --project trailhead` and carries one out with `ready-room decide ID --project trailhead`.
The page never writes to GitHub; only the maintainer's outcome commands and the existing explicit write commands do.
Maintainers refresh the snapshot, review changes and watch signals, keep notes, prepare briefings, and answer operator conversations through the inbox and reply commands.
Orchestrators register approved work through the GitHub conventions and inspect the resulting contract.

## Requirements and installation

Use Node.js 22 or newer, GitHub CLI, and an authenticated GitHub CLI account for snapshot and check commands.
The application uses Node.js built-ins and has no runtime dependencies.

From this repository root, run:

```sh
cd apps/ready-room
npm run verify
node install.mjs
```

The installer creates an owned `ready-room` launcher and a versioned local runtime.
Add the installer's `bin` directory to `PATH`.
Installation does not log in to GitHub or enable any service.
No CMUX registration, session enrollment, or shared worker applies to this local reader.
Print the installed setup guide with `ready-room guide --print`.
Guide printing works outside Git and does not inspect or create state.

## Local state

State defaults to `$XDG_DATA_HOME/starfleet-ai/ready-room`, or `~/.local/share/starfleet-ai/ready-room` when XDG_DATA_HOME is unset.
Set `READY_ROOM_HOME` or pass `--state DIR` to select another state root.
Each project stores `config.json`, `prioritization-strategy.md`, `prioritization-strategy.prev.md`, `snapshot.json`, `snapshot.prev.json`, `snapshot.briefing.json`, `snapshot.failure.json`, `briefing.json`, `notes.json`, `queue.json`, `acks.json`, `threads.json`, and `decisions.json` as needed.
State directories must be outside Git repositories.
The doctor reads state without creating directories, locks, or files.
The prioritization strategy and Queue order are local state and are never copied into the repository.

## Read and check a roadmap

Create a local project configuration with `ready-room init --project trailhead --repo example-org/trailhead`.
Review `config.json` and add the project's lane, review, notification, and optional time-zone settings.
Run `ready-room doctor --project trailhead` to inspect local setup without changing it.
Run `ready-room snapshot --project trailhead` to read GitHub and save the current snapshot.
Run `ready-room check --project trailhead` to perform a fresh read and report contract gaps without saving state.
Run `ready-room show --project trailhead` for a summary, or add `queue`, `strategy`, `milestone N`, `item N`, or `unplaced` for a focused view.
Pass `--json` to commands that print data when a structured result is needed.

## Reviewed membership plans

The operator and roadmap maintainer agree which issues belong on the roadmap and where before any approval is recorded.
`ready-room add ISSUE... --milestone N --scope fix|investigate --ref TEXT [--parent N] --project NAME` registers a batch with one placement and approval reference.
`ready-room add ISSUE... --blocker-fix --blocks N --project NAME` registers a batch under the item each issue blocks.
`ready-room move ISSUE... --milestone N --project NAME` or `ready-room move ISSUE... --parent N --project NAME` moves approved items while keeping each item's child issues attached.
`ready-room remove ISSUE... --project NAME` detaches membership and removes only `ready-room:` labels, leaving the issue open with its other labels and child links.
The `add`, `move`, and `remove` commands accept `--dry-run` and `--json`, and real runs read each changed issue back.
Use `ready-room plan start --project trailhead --out "$XDG_CONFIG_HOME/trailhead-plan.json"` to write an undecided plan from board rows and labelled issues.
Review every decision in the plan, then run `ready-room plan preview --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"` before `ready-room plan apply --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"`.
Run `ready-room plan page --project trailhead --file "$XDG_CONFIG_HOME/trailhead-plan.json"` to open the roadmap as it would look after apply.
This command reads GitHub and local project state and simulates the plan in memory without changing the saved snapshot or Queue.
Comments use the ordinary conversation store and maintainer notification command, and `ready-room inbox` identifies the plan file.
The banner says comments go to the maintainer and nothing is sent to GitHub, and the page lists each undecided issue with its board facts.
The page allows comments but refuses acknowledgements, deferrals, decision responses, proposal outcomes, and refreshes.
A plan-origin conversation stays attached after apply when a real snapshot includes the item; if the item remains unplaced, it stays available from Conversations or Proposed.
Board rows never approve a placement, and planned milestones must already exist as milestone issues.
Plan files stay outside Git repositories, and `readOnly: true` refuses GitHub writes.
See the [CLI reference](docs/cli.md) for the complete Trailhead plan format, tested JSON examples, preview fields, and failure behavior.

## Project board ownership

The roadmap maintainer edits the GitHub Project board, which holds each item's lane, dispatch state, waiting-on text, and optional numeric priority.
GitHub issues continue to hold milestones, issue membership, approval labels, and blocker links.
Ready Room reads the board on every snapshot and never writes to its fields or items.
Configure its owner and project number under `projectBoard`, then map any of the optional `lane`, `dispatch`, `waitingOn`, `priority`, and `extra` fields.
The board may belong to a GitHub organization or user account; Ready Room resolves either through GitHub's `repositoryOwner` field.
The existing `lanes.source: "project_field"` configuration continues to work unchanged.
Ready Room remembers resolved board field IDs in the snapshot so it can report a field rename by name.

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

When priority is configured, lower numbers sort first, missing ranks appear in an Unranked group, and ties show no preferred winner.
The maintainer changes that order on the board, and `ready-room queue move` and `ready-room queue confirm` refuse local reordering.
When dispatch is configured, only Ready work that passes approval, parked, proposed, and blocker checks is offered by `ready-room next`.
Lane cards show Owned current work and Ready work assigned to that lane, while unassigned Ready work appears once under `Ready for any lane`.
For a named lane, `ready-room next` prefers that lane's Ready work, then falls back to unassigned Ready work, with each list ordered by board priority.
Waiting, Tracker, Decision, and open unclassified items stay visible without being offered, and Decision items appear in briefing attention.
Closed, parked, and proposed items do not expect dispatch marks.
Board waiting-on text appears in Queue rows and item details, explains why work is waiting, and never marks it blocked; GitHub issue and pull-request blockers remain separate evidence.
If a saved snapshot read fails, Ready Room keeps the last good snapshot and shows its age and latest failed source in the page, CLI, doctor, and PDF until a successful refresh.
See the [snapshot reference](docs/snapshot.md) for the schema and the [CLI reference](docs/cli.md) for complete configuration and command examples.

A snapshot reads open and closed issues carrying any configured Ready Room label, then follows sub-issue trees under milestone-labeled issues to any depth.
Approval-labelled issues without a milestone ancestor stay visible in `snapshot.unplaced`, even when they are not in a milestone tree.
Approved and investigate-only unplaced issues raise `ITEM_APPROVED_UNPLACED` and `ITEM_INVESTIGATE_ONLY_UNPLACED` and appear in the Proposed view's Unplaced list.
Unplaced proposed issues remain in the Proposed view marked `Not yet placed`, and parked issues remain in the parked list.
Unplaced issues never enter the Queue, lane lists, or `ready-room next`.
It reads pull requests referenced by those issues' cross-reference events or by an entry's blocked-by pull request suffix.
Unlabelled issues outside those trees and pull requests without one of those references are never read.
A pull request gets delivery credit only through the contract's explicit attribution rules; a bare cross-reference stays visible as a mention without moving stages or counts.
Plain checklists without numbered entries stay one unit of work and appear as checkbox hints, while mixing numbered entries with unnumbered checkboxes remains a gap.
See the [GitHub contract](docs/contract.md) and [snapshot reference](docs/snapshot.md) for the exact rules and fields.
Blocker issues outside those trees are not queried for their own details.

## Queue and prioritization strategy

The Queue stores issue numbers in pickup order and records a reason, proposal status, and moved status for each item.
A snapshot proposes a position only for a newly eligible To do item and keeps every existing position.
Run `ready-room queue confirm ISSUE...` to accept a proposed place or `ready-room queue move ISSUE --last --reason TEXT` to set a maintainer-owned place.
Run `ready-room next --project trailhead --lane "Release path"` to find the next unblocked item available to that lane.

The prioritization strategy is a local Markdown file with a numbered goal ranking and a Direction paragraph.
Run `ready-room strategy show --project trailhead` to read it and `ready-room strategy path --project trailhead` to find its path.
After the operator approves a change, run `ready-room strategy set --project trailhead --file "$XDG_CONFIG_HOME/trailhead-priorities.md" --approved-by "Trailhead operator"`.
The previous strategy file is kept as `prioritization-strategy.prev.md`.

## Maintainer briefing routine

Run `ready-room snapshot --project trailhead` to refresh the roadmap facts and propose new Queue positions.
Read `snapshot.json`'s `changes`, `watch`, and `gaps` fields, then inspect the Queue and prioritization strategy with the `show` commands.
Record the next step for an issue with `ready-room note 37 --project trailhead --next "Review the route map"`.
Set the briefing prose with `ready-room briefing set --project trailhead --progress "Mapped the sample route" --focus "Review issue 37" --scope "No scope changes."`.
Render the briefing with `ready-room briefing render --project trailhead`.
The briefing renderer prints Progress, Focus, Needs your attention, Scope changes, and one line for each lane.

## Limits

The GitHub reader uses the caller's existing `gh` login and does not read or store a token.
The checker and snapshot reader do not edit issues, labels, comments, board fields, board items, or pull requests.
The local page and PDF export use the saved snapshot and do not add GitHub read shapes.
The board read uses `QUERY_PROJECT_ITEMS`, `QUERY_PROJECT_FIELDS`, and `QUERY_PROJECT_ITEM_FIELDS`; the recorded fake GitHub tests cover organization and user boards, typed fields, and pagination.
The board reader adds no write shape.
`isInMergeQueue` has been confirmed against live GitHub.
If a query is rejected, the error names its query constant so the integration shape can be corrected.

## Verify

From this directory, run `npm run verify`.
The command checks JavaScript syntax and runs fixture-backed tests without network access or a real GitHub CLI call.
From the repository root, run `python3 scripts/check_docs.py` and `git diff --check`.


## Conversations and acknowledgement storage

Revision-checked conversations in `threads.json`, acknowledgement ids in `acks.json`, maintainer notification support, and the `inbox`, `reply`, and `threads` commands are included.
Conversation and acknowledgement writes are atomic and state remains outside Git repositories.
The first acknowledgement read records the current snapshot as the baseline so an existing roadmap is not presented as new.
An operator message remains stored when its maintainer notification is not configured, fails, or times out.
The notification line includes the anchor label and inbox command but never includes the message text.
Use `ready-room inbox --project trailhead` to review and mark sent operator messages seen.
Use `ready-room reply THREAD -` to add a maintainer response from standard input.
Use `ready-room threads --project trailhead [--status STATE]` to list conversations.

## Decision requests

The operator can ask to defer an unacknowledged addition with one confirmation.
The page stores this request locally, shows `Requested: defer. Waiting for the roadmap maintainer.`, and lets the operator withdraw it.
The page never writes to GitHub; `ready-room decisions --project trailhead` lists defer requests and `ready-room decide ID --project trailhead` carries one out.
Use `ready-room decide ID --project trailhead --dry-run` to print the exact GitHub calls without changing the request or contacting GitHub.
Use `ready-room decide ID --project trailhead --fail REASON` to resolve a request without making GitHub calls.
Defer requests show Done or the maintainer's failure reason after they are resolved.
The doctor reports how many requests are waiting and the age of the oldest request.

## GitHub write commands

The `add`, `move`, `remove`, `plan apply`, `split`, `propose`, and `baseline` commands write labels, comments, and sub-issue relationships to the configured repository.
Pass `--dry-run` to print planned calls without sending them.
The `propose` command returns an opening message for its caller to store and does not create a conversation.
Set the optional config field `"readOnly": true` to refuse GitHub write commands.
Omitting `readOnly` keeps the default writable behavior.

After discussing a proposal, the roadmap maintainer records the agreed outcome with one command.
Each command prints GitHub changes as they succeed and records its outcome locally for the page to show before the next snapshot.
Use `--dry-run` to preview calls without changing GitHub or local outcome records.

```sh
ready-room approve ISSUE --milestone N --project trailhead [--dry-run] [--json]
ready-room park ISSUE --until N|planning --project trailhead [--dry-run] [--json]
ready-room decline ISSUE --project trailhead [--dry-run] [--json]
ready-room bring-back ISSUE --project trailhead [--dry-run] [--json]
```

## Interactive roadmap page

Run `ready-room serve --project trailhead` to start the page for an initialized project.
The command prints a one-time local URL with a random credential, and the server stops when you press Ctrl-C.
The server reads the saved snapshot and local state until you request an explicit refresh.
While any text entry has text or focus, a dialog, popover, or confirmation is open, or an action error is visible, the page waits to apply server updates and shows a `Roadmap updated.` bar with a `Refresh` button.
Refresh applies the held update while preserving text in every text entry.
When none of those conditions remain, the page applies a held update automatically.
It reads briefing, notes, queue, acknowledgement, conversation, and decision request files using their stored shapes, with empty defaults when they are absent.
The page shows the briefing, attention items, watch list, lanes, milestone map, Queue, unplaced items, proposed items, and parked items.
Map issue lists, item details, and Queue rows show plain checklist hints, and item details keep pull request mentions separate from attributed entry pull requests.
Queue rows show dispatch as a status chip and show priority, extra board fields, and waiting-on text in their details.
Select a milestone card to see its charter, items, progress, blockers, and next steps.
Map gate, workstream, and stretch cards list their issues with status marks and links, ordered with unfinished work first in Queue order and finished work last.
Cards show up to eight issues and expand in place to show the rest, while the PDF always includes the full list.
Issue and pull request references link to their GitHub records across the Map, drill-in, Queue, attention, watch list, lanes, conversations, proposals, parked items, and blocker or wait text.
Outside Comment mode, these links open GitHub in a new tab without opening the drill-in; in Comment mode, clicking one starts a comment on that item without navigating.
Choose Comment on anything to start a conversation on a milestone, Queue row, drill-in item or entry, blocker or next step, lane, watch item, briefing section, or proposal.
Open a conversation badge to read and reply, or use the header's Conversations list to open or close conversations.
Operator messages show Sent, Seen, Answered, or Not delivered with its reason, and an undelivered notification can be sent again.
The Ask about this button works outside comment mode on an attention card.
Use Acknowledge on a blocker fix or entry, or Acknowledge all on the new-items card, to clear its new marker.
Each proposed item shows its conversation and reply box, including an unplaced proposal marked `Not yet placed`.
A proposal without messages says `No message yet. Write the first one.` above the reply box.
Each parked item says what it is waiting for and has a Comment control that opens its conversation.
After agreeing on an outcome in conversation, the roadmap maintainer uses `approve`, `park`, `decline`, or `bring-back` to write it to GitHub.
The page shows the recorded outcome until a refreshed snapshot moves the item.
The page never writes to GitHub; only the roadmap maintainer's outcome commands do.
For an unacknowledged addition, the operator can choose `Defer it`, confirm once, and withdraw the request while it waits.
The page shows `Requested: defer. Waiting for the roadmap maintainer.` while that request is open.
The maintainer lists defer requests with `ready-room decisions --project trailhead`, previews one with `ready-room decide ID --project trailhead --dry-run`, and carries it out with `ready-room decide ID --project trailhead`.
The `readOnly` setting refuses defer requests and GitHub write commands.
The server checks the local credential, JSON request type, 64 KB body limit, and request origin before handling page actions.
Run `npm run verify:browser` when Playwright and its browser are installed to check the page in a browser.
A `print=1` page load inlines authenticated state and draws the briefing, Map, Queue, and Proposed views for printing.

The operator uses page comments, acknowledgements, and defer requests to give direction.
The maintainer reviews inbox messages, marks them seen by reading the inbox, replies with `ready-room reply THREAD -`, and records proposal outcomes with the maintainer commands above.
The orchestrator continues to use the GitHub contract and command line to register work; proposal outcomes stay in their conversations until the maintainer records them.

See the [page actions reference](docs/page-actions.md) for routes, request and response shapes, and local decision request behavior.

## PDF export

Run `ready-room pdf --project trailhead` to export the saved briefing, Map, Queue, and Proposed views to one PDF.
The command uses the saved snapshot and local state without contacting GitHub or refreshing the roadmap.
The browser waits for the print page to finish drawing and the command checks the PDF title before keeping the export.
Every view uses the same print scale, and each page is sized to its view with a shared 10 mm margin.
Wide Maps use wider pages, and tall views continue on pages of the same width between cards or rows without shrinking content.
The PDF includes every issue listed on each Map card, with working GitHub links.
Pages stay under 199 inches in either direction, and proposals without an opening message omit an empty body.
The default file name uses the configured time zone or local time when none is set.
The PDF contains private roadmap information and should be handled accordingly.
