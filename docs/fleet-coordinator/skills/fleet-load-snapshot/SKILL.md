---
name: fleet-load-snapshot
description: Gather a read-only inventory of local process, browser, development-stack, and container load for an authorized Fleet Coordinator.
metadata:
  starfleet-owner: fleet-coordinator
---

# Take a read-only load snapshot

Use this skill only when approved standing context identifies this session as the Fleet Coordinator.
Use the approved host and worktree scope for every command.
These commands inspect local resources and do not change them.

## Gather the snapshot

1. Read the approved lane roster, coordinator worktree, owner routes, and retained-item records.
   Keep the inventory within the approved host and instance scope.
2. Capture local process load, identity, owner, and age with the command for the host operating system.

   ```sh
   # macOS
   ps -axr -o %cpu,user,pid,ppid,lstart,etime,comm

   # Linux
   ps -eo pcpu,user,pid,ppid,lstart,etime,comm --sort=-pcpu
   ```

3. Review the process output for browsers, development servers, workers, and other long-running commands.
   Record observed CPU use, process owner, PID, parent PID, start time, elapsed time, and executable.
   A process CPU sample ranks candidates for inspection.
   Compare against Warp reservations before classifying the load as unmanaged.
   Treat a PID as one observation only because the operating system can reuse it.
   Use the start time and executable to distinguish the process instance.
   Use `lsof -a -p PID -d cwd` for one exact process when its working directory can help match a worktree.
   If the command is unavailable or blocked, record the working directory as unknown.
4. Read the current CMUX projection and the visible workspace tree.

   ```sh
   cmux current --json --limit 200
   cmux --json tree --workspace WORKSPACE_ID
   ```

5. Read Warp Drive's passive reservation snapshot.

   ```sh
   warp-drive status
   ```

   Use `warp-drive inspect REQUEST_ID` only for a request that appears in the snapshot.
   A reservation does not prove that a process caused host load.
6. If Docker is part of the approved scope, list Compose projects and containers.

   ```sh
   docker compose ls --all
   docker ps --all --no-trunc --format 'table {{.ID}}\t{{.Image}}\t{{.Names}}\t{{.CreatedAt}}\t{{.Status}}'
   ```

   Use the label names in the instance's approved attribution rules when inspecting a specific container.
   For example, `docker inspect --format '{{.Id}} {{.Created}} {{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}}' CONTAINER_ID` returns its identity and Compose labels.
   Keep environment variables, raw process arguments, and unrelated labels out of the report.
7. Record each observation in one table with resource type, stable identity, observed CPU if available, owner session, worktree, age, matching records, custody, and next action.
   Use the full container ID and its creation time for a container identity.
   Use PID, process start time, and executable for a process identity.
   Use the exact CMUX session, surface, workspace, Warp request, lane, and worktree values that match the observation.
   Cite the read-only evidence for each owner and age attribution.
   Mark missing evidence as unknown and inconsistent evidence as conflicting.

## Reconcile custody

Match process and browser observations to exact CMUX session and surface records, then compare those records with the approved lane roster and owner checkpoints.
Match development stacks to their worktree or Compose project and service labels when available.
Match managed CPU work to its Warp request ID and checkout identity.
Do not infer ownership from a process name, browser title, workspace title, directory name, or container name alone.

Preserve every resource listed in the approved retained-item record.
Mark resources with unknown or conflicting custody as unknown or conflicting and keep them out of any stop decision.
Do not call a resource an orphan because one record is missing.
Send live owners the exact observation and matching evidence through the approved route.
Treat a missing owner reply as unresolved custody.

This snapshot does not authorize a stop.
A future stop requires explicit operator approval for the positively identified orphan unless an existing applicable grant already covers it.
Do not issue stop, shutdown, restart, or prune commands while collecting a snapshot.
Before any later authorized stop, revalidate the exact process or full container identity and owner, then use the instance's supported command.
Never use a broad shutdown such as `docker compose down`, or any prune command.
Never add an automatic stop to a report, timer, or event handler.

## Later pilot plan

A later pilot is scoped to one approved instance for one week.
Its planned triggers are daily and weekly timers plus an aged-drain event wake.
The operator must approve the timer windows and aged-drain threshold because this guidance defines neither value.
Add the pilot's approved guard only after the first plan receives operator approval.
This delivery installs no timer, watcher, event handler, or guard.
