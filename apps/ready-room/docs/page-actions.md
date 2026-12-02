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

`GET /api/state` returns the saved snapshot, config, briefing, notes, Queue state, acknowledgements, conversations, and decision requests.
The `threads` field has `{ "threads": [...], "revision": N }`, matching the thread action responses.
The `decisions` field has `{ "decisions": [...], "revision": N }`.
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

## Defer request routes

`POST /api/decisions` accepts only `action: "defer"` with a positive `issue` number from the saved snapshot, a non-empty `reason`, and the current decision request `revision`.
Any other action returns `400` and tells the caller to use the conversation.
The route validates that the issue is an unacknowledged addition whose approval is `approved` or `blocker_fix`, and refuses a read-only project with `403`.
An ineligible issue returns `409`, and a stale revision returns `409`.
Only one defer request in `requested` state can exist per issue.
The route stores the request in `decisions.json` and returns `{ "decisions": [...], "revision": N, "delivery": { "delivered": true, "reason": null } }`.
The response remains successful when notification is missing, fails, or times out, and `delivery.delivered` is false with a reason.
The notification line is `Ready Room: new decision on "<issue title>". Run: ready-room decisions --project NAME`.
Notification input includes no conversation message text or server credential.
The page asks for a deferral reason, then presents one confirmation with Cancel.
The page never calls `gh`, the write executor, or the configured snapshot refresh when recording a defer request.

`POST /api/decisions/ID/withdraw` takes the current decision request revision and changes a waiting request to `withdrawn`.
`POST /api/decisions/ID/retry` takes the current revision and sends an undelivered waiting request notification again without adding a second request.
Both routes return the updated decisions list and revision, and a stale revision returns `409`.
The page reports `Requested: defer. Waiting for the roadmap maintainer.` with Withdraw while a defer request waits.
It can also show Done, Failed, and Not delivered states for that request.

Proposal outcomes are discussed in the conversation and recorded directly by the roadmap maintainer with `ready-room approve`, `ready-room park`, `ready-room decline`, or `ready-room bring-back`.
Those commands do not call this route.

## Roles and effects

The operator uses the page to read the roadmap, comment on anchored details, reply to conversations, acknowledge additions, and ask to defer an unacknowledged addition.
The page never writes to GitHub; only the roadmap maintainer's outcome commands record proposal outcomes in GitHub.
The roadmap maintainer reviews defer requests with `ready-room decisions --project trailhead` and carries one out with `ready-room decide ID --project trailhead`.
The maintainer reviews operator messages with `ready-room inbox --project trailhead` and replies with `ready-room reply THREAD -`.
The orchestrator registers work through the documented GitHub contract and command line.
Conversation and acknowledgement routes write only to the project's local state directory.
Notification input contains the anchor label and inbox command, never the operator message text.
Successful local changes announce an event so open pages reload their saved state.
