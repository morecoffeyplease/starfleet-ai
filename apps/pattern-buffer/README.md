# Pattern Buffer

Pattern Buffer restores editable, worktree-specific context to Claude Code and Codex at startup, resume and compaction, with an opt-in OpenCode context plugin pilot.
It also supports exact-session context enrollment, explicit successor handoffs, bounded task replay, private dispatch receipts and local reliability observations.
The historical Context Injector command and source paths remain compatibility aliases.

## Authority and trust boundaries

Pattern Buffer does not assign work, expand task scope, approve context changes, or install hooks during worktree initialization.
An existing context file is preserved byte-for-byte by init.
An external repository profile is copied only when the context file does not exist, and its declared origin must match the checkout's single origin URL.
The profile is stored by path and content digest; later edits require an explicit profile selection, and existing context text still requires its normal review process.
Exact session identity, owner-linked context, native hook trust and current user direction remain separate requirements.
Hook output is configured context, not proof that a model received, understood or followed it.
Dispatch receipts, event logs and Hailing Frequencies receipts describe observed events, not task completion or model comprehension.

## Quick start

Read the [printable guide](guide.md) with the installed command pattern-buffer guide --print before configuring an installation.
Install only the harness adapters you use.
Installing one harness refreshes recognized aliases already present in that same runtime directory, while retaining their stable hook commands.
For enabled events, an owned-only group is refreshed to canonical group settings in place, while a mixed group updates only the owned handler and preserves shared filters and metadata.
Duplicate owned handlers retain the existing cleanup behavior.
Preserving configured positions does not guarantee that a harness will trust or load the hook or deliver its output.
It does not change another runtime directory, another harness's settings, or native trust.

    pattern-buffer install --harness codex
    pattern-buffer install --harness claude

The installed launcher pins the Python executable used for installation, so a different `python3` on `PATH` cannot select an older runtime.
Reinstall after replacing or moving that interpreter.

If installation refuses an unowned or damaged runtime entrypoint, preserve that runtime.
From a source checkout, install the selected harness into a new empty runtime using the same settings file:

    python3 apps/pattern-buffer/pattern_buffer.py install \
        --harness codex \
        --settings /absolute/path/to/codex-settings.json \
        --runtime-dir /absolute/path/to/new-empty-runtime

Use the matching harness name and settings file for Claude.
The generated recovery command preserves whether checkpoint processing was enabled for that settings file.
This updates the selected harness's owned hook command and leaves worktree enrollment and checkpoint files in place.
The existing PATH launcher remains unchanged; use the new runtime's `pattern-buffer` launcher by explicit path for commands against the recovered runtime.
Review the harness's normal reload and trust controls after the install; installation does not confirm delivery.
The installer keeps a `PostToolUse` hook for required-read completion when checkpoint processing is disabled.

Initialize a directly managed Git worktree with an editable context file.

    pattern-buffer --cwd /absolute/path/to/worktree init --default-role orchestrator
    pattern-buffer --cwd /absolute/path/to/worktree validate --harness codex
    pattern-buffer --cwd /absolute/path/to/worktree preview --harness codex --session ACTUAL_SESSION_ID

Omit --default-role when sessions should remain unassigned until explicitly assigned.
Use an owner worktree's dispatch command for a temporary implementer worktree that should share the owner's approved context.

## Local dashboard

Open the private loopback dashboard for one initialized worktree with `pattern-buffer --cwd /absolute/path/to/worktree dashboard`.
Paste the printed one-time `127.0.0.1` URL into a browser on that machine.
For one dashboard over several initialized worktrees, pass `--config /absolute/path/to/dashboard-instance.json` to `dashboard`.
The instance file has schema version 1 and an explicit allowlist of worktree IDs, operator labels and canonical Git worktree roots.

```json
{
  "schema_version": 1,
  "worktrees": [
    {"id": "primary", "label": "Primary worktree", "path": "/absolute/path/to/primary",
     "owner": {"harness": "codex", "session": "selected-session"}},
    {"id": "secondary", "label": "Secondary worktree", "path": "/absolute/path/to/secondary"}
  ]
}
```

