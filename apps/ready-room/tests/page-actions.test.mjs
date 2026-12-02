import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { loadAcks } from "../lib/acks.mjs";
import { readDecisionRequests } from "../lib/decision-requests.mjs";
import { createThread, readThreads, updateThreadDelivery } from "../lib/threads.mjs";
import { handlePageAction } from "../lib/page-actions.mjs";

function temporaryState(t) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-page-actions-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function snapshot() {
  return {
    milestones: [{ number: 1, title: "Trailhead gate" }],
    proposed: [4001],
    parked: [{ number: 4002, until: "planning" }],
    items: [
      { number: 4001, title: "Offer a printed route card", approval: "proposed", entries: [] },
      { number: 4002, title: "Prepare the route map", approval: "parked", entries: [] },
      { number: 4003, title: "Repair the sample route", approval: "approved", entries: [{ id: 1, text: "Restore the printed route" }] },
      { number: 4004, title: "Fix the route blocker", approval: "blocker_fix", entries: [] },
      { number: 4005, title: "Ordinary roadmap item", approval: "approved", entries: [] },
    ],
  };
}

function context(t, options = {}) {
  return {
    stateDirectory: options.stateDirectory || temporaryState(t),
    projectName: "Trailhead",
    config: { repo: "example-org/trailhead", name: "Trailhead", operator: { name: "Trailhead operator" }, ...(options.config || {}) },
    snapshot: options.snapshot || snapshot(),
    run: options.run || (async () => ({ status: 0, stdout: "ok" })),
    now: () => new Date("2026-12-01T12:00:00.000Z"),
  };
}

function request(route, body, options = {}) {
  return { method: options.method || "POST", route, body };
}

function messageBody(directory, overrides = {}) {
  return {
    anchor: { kind: "item", issue: 4001, entry: null, label: "Route card" },
    text: "Please review the route card.",
    revision: readThreads(directory).revision,
    ...overrides,
  };
}

function decisionBody(ctx, overrides = {}) {
  return { revision: readDecisionRequests(ctx.stateDirectory).revision, ...overrides };
}

test("POST /api/threads creates a conversation and reports delivery", async (t) => {
  const calls = [];
  const ctx = context(t, {
    config: { maintainer: { notify: ["notify", "--quiet"] } },
    run: async (command, args, options) => { calls.push({ command, args, input: options.input }); return { status: 0 }; },
  });
  const result = await handlePageAction(request("/api/threads", messageBody(ctx.stateDirectory)), ctx);
  assert.equal(result.status, 200);
  assert.equal(result.body.threads.length, 1);
  assert.equal(result.body.threads[0].messages[0].author, "operator");
  assert.equal(result.body.delivery.delivered, true);
  assert.equal(result.body.revision, readThreads(ctx.stateDirectory).revision);
  assert.equal(calls.length, 1);
});

test("POST /api/threads/ID/messages stores an operator message and notifies", async (t) => {
  const ctx = context(t, { config: { maintainer: { notify: ["notify"] } } });
  const created = createThread(ctx.stateDirectory, {
    anchor: { kind: "item", issue: 4001, entry: null, label: "Route card" }, text: "First note.",
  }, 0);
  const response = await handlePageAction(request(`/api/threads/${created.thread.id}/messages`, {
    text: "Please add a clear legend.", revision: readThreads(ctx.stateDirectory).revision,
  }), ctx);
  assert.equal(response.status, 200);
  assert.equal(response.body.threads[0].messages.at(-1).author, "operator");
  assert.equal(response.body.delivery.delivered, true);
});

test("POST /api/threads/ID/retry resends the latest notification without adding a message", async (t) => {
  const calls = [];
  const ctx = context(t, {
    config: { maintainer: { notify: ["notify"] } },
    run: async (_command, _args, options) => { calls.push(options.input); return { status: 0 }; },
  });
  const created = createThread(ctx.stateDirectory, {
    anchor: { kind: "item", issue: 4001, entry: null, label: "Route card" }, text: "First note.",
  }, 0);
  updateThreadDelivery(ctx.stateDirectory, created.thread.id, "not_delivered", "Command unavailable.", 1);
  const response = await handlePageAction(request(`/api/threads/${created.thread.id}/retry`, { revision: 2 }), ctx);
  assert.equal(response.status, 200);
  assert.equal(response.body.delivery.delivered, true);
  assert.equal(response.body.threads[0].messages.length, 1);
  assert.equal(calls.length, 1);
  assert.doesNotMatch(calls[0], /First note\./);
});

test("POST /api/threads/ID/close closes one conversation", async (t) => {
  const ctx = context(t);
  const created = createThread(ctx.stateDirectory, {
    anchor: { kind: "item", issue: 4001, entry: null, label: "Route card" }, text: "First note.",
  }, 0);
  const response = await handlePageAction(request(`/api/threads/${created.thread.id}/close`, { revision: 1 }), ctx);
  assert.equal(response.status, 200);
  assert.equal(response.body.threads[0].state, "closed");
  assert.equal(response.body.delivery, null);
});

