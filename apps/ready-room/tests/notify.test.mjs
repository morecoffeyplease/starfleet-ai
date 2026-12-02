import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createThread, readThreads } from "../lib/threads.mjs";
import { addOperatorMessage, createOperatorThread, notifyMaintainer } from "../lib/notify.mjs";

function setup(t, text = "The private message body must not leave local state.") {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-notify-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const created = createThread(directory, {
    anchor: { kind: "blocker", issue: 18, entry: 2, label: "Map blocker" },
    text,
  }, 0);
  return { directory, thread: created.thread };
}

const config = { maintainer: { notify: ["notify-helper", "--deliver"] } };

test("notify success runs the configured command and clears delivery status", async (t) => {
  const { directory, thread } = setup(t);
  const calls = [];
  const result = await notifyMaintainer({
    directory,
    threadId: thread.id,
    projectName: "trailhead",
    config,
    run: async (...args) => { calls.push(args); return { status: 0 }; },
  });
  assert.equal(result.delivered, true);
  assert.equal(result.thread.delivery, undefined);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].slice(0, 2), ["notify-helper", ["--deliver"]]);
  assert.equal(calls[0][2].input, 'Ready Room: new comment on "Map blocker". Run: ready-room inbox --project trailhead\n');
  assert.equal(calls[0][2].timeout, 10000);
});

test("notify with no configured command records not_delivered without running", async (t) => {
  const { directory, thread } = setup(t);
  let called = false;
  const result = await notifyMaintainer({
    directory,
    threadId: thread.id,
    projectName: "trailhead",
    config: {},
    run: async () => { called = true; },
  });
  assert.equal(called, false);
  assert.equal(result.thread.delivery, "not_delivered");
  assert.equal(result.thread.deliveryReason, "No maintainer notification command is configured.");
  assert.equal(result.thread.state, "sent");
  assert.equal(result.thread.messages[0].text, "The private message body must not leave local state.");
});

test("notify failure keeps the operator message and records its reason", async (t) => {
  const { directory, thread } = setup(t);
  const result = await notifyMaintainer({
    directory,
    threadId: thread.id,
    projectName: "trailhead",
    config,
    run: async () => { throw new Error("helper unavailable"); },
  });
  assert.equal(result.delivered, false);
  assert.equal(result.thread.delivery, "not_delivered");
  assert.equal(result.thread.deliveryReason, "Notification command failed.");
  assert.doesNotMatch(result.thread.deliveryReason, /helper unavailable/);
  assert.equal(result.thread.state, "sent");
  assert.equal(result.thread.messages.length, 1);
});

test("notify timeout keeps the operator message and records a timeout reason", async (t) => {
  const { directory, thread } = setup(t);
  const timeout = Object.assign(new Error("process timed out"), { code: "ETIMEDOUT" });
  const result = await notifyMaintainer({
    directory,
    threadId: thread.id,
    projectName: "trailhead",
    config,
    run: async () => { throw timeout; },
  });
  assert.equal(result.delivered, false);
  assert.equal(result.thread.delivery, "not_delivered");
  assert.match(result.thread.deliveryReason, /timed out after 10000 ms/);
  assert.equal(readThreads(directory).threads[0].messages[0].text, "The private message body must not leave local state.");
});

test("notify input line never contains the message body", async (t) => {
  const secretBody = "UNIQUE_MESSAGE_BODY_8f06c";
  const { directory, thread } = setup(t, secretBody);
  let input;
  await notifyMaintainer({
    directory,
    threadId: thread.id,
    projectName: "trailhead",
    config,
    run: async (_command, _args, options) => { input = options.input; return { status: 0 }; },
  });
  assert.equal(input.split("\n").length, 2);
  assert.equal(input.endsWith("\n"), true);
  assert.equal(input.includes(secretBody), false);
});

test("operator message is stored before the injected notify command runs", async (t) => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-notify-order-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  let observed;
  const result = await createOperatorThread(directory, {
    anchor: { kind: "item", issue: 19, entry: null, label: "Route item" },
    text: "Please clarify the route.",
  }, {
    revision: 0,
    projectName: "trailhead",
    config,
    run: async () => {
      observed = readThreads(directory).threads[0].messages[0].text;
      return { status: 0 };
    },
  });
  assert.equal(observed, "Please clarify the route.");
  assert.equal(result.delivered, true);
  const followedUp = await addOperatorMessage(directory, result.thread.id, "One more detail.", {
    revision: result.revision,
    projectName: "trailhead",
    config: {},
    run: async () => { throw new Error("must not run without configuration"); },
  });
  assert.equal(followedUp.thread.messages.at(-1).text, "One more detail.");
  assert.equal(followedUp.thread.delivery, "not_delivered");
});

test("a later successful notify clears the stored failure", async (t) => {
  const { directory, thread } = setup(t);
  await notifyMaintainer({ directory, threadId: thread.id, projectName: "trailhead", config: {}, run: async () => {} });
  const result = await notifyMaintainer({
    directory,
    threadId: thread.id,
    projectName: "trailhead",
    config,
    run: async () => ({ status: 0 }),
  });
  assert.equal(result.delivered, true);
  assert.equal(Object.hasOwn(result.thread, "delivery"), false);
  assert.equal(Object.hasOwn(result.thread, "deliveryReason"), false);
});
