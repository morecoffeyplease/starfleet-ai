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

## New work assignment

1. **Close out the previous assignment.**
   Compare the delivered result with the issue's full accepted scope.
   Ask the outgoing owner whether they filed follow-up issues for this assignment and request links or an explicit none.
   Check each issue against the configured roadmap using Fleet Roadmap.
   In the configured operator decision channel, group any off-roadmap follow-ups with their issue links and a short description, and ask which should be added.
   Record missing owner replies and unanswered placement decisions in the existing closeout record or checkpoint and keep them visible until resolved.
   Add and rank only the issues the operator approves.
   Record what shipped and retain each unfinished slice with an accepted successor or a ranked Ready item before releasing the lane.
   If the work is paused, record the next pickup action and any dependency.
   Mark the item Done only when the accepted scope is complete or the operator has agreed to track or defer the remainder.
   Have the lane owner clean up retired resources through supported procedures.
   If the instance uses Vercel, use [Fleet Vercel queue](../fleet-vercel-queue/SKILL.md) to check for queued previews of the verified merged pull request under the configured cleanup authority.
   Preserve live jobs, unpushed work, required evidence, and anything held.
2. **Confirm the next assignment and recipient.**
   Use `backlog next --lane LANE --json` to find approved candidates in roadmap order.
   Before preparing a handoff, the coordinator reads each candidate's issue body, relevant comments, and linked approved plans or decisions for prerequisites that must be complete before work can start.
   Compare those prerequisites with GitHub's native Blocked by links and check the current state of the prerequisite issues.
   When a confirmed, unfinished start prerequisite is missing a native link, resolve both issue identities and run `backlog depend add ISSUE --blocked-by PREREQUISITE` using the configured roadmap.
   Read back the native link in GitHub, then rerun candidate selection in roadmap order before proceeding.
   Board priority, shared-file overlap, and merge-only sequencing alone do not establish a start prerequisite.
   If a possible start prerequisite or its GitHub issue is unclear, record what needs confirmation and leave that candidate unassigned until it is resolved.
   Verify scope, acceptance evidence, overlapping file owners, and any existing lane, worktree, or all-work hold.
   An incomplete dependency read or a lane argument does not establish readiness.
   Bind the receiving lane to its exact native session and surface.
   Use the applicable supported workflow for any ownership or custody transfer.
3. **Verify the checkout and tool readiness.**
   Have the receiving owner verify a clean, isolated checkout on the agreed current base and identify any shared writer or stack.
   Verify Hailing Frequencies enrollment for the exact session, Pattern Buffer assignment and checkpoint readiness, and the applicable Policy Guard seat or checkout registration.
   Verify the owner can submit through the configured Warp Drive scheduler when the assignment needs managed CPU work.
   Use `starfleet doctor --json` and the relevant component's read-only checks.
   Compare relevant installed runtimes with the currently approved release or rollout pin.
   If a required capability or fix is missing, use the component's supported upgrade with its authorized owner, then recheck the receiving session or route.
   Preserve working compatible installations and live services during handoff.
4. **Record issue ownership, assignment, and mission.**
   Verify the issue is assigned to the operator's configured GitHub account where that is the agreed convention.
   Record the receiving lane and any waiting condition on the roadmap.
   Have the owner update the Pattern Buffer assignment pointer and its owned mission, then publish the new checkpoint.
   Verify it names the issue, scope, base, next action, jobs and retained evidence and holds.
   The new assignment starts after verified recovery and GO.
   These routine handoff steps are part of assignment and do not set a board Hold.
5. **Compact and verify recovery.**
   Verify the same live owner is idle, the composer is empty and there is no draft, dialog or human-input hold.
   Claude Code can display a suggested prompt in an empty composer.
   If the native interface or the operator has not already confirmed that the visible line is a suggestion, send one Backspace to the exact idle pane under the operator's authorization and compare the prompt before and after.
   If the line stays unchanged and you can confirm the keystroke reached the composer, the displayed line is a suggestion and the input is empty.
   If the readback cannot distinguish an ignored keystroke, type one temporary character without submitting it.
   Confirm the character appears alone, remove it with Backspace, and verify the composer is empty or the suggestion has returned.
   If the initial Backspace removes a character, restore that character only if its identity and position are certain, then stop.
   Stop for other input, a dialog, an active turn, or any result that leaves the composer state uncertain.
   Use the standing guarded-compaction grant if available, otherwise have the authorized actor compact.
   For an authorized pane, use `cmux --json paste --workspace WORKSPACE_ID --surface SURFACE_ID --submit -- '/compact'`.
   Honor a native refusal and report the concrete hold.
   After compaction, direct the same session to the published checkpoint and required reads.
   Verify its matching checkpoint and read receipts before implementation.
   Use `/clear` only for a separately authorized clean break with a supported plan for any successor bindings and retained obligations.
6. **Send GO and verify acceptance.**
   Send an explicit, scoped GO to the recovered owner through the configured agent channel.
   Include the first action, the applicable approval limits and the evidence to return.
   Require explicit acceptance and confirmation of the first delivery action before marking the item In Progress.
   Leave a queued assignment in Ready until an owner can start it.
   Read back the roadmap through the roadmap skill and record the acceptance with the existing handoff evidence.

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
