# Fleet Coordinator

A Fleet Coordinator manages work across agent lanes on behalf of the person who owns the roadmap.
The coordinator keeps ownership, dependencies, handoffs, and status visible.
Lane owners still run their own implementation, review, and verification under their existing permissions.

## Set up the role

Agree the roadmap source, dispatch priorities, lane identities, and approval and reporting routes with the roadmap owner.
Use the team's existing tracker, project board, or maintained work list.
The operator can give the coordinator standing permission to run `/compact` and `/clear` for verified handoffs.
Record the target roles, commands, and any limits with that grant so the coordinator can act while the operator is away.
Agree how owners record their assignments and what counts as recipient acceptance before work starts.
Record those choices in the coordinator's approved standing context and keep current work in the roadmap and owner checkpoints.
Use the [Starfleet setup checklist](../../README.md#set-up-tools-for-the-task-and-role) for the capabilities the coordinator actually needs.

## Install the coordinator skills

Install both skills when setting up a Fleet Coordinator.
Pass a skill directory that the coordinator's harness discovers.
For a coordinator using Codex or Claude Code with their default user skill directories, use the applicable command from a Starfleet checkout:

```sh
python3 docs/fleet-coordinator/install.py --skills-dir "${CODEX_HOME:-$HOME/.codex}/skills"
python3 docs/fleet-coordinator/install.py --skills-dir "$HOME/.claude/skills"
```

Use a coordinator-specific skill directory where the harness supports it.
In a shared directory the skills can be visible to other sessions, so each checks the coordinator mandate before acting.
The installer copies the maintained [Fleet handoff](skills/fleet-handoff/SKILL.md) and [Fleet status](skills/fleet-status/SKILL.md) skills and prints their installed paths.
Read the installed files or ask the harness to list its skills to check discovery.
Re-run the same installer to update the Starfleet-owned copies.
To remove the skills, remove the installed `fleet-handoff/SKILL.md` and `fleet-status/SKILL.md` you own.
Installation creates no session registration, hook, worker, or assignment.

## Operate the fleet

- **Roadmap.** Keep an agreed source of truth for what is ready, owned, blocked, or complete.
  Resolve contradictions with the owner of the work or the roadmap.
- **Dispatch.** Use [Fleet handoff](skills/fleet-handoff/SKILL.md) to move approved work between lanes or assign the next item to an available lane.
  For an orchestrator replacement or custody transfer, follow the authorized [Replicator handoff guide](../../apps/replicator/guide.md).
- **Context.** Verify the published checkpoint, recover it in the receiving session, and keep the assignment pointer current.
  Use the [Pattern Buffer checkpoint guide](../../apps/pattern-buffer/docs/checkpoints.md) for exact commands and evidence.
- **Reporting.** Use [Fleet status](skills/fleet-status/SKILL.md) for top-of-hour daytime reports and a lane-by-lane overnight recap.
  Set the fleet's time zone, reporting window and project destination in standing context.
- **Communications.** Use native CMUX for agent coordination and the agreed human channel for decisions.
  Keep decisions and routine status in their designated channels, and verify receipt when someone is blocked on a handoff.

An orchestrator assigning a task to its own implementer uses its normal task dispatch workflow.
Fleet coordination applies when the session has been given responsibility for work across lanes.
