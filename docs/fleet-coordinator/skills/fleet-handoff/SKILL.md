---
name: fleet-handoff
description: Hand off approved roadmap work across agent lanes as the authorized Fleet Coordinator. Use for a lane's next assignment or an ownership transfer, excluding an orchestrator's normal dispatch to its own implementer.
metadata:
  starfleet-owner: fleet-coordinator
---

# Fleet handoff

Use this skill only when the operator or approved standing context identifies this session as the Fleet Coordinator.
An orchestrator dispatching work to its own implementer follows its existing dispatch workflow.
Skill discovery alone grants no assignment, resource, merge, or production authority.

## Before dispatch

1. Read the fleet's configured roadmap source and select approved work that an available lane can start.
   Use the fleet's own priorities, dependency rules, and approval routes.
   Check the accountable lane or owner and the condition for work to proceed before treating an item as ready.
   Agree the scope, current revision and target base, isolation, dependencies, acceptance evidence, and any work the lane must return to afterward.
2. Identify the current and intended owners by exact native session and surface.
   Check for live jobs, held decisions, and shared writers.
   For ownership or custody transfers, use the applicable tool's supported workflow before transferring its resources.
3. Ask the receiving lane owner to rewrite and publish its checkpoint with the specific new assignment before any context reset.
   Verify it names the agreed work, its scope and next action, and carries forward relevant prior work, active jobs, evidence, and holds.
   Record whether work must wait for recovery and acceptance before starting.
   A draft or a publication timestamp alone is insufficient.
4. Use `/compact` when the receiving session must retain its identity or any session-bound obligations.
   Use `/clear` for a clean break when the harness supports it and you have a supported plan to establish the new session's bindings.
   If reset could strand an enrollment, checkpoint, required read, live job, or timer, keep the session and compact or arrange the supported handoff first.
   If the operator grants the coordinator standing permission for these commands, use the supported guarded submit on the exact receiving pane without asking again for each handoff.
   Check the live owner is idle, the visible prompt is empty, and no draft, permission dialog, or human-input hold is present.
   For an authorized CMUX pane, use `cmux --json paste --workspace WORKSPACE_ID --surface SURFACE_ID --submit -- '/compact'`.
   Substitute `/clear` only when the clean-break conditions above are met.
   Treat a suggestion as an empty prompt only when the supported interface distinguishes it or the operator confirms it.
   Preserve live work, never force submission, and honor any refusal from the native tool.
   Without that grant, have the authorized actor take the action.
   If context or input is ambiguous, or if recovery remains unavailable, hold the handoff and state the concrete gap.
5. Once the reset completes, verify the exact receiving session and surface and send the next prompt through the configured agent channel.
   After `/compact`, send a short continuation prompt pointing to the published checkpoint, applicable required reads, and the specific next action.
   After `/clear`, establish the new session's binding through the supported setup and send a self-contained briefing with the mission, approved assignment, base, isolation, evidence, dependencies, and holds.
   Ask the receiving owner to recover the checkpoint and report the required read receipts before starting implementation.
   Verify recovery in the exact receiving session.
6. Update the roadmap ownership and the lane's assigned-work pointer through their supported paths.
   Keep any verified waiting or decision condition visible beside the owner in the existing roadmap fields.
   Mark an item unassigned if it has no owner, and mark uncertain ownership or conditions as needing confirmation.
   Use linked dependencies where supported, with direct links to shareable blockers or evidence and short text for unlinked conditions.
   Clear a condition after verifying it has passed, then reassess readiness under existing holds.
   Retain standing mission and policy unless the operator approves a reviewed update.
   Record the new assignment in the published checkpoint.
   If a checkout or delivery control needs owner setup, use its maintained procedure and verify the result before implementation.

## Dispatch and acceptance

Once recovery is verified, release the work to the exact receiving owner through the configured agent channel.
Use the recovered continuation or briefing and confirm the roadmap item, scope, base and isolation, holds, expected evidence, and where to report.
Verify explicit acceptance and that the recipient can see the assignment and recover its context.
A queued or delivered message alone does not prove acceptance.
Record the assignment, recovery evidence, and acceptance in the existing handoff record.
Keep unresolved ownership or release authority visible until its owner resolves it.
