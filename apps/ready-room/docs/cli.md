# Ready Room CLI reference

The installed command is `ready-room`.
Every project command accepts `--state DIR` to select a state root and `--project NAME` when its usage includes a project.
Data commands accept `--json` for one structured JSON document on standard output.
Errors are written to standard error.

## Commands

| Command | Arguments | Effect |
| --- | --- | --- |
| `ready-room guide --print` | `--print` | Prints the installed guide without reading state. |
| `ready-room doctor` | `[--project NAME] [--json]` | Reads installation, GitHub login, local config, snapshot, and command configuration without writing or sending. |
| `ready-room init` | `--project NAME --repo OWNER/REPOSITORY [--json]` | Writes a starter local `config.json`. It refuses to replace an existing project config. |
| `ready-room snapshot` | `--project NAME [--json]` | Reads GitHub and the configured asks source, then saves the snapshot and previous snapshot. |
| `ready-room check` | `--project NAME [--json]` | Reads GitHub and the configured asks source, then reports gaps without writing state. |
| `ready-room show` | `--project NAME [milestone N \| item N \| queue] [--json]` | Reads only the saved snapshot. |
| `ready-room --help` | `--help` | Prints command usage. |

`guide` does not accept `--json` because its output is Markdown.
`doctor` exits `0` when its local checks are known, and `4` when a required diagnostic is unknown.
`init`, `snapshot`, and `show` exit `0` when successful.
`check` exits `0` when no gaps exist and `3` when one or more gaps exist.
Invalid arguments, invalid config, missing files, and read failures exit nonzero.

## Output examples

A human-readable queue view looks like this:

```text
To do:
  #37 Prepare the Trailhead map
In progress:
  #18 Verify the sample route
Done in the last 24 hours:
  #38 Complete the sample checklist
```

The structured queue example is run against the Trailhead fixture snapshot:

<!-- example: ready-room show --project trailhead queue --json -->
```json
{
  "project": "Trailhead",
  "queue": {
    "todo": [37],
    "inProgress": [18],
    "done": [38]
  }
}
```

## Snapshot fields

The snapshot includes `version`, `takenAt`, and `project`.
`milestones` contains derived milestone records, and `items` contains entries and item status.
`prs` contains the candidate pull requests and their derived stages.
`asks` contains configured questions and whether they await the operator.
`lanes` contains the ordered lane summary.
`watch` contains exactly `stuck`, `bottleneck`, `quiet`, and `idleLane` lists.
`queue` contains ordered `todo`, `inProgress`, and `done` issue-number lists.
`proposed` lists proposed item numbers, and `parked` lists parked items and their destination.
`changes` contains `since`, `entriesDone`, `stageMoves`, `added`, `removed`, and `splits`.
`gaps` contains checker records with `code`, `ref`, and `message`.

## State and safety

State defaults to `$XDG_DATA_HOME/starfleet-ai/ready-room` or `~/.local/share/starfleet-ai/ready-room`.
`READY_ROOM_HOME` sets the same state root as `--state`.
State must remain outside a Git repository.
`guide`, `doctor`, `check`, and `show` do not create locks or state files.
Only `init` and `snapshot` write local state.
No command in this slice writes to GitHub.

## Checker gap codes

The checker can report `PR_UNATTRIBUTED`, `ENTRY_UNNUMBERED`, `ENTRY_DUPLICATE_ID`, `MILESTONE_NO_KIND`, `MILESTONE_CHARTER_EMPTY`, `MILESTONE_NO_LANE`, `MILESTONE_NO_ITEMS`, `ITEM_UNCONFIRMED`, `ASK_NO_ISSUE`, `ROUND_COMMENT_MALFORMED`, `SPLIT_TOOK_NO_ENTRIES`, and `DEPENDENCY_CYCLE`.
