# Session context and replacement handoffs

Standing context defines an agent's approved mission, tracker, assignment and authority boundaries.
A checkpoint is its separate, pruned current-state letter to its future self.
Neither document grants authority beyond the user's instructions.

## Multiple exact-session roles in one worktree

Use session enrollment when different agents share a checkout but have different missions.
First initialize the worktree if it is not already registered, preserving any existing context and installation.
Do not change a worktree's default role or standing file to configure a different session.

```sh
pattern-buffer --cwd /absolute/worktree status --harness codex
pattern-buffer --cwd /absolute/worktree init
pattern-buffer --cwd /absolute/worktree session-enroll --harness codex --session SESSION_UUID --context-file /absolute/private/reviewed-standing.md
pattern-buffer --cwd /absolute/worktree status --harness codex --session SESSION_UUID
pattern-buffer --cwd /absolute/worktree validate --harness codex --session SESSION_UUID
```

Use the actual native session ID and `--harness claude` for Claude.
The reviewed standing file uses the `# shared`, `# implementer`, and `# orchestrator` sections, plus an optional section for the selected role.
For a Fleet Coordinator, include `# fleet-coordinator` and pass `--role fleet-coordinator` at enrollment.
For a designer, include `# designer` and pass `--role designer` at enrollment.
Pattern Buffer appends only the selected role's guidance to shared context.
A reviewed update or successor adoption keeps the assigned role.
Omit `--role` to use the exact enrollment's role.
Enrollment copies it to `.context-injector/sessions/codex-SESSION_UUID.md` or `claude-SESSION_UUID.md` and prints the durable enrollment ID and expected path.
The session file completely replaces the worktree standing file for that exact primary session.
Unenrolled sessions retain the existing worktree behavior.
Existing implementer replay continues to use its explicitly selected owner worktree.
When a session-specific parent mission differs from that worktree's default, dispatch refuses to substitute the default; select a dedicated owner worktree containing that parent's approved standing context.
An exact parent without a session binding can use the approved worktree default even when unrelated sessions have records there.
Dispatch refuses fallback when the session directory is unsafe or the exact parent's context file has no registered binding.
This release does not add automatic session-to-child context inheritance or transfer existing child-task ownership.
The installer and existing hooks are reused; enrollment does not restart agents, alter trust or create a worker.

Session context files are private working files, excluded through the repository's local Git exclude file.
Do not commit them or remove another session's file.
For reviewed updates, edit a private input file and repeat `session-enroll` with `--reviewed-update` and an evidence reference.
The supported command validates the final rendered budgets before atomically publishing the update.
The validation result reports header overhead, usable content bytes and remaining bytes for the supplied roles using the future session file path.
If a role exceeds the limit, the command reports those exact values and writes no enrollment.
Direct changes to the registered file are treated as unreviewed until adopted through the supported command.

```sh
pattern-buffer --cwd /absolute/worktree session-enroll --harness codex --session SESSION_UUID --context-file /absolute/private/reviewed-standing.md --reviewed-update --evidence USER_APPROVAL_REFERENCE
```

For an existing designer who was enrolled as an orchestrator, use an explicitly approved reviewed role change from that exact native session.
Set both the expected current role and the new role.
The operation retains the enrollment ID and current checkpoint, and records the previous role in enrollment history.
The same operation with the roles reversed uses the reviewed orchestrator context for an approved rollback.
Ordinary reviewed updates and successor adoption continue to preserve the assigned role.

```sh
pattern-buffer --cwd /absolute/worktree session-enroll --harness claude --session SESSION_UUID --context-file /absolute/private/designer-standing.md --from-role orchestrator --role designer --reviewed-update --evidence USER_APPROVAL_REFERENCE
```

For a new session, enroll the separate checkpoint using its reviewed current-state note.
Keep all existing native compaction thresholds and approvals; do not guess a Codex threshold.

```sh
pattern-buffer --cwd /absolute/worktree checkpoint-enroll --harness codex --session SESSION_UUID --file /absolute/private/reviewed-checkpoint.md
```

## Missing or invalid required context

An explicitly enrolled session must not silently inherit the worktree mission if its own file is missing, unreadable, modified outside publication, malformed or over budget.
The hook emits a blocking `STOP` instruction identifying the exact session, expected path and failure.
It also attempts the existing guarded Hailing Frequencies attention path once per unresolved alarm episode.
Held, refused and uncertain delivery remain distinct from successful submission or actual model receipt.
The hook alarm remains available when stronger delivery is unavailable.

