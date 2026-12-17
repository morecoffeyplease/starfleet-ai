# Warp-drive agent guide

Warp-drive keeps local CPU work in a small, fair reservation queue.
You prepare the environment, choose the command and worker bounds, and own follow-up and cleanup.
The scheduler only grants reservations and records observations.
The run helper launched by your agent executes the command and reports its exit status.

## Before using it

Use the existing installed `warp-drive` command when it is already available.
Otherwise, from the Starfleet AI checkout run `python3 apps/warp-drive/install.py`, then run `warp-drive init`.
Installation copies an immutable runtime and printable guide to your user account and writes one owned launcher.
It does not start a scheduler or change Claude, Codex, CMUX, Hailing Frequencies, or launch services.
Use Python 3.9 or newer on macOS or another POSIX system with `fcntl`.

For guarded completion prompts, reuse your exact Hailing Frequencies enrollment for this session and surface.
Print its guide with `hailing-frequencies guide --print` and follow that component's setup if enrollment is missing.
An engineer notification uses the existing enrolled `warp-drive-engineer` target and native CMUX inbox.
Run the dedicated scheduler with `--send` to dispatch completion and engineer messages from its own native terminal.
The scheduler's `CMUX_SURFACE_ID` must identify that terminal and differ from enrolled recipient surfaces.
This does not start or configure Hailing Frequencies.
The Hailing worker's own send setting, exact bindings, and human-input guard still determine whether an inbox reminder is submitted.
Every new `submit`, `run`, and batch item must match one exact harness, session, and surface tuple in the local Hailing enrollment.
This local snapshot check accepts enrolled idle or busy sessions, including an explicitly delegated parent, without checking prompt readiness or starting a service.
An identical stable-key retry remains usable after enrollment is lost; changed content or a different owner under that key is still rejected, and a later handoff requires explicit transfer.
If a tuple is rejected, correct it to the observed enrolled recipient or follow `hailing-frequencies guide --print` to enroll the actual intended owner.
Do not enroll a guessed or mistyped identity.

## Start the scheduler

Run one sending scheduler in a dedicated native CMUX terminal:

```sh
warp-drive scheduler --send
```

The scheduler samples host signals every two seconds, grants at most one request per eligible worktree per round, and never starts or kills product commands.
Among eligible unserved worktrees, explicit boosts come first, followed by the least recently served round and manual order, with waiting credit, request sequence and request ID breaking remaining ties.
New worktrees start one round behind the current round so they can take a turn immediately; existing never-served rows retain round zero as a finite first-service debt until they are served.
It exits if another scheduler already owns the same state directory.
It does not start automatically when the tool is installed.
Running `warp-drive scheduler` without `--send` samples and grants work but leaves all inbox messages pending.

