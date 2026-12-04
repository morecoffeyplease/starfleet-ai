# Set up Ready Room for a project

This page takes a project from nothing to a working roadmap page, in order.
Setup is done once per project by the roadmap maintainer, with the operator agreeing each decision.
After setup, [maintenance](maintenance.md) is small: edit the board or an issue, then take a snapshot.
The examples use an invented project named Trailhead.

## Who owns what

Three places hold the roadmap, and each fact lives in exactly one of them.

| Place | Holds | Who edits it |
| --- | --- | --- |
| GitHub issues | Milestones, which issues belong to each one, approval, blockers, and progress | The roadmap maintainer, by hand or with Ready Room commands |
| GitHub Project board | Each issue's lane, dispatch state, waiting-on text, and priority number | The roadmap maintainer, by hand |
| Ready Room local state | The snapshot, the briefing, the prioritization strategy, conversations, and plan files | Ready Room commands |

Ready Room reads the board on every snapshot and never writes to it.
The page never writes to GitHub.
The operator reads the page and never needs to open the board.
A board row alone never places or approves an issue.

## Before you start

- Node.js 22 or newer, Git, and GitHub CLI logged in to an account that can read the repository and its board.
- Write access to the repository's issues, for the steps that change GitHub.
- A folder for local state that is outside every Git repository.

## 1. Install

From a source checkout:

```sh
npm --prefix apps/ready-room run verify
node apps/ready-room/install.mjs
```

Installation does not log in to GitHub, start a service, or change any project.

## 2. Create the project config

```sh
ready-room init --project trailhead --repo example-org/trailhead
ready-room doctor --project trailhead
```

`init` writes `config.json` in the project's state folder.
`doctor` reports the install, the GitHub login, and what is still missing, and it writes nothing.
While you are setting up, add `"readOnly": true` to `config.json`.
Every command that would change GitHub then refuses, and every preview still works.
Remove it at step 9, after the operator has agreed to the plan page.

## 3. Prepare the board

Ready Room can run with no board.
With a board, it shows the maintainer's lane, dispatch, waiting-on and priority facts on the page.

Give the board these fields, with any names you like:

| Role | Field type | What it means |
| --- | --- | --- |
| Lane | Text or single select | Which lane holds or should take the issue |
| Dispatch | Single select | One of Ready, Owned, Waiting, Decision, Tracker |
| Waiting on | Text | A plain explanation of what the issue is waiting for |
| Priority | Number | One order for the whole project, lower first |

Number priority with gaps, such as 10, 20, 30, so that an issue can be placed between two others without renumbering.
Give a number to open, approved work that is Ready or Owned.
Trackers and closed, parked or proposed issues need none.

The dispatch options mean:

- **Ready.** Can be handed to a lane now.
- **Owned.** A named lane holds it.
- **Waiting.** Cannot be handed out now, even when a lane is named.
- **Decision.** The operator must decide; it appears under "Needs your attention".
- **Tracker.** Shown for progress and never handed out.

An empty or unknown option is shown as Unclassified and is never handed out.
A priority number never hands out work by itself; only Ready work is offered.

Name the board and its fields in `config.json`:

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
      "extra": ["Status"]
    }
  }
}
```

Every role is optional.
`extra` lists other board fields to show as they are, which is useful for comparing the board's own status with Ready Room's during a first week.
If your dispatch options have different names, map them with `dispatchOptions` as shown in the [CLI reference](cli.md).

## 4. Create the milestone issues by hand

A milestone is an ordinary GitHub issue that you create yourself.
Ready Room never creates one.

Each milestone issue needs:

- The label `ready-room:milestone`.
- Exactly one kind label: `ready-room:gate`, `ready-room:workstream`, or `ready-room:stretch`.
- These four headings in its body, spelled exactly: `## Done means`, `## Belongs here`, `## Does not belong`, and `## Lane`.

The `## Lane` section holds one line with the goal name.
Then put the milestones in order.
The map draws sequence only from GitHub's native blocked-by links between milestone issues: a milestone that must wait for another is marked on GitHub as blocked by it.
Add one link for each "this comes after that" in the roadmap, by hand, on the later milestone's issue page under Relationships.
Milestones with no links between them are all drawn in the first column, side by side, as if they could all start at once.
Leave a milestone unlinked only when it truly can run at any time, such as an ongoing workstream.
The full rules are in the [GitHub contract](contract.md).

## 5. Take a first snapshot

```sh
ready-room snapshot --project trailhead
ready-room check --project trailhead
```

The snapshot reads GitHub and the board and saves what it found.
`check` lists gaps: places where GitHub does not match the contract.
At this point the milestones exist with no items, which is expected.
Run `ready-room serve --project trailhead`, open the address it prints, and look at the Map: the milestones should run left to right in the order of the roadmap, with arrows between them.
If they are stacked in one column, the links from step 4 are missing.
A `BOARD_FIELD_MISSING` gap means a field name in `config.json` does not match the board.

## 6. Give every issue a decision

Write a starting plan from what exists:

```sh
ready-room plan start --project trailhead --out "$HOME/.config/ready-room/trailhead-plan.json"
```

The plan lists every board row and every issue that carries a `ready-room:` label, each with its title, labels, current parent and board facts.
Every decision starts empty.
The plan file must stay outside Git repositories.

The maintainer now gives every issue in the file a decision.
Place every issue that could be roadmap work under the milestone where you believe it belongs, even when the operator has not ruled on it.
The operator reviews the whole roadmap in step 8 and pulls out or moves whatever is wrong, which is faster than approving issues one at a time.

