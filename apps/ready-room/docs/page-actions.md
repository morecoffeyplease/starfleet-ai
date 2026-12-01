# Ready Room page actions

The page calls `handlePageAction({ method, route, body }, context)` with an already-parsed JSON body.
The function returns `{ status, body }` and does not implement HTTP transport.
The context supplies the project state directory, project name, config, saved snapshot, injected command runner, and clock.
The HTTP server supplies the saved state and runner for each action request.

## HTTP guards and state

Every page action requires `POST` and the same local credential as the rest of the API.
The request must use `Content-Type: application/json` and a body no larger than 64 KB.
When an `Origin` header is present, it must match the server's own origin.
An unknown route returns `404`, and a known route with another method returns `405`.
Invalid request bodies return `400` with a one-sentence error naming the field.
Storage errors retain their status when provided and otherwise return `400`.

`GET /api/state` returns the saved snapshot, config, briefing, notes, Queue state, acknowledgements, and conversations.
The `threads` field has `{ "threads": [...], "revision": N }`, matching the thread action responses.
The `unacknowledged` field has `{ "blockerFix": [...], "other": [...] }`, matching the acknowledgement action responses.
Successful state changes announce an event so every open page reloads its saved state.

## Conversation routes

`POST /api/threads` takes an anchor, message text, and the current thread revision.
Its success body has `{ "threads": [...], "revision": N, "delivery": { "delivered": true, "reason": null } }`.
A stale revision returns `409` with the current thread list and revision, and the message is not stored.
A missing, failed, or timed-out notification still returns `200` after storing the message, with `delivery.delivered` false and a reason.

`POST /api/threads/ID/messages` takes message text and the current thread revision.
It adds an operator message and runs the configured notification command after storing the message.
A stale revision returns `409` with the current thread list and revision.
A failed notification keeps the message and returns its delivery reason.

`POST /api/threads/ID/retry` takes the current thread revision.
It sends the existing latest undelivered operator message notification again without adding a duplicate message.
A stale revision returns `409`, and a thread without an undelivered operator message also returns `409`.

`POST /api/threads/ID/close` closes one conversation with the current thread revision.
`POST /api/threads/close-all` closes every open conversation with the current thread revision.
Both routes return `{ "threads": [...], "revision": N, "delivery": null }` when successful.
A stale revision returns `409` with the current thread list and revision.

## Acknowledgement routes

`POST /api/acks` takes an addition id such as `{ "id": "item:4001" }`.
The id must identify an addition in the current snapshot.
The success body has `{ "acknowledged": [...], "unacknowledged": { "blockerFix": [...], "other": [...] } }`.

`POST /api/acks/all` accepts an empty JSON body or `{}`.
It returns the acknowledged ids and the remaining unacknowledged additions in the same split shape.

## Decision route

`POST /api/decisions` accepts `approve`, `park`, `decline`, `bring_back`, or `defer` as its action.
Every decision includes a positive `issue` number from the saved snapshot.
`approve` requires a positive `milestone` number.
`park` requires `until` to be a positive milestone number or the string `planning`.
`defer` requires a non-empty `reason`.
`confirm` is optional and must be a boolean when supplied.

An absent or false `confirm` returns a plain-language preview and does not call the injected command runner.
Only `confirm: true` executes GitHub reads and writes through the existing write executor.
The page displays the preview as a list titled `This will change on GitHub:` and sends the confirmed request only after the operator chooses Confirm.
A read-only project returns `403`, and an ineligible issue returns `409`.
Partial execution returns `502` with `done`, `failed`, and `remaining` lists so the page can report what changed, what failed, and what was not attempted.
Preview lines use sanitized issue titles from the saved snapshot.

`approve` and `park` require an issue in the snapshot's `proposed` list.
`decline` accepts an issue in either the `proposed` or `parked` list.
`bring_back` requires an issue in the snapshot's `parked` list.
`defer` requires an unacknowledged item or entry addition whose issue is approved or a blocker fix.

## Roles and effects

The operator uses the page to browse the roadmap, comment on anchored details, reply to conversations, acknowledge additions, and decide what happens to proposals.
The maintainer reviews operator messages with `ready-room inbox --project trailhead` and replies with `ready-room reply THREAD -`.
The orchestrator registers work through the documented GitHub contract and command line.
Conversation and acknowledgement routes write only to the project's local state directory.
Notification input contains the anchor label and inbox command, never the operator message text.
After a confirmed decision makes at least one GitHub change, the configured refresh function saves a fresh snapshot and the server announces the state change.