Use `warp-drive status` to inspect current requests and the latest sample.
Use `warp-drive doctor` to inspect sample freshness, stale helpers, the optional Hailing launcher, and engineer enrollment.
Doctor counts pending and unavailable completion wakes separately from uncertain sends.
Use `warp-drive inspect REQUEST_ID` to see one completion's wake status and event history.
Status and inspect are passive observations and do not attach to or replace a helper.
Read each request's `helper_diagnostic` for its attachment classification, evidence and next action: `never_attached`, `stale_attached_helper`, and `unknown_history` distinguish a known first attach, a stale prior attach, and insufficient or conflicting history.
For a waiting request with no launch intent, `recovery_command` prints an exact-owner `attach --detach` command only when helper history is known and one valid Hailing enrollment matches the stored owner.
Running that command attaches to the existing request; any existing hold or delay remains in force, and admission is not guaranteed.
Fresh helpers are not replacement candidates, and no attach command is printed after launch intent or a start timestamp.
For launched work, follow the diagnostic's inspect and reconcile guidance after obtaining owner evidence; never replay an uncertain command.
Use `status` or `inspect` for the current point-in-time admission snapshot; initial `run` output cannot predict a later scheduler decision.
The snapshot shows host sample freshness, observed and projected CPU, memory pressure, reserved claim counts, the configured warning heavy limit, estimated active managed contributors, and current candidate constraints.
The memory-pressure field reports `normal`, `warning`, `critical`, or `unknown`.
On macOS, sysctl flags 1, 2, and 4 map to normal, warning, and critical.
Unsupported platforms, failed reads, and unrecognized flags produce unknown.
Legacy generic `pressure` samples remain unknown and block new starts until a fresh severity-aware sample arrives.
Active managed commands are estimated contributors, not proof that each command caused host load or must finish before a request can start.
When policy identifies an active aged escape or a selected protected backfill target, the snapshot includes that request ID as the specific blocker, and a selected target remains waiting until a later admission pass.
Host capacity, stale sample, memory pressure, and startup observation restrictions do not assign a causal reservation ID.
The turn context shows current round, each ready worktree's manual order, stored and ordering served rounds, and whether it is eligible in the selection round if the scheduler runs now.
Candidate snapshots use the same boost, least-recently-served, manual-order and deterministic request tie-breaks as the scheduler.
The snapshot is not a FIFO rank, reservation promise or ETA, and a later sample or scheduler pass may change it.
Status and doctor list completed request IDs whose owner lacks an exact Hailing route and give the supported enrollment or owner-authorized transfer action.
The result remains durable, and the existing sending scheduler retries it after the owner route is available.
Fresh configuration alone does not prove that a scheduler, prompt, native receipt, or model is active.

## Common mistakes

Use `status` or `inspect` for observation; `attach` is recovery and can replace a waiting helper.
Foreground attach sends product output to this CLI's stdout, so redirected output can be lost; `attach --detach` appends it to the private request log.
Count independent workload slots that run simultaneously, not backend threads; one serial GPU inference job is one slot even when its backend uses many CPU threads.
When reporting a suspected load or admission flake, include the request ID, a `status` or `inspect` snapshot, and relevant command evidence; managed contributors and host samples do not prove which command caused load.
Do not hold a checkout's only available turn while synchronously waiting for dependent child work that needs the same checkout.

## Submit and run one request

Use the exact session and surface identities observed for your current Claude, Codex or OpenCode owner.
Do not use a workspace title or an identity copied from another session.
Use a parent's stable, exact enrolled completion recipient only when that parent explicitly delegates it for this request.
That delegated identity is recorded as the request's current owner and recipient; handoff later still requires an explicit `warp-drive transfer`.

## Verify owner arguments for a delegated request

Run `warp-drive owner-args` from the current native agent terminal to print its observed harness, session and surface, after confirming the exact tuple has one matching Hailing enrollment.
Use `--format json` for structured output or `--format shell` for shell-quoted argument flags.
For a delegated request, the parent can run the command in its own terminal and paste the returned flags into the existing child brief or an optional argument file.

```sh
warp-drive owner-args --format shell
```

The child then uses those exact parent-provided flags on its existing Warp request command.
The command reads CMUX's current native caller and the local Hailing enrollment without creating Warp state, enrolling an owner or checking notification delivery.
It requires `CMUX_AGENT_LAUNCH_KIND` and exactly one matching native session hint to agree with CMUX and Hailing, so a delegated child uses its parent's supplied flags instead of asking `owner-args` to infer the parent's identity.
An exact configured binding does not prove that a future completion message is queued, prompted, received or read.

On CMUX 0.65.2 build 113, anonymous Feed telemetry can appear beside the named Codex session in `cmux current`.
Warp-drive requires a complete pane inventory with zero omitted agent rows.
The older anonymous row must match the PID-only digest produced by CMUX, and the saved session must match the named caller.
The local process start and CMUX controlling-terminal lookup must also match the saved process, pane, and workspace.
The normal caller-session and Hailing enrollment checks still apply.
When an ambiguity remains, inspect `cmux current --json --limit 200` and `cmux sessions list --agent codex --surface SURFACE_UUID --all --json`.
Use the exact native session when the evidence agrees, and route any unresolved discrepancy to the maintainer with the CMUX version and the two row types.