| The issue is | Write |
| --- | --- |
| Roadmap work, agreed or your best judgment | `{ "kind": "approved", "milestone": 7, "scope": "fix", "ref": "Drafted for operator review" }` |
| Work to investigate only | `{ "kind": "investigate-only", "milestone": 7, "ref": "Drafted for operator review" }` |
| Something the operator asked to decide later | `{ "kind": "proposed", "suggestedMilestone": 7 }` |
| Not roadmap work | Move the row to `omitted` with a `reason` |

Nothing is approved on GitHub until step 9, after the operator has agreed to the page.
Use `"parent": N` in place of `"milestone"` to put an issue under another item.
`ref` records where the approval came from, in a few words.
Finished, closed issues get a decision too, because finished work counts toward a milestone's progress.
`"decision": null` means "not looked at yet"; a plan is ready to show the operator when `plan preview` reports an undecided count of zero.

Two kinds of row are handled differently:

- **Milestone issues.** The plan lists them, and they keep `"decision": null`. A milestone is not placed by a plan, any decision on one is refused, and they are not counted as undecided.
- **Board facts.** The lane, dispatch, waiting-on and priority values in the file are a record of what `plan start` read. Editing them changes nothing; change them on the board.

To refresh a plan after the board or the issues have changed, run `plan start` again with a new file name and copy each decision across by issue number.
Keep the old file until the new one previews with no errors.
The complete file format, with an example, is in the [CLI reference](cli.md).

## 7. Set the prioritization strategy and a first briefing

Do this before the operator reviews the page, so the page they see is complete.
Both are local state, and both work while `readOnly` is on.

The strategy is the operator's wording.
Write a file with two headings, `## Goals in priority order` and `## Direction`, where the goals are the lane names used under each milestone's `## Lane` heading.
The goals must be a numbered list starting at 1 (`1. Release path`, `2. Core`); a bulleted list is refused.
If the project already has a written strategy in another form, rewrite it under these two headings.

```sh
ready-room strategy set --project trailhead --file "$HOME/.config/ready-room/trailhead-priorities.md" --approved-by "Trailhead operator"
ready-room briefing set --project trailhead --progress "Roadmap drafted for review." --focus "First milestone." --scope "No scope changes."
```

If the operator has not approved the strategy wording yet, set your draft with `--approved-by "Draft, not yet approved"`, let them correct it on the page in step 8, and set it again with their name once they agree.

## 8. Show the operator the page the plan would produce

First check the plan:

```sh
ready-room plan preview --project trailhead --file "$HOME/.config/ready-room/trailhead-plan.json"
```

The preview sends nothing.
It lists every call an apply would make, undecided issues, missing issues, closed issues, links it will keep, and placements that would break an existing parent link.
Closed issues are information only.
Fix every line under Errors, and give a decision to every issue it lists as undecided, then preview again.

Then open the roadmap page as it would look after the plan is applied:

```sh
ready-room plan page --project trailhead --file "$HOME/.config/ready-room/trailhead-plan.json"
```

`plan page` sends nothing to GitHub and does not change the project's saved roadmap.
It serves the ordinary Ready Room page with a banner saying it is a preview of a plan, and a list of any issues still undecided.
On a board with many issues it reads GitHub for a few minutes before it prints the address; wait for it.
Open the local address it prints, on the same computer.

This page is what the operator reviews.
Do not hand the operator the call list, the plan file, or a summary you wrote yourself.
The operator reads the strategy, the milestones, the items under each, and the Proposed view, and says what to pull out, move or add.
They can say it on the page: "Comment on anything" works here, and each comment reaches the maintainer marked as a comment on the plan.
Nothing else on this page records anything, and nothing is sent to GitHub.

Read the comments with `ready-room inbox --project trailhead`, answer each with `ready-room reply THREAD -`, edit the plan file, and run `plan page` again.
Repeat until the operator agrees.

## 9. Apply the plan

Apply only after the operator has agreed to the page from step 8.
Remove `"readOnly": true` from `config.json`, then:

```sh
ready-room plan apply --project trailhead --file "$HOME/.config/ready-room/trailhead-plan.json"
```

Apply refuses a plan whose preview has errors.
It reads each issue back after changing it, stops at the first failed call, and says what ran, what failed and what was not attempted.
Running it again continues from where it stopped and skips everything already done.

The first time you use Ready Room's write commands on a repository, tell the operator which single issue you will apply first, apply a copy of the plan that decides only that issue, read the result on GitHub, and then apply the full plan.

## 10. Record each milestone's starting size

```sh
ready-room snapshot --project trailhead
ready-room baseline 7 --project trailhead --dry-run
ready-room baseline 7 --project trailhead
```

Run `baseline` once for each milestone issue number.
It records how much work the milestone held at the start, so that later additions show as scope growth.

## 11. Connect notifications

Set `maintainer.notify` in `config.json` to a command, written as a list, that delivers one line of text to the maintainer.
Ready Room runs it and passes the line on standard input when the operator comments or asks for a decision on the page.

```json
{ "maintainer": { "notify": ["deliver-to-maintainer"] } }
```

A configured command is not proof of delivery.
Send one test comment from the page and confirm the maintainer received it.

## 12. Check, brief and open the page

```sh
ready-room snapshot --project trailhead
ready-room check --project trailhead
ready-room briefing set --project trailhead --progress "Roadmap set up." --focus "First milestone." --scope "No scope changes."
ready-room serve --project trailhead
```

Open the local address that `serve` prints, on the same computer.
Setup is finished when `check` exits `0`, or when every remaining gap is one the operator and maintainer have agreed to leave.

## Setting up a second project

Repeat from step 2 with a new project name.
Each project has its own state folder, config, board and plan file.
Nothing is shared between projects.
