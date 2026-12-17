# Backlog command reference

Use `--config FILE` before the command, or set `BACKLOG_CONFIG`.
All board and issue reads paginate through the cursor declared by each GraphQL query.
JSON output is available for `list`, `next`, `check`, and migration preview files ending in `.json`.
Every write accepts `--dry-run` and prints the planned change.
Issue arguments accept a positive issue number or `OWNER/REPO#NUMBER` when configured repositories contain duplicate numbers.

| Command | Behavior |
| --- | --- |
| `backlog list [--lane NAME] [--json]` | Lists board issues in milestone and priority order with status, holds, blockers, and lane. |
| `backlog add ISSUE --milestone NAME --before ISSUE` | Adds approved icebox work to a milestone and sets its status and priority. |
| `backlog remove ISSUE` | Removes an issue from the project board and returns it to the icebox. |
| `backlog move ISSUE --milestone NAME --before ISSUE` | Moves an issue and calculates a priority between its neighbors. |
| `backlog hold set ISSUE --by operator\|fleet --note TEXT` | Sets the issue hold and preserves hold notes in Notes. |
| `backlog hold clear ISSUE [--by fleet\|operator]` | Clears the selected issue hold and keeps any other active hold. |
| `backlog depend add ISSUE --blocked-by ISSUE` | Adds a native GitHub blocked-by relationship. |
| `backlog depend remove ISSUE --blocked-by ISSUE` | Removes a native GitHub blocked-by relationship. |
| `backlog milestone add --name NAME --before NAME` | Adds a milestone option and renumbers the full option list. |
| `backlog milestone rename NAME --name NEW` | Renames an option and resubmits every option with its existing id. |
| `backlog milestone describe NAME --text TEXT` | Changes the milestone option description. |
| `backlog milestone order NAME...` | Reorders every milestone option while retaining its id and item values. |
| `backlog next [--lane NAME] [--count N] [--json]` | Lists ranked, open, Ready, unheld, unassigned delivery issues by milestone number and then numeric priority. Excludes trackers and open blockers on an issue or its tracker ancestors. Reports incomplete label, ancestry or dependency reads. |
| `backlog check [--json]` | Reports missing ranks, duplicate ranks, ordering errors, cycles, stale blockers, undocumented holds, icebox blockers, missing lanes, and status mismatches. |
| `backlog check --fix [--dry-run] [--json]` | Writes only Blocked by values whose native dependency read is complete. |
| `backlog migrate preview --out FILE` | Writes a Markdown or JSON row-by-row migration preview and companion undo manifest. |
| `backlog migrate apply --file FILE [--dry-run]` | Requires an approved preview, its undo manifest, and explicit approval for every icebox proposal. |
| `backlog migrate undo --file MANIFEST [--dry-run]` | Restores board values, membership, options, labels, and views where the API permits. |
| `backlog doctor [--json]` | Checks local installation and configuration without connecting to GitHub. |
| `backlog guide --print` | Prints the maintained guide without configuration or Git access. |

Milestone option names begin with a two-digit order prefix.
Priority numbers are spaced by one hundred within a milestone.
Priority renumbering affects only the destination milestone and happens only when insertion has no integer gap.
Trackers use the configured label, which defaults to `tracker`.
`backlog next` reads the board, tracker labels and live issue dependencies, so Fleet checks lane, worktree, and all-work holds before handoff.
Issue holds live in Hold and Notes.
Lane, worktree, all-work, merge-only, and production-only holds remain in Fleet's own records.
