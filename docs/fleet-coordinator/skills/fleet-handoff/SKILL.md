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
Use [Fleet roadmap](../fleet-roadmap/SKILL.md) for issue placement, native relationships, and board readback.

## Before dispatch

1. Run `backlog next --lane LANE --json` to get issue-eligible candidates in milestone and priority order.
   `backlog next` reads only the board and live issue dependencies, so check Fleet's all-work, worktree, and lane holds before handoff.
   A `--lane` value sets the intended recipient context and does not prove that the lane can take work.
   Use the fleet's priorities, dependency rules, and approval routes.
   Check the accountable lane or owner and the condition for work to proceed before treating an item as ready.
   Withhold candidates whose dependency read is incomplete until Fleet confirms the native links.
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
6. Record the receiving Lane and In Progress Status on the project board after the owner accepts.
   Run `backlog list --json` to verify the board values and update the lane's assigned-work pointer through its supported path.
   Keep any verified waiting or decision condition visible beside the owner in Notes.
   Mark an item unassigned if it has no owner, and mark uncertain ownership or conditions as needing confirmation.
   Use the roadmap skill to record actual dependencies in GitHub and use Notes for unlinked conditions.
   Clear a condition after verifying it has passed, then reassess readiness under existing holds.
   Retain standing mission and policy unless the operator approves a reviewed update.
   Record the new assignment in the published checkpoint.
   If a checkout or delivery control needs owner setup, use its maintained procedure and verify the result before implementation.

## Holds before handoff

Issue-level pickup and implementation holds live in the project's Hold and Notes fields.
Skip every issue with a Hold value, and keep all active issue holds in Notes with their release condition.
The Operator value takes precedence when an operator and Fleet hold apply to the same issue.
Clearing a Fleet hold leaves an Operator hold active.
Lane, worktree, and all-work holds live in Fleet's own records and status updates.
Do not hand a held lane new work, and do not hand out new work during an all-work hold.
Process holds such as remote-CI Spot revocations follow their existing process and scope.
Merge-only or production-only holds stay in Fleet's records and Notes while authorized implementation may continue.
Record each hold's origin, scope, affected action, evidence, and release condition.

## Dispatch and acceptance

Once recovery is verified, release the work to the exact receiving owner through the configured agent channel.
Use the recovered continuation or briefing and confirm the roadmap item, scope, base and isolation, holds, expected evidence, and where to report.
Verify explicit acceptance and that the recipient can see the assignment and recover its context.
A queued or delivered message alone does not prove acceptance.
Record the assignment, recovery evidence, and acceptance in the existing handoff record.
Keep unresolved ownership or release authority visible until its owner resolves it.
