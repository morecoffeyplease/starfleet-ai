import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { assembleState, createRouteHandler, startServer } from "../lib/server.mjs";
import { acquireLock } from "../lib/serve.mjs";
import { executeConversationCommand, replyToThread } from "../lib/conversation-commands.mjs";
import { FIXTURES, snapshotFixture } from "./helpers.mjs";

function stateDirectory(t, includeOptional = true) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-server-"));
  const directory = path.join(root, "trailhead");
  fs.mkdirSync(directory, { recursive: true });
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  fs.copyFileSync(path.join(FIXTURES, "page.snapshot.json"), path.join(directory, "snapshot.json"));
  fs.copyFileSync(path.join(FIXTURES, "page.config.json"), path.join(directory, "config.json"));
  if (includeOptional) {
    for (const name of ["briefing", "notes", "queue", "acks", "threads"])
      fs.copyFileSync(path.join(FIXTURES, `page.${name}.json`), path.join(directory, `${name}.json`));
  }
  return directory;
}

test("API routes require the per-start credential", async (t) => {
  const directory = stateDirectory(t);
  const routes = createRouteHandler({ stateDirectory: directory, credential: "fixture-key" });
  const denied = await routes.dispatch({ method: "GET", url: "/api/state" });
  assert.equal(denied.status, 401);
  const allowed = await routes.dispatch({ method: "GET", url: "/api/state", headers: { authorization: "Bearer fixture-key" } });
  assert.equal(allowed.status, 200);
  assert.equal(JSON.parse(allowed.body).snapshot.project, "Trailhead");
  const entry = await routes.dispatch({ method: "GET", url: "/?key=fixture-key" });
  assert.equal(entry.status, 303);
  assert.equal(entry.headers.Location, "/");
  assert.match(entry.headers["Set-Cookie"], /HttpOnly/);
});

test("state assembly reads all optional files and supplies empty defaults", (t) => {
  const complete = assembleState(stateDirectory(t, true));
  assert.equal(complete.briefing.focus, "Clear the handoff issue before opening the second route.");
  assert.equal(complete.notes["1001"].next, "Pick up the route marker check.");
  assert.deepEqual(complete.queue.order, [1001, 1002, 1003, 1004, 1005]);
  assert.deepEqual(complete.acks, { revision: 0, acknowledged: [] });
  assert.equal(complete.threads.revision, 0);
  assert.equal(complete.threads.threads.length, 2);
  assert.equal(complete.threads.threads.some((thread) => thread.anchor.issue === 4001), true);
  assert.deepEqual(complete.decisions, { revision: 0, decisions: [] });
  assert.equal(complete.snapshotFailure, null);

  const empty = assembleState(stateDirectory(t, false));
  assert.deepEqual(empty.briefing, { progress: "", focus: "", scope: "", updatedAt: null });
  assert.deepEqual(empty.notes, {});
  assert.deepEqual(empty.queue, { order: [], placements: {} });
  assert.deepEqual(empty.acks, { revision: 0, acknowledged: [] });
  assert.deepEqual(empty.threads, { revision: 0, threads: [] });
  assert.deepEqual(empty.decisions, { revision: 0, decisions: [] });
  assert.equal(empty.snapshotFailure, null);
});

