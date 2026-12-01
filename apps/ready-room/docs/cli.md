# Ready Room CLI reference

The installed command is `ready-room`.
Every project command accepts `--state DIR` to select a state root and `--project NAME` when it reads or writes project state.
Commands that print data accept `--json` and write one JSON document to standard output.
Errors are written to standard error with a nonzero exit code.

## Commands

| Command | Arguments | Effect |
| --- | --- | --- |
| `ready-room guide --print` | `--print` | Prints the installed guide without reading state. |
| `ready-room doctor` | `[--project NAME] [--json]` | Reads installation, GitHub login, local config, snapshot age, prioritization strategy, briefing age, and command configuration without writing or sending. |
| `ready-room init` | `--project NAME --repo OWNER/REPOSITORY [--json]` | Writes a starter local `config.json` and refuses to replace an existing project config. |
| `ready-room snapshot` | `--project NAME [--json]` | Reads GitHub and the configured asks source, reconciles the Queue, then saves the snapshot and previous snapshot. |
| `ready-room check` | `--project NAME [--json]` | Reads GitHub and the configured asks source, then reports contract gaps and Queue proposals without writing state. |
| `ready-room show` | `[--project NAME] [milestone N \| item N \| queue \| strategy] [--json]` | Reads the saved snapshot in plain text or JSON. |
| `ready-room note` | `ISSUE --project NAME --next TEXT [--blocked TEXT] [--json]` | Saves the issue's next step and optional blocker wording. |
| `ready-room briefing set` | `--project NAME --progress TEXT --focus TEXT --scope TEXT [--json]` | Saves the three briefing sections and copies the current snapshot to `snapshot.briefing.json`. |
| `ready-room briefing render` | `--project NAME [--json]` | Prints the briefing as Markdown in Progress, Focus, Needs your attention, Scope changes, then lane order. |
| `ready-room queue move` | `ISSUE (--before ISSUE \| --after ISSUE \| --first \| --last) --reason TEXT --project NAME [--json]` | Moves an item in the stored Queue and records the required maintainer reason. |
| `ready-room queue confirm` | `ISSUE... --project NAME [--json]` | Accepts the proposed place of one or more items. |
| `ready-room next` | `--project NAME [--lane NAME] [--json]` | Prints the first unblocked, unparked, non-proposed item available to the requested lane. |
| `ready-room strategy show` | `--project NAME [--json]` | Reads the local prioritization strategy. |
| `ready-room strategy path` | `--project NAME [--json]` | Prints the absolute local prioritization strategy path. |
| `ready-room strategy set` | `--project NAME --file FILE --approved-by NAME [--json]` | Saves the approved prioritization strategy and keeps exactly one previous version. |
| `ready-room --help` | `--help` | Prints command usage. |

`guide` does not accept `--json` because its output is Markdown.
`doctor` exits `0` when its local checks are known, and `4` when a required diagnostic is unknown.
`init`, `snapshot`, `show`, `note`, `briefing`, `queue`, `next`, and `strategy` exit `0` when successful.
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

The snapshot includes `version`, `takenAt`, `project`, `milestones`, `items`, `prs`, `asks`, `lanes`, `strategy`, `watch`, `queue`, `proposed`, `parked`, `changes`, and `gaps`.
`strategy` contains `path`, `ranking`, `direction`, `updatedAt`, and `approvedBy`.
`watch` contains `stuck`, `bottleneck`, `quiet`, `idleLane`, and `offStrategy` lists.
`queue.todo` contains records with `number`, `reason`, `proposed`, and `moved`.
`queue.inProgress` and `queue.done` contain issue number lists.
`changes` contains `since`, `entriesDone`, `stageMoves`, `added`, `removed`, and `splits`.
The [snapshot reference](snapshot.md) documents every field and derivation rule.

## State and safety

State defaults to `$XDG_DATA_HOME/starfleet-ai/ready-room` or `~/.local/share/starfleet-ai/ready-room`.
`READY_ROOM_HOME` sets the same state root as `--state`.
State must remain outside a Git repository.
`guide`, `doctor`, `check`, `show`, `briefing render`, and strategy reads do not create locks or state files.
Snapshot, note, briefing set, Queue changes, and strategy set write local state atomically.
No command in this slice writes to GitHub.

## Checker gap codes

The checker can report `PR_UNATTRIBUTED`, `ENTRY_UNNUMBERED`, `ENTRY_DUPLICATE_ID`, `MILESTONE_NO_KIND`, `MILESTONE_CHARTER_EMPTY`, `NO_MILESTONES`, `MILESTONE_NO_LANE`, `MILESTONE_NO_ITEMS`, `ITEM_UNCONFIRMED`, `ASK_NO_ISSUE`, `ROUND_COMMENT_MALFORMED`, `SPLIT_TOOK_NO_ENTRIES`, `DEPENDENCY_CYCLE`, `QUEUE_ORDER_STALE`, `STRATEGY_MISSING`, `STRATEGY_GOAL_UNRANKED`, `STRATEGY_GOAL_FINISHED`, and `STRATEGY_NAMES_CLOSED_MILESTONE`.
