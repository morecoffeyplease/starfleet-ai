# Discord Watch

Discord Watch receives replies from the configured Discord user through one supervised Discord Gateway connection and keeps them in a private local queue.
One worker process owns the Gateway receiver, fair bounded REST recovery, and the sole native sender independently of per-thread `agent-notify listen` processes.
Each registered thread retains one exact owner copied from that session's Hailing Frequencies enrollment, including after local closure or remote archiving.
An OpenCode owner also retains its exact authenticated API and session binding.

Read the [setup guide](guide.md) for installation, enrollment, a bounded pilot, and day-to-day commands.
Print the same guide from any working directory with `discord-watch guide --print`.

## Data and delivery model

The worker reads `DISCORD_BOT_TOKEN` and `DISCORD_USER_ID` from the existing `agent-notify` configuration.
When the user ID is omitted from that environment file, it uses the cached `user` value from `agent-notify doctor`.
Credentials stay in process memory and are never written to Discord Watch state or reports.
SQLite state lives under `~/.local/state/starfleet-ai/discord-watch/` by default with owner-only permissions.
Reply bodies and bounded attachment filenames and URLs are stored in SQLite so the worker can restart without losing a queued reply.
Gateway session identifiers, resume URLs, committed dispatch sequence, and per-reconnect thread recovery work are stored in the same private state directory.
Each message page and its cursor or catch-up boundary commit in one SQLite transaction.
The cursor is a decimal snowflake string and is compared numerically without depending on SQLite integer range.
Discord returns channel messages newest to oldest, so a full `after` page is followed backward with bounded `before` pages until the previous cursor is reached.
The committed cursor advances only after that gap is complete, and the durable catch-up boundary lets a restarted worker resume safely.
Each page is sorted in ascending snowflake order before it is committed.
The implementation follows Discord's [Get Channel Messages](https://discord.com/developers/docs/resources/message#get-channel-messages) ordering and [rate-limit guidance](https://discord.com/developers/docs/topics/rate-limits).
Duplicate `(thread, message)` pairs are ignored.
Each registration also keeps an immutable initial intake cutoff, set to the thread creation ID by default or to the explicit `--after` ID.
Gateway replays at or below that cutoff are ignored, while later unseen messages can still be ingested out of order even below the advancing REST cursor.
The upgrade migration uses each existing registration's committed cursor as its conservative initial cutoff without changing queued rows or cursor state.

Local registration closure and Discord conversation closure are recorded separately from reply-subscription eligibility.
Closing a registration or observing a Closed tag or archived thread does not unsubscribe it, reset its cursor, or discard its catch-up boundary.
The worker continues reconciling closed and archived threads while their subscriptions are active, and status reports local `open`, remote `remote_closed`, and `subscription_state` independently.
Routine active subscriptions become REST-due every 30 seconds, while each worker turn has a bounded page and request budget.
Rotation follows the stable retained-thread order before filtering due threads, so the last-serviced thread remains a rotation anchor while it waits for its next poll.
An explicit scan that completes a thread's full REST catch-up also satisfies that thread's current recovery coverage without marking unselected threads complete.
Dormant subscriptions skip routine REST work but remain in every Gateway reconnect recovery sweep.
Meaningful activity means a newly stored message from the configured Discord user, using that message's Discord timestamp.
When no such reply has been recorded, the seven-day window starts at registration time.
An exact seven days of inactivity remains eligible, while more than seven days makes the subscription dormant and stops routine REST polling.
Polls, retries, reminders, and worker heartbeats do not change the activity timestamp.
An inserted reply at least as recent as the latest activity reactivates the subscription and starts its seven-day window from that timestamp.
Duplicate IDs and older replays remain ineligible to extend the activity window.
Gateway MESSAGE_CREATE and REST pages use the same configured-user, known-thread, channel, cutoff, attachment, body, and deduplication validation.
Each Gateway dispatch sequence commits atomically with its message intake, and Gateway events never advance the REST cursor.
Ignored dispatches advance sequence without retaining their payloads, while a failed message commit leaves sequence available for replay.
When a payload supplies `channel_id`, intake requires it to match the selected registered thread.
Queued replies remain available for guarded delivery while a subscription is dormant, and missing or stale exact owners continue to hold delivery.
Use `discord-watch scan --only-thread THREAD_ID` for explicit REST reconciliation of a dormant thread.
After every Gateway disconnect, reconnect, or fresh Identify, a durable recovery epoch covers every retained known thread and owner generation before reporting REST recovery complete.

