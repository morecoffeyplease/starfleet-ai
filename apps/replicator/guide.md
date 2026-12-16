# Replicator

## Restart after a harness update

Run `replicator restart --session SESSION_ID` from a regular terminal for an authorized local Claude Code or Codex session already running in CMUX.
Use `replicator restart --help` for the command and `--state-dir PATH` to select a private record directory.
The session keeps its existing launcher, worktree, and native session ID by default.
Use `replicator restart --session SESSION_ID --cwd /absolute/target` to resume in a different local directory in the same CMUX workspace.
Replicator validates the path and the saved command before stopping the original session.
The private restart record shows the original, requested and observed directories.

1. Replicator verifies the exact native owner and recorded resume binding.
   It waits for an idle turn and empty composer.
2. It records child agent metadata separately from OS tool processes.
   The Claude adapter stops observed logical subagents through the native task panel.
3. It waits for graceful exit and cleans up any residual process that still matches the captured identity.
   It resumes the same ID in a new tab in the original workspace and verifies the resumed native binding.
4. It submits a prompt containing the captured child metadata and asks the resumed owner to check existing Starfleet enrollments and continue supported work.

The printed private result path tracks progress after the command returns.
A hold or refusal stops the sequence without forcing input or retrying.
Inspect the recorded phase and new tab, if one exists, before trying again.
Same-ID resume can change a native generation or surface.
Use the [relocation checklist](relocate-session.md) for exact-owner enrollment recovery.
Replicator does not apply custody transfers, recreate timers, or replay interrupted jobs.

## Hand off an orchestrator session

Use this checklist for an authorized handoff.
Keep the handoff in the existing private checkpoint or packet.
Use the approved mission, next action, and holds throughout the handoff.

For an approved move that keeps the native session ID, follow [Move a live Claude or Codex session to another worktree](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/replicator/relocate-session.md).

### Run a scoped handoff between two live sessions

Run these commands from the exact checkout root.
Both native sessions must already be open on distinct CMUX panes in that checkout.
Keep the outgoing owner available for obligations left with it.
Use the current installed components that support these handoff commands.
Do not use the workflow to change permissions, start workers or approve a merge.

Write the approved scope to a private owner-only JSON file outside the checkout.
Use this shape with the exact live values and private reviewed file paths.

```json
{
  "operation_id": "00000000-0000-4000-8000-000000000001",
  "approval_reference": "EXACT_OPERATOR_SCOPE_REFERENCE",
  "outgoing": {"harness": "claude", "session": "UUID", "surface": "UUID", "workspace": "UUID"},
  "incoming": {"harness": "codex", "session": "UUID", "surface": "UUID", "workspace": "UUID"},
  "pattern_buffer": {
    "enrollment_id": "UUID", "returning": false,
    "standing": "/absolute/private/reviewed-standing.md",
    "checkpoint": "/absolute/private/fresh-checkpoint.md"
  },
  "lane": "APPROVED_LANE_NAME",
  "resources": [
    {"tool": "discord-watch", "id": "123456789012345678"},
    {"tool": "warp-drive", "id": "UUID"},
    {"tool": "temporal-beacon", "id": "UUID"}
  ]
}
```

For approved PR custody, add a `policy_guard` object with `runtime_cli`, `seat_id`, `pr_url` and `target`.
Use the seat's recorded absolute CLI path, the exact draft PR URL and full target SHA.
Replicator uses the checkout HEAD as the candidate and asks Policy Guard to verify the named attachment.
A review route with no supported transfer remains a retained obligation that the outgoing owner must reconcile.

```sh
replicator handoff preview --scope /absolute/private/scope.json
replicator handoff release --scope /absolute/private/scope.json --plan-sha256 PLAN_SHA256
replicator handoff accept --scope /absolute/private/scope.json --plan-sha256 PLAN_SHA256
replicator handoff apply --scope /absolute/private/scope.json --plan-sha256 PLAN_SHA256
replicator handoff status --operation-id OPERATION_UUID
```

Preview is read-only and binds the checkout, both owners, the operation and the reviewed input digests.
The outgoing owner runs release while the incoming owner is idle.
The incoming owner runs accept and apply while the outgoing owner is idle.
The approval reference records prior operator authority and does not confer it.
Release stops the outgoing owner from writing this scope before transferring context.
A completed receipt identifies the incoming writer and lists the state, known owner and next action for each resource.
Wait for that receipt before resuming product writes.
The receipt does not certify delivery, fresh Policy Guard proof, PR readiness or authority to merge.