test("POST /api/threads/close-all closes every open conversation", async (t) => {
  const ctx = context(t);
  const anchor = { kind: "item", issue: 4001, entry: null, label: "Route card" };
  createThread(ctx.stateDirectory, { anchor, text: "First note." }, 0);
  createThread(ctx.stateDirectory, { anchor: { ...anchor, label: "Route legend" }, text: "Second note." }, 1);
  const response = await handlePageAction(request("/api/threads/close-all", { revision: 2 }), ctx);
  assert.equal(response.status, 200);
  assert.deepEqual(response.body.threads.map((thread) => thread.state), ["closed", "closed"]);
  assert.equal(response.body.delivery, null);
});

test("POST /api/acks acknowledges one addition", async (t) => {
  const ctx = context(t);
  loadAcks(ctx.stateDirectory, { milestones: [], items: [] });
  const response = await handlePageAction(request("/api/acks", { id: "item:4001" }), ctx);
  assert.equal(response.status, 200);
  assert(response.body.acknowledged.includes("item:4001"));
  assert(!response.body.unacknowledged.other.some((addition) => addition.id === "item:4001"));
});

test("POST /api/acks/all acknowledges every addition in the snapshot", async (t) => {
  const ctx = context(t);
  loadAcks(ctx.stateDirectory, { milestones: [], items: [] });
  const response = await handlePageAction(request("/api/acks/all"), ctx);
  assert.equal(response.status, 200);
  assert.equal(response.body.unacknowledged.blockerFix.length + response.body.unacknowledged.other.length, 0);
  assert(response.body.acknowledged.includes("item:4001"));
});

test("POST /api/decisions accepts defer only and runs only the maintainer notification command", async (t) => {
  const calls = [];
  const stateDirectory = temporaryState(t);
  loadAcks(stateDirectory, { milestones: [], items: [] });
  const ctx = context(t, {
    stateDirectory,
    config: { maintainer: { notify: ["notify", "--quiet"] } },
    run: async (command, args, options) => { calls.push({ command, args, input: options.input }); return { status: 0 }; },
  });
  const response = await handlePageAction(request("/api/decisions", decisionBody(ctx, { action: "defer", issue: 4004, reason: "Needs one more review." })), ctx);
  assert.equal(response.status, 200);
  assert.deepEqual(Object.keys(response.body).sort(), ["decisions", "delivery", "revision"]);
  assert.equal(response.body.decisions[0].state, "requested");
  assert.equal(response.body.decisions[0].action, "defer");
  assert.equal(response.body.decisions[0].reason, "Needs one more review.");
  assert.equal(response.body.delivery.delivered, true);
  assert.equal(response.body.revision, readDecisionRequests(ctx.stateDirectory).revision);
  assert.deepEqual(calls, [{
    command: "notify",
    args: ["--quiet"],
    input: 'Ready Room: new decision on "Fix the route blocker". Run: ready-room decisions --project Trailhead\n',
  }]);
  assert(calls.every((call) => call.command !== "gh"));
});

test("read-only projects refuse defer requests", async (t) => {
  let runCount = 0;
  const ctx = context(t, { config: { readOnly: true }, run: async () => { runCount += 1; return { status: 0 }; } });
  const response = await handlePageAction(request("/api/decisions", decisionBody(ctx, { action: "defer", issue: 4004, reason: "Needs one more review." })), ctx);
  assert.equal(response.status, 403);
  assert.match(response.body.error, /read-only/);
  assert.equal(runCount, 0);
});

test("POST /api/decisions refuses every outcome except defer and points to the conversation", async (t) => {
  const ctx = context(t);
  for (const action of ["approve", "park", "decline", "bring_back", "drop", "unknown"]) {
    const response = await handlePageAction(request("/api/decisions", decisionBody(ctx, { action, issue: 4001 })), ctx);
    assert.equal(response.status, 400, action);
    assert.match(response.body.error, /use the conversation/i, action);
  }
});

test("defer records an unacknowledged blocker fix", async (t) => {
  const ctx = context(t);
  loadAcks(ctx.stateDirectory, { milestones: [], items: [] });
  const response = await handlePageAction(request("/api/decisions", decisionBody(ctx, {
    action: "defer", issue: 4004, reason: "Move into the next planning pass.",
  })), ctx);
  assert.equal(response.status, 200);
  assert.equal(response.body.decisions[0].reason, "Move into the next planning pass.");
});