New replies for one exact owner generation are grouped after three seconds of quiet, with a maximum ten-second delay from the first queued reply.
Quiet time uses local intake time for unique configured-user messages, while the maximum delay starts at the first message in that pending group.
Each group holds at most 20 messages and 256 KiB of the exact rendered UTF-8 receive output.
The same renderer checks the byte limit and prints full message bodies plus supported attachment filenames and HTTPS URLs.
Messages are ordered by numeric Discord message ID, and count or byte overflow is sealed into later ordered groups without dropping or summarizing replies.
The accepted single-message body and attachment bounds fit inside the receive output bound.
New groups remain unsealed while REST catch-up or that thread's current-epoch Gateway recovery is incomplete.
Worker submission and default foreground pulls preserve per-thread message order across both recovery barriers, while explicit frozen group or exact-message receipts remain available to the exact owner.
Group membership and a durable attempt intent are stored before guarded native submission.
The wake contains a command that invokes the active Discord Watch runtime with its qualified Python interpreter and the immutable group ID, without including reply bodies.
An uncertain submission remains blocked indefinitely, while a confirmed group waits for an explicit receipt without redundant wake submissions.
Later replies remain queued and are grouped after the earlier group is received.
Status reports forming groups, held groups, intent or uncertain submissions, confirmed groups awaiting receipt, each member's receipt, later queued replies, and each attempt's exact target binding and generation when known.

Discord Watch uses the pinned websocket-client 1.9.2 runtime dependency from a private immutable vendor directory and does not modify system Python packages.
The Gateway requests the GUILD_MESSAGES and MESSAGE_CONTENT intents needed to receive configured-user message bodies and attachments.
The application configuration and approved intent access remain prerequisites, and a fatal Gateway condition stays visible while REST reconciliation continues.
Coordinator guidance points to the reported fatal mechanism so the component owner can inspect that specific cause.
For each thread, registration stores the exact Hailing Frequencies harness, surface, workspace, session, and generation.
Claude and Codex reply wakes and owner commands verify the exact live CMUX projection, hook binding, session generation, and all three native receiving settings.
On the default CMUX route these checks do not read `surface.input_state`, so a draft, unknown composer state, or unknown prompt lifecycle does not hold that route.
An opted-in Codex native queue route checks for a known empty composer or confirmed draft and requires no human-input obligation.
It can deliver while a confirmed draft blocks terminal typing because the queue leaves the composer alone.
Ordinary Hailing Frequencies prompts retain the strict empty-composer and no-human-input guard.
It never forces input, reads or clears CMUX messages, launches another agent, or sends a reply body in a wake.
The prompt names one exact `discord-watch receive --thread THREAD --group GROUP` command for the frozen group.
For OpenCode, group wake commands include the exact `--session ses_ID` owner so receipt does not depend on a guessed terminal or tab title.
OpenCode registration, `managed`, `close`, and `receive` verify the exact enrolled owner without checking composer readiness.
Automatic wake readiness is checked separately against the persisted Hailing Frequencies delivery policy.
The default `native_empty_composer` policy requires an explicitly empty composer with no human-input obligation.
For OpenCode only, the explicit `api_sidechannel` policy also permits `draft` or `unknown` composer classifications when there is no blocking input or human-input obligation and every other native, API, receiving, and owner guard passes.
The current native CMUX OpenCode input state remains `unknown`, so default-policy automatic wakes hold until native state is explicitly empty.
Attachment filenames and HTTPS URLs are printed to the exact recipient during `receive` without downloading the files.

