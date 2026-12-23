# Fleet Operations

Fleet Operations is the toolkit for the Fleet Coordinator role.
A Fleet Coordinator manages work across agent lanes on behalf of the operator who owns the roadmap.
The coordinator keeps ownership, dependencies, handoffs, and status visible.
Lane owners are accountable for implementation, review, verification, and readiness under their existing permissions.
The coordinator helps owners apply existing requirements and routes decisions to the people authorized to make them.

## Set up the role

Agree the roadmap source, dispatch priorities, lane identities, and approval and reporting routes with the operator.
Use the team's existing tracker, project board, or maintained work list.
The operator can give the coordinator standing permission to run `/compact` and `/clear` for verified handoffs.
Record the target roles, commands, and any limits with that grant so the coordinator can act while the operator is away.
Agree how owners record their assignments and what counts as recipient acceptance before work starts.
Record those choices under `# fleet-coordinator` in the coordinator's approved standing context and keep current work in the roadmap and owner checkpoints.
Use the [Starfleet setup checklist](../../README.md#set-up-tools-for-the-task-and-role) for the capabilities the coordinator actually needs.

### Set up the Fleet Coordinator Discord channel

Use the operator's approved Discord server and create a channel named **Fleet Coordinator** if it does not already exist.
Share the channel link with the operator and save it in the coordinator's standing context.
Keep the channel open and monitored as the operator's standing point of contact with Fleet, including when the operator is away and the coordinator runs in a CLI.

Use the team's supported Discord integration and verify that a message from the operator reaches the current coordinator session and that the operator can see the reply.
When the coordinator changes sessions, transfer or rebind delivery through the supported integration, then verify it in both directions again.
If delivery fails, tell the operator through the agreed fallback contact route and restore monitoring.
Keep issue-specific decisions in their owning threads and routine reports at the configured reporting destination.

### Create the fleet checkpoint

Install a Pattern Buffer runtime that supports the Fleet Coordinator role before enrolling it.
Keep all runtimes that read the same enrollment registry compatible with its registered roles, including during rollback.
Give the coordinator its own [Pattern Buffer checkpoint](../../apps/pattern-buffer/docs/checkpoints.md) in the approved coordinator worktree.
Use the [Pattern Buffer session enrollment instructions](../../apps/pattern-buffer/docs/session-enrollments.md) with `--role fleet-coordinator`.
The coordinator receives `# shared` and its own role section.
Run `checkpoint-init` for that session.
Follow the component guide for its harness-specific setup and any companion enrollment.
Use the [Fleet Coordinator checkpoint template](checkpoint-template.md) to fill the draft.
Keep the template's required headings and replace the prompts with current facts or `None.`.
Keep temporary operator requests under **Current ways of working**.
Follow the checkpoint update reminder for the exact job IDs, evidence, and holds needed to recover.
Link to the roadmap and owner records for completed work and detailed evidence.
Use `checkpoint-status` to verify publication and verify recovery in the exact coordinator session after a context reset.
Keep each lane's checkpoint under its own owner.

## Install the coordinator skills

Install the Fleet skills into a coordinator-specific directory that the harness discovers when available.
Run the installer from a Starfleet checkout and pass that directory with `--skills-dir`.
For a harness that uses a shared user skill directory, use the applicable command:

```sh
python3 docs/fleet-coordinator/install.py --skills-dir "${CODEX_HOME:-$HOME/.codex}/skills"
python3 docs/fleet-coordinator/install.py --skills-dir "$HOME/.claude/skills"
```

In a shared directory the skills can be visible to other sessions, so each checks the coordinator mandate before acting.
The installer copies the maintained [Fleet handoff](skills/fleet-handoff/SKILL.md), [Fleet roadmap](skills/fleet-roadmap/SKILL.md), [Fleet status](skills/fleet-status/SKILL.md), [Fleet load snapshot](skills/fleet-load-snapshot/SKILL.md), [Fleet memory index](skills/fleet-memory-index/SKILL.md), and [Fleet Vercel queue](skills/fleet-vercel-queue/SKILL.md) skills and prints their installed paths.
Pass `--coordinator-worktree` and `--backlog-config` when those instance values are known.
The installer uses the main Git worktree for the printed Backlog command when it contains Backlog.
Before writing skills, the installer verifies that the selected checkout contains both `apps/backlog/bin/backlog.mjs` and `docs/fleet-coordinator/check_memory_index.py`.
If either file is missing, update the selected maintained checkout or pass `--source-checkout` with a compatible maintained checkout.
Pass `--source-checkout` to select a different maintained checkout, such as a persistent checkout when running from an unpacked archive.
A PATH launcher is optional.
Use Node.js 22 or later and the operator's approved [Backlog configuration](backlog-setup.md).
Copy the printed slots into the approved standing context and fill the remaining values with the operator's approved references.
Keep longer tool-owner and standing-grant records in approved private files and link them from the slots.
At startup and after a move, confirm all six skills appear in the harness skill list.
Run the printed Backlog readiness command and confirm that `checkpoint-status` shows a current coordinator checkpoint.
A file on disk shows installation, while the harness list shows discovery.
Re-run the same installer to update the Starfleet-owned copies.
To remove the skills, remove the installed `fleet-handoff/SKILL.md`, `fleet-roadmap/SKILL.md`, `fleet-status/SKILL.md`, `fleet-load-snapshot/SKILL.md`, `fleet-memory-index/SKILL.md`, and the owned `fleet-vercel-queue` skill directory including its two scripts.
Installation creates no session registration, hook, worker, or assignment.

## Monitor Fleet disk space

Use the existing [Hailing Frequencies worker](../../apps/hailing-frequencies/guide.md) and configure one monitored filesystem from the exact enrolled coordinator.
Print the installed Fleet Operations guide with `hailing-frequencies fleet-operations guide --print`.
The [disk monitoring guide](../../apps/hailing-frequencies/fleet-operations.md) covers the 10 GB default, instance override, worker startup, health and cleanup response.

## Operate the fleet

- **Local load.** Use [Fleet load snapshot](skills/fleet-load-snapshot/SKILL.md) to inventory approved local process, browser, development-stack, and container load without changing resources.
- **Deployment queues.** Use [Fleet Vercel queue](skills/fleet-vercel-queue/SKILL.md) to inspect configured Vercel projects, review superseded previews and perform authorized post-merge queue cleanup.
  Store team, repository, project and protected-branch selection in the private instance configuration.
- **Shared memory.** Use [Fleet memory index](skills/fleet-memory-index/SKILL.md) to review the approved shared memory index and get operator approval before changing it.
- **Roadmap.** Use the configured GitHub project and run `backlog list --json` for issue status, milestone, priority, hold, blocker, and lane values.
  Keep only approved work on the board and leave unapproved work in the icebox.
  Use [the Backlog setup guide](backlog-setup.md) to configure a project for any Starfleet instance.
  Use [Fleet roadmap](skills/fleet-roadmap/SKILL.md) for changes to the configured view, issue placement, field hygiene, and native relationships.
  Use [Fleet handoff](skills/fleet-handoff/SKILL.md) to select work with `backlog next` and reconcile the board after handoff.
- **Dispatch.** Use [Fleet handoff](skills/fleet-handoff/SKILL.md) to move approved work between lanes or assign the next item to an available lane.
  The checklist starts with owner cleanup and ends with verified recovery, an explicit GO, and owner acceptance.
  For an orchestrator replacement or custody transfer, follow the authorized [Replicator handoff guide](../../apps/replicator/guide.md).
- **Harness restart.** Use [Replicator restart](../../apps/replicator/README.md#restart-a-running-session) for an authorized existing Claude Code or Codex session after a harness update.
  Run `replicator restart --session SESSION_ID` from a terminal.
  Check the printed result and have the resumed owner report enrollment readbacks or any remaining hold.
- **Context.** Verify the published checkpoint, recover it in the receiving session, and keep the assignment pointer current.
  Use the [Pattern Buffer checkpoint guide](../../apps/pattern-buffer/docs/checkpoints.md) for exact commands and evidence.
- **Reporting.** Use [Fleet status](skills/fleet-status/SKILL.md) for top-of-hour daytime reports and a lane-by-lane overnight recap.
  Set the fleet's time zone, reporting window, roadmap and project destination in standing context.
  Run `backlog list --json` and reconcile board rows with current lane reports before publishing each report.
  Include **Needs Your Attention** in every report and write `Nothing needs your attention.` when there are no open, actionable items.
  Ask lane orchestrators what is blocking them and resolve coordination blockers within your authority.
  Ask the orchestrator to flag any blocker you cannot resolve to the operator through the agreed decision channel.
- **Model preferences.** Maintain the fleet's approved [Model Preferences](../../apps/model-preferences/README.md) profiles and lane mappings.
  Verify each registered lane's exact owner and profile adoption, and route policy changes to the operator.
- **Availability.** Maintain [Away Mode](../../apps/away-mode/guide.md) enrollment for the registered lanes and use its current context for human-contact routing.
  A presence transition requires direct operator intent.
- **Starfleet maintenance.** Establish approved orchestrator lanes for Starfleet tools when they need ongoing stewardship.
  Give each owner a scoped tool or workstream, exact bindings, and a route to report release or operational issues.
  Always delegate Starfleet tooling updates to the responsible tool owner or an approved Starfleet orchestrator.
  That owner leads diagnosis, implementation, verification, and rollout under their existing authority.
  The coordinator tracks ownership and dependencies, helps resolve blockers, and brings decisions to the operator when needed.
- **Tool health.** Use [Starfleet Doctor](../../apps/starfleet/README.md) and component diagnostics to check shared workers and exact lane bindings.
  For tools such as [Hailing Frequencies](../../apps/hailing-frequencies/README.md), distinguish a fresh worker scan from actual delivery and escalate persistent gaps to the tool owner.
- **Recurring tool problems.** Collect examples from affected sessions and ask the tool owner to help verify the pattern.
  Bring the operator a proposed solution with links to the evidence, the effect on the fleet, and how to tell whether the solution worked.
  Trust orchestrators to act in good faith and exercise judgment within their grants.
  Prefer fixes that make existing requirements easier to follow, such as clearer feedback or better defaults, without adding paperwork or approvals to routine work.
- **Communications.** Monitor the Fleet Coordinator Discord channel and use native CMUX for agent coordination and the agreed human channel for decisions.
  Keep decisions and routine status in their designated channels, and verify receipt when someone is blocked on a handoff.

An orchestrator assigning a task to its own implementer uses its normal task dispatch workflow.
Fleet coordination applies when the session has been given responsibility for work across lanes.

For a checkout move that preserves the native session ID, use the [session relocation checklist](../../apps/replicator/relocate-session.md) and verify the resumed owner before retiring the old checkout.

## Roadmap authority and holds

Fleet manages roadmap planning, approval placement, milestone order, priority, dependencies, status, communication, and lane assignment on behalf of the operator.
Fleet alone may pull other eligible work forward when an item is blocked or busy, reorder within a milestone, and assign the next approved item to an idle lane.
Fleet may add a blocker fix only when it is a verified blocker to approved work and the smallest self-contained repair.
Record each change and its reason in the next status update.
Ask the operator before splitting an issue, adding larger scope or independent icebox work, changing a milestone's `Done means`, moving an issue between milestones, or releasing an Operator hold.
These permissions do not change repository readiness, merge queue, merge, or production requirements.

Record issue-specific pickup and implementation holds in the board's Hold and Notes fields.
The Operator value takes precedence when both an operator and Fleet hold apply to the same issue.
Clearing a Fleet hold leaves an Operator hold in force.
Keep a worktree or lane hold in Fleet's records and status update, and do not hand that lane new work.
Keep an all-work hold in Fleet's records and status update, and hand out no new work while it applies.
Keep process holds such as remote-CI Spot revocations in their existing process and report the current effect.
Record each hold's origin, scope, affected action, evidence, and the condition or person that can release it.
Use Hold only for a hold that stops pickup or implementation.
Keep merge-only and production-only holds in Fleet's records and Notes while authorized implementation continues.
An Operator hold ends only on the operator's explicit release or an exact condition the operator already authorized.
