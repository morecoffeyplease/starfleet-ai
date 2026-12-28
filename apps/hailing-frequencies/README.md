# Hailing Frequencies

Hailing Frequencies watches native CMUX message queues and prompts explicitly enrolled Claude Code and Codex agents to check overdue messages.
Its bounded OpenCode path accepts an exact `ses_` binding manifest and sends only through the authenticated loopback API after the native session, API, and receiving guards pass.
The default `native_empty_composer` policy requires CMUX to report an explicitly empty composer.
An explicit experimental `api_sidechannel` policy queues OpenCode attention while the composer state is `draft` or `unknown`, while retaining the exact session, surface, worktree, generation, receiving, API-idle, inbox, permission, form, and human-input guards.
OpenCode's supported TUI plugin API does not expose composer draft contents, so this opt-in does not infer or claim that the composer is empty.
It is a local Python 3 standard-library CLI, with an observe-only default, opt-in supervised monitor, and independent health alerts.
The default monitor does not own messages, mark another agent's messages read, poll Discord, install harness hooks, change models, or grant task authority.
An explicit Claude inbox-wake opt-in adds project-local Stop hooks for one enrolled Claude session and only changes how Hailing reminder notices reach that inbox.
`hailing-frequencies doctor --starfleet-json` and `temporal-beacon doctor --starfleet-json` are bounded read-only contracts for Starfleet Doctor; they inspect local configuration and heartbeat files without locks, database creation, or worker startup.
Fresh heartbeat evidence does not independently prove that a worker process is alive now.

Temporal Beacon adds durable agent wake timers to this same worker.
Read the [Temporal Beacon guide](temporal-beacon.md) for `--after`, `--at`, `--every`, time-based `--until`, receipt, installation, and diagnosis, or load its [agent skill](skills/temporal-beacon/SKILL.md).
Timer delivery uses the existing enrolled-session guards and opt-in send scope; unread-message reminder timing remains separate.