The worker records a remote archived thread or the cached `Closed` forum tag without closing the local registration or stopping reply intake.
Deleted or missing threads, inaccessible threads, rate limits, and unavailable REST routes remain separately visible and do not look like remote closure.
Rate-limit `retry_after`, HTTP status, Discord error code, message, bucket, remaining count, reset time, and global-limit scope are retained as structured status data.
A global rate limit defers all thread requests until its retry time, while a per-route limit defers the affected route and thread.
One thread's API error does not stop polling other registered threads.
Each request has a finite timeout, response and message sizes are bounded, and catch-up is limited to 50 pages per scan.

A confirmed guarded CMUX submit or exact OpenCode API user-message admission moves each unread group member to `awaiting_receipt`.
A confirmed group is not submitted again while awaiting receipt.
A transport failure after CMUX begins submission is `uncertain` and is never retried automatically.
Existing stalled, confirmed, uncertain, and per-message attempt evidence remains visible after migration.
A current exact owner can explicitly receive the remaining members of an uncertain or stalled group, or a held group when the owner guard is available.
No operator command resets an uncertain send to pending.

`receive` holds the shared local consumer lock while writing exact records and flushes stdout before saving receipts.
It then revalidates the exact live owner and atomically receipts only the message IDs that were written from the selected frozen group.
An older supported CLI can still receive an exact message using `--message`; the new CLI reconciles those per-message receipts and prints only the remaining unread members of a group.
Group wake commands invoke the active immutable runtime directly so an older launcher elsewhere on `PATH` cannot receive an unsupported `--group` option.
Default `receive --thread` is an explicit foreground pull that freezes the next bounded pending group immediately when no older unread group exists, even if the quiet window has not elapsed or no sending worker is running.
This manual pull does not submit a native wake, and it still observes exact ownership, REST catch-up, Gateway recovery, output, and receipt guards.
Historical attempt rows whose target cannot be recovered keep a null target attribution rather than inheriting the group's original owner.
This flush is the CLI delivery boundary and is not proof that a person or model read or understood the reply.
If output fails or the current owner changes before the receipt commit, the reply remains available for another receive.
`managed` checks exact current ownership of the retained subscription, including locally closed and dormant registrations, and includes the latest worker health report.
Its success is independent of worker freshness so the caller can retain ownership while diagnosing a stale worker.
`close` preserves all queued replies, is idempotent for the caller's exact registration, and closes only its local management state while retaining the reply subscription.
`transfer` requires an explicit `--from-session` matching the stored owner and must be run from the new exact enrolled session.
An explicit transfer can change the owner of a locally closed retained subscription without reopening it.
Transfer preserves frozen group membership and lets the explicitly authorized new owner receive its unread members through the recorded ownership-event chain.
Unsealed messages can be assigned to the new generation, and a group never combines messages from different generations.
An unexplained generation change without the matching ownership-event chain holds its groups.
An uncertain send stays uncertain across transfer.

### Recover a moved native session

If CMUX moved your Claude or Codex session to a different pane, first verify that Hailing Frequencies lists your exact new pane and workspace with the same session and hook start.
From that session, run:

```sh
discord-watch recover THREAD_ID
discord-watch managed THREAD_ID
```

`recover` verifies the explicit native session ID and its current CMUX projection, hook record, generation, and receiving settings.
A workspace ID inherited from the old pane does not override that live evidence.
The command preserves the thread's cursor, open or closed state, queued replies, group receipts, and earlier submissions.
Running it again on the already current binding makes no changes.
Use `custody-adoption` for a changed hook generation in the same native session, or `transfer` for a different session.
If recovery reports a per-thread REST catch-up hold, run `discord-watch scan --only-thread THREAD_ID` to reconcile that thread without submitting a wake.
Confirm delivery by receiving an actual reply.