Worktree IDs must be unique lowercase stable identifiers, labels must be nonempty and no larger than 160 UTF-8 bytes, and paths must be unique absolute canonical Git worktree roots.
Each worktree may omit `owner` to keep root-only behavior, or set it to an object containing exactly a canonical `harness` and `session` identity.
The harness must be lowercase `claude`, `codex`, or `opencode`.
Claude and Codex session IDs must be a lowercase canonical UUID or a safe opaque token matching `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` without `..`.
OpenCode session IDs must match `ses_[A-Za-z0-9]+` and retain their case.
All session IDs are limited to 128 characters.
Every configured worktree must already have Pattern Buffer initialized.
The server accepts only loopback connections and requires its one-time URL key before showing worktree data.
For an entry with `owner`, only that exact active orchestrator is listed and accepted by session-specific dashboard requests.
The configured root, harness, and session are checked before selected-owner reads, writes, or dashboard journal recovery.
A missing, stale, unknown, or blocked configured owner is shown as unavailable, and no other active actor at that root is selected as a fallback.
Entries without `owner` retain root-only behavior and list active orchestrator enrollments from that worktree.
The dashboard shows each listed exact harness, session, configured label, root and registered source path.
Browser requests select only a configured worktree ID and exact registered harness/session; they cannot provide a filesystem path.
Standing context and checkpoint editors show UTF-8 sizes and production-rendered budgets, and publish only after validation and a matching enrollment or checkpoint revision check under its existing lock.
An outdated editor must reload before it can publish over a newer update.
Dashboard saves keep a private per-document recovery record until the selected source, publication and metadata match the intended result.
The next dashboard read or save rolls back a partial operation or clears a completed one under the existing owner lock.
It preserves a newer direct checkpoint draft and refuses recovery without changing files when another publication target has content outside the recorded before and after versions.
The refusal reports the conflicting file and private recovery record path.
Direct writers do not share the dashboard lock, so a write racing an individual atomic replacement is outside this guarantee.
CLI and hook publication keep their existing behavior.
Checkpoint editing is unavailable when that exact session has no existing checkpoint; the dashboard never initializes session state.
The instance-template panel has its own configured-worktree selector and displays each template label and source path.
It copies the shipped default into a private, worktree-owned template file and registration, then validates and saves that copy with production role budgets and a revision check.
The injection panel uses the production renderer, labels unavailable required-read state explicitly, marks configured required-read guidance as event-dependent because compaction resets its persisted receipts, and marks the full SessionStart checkpoint addendum as event-dependent because it reads native transcript provenance and may update checkpoint recovery state.
Persisted checkpoint recovery guidance is shown separately from that unavailable hook output.
Inspection does not trigger hooks, write session state, or call a model.
The dashboard does not change permissions, hooks, enrollment or live instance settings.
Template reads and writes remain scoped to the selected configured worktree and do not use the owner selector.
For a portable isolated two-worktree browser fixture, run `sh apps/pattern-buffer/test_dashboard_ui.sh` from the source checkout and open its printed loopback URL.

## External repository profiles

Repository-specific controls are supplied as a separate JSON file with schema_version, name, origin and fragment fields.
The [example profile](examples/repository-profile.json) uses a placeholder origin that must be replaced before selection.
Origin matching accepts one exact HTTPS or Git SSH URL and rejects credentials, alternate origins, nonstandard schemes, query strings and fragments.
Select the reviewed file with init --repo-profile-file /absolute/path/to/profile.json.
Profiles are never inferred from a folder name or downloaded from a repository.
When an existing context file is present, selection records the profile but does not merge or migrate its fragment.
An owner-linked child worktree always uses its owner's context and cannot select an independent profile.

## Compose reviewed context

Use `compose` to place a reviewed rules file and a per-worktree mission into an ordinary context file.
The rules file must include `# shared`, `# implementer`, and `# orchestrator`.
It may also include `# fleet-coordinator`, `# designer`, and an optional final `# confirmation` section.
The mission file must include `# shared` and may include any role section.
Mission text comes before rules text in each section, and only the rules file supplies confirmation text.
The command reports SHA-256 digests, paragraph bytes, exact rendered role budgets, and local reference findings.
It uses the existing 8192-byte renderer and requires 1024 bytes of remaining headroom per role by default.
Pass `--harness` and `--session` to calculate a prospective recipient budget against the existing session-enrollment destination.
Without `--session`, the command labels its `validation` session as a placeholder and does not claim a future-recipient budget.
`--check` compares bytes without writing, and a differing existing output requires `--replace`.
The reference checker reads no network targets and reports unsupported Markdown or command-style forms as warnings.
Compose to a private path, then use the reviewed `session-enroll --reviewed-update --evidence` route for registered exact-session context.

## Session context and recovery