The same worker can send a guarded wake when the local Claude Code weekly allowance changes or reaches a configured threshold.
Set up a [Claude Code weekly quota watch](temporal-beacon.md#watch-claude-code-weekly-quota) from the exact enrolled session that should receive it.

The Hailing installer also installs the `agent-notify` Discord conversation command, its [setup guide](agent-notify-guide.md), and its [agent skill](skills/agent-notify/SKILL.md).
Print its setup instructions with `agent-notify guide --print` before creating Discord configuration or a worker.
Agent Notify keeps its existing private configuration and thread routing state, and registers posts with the existing Discord Watch worker when available.
Use `--title` for the topic.
When a Discord message mentions GitHub work, link to the exact issue or pull request in the body as shown in the [agent skill](skills/agent-notify/SKILL.md#format-the-body-for-discord).
Agent Notify adds the worktree short name and pings the configured user on every new thread, including FYI.
Use `agent-notify reply THREAD_ID --ping` to ask for action in an existing thread and a plain reply for a silent update.
Use repeatable `--attach FILE` options on `open` and `reply` to upload up to 10 readable regular files per message, with a default limit of 10 MiB per file and 25 MiB total.
Set `AGENT_NOTIFY_MAX_ATTACH_BYTES` to change the per-file limit in bytes.
For an attention route owned by a local chat, Agent Notify prints absolute file paths for that chat and does not upload the attachments.
`agent-notify doctor --starfleet-json` inspects private file permissions and credential presence locally without sourcing the shell configuration, calling Discord, or writing its cache.
The local check cannot verify a live Discord webhook, token, account, or forum tags, so intended delivery remains unknown.
A separate `discord-cleanup` command previews and deletes selected archived, Closed threads from the configured Agent Notify forum.
Print its [cleanup guide](discord-cleanup.md) with `hailing-frequencies discord-cleanup guide --print`.

## Start here

Print the concise [safe setup guide](guide.md) from any directory, before initialization, with `hailing-frequencies guide --print`.

An ordinary peer message can remain queued while its recipient works.
The default Hailing Frequencies route sends a short attention prompt through the recipient's guarded terminal input path.
The prompt uses one safety line and an exact inbox reader command that carries the selected message IDs.
The monitor never copies message bodies into its database or logs.
Recipients preserve each sender's request scope and existing holds, and address actionable requests at a safe checkpoint without canceling running work solely because a reminder arrived.

An exact Codex or Claude session with confirmed idle activity and an empty composer can get its first reminder on the next scan.
The worker rechecks idle readiness immediately before reserving an early reminder, and preserves the selected transport, normal safety guards, per-recipient cooldown and durable attempt records.
Working sessions and unknown idle states retain the 300-second guarded reminder threshold.
The default scan interval is 30 seconds, the per-recipient cooldown is 600 seconds per prompt kind, and escalation starts after 900 seconds.
These are configurable initial defaults, not a claim that the operator has approved a fleet-wide timing policy.
Changing a timing setting requires stopping the monitor and editing its private `config.json` before restarting.
`init` also accepts `--remind-after`, `--escalate-after`, `--cooldown`, and `--interval`, all in seconds.

## Opt one Claude session into queued delivery

From the exact enrolled owner in stock CMUX, run `hailing-frequencies transport --session CLAUDE_SESSION_UUID --use claude_cmux_queue`.
CMUX admits the wake to its native agent inbox while leaving the terminal composer alone.
The route supports recognized drafts, while approvals, human-input holds, unknown input, and changed ownership still block admission.
Temporal Beacon and Discord Watch keep their exact-owner receive commands, and each retry or uncertainty rule remains in effect.
The native message itself is excluded from Hailing's source inbox scan to prevent a reminder loop.
An existing Claude inbox wake opt-in keeps using its own finite native hook for inbox reminders.
See the [setup guide](guide.md#opt-one-claude-session-into-native-queued-attention) for exact rollout and rollback commands.

## Opt one Claude inbox into finite native wake coverage

The default Claude reminder route remains a guarded CMUX prompt.
From the exact enrolled Claude session, `hailing-frequencies inbox-wake enable --session CLAUDE_SESSION_UUID --project-dir /absolute/project` opts only that session's Hailing inbox reminders into its native Stop and StopFailure hook.
The command writes marked hooks to that project's `.claude/settings.local.json` and stores the exact Claude session, CMUX surface and workspace, and process birth tuple in Hailing's private config.
It does not change Claude permissions, a global Claude setting, Codex delivery, timers, Discord Watch, Pattern Buffer, or escalation routing.
Use `hailing-frequencies inbox-wake status --session CLAUDE_SESSION_UUID` to inspect explicit opt-in, current native hook coverage, its `covered_until` deadline, and pending inbox wake events.
Each native Stop or StopFailure callback owns a finite eight-hour waiter that ends at its displayed deadline, on SessionEnd, or when the exact owner or input guard fails.
Known empty input and a known unsent draft are eligible only with the exact active Claude process, no human-input wait, enabled native inbox receiving, and a unique current process record.
For this native hook route, opt-in, delivery, and inbox receipt verify the exact live Claude process and its recognized composer.
Opt-in requires an empty composer.
Unknown composer input, approval dialogs, human-input or permission holds, ambiguous process ownership, changed generation, and disabled receiving prevent delivery.
An accepted callback wakes Claude and leaves message content delivery to the native CMUX inbox hooks.
From the exact recipient session, acknowledge only IDs whose message content appeared through CMUX, using the supplied `hailing-frequencies ack --native-delivery` command.
The command checks CMUX delivery metadata and records a local acknowledgment without printing message content or changing native queue state.
If the native hook fails to deliver a message, leave it unacknowledged.
`pending_events` with `coverage` set to `unarmed`, `expired`, `stale`, or a refusal state shows work waiting without a current waiter.
`pending_events` counts only events a future exact hook may claim, while `event_counts` also shows claimed, signaled, resolved, and uncertain events.
Inspect both fields because zero pending events does not resolve an uncertain or already-claimed wake.
An uncertain hook feedback result is retained and is never automatically replayed.
After a completed, approved custody adoption, the current exact Claude owner can use `hailing-frequencies inbox-wake refresh --session CLAUDE_SESSION_UUID --operation-id OPERATION_UUID --plan-digest PREVIEW_DIGEST` to refresh both the enrollment and wake process pins.
The command checks the shared Hailing custody journal, exact adopted target, canonical project, and native process evidence, and preserves all existing receipts and wake events.
Unresolved events from a proven earlier generation remain held while current, predecessor, or ambiguous unresolved events block this refresh.
See the [inbox-wake guide](guide.md#claude-inbox-wakes-with-finite-native-coverage) for the exact-owner recovery conditions.
Use `hailing-frequencies inbox-wake disable --session CLAUDE_SESSION_UUID` from that exact session to disable this route while preserving pending events and receipts.
The command removes Hailing's marked project hooks when no other opted-in Hailing Claude session uses that same project; it preserves a shared hook needed by another opted-in session.
The opt-in is configured state, while `covered` status is recent waiter evidence; neither status proves that Claude received, read, or acted on a message.

## Install without activating

For idle-aware continuations, Temporal Beacon supports `set --after-idle 50m --message TEXT` using the same worker.
It is one-shot, postpones delivery on native activity and checks inactivity again immediately before guarded submission.
See [idle scheduling semantics](temporal-beacon.md#scheduling-semantics); no additional service or enrollment scope is created.

From the repository root:

```sh
python3 apps/hailing-frequencies/verify.py
python3 apps/hailing-frequencies/install.py
hailing-frequencies init
hailing-frequencies status
```

The installer copies the source, the read-only OpenCode session adapter, printable guides, and skills to an immutable SHA-256 directory under `~/.local/share/starfleet-ai/hailing-frequencies/` and writes the owned launchers `~/.local/bin/hailing-frequencies`, `~/.local/bin/temporal-beacon`, and `~/.local/bin/agent-notify`.
It prints immutable paths for the Temporal Beacon and Agent Notify skills.
Follow [Temporal Beacon skill registration](temporal-beacon.md#enable-agent-discovery) or the Agent Notify guide to make the selected skill discoverable in a harness.
Removing a development worktree therefore does not remove the installed runtime.
Installation starts no process and changes no Claude, Codex, CMUX, Discord, or launchd settings.
Use Python 3.9 or newer on macOS or another POSIX host with `fcntl`.
Use a current CMUX build providing `current`, `surface.input_state`, native message listing/settings, and JSON `paste --submit` results.
Claude Code must support the host's immediate-send key; the initial pilot used v2.1.312.

## Discord conversation cleanup

The cleanup command is independent of the Hailing monitor and is opt-in for each run.
It uses the existing private Agent Notify bot token and configured forum ID, with no token or webhook argument.
It selects archived threads that have the `Closed` tag and no `Open` tag, whose archive timestamp is within the explicit UTC start-inclusive and end-exclusive range.
It preserves threads with unknown or newer last-message activity and rechecks each selected thread immediately before deletion.

Print its instructions before configuration or use:

```sh
hailing-frequencies discord-cleanup guide --print
```

The workflow writes a private preview with the exact selection and SHA-256 confirmation, then deletes only after a separate `apply` command receives that hash.
Every deletion is followed by a GET confirmation, and an exclusive metadata journal prevents replay after an interrupted or uncertain run.
The command permanently removes whole Discord threads and their messages.
It requires no worker restart or enrollment change and leaves local Agent Notify and Discord Watch history and subscriptions untouched.
Discord Watch may report `remote_missing` for a deleted thread, which is separate from a credential failure or local retirement.
See the [cleanup guide](discord-cleanup.md) for the date variables, private plan location, and recovery behavior.

If a separately installed Agent Notify is already working, use `python3 apps/hailing-frequencies/install.py --skip-agent-notify`.
The option leaves the Agent Notify command untouched during installation and uninstallation.

## Enroll exact sessions

Run `cmux current --json --limit 200` and `cmux --id-format both --json tree --all` to observe the actual harness session, surface, and workspace.
Do not guess identities from a workspace title, inherit a parent's identity for a child, or enroll helper terminals.
Claude and Codex enrollment validates CMUX's current projection, the harness hook record, the workspace, the session generation, native receiving settings, and an empty composer.
If CMUX sees the terminal without a pane agent entry, the shared guard also verifies a unique live process with matching kernel birth evidence.
That guard also serves Temporal Beacon ownership, current-generation Discord Watch custody, and ordinary Hailing attention.
CMUX still decides whether it can submit a paste.
Claude additionally requires the active session binding for that surface.
Enrollment uses the exact current session and recognized composer even when agent lifecycle fields are unavailable.
Omitted historical child-session records do not block a positively identified current owner; a missing exact owner or a truncated whole-surface snapshot still refuses enrollment and sending.
If enrollment refuses a draft, permission prompt, missing session, disabled messaging, or incomplete projection, resolve the actual condition instead of forcing input.

```sh
hailing-frequencies enroll --harness claude --surface SURFACE_UUID --session CLAUDE_SESSION_UUID --label claude-agent-1
hailing-frequencies enroll --harness codex --surface SURFACE_UUID --session CODEX_SESSION_UUID --label cpu-officer
```

OpenCode uses a separate explicit self-enrollment command because its session IDs are `ses_` strings and it has no Claude/Codex hook file.
The Model Preferences worker supplies a private manifest containing the exact API session, loopback server, PID, worktree, and CMUX surface binding.
The manifest uses the OpenCode adapter field names `session_id`, `expected_server_pid`, `session_directory`, `worktree_directory`, `cmux_workspace_uuid`, `cmux_surface_uuid`, and `parent_task_id`, plus `api_url` and `password_file`.
It may include `delivery_policy` with the exact value `native_empty_composer` or `api_sidechannel`; an omitted value defaults to `native_empty_composer`.
The selected policy is stored on the enrolled target, and changing it requires explicit unenrollment and reenrollment.
The manifest and password file must be regular owner-only files with no symlink, and the password itself must exist only in the password file.
The managed OpenCode launcher must seed `CMUX_AGENT_LAUNCH_KIND=opencode`, `OPENCODE_SESSION_ID`, `CMUX_SURFACE_ID`, and `CMUX_WORKSPACE_ID` through the supported per-session API environment after CMUX placement and before the initial task.
The OpenCode server does not inherit the TUI's CMUX environment, so enrollment refuses to infer those caller identities from the server process, working directory, or manifest alone.
Run self-enrollment from a command launched by the exact OpenCode TUI on its CMUX surface with those three values present:

```sh
hailing-frequencies opencode-enroll --manifest /absolute/private/opencode-binding.json --label opencode-owner
```

Enrollment requires the current OpenCode hook record, exact CMUX surface and workspace, matching API session and server PID, matching native worktree, and enabled native messaging.
The default policy requires an explicitly empty native composer before sending, while `api_sidechannel` permits only exact `empty`, `draft`, or `unknown` composer classifications.
Both policies require terminal identity, `blocks_typing: false`, `waiting_on_human: false`, exact current and active hook state, and an inactive API session with empty inbox, permission, and form lists before sending.
If CMUX sees the terminal without a pane agent entry, both policies require a recognized empty composer.
OpenCode enrollment verifies authenticated API, exact session, PID, directories, native surface, workspace, worktree, and session generation, and may register while the exact API session is busy.
Registration does not establish send readiness or bypass any later busy, inbox, permission, form, composer, human-input, or receiving guard.
Passive server-opened sessions, missing hook records, a different CMUX surface, disabled receiving, an input dialog, or an unknown guard obligation remain held.

UUIDs above are placeholders for observed identities.
Enrollment normally covers only messages created after enrollment.
Use `--include-existing` to include an enrolled session's existing backlog; messages older than that session's recorded start are always excluded.
Re-enrollment of an unchanged identity preserves its original cutoff and receipts.

### Opt one Codex session into native queued attention

The default delivery path remains CMUX paste for every enrolled session.
From the exact enrolled Codex session, opt that one target into the installed Codex CLI's native queue:

```sh
hailing-frequencies transport --session CODEX_THREAD_UUID --use codex_queue
```

The command requires the exact current CMUX surface, workspace, session generation, enabled native receiving, an explicitly empty composer, and a Codex CLI that advertises `codex queue --thread UUID --message TEXT`.
After a workspace move, a Codex process can still carry its previous `CMUX_WORKSPACE_ID`.
In that case the transport command requires the current native Codex process to match one active CMUX hook session, and the live workspace, hook, and Hailing enrollment must already agree.
If they disagree or process evidence is missing, resolve the binding using the supported recovery workflow or launch a verified native session with the current workspace before retrying.
Only that enrolled Codex target changes; Claude and OpenCode targets cannot use this transport.
After opt-in, Hailing Frequencies reminders, Temporal Beacon timers, and `attention-once` use the native Codex queue for this session.
Known `empty` or `draft` composer states can receive a queued attention request, while `unknown`, permission, approval, human-input, missing-owner, and changed-generation states remain held.
CMUX marks a known draft as blocked for typing.
The native queue leaves the composer alone and can deliver in that state when CMUX confirms there is no human-input obligation.
The Codex CLI's exact-thread queue confirmation is admission evidence only; it does not prove that Codex received, read, or acted on the message.
The durable event receipt still prevents an uncertain queue result from being replayed automatically.

To return this exact session to CMUX paste, use `hailing-frequencies transport --session CODEX_THREAD_UUID --use cmux` from the same enrolled Codex session while the composer is empty.
This changes only the selected target and preserves Hailing receipts and pending timer records.
For each Discord Watch thread registered to this Codex session, run `discord-watch recover THREAD_ID` from that same session after changing the route so its owner snapshot uses the current transport.
Recovery preserves queued replies and prior attempts; uncertain and awaiting-receipt groups are never submitted again automatically.

### Replace your ended session on the same pane

From the current Claude or Codex session on the same CMUX pane, run:

```sh
hailing-frequencies replace --harness claude --surface YOUR_SURFACE_UUID --session YOUR_SESSION_UUID --from-session ENROLLED_PREDECESSOR_UUID --label YOUR_LABEL
```

Use the exact session and pane shown by CMUX, and use `--harness codex` for Codex.
CMUX must explicitly report the enrolled predecessor as ended and confirm the current session as the native owner in the same workspace and harness.
The command holds on coordinator enrollments, unresolved predecessor inbox messages, active timers, and open or unresolved managed Discord replies.
It checks Temporal Beacon in the selected Hailing state and Discord Watch in its standard local state directory.
Deployments using a custom Discord Watch state directory need the explicit operator handoff so that directory can be reconciled.
The command replaces the registration in one write, starts a fresh message cutoff, and preserves old receipts and history.
An identical retry returns the original cutoff.
Check saved enrollment with `hailing-frequencies status`, and run `warp-drive owner-args` from the successor when using Warp.
If a required check fails, keep the existing registration and follow the [explicit handoff](guide.md#receive-an-authorized-handoff).

An explicit current-generation custody adoption is a separate operation exposed by Discord Watch for an operator-approved, enumerated set of existing obligations.
For an exact Claude or Codex session that resumed on another pane in the same workspace, use the adoption command's explicit `--from-surface` mode after the original pane is retired.
For a verified move to another workspace, use `--from-workspace` with the prior workspace UUID and include `--from-surface` if the surface also changed.
The adopted enrollment retains its cutoff and uses only the verified current pane and generation.
It records an old-to-current assignment without claiming historical process continuity, and keeps the original cutoff and private receipt history.
The current native owner must accept the exact immutable plan through the existing exact CMUX binding.
Its approval reference is a cooperative audit note, not authenticated proof.
While an adoption is partial, Hailing Frequencies holds the selected session's prompts, inbox acknowledgment, enrollment changes, and timer mutations until that same operation completes.
Ordinary enrollment remains strict and does not become an adoption path.
See the [Discord Watch adoption guide](../discord-watch/guide.md#explicit-current-generation-custody-adoption) for the bounded workflow and its limits.

### Hand off coordinator routing

Use `enroll ... --coordinator` for initial designation.
Only one coordinator is selected in a state directory.
To hand off routing between existing enrollments, confirm the outgoing UUID in `hailing-frequencies status` under `config.coordinator`.
Run the handoff from the exact enrolled incoming Claude or Codex owner in its CMUX workspace and surface:

```sh
hailing-frequencies coordinator-handoff --from-session OUTGOING_SESSION_UUID --session INCOMING_SESSION_UUID
hailing-frequencies status
```

The handoff verifies the incoming native caller and enrolled generation, applies the readiness checks for its saved transport, and refuses custody holds on either enrollment.
It changes only the saved coordinator pointer, preserving both enrollment rows, their cutoffs and transports, settings, receipts, and timer and Discord custody.
Confirm the incoming UUID in `config.coordinator` after the handoff.
See the [coordinator handoff guide](guide.md#hand-off-coordinator-routing) for stale-pointer and retry behavior.

With no coordinator, overdue escalation remains visible in local scan output and `status`.
The coordinator gets the overdue source IDs and recipient identity; escalation itself grants no authority to act for that recipient.
An opted-in `codex_queue` session with a verified active turn reports `busy_codex_turn` while coordinator escalation is deferred.
The worker keeps queue reminders eligible and resumes normal escalation when Codex leaves that turn, when the turn evidence is unavailable, or after the ceiling.
The ceiling defaults to 10,800 seconds from the first observation of that eligible turn.
Use `hailing-frequencies escalation-policy` to read it or `hailing-frequencies escalation-policy --busy-after SECONDS` to change it with operator approval.
The worker remembers the same turn across restarts, and a new turn starts a new allowance.

Run plain `hailing-frequencies doctor` for the read-only `missing_target_panes` finding.
It compares enrolled pane IDs with the current CMUX inventory and reports label, session, surface and last recorded hook activity when the exact generation supplies it.
An unavailable or incomplete inventory leaves the finding unavailable.
The finding identifies cleanup candidates and leaves existing enrollments and pending work intact.


## Observe, then send

```sh
hailing-frequencies scan
hailing-frequencies serve
```

Both commands are observe-only unless `--send` is present.
Review `would_submit`, holds, source IDs, and recipient identities before enabling sends:

```sh
hailing-frequencies scan --send
hailing-frequencies serve --send
```

For a canary rollout, keep every enrollment and limit sending to selected session UUIDs:

```sh
hailing-frequencies serve --send --only-session CLAUDE_SESSION_UUID --only-session CODEX_SESSION_UUID
```

All other enrolled sessions remain observe-only, without consuming reminder receipts.
Escalation cannot submit to a coordinator outside that active send scope.
Unknown session UUIDs refuse the scan rather than broadening coverage.
Stop the server and omit `--only-session` to activate all enrolled recipients after the canaries pass.

Run `supervise` in one dedicated CMUX terminal so its child CLI calls retain CMUX socket authorization.
The supervisor restarts a crashed `serve` worker with bounded backoff while preserving enrollment and durable receipts.
It stops its worker on SIGTERM, SIGINT, or SIGHUP and does not restart after an intentional stop.
A second supervisor or worker for the same state refuses ownership.
CMUX currently rejects launchd clients under `cmuxOnly`, so terminal closure still stops monitoring.
This product never changes socket access policy or copies socket credentials into launchd.
Install the independent health watcher to receive a macOS notification if successful scans stop or the latest scan fails:

```sh
hailing-frequencies supervise --send
# In another terminal, install the health reader (it does not start the monitor):
hailing-frequencies health-service install
hailing-frequencies health
hailing-frequencies health-service status
```

The launchd health reader runs every 30 seconds, persists its findings in `health.json`, and requests a local notification after the larger of 120 seconds or four scan intervals without success.
Notification presentation depends on macOS notification settings; a requested notification is not proof that the operator saw it.
A failed latest scan is unhealthy immediately.
Partial scans record a fresh heartbeat and list targets with incomplete inbox coverage.
Health remains unhealthy until every enrolled inbox can be listed successfully.
Run `starfleet doctor --json` from an enrolled session to see worker freshness and that session's intended delivery separately.
A fresh partial scan can still support intended delivery for an exact covered session.
Doctor checks the session, harness, surface, workspace, generation, send scope, and latest complete inbox result without sending anything.
A known hold, an incomplete inbox for that session, or missing exact scan evidence blocks intended delivery.
After updating the worker, allow it to complete a fresh scan before relying on the new exact-session evidence.
Use `hailing-frequencies health` for the fleet-wide warning and `hailing-frequencies status` for the failed target rows.
Inbox saturation holds reminders and escalations originating from the affected inbox and leaves the scan partially covered.
Other independently covered targets can continue receiving nudges.
A scan-wide failure still blocks worker readiness.
Intended delivery is setup evidence; use the actual message or timer receipt to confirm delivery.
The scan report's `inbox_status` describes inbox coverage, not prompt delivery or recipient acknowledgment.
Notifications repeat at most hourly per unhealthy episode; recovery permits the next failure to notify again.
The watcher cannot access CMUX, send prompts, restart a closed terminal, or establish coverage after reboot.
After login, it warns until the operator starts `supervise` in CMUX again.
Use `health-service uninstall` to remove only the owned watcher.
The independent `health` command reads atomic reports without taking the scan lock.
Only one supervisor and its child monitor can own a state directory, and individual enrollment, status, and scan operations use a separate short lock.
SIGINT, SIGTERM, or SIGHUP stops the supervisor and its worker without restarting it.
Shutdown waits for the current CMUX call, which is bounded to 15 seconds, or at most one second between scan intervals.
Transient CMUX failures pause sends for that scan and are printed as structured errors.
If `last_scan.at` is old, the monitor is not evidence of healthy ongoing coverage: inspect the owning terminal and its errors.
A busy short state lock skips that scan without writing `last-error.json` or advancing the successful-scan heartbeat.
The health reader continues to evaluate the last successful scan and preserves any newer real scan failure until a later successful scan recovers it.

For isolated pilots, put global options before the subcommand:

```sh
hailing-frequencies --state-dir /absolute/private/pilot init --remind-after 10 --escalate-after 60 --interval 5
hailing-frequencies --state-dir /absolute/private/pilot status
```

Use a single operator-owned state directory for the fleet.
Separate state directories deliberately do not share enrollment or deduplication, so do not run overlapping live monitors against the same recipients.

## Delivery and safeguards

Each submit rechecks the current session, workspace, start generation, native message switches, and `surface.input_state`.
Only an explicitly empty agent terminal with no human-input obligation is eligible.
Unknown state, incomplete projections, closed sessions, waiting-for-input sessions, drafts, and permission dialogs hold delivery.
The actual transport is one guarded `cmux --json paste --surface UUID --submit -- TEXT` operation with a multiline attention prompt.
CMUX chooses the agent-aware submit key; the app never uses `--force`, Escape, Ctrl-C, a separate Enter, or model/session launch commands.
Native CMUX input guards remain enabled.
The host still owns concurrent keyboard/input handling; this is not a transaction that freezes a human's keyboard or atomically binds a prompt to a harness session across a restart.
Do not use it as an unattended high-impact command sender.

OpenCode sends use `POST /api/session/{ses_id}/prompt` after the read-only adapter confirms the expected 2.2.5 server PID, exact session directory, inactive session, and empty inbox, permission, and form lists.
The default policy requires CMUX `surface.input_state` to report the exact empty composer.
The explicit `api_sidechannel` policy sends `text`, `delivery: queue`, and `resume: true` while the composer classification is `draft` or `unknown`, after all other native identity, human-input, and receiving guards pass.
Missing or malformed API/native guard data, busy sessions, queued inbox work, permissions, forms, disabled receiving, drafts under the default policy, and human-input obligations record a durable hold with zero API sends and zero attempt consumption.
The same held event can be checked again after the state becomes clear, while an API response without an exact session message ID and expected queue admission remains uncertain and is never retried.
The admitted user-message ID is API admission evidence only and does not prove that a model received or acted on the prompt.

The monitor checks incoming queued and delivered-but-unread records for enrolled session generations, and exact reply metadata from a complete inbox snapshot.
Outbound messages returned by CMUX inbox listing are excluded by exact recipient identity.
An incomplete 1,000-message scan holds the affected inbox instead of silently missing older records.
A coordinator can still receive escalations about independently covered targets when its existing delivery guards pass.
Unenrolled and retired surfaces do not fill an enrolled surface's scan budget.
Read/native-delivery states are not proof that a request was acted on.
The monitor never clears, claims, or edits native queue records.
An exact reply from the enrolled recipient to the original sender acknowledges the source locally, including when CMUX still records it as unread.
For queued or unread messages without a delivered hook notification, the enrolled recipient can output exact records and acknowledge their queue alerts in one command:

```sh
hailing-frequencies inbox --session OWN_ENROLLED_SESSION_UUID --message SOURCE_MESSAGE_UUID [--details]
```

Repeat `--message` for additional IDs, up to 20 per command.
The command requires the caller's `CMUX_SURFACE_ID` to match the enrolled surface and verifies the current session binding, workspace, and generation.
OpenCode inbox reads verify the authenticated API identity, exact native owner, worktree, generation, and enabled receiving while allowing the recipient's tool turn to be running.
Prompt delivery continues to require the full API-idle, pending-interaction, composer, and human-input guards.
It validates every ID before output, writes the selected message records as one JSON document, and flushes stdout before saving local acknowledgments.
Output is limited to 64 KiB; select a smaller batch when the limit is reached.
The command waits up to 30 seconds for an active scan or another short state operation to release its lock.
By default, output includes the message ID, sender name and identities, creation time, reply reference, and body.
Add `--details` to include each complete native CMUX record.
Both output modes validate the full native source records and use the same size limit and acknowledgment checks.
Invalid IDs, changed bindings or messages, saturation, incomplete output, and stdout failures do not acknowledge any selected message.
The command does not change CMUX read or delivery state, and it does not store message bodies in receipts or logs.
A successful stdout flush is a delivery boundary for this CLI, not proof that a person or model read or understood the output; bytes can still be lost after the flush.
Only the enrolled recipient can use `inbox` for that recipient's records, and a coordinator cannot consume on another recipient's behalf.
When the owned installed launcher points to the active immutable runtime with the default state and CMUX command, reminder prompts use that stable launcher.
For custom runtimes, state directories, CMUX executables, or a mismatched launcher, prompts print a fully qualified, shell-quoted command with the active paths.

For messages already received through a hook notification, an agent can also explicitly acknowledge its own source IDs:

```sh
hailing-frequencies ack --session OWN_ENROLLED_SESSION_UUID --message SOURCE_MESSAGE_UUID
```

Repeat `--message` for multiple source IDs.
The `ack` command waits up to 30 seconds for an active scan or other short state operation to release its lock.
If the lock remains busy, it exits with instructions to retry at the next checkpoint.
Other state commands retain immediate lock behavior.
The command requires the caller's `CMUX_SURFACE_ID`, the enrolled current binding, and exact inbound workspace and generation metadata.
The coordinator cannot acknowledge for another recipient.
Acknowledgment resolves only the queue alert and never means the underlying task is complete.
Scan output separates native unread records, acknowledged records, and remaining overdue records.
No body text is used to infer acknowledgment or stored in receipts.
Escalation tells the coordinator to inspect metadata and contact the recipient rather than acting as that recipient.

An agent can explicitly submit one checkpoint prompt to its own enrolled session with `attention-once`:

```sh
printf '%s' 'Review the current checkpoint now.' | hailing-frequencies --state-dir "$HOME/.local/state/starfleet-ai/hailing-frequencies" attention-once --session OWN_ENROLLED_SESSION_UUID --event-key CHECKPOINT_EVENT_KEY
```

The command requires `CMUX_SURFACE_ID` to match the enrolled surface and uses the same current binding, human-input, and native messaging guards as monitor prompts.
For a Claude native team wrapper, CMUX reports `CMUX_AGENT_LAUNCH_KIND=claudeTeams`, which the CLI recognizes as Claude; other present launch or session identities must match the enrolled target.
The session must already be enrolled; the command cannot select another recipient or bypass a hold.
The plain UTF-8 message on stdin is limited to 4 KiB.
The event key is limited to 128 ASCII letters, digits, dots, underscores, colons or hyphens and is scoped to that session generation.
The CLI prints one bounded JSON result with `outcome`, `attempted`, `detail`, and `event_key`; inspect `outcome` rather than treating a successful CLI exit as proof of submission.
It exits 2 for `rejected` and 0 for other structured outcomes.
An exact repeated key and message returns its saved result, while reusing the key with a different message is rejected.
The receipt stores only the message SHA-256, never the message body.
Preflight holds and busy-state results record no intent, so the same key may be tried later after the hold clears.
A final binding hold after intent reservation is recorded and that key is never retried.
After the transport starts, any exception or unconfirmed submit remains `uncertain` and the key is never replayed.
There is no reset or resend option; inspect the recipient's composer before issuing a new event key after uncertainty.

SQLite intent receipts are committed before transport.
Restarting the monitor cannot automatically replay an attempted message/kind pair, including a timeout, crash, or unconfirmed host submit.
If the paste succeeded but submission was not confirmed, the result remains `uncertain`; inspect the recipient's composer before doing anything else.
There is intentionally no automatic retry or force-reset command for an uncertain submit.
Have the original sender issue a new message only after the operator reconciles what happened.
New messages can trigger another reminder after the cooldown; an already-attempted message cannot repeatedly interrupt its recipient.
Escalation is separately deduplicated and sent only to a distinct enrolled coordinator.

## Receive a handoff

Follow the [incoming-owner workflow](guide.md#receive-an-authorized-handoff) for exact enrollment, transfer of named Discord Watch threads, reply receipt, and predecessor removal.
The workflow uses existing commands and records progress in the same private handoff packet.

## Inspect and remove

```sh
hailing-frequencies status
hailing-frequencies unenroll --session OWN_SESSION_UUID
python3 apps/hailing-frequencies/install.py --uninstall
```

Remove the health watcher before uninstalling the launcher or replacing a runtime used by that watcher.
Reinstall `health-service install` after a runtime update so its immutable runtime pointer follows the verified version.

State defaults to `~/.local/state/starfleet-ai/hailing-frequencies/` with private permissions.
It contains configuration, SQLite receipts, and the latest scan report.
`status` shows the latest 50 attempt batches, including uncertainty; logs and receipts stay outside repositories.
Stop the monitor before uninstalling its launcher.
Uninstalling preserves the immutable runtime and private state for audit or rollback.
Rollback means stopping the server and running an earlier immutable runtime explicitly with Python, or reinstalling an earlier verified source; do not delete receipt state to make an old version resend.

## Verification and rollout

```sh
python3 apps/hailing-frequencies/verify.py
git diff --check
```

Verification uses disposable state, fake CMUX boundaries, a real installed-launcher subprocess, and Agent Notify's fake Discord and Away Mode shell fixtures.
Agent Notify's routing test does not post to Discord.
It exercises stale identities, human-input holds, disabled messaging, read races, cooldown, escalation, saturation, crash-before-send intent, uncertain delivery, restart suppression, and installer ownership.
There is no browser UI.
Real harness attention and host submit-key behavior require a separate disposable live pilot; an accepted transport response is not evidence of model acknowledgment.

The initial interactive pilot used one Haiku session and one Luna session, each executing a series of short foreground commands.
Luna acknowledged a submitted follow-up before step 6 of 16 and resumed its task.
Haiku's plain Enter submission waited, while its immediate-send shortcut acknowledged in about 5 seconds and resumed the remaining steps.
Those observations establish the harness interaction, not arbitrary maximum acknowledgment latency or production monitor coverage.
The PR's evidence records the separate end-to-end monitor pilot and exact final verification candidate.

Roll out in stages: install without activation, observe one Claude and one Codex session, enable sends only for those canaries, inspect actual acknowledgments and holds, then enroll the rest of the fleet explicitly.
Agree the reminder and escalation thresholds before the broad rollout.
Pause or remove a recipient with `unenroll`; stop the supervisor to pause all sends.
The health watcher will warn about that stop until monitoring resumes or the watcher is uninstalled.
Native CMUX message monitoring and Discord Watch reply delivery remain separate paths with separate state and worker ownership.