Discord Watch stores the selected delivery transport in each thread's exact owner snapshot.
After changing a Codex session's Hailing Frequencies transport, run `discord-watch recover THREAD_ID` for each thread owned by that session and verify with `discord-watch managed THREAD_ID`.
Until recovery updates the saved snapshot, Discord Watch holds new wakes for that thread because the saved and current owner bindings differ.
Recovery preserves queued replies and prior attempts; uncertain and awaiting-receipt groups are never submitted again automatically.

`custody-adoption` assigns selected existing threads and timers to a new hook generation of the same native session and workspace.
The default route keeps the same pane.
For a Claude or Codex session resumed in a different pane, explicitly name the retired pane with `--from-surface` in both preview and prepare.
Adoption verifies native absence of the old pane, one live location for the exact owner, the same workspace, and the existing receiving and input readiness guards.
It preserves the old and current generation identities, records continuity as unestablished, and requires a private approval-reference audit note plus independent acceptance by the current exact native owner.
The approval reference is cooperative evidence and is not authenticated proof.
Preview is read-only and omits reply bodies, attachment URLs, and continuation text.
Apply holds the Hailing session and selected obligations while it appends per-resource events and preserves their existing delivery state.
Unselected threads and timers retain their old generation, so review all outstanding obligations before preparing the plan.
The full workflow and interruption rules are in the [setup guide](guide.md#explicit-current-generation-custody-adoption).

For one open thread with an older hook start and an already current Hailing enrollment for the exact same Claude session, pane, workspace, and transport, use [`--thread-only`](guide.md#adopt-one-stale-claude-thread-when-hailing-is-already-current) in preview and prepare.
The Hailing registration serves as a read-only precondition, and only the selected Discord thread stays held if apply is interrupted.

## Commands

Global path options go before the command:

```sh
discord-watch --state-dir PATH --notify-home PATH --hailing-state PATH --cmux PATH status
```

The main commands are `register`, `managed`, `receive`, `close`, `transfer`, `recover`, `custody-adoption`, `status`, `doctor`, `scan`, `serve`, and `supervise`.
`scan` is observe-only unless `--send` is supplied.
`serve` runs one Gateway, REST, and sender topology, while `supervise` owns a separate supervisor lock and restarts a crashed worker with bounded backoff.
Both accept `--send` and `--only-thread THREAD`.
`serve --rest-only` and `supervise --rest-only` explicitly disable Gateway intake and report degraded operation.
One state directory allows one worker and one supervisor at a time.
The installer starts neither process and configures no launch service.

`discord-watch doctor --starfleet-json` is an internal bounded read-only interface for Starfleet Doctor.
It accepts a schema version 1 caller object on piped stdin, avoids reading an interactive terminal, creates no state, and acquires no locks.
It reads SQLite only in immutable read-only mode when no journal sidecars are present, and keeps credentials and raw errors out of its output.
Its worker result uses the latest persisted heartbeat and API evidence without checking process liveness, and observed delivery remains unknown.

## Installation and verification

From a Starfleet AI checkout, run:

```sh
python3 apps/discord-watch/verify.py
python3 apps/discord-watch/install.py
discord-watch guide --print
```

The installer stages Discord Watch, the custody adoption module, Temporal Beacon and its quota alert dependency, the pinned dependency, this README, the guide, and the Hailing Frequencies source and native process dependencies into an immutable content-addressed runtime.
It verifies the wheel hash, vendored import location, package version, and runtime integrity record before replacing the launcher.
The installed guide can print before initialization, enrollment, Discord credentials, or a Git checkout.
Uninstalling the launcher preserves the runtime and local state.

## Runtime rollback boundary

Reverting the launcher does not make an older per-message sender safe to run against a state directory that contains durable delivery groups.
If a runtime must be rolled back, stop the worker, preserve the database and all runtime directories, inspect status and uncertain submissions, and resume only with a sender that understands the current group queue.
Do not delete queued data, reset uncertain sends, or treat an older launcher as proof that delivery can safely continue.