On an alarm, pause product work and preserve running jobs, human holds and evidence.
Use `enrollment-status` for the exact harness and session to diagnose the binding.
An exact session reported as the named pending successor of an approved release is in the expected handoff state.
The successor may complete only the already-authorized recovery: adopt the existing enrollment with its ID, reviewed successor context and release evidence, then follow any required fresh checkpoint setup command and validate the binding.
For an active binding with a changed or invalid file, use `session-enroll --reviewed-update` only with an already user-approved source and evidence.
When the current session's generated file has changed, the hook notice and exact-session `doctor` report name the approved standing source and print the reviewed-update command.
Replace the evidence placeholder with the approved reference.
For an active Fleet Coordinator, `doctor` also checks the conventional harness skill directories for the three Fleet skills.
Confirm model-visible discovery in the native harness skill list.
These steps restore the binding only, and product work stays paused until validation succeeds.
For any unexpected missing or invalid state, missing approval or reviewed input, or failed recovery, notify the context owner through the configured contact workflow.
Do not kill jobs, borrow another mission, create new authority or bypass native input guards.
A model receiving a stop instruction is still different from software mechanically enforcing a pause.

## Replacement ownership

The durable enrollment identifies the seat's continuity; the active binding identifies its current exact harness and session.
A replacement does not automatically inherit authority because it has the same workspace name, model or working directory.
Prepare the replacement's reviewed standing file and a fresh, accurate checkpoint before transferring ownership.
The outgoing owner runs release from its own native session and names the exact intended successor.
Release disables its checkpoint reminders and requests supported cancellation of its known idle timer before retiring the binding.
Unresolved cancellation blocks release and must be reconciled without resubmission or impersonation.

```sh
pattern-buffer --cwd /absolute/worktree enrollment-release --harness codex --session OLD_SESSION --enrollment-id ENROLLMENT_ID --next-harness claude --next-session NEW_SESSION --evidence APPROVED_HANDOFF_REFERENCE
```

To withdraw an unstarted release, the outgoing owner can repeat its exact command with `--abandon`.
Pattern Buffer checks both release markers under the registry lock and keeps the original retry available if either marker shows a partial release.
If neither marker was written and the outgoing binding is still valid, it records the abandonment and rejects a later release using the same evidence.
The intended successor can have an independent enrollment, which the abandonment leaves intact.

The named replacement then adopts from its own native session.
Run `enrollment-status` and `enrollment-adopt` separately, naming your exact harness and session.
The hooks permit these recovery operations when the successor has a pending binding, including when its own checkpoint was already set up.
Adoption must match the pending enrollment ID, assigned role and safe release.
It leaves outstanding required-read and checkpoint recovery receipts to their existing workflows.
It receives a new session-named context file and retains the same durable enrollment ID and historical predecessor identity.
The old binding remains retired and cannot receive the successor's mission or rearm its reminders.

```sh
pattern-buffer --cwd /absolute/worktree enrollment-adopt --harness claude --session NEW_SESSION --enrollment-id ENROLLMENT_ID --context-file /absolute/private/reviewed-standing.md --checkpoint-file /absolute/private/fresh-checkpoint.md --evidence APPROVED_HANDOFF_REFERENCE
pattern-buffer --cwd /absolute/worktree checkpoint-enroll --harness claude --session NEW_SESSION --file /absolute/private/fresh-checkpoint.md
pattern-buffer --cwd /absolute/worktree enrollment-status --harness claude --session NEW_SESSION
```

Adoption does not copy the predecessor's private checkpoint metadata, timers, native approvals or permissions.
Follow the printed checkpoint setup command and verify configuration and eventual model reception separately.
Do not close the predecessor's tab or restart another agent merely because release or adoption succeeded.

## Return to the prior live session

Treat a return as a new handoff with newly reviewed standing context, a fresh checkpoint and its own evidence.
From the current active owner, add `--return-to-predecessor` to `enrollment-release` and name the exact prior session in the same enrollment.
The prior session runs `enrollment-adopt` with the new reviewed inputs and follows its printed checkpoint command.
For an existing checkpoint, save the fresh note and restore only the approved checkpoint settings.
The durable enrollment and its event history stay with the work.
During the pending release, both sessions are held until the named owner adopts.
An ordinary release still refuses a previously bound successor.