test("plan preview stores and delivers comments with plan origin, then attaches them after apply", async (t) => {
  const directory = stateDirectory(t, false);
  const configFile = path.join(directory, "config.json");
  const config = JSON.parse(fs.readFileSync(configFile, "utf8"));
  config.maintainer = { notify: ["notify-command", "plan-comment"] };
  fs.writeFileSync(configFile, JSON.stringify(config, null, 2) + "\n");
  const snapshot = snapshotFixture();
  const planPreview = {
    fileName: "sample-plan.json",
    counts: { decided: 1, undecided: 2, omitted: 1 },
    undecidedIssues: [{ number: 1001, title: "Undecided item", url: "https://github.com/example-org/trailhead/issues/1001", board: { lane: "Trail crew" } }],
  };
  const notifications = [];
  const routes = createRouteHandler({
    stateDirectory: directory,
    credential: "plan-preview-key",
    snapshot,
    planPreview,
    run: async (command, args, options) => {
      notifications.push({ command, args, input: options.input });
      return { status: 0 };
    },
  });
  const beforeSnapshot = fs.readFileSync(path.join(directory, "snapshot.json"));
  const headers = { authorization: "Bearer plan-preview-key", "content-type": "application/json" };
  const state = await routes.dispatch({ method: "GET", url: "/api/state", headers });
  assert.equal(state.status, 200);
  assert.deepEqual(JSON.parse(state.body).snapshot, snapshot);
  assert.deepEqual(JSON.parse(state.body).planPreview, planPreview);
  assert.equal(fs.existsSync(path.join(directory, "acks.json")), false, "preview assembly does not create the acknowledgement baseline");

  const created = await routes.dispatch({
    method: "POST",
    url: "/api/threads",
    headers,
    body: { anchor: { kind: "item", issue: 9999, label: "Planned later item" }, text: "Please include this issue in the route plan.", revision: 0 },
  });
  assert.equal(created.status, 200);
  let thread = JSON.parse(created.body).threads[0];
  assert.deepEqual(thread.origin, { kind: "plan-preview", fileName: "sample-plan.json" });
  assert.deepEqual(notifications[0], {
    command: "notify-command",
    args: ["plan-comment"],
    input: 'Ready Room: new comment on "Planned later item" on plan preview "sample-plan.json". Run: ready-room inbox --project Trailhead\n',
  });

  const repliedByOperator = await routes.dispatch({
    method: "POST",
    url: `/api/threads/${thread.id}/messages`,
    headers,
    body: { text: "The item should stay in the first milestone.", revision: 1 },
  });
  assert.equal(repliedByOperator.status, 200);
  thread = JSON.parse(repliedByOperator.body).threads[0];
  assert.deepEqual(thread.origin, { kind: "plan-preview", fileName: "sample-plan.json" });
  assert.equal(thread.messages.length, 2);
  assert.equal(notifications.length, 2);

  const inbox = executeConversationCommand("inbox", {
    flags: { project: "trailhead", state: path.dirname(directory) },
    positionals: ["inbox"],
    readStdin: () => "",
  });
  assert.deepEqual(inbox.data.messages.map((message) => message.origin), [
    { kind: "plan-preview", fileName: "sample-plan.json" },
    { kind: "plan-preview", fileName: "sample-plan.json" },
  ]);
  assert.match(inbox.human, /Plan preview: sample-plan\.json/);
  inbox.afterOutput();

  const maintainerReply = replyToThread(directory, thread.id, "Place it under the second milestone.");
  assert.equal(maintainerReply.state, "answered");
  const beforeApplySnapshot = fs.readFileSync(path.join(directory, "snapshot.json"));
  const refused = [
    ["/api/acks", {}],
    ["/api/acks/all", {}],
    ["/api/decisions", { action: "defer", issue: 9999, reason: "Not now", revision: 0 }],
    ["/api/decisions", { action: "approve", issue: 9999, result: "Approved", revision: 0 }],
    ["/api/decisions/decision-id/withdraw", {}],
    ["/api/proposals/approve", { issue: 9999 }],
    ["/api/proposals/park", { issue: 9999 }],
    ["/api/proposals/decline", { issue: 9999 }],
    ["/api/refresh", {}],
  ];
  for (const [route, body] of refused) {
    const result = await routes.dispatch({ method: "POST", url: route, headers, body });
    assert.equal(result.status, 403, `${route} is refused`);
    assert.match(JSON.parse(result.body).error, /conversation actions only/);
  }
  assert.equal(fs.readFileSync(path.join(directory, "snapshot.json")).equals(beforeApplySnapshot), true, "preview comments and refused actions do not change the saved snapshot");
  assert.equal(beforeSnapshot.equals(beforeApplySnapshot), true, "conversation actions leave the saved snapshot unchanged before apply");
  assert.equal(fs.existsSync(path.join(directory, "acks.json")), false, "preview actions do not create acknowledgement state");
  assert.equal(fs.existsSync(path.join(directory, "queue.json")), false, "preview actions do not create queue state");

  const appliedSnapshot = structuredClone(snapshot);
  appliedSnapshot.items.push({ number: 9999, title: "Planned later item", milestone: appliedSnapshot.milestones[0].number, entries: [] });
  fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(appliedSnapshot, null, 2) + "\n");
  const normalState = assembleState(directory);
  assert.equal(normalState.planPreview, undefined);
  assert.equal(normalState.snapshot.items.some((item) => Number(item.number) === 9999), true);
  const attached = normalState.threads.threads.find((item) => item.id === thread.id);
  assert.deepEqual(attached.anchor, { kind: "item", issue: 9999, entry: null, label: "Planned later item" });
  assert.deepEqual(attached.origin, { kind: "plan-preview", fileName: "sample-plan.json" });
  assert.equal(attached.messages.at(-1).text, "Place it under the second milestone.");

});

