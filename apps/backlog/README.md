# Backlog

Backlog is a small Node.js command for operating a GitHub Projects roadmap.
The GitHub project is the only backlog state.
The command has no server, page, worker, or local database.
Migration previews and undo manifests are written only to paths the operator supplies or to their documented companion path.

## Requirements

Use Node.js 22 or newer and GitHub CLI with access to the configured project and repositories.
The command calls GitHub only through `gh api graphql` and `gh api`.
It never prints GitHub credentials.

## Configuration

Copy [config.example.json](config.example.json) to an operator-selected file and edit its project, repositories, field names, option names, tracker label, views, and legacy migration field names.
Pass that file with `--config FILE` or set `BACKLOG_CONFIG`.
Without either setting, Backlog reads `backlog.config.json` from the current directory.
Configuration is read only and is not created or changed by the command.
Issue arguments accept a number or `OWNER/REPO#NUMBER` when configured repositories have duplicate issue numbers.

The example uses the invented Trailhead project with owner `example-org` and project number `7`.
Each configured field role maps to the exact field name on the project.
Single-select roles also map the role keys to exact option names.
The migration section names the fields and old Dispatch values used when importing legacy roadmap records.

## Use

Run `node apps/backlog/bin/backlog.mjs --config FILE help` for the command list.
Run `node apps/backlog/bin/backlog.mjs --config FILE guide --print` for the installed usage guide.
Run `node apps/backlog/bin/backlog.mjs --config FILE doctor --json` for read-only local diagnostics.
Run `npm test` from this directory to test against the synthetic `gh` executable.
Run `npm run check:live-schema` from this directory before the first real migration apply and after changing any GraphQL operation.
The live-schema command sends every operation in `lib/` to GitHub with an empty variables object, so GitHub validates each document without executing it; missing-variable validation errors are ignored.
Run it explicitly because it is not part of `npm test`.
Applying a migration writes its refreshed undo manifest to a new timestamped file and prints that path; pass the printed path to `migrate undo --file`.

The Fleet Coordinator is the only writer of the custom backlog fields.
Follow [Fleet Roadmap](../../docs/fleet-coordinator/skills/fleet-roadmap/SKILL.md) for placement, native dependencies, and saved-view readback.
The coordinator keeps native lane ownership, repository readiness, and existing approval authority in force.
Lane owners continue to use their authorized issue, pull request, review, verification, merge, and production workflows.
Backlog does not grant session, resource, merge, or production permissions.

## Setup

Follow the [new instance setup guide](../../docs/fleet-coordinator/backlog-setup.md) to create or adopt a project, configure its fields and views, and run the first hygiene check.
Use the [command reference](command-reference.md) for every supported command and dry-run behavior.

Backlog has no session registration, shared worker, hook, or delivery route to install.