After interruption, run status from the same checkout to read the stored record even if the panes are gone.
Status does not verify live ownership.
Retry the same step and digest when both owner snapshots and the checkout are unchanged.
If an exact live owner restarted during the operation, preview again and review the changed plan before running `handoff refresh --scope FILE --previous-plan-sha256 OLD --plan-sha256 NEW --recovery-reference REF` as the incoming owner.
Refresh preserves the owner pair, scope, candidate and any recorded release and requires fresh acceptance.
If the release receipt was lost, the outgoing owner must reconcile the release against the refreshed digest before acceptance.
If release failed and the outgoing context remains active, the outgoing owner can archive the operation with `handoff abandon --scope FILE --plan-sha256 RECORDED_DIGEST --recovery-reference REF`.
Use the journal's recorded digest from status, even if the live checkout, pins or incoming pane have changed.
Pattern Buffer checks both owners' release markers under its registry lock before recording abandonment.
If either marker shows a partial release, the original operation remains available for recovery.
A recorded abandonment prevents a delayed retry of the same release from modifying custody.
If a selected optional obligation is held and no move was confirmed, the incoming owner can record an explicit retention decision with `handoff retain --scope FILE --plan-sha256 DIGEST --resource TOOL:ID --recovery-reference REF`.
Retention leaves accountability with the outgoing owner and preserves any uncertainty about the route.
Run apply again on the accepted digest to confirm the remaining components and finish the handoff.
The journal retains the component dispositions and checks completed transfers against the underlying ownership route.
Inspect any held resource before retrying and preserve uncertain prior submissions.
For a return, create a new authorized operation with the two owners reversed, fresh reviewed inputs and `pattern_buffer.returning` set to true.
Returning is a forward transition, so it keeps work and receipts acquired since the earlier handoff.
The outgoing pane remains open throughout.

### Prepare a handoff after a quota wake