test("defer requests remain stored when notifications are missing, fail, or time out", async (t) => {
  const scenarios = [
    { name: "missing", config: {}, run: async () => ({ status: 0 }), reason: /configured/ },
    { name: "failed", config: { maintainer: { notify: ["notify"] } }, run: async () => ({ status: 1, stderr: "do not expose this" }), reason: /status 1/ },
    { name: "timed out", config: { maintainer: { notify: ["notify"] } }, run: async () => { const error = new Error("secret detail"); error.code = "ETIMEDOUT"; throw error; }, reason: /timed out/ },
  ];
  for (const scenario of scenarios) {
    await t.test(scenario.name, async (subtest) => {
      const stateDirectory = temporaryState(subtest);
      loadAcks(stateDirectory, { milestones: [], items: [] });
      const ctx = context(subtest, { stateDirectory, config: scenario.config, run: scenario.run });
      const response = await handlePageAction(request("/api/decisions", decisionBody(ctx, { action: "defer", issue: 4004, reason: "Needs another planning pass." })), ctx);
      assert.equal(response.status, 200);
      assert.equal(response.body.decisions[0].state, "requested");
      assert.equal(response.body.delivery.delivered, false);
      assert.match(response.body.delivery.reason, scenario.reason);
      assert.doesNotMatch(response.body.delivery.reason, /secret detail|do not expose this/);
    });
  }
});

test("undelivered defer requests can be sent again and withdrawn", async (t) => {
  const notifications = [];
  const stateDirectory = temporaryState(t);
  loadAcks(stateDirectory, { milestones: [], items: [] });
  const ctx = context(t, { stateDirectory });
  const created = await handlePageAction(request("/api/decisions", decisionBody(ctx, { action: "defer", issue: 4004, reason: "Needs another planning pass." })), ctx);
  const decision = created.body.decisions[0];
  ctx.config.maintainer = { notify: ["notify"] };
  ctx.run = async (_command, _args, options) => { notifications.push(options.input); return { status: 0 }; };
  const retry = await handlePageAction(request(`/api/decisions/${decision.id}/retry`, { revision: created.body.revision }), ctx);
  assert.equal(retry.status, 200);
  assert.equal(retry.body.delivery.delivered, true);
  assert.equal(retry.body.decisions[0].result, null);
  assert.equal(notifications.length, 1);
  const withdrawn = await handlePageAction(request(`/api/decisions/${decision.id}/withdraw`, { revision: retry.body.revision }), ctx);
  assert.equal(withdrawn.status, 200);
  assert.equal(withdrawn.body.decisions[0].state, "withdrawn");
  assert.equal(withdrawn.body.revision, retry.body.revision + 1);
});

test("wrong methods return 405 and unknown routes return 404", async (t) => {
  const ctx = context(t);
  assert.equal((await handlePageAction(request("/api/threads", {}, { method: "GET" }), ctx)).status, 405);
  assert.equal((await handlePageAction(request("/api/not-a-route", {}, { method: "POST" }), ctx)).status, 404);
});

test("bad thread bodies return 400 naming the invalid field", async (t) => {
  const ctx = context(t);
  const route = "/api/threads";
  const cases = [
    { body: undefined, field: "body" },
    { body: { text: "hello", revision: 0 }, field: "anchor" },
    { body: { anchor: { kind: "bad", label: "x" }, text: "hello", revision: 0 }, field: "anchor.kind" },
    { body: { anchor: { kind: "item", label: "" }, text: "hello", revision: 0 }, field: "anchor.label" },
    { body: { anchor: { kind: "item", label: "x", issue: -1 }, text: "hello", revision: 0 }, field: "anchor.issue" },
    { body: { anchor: { kind: "item", label: "x" }, text: "", revision: 0 }, field: "text" },
    { body: { anchor: { kind: "item", label: "x" }, text: "x".repeat(10001), revision: 0 }, field: "text" },
    { body: { anchor: { kind: "item", label: "x" }, text: "hello", revision: -1 }, field: "revision" },
  ];
  for (const entry of cases) {
    const response = await handlePageAction(request(route, entry.body), ctx);
    assert.equal(response.status, 400);
    assert.match(response.body.error, new RegExp(entry.field.replaceAll(".", "\\.")));
    assert(!response.body.error.includes("\n"));
  }
});

test("bad close and acknowledgement bodies return 400", async (t) => {
  const ctx = context(t);
  const cases = [
    ["/api/threads/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/close", {}],
    ["/api/threads/close-all", { revision: "1" }],
    ["/api/acks", {}],
    ["/api/acks", { id: 9 }],
    ["/api/acks/all", null],
  ];
  for (const [route, body] of cases) {
    const response = await handlePageAction(request(route, body), ctx);
    assert.equal(response.status, 400);
    assert.equal(typeof response.body.error, "string");
  }
});

