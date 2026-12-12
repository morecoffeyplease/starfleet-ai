# Fleet Operations disk monitoring

Fleet Operations alerts the enrolled coordinator when the filesystem used for local work reaches its free-space threshold.
The existing Hailing Frequencies worker samples the filesystem and queues the alert in CMUX.
Fleet inspects and verifies cleanup.

## Configure

Install the released [Hailing Frequencies runtime](guide.md) and reuse its existing service.
From the exact Claude or Codex session designated as coordinator in Hailing, configure one monitored filesystem per Hailing instance:

```sh
hailing-frequencies fleet-operations configure --path /path/to/fleet/workspace
```

Choose an existing directory on the filesystem where Fleet checkouts and local work consume space.
The default threshold is 10 GB free, using decimal gigabytes of 1,000,000,000 bytes.
Add `--threshold-gb 20` to set a different threshold for this instance.
Configuration requires the exact enrolled coordinator and preserves the existing Hailing and Temporal Beacon setup.
A coordinator handoff requires the incoming verified coordinator to run configure again.

## Start and verify

Use the existing Hailing sending supervisor from its separate CMUX terminal.
If that supervisor is running an earlier version, coordinate a restart with its owner after installing the release.
Use the [Hailing guide](guide.md) for the startup command and send scope.
Avoid a second worker for the same state directory.

```sh
hailing-frequencies fleet-operations doctor
```

The command prints JSON and reads the saved sample and exact coordinator route.
Healthy status requires a fresh sample, an available send route and no pending or uncertain alert submission.
A confirmed submission reports the exact CMUX message ID.
Confirm receipt in the coordinator inbox before relying on observed delivery.
An unknown or stale sample calls for checking the watched directory and supervisor.
If delivery is unavailable, inspect Hailing enrollment, worker scope and CMUX receiving.
If submission is uncertain, inspect the exact inbox before taking another action.
One alert is queued per low-space episode.
A reading above the threshold rearms the monitor for the next episode.

## Respond to an alert

Inspect the affected filesystem and clean confirmed-safe Docker resources, retired checkouts and rebuildable caches.
Preserve active workloads, data, unpushed work and required proof.
Send the operator the exact item and risk when cleanup is ambiguous.
Verify the recovered free space after cleanup.

## Report resources

Run `hailing-frequencies fleet-operations resources list --config /path/to/private-inventory.json` to inventory one locally configured resource kind.
Provide `kind` and `list_command` in the JSON configuration.
Use an absolute executable followed by its arguments as an array, and use only a trusted local list adapter.
The adapter returns a JSON array of rows with a unique `id`, Unix timestamp `started_at`, and optional `owner` and absolute `worktree`.
An owner supplies the exact `harness` and `session` identifiers.

The report protects resources whose owner is present, even with a missing worktree.
A current live owner protects the resource even in a partial CMUX snapshot.
The report identifies an orphan when a complete snapshot confirms the owner ended, or when an ownerless resource records a missing worktree.
A named owner whose liveness cannot be established stays unresolved.
The command produces a report and performs no notifications or stops.

## Notify the Fleet coordinator

From the exact enrolled Fleet coordinator session, run `hailing-frequencies fleet-operations resources notify --config /path/to/private-inventory.json --id RESOURCE_ID` to explicitly queue one report to that coordinator's CMUX inbox.
The command verifies that the calling native process matches the enrolled coordinator.
It reruns the trusted list adapter and requires an orphan verdict for that resource before queuing anything.
Protected, unresolved and missing rows are refused.
The notice contains the resource identity and the evidence behind its verdict.
The command grants no cleanup authority and performs no resource stop.

A private receipt under `fleet-resource-notifications` prevents another submission for the same kind, resource ID and start time.
An uncertain receipt means the message may have arrived and is never replayed automatically.
Inspect the coordinator inbox for the exact receipt before deciding what to do next.
A queued result confirms inbox submission, and the coordinator's receipt confirms delivery.