test("refresh is rate limited and announces successful state changes", async (t) => {
  const directory = stateDirectory(t);
  let timestamp = 100_000;
  let refreshes = 0;
  const routes = createRouteHandler({
    stateDirectory: directory,
    credential: "refresh-key",
    now: () => timestamp,
    refreshSnapshot: async () => {
      refreshes += 1;
      return { ...snapshotFixture(), takenAt: new Date(timestamp).toISOString() };
    },
  });
  const received = [];
  routes.subscribe((event) => received.push(event));
  const headers = { authorization: "Bearer refresh-key" };
  const first = await routes.dispatch({ method: "POST", url: "/api/refresh", headers });
  assert.equal(first.status, 200);
  assert.equal(refreshes, 1);
  assert.match(received[0], /event: state/);
  const limited = await routes.dispatch({ method: "POST", url: "/api/refresh", headers });
  assert.equal(limited.status, 429);
  assert.equal(refreshes, 1);
  timestamp += 60_000;
  const second = await routes.dispatch({ method: "POST", url: "/api/refresh", headers });
  assert.equal(second.status, 200);
  assert.equal(refreshes, 2);
});

test("failed refresh records its source without replacing the last good snapshot, then clears after success", async (t) => {
  const directory = stateDirectory(t);
  const snapshotFile = path.join(directory, "snapshot.json");
  const original = fs.readFileSync(snapshotFile);
  let timestamp = Date.parse("2026-12-03T20:00:00.000Z");
  let fail = true;
  const routes = createRouteHandler({
    stateDirectory: directory,
    credential: "refresh-failure-key",
    now: () => timestamp,
    refreshSnapshot: async () => {
      if (fail) throw new Error("QUERY_PROJECT_ITEMS failed: synthetic board error");
      return { ...snapshotFixture(), takenAt: new Date(timestamp).toISOString() };
    },
  });
  const headers = { authorization: "Bearer refresh-failure-key" };
  const failed = await routes.dispatch({ method: "POST", url: "/api/refresh", headers });
  assert.equal(failed.status, 500);
  assert.deepEqual(fs.readFileSync(snapshotFile), original);
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(directory, "snapshot.failure.json"), "utf8")), {
    attemptedAt: "2026-12-03T20:00:00.000Z",
    source: "board",
    query: "QUERY_PROJECT_ITEMS",
    message: "QUERY_PROJECT_ITEMS failed: synthetic board error",
  });
  assert.equal(assembleState(directory).snapshotFailure.source, "board");
  fail = false;
  timestamp += 60_000;
  const succeeded = await routes.dispatch({ method: "POST", url: "/api/refresh", headers });
  assert.equal(succeeded.status, 200);
  assert.equal(fs.existsSync(path.join(directory, "snapshot.failure.json")), false);
});