Use assign for a persistent worktree role or session-enroll for an exact native session that needs a private standing file.
Session enrollment replaces the worktree context for that exact identity and fails closed when required context is missing or invalid.
Use `enrollment-retire` only for an explicitly authorized exact target after reviewing its read-only plan and findings.
Read the [session enrollment and reliability guide](docs/session-enrollments.md) for proof requirements, override authority and recovery behavior.
For a Fleet Coordinator, select `--role fleet-coordinator` explicitly and provide the approved `# fleet-coordinator` section.
The role receives shared and Fleet Coordinator guidance and can enroll a private checkpoint.
See the [Fleet Coordinator setup guide](../../docs/fleet-coordinator/README.md).
For a designer, select `--role designer` explicitly and provide the approved `# designer` section.
Designer sessions receive only shared and designer guidance and can enroll a private checkpoint.
The default starter tells designers to read the installed PStack Prototype playbook before settling a design fork and the installed Session pickup playbook when resuming.
Use the [session enrollment guide](docs/session-enrollments.md) for replacement handoffs, identity checks, trust limits and recovery.
The exact pending successor can inspect its binding with `enrollment-status` and run `enrollment-adopt` while standing context is pending, including when an existing checkpoint or required reads already hold ordinary tools.
The hook admits this one recovery operation only when it matches the explicit safe release.
After adoption, any outstanding read and checkpoint gates still apply.
An unbound exact session can run `enrollment-check` for a read-only diagnosis of its runtime, identity, binding and manifest.
When the worktree has an approved default role and no active or pending enrollment holds that role, `enrollment-initialize` creates the session's own enrollment without a restart or override.
Otherwise the session stays unbound, and the [printable guide](guide.md) names the owner's supported release path.
`enrollment-check --settings FILE` reads an explicit settings file and reports the configured hook runtime, its exact match to this CLI and whether a compatible installed alias exists; it never proves that the harness loaded the hook.
A failed `doctor` run with an exact `--session` prints the same read-only report after its error, so a corrupt binding or manifest is explained without a second command.
The strict gate admits `enrollment-check` and `doctor` with their documented `--settings` argument.
Use the [checkpoint guide](docs/checkpoints.md) for opt-in short-lived recovery notes, pressure reminders and Hailing Frequencies idle receipts.
For enrolled Claude and Codex sessions, the standard recovery hook also gates ordinary tools until the latest published checkpoint is delivered in complete framed parts after an observed compaction.
A checkpoint is a current-state snapshot and does not replace standing context, task authorization or the authoritative tracker.
Pattern Buffer appends a short runtime PStack reminder to every rendered context, for every role and whether or not a checkpoint is enrolled.
The runtime reminder asks agents to use the installed PStack runtime and Poteto Mode.
After compaction, the composed guidance asks agents to read the sections relevant to current work in full, not the entire PStack library.
The default shared guidance also asks for a four-line own-chat restatement of the accepted outcome, next deliverable, holds, and what the agent will not do.
It names unavailable required reads and preserves holds.
For a legacy custom context without `# confirmation`, the runtime appends that same restatement after its PStack reminder.
It does not install PStack, change roles or authority, or rewrite custom context files.
The runtime reminder is outside the 8192-byte standing-context budget and counts toward the existing 24 KiB combined injection limit.
See the [printable guide](guide.md) for the recovery limits.
The default context template includes a final `# confirmation` section that Pattern Buffer appends after the selected role for every role.
That section counts toward the 8192-byte standing-context limit.
The default footer asks agents to repeat the four-line restatement in their own chat.
Custom context files keep their owner-managed confirmation text.
For an ordinary worktree SessionStart, Pattern Buffer can emit a complete role view above 8192 bytes with a warning when the total context, including runtime, task and checkpoint addenda, stays within 9216 bytes and the existing 24 KiB combined limit.
Larger overflow and source, parser, read or combined-limit failures produce a bounded notice that asks the agent to read the full source file and notify its owner while preserving unresolved scope and holds.
The notice is not full context and does not expand authorization.
Exact-session enrollment and dispatched work retain their blocking integrity behavior.
Preview shows ordinary-worktree warning and fallback behavior without event-specific checkpoint addenda; validate continues to enforce the authoring-time role budget.
The default context template includes shared review judgment and orchestrator repair-round guidance.
Before starting or resuming a review-and-fix cycle, read the [Prime Directive (Policy Guard) review and fix cycles guide](../starfleet-policy-guard/guide.md#review-and-fix-cycles) in full and revisit the relevant rule before each repair decision.
Prime Directive (Policy Guard) is the same delivery tool described as Policy Guard in its CLI and documentation.
The orchestrator template also points to that tool for its optional published opening and accepted repair-batch attestations.
Pattern Buffer supplies that notice through its existing SessionStart standing-context injection; it does not detect issues or batches or create, publish or enforce attestation records.
Read the [published guidance attestation guide](../starfleet-policy-guard/guide.md#published-guidance-attestations) for explicit owner adoption, per-PR publication checks and their bounded ready/merge coverage.
The read-only `handoff-check` distinguishes approved context and optional checkpoint state from installed-hook compatibility, native binding evidence and actual model delivery.
Unknown native or delivery evidence stays unknown and does not add a readiness gate.

## Inspect session effort

Run `pattern-buffer session-effort --harness claude --session SESSION_UUID` or use `codex` for a Codex session.
The command reports observed model, reasoning effort, source, timestamp, age and whether effort was last observed or is unknown.
Reasoning effort is also called thought size or thought budget size.
The report does not contain thinking tokens or remaining context.
Missing or unsupported evidence stays unknown and is never inferred from saved settings or model self-report.
Claude observations store only allowlisted fields in private local state, one record per exact session, and an unknown read creates no state.
Claude capture uses Pattern Buffer's installed checkpoint-enabled status line independently of checkpoint enrollment.
Codex reads the exact session's native `turn_context` record after validating its `session_meta` identity.
It validates identity from the file header and reads at most the most recent 8 MiB, so long transcripts remain usable.
A Codex transcript window containing records for more than one session identity reports unknown.
Forked Codex rollouts report unknown because the bounded reading cannot distinguish all inherited turns.
Claude reports the session-selected level; Codex reports the observed turn, which can include a turn-specific override.
A report describes the recorded observation, not a guarantee about a later turn.
Use `--transcript PATH` to read one Codex transcript directly, or let the command look under `CODEX_HOME/sessions` for an exact UUID match.
This diagnostic adds no handoff gate.
Follow Replicator's existing model and effort evidence rule, and continue when a live effort reading is unavailable.

## Dispatch and task replay

Dispatch enrolls an implementer worktree, binds a task brief to the owner and launches the selected Claude or Codex CLI.
The CLI does not infer a broader sandbox, role, model or repository permission from the task file.
The task owner can update or finish a task explicitly, and recovery never replays a changed or finished task implicitly.
Use the orchestrator template’s [PR overlap check](guide.md#check-for-overlapping-prs) at work and fix-round boundaries to spot merges into the candidate base and newly opened drafts.
`dispatch --prepare-only`, normal `dispatch`, and OpenCode `prepare-dispatch` also report known upstream path overlaps with the task checkout.
The advisory reads refs already in that checkout, stores warning deduplication in its private Git metadata, stays quiet when paths do not overlap, and does not block preparation when Git metadata is unavailable.
The [implementer dispatch guide](docs/implementer-dispatch.md) documents the supported launch, update, recovery and ownership boundaries.
Read its [briefing and evidence acceptance guidance](docs/implementer-dispatch.md#briefing-and-evidence-acceptance) when writing or accepting a helper assignment.
See its [upstream overlap advisory section](docs/implementer-dispatch.md#upstream-overlap-advisory) for comparison limits.
The [OpenCode adapter guide](docs/opencode.md) documents its versioned context hook, explicit two-phase task binding, opt-in setup and native delivery limits.
Use a unique --receipt-file path when an immutable local snapshot is useful; a receipt is not live task status.
OpenCode preparation and binding are separate from Claude and Codex launch dispatch, and never start an OpenCode process.
For an exact-session parent or a child already bound to another owner, use the [supported owner and fresh-child route](docs/implementer-dispatch.md#parents-with-exact-session-context).
Keep existing enrollments, tasks and human holds intact rather than substituting another mission or moving private registration metadata.

## Required reads

An owner can register a reviewed JSON list of absolute or home-relative document paths and the roles that must read each entry.
For every installation that assigns the designer role, include the installed PStack Prototype and Session pickup playbooks as separate required-read entries with `roles: ["designer"]`, alongside project-specific documents.
Use each installation's actual playbook paths when preparing the manifest.
Run `required-reads set` or `required-reads clear` from an interactive terminal outside every harness session, then type the worktree directory name when prompted.
Agents may draft a list and inspect its status, but only the owner registers or clears it because harness sessions share the owner's operating-system account.
The owner can temporarily open one exact session with `required-reads override --harness HARNESS --session SESSION_ID --reason REASON --minutes 1-60`; the terminal prompt requires the typed target session ID, and the override expires or resets with the context generation.
The gate checks the resolved role, current list and required-file digests before allowing work, and known list or file integrity failures remain closed.
If the owner registers a list after a main session starts and its generation is zero, the first gated tool call starts generation 1 without recording a receipt or opening the gate.
Strict-mode and binding denials include `pattern-buffer guide --print` for recovery steps.
Agents can use `required-reads status`, `status`, `doctor`, and `guide --print` to diagnose a closed gate, then notify the owner to restore a file or review and re-register the list.
Required reads are advisory by default, so a missing read produces a deduplicated notice rather than a blocked tool call.
The owner can select strict enforcement with `required-reads mode strict` from an interactive terminal outside every harness session.
`required-reads status` emits a stable JSON report by default, accepts `--json`, and returns `{"registered": false}` with exit code 0 when no list is registered.
It can report an absent list in a plain Git worktree without initializing Pattern Buffer.
Policy Guard consumes this read-only report for [published guidance attestations](../starfleet-policy-guard/guide.md#published-guidance-attestations).
`read-required` prints a canonical frame and performs no state, lock or telemetry writes.
`PreToolUse` stores a bounded snapshot for the exact native session and tool call, including the current generation, list, entry, part and file identity.
`PostToolUse` records the existing receipt only when its complete stdout matches that frame and the generation, list and file still match the snapshot.
A standalone print, a missing or truncated response, a changed snapshot, or an unpaired tool call does not earn a receipt.
Status, doctor and handoff checks inspect existing state without creating locks or changing required-read state.
Codex supplies stdout as a string without an exit-status field, so a complete frame does not authenticate process exit.
Claude supplies stdout with stderr and interruption or output flags, which the hook checks before accepting a frame.
The Claude hook accepts removal of the final footer newline and compares every other frame byte, including the document bytes and footer digest.
The four recorded native default-budget outputs included complete frames, including an 8192-byte document part, without an explicit output allowance.
The observations came from Claude 2.1.322 and Codex 0.167.
The largest observed Codex tool result was 8490 bytes, which is a sample and not a guaranteed output ceiling.
These observations do not prove general model reception, comprehension or compliance.
On Codex, receipts reset at the next user turn after a compaction, not at the compaction itself, so a compaction in the middle of a continuing turn is not covered.
The installed `PreToolUse` hook entry in harness settings shows configuration presence only, not native activation, trust, denial behavior or delivery.
See the [printable guide's Required reads section](guide.md#required-reads) for owner recovery steps and command examples.

## Storage and event behavior

Worktree configuration and task records live under the worktree's private Git directory.
Session enrollments, checkpoints and reliability history use owner-only local state outside the repository.
There is no background daemon, transcript watcher or shared role registry.
Disabled and unregistered worktrees emit no context.
Malformed or oversized required context blocks continuation for an enrolled session instead of borrowing another mission.
Recovery errors and uncertain sends are reported for inspection and are not silently replayed.

## Verification and troubleshooting

Run the canonical isolated suite from the repository root.

    python3 -m unittest discover -s apps/pattern-buffer -p 'test_*.py' -v
    python3 -m unittest discover -s apps/context-injector -p 'test_*.py' -v

The compatibility suite checks the former Context Injector source entrypoint against the maintained Pattern Buffer behavior.
If context does not appear, inspect status, validate and preview, then check the harness's own trust and hook controls.
Validation and status report header overhead, usable content bytes and remaining UTF-8 budget for each role.
`status --starfleet-json` is the aggregate doctor's bounded read-only contract and looks up enrollment without creating or acquiring a registry lock.
Pass the exact session ID when available so the calculation uses the enrolled file path and identity.
Without `--session`, status labels its placeholder header budget and does not establish exact native-session binding.
Session enrollment and handoff checks use the same calculation before reviewed text is adopted.
Oversized or malformed required sources still block exact-session enrollment and dispatched work.
Ordinary worktree SessionStart uses the bounded warning or failure-notice policy described in the [printable guide](guide.md).
Status remains a read-only report of local budgets and delivery evidence, and a configured hook does not establish model reception.
Doctor reads local registration and content only; it does not certify hook activation, model reception or compliance.
After installation changes, restart or resume the harness according to its own configuration reload behavior.
Native delivery checks require a separate bounded pilot in disposable state and are not established by these local tests.
The OpenCode adapter is covered by synthetic Python and Node callback fixtures only.

The canonical implementation is [pattern_buffer.py](pattern_buffer.py).
The [editable default template](templates/default.md) is the source starter used for new worktrees.
