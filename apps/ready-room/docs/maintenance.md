# Keep a Ready Room roadmap current

This page is for the roadmap maintainer after [setup](setup.md) is finished.
Every update is the same two moves: change the one place that owns the fact, then take a snapshot.
Nothing is copied by hand, and nothing is rebuilt.
The examples use an invented project named Trailhead.

## The rule

| To change | Edit | Then |
| --- | --- | --- |
| Lane, dispatch, waiting-on text, or priority | The board | `ready-room snapshot --project trailhead` |
| Which milestone an issue belongs to, or its approval | GitHub, with the commands below | `ready-room snapshot --project trailhead` |
| A milestone's meaning or lane | The milestone issue's body | `ready-room snapshot --project trailhead` |
| Progress | Nothing; it is read from issues and pull requests | `ready-room snapshot --project trailhead` |

The snapshot reads everything again.
If a read fails, the last good roadmap stays on the page with a notice saying when and what failed.

## Routine update

```sh
ready-room snapshot --project trailhead
ready-room check --project trailhead
ready-room inbox --project trailhead
ready-room decisions --project trailhead
ready-room briefing set --project trailhead --progress "..." --focus "..." --scope "..."
```

1. **Snapshot.** Reads GitHub and the board.
2. **Check.** Lists gaps. Exit code `0` means none, and `3` means at least one.
3. **Inbox.** Shows the operator's new comments; answer each with `ready-room reply THREAD -`.
4. **Decisions.** Shows waiting defer requests; carry one out with `ready-room decide ID --project trailhead`.
5. **Briefing.** Three short sections for the operator: progress, focus, and scope changes. Report here anything you changed under your own authority, and why.

## This happened, do this

| What happened | What to do |
| --- | --- |
| A lane finished its work and needs more | `ready-room next --project trailhead --lane "Lane name"`, then set that issue to Owned with the lane on the board. |
| A lane took an issue | On the board, set Dispatch to Owned and name the lane. |
| An issue cannot move until something else happens | On the board, set Dispatch to Waiting and say why in Waiting on. For a hard dependency on another issue, also add a GitHub blocked-by link. |
| The order of work should change | Edit priority numbers on the board. Lower goes first. |
| Two issues have the same priority number | `check` reports `BOARD_PRIORITY_TIE`. Change one number. |
| Ready or Owned work has no priority number | `check` reports `BOARD_PRIORITY_UNRANKED`, and the issue is listed under Unranked. Give it a number. |
| The operator must decide something | On the board, set Dispatch to Decision. It appears under "Needs your attention". |
| A new idea should be considered | `ready-room propose ISSUE --suggest MILESTONE --message "Why" --project trailhead`. It appears in the Proposed view for the operator. |
| The operator agreed to a proposal | `ready-room approve ISSUE --milestone N --project trailhead`. |
| The operator set a proposal aside | `ready-room park ISSUE --until N --project trailhead`, or `--until planning`. |
| The operator turned a proposal down | `ready-room decline ISSUE --project trailhead`. |
| A parked item should be looked at again | `ready-room bring-back ISSUE --project trailhead`. |
| Approved work is not on the roadmap yet | `ready-room add ISSUE... --milestone N --scope fix --ref "Where it was approved" --project trailhead`. |
| Something is blocking approved work and needs a fix now | `ready-room add ISSUE --blocker-fix --blocks N --project trailhead`. The operator sees it as new and can acknowledge or defer it. |
| An item is under the wrong milestone | Ask the operator first, then `ready-room move ISSUE --milestone N --project trailhead`. |
| An item should come off the roadmap | `ready-room remove ISSUE --project trailhead`. The issue stays open with its other labels and its sub-issues. |
| An issue should be split in two | Ask the operator first, then `ready-room split PARENT --into CHILD --entries 3,4 --project trailhead`. |
| Several placements changed at once | Write or edit a plan file, show the operator the result with `ready-room plan page`, then `ready-room plan apply`, as in [setup](setup.md). |
| A milestone is finished | Close the milestone issue on GitHub. Ready Room never closes one. |
| A new milestone is needed | Ask the operator first, create the issue by hand with its labels and four headings, then `ready-room baseline N --project trailhead`. |
| An approved issue shows under Unplaced | It has an approval label and no milestone above it. Place it with `add`, or take the label off with `remove`. |
| `BOARD_FIELD_MISSING` or `BOARD_FIELD_RENAMED` | A board field was removed or renamed. Rename it back, or update the name in `config.json`. |
| The page says the last read failed | Run `ready-room doctor --project trailhead`, fix what it names, and take a snapshot. The roadmap on the page is the last good one. |
| The operator pressed "Defer it" | `ready-room decisions --project trailhead`, tell the lane to stop that work, then `ready-room decide ID --project trailhead`. |

Add `--dry-run` to `add`, `move`, `remove`, `split`, `propose`, `baseline`, `approve`, `park`, `decline`, `bring-back` or `decide` to see every call before anything is sent.

## What the maintainer may decide alone

The goal is to deliver the approved roadmap as fast as possible.
The maintainer has room to keep work moving, and the operator keeps the decisions that change what the roadmap is.

**The maintainer may do these without asking:**

- Pull approved work forward past an item that is blocked or busy.
- Reorder work inside a milestone.
- Give an idle lane the next approved item, even from a lower-ranked goal.
- Add a blocker fix for something that is stopping approved work.

**These come to the operator first:**

- Splitting an issue.
- Adding work that is not approved and that unblocks nothing.
- Changing a milestone's "Done means".
- Moving an item from one milestone to another.
- Starting anything parked, declined or deferred.
- Changing the wording of the prioritization strategy.

**Always:** report what changed and why in the next briefing.

## Conventions for lanes

Lanes do not run Ready Room.
They follow two habits in their pull requests, and Ready Room reads the rest.

- **Say which issue a pull request delivers.** Put `Closes #N` or `Part of #N` on its own line in the pull request body. A pull request that only mentions an issue is shown as a mention and earns no progress.
- **Numbered entries are optional.** An issue with no numbered checklist counts as one piece of work. If an issue does use numbered entries, written as `- [ ] 1. Text`, a pull request names the ones it delivers: `Part of #N: items 1, 2`.

A plain checklist with no numbers is shown as a hint and does not change progress.

## What Ready Room never does

- It never writes to the board.
- The page never writes to GitHub.
- It never creates, closes, reopens or deletes an issue, and never edits an issue body.
- It never treats a board row as approval.

## When something looks wrong

Run `ready-room doctor --project trailhead` first.
It reports the install, the GitHub login, the config, the snapshot's age, the last failed read, and waiting requests, and it changes nothing.
Then run `ready-room check --project trailhead --json` and read the gap codes, which are listed in the [CLI reference](cli.md).
