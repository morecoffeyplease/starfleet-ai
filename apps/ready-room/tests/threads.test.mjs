import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import {
  addMessage,
  closeAllThreads,
  closeThread,
  createThread,
  listThreadsByAnchor,
  listThreadsByState,
  markThreadSeen,
  readThreads,
} from "../lib/threads.mjs";

function temporaryState(t) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-threads-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function create(directory, label = "Map blocker") {
  return createThread(directory, {
    anchor: { kind: "blocker", issue: 18, entry: 2, label },
    text: "Please explain the blocker.",
  }, readThreads(directory).revision);
}

test("operator first message creates a sent thread with a complete anchor", (t) => {
  const directory = temporaryState(t);
  const result = create(directory);
  assert.equal(result.thread.state, "sent");
  assert.deepEqual(result.thread.anchor, { kind: "blocker", issue: 18, entry: 2, label: "Map blocker" });
  assert.equal(result.thread.messages[0].author, "operator");
  assert.equal(readThreads(directory).revision, 1);
});

test("marking a sent thread seen records the maintainer inbox transition", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory).thread;
  const result = markThreadSeen(directory, thread.id, readThreads(directory).revision);
  assert.equal(result.threads[0].state, "seen");
  assert.equal(result.revision, 2);
});

test("a maintainer message changes a seen thread to answered", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory).thread;
  markThreadSeen(directory, thread.id, readThreads(directory).revision);
  const result = addMessage(directory, thread.id, { author: "maintainer", text: "The route waits for the map." }, readThreads(directory).revision);
  assert.equal(result.thread.state, "answered");
  assert.equal(result.thread.messages.at(-1).text, "The route waits for the map.");
});

test("an operator message after inbox reading returns seen to sent", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory).thread;
  markThreadSeen(directory, thread.id, readThreads(directory).revision);
  const result = addMessage(directory, thread.id, { author: "operator", text: "One more question." }, readThreads(directory).revision);
  assert.equal(result.thread.state, "sent");
});

test("an operator follow-up changes an answered thread back to sent", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory).thread;
  addMessage(directory, thread.id, { author: "maintainer", text: "The route waits for the map." }, readThreads(directory).revision);
  const result = addMessage(directory, thread.id, { author: "operator", text: "Can you name the next step?" }, readThreads(directory).revision);
  assert.equal(result.thread.state, "sent");
  assert.equal(result.thread.messages.at(-1).author, "operator");
});

test("an operator message reopens a closed thread as sent", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory).thread;
  closeThread(directory, thread.id, readThreads(directory).revision);
  const result = addMessage(directory, thread.id, { author: "operator", text: "One more question." }, readThreads(directory).revision);
  assert.equal(result.thread.state, "sent");
});

test("a stale thread revision is refused without replacing current data", (t) => {
  const directory = temporaryState(t);
  create(directory);
  assert.throws(
    () => createThread(directory, {
      anchor: { kind: "item", issue: 19, entry: null, label: "Route item" },
      text: "Stale message.",
    }, 0),
    (error) => error.status === 409 && /Reload before editing/.test(error.message),
  );
  assert.equal(readThreads(directory).threads.length, 1);
});

test("close one closes only the selected open conversation", (t) => {
  const directory = temporaryState(t);
  const first = create(directory).thread;
  const second = create(directory, "Another blocker").thread;
  const result = closeThread(directory, first.id, readThreads(directory).revision);
  assert.equal(result.thread.state, "closed");
  assert.equal(readThreads(directory).threads.find((thread) => thread.id === second.id).state, "sent");
});

test("close all closes sent, seen, and answered conversations", (t) => {
  const directory = temporaryState(t);
  const sent = create(directory).thread;
  const seen = create(directory, "Seen blocker").thread;
  markThreadSeen(directory, seen.id, readThreads(directory).revision);
  const answered = create(directory, "Answered blocker").thread;
  addMessage(directory, answered.id, { author: "maintainer", text: "Working on it." }, readThreads(directory).revision);
  const result = closeAllThreads(directory, readThreads(directory).revision);
  assert.equal(result.changed, true);
  assert.deepEqual(result.threads.map((thread) => thread.state), ["closed", "closed", "closed"]);
  assert([sent, seen, answered].every((thread) => result.threads.some((item) => item.id === thread.id)));
});

test("thread lists filter by state and complete anchor", (t) => {
  const directory = temporaryState(t);
  const first = create(directory).thread;
  create(directory, "Different blocker");
  assert.deepEqual(listThreadsByState(directory, "sent").map((thread) => thread.id), [first.id, readThreads(directory).threads[1].id]);
  assert.deepEqual(listThreadsByAnchor(directory, first.anchor).map((thread) => thread.id), [first.id]);
});

test("message text is stored verbatim and a closed thread rejects maintainer replies", (t) => {
  const directory = temporaryState(t);
  const thread = create(directory).thread;
  const message = "  ; ./not-a-command\n# literal text  ";
  const result = addMessage(directory, thread.id, { author: "operator", text: message }, readThreads(directory).revision);
  assert.equal(result.thread.messages.at(-1).text, message);
  closeThread(directory, thread.id, readThreads(directory).revision);
  assert.throws(
    () => addMessage(directory, thread.id, { author: "maintainer", text: "No reopen." }, readThreads(directory).revision),
    /only be reopened by an operator/,
  );
});

test("thread labels and messages enforce their length limits", (t) => {
  const directory = temporaryState(t);
  assert.throws(
    () => createThread(directory, {
      anchor: { kind: "item", issue: 19, entry: null, label: "x".repeat(201) },
      text: "Valid message.",
    }, 0),
    /label must contain 1 to 200 characters/,
  );
  assert.throws(
    () => createThread(directory, {
      anchor: { kind: "item", issue: 19, entry: null, label: "Valid label" },
      text: "x".repeat(10001),
    }, 0),
    /Message must contain 1 to 10,000 characters/,
  );
  assert.equal(fs.existsSync(path.join(directory, "threads.json")), false);
});

test("thread writes refuse storage inside a Git repository", (t) => {
  const root = temporaryState(t);
  const repository = path.join(root, "repository");
  fs.mkdirSync(repository);
  execFileSync("git", ["init", "-q", repository]);
  const state = path.join(repository, "state");
  assert.throws(
    () => createThread(state, {
      anchor: { kind: "item", issue: 20, entry: null, label: "Route item" },
      text: "Do not write inside Git.",
    }, 0),
    /Ready Room state must be outside a Git repository/,
  );
  assert.equal(fs.existsSync(path.join(state, "threads.json")), false);
});