For OpenCode, pass its exact native `ses_` session ID, including letter case, and the current CMUX surface UUID.
Warp-drive does not convert OpenCode session IDs to UUIDs or borrow an identity from another agent.
The source CLI accepts OpenCode reservation ownership, but an installed older Warp-drive runtime does not gain that support until separately updated.
This owner identity support does not start a scheduler, grant admission authority or prove an installed runtime's native notification path.
Exact completion routing also depends on the installed Hailing Frequencies target accepting that same OpenCode session and CMUX surface.
The separate native OpenCode Hailing route is not proven by this Warp-drive source change.

```sh
warp-drive run --key UNIQUE_REQUEST_KEY \
  --harness codex --session SESSION_UUID --surface SURFACE_UUID \
  --size light --family lint --workers 1 --expected-runtime 600 \
  --repo /absolute/path/to/repository --worktree /absolute/path/to/worktree \
  -- bun run lint
```

Use `--size heavy` for a command with larger bounded CPU demand, and report the actual worker count.
`--workers` counts independent workload slots that can run at the same time, not threads used inside one slot.
For example, count independent browser workers, the actual parallel task count for a build or test command, or one slot for a serial GPU inference job even when its backend uses many CPU threads.
Submit one meaningful CPU phase per reservation, and do not add worker counts from serial phases.
Within one checkout, make only one CPU-intensive request eligible at a time when commands share generated files, caches or a database, and enable the next dependent phase after its predecessor finishes.
Independent requests and batches may run concurrently across checkouts when their shared inputs are safe.
The initial fallback estimates are one core per light worker and four cores per heavy worker, capped to the configured target.
During warning pressure, the scheduler admits up to the configured number of reserved heavy claims and at most one reserved light claim.
The heavy limit defaults to one, and the light limit is always one.
The scheduler counts every reserved claim, including unstarted and uncertain rows with inactive leases.
The two classes have separate limits, so one heavy and one light claim can coexist under the default setting.
Every grant still needs a fresh sample and CPU headroom.
An aged-heavy escape does not bypass the warning heavy limit.
Use `warp-drive config warning-heavy-limit 0 --actor OPERATOR_ID` to block all new heavy claims during warning.
Set another nonnegative integer to change the limit, and use `warp-drive config show` to read the current value.
Only the configured operator or an explicit delegate can change the limit.
The next scheduler pass uses the new value, and changing it does not preempt existing claims.
If the reserved heavy count is at or above the limit, the scheduler blocks new heavy claims.
Status, inspect, and doctor show the configured limit, reserved claim counts, and the same class-specific warning blocker.
Critical and unknown pressure block every new start.
Existing commands finish without preemption when pressure changes.
If multiple claims of one class already exist when warning begins, Warp-drive lets active commands finish and grants no new claim of that class until its reserved count falls below the configured limit.
A fresh normal sample restores the ordinary admission rules.
Do not restart a pre-v8 runtime as a pressure-policy rollback because it may treat unknown pressure as normal.
If the v9 pilot needs a rollback, stop the owned scheduler to pause new grants while active commands finish.
Resume admission only with a compatible runtime that blocks unknown pressure.
You may provide `--cpu-cores` and `--cpu-basis` together to declare a finite positive CPU estimate and its evidence or bound basis.
For example, add `--cpu-cores 0.8 --cpu-basis "measured peak 0.6 cores across three comparable runs plus 0.2 cores of headroom"` when a serial GPU inference phase has supporting measurements.
The requested estimate is capped at the configured target, and heavy work still observes the reserved light-work headroom.
Status and inspect show the requested estimate, basis, and effective `estimated_cores` used by admission and grant telemetry.
An estimate is an admission signal, not a throttle or a peak-use guarantee, and a historical average is not a proven peak bound.
When the fields are absent, the original light and heavy fallback estimates remain in effect for both new and existing requests.
Explicit estimates are accepted only after the scheduler has reported policy version v9 in state; the CLI does not change that setting or start a scheduler to force compatibility.
If the state reports an older or unknown policy, wait for the coordinator-authorized compatible scheduler rollout before submitting an explicit estimate.
Before rolling back to a scheduler that predates v7, allow active explicit-estimate commands to finish and let waiting requests run under v9, v8, or a compatible v7 scheduler, or cancel them.
Restore the older scheduler only after no waiting or active request has an explicit estimate because that scheduler will use the generic fallback for those rows.
Batch items may add the optional `cpu_cores` and `cpu_basis` fields together.
An operator or delegate can set a machine-local estimate for a workload name and declared slot count.

