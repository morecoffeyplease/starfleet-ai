# Ready Room guide

Ready Room reads GitHub roadmap issues, derives a consistent snapshot, and checks the roadmap contract.
It does not write to GitHub.
Print this guide with `ready-room guide --print` without GitHub login, project state, locks, or writes.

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

Read a saved roadmap without contacting GitHub:

```sh
ready-room show --project trailhead
ready-room show --project trailhead queue
ready-room show --project trailhead milestone N
ready-room show --project trailhead item N
```

The local snapshot records what the reader observed at its timestamp.
It does not prove that a GitHub user, pull request reviewer, or notification recipient observed anything.

## Maintainer

Initialize a local project configuration, then review the generated defaults:

```sh
ready-room init --project trailhead --repo example-org/trailhead
ready-room doctor --project trailhead
```

Configure the default branch, integration branches, lane source, lane order, review rule, watch thresholds, and optional asks or notification commands in `config.json`.
Use the read-only doctor to inspect installation, GitHub login, config validity, saved snapshot, and configured commands.
The doctor does not send a notification or run the asks command.

Refresh and check the roadmap:

```sh
ready-room snapshot --project trailhead
ready-room check --project trailhead
ready-room check --project trailhead --json
ready-room show --project trailhead item N
```

Snapshot reads GitHub and saves `snapshot.json`, preserving the previous snapshot as `snapshot.prev.json`.
It reads open and closed issues carrying any configured Ready Room label, then follows sub-issue trees under milestone-labeled issues to any depth.
It reads pull requests referenced by those issues' cross-reference events or by an entry's blocked-by pull request suffix.
Unlabelled issues outside those trees and pull requests without one of those references are never read.
Blocker issues outside those trees are not queried for their own details.
Check performs a fresh read and writes nothing.
Exit code `0` means no contract gaps were found, and exit code `3` means one or more gaps were found.
An error reading GitHub exits nonzero and names the failed query when applicable.

## Orchestrator

Before registering work, read the [GitHub contract](docs/contract.md) and use its labels, issue hierarchy, entry syntax, and pull request attribution.
Use GitHub as the source of work and use Ready Room to inspect the derived view.
Run `ready-room check --project trailhead` after a roadmap change and report gap codes without copying private issue text into a handoff.

## Read-only diagnostics

Use `ready-room doctor --project trailhead --json` for a structured local setup report.
The report distinguishes a configured command from observed GitHub or notification delivery.
If a check is unknown, follow its `next` instruction.
Neither `guide --print` nor `doctor` creates state, takes a lock, starts a service, or writes to GitHub.

See the adjacent [README](README.md), [CLI reference](docs/cli.md), [contract](docs/contract.md), and [snapshot guide](docs/snapshot.md) for the complete behavior and schema.
