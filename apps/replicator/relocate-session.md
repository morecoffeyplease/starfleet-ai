# Move a live Claude or Codex session to another worktree

Use this procedure when the same operator-approved owner needs to move to a different checkout.
Keep the existing native session ID, model, reasoning effort, permission mode and CMUX surface and workspace when possible.
Same-ID resume preserves conversation history, while Starfleet tools still verify their own bindings.
For a different owner or native session, use the [handoff procedure](guide.md).

## Before exit

1. Verify the exact session, surface and workspace with `cmux current --json --limit 200`.
   Record the old and new Git roots, the intended revision, the approved standing context and the current checkpoint in private state.
   Record the installed harness launch arguments without credentials and confirm the destination has the approved checkout and guidance.
2. Inventory this session's live children, background tasks, Warp reservations, owned Discord threads, Hailing inbox and timers.
   Run `temporal-beacon list` and `temporal-beacon inspect TIMER_ID` for outstanding occurrences.
   Wait for work that must finish and stop only jobs you own and have authority to stop.
   Exit can be refused while a background task is running.
3. Settle timers that depend on the old checkout before moving.
   Timer custody adoption retains the original canonical worktree and refuses a different one.
   Use exact owner cancellation only for an approved obsolete timer and verify the readback.
   Retain uncertain occurrences and never replay them.
   If a timer remains needed, agree on how to settle or replace it without a duplicate action before exiting.
4. Stage the reviewed destination standing context and a fresh checkpoint in private files outside both checkouts.
   Initialize Pattern Buffer in the destination if needed.
   Keep the old checkout and records available until acceptance.
5. Verify the session is idle, the composer is empty, and no human approval or live obligation blocks exit.
   Exit the exact native process gracefully and verify it ended before resuming that ID.

## Resume from the destination

Use the same CMUX terminal when its identity can be retained.
Switch the shell to the authorized destination worktree first.

For **Codex**, run `codex resume SESSION_ID` with the original approved options and choose **Use current directory** if prompted about the worktree.
Verify that a prompt about directory or trust names the intended path before accepting.

For **Claude Code**, the session transcript and project memory are stored under the harness's project path.
With the old Claude process stopped, identify its exact transcript and copy it into the destination's native project directory before launching `claude --resume SESSION_ID` with the original approved options.
Verify both project paths from harness evidence, and copy only the authorized session transcript and its needed project memory.
Keep the source copy and stop on an existing destination file or changed trust prompt so the operator can review it.

After resume, compare `pwd -P`, `git rev-parse --show-toplevel` and `cmux current --json --limit 200` with the expected session, surface, workspace and destination.
Keep the old checkout if a check fails.

## Read back Starfleet ownership

Run the checks from the resumed exact session.

- **Hailing Frequencies.** Confirm the saved enrollment agrees with the current native tuple and generation, then run `starfleet doctor --json` or inspect `hailing-frequencies status`.
  Retain a matching binding and route.
  If the generation or attachment changed, review the [Discord Watch custody workflow](../discord-watch/guide.md#explicit-current-generation-custody-adoption) before any owner mutation.
- **Discord Watch.** Check each still-needed thread with `discord-watch managed THREAD_ID`.
  Use `discord-watch recover THREAD_ID` for a supported same-owner snapshot refresh.
  Use the reviewed custody plan when ownership is blocked by a generation change.
  Leave settled history in place and keep every previously queued or uncertain reply available for its supported receipt.
- **Pattern Buffer.** Run `pattern-buffer init` if the new root is uninitialized.
  From the destination, use the reviewed files and operator approval evidence to enroll the same native session in its approved role.

  ```sh
  pattern-buffer session-enroll --harness HARNESS --session SESSION_ID --role ROLE --context-file /path/to/reviewed-standing.md --evidence REVIEW_REFERENCE
  pattern-buffer checkpoint-enroll --harness HARNESS --session SESSION_ID --file /path/to/fresh-checkpoint.md
  pattern-buffer enrollment-check --harness HARNESS --session SESSION_ID
  pattern-buffer checkpoint-status --harness HARNESS --session SESSION_ID
  ```

  Verify that the native identity matches, the context is valid, and the checkpoint is enabled.
  The new worktree can have a different enrollment ID.
  Check for a real hook publication or receipt separately from configuration.
  See [Pattern Buffer enrollment recovery](../pattern-buffer/docs/session-enrollments.md) if a binding is missing, invalid or still held.
- **Away Mode and Model Preferences.** Check `away-mode status` and `model-preferences status` for this session's exact lanes.
  Update only lanes the session already owns and that are authorized to move.
  Use the existing Away Mode lane name with `away-mode enroll LANE --harness HARNESS --session SESSION_ID --surface SURFACE_ID --workspace WORKSPACE_ID --worktree /path/to/new-worktree`.
  Check the existing recipient and supported re-enrollment route before applying.
  For a Model Preferences lane whose current exact owner authorizes replacement, run `model-preferences enroll-self LANE --replace`.
  Verify both results and preserve shared settings.
- **Temporal Beacon.** Re-arm only continuations still needed and already approved for the new owner tuple.
  Check the exact timer or occurrence state and preserve its history before creating a new one.
  Run `temporal-beacon doctor` and distinguish ready coverage from a witnessed wake.

Report the observed identity, destination, owned obligations and remaining holds to the coordinator.
Keep the old checkout until the moved session, workers and live dependencies are verified.
A ready configuration check establishes coverage for the checked binding.
Use a witnessed receipt when you need to establish actual delivery.