## Retire an exact enrollment

Use retirement only with explicit existing authority for this exact target.
The read-only plan names the canonical target worktree and Gitdir, enrollment ID, target harness and session, active Fleet Coordinator caller and worktree, mode, evidence findings and preimage digests.
It does not create locks or change checkpoint, timer, context, default-role or unrelated enrollment state.

Run the plan from the exact active Fleet Coordinator native session and its worktree.
When the target is in another worktree, pass its canonical path with `--operator-worktree` and keep the process working directory inside the coordinator worktree.
The command checks the caller environment, the unique current CMUX session and harness, the identified local surface and workspace, and the matching canonical worktree from CMUX and the process working directory.
It reads the coordinator enrollment and context from that worktree without locking or writing its store.
It also checks the exact active target, its durable enrollment and marker, the existing successor transition, and current CMUX and checkpoint observations.
These cooperative checks do not prove who typed the command or authenticate the supplied authority reference.

```sh
pattern-buffer --cwd /absolute/target-worktree enrollment-retire --harness codex --session TARGET_SESSION --enrollment-id ENROLLMENT_ID --operator-harness codex --operator-session COORDINATOR_SESSION --operator-worktree /absolute/coordinator-worktree --authorization-ref APPROVED_AUTHORITY_REFERENCE
```

Omit `--operator-worktree` when the coordinator and target use the same worktree.
Review the printed plan and findings, then apply only its exact plan digest with the same arguments.

```sh
pattern-buffer --cwd /absolute/target-worktree enrollment-retire --harness codex --session TARGET_SESSION --enrollment-id ENROLLMENT_ID --operator-harness codex --operator-session COORDINATOR_SESSION --operator-worktree /absolute/coordinator-worktree --authorization-ref APPROVED_AUTHORITY_REFERENCE --apply --plan-sha256 PLAN_SHA256
```

Ordinary retirement requires one exact, current, local CMUX owner observation in the `ended` state, bound to the target's canonical worktree and Gitdir.
An exact session observed under another worktree or harness vetoes both retirement modes.
An absent pane, stale idle state, dead process ID or transcript timestamp does not prove termination.
It also requires complete checkpoint timer evidence.
Pattern Buffer currently produces idle timers only for Claude, so Codex can establish that no Pattern Buffer timer producer applies.
Unexpected timer metadata or unreadable Codex checkpoint state fails that proof.
For Claude, the plan reports allowlisted saved timer, request, pending request and reconciled request metadata without continuation bodies.
The supported tooling has no complete Temporal metadata query for an ended Claude owner, so ordinary Claude retirement remains blocked.

An explicitly authorized coordinator override may proceed with adverse or unavailable proof findings.
Use a scoped reference to Tyler's existing authorization and include `--confirm-override`.
Pattern Buffer verifies that the actual caller is the exact active Fleet Coordinator session and stores the supplied authority reference, confirmation and all observed findings in the durable receipt.
Pattern Buffer does not authenticate the referenced authorization, so authority remains an operator responsibility.

```sh
pattern-buffer --cwd /absolute/target-worktree enrollment-retire --harness claude --session TARGET_SESSION --enrollment-id ENROLLMENT_ID --operator-harness codex --operator-session COORDINATOR_SESSION --operator-worktree /absolute/coordinator-worktree --mode coordinator-override --authorization-ref TYLER_AUTHORIZATION_REFERENCE --confirm-override
pattern-buffer --cwd /absolute/target-worktree enrollment-retire --harness claude --session TARGET_SESSION --enrollment-id ENROLLMENT_ID --operator-harness codex --operator-session COORDINATOR_SESSION --operator-worktree /absolute/coordinator-worktree --mode coordinator-override --authorization-ref TYLER_AUTHORIZATION_REFERENCE --confirm-override --apply --plan-sha256 PLAN_SHA256
```

