# Ready Room

Ready Room reads a GitHub roadmap and saves a local snapshot for the command line and a later roadmap page.
Its snapshot keeps a maintainer-owned Queue order and prioritization strategy beside the GitHub facts.
Reader and check commands do not write to GitHub, while `add`, `split`, `propose`, and `baseline` are explicit GitHub write commands.

## Roles

Operators own the prioritization strategy and approve changes to it.
Maintainers refresh the snapshot, review changes and watch signals, keep notes, and prepare briefings.
Orchestrators register work through the GitHub conventions and inspect the resulting contract.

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
Each project stores `config.json`, `prioritization-strategy.md`, `prioritization-strategy.prev.md`, `snapshot.json`, `snapshot.prev.json`, `snapshot.briefing.json`, `briefing.json`, `notes.json`, and `queue.json` as needed.
State directories must be outside Git repositories.
The doctor reads state without creating directories, locks, or files.
The prioritization strategy and Queue order are local state and are never copied into the repository.

## Read and check a roadmap

Create a local project configuration with `ready-room init --project trailhead --repo example-org/trailhead`.
Review `config.json` and add the project's lane, review, notification, and time-zone settings.
Run `ready-room doctor --project trailhead` to inspect local setup without changing it.
Run `ready-room snapshot --project trailhead` to read GitHub and save the current snapshot.
Run `ready-room check --project trailhead` to perform a fresh read and report contract gaps without saving state.
Run `ready-room show --project trailhead` for a summary, or add `queue`, `strategy`, `milestone N`, or `item N` for a focused view.
Pass `--json` to commands that print data when a structured result is needed.

A snapshot reads open and closed issues carrying any configured Ready Room label, then follows sub-issue trees under milestone-labeled issues to any depth.
It reads pull requests referenced by those issues' cross-reference events or by an entry's blocked-by pull request suffix.
Unlabelled issues outside those trees and pull requests without one of those references are never read.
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
The checker and snapshot reader do not edit issues, labels, comments, project fields, or pull requests.
The server and browser page are part of the next pass.
Only `QUERY_PROJECT_ITEM_FIELDS`, the `authorAssociation` selections in the two existing issue and pull request query constants, and the six write shapes remain unchecked against live GitHub.
`isInMergeQueue` has been confirmed against live GitHub.
If a query is rejected, the error names its query constant so the integration shape can be corrected.

## Verify

From this directory, run `npm run verify`.
The command checks JavaScript syntax and runs fixture-backed tests without network access or a real GitHub CLI call.
From the repository root, run `python3 scripts/check_docs.py` and `git diff --check`.

## Conversations and acknowledgement storage

Slice 3a adds revision-checked conversations in `threads.json`, acknowledgement ids in `acks.json`, maintainer notification support, and the `inbox`, `reply`, and `threads` commands.
Conversation and acknowledgement writes are atomic and state remains outside Git repositories.
The first acknowledgement read records the current snapshot as the baseline so an existing roadmap is not presented as new.
An operator message remains stored when its maintainer notification is not configured, fails, or times out.
The notification line includes the anchor label and inbox command but never includes the message text.
Use `ready-room inbox --project trailhead` to review and mark sent operator messages seen.
Use `ready-room reply THREAD -` to add a maintainer response from standard input.
Use `ready-room threads --project trailhead [--status STATE]` to list conversations.
The browser page, server, comment composer, and acknowledgement controls are not included in this slice.

## GitHub write commands

The `add`, `split`, `propose`, and `baseline` commands write labels, comments, and sub-issue relationships to the configured repository.
Pass `--dry-run` to print planned calls without sending them.
The `propose` command returns an opening message for its caller to store and does not create a conversation.
Set the optional config field `"readOnly": true` to refuse GitHub write commands.
Omitting `readOnly` keeps the default writable behavior.