test("bad decision bodies return 400 naming action fields", async (t) => {
  const ctx = context(t);
  const cases = [
    [{ revision: 0, issue: 4001 }, "action"],
    [{ revision: 0, action: "defer", issue: 0, reason: "Needs more time" }, "issue"],
    [{ revision: 0, action: "defer", issue: 4004 }, "reason"],
    [{ action: "defer", issue: 4004, reason: "Needs more time" }, "revision"],
  ];
  for (const [body, field] of cases) {
    const response = await handlePageAction(request("/api/decisions", body), ctx);
    assert.equal(response.status, 400);
    assert.match(response.body.error, new RegExp(field));
  }
});

test("stale thread revisions return the current revision and full thread list", async (t) => {
  const ctx = context(t);
  createThread(ctx.stateDirectory, {
    anchor: { kind: "item", issue: 4001, entry: null, label: "Route card" }, text: "Current message.",
  }, 0);
  const response = await handlePageAction(request("/api/threads/close-all", { revision: 0 }), ctx);
  assert.equal(response.status, 409);
  assert.equal(response.body.revision, 1);
  assert.equal(response.body.threads.length, 1);
  assert.equal(response.body.threads[0].state, "sent");
});

test("operator messages remain successful when notification is unconfigured, fails, or times out", async (t) => {
  const scenarios = [
    { name: "not configured", config: {}, run: async () => ({ status: 0 }), reason: /configured/ },
    { name: "failed", config: { maintainer: { notify: ["notify"] } }, run: async () => ({ status: 1, stderr: "notification unavailable" }), reason: /exited with status 1/ },
    { name: "timed out", config: { maintainer: { notify: ["notify"] } }, run: async () => { const error = new Error("deadline"); error.code = "ETIMEDOUT"; throw error; }, reason: /timed out/ },
  ];
  for (const scenario of scenarios) {
    await t.test(scenario.name, async (subtest) => {
      const ctx = context(subtest, scenario);
      const response = await handlePageAction(request("/api/threads", messageBody(ctx.stateDirectory)), ctx);
      assert.equal(response.status, 200);
      assert.equal(response.body.threads.length, 1);
      assert.equal(response.body.delivery.delivered, false);
      assert.match(response.body.delivery.reason, scenario.reason);
    });
  }
});

test("notification input never contains the operator message text", async (t) => {
  const ctx = context(t, { config: { maintainer: { notify: ["notify"] } } });
  const secretMessage = "private-body-marker-please-never-send";
  const body = messageBody(ctx.stateDirectory, { text: secretMessage });
  let notificationInput = "";
  ctx.run = async (_command, _args, options) => { notificationInput = options.input; return { status: 0 }; };
  const response = await handlePageAction(request("/api/threads", body), ctx);
  assert.equal(response.status, 200);
  assert(!notificationInput.includes(secretMessage));
  assert(!response.body.delivery.reason);
});

test("notification errors redact a message body echoed by the command", async (t) => {
  const ctx = context(t, { config: { maintainer: { notify: ["notify"] } } });
  const secretMessage = "private-body-marker-please-never-send";
  ctx.run = async () => { throw new Error(`failed while handling ${secretMessage}`); };
  const response = await handlePageAction(request("/api/threads", messageBody(ctx.stateDirectory, { text: secretMessage })), ctx);
  assert.equal(response.status, 200);
  assert(!response.body.delivery.reason.includes(secretMessage));
  assert(!response.body.threads[0].deliveryReason.includes(secretMessage));
});

test("thread storage errors preserve their status without returning stack traces or paths", async (t) => {
  const ctx = context(t);
  const response = await handlePageAction(request("/api/threads/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/messages", {
    text: "Follow up.", revision: 0,
  }), ctx);
  assert.equal(response.status, 404);
  assert.match(response.body.error, /Thread not found/);
  assert(!response.body.error.includes("\n"));
  assert(!response.body.error.includes(ctx.stateDirectory));
});

test("decision notifications strip control characters from snapshot titles", async (t) => {
  const snap = snapshot();
  snap.items.find((item) => item.number === 4004).title = "Fix a route\nblocker";
  let notified = "";
  const stateDirectory = temporaryState(t);
  loadAcks(stateDirectory, { milestones: [], items: [] });
  const ctx = context(t, {
    stateDirectory,
    snapshot: snap,
    config: { maintainer: { notify: ["notify"] } },
    run: async (_command, _args, options) => { notified = options.input; return { status: 0 }; },
  });
  const response = await handlePageAction(request("/api/decisions", decisionBody(ctx, { action: "defer", issue: 4004, reason: "Needs another planning pass." })), ctx);
  assert.equal(response.status, 200);
  assert(notified.endsWith("\n"));
  assert(!/[\u0000-\u001f\u007f-\u009f]/.test(notified.slice(0, -1)));
  assert.equal(notified, 'Ready Room: new decision on "Fix a route blocker". Run: ready-room decisions --project Trailhead\n');
});
