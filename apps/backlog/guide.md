# Backlog command guide

Backlog operates a configured GitHub Projects board through the GitHub CLI.
Use Node.js 22 or newer and authenticate `gh` for the project and configured repositories.

## Start

Pass the config path with `--config FILE`, set `BACKLOG_CONFIG`, or use `backlog.config.json` in the current directory.
Print this guide with `backlog guide --print` without a config file or Git checkout.
Check local setup with `backlog doctor --json`.
Run `backlog list --json` to confirm project access and read the current board.

## Read and dispatch

Use `backlog list [--lane NAME] [--json]` to read board issues in milestone and priority order.
In the canonical Backlog view, keep milestone and numeric priority ahead of status.
Keep Status visible and turn off Show hierarchy so every delivery issue has its own Backlog row.
Use the configured Trackers view for umbrella issues.
Use `backlog next [--lane NAME] [--count N] [--json]` to see issue-eligible work and dependency read gaps.
`backlog next` excludes tracker cards, including umbrella trackers.
Candidates must be open, Ready, unheld, unassigned, and free of open native GitHub blockers.
An open native blocker on a tracker ancestor also withholds its delivery issues.
Candidates need a numbered delivery milestone and a numeric priority.
Pickup order is ascending milestone number, then ascending priority within that milestone.
Incomplete tracker-label, ancestry and native dependency reads withhold the affected issue.
`--lane` sets the intended recipient context for unassigned candidates.
Fleet checks lane, worktree, and all-work holds before handoff, and a lane context does not prove availability.
Use `backlog check [--json]` to report the nine backlog hygiene rules.
Use native GitHub issue dependencies as the blocker source.
For instances that still show the legacy Blocked by field, `backlog check --fix [--dry-run]` refreshes only that projection from complete native reads.
Use `OWNER/REPO#NUMBER` when an issue number appears in more than one configured repository.

## Change the board

Every write supports `--dry-run` and prints each planned change.
Use `backlog add ISSUE --milestone NAME --before ISSUE` to approve an issue from the icebox.
Use `backlog remove ISSUE` to return a board item to the icebox.
Use `backlog move ISSUE --milestone NAME --before ISSUE` to change milestone and pickup order.
Use `backlog hold set ISSUE --by operator|fleet --note TEXT` and `backlog hold clear ISSUE` for issue-level holds.
Use `backlog depend add ISSUE --blocked-by ISSUE` or `backlog depend remove ISSUE --blocked-by ISSUE` for native dependencies.
Use `backlog milestone add|rename|describe|order` to maintain milestone options.

## Migrate

Use `backlog migrate preview --out FILE` to preview an import from legacy roadmap issues, including issues labeled `ready-room:milestone` and `ready-room:approved`, as JSON or Markdown.
Review every row and discrepancy before setting `approved` to `true` in the preview data.
Confirm each proposed icebox move with `approvedAction: "icebox"`.
Keep the companion `FILE.undo.json` created by preview and apply.
Use `backlog migrate apply --file FILE --dry-run` to inspect a migration before applying it.
Use `backlog migrate undo --file FILE.undo.json` to restore the saved board state where GitHub permits.
The configured Backlog and Trackers views need a one-time manual sort setup.