```sh
warp-drive config cpu-profile set scoped-check 2 3 --basis "Measured startup and steady CPU on this host" --actor OPERATOR_ID
warp-drive config cpu-profile remove scoped-check 2 --actor OPERATOR_ID
```

Pass `--cpu-profile scoped-check` on `run` or `submit`, or use `cpu_profile` in a batch item.
The profile name selects an estimate for the workload the submitter identifies, and Warp Drive does not infer cache state from a command or path.
Use a profile only if its basis covers what can actually launch after waiting.
If a job can silently turn into a cold build, use the fallback or split that build into its own reservation.
An explicit estimate takes precedence.
An unconfigured profile or slot count uses the fallback, as does a scheduler without the compatible policy.
`config show` lists local profiles.
The selected estimate is recorded at submission and profile edits affect only new keys.
Retry a stable key with the same original profile flag, regardless of later configuration changes.

Run `warp-drive config cpu-profile suggest` to compare recent heavy-job CPU use with the current local profile or fallback estimate before the host cap.
The report reads the last seven days of successful completions and uses samples with at least 60 seconds of execution and valid waited-child CPU accounting.
It groups requests by recorded family, worker count, and submitted profile, and reports coverage and exclusions for each group.
The median and p90 are calculated from per-run average cores.
The report shows each p90 only when at least ten corresponding measurements are available.
Estimated and accounted core-hours use the same runs with both a recorded grant estimate and child CPU measurements.
Peak child RSS is a per-run maximum, and both measurements exclude Docker, daemons, and orphaned processes.
Use the report to choose estimates to test with comparable startup and service load.
The command queries the live ledger in one read-only SQLite transaction.
SQLite may create or update its normal write-ahead log coordination files beside the database.

The target defaults to 95 percent and can be changed by the configured operator with `warp-drive config target 0.90 --actor OPERATOR_ID`.
New grants stay in projected load until a host sample arrives at least ten seconds after their helper start or grant time.
Fitting work receives its ordinary worktree turn before an aged request protects its worktree from heavy backfill.
After other currently serviceable worktrees have received their turns, one eligible aged heavy request may hold conflicting heavy backfill when releasing active managed work can restore the existing escape threshold.
Protected aged-target selection and retention continue to use earned waiting credit and the existing protected-turn rules.
During that protected turn, at most one light backfill may be active at a time so light work continues while repeated grants do not refill every slot.
After managed work drains, protection can persist while a fresh low current sample waits for the existing recent CPU mean to settle, and replacement light work pauses during that short observation gap.
A held, canceled, stale or actively served target worktree cannot hold this protection.
With at least two minutes of earned eligibility credit, a fresh sample and observed projected load at or below half the heavy budget, up to two aged requests may take oversized turns alongside ordinary reflected heavy work.
The scheduler caps active aged escapes at two and preserves the ten-second unreflected-grant estimate, startup spacing and memory-pressure guard for each admission.
When an aged escape is active, another aged waiter does not start a competing protected drain turn.
A second aged request may pass through the same observed-headroom guard, while further oversized work waits for headroom or an available escape slot.
Fitting heavy and light work continue under their existing admission rules.
The scheduler does not preempt commands, and this soft target can temporarily exceed the CPU target without a hard wait-time guarantee under continuous external saturation or indefinitely running commands.
The light reserve applies when light work is ready.
A heavy command admitted while no light request is ready can consume that headroom until it exits, so a later light request may wait for that non-preemptible command.