An identity mismatch, duplicate current observation, conflicting active or pending transition, changed preimage or concurrent write vetoes retirement, including override mode.
The operation preserves the enrollment history, current checkpoint, existing successor and all unrelated state, and never manufactures a successor or cancels a timer.
It locks and writes only the target worktree, keeps the exact target identity and existing registry schema as a compatibility pin, records the receipt in that target's marker, and leaves the registry history unchanged.
The plan and receipt retain the coordinator worktree identity and exact CMUX surface and workspace.
The target then emits the normal required-context stop and cannot fall through to another owner or the worktree default.
Older readers continue to validate unrelated enrollment records; the retired target's marker mismatch makes older readers fail closed for that target.

The plan binds the exact target enrollment record and marker, so unrelated enrollment updates do not stale it.
Apply reacquires the target store lock, checks for a pending successor marker, refreshes native and checkpoint evidence, and atomically replaces only the target marker with its receipt.
A stop before publication leaves the target unchanged; a stop after publication leaves a complete receipt that the same plan can return on retry.
The receipt ID is stable for the exact plan, and repeated application returns the same receipt.

## Unresolved ownership fallback

A new native session has no continuity signal from the harness, so Pattern Buffer does not infer that it replaces an existing owner.
An unbound session can run `enrollment-initialize` only when the worktree's default role is approved and no active or pending enrollment holds that role.
That command creates a new enrollment from the approved `context.md` and never reads or moves another session's private files.
When the role is held, the session stays unbound and the approved worktree guidance applies until the owner releases the holder to it, or the holder's supported release names it.
Use `enrollment-check` to see which holder blocks initialization and which command is next.

## Read-only handoff check

```sh
pattern-buffer --cwd /absolute/worktree handoff-check --harness codex --session SESSION_UUID
```

The result separates current standing-context validity, exact-session checkpoint ownership/state and installed hook/runtime compatibility.
Each standing-context role includes the same exact rendered header and content budget used by validation and final rendering.
A missing checkpoint is reported as optional and does not block handoff readiness.
Native session binding and actual model reception are reported as unknown when this local command has no direct evidence.
Use each finding's `next_action` field for the supported follow-up; a settings file or hook preview does not prove native loading or model receipt.
For an exact Claude checkpoint owner the result also shows the existing idle-warning minutes and timer state, if available.
When that warning is disabled, the result prints the supported `checkpoint-config` command as a next action without enabling it.
New Claude checkpoints default to 50 minutes, and existing checkpoints remain unchanged until their owner enables a warning.
An armed timer does not prove that its wake was received.
When the selected hook belongs to another supported runtime, the refusal includes a complete command for an installed compatible CLI only when its bundle and interpreter can be verified locally.
This command does not install, repair, enroll, restart or change native trust.
When no compatible entrypoint is available and installation refuses a damaged or unowned file, preserve that runtime and use the reported same-settings recovery command to install into a new empty runtime.
The recovery command updates the selected harness's owned hook setting while leaving worktree enrollment and checkpoint files in place.
The existing PATH launcher remains unchanged; use the new runtime's `pattern-buffer` launcher by explicit path for commands against the recovered runtime.
Review the harness's normal reload and trust controls after changing the hook command.
The local handoff result still does not prove native hook delivery or model receipt.

## Reliability history

```sh
pattern-buffer --cwd /absolute/worktree reliability --since 7d
pattern-buffer --cwd /absolute/worktree reliability --since 24h --json
pattern-buffer --cwd /absolute/worktree reliability-config --retention-days 30 --max-bytes 20971520
```

Private daily event files live under the user's Starfleet state directory, keyed by canonical worktree identity.
They contain timestamps, session and enrollment identities, lifecycle results, hashes and byte counts, without full standing text, checkpoint bodies or conversations.
The report separates reminder eligibility, hook emission, transport submission, explicitly evidenced receipt and checkpoint publication.
It reports missing history, uncertain compaction provenance and unsupported intervals as unknowns rather than invented success rates.
Publication proves that a note was validated and saved, not that its contents are accurate or sufficiently pruned.

Default retention is 30 days with a 20 MiB per-worktree cap.
Cleanup runs opportunistically during normal tool activity, removing only owned telemetry files.
An inactive worktree is cleaned at its next invocation, not by a new background service or an exact wall-clock deadline.
Keep separately retained investigation evidence under its own retention plan; telemetry cleanup does not own it.
The report can also read existing Hailing Frequencies idle-timer receipts for this worktree without copying continuation bodies or changing that database.
Do not downgrade to a runtime that ignores required session bindings after adopting them; reconcile affected owners and preserve their reviewed files before any rollback.
