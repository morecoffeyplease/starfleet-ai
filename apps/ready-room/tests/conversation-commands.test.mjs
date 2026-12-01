import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { executeConversationCommand, inbox, listProjectThreads, replyToThread } from "../lib/conversation-commands.mjs";
import { addMessage, createThread, readThreads } from "../lib/threads.mjs";
import { configFixture } from "./helpers.mjs";

function temporaryState(t) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-commands-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function create(directory) {
  return createThread(directory, {
    anchor: { kind: "entry", issue: 18, entry: 2, label: "Route entry" },
    text: "Please explain the route.",
  }, readThreads(directory).revision).thread;
}

test("inbox prints every new operator message and marks its sent thread seen", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory);
  const result = inbox(directory, "Trailhead");
  assert.deepEqual(result, {
    project: "Trailhead",
    messages: [{
      threadId: thread.id,
      anchorLabel: "Route entry",
      messageId: thread.messages[0].id,
      text: "Please explain the route.",
    }],
  });
  assert.equal(readThreads(directory).threads[0].state, "seen");
});

test("inbox includes only operator messages sent after the latest maintainer reply", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory);
  addMessage(directory, thread.id, { author: "maintainer", text: "The route is ready." }, readThreads(directory).revision);
  addMessage(directory, thread.id, { author: "operator", text: "Where is the map?" }, readThreads(directory).revision);
  addMessage(directory, thread.id, { author: "operator", text: "Please include the legend." }, readThreads(directory).revision);
  const result = inbox(directory, "Trailhead");
  assert.deepEqual(result.messages.map((message) => message.text), ["Where is the map?", "Please include the legend."]);
});

test("inbox retries a concurrent write and leaves a newer unprinted message sent", (t) => {
  const root = temporaryState(t);
  const directory = path.join(root, "trailhead");
  fs.mkdirSync(directory);
  fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  const thread = create(directory);
  const output = executeConversationCommand("inbox", {
    flags: { project: "trailhead", state: root },
    positionals: ["inbox"],
    readStdin: () => "",
  });
  assert.deepEqual(output.data.messages.map((message) => message.messageId), [thread.messages[0].id]);
  addMessage(directory, thread.id, { author: "operator", text: "One more detail." }, readThreads(directory).revision);
  assert.doesNotThrow(output.afterOutput);
  const saved = readThreads(directory).threads[0];
  assert.equal(saved.state, "sent");
  assert.notEqual(saved.messages.at(-1).id, output.data.messages[0].messageId);
});

test("reply records the maintainer message and answers its thread", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory);
  const result = replyToThread(directory, thread.id, "The route waits for the upstream gate.");
  assert.deepEqual(result, { threadId: thread.id, state: "answered", revision: 2 });
  const saved = readThreads(directory).threads[0];
  assert.equal(saved.messages.at(-1).author, "maintainer");
  assert.equal(saved.messages.at(-1).text, "The route waits for the upstream gate.");
});

test("threads lists all project conversations or filters by state", (t) => {
  const directory = temporaryState(t);
  const first = create(directory);
  const second = createThread(directory, {
    anchor: { kind: "next", issue: 19, entry: null, label: "Next step" },
    text: "What comes next?",
  }, readThreads(directory).revision).thread;
  const answered = replyToThread(directory, first.id, "The upstream gate.");
  assert.equal(answered.state, "answered");
  assert.equal(listProjectThreads(directory, "Trailhead").threads.length, 2);
  assert.deepEqual(listProjectThreads(directory, "Trailhead", "answered").threads.map((thread) => thread.id), [first.id]);
  assert.deepEqual(listProjectThreads(directory, "Trailhead", "sent").threads.map((thread) => thread.id), [second.id]);
});