Use `--check-paths` on `submit` or `run` to check an explicit absolute or relative executable path.
For syntax checking, pass a script as the first argument to `/bin/sh` or `/bin/bash`, for example `-- /bin/bash ./verify.sh`.
That form checks the script with the system shell's parse-only mode.
Other explicit executable paths get a file and execute-permission check.
Use `--expect-head SHA` independently or with `--check-paths` to require the worktree root to have that full Git commit ID as HEAD.
Batch items accept the optional boolean `check_paths` and string `expect_head`.
Apply these flags to files and revisions that should already be ready when you submit.
A failed check on a new request prints a reason and takes no queue place.
An identical stable-key retry keeps the original reservation.
The helper repeats the checks immediately before spawning the command.
A launch refusal releases the slot, records `launch_preflight_failed` with the reason in `inspect`, and sends the ordinary completion notice with exit 126.

Use optional `--intent required` for work that must pass or `--intent diagnostic` for diagnostic runs including expected red controls.
When deliberately repeating a terminal unsuccessful or canceled reservation, use a new key and pass its exact ID as `--retry-of REQUEST_ID`, with an optional `--retry-reason "short reason"`.
The predecessor must belong to the same checkout and workload family.
Use `warp-drive cancel REQUEST_ID --reason "short reason"` to explain a cancellation before launch.
Use `inspect` to see recorded intent, retry lineage and cancellation reasons.
Keep reasons short and omit secrets or command output.
Batch items support the same optional submission fields as `intent`, `retry_of` and `retry_reason`.
Wrappers can supply the fields they know, and omitted fields remain unknown.
A failed required job gets a short retry hint in its existing completion notice.

Use a stable request key for a client retry.
An identical retry attaches to the same request, while changed command details, CPU estimate, or basis under that key are rejected.
Use a new key only when you deliberately intend a new product-command run.

To let the helper continue if your command-wait surface times out, add `--detach`.
This starts a separate POSIX session and writes output to the private state directory's `logs` folder.
Product commands inherit the invoking CLI's umask for newly created files and directories.
Warp-drive state and detached helper logs remain private.
The installed scheduler must still be running for a waiting helper to receive a grant.
The separate-session behavior is the supported software launch path, but survival through each native Claude and Codex owner-session exit still needs an observed pilot.

Observe or recover without resubmitting the command:

Use `status` or `inspect` for passive observation.
`attach` is a recovery action, not a status query.
A waiting attach can replace the current helper, become the helper that launches the product command, and send command output to this process.
If this process's stdout is redirected away, for example to `/dev/null`, product output can be lost.
Use `attach --detach` to run recovery separately and append output to the private request log.

```sh
warp-drive status
warp-drive inspect REQUEST_ID
warp-drive attach REQUEST_ID --harness codex --session SESSION_UUID --surface SURFACE_UUID
```

Attaching after a recorded launch intent never starts the product command again.
If the command's outcome is uncertain, inspect it and reconcile with the responsible owner.
Unknown outcome is not evidence of failure and is not permission to replay.

## CPU attribution

The scheduler samples process CPU counters about every 30 seconds and publishes the latest `cpu_attribution` in `warp-drive status`.
It groups CPU time by whether a process belongs to a recorded reservation's command tree, and lists up to ten unmanaged processes by sustained load and recent CPU use.
Each process must be observed with the same identity and classification at both ends of the interval.
The totals can omit short-lived processes, kernel activity, and processes the operating system does not expose.
A managed process that has already been observed stays attributed to its active reservation across reparenting and scheduler restarts.
After restart, the scheduler checks the saved identities against the process scan and starts a fresh CPU measurement window.
Status reports unknown launches and unclassified CPU when ownership is ambiguous.
A command started by an older helper can make attribution partial for processes born since that command's launch.
Admission continues to use aggregate host CPU.