Receive the exact owner's wake and follow the [Claude quota watch checks](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/temporal-beacon.md#watch-claude-code-weekly-quota) to confirm the threshold against a later local observation.
If the reading still calls for a handoff, use the [outgoing owner checklist](#outgoing-owner) to prepare it at a safe boundary.
Keep active jobs, pending receipts, and watch ownership in the checkpoint so the successor can avoid duplicate work and watches.
The quota receipt is evidence for considering a manual handoff.
Get the operator's specific approval for the successor and the work it will take over before opening or replacing a session or transferring ownership.
Use `replicator guide --print` in the supported handoff flow.

## Notify the outgoing owner

If you are initiating the authorized handoff, send this alert to the exact outgoing session through native CMUX agent messaging.

```text
Start the authorized handoff for <approved scope> at your next safe boundary.
Run replicator guide --print and follow the outgoing checklist.
Start diagnostics with starfleet doctor --json.
Use the current component guides linked in Replicator for exact owner checks
and transfer steps.
```

## Outgoing owner

1. Prepare the checkpoint below and find a safe boundary for the work you are handing over.
   Check the exact checkout and the owner records for live children, jobs, timers and occurrences, pending replies, and tool registrations.
   Use the authorized successor already open, or open one through the existing CMUX terminal route described below.
   Send the private checkpoint path and a short orientation on the approved scope and holds to the exact incoming owner through native CMUX agent messaging.
2. Before releasing work, stop starting new writes on that scope and recheck the checkout, owners, and obligations that could have changed.
   Use each tool's supported owner workflow and record its outcome in the checkpoint.
   Record your release to the exact successor once the work is ready for that owner to accept.
   The incoming owner's timestamped acceptance of your release is the handoff point and makes the successor the sole writer for that scope.
3. Settle any obligations you still own, then deregister your own exact binding from each service that still lists you.
   Keep any binding needed for a retained job, pending reply, or timer occurrence until that obligation is resolved.
   If your Hailing registration reports a missing surface, use the [retirement preview](#preview-missing-hailing-registrations) to distinguish recovery from retirement review.
   Confirm the remaining dispositions in the checkpoint and exit normally after verified acceptance and cleanup.

### Open a successor when needed

For an authorized terminal launch, reuse the installed native Claude or Codex entry point and the approved options.
Read `cmux new-surface --help` and use the exact workspace and worktree.

```sh
cmux new-surface --type terminal --workspace WORKSPACE_ID --working-directory /worktree --command 'AUTHORIZED_INSTALLED_LAUNCH_COMMAND'
```

Let the installed integration assign a fresh native session ID.
Preserve the approved model, effort, permissions, and hook trust settings.
If launch or binding is uncertain, inspect the exact candidate before attempting another launch.

## Incoming owner

1. Read the checkpoint, approved mission and tracker, repository guidance, and applicable component guides yourself.
   Verify your exact native session, CMUX surface and workspace, worktree, model and effort, effective permissions, and hook trust.
   Check the tool's recorded generation when it binds an owner by generation.
   Use the [model and reasoning effort evidence](#verify-model-and-reasoning-effort) below.
2. Register your exact session with all applicable Starfleet owner tools.
   Adopt existing resources through their documented routes.
   Where adoption is unavailable, create and verify an equivalent own binding only when the tool supports it and it preserves obligations without duplicate work or notices.
   Keep unsupported or uncertain resources with their verified owner and record what they block.
   Verify actual receipt where delivery is required to protect an obligation.
   Record timestamped acceptance of the outgoing owner's release when required custody for the work is verified.
   Continue the approved next action as its sole writer.
3. After the outgoing owner settles its resources and exits normally, verify the exact native process has ended.
   Close only the verified outgoing CMUX tab if it remains open.
   An unresolved resource or uncertain exit holds dependent cleanup.

### Verify model and reasoning effort

Reasoning effort is also called thought size or thought budget size.
For Claude and Codex, inspect the exact session with `pattern-buffer session-effort --harness HARNESS --session SESSION_UUID`.
See the [Pattern Buffer guide](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/pattern-buffer/guide.md#inspect-session-effort) for the observation's source, age, and limits.
The result describes recorded evidence and can be unknown.
Use the exact session's runtime report, user confirmation, or saved model and effort settings with launch arguments that show no override.
Record any unavailable live reading and resolve actual conflicts before the dependent transition.
Verify native identity, effective permissions, hook trust, and custody through their own checks.

## Copy into the existing private checkpoint

For a Pattern Buffer checkpoint, retain these headings and fill in the current values.

```markdown
# Working checkpoint

## Current state

- Approved outcome and scope: <what the user authorized>
- Checkout: <repository, worktree, branch, head, and uncommitted changes>
- Outgoing and incoming: <exact harness, session, CMUX surface, and workspace>

## Next action

- Approved next action: <one concrete action and its completion evidence>

## Decisions and uncertainty

- Existing grants, decisions, and unresolved questions: <references>

## Active work

- <tool and exact resource ID> | <verified owner and scope> | <job, reply, timer occurrence, or binding state> | <adopted, recreated, retained, resolved, or blocked> | <evidence>

## Evidence

- Current proof and resource queries: <references and results>
- Outgoing release: <exact outgoing and incoming identities, scope, timestamp>
- Incoming acceptance: <exact incoming identity, scope, timestamp, verified custody>
- Outgoing cleanup: <remaining obligations, deregistration and verified exit>

## Holds and guidance

- Human holds, intentional exclusions, and blocked actions: <references>
- Discovery: run `replicator guide --print` and `starfleet doctor --json`.
- Follow the current component guides linked in Replicator for exact owner checks and transfer steps.
```

## Inspect status and find current tool instructions

Start with `starfleet doctor --json` for the aggregate inventory.
Use `replicator preflight --context-file /path/to/standing-context.md --guidance-file /path/to/AGENTS.md --json` for the exact caller, worktree, and access checks.
Run preflight from the relevant native session and worktree.
Use `cmux current --json`, `git status --short --branch`, and `git rev-parse HEAD` to reconcile your identity and checkout with the packet.
Read [Replicator's README](https://github.com/morecoffeyplease/starfleet-ai/tree/main/apps/replicator#readme) for installation, prerequisites, and preflight limits.
Status and preflight are inspection only.
A configured registration or submitted wake alone cannot establish receipt, custody acceptance, or cleanup.

Use the current component guide for enrollment, transfer, verification, and cleanup.
Check installed CLI help before applying commands to an older runtime.
Query only the exact owned records and authorized transfer scope.

| For | Inspect | Current instructions |
| --- | --- | --- |
| Standing context, checkpoint, and child tasks | `pattern-buffer enrollment-status`, `checkpoint-status`, and `task-status --task-id TASK_ID` with the exact owner inputs from the guide | `pattern-buffer guide --print` and [Pattern Buffer session enrollments](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/pattern-buffer/docs/session-enrollments.md) |
| Native attention and timers | `hailing-frequencies status`, `temporal-beacon list`, `temporal-beacon inspect TIMER_ID` | [Hailing Frequencies handoff](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/guide.md#receive-an-authorized-handoff) and the [Temporal Beacon guide](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/hailing-frequencies/temporal-beacon.md) |
| Managed conversations and pending replies | `discord-watch status`, `discord-watch managed THREAD_ID` | `discord-watch guide --print` and the [Agent Notify skill](https://github.com/morecoffeyplease/dotclaude/blob/main/skills/agent-notify/SKILL.md) for the owning conversation |
| Requests, helpers, and reservations | `warp-drive status`, `warp-drive inspect REQUEST_ID` | `warp-drive guide --print` |
| Seats, attachments, and legacy routes | Exact installed Policy Guard seat status, registrations, and checkout coverage | [Policy Guard handoff and recovery](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/starfleet-policy-guard/guide.md#inspect-hand-off-and-recover) |
| Model selection and owner registration | `model-preferences status` using the applicable configuration and state | [Model Preferences README](https://github.com/morecoffeyplease/starfleet-ai/tree/main/apps/model-preferences#readme) |
| Presence and lane owner | `away-mode context` | `away-mode guide --print` |

Keep worktree-default Pattern Buffer standing context where it applies and register the successor's own checkpoint.
A Policy Guard seat transfer may affect multiple attachments.
Check every applicable seat and legacy route before moving custody.
Use established installations and preserve concurrent work, history, and shared services.

### Policy Guard seat handoff

Inspect the exact permanent seat and its attachments from a current Policy Guard source checkout before changing custody:

```sh
python3 /path/to/current/starfleet-ai/apps/starfleet-policy-guard/lane.py --seat-id SEAT_ID status
```

Use the seat's current `runtime_cli` even if the checkout's delivery rules still name an older runtime path.

Record the seat ID, birth root, operational anchor, exact owner, every active or retired attachment, covered PR, and any missing or changed worktree in the existing checkpoint.
Record the authorized release of the approved scope to the exact incoming owner in the existing checkpoint, with the outgoing owner recording it when available.
If that owner is unavailable, use the applicable existing authority process to record the disposition and hold the scope until it is resolved.
The incoming owner verifies their exact native identity, runtime and hook trust, and accepts the same scope in the checkpoint before rebind.
An incoming Claude or Codex session uses the exact `handoff.rebind_owner_command` from current seat status when present.
For OpenCode, use the native management tool from the seat's recorded runtime as described in the [Policy Guard guide](https://github.com/morecoffeyplease/starfleet-ai/blob/main/apps/starfleet-policy-guard/guide.md#inspect-hand-off-and-recover).
If the installed CLI is unavailable or outdated, the documented same-harness maintenance fallback remains supported when its full runtime-pin checks pass.
The incoming owner becomes the only writer after acceptance and the authorized rebind.
The command updates active attachment ownership and source pins together, while preserving retired rows and their histories.
For cross-harness transfers, review the receipt's exact Claude settings path, before and after hashes, and owned hook groups.
Review changed and retained checkout dispositions by branch and PR, then run each available command in `verification.coverage_commands` to inspect local coverage and report state.
Use actual native tool output when a relevant action has occurred, but do not create a production action or restart solely to validate a handoff.
If no native event occurred, record that interception remains unobserved; `verification.observed.state` is a static note about the rebind and does not update later.
The supported explicit adapter probe is non-forwarding and does not prove native hook interception.
Prior reports are archived where present, so a fresh report is required for each rebound active checkout with a covered PR.
Do not declare sole custody while an attachment, owner, permission, or trust state is unresolved.

## Review checkout acceptance and outgoing retirement

Add a private owner evidence file when a checkout can be accepted before the outgoing session retires.
Run the same preflight with the file and keep its report in the private handoff record.

```sh
replicator preflight --context-file /path/to/standing-context.md \
  --guidance-file /path/to/AGENTS.md --handoff-file /path/to/handoff-evidence.json
```

The file is a JSON object containing exact scope and evidence references.
For example, record an accepted checkout, a pending Discord reply that still depends on the outgoing session, and an old Warp record with an unknown exit and documented absence of dependent work or delivery.

```json
{
  "checkout": {
    "worktree": "/path/to/worktree",
    "head": "1234567890abcdef1234567890abcdef12345678",
    "acceptance": "accepted",
    "evidence": "Incoming owner checkpoint, acceptance receipt for this head"
  },
  "resources_complete": true,
  "resources": [
    {
      "tool": "discord-watch",
      "id": "1234567890123456789",
      "state": "pending",
      "affects": ["outgoing_retirement"],
      "evidence": "Exact thread status reports a reply awaiting delivery"
    },
    {
      "tool": "warp-drive",
      "id": "11111111-2222-4333-8444-555555555555",
      "state": "unknown",
      "affects": [],
      "evidence": "Verified-stop receipt and successor confirmation that no delivery or work depends on this record"
    }
  ]
}
```

Use `accepted`, `pending`, or `unknown` for checkout acceptance.
An accepted record needs the exact absolute worktree path, full commit ID, and an acceptance evidence reference.
Set `resources_complete` only after verifying all applicable resources for the scoped handoff.
For each resource, use `active`, `pending`, `settled`, or `unknown` and list the actions that still depend on it in `affects`.
The supported actions are `checkout_acceptance` and `outgoing_retirement`.
An empty list requires evidence that there is no remaining dependency.
Use short references to receipts, logs, or checkpoint entries and leave credentials and message contents out.
Unknown entries tied to a specific action can omit their evidence until it is available.

The report represents acceptance as recorded by the owner.
It does not fetch evidence references, verify retirement, or change the preflight exit code.
A pending or active dependency holds the named action.
An unknown dependency marks only the named action unknown.
An incomplete inventory leaves retirement unknown unless a listed resource already shows a blocker.
When retirement shows `review`, repeat the exact owner checks in this guide and confirm the outgoing process exits normally.
Use generated inspect commands as pointers and follow the component guides for any owner action.

## Preview missing Hailing registrations

Collect fresh local status snapshots in a private directory outside the checkout.
Capture them together and rerun the captures if a binding or work assignment changes.
The status commands require the corresponding installed tools and existing state.
The preview itself requires only the files and runs without CMUX or credentials.

```sh
umask 077
snapshot_dir=$(mktemp -d)
hailing-frequencies status |
  jq '{config: {targets: .config.targets}, health: {stale_after: .health.stale_after},
       last_scan: (.last_scan | {completed_at, targets, target_errors})}' > "$snapshot_dir/hailing.json"
cmux current --json --limit 200 |
  jq '{truncated, owner_availability, items: [.items[] | {lifecycle, placement, projections, agents}]}' > "$snapshot_dir/cmux.json"
discord-watch status |
  jq '{threads: [.threads[] | {thread, owner, queue}]}' > "$snapshot_dir/discord.json"
warp-drive status |
  jq '{reservations: [.reservations[] | {id, owner_harness, owner_session, state}],
       completion_route_gaps}' > "$snapshot_dir/warp.json"
replicator retirement-preview --snapshot-dir "$snapshot_dir" --json
```

Use `recover` to locate an exact live session and follow the Hailing guide for its current binding.
Use `hold` when pending replies, waiting or reserved Warp requests, terminal completion route gaps, or missing evidence still need review.
A Warp completion that names the same session and surface under another harness is an identity conflict that also holds retirement.
An open Discord post without pending replies is not a dependency.
Use `review_retirement` for an explicit exact exit and obligations record with no detected live session or conflicting dependency.
Recheck the current binding and follow the component owner's supported commands before any change.

Pass `--retirement-evidence PATH` only after recording affirmative end evidence and checking the authorized scope for active jobs, timers, quota watches, unsettled occurrences, native inbox messages, and any other obligations.
Temporal Beacon's exact-owner commands do not establish another session's timer state.
Use a verified handoff record for that ownership evidence, or leave the disposition held.
The JSON input is an object with a `retirements` array.
Each entry has a `binding` copied exactly from the preview, an `exit_evidence` reference, and an `obligations_evidence` reference.
The preview matches the harness, session, surface, workspace, and generation.
These references are operator-supplied assertions.
Keep the report and evidence private and remove temporary captures when the review is recorded.

## Handle exceptions

If a launch, receipt, or transfer is uncertain, inspect the exact record before any retry.
Keep the last verified owner and hold the dependent action when a required owner, permission, trust setting, or resource is unknown.
Treat an intentionally excluded tool separately from an incomplete inventory.
Preserve pending replies and submitted wakes with their verified owner until they are settled through supported commands.
Use supported native controls and owner commands throughout.

Resolve routine tool issues with their owner.
Ask the user in the existing conversation when a matter remains unresolved and needs their help, or when the next action needs a new scope, permission, or approval decision.
Give the exact affected scope, what you observed, where work is safely held, and what decision is needed.
Record the decision in the same checkpoint and continue independent authorized work.
