# Hailing Frequencies: safe setup

This guide helps you confirm your exact CMUX identity and use the machine's existing Hailing Frequencies installation safely.
Use the machine's existing `~/.local/bin/hailing-frequencies` launcher and default state directory.
Do not create a second state directory or start a duplicate `supervise` worker.
Use `hailing-frequencies status` to inspect saved enrollment and `hailing-frequencies health` for recent scans with complete target coverage.
If health reports incomplete coverage, inspect `status` for targets whose inboxes could not be read.
Run `starfleet doctor --json` from your exact session to check whether a fresh worker scan covers your own route.
Run `hailing-frequencies doctor` to list registrations whose panes are absent from CMUX and retain their records for owner review.
An opted-in Codex native queue can report `busy_codex_turn` while coordinator escalation waits for the turn to end or reach the configured ceiling.
Use `hailing-frequencies escalation-policy` to check the ceiling in seconds.
An unrelated missing target can leave the fleet warning in place while your session has intended delivery.
If your intended delivery is blocked, check your exact target row and send scope in `status`.
A fresh scan is required after upgrading the worker.
Confirm actual delivery separately with the exact message or timer receipt.
Neither establishes permission to start another worker; if worker availability is unclear, ask the existing owner or operator instead.

The default Hailing Frequencies install includes the `agent-notify` Discord conversation command and its skill.
Use `python3 apps/hailing-frequencies/install.py --skip-agent-notify` from a Starfleet AI checkout to keep a separate Agent Notify command.
Use `agent-notify guide --print` for private Discord setup, credentials, forum permissions, and a bounded reply-receipt check.
Agent Notify uses the existing Discord Watch installation and worker when present; it does not start another worker.

## Recover after a hook generation change

When your native session has a new hook start, preserve the existing enrollment and any outstanding receipts.
If the same Claude or Codex session resumed on another pane in the same workspace, the custody guide explains when to name the retired pane with `--from-surface`.
If an operator approves adoption of specific retained Discord Watch threads or Temporal Beacon timers, follow `discord-watch guide --print` under **Explicit current-generation custody adoption**.
Use its exact preview, prepare, accept and apply commands from the owning session.
The plan preserves the original Hailing cutoff and receipt history and identifies the selected obligations.
Wait for the completed adoption receipt, then verify actual delivery by receiving an exact message or timer from that session.

## Idle continuation timers

Temporal Beacon shares this existing worker and exact-session enrollment.
Use `temporal-beacon set --after-idle 50m --message 'Refresh the checkpoint before possible idle compaction.'` for one continuation after native inactivity.
Activity postpones delivery, and receipt completes the timer; do not rearm it from its own wake.
Unknown activity, human-input holds and replaced sessions prevent submission.
Run `temporal-beacon doctor` before relying on delivery and read [the timer guide](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/temporal-beacon.md) for details.

## Claude inbox wakes with finite native coverage

The default Hailing reminder route remains a guarded CMUX prompt.
From the exact enrolled Claude session, explicitly opt that inbox into project-local Stop and StopFailure hooks:

```sh
hailing-frequencies inbox-wake enable --session YOUR_CLAUDE_SESSION_UUID --project-dir /absolute/project
hailing-frequencies inbox-wake status --session YOUR_CLAUDE_SESSION_UUID
```