An unmanaged process averaging more than one core for five minutes opens an incident through the existing engineer notification route when sends are enabled.
The incident identifies the PID and start time, and resolves when that identity disappears from a successful scan.
Set machine-local thresholds with `warp-drive config unmanaged-cpu --cores 1.5 --seconds 300 --actor OPERATOR`.
The incident records the observation and never stops the process.

## Batch and queue controls

`warp-drive batch --file requests.json` accepts an array of independent request objects.
Every item needs `key`, `harness`, `session`, `surface`, `size`, `family`, `workers`, `expected_runtime`, `worktree`, and `command` fields.
The batch is atomic, and each item must attach its own helper before it becomes eligible.
Batch size grants no extra turns.

Use `warp-drive delay REQUEST_ID --seconds 300` to delay work, `--hold` to hold it, and `--resume` to make it eligible now.
These preserve earned waiting credit but do not accrue credit while held, delayed, or disconnected.
Use `warp-drive cancel REQUEST_ID` only before its command starts.
Warp-drive does not stop a command that has already started.
Foreground `run` and `attach` return the product command's exit status.
Waiting timeouts, cancelled requests, and uncertain launches return nonzero with a JSON status.

Transfer ownership explicitly during handoff:

```sh
warp-drive transfer REQUEST_ID --harness claude --session NEW_SESSION_UUID \
  --surface NEW_SURFACE_UUID --from-session OLD_SESSION_UUID \
  --reason "handoff to current orchestrator"
```

The request ID, waiting credit, priority, and current execution remain attached to the same reservation.
The new owner must attach before a waiting request is eligible.

For a handoff of launched work or its unsent completion, add `--completion-only --from-harness OLD_HARNESS --from-surface OLD_SURFACE_UUID --from-worktree CHECKOUT --operation-id HANDOFF_UUID`.
This form checks the exact predecessor and verifies that completion dispatch has yet to begin within the transfer transaction.
It refuses an unlaunched request and retains an attempting, uncertain, or queued completion with its recorded owner.
If the command is interrupted, repeat the exact command with the same operation UUID to recognize a transfer already committed.
A later transfer makes the older operation stale.
Use the existing exact-owner and enrollment checks before selecting a successor.

## Manual priority

Only the configured operator or an explicitly listed delegate may change worktree order or set a bounded boost.
An authorized actor must supply a reason for every boost.
For example:

```sh
warp-drive order /absolute/path/to/worktree --before /absolute/path/to/other-worktree \
  --actor OPERATOR_LABEL --revision CURRENT_ORDER_REVISION
warp-drive boost REQUEST_ID --actor OPERATOR_LABEL --reason "release blocker"
```

Use `warp-drive config show` or `warp-drive status` to inspect the current operator, delegates, target and order revision.
The authority is cooperative same-user configuration, not an operating-system security boundary.
Repeated boosts do not add turns.

## Completion and exceptional outcomes

The helper records completion once, releases its accounting lease, and leaves a durable pending completion event.
Finished events record waited-child CPU seconds and direct-child peak RSS bytes where POSIX child accounting and platform units are supported.
Accounting covers the direct child and descendants it waited for, while excluding Docker, daemons, and orphaned processes.
Peak RSS is the maximum for that waited child set, not an aggregate across unrelated work.
Unsupported accounting, spawn failures, and owner reconciliation retain explicit missing-data reasons.
The dedicated scheduler resolves the current owner and queues one native CMUX inbox message to that owner's exact Hailing-enrolled surface.
Each scheduler sampling pass attempts at most one completion and one engineer incident message, so recovered backlogs drain at the scheduler cadence.
An explicitly completed cross-workspace custody adoption can route a completion that finishes after the adoption began to the same session's exact enrolled destination.
The scheduler checks that the destination is the only current CMUX projection for the session.
The original reservation owner and completion evidence stay in the ledger, and historical completions keep their existing routing state.
The sender stays the scheduler terminal, allowing Hailing's self-message filter to accept same-owner completion.
CMUX delivers native agent messages through recipient hooks without typing into the terminal.
The existing Hailing worker may also prompt from its monitored inbox, applying its exact session, surface, composer, lifecycle, and human-input checks.
Warp-drive records that CMUX queued the message, not that Hailing prompted the owner or that a model received or read it.
The scheduler reads the current owner at dispatch, so a transfer during execution routes the message to the new owner without another attach.
Unavailable delivery stays pending for a later sending scheduler pass after enrollment or CMUX capability recovers.
If a queue attempt is uncertain, inspect the recorded event and do not send a duplicate manually.