test("the lock prevents a second server and releases only its own file", (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-lock-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const lock = acquireLock(root, 1234);
  assert.equal(JSON.parse(fs.readFileSync(lock.file, "utf8")).pid, 1234);
  assert.throws(() => acquireLock(root, 5678), /server lock already exists/);
  lock.release();
  assert.equal(fs.existsSync(lock.file), false);
  lock.release();
});

test("HTTP server serves the capability URL and credentialed state", async (t) => {
  const directory = stateDirectory(t);
  let app;
  try {
    app = await startServer({ stateDirectory: directory, port: 0 });
  } catch (error) {
    if (["EACCES", "EPERM", "EADDRNOTAVAIL"].includes(error.code)) {
      t.skip(`Loopback socket binding is unavailable: ${error.code}`);
      return;
    }
    throw error;
  }
  t.after(() => app?.close());
  const denied = await fetch(`${app.origin}/api/state`);
  assert.equal(denied.status, 401);
  const challenge = await fetch(app.url, { redirect: "manual" });
  assert.equal(challenge.status, 303);
  const cookie = challenge.headers.get("set-cookie").split(";")[0];
  const page = await fetch(new URL(challenge.headers.get("location"), app.origin), { headers: { cookie } });
  assert.equal(page.status, 200);
  const response = await fetch(`${app.origin}/api/state`, { headers: { cookie } });
  assert.equal(response.status, 200);
  const value = await response.json();
  assert.equal(value.snapshot.project, "Trailhead");
  assert.equal(value.threads.threads.length, 2);
  assert.equal(value.threads.threads.some((thread) => thread.anchor.issue === 4001), true);
});


test("credential entry redirects without losing print or other query parameters", async (t) => {
  const routes = createRouteHandler({ stateDirectory: stateDirectory(t), credential: "fixture-key" });
  const entry = await routes.dispatch({ method: "GET", url: "/?key=fixture-key&print=1&tab=map&tab=queue" });
  assert.equal(entry.status, 303);
  assert.equal(entry.headers.Location, "/?print=1&tab=map&tab=queue");
  assert.match(entry.headers["Set-Cookie"], /readyroom=fixture-key/);
});

test("print response inlines escaped authenticated state and normal response stays unchanged", async (t) => {
  const directory = stateDirectory(t);
  const snapshotFile = path.join(directory, "snapshot.json");
  const snapshot = JSON.parse(fs.readFileSync(snapshotFile, "utf8"));
  const title = "</script><script>alert(1)</script>&>\u2028\u2029";
  snapshot.items[0].title = title;
  fs.writeFileSync(snapshotFile, JSON.stringify(snapshot, null, 2) + "\n");
  const routes = createRouteHandler({ stateDirectory: directory, credential: "fixture-key" });
  const headers = { authorization: "Bearer fixture-key" };
  const normal = await routes.dispatch({ method: "GET", url: "/", headers });
  assert.equal(normal.status, 200);
  assert.equal(normal.body, fs.readFileSync(new URL("../web/index.html", import.meta.url), "utf8"));
  assert.equal(normal.body.includes("initial-state"), false);

  const printable = await routes.dispatch({ method: "GET", url: "/?print=1", headers });
  assert.equal(printable.status, 200);
  assert.match(printable.body, /<title>Ready Room \(not drawn\)<\/title>/);
  const block = printable.body.match(/<script type="application\/json" id="initial-state">([\s\S]*?)<\/script>/);
  assert.ok(block);
  assert.equal(block[1].includes("</script>"), false);
  for (const escaped of ["\\u003c", "\\u003e", "\\u0026", "\\u2028", "\\u2029"])
    assert.equal(block[1].includes(escaped), true, `${escaped} should be escaped in the JSON script block`);
  const inlined = JSON.parse(block[1]);
  assert.deepEqual(Object.keys(inlined).sort(), ["acks", "briefing", "config", "decisions", "notes", "queue", "snapshot", "snapshotFailure", "threads", "unacknowledged"]);
  assert.deepEqual(Object.keys(inlined.unacknowledged).sort(), ["blockerFix", "other"]);
  assert.equal(inlined.snapshot.items[0].title, title);
});