The enable command changes only this enrolled session's Hailing reminder route and the selected project's `.claude/settings.local.json`.
It does not change Claude permissions, global settings, Codex delivery, timers, Discord Watch, Pattern Buffer, or escalation routing.
Claude may require its own native project trust confirmation before loading project hooks; resolve that only in Claude's supported UI.
After a restart, recover the exact Hailing enrollment first, then rerun this enable command from the current Claude owner in the same project to refresh the saved process.
The old process must have ended and unresolved inbox wake events must be reconciled before that refresh.
After an operator-approved [custody adoption](../discord-watch/guide.md#explicit-current-generation-custody-adoption) completes for this exact Claude session, the following command uses its operation ID and plan digest to refresh both the enrollment and inbox-wake process pins.

```sh
hailing-frequencies inbox-wake refresh --session YOUR_CLAUDE_SESSION_UUID \
  --operation-id OPERATION_UUID --plan-digest PREVIEW_DIGEST
```

Run this from the adopted native Claude owner in the same canonical project, after the predecessor process has ended.
Hailing checks the completed approval plan and committed Hailing adoption event in its own receipt database, the preserved target and cutoff, and the live native owner and receiving guards.
Refresh requires a unique current CMUX projection for the adopted session and an absolute native worktree path that resolves to the adopted project.
Unresolved events with proven earlier generation, process birth and creation time remain held in the ledger, including those from an earlier pane.
Unresolved current or predecessor generation events and ambiguous event provenance block refresh.
The command updates both process pins together, preserves all receipts and events, and uses the existing local project hooks.
Repeating it with the same proof and exact process is safe.
Each native Stop or StopFailure callback parks a finite waiter for up to eight hours, and `status` reports whether recent coverage exists and its `covered_until` deadline.
The existing Hailing worker continues to scan the inbox; this hook adds no persistent worker or duplicate service.
The wake path requires the exact active Claude session, surface, workspace, process birth tuple, enabled native message receiving, and a unique active hook record.
A recognized empty composer or unsent draft can qualify when the exact native Claude record is active and CMUX has no live lifecycle entry for its pane.
Opt-in requires an empty composer, while the native wake and receipt can preserve a recognized draft.
Unknown composer input, conflicting lifecycle signals, human-input waits, approval dialogs, and identity, generation, permission or receiving holds still prevent delivery.
The hook wakes Claude and leaves message content delivery to the native CMUX inbox hooks.
Use the supplied `hailing-frequencies ack --native-delivery` command only for IDs received through those hooks.
The command verifies native delivery and returns a local acknowledgment without repeating the content or editing the composer.
Leave any message that did not appear unacknowledged.
`status` distinguishes no callback or expired coverage from an empty pending-event ledger.
An uncertain feedback outcome is retained and is not replayed automatically.
Disabling removes the marked project hooks only when no other opted-in Hailing Claude session uses that same project.
If the project hook is shared, it remains available to the other opted-in session.
Disable this exact route from its enrolled Claude session while preserving pending events and receipts:

```sh
hailing-frequencies inbox-wake disable --session YOUR_CLAUDE_SESSION_UUID
```

Configured opt-in and recent hook coverage are delivery evidence only; neither proves receipt, reading, or task completion.

## Claude Code and Codex weekly quota alerts

Run `temporal-beacon quota` for both weekly readings, or use `--provider claude` or `--provider codex` for one.
From your exact enrolled Claude or Codex session, use `temporal-beacon quota-watch --message 'Review the new Claude weekly quota reading.'` to wake on changes in the local weekly allowance.
Add `--at-or-below 3` for one alert per reset at 3% remaining or less.
Use `temporal-beacon quota-status` to check the source and alert state, and `temporal-beacon quota-stop` to end the watch.
For a Codex threshold alert, run `temporal-beacon quota-watch --provider codex --at-or-below 3 --message 'Review Codex weekly quota.'`.
Pass `--provider codex` to check or stop the Codex watch independently.
The existing Hailing worker needs send coverage for your session, a fresh Claude Code status-line cache for Claude and a signed-in Codex CLI for Codex.
Receive a quota alert with the command in its wake and apply only the operator's approved continuation.
See [quota watch setup](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/temporal-beacon.md#watch-claude-code-weekly-quota).
For one shared Claude account, use the [opt-in worktree quota default](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/temporal-beacon.md#set-a-worktree-quota-default) to defer a manual handoff reminder until the exact owner is idle.

## Identify the exact session

Run `cmux current --json --limit 200` and `cmux --id-format both --json tree --all`.
Match your actual harness session identity to its CMUX panel or surface UUID and workspace UUID.
Use the harness's reported identity, such as Codex's `CODEX_THREAD_ID` or OpenCode's exact `ses_` session ID, rather than choosing another visible agent.
In `cmux current`, match your own `agents[].session_id` and harness `kind`, then use that item's `projections[].panel_id` and `workspace_id` for enrollment.
The panel ID is the current terminal surface; do not substitute `stable_surface_id` or `durable_surface_id`.
Use the IDs CMUX reports; do not infer them from a workspace title, project folder, parent session, or helper terminal.
If the view is incomplete, the session is missing, or the identities disagree, stop and report the observed mismatch.

## Enroll only your own session

Enroll the exact session you are using, with its actual harness and surface:

```sh
hailing-frequencies enroll --harness claude --surface YOUR_SURFACE_UUID --session YOUR_SESSION_UUID --label YOUR_LABEL
hailing-frequencies enroll --harness codex --surface YOUR_SURFACE_UUID --session YOUR_SESSION_UUID --label YOUR_LABEL
```

Run the command matching your harness and replace each placeholder with the observed value.
Do not use `--include-existing`; enrollment should cover messages created after enrollment.
Prefer self-enrollment for your own exact session.
A coordinator may help enroll another session only with explicit operator authorization and the exact observed session, surface, and workspace identities.
If the session is already enrolled unchanged, keep its existing cutoff and receipts.
After enrollment, run `hailing-frequencies status` to confirm that the exact session is listed.
Enrollment confirms saved configuration only; it does not prove a reminder reached or was read by the agent.

### Check process continuity after a hook generation change

New verified Claude and Codex enrollments save the native process ID and kernel birth time when CMUX and the operating system agree.
Existing enrollments without a saved process identity remain ineligible for continuity proof.
From the exact enrolled owner, run:

```sh
hailing-frequencies generation-check --session YOUR_SESSION_UUID
```

The report distinguishes the same process, a changed hook generation with the same process, a different process, missing enrollment evidence, and held checks.
It reports evidence only and does not change the enrollment, timers, Discord ownership, or delivery.
Use the existing approved custody workflow when recovery is required.

Add `--consumer-report` to inspect Hailing, Temporal Beacon, Discord Watch, and Claude inbox-wake eligibility after a proven same-process generation change.
The command reports `eligible`, `held`, or `not_applicable` with a reason for each consumer.
Hailing reports when preserving the original cutoff also requires retaining previously eligible source messages.
It holds when an earlier generation timestamp would widen prior source eligibility or when a delivery attempt is unresolved.
The preview requires exact retained timer evidence for the original canonical worktree and holds on a worktree change or missing worktree proof.
It checks active Discord threads against their exact stored owner and gateway recovery epoch.
It holds transferred ownership histories and unresolved delivery, including unreceived replies on closed threads.
It checks the existing Claude Stop lease and holds on ambiguous or unresolved wake evidence.
The default Discord Watch state is the `discord-watch` directory beside Hailing's state directory.
Use `--discord-state-dir PATH` with `--consumer-report` when inspecting a different configured Discord Watch state directory.
Eligibility describes the captured state and requires no writes, sends, or consent changes.

## Opt one Codex session into native queued attention

The default delivery path remains CMUX paste.
From the exact enrolled Codex session, use the observed `CODEX_THREAD_ID` to opt in that one target:

```sh
hailing-frequencies transport --session CODEX_THREAD_UUID --use codex_queue
```

The route change requires the exact CMUX surface, workspace, session generation, an empty composer, enabled native receiving, and a Codex CLI that advertises `codex queue --thread UUID --message TEXT`.
If a pane move left an old workspace value in the Codex environment, run the same command from the exact native Codex session.
The route change requires one active native hook session for that process and agreement between the current workspace, hook, and enrollment.
If verification fails, check the exact binding and use the supported recovery workflow before retrying.
Only that target changes; this option is unavailable for Claude or OpenCode.
After opt-in, Hailing Frequencies reminders, Temporal Beacon timers, and Pattern Buffer `attention-once` events for this target use the exact-thread Codex queue.
The queue can preserve a known composer draft, but unknown input state, approvals, permission prompts, human-input holds, and identity or generation mismatches still stop delivery.
A confirmed draft can block terminal typing while the native queue delivers without touching the composer.
An exact-thread queue confirmation means the CLI accepted the message; it does not prove receipt or action by the agent.
Uncertain submissions are not replayed automatically.

Discord Watch keeps an exact transport snapshot for each thread, so it holds new wakes until you run `discord-watch recover THREAD_ID` for each registered thread owned by this session and verify with `discord-watch managed THREAD_ID`.
After recovery, Discord Watch wakes for those threads use the selected transport.
To restore CMUX paste, run `hailing-frequencies transport --session CODEX_THREAD_UUID --use cmux` from the same exact session while the composer is empty.
The route change preserves pending work and receipts.
After the rollback route change, run `discord-watch recover THREAD_ID` for each registered thread owned by this session, then verify with `discord-watch managed THREAD_ID`.
Recovery preserves queued replies and prior attempts; uncertain and awaiting-receipt groups are never submitted again automatically.

## Opt one Claude session into native queued attention

From the exact enrolled Claude Code session in stock CMUX, run:

```sh
hailing-frequencies transport --session CLAUDE_SESSION_UUID --use claude_cmux_queue
```

CMUX delivers queued events through its native agent hooks while preserving a recognized unsent composer draft.
The live process, native session generation, exact surface, workspace, and message receiving must all agree.
Unknown input, permission prompts, human holds, and stale owners still block delivery.
Queue admission confirms that CMUX accepted the message.
Verify actual delivery and each tool's separate receipt before expanding a rollout.
An uncertain attempt remains recorded for reconciliation.

This opt-in covers timers, managed Discord reply wakes, Hailing reminders and escalations sent to this target, and Pattern Buffer one-shot attention.
An existing Claude inbox wake opt-in still handles that session's inbox reminders through its existing hook.
After a route change, recover each managed Discord thread from its exact owner and verify the saved route.
Restore CMUX paste from the same owner with `hailing-frequencies transport --session CLAUDE_SESSION_UUID --use cmux`, then recover and verify the threads again.
Pending events and receipts are preserved.

### Replace an ended session on your pane

For Claude or Codex on the same CMUX pane and workspace, use the exact enrolled predecessor from `hailing-frequencies status` and the exact current identity from CMUX.

```sh
hailing-frequencies replace --harness claude --surface YOUR_SURFACE_UUID --session YOUR_SESSION_UUID --from-session ENROLLED_PREDECESSOR_UUID --label YOUR_LABEL
```

Select your actual harness and run this from the successor.
CMUX must positively identify the predecessor as ended and the successor as the current owner.
The replacement starts a fresh cutoff and preserves the predecessor's history.
Active timers, unresolved native inbox messages, open or unresolved Discord Watch conversations, and coordinator registrations require an explicit handoff.
Use the explicit handoff for nonstandard Discord Watch state locations.
Confirm the new registration with `hailing-frequencies status` and check `warp-drive owner-args` from the successor when using Warp.

### OpenCode self-enrollment

OpenCode uses `hailing-frequencies opencode-enroll` with a private binding manifest supplied by the Model Preferences worker.
The manifest fields are `session_id`, `expected_server_pid`, `session_directory`, `worktree_directory`, `cmux_workspace_uuid`, `cmux_surface_uuid`, and `parent_task_id`, plus `api_url` and `password_file`.
Optional `delivery_policy` accepts `native_empty_composer` or `api_sidechannel`; omission selects `native_empty_composer`.
The policy is stored with the enrolled target, and changing it requires explicit unenrollment and reenrollment.
The manifest and password file must be absolute regular files owned by you with mode `0600` or stricter and no symlink.
The password file contains the OpenCode loopback API password, and the password itself never belongs in the manifest, command arguments, or logs.
Before the initial task, the managed OpenCode launcher must seed `CMUX_AGENT_LAUNCH_KIND=opencode`, `OPENCODE_SESSION_ID`, `CMUX_SURFACE_ID`, and `CMUX_WORKSPACE_ID` through the supported per-session API environment after CMUX placement.
The OpenCode server does not inherit the TUI's CMUX environment, so enrollment refuses to infer caller identity from server process variables, working directory, or manifest fields alone.
Run self-enrollment as a command launched by the exact OpenCode TUI on its owning CMUX surface with those three values present:

```sh
hailing-frequencies opencode-enroll --manifest /absolute/private/opencode-binding.json --label YOUR_LABEL
```

Enrollment verifies the exact current OpenCode hook record, matching CMUX surface and workspace, matching API session and server PID, matching worktree, session generation, and enabled native messaging.
It may register the exact session while that API session is busy because registration records identity rather than send readiness.
Each delivery still requires an inactive API session with no pending inbox, permission, or form state, and it rechecks all native composer and human-input guards.
The default policy requires an explicitly empty composer.
The experimental `api_sidechannel` policy permits only `empty`, `draft`, or `unknown` composer classifications and sends an explicit queue request with resume enabled.
Both policies still require exact agent and terminal identity, an active native lifecycle, exact current and hook owner, no blocking input, no human-input obligation, active native receiving, an inactive API session, and empty API inbox, permission, and form lists.
Passive API sessions without a current visible-TUI hook record, a session observed on another surface, or any mismatch remain held.
The default policy holds when CMUX reports OpenCode `surface.input_state` as `unknown`.
The API does not expose composer drafts, and `api_sidechannel` is an explicit experimental choice to queue work without claiming that the composer is empty.
The opt-in never bypasses missing or mismatched identities, dialogs, disabled receiving, active API work, or pending inbox, permission, or form state.

## Hand off coordinator routing

For an authorized coordinator handoff, use `hailing-frequencies status` to confirm the outgoing session UUID in `config.coordinator` and both exact session UUIDs in `config.targets`.
Keep both enrollments and run the command from the exact incoming Claude or Codex session on its enrolled CMUX surface and workspace.

```sh
hailing-frequencies coordinator-handoff --from-session OUTGOING_SESSION_UUID --session INCOMING_SESSION_UUID
hailing-frequencies status
```

Hailing checks the incoming native caller, enrolled hook generation, and readiness for its saved delivery transport.
An active custody adoption hold on either enrollment blocks the command.
If the saved pointer names a different coordinator or is empty, read `status` and reconcile the expected outgoing owner before any new handoff.
An identical retry from the verified incoming session returns `changed: false` if the pointer already names that session.
Confirm `config.coordinator` names the incoming UUID and both enrollments are still listed.
The command updates only the coordinator pointer for future routing and preserves enrollment fields, cutoffs, settings, receipts, native inbox records, timers, and Discord thread ownership.
The readback confirms saved routing only.
If Fleet Operations disk monitoring is configured, the incoming coordinator must separately follow the [Fleet Operations configuration procedure](fleet-operations.md#configure) to restore disk alert routing.

## Receive an authorized handoff

1. Read the private handoff packet and confirm the exact outgoing session, the threads you are authorized to receive, and any retained obligations.
   From the incoming session, run `hailing-frequencies status` and follow [exact-session enrollment](#enroll-only-your-own-session) if needed.
   Reuse a matching enrollment without changing its cutoff or receipts.
   If the outgoing binding is still on the same surface, use the [self-service replacement](#replace-an-ended-session-on-your-pane) only after its custody checks pass.
   If obligations still need transfer, keep the outgoing binding and use a separate authorized incoming surface.
2. Run `discord-watch status` to check the recorded owner and pending work for each named thread.
   From the exact enrolled incoming session, transfer each authorized thread and verify the resulting owner.

   ```sh
   discord-watch transfer THREAD_ID --from-session OUTGOING_SESSION_UUID
   discord-watch managed THREAD_ID
   ```

   For OpenCode, use the owning TUI and exact session as described in `discord-watch guide --print`.
   If the thread already belongs to your verified current generation, keep it and use the recorded result.
   If a transfer may have succeeded, check `managed THREAD_ID` and `status` before deciding whether another attempt is appropriate.
   Use the existing thread and preserve queued replies and uncertain submissions.
3. When a transferred reply is due, receive its exact group from the incoming session using the supplied Discord Watch command.
   Record the receipt in the handoff packet.
   If there is no reply to receive, record delivery as unobserved and keep the verified registration.
   Leave the outgoing session's native CMUX messages and receipts with that session.
4. Keep the outgoing Hailing Frequencies registration while it still supports a timer, pending reply, native inbox obligation, or other unresolved custody.
   After those obligations settle, the outgoing owner can run `hailing-frequencies unenroll --session OWN_SESSION_UUID` and verify removal with `status`.
   If that session is unavailable, a coordinator needs explicit authority and verified dispositions before removing the exact stored registration.
   Record verified transfers, retained obligations, and any refusal in the existing packet.
   Keep the last verified owner when a required check is unresolved.

These steps can succeed independently.
An enrollment, transfer, or submitted wake gives no evidence that the incoming owner saw a reply.
Use `discord-watch guide --print` for receipt and recovery details.

## Checkpoint attention

The stronger Pattern Buffer compaction warning requires that session's Pattern Buffer checkpoint registration.
See the [Pattern Buffer checkpoint guide](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/pattern-buffer/docs/checkpoints.md) for that separate setup.
Optional Hailing Frequencies attention delivery also requires this exact Hailing Frequencies session enrollment.
During an eligible pressure warning, Pattern Buffer makes one Hailing Frequencies attempt with a three-second timeout.
The urgent Pattern Buffer warning remains the fallback if the delivery is busy, held, unavailable, timed out, or uncertain.
The hook does not retry the event; do not erase receipts or use a new key to force an uncertain submit again.
`submitted` means CMUX confirmed a guarded submit or OpenCode's API admitted an exact user message, not that the agent received, read, or acted on it.

## Preserve holds and permissions

Current binding, human-input, and native messaging guards must pass for delivery.
Approvals, missing identities, disabled messaging, active API work, pending inbox, pending permission or form state, and unknown guard obligations are reasons to stop and report under either delivery policy.
The default policy also holds draft and unknown composer classifications.
Do not clear a hold, force terminal input, change CMUX socket policy, widen permissions, or install hooks to bypass a refusal.
If the sandbox or another permission boundary denies an operation, preserve state and report the exact error to the operator or an explicitly authorized coordinator.
Do not widen permissions or impersonate another session to get past a denial.

## Read more

See the Hailing Frequencies README sections on [installation](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/README.md#install-without-activating), [session enrollment](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/README.md#enroll-exact-sessions), and [delivery safeguards](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/README.md#delivery-and-safeguards).

## Fleet Operations disk monitoring

The existing sending worker can sample one filesystem per instance and alert the exact enrolled Fleet Coordinator.
Run `hailing-frequencies fleet-operations guide --print` for setup, threshold, health and recovery.