For a launched reservation whose helper stopped before recording completion, use `warp-drive reconcile REQUEST_ID --harness claude --session SESSION_UUID --surface SURFACE_UUID --outcome unknown --evidence "what was observed"` to preserve the uncertainty.
An unknown reservation keeps its capacity claim while workload liveness is ambiguous.
Tell the current owner and use the existing Reliability incident for that claim while other eligible work continues within available capacity.
If the current owner verifies the exact workload and its descendants or containers have stopped, use the same command with `--stopped-generation GENERATION` from `inspect` and record the affirmative stop evidence.
The configured operator or a delegate can record a verified stop by adding `--actor OPERATOR_ID` and passing the reservation's exact current owner arguments.
The command checks the observed generation, expired heartbeat, and inactive lease before releasing capacity.
Confirm the launch identity against its process tree or an attributable workload log and the state of any containers it started.
If you can only confirm a stale helper or inactive lease, leave the reservation reserved.
Verified-stop reconciliation preserves launch history and the unknown exit result, prevents replay, and makes the standard exact-owner notification pending.
For a handoff, record the finished reservation and its unknown exit result in the checkpoint.
If the completion is pending or unavailable, use `warp-drive transfer` with the accepted successor's exact enrolled owner arguments before retiring the outgoing session.
Verify the recorded owner and completion route with `warp-drive inspect REQUEST_ID`.
When the result is already queued or the send is uncertain, preserve that delivery record and share the exact reservation ID and result in the handoff.
The state `finished` after a verified stop settles the capacity claim.
It does not establish a passing run or a delivered completion.
Use `--outcome succeeded` or `--outcome failed` only after obtaining owner evidence for that result.
Record an engineer investigation with `warp-drive incident INCIDENT_ID --evidence "source" --action "what was done" --outcome "observed result"`.
Resolve it only after the observed condition has cleared, by adding `--resolve` to that command.

The scheduler records uncertain launches, overdue runtimes, and prolonged ready work without available headroom as incidents.
The sending scheduler queues one native CMUX message to the existing enrolled `warp-drive-engineer` recipient for each open incident.
It attempts at most one engineer incident message per sampling pass.
The queued message is not proof of a Hailing prompt or engineer receipt.
Missing engineer enrollment or CMUX capability stays eligible for a later send pass.
An uncertain external send is retained and not replayed automatically.
The engineer records evidence, action, and observed outcome through the incident event record, and does not kill or replay product commands.
Engineer review is on-demand: inspect a surfaced exception once, then return ordinary diagnosis and follow-up to its owner.
Revisit only when new evidence arrives or someone explicitly requests another review.

Commands are stored in owner-only local state for this machine.
The database and detached helper logs are under `~/.local/state/starfleet-ai/warp-drive/` by default.
Host rows contain raw CPU, memory severity, swap, thermal availability, and sample timestamps.
There is no automatic retention policy.

## Verification

Run `python3 apps/warp-drive/verify.py` from the source checkout.
Run `warp-drive guide --print` from any directory to read the same guide shipped with the installed runtime.
Use the native pilot to observe helper survival and actual Hailing prompt reception in the supported Claude and Codex sessions.
Local verification and configured notification state do not establish those native delivery observations.