test("page action requests enforce credential, JSON type, size, and origin before handling", async (t) => {
  const routes = createRouteHandler({ stateDirectory: stateDirectory(t), credential: "action-key" });
  const url = "/api/acks";
  const body = { id: "item:1001" };
  const denied = await routes.dispatch({ method: "POST", url, body, headers: { "content-type": "application/json" } });
  assert.equal(denied.status, 401);

  const credential = { authorization: "Bearer action-key", "content-type": "application/json" };
  const wrongType = await routes.dispatch({ method: "POST", url, body, headers: { ...credential, "content-type": "text/plain" } });
  assert.equal(wrongType.status, 415);
  const tooLarge = await routes.dispatch({ method: "POST", url, body, bodyBytes: 64 * 1024 + 1, headers: credential });
  assert.equal(tooLarge.status, 413);
  const wrongOrigin = await routes.dispatch({ method: "POST", url, body, headers: { ...credential, origin: "https://example.invalid" } });
  assert.equal(wrongOrigin.status, 403);
  const allowedOrigin = await routes.dispatch({ method: "POST", url, body, headers: { ...credential, origin: "http://127.0.0.1" } });
  assert.equal(allowedOrigin.status, 200);
});

test("page actions reach the handler, announce changes, and state includes revisions and additions", async (t) => {
  const directory = stateDirectory(t);
  const routes = createRouteHandler({ stateDirectory: directory, credential: "action-key" });
  const events = [];
  routes.subscribe((event) => events.push(event));
  const headers = { authorization: "Bearer action-key", "content-type": "application/json" };
  const action = await routes.dispatch({ method: "POST", url: "/api/acks", headers, body: { id: "item:1001" } });
  assert.equal(action.status, 200);
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(directory, "acks.json"), "utf8")).acknowledged.includes("item:1001"), true);
  assert.equal(events.length, 1);
  assert.match(events[0], /event: state/);

  const state = await routes.dispatch({ method: "GET", url: "/api/state", headers });
  assert.equal(state.status, 200);
  const value = JSON.parse(state.body);
  assert.deepEqual(Object.keys(value.threads).sort(), ["revision", "threads"]);
  assert.equal(Number.isInteger(value.threads.revision), true);
  assert.deepEqual(Object.keys(value.unacknowledged).sort(), ["blockerFix", "other"]);
  assert.equal(Array.isArray(value.unacknowledged.blockerFix), true);
  assert.equal(Array.isArray(value.unacknowledged.other), true);
  assert.deepEqual(value.decisions, { revision: 0, decisions: [] });
});

test("HTTP page actions enforce the body limit and content type before handler execution", async (t) => {
  const directory = stateDirectory(t);
  let app;
  try {
    app = await startServer({ stateDirectory: directory, credential: "action-key", port: 0 });
  } catch (error) {
    if (["EACCES", "EPERM", "EADDRNOTAVAIL"].includes(error.code)) {
      t.skip(`Loopback socket binding is unavailable: ${error.code}`);
      return;
    }
    throw error;
  }
  t.after(() => app?.close());
  const headers = { authorization: "Bearer action-key" };
  const wrongType = await fetch(`${app.origin}/api/acks`, { method: "POST", headers: { ...headers, "content-type": "text/plain" }, body: "{}" });
  assert.equal(wrongType.status, 415);
  const oversized = await fetch(`${app.origin}/api/acks`, { method: "POST", headers: { ...headers, "content-type": "application/json" }, body: JSON.stringify({ id: "x".repeat(70_000) }) });
  assert.equal(oversized.status, 413);
  const foreignOrigin = await fetch(`${app.origin}/api/acks`, { method: "POST", headers: { ...headers, "content-type": "application/json", origin: "https://example.invalid" }, body: JSON.stringify({ id: "item:1001" }) });
  assert.equal(foreignOrigin.status, 403);
});
