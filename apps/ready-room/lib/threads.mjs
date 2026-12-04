import crypto from "node:crypto";
import path from "node:path";
import { atomicWrite, outsideGit, readJson } from "./store.mjs";
import { clockTimestamp, systemClock } from "./clock.mjs";

export const THREAD_STATES = Object.freeze(["sent", "seen", "answered", "closed"]);
export const ANCHOR_KINDS = Object.freeze([
  "milestone",
  "item",
  "entry",
  "blocker",
  "next",
  "lane",
  "briefing",
  "strategy",
  "watch",
  "queue",
  "proposal",
  "ask",
]);

const emptyStore = () => ({ revision: 0, threads: [] });
const dataFile = (directory) => path.join(directory, "threads.json");
const fail = (message, status = 400) => {
  throw Object.assign(new Error(message), { status });
};

function readStore(directory) {
  const value = readJson(dataFile(directory)) || emptyStore();
  if (
    !value ||
    !Number.isInteger(value.revision) ||
    value.revision < 0 ||
    !Array.isArray(value.threads)
  ) fail("threads.json has an invalid structure.");
  return value;
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function validateAnchor(anchor) {
  if (!anchor || typeof anchor !== "object" || Array.isArray(anchor))
    fail("An anchor is required.");
  if (!ANCHOR_KINDS.includes(anchor.kind))
    fail("Anchor kind must be one of: " + ANCHOR_KINDS.join(", ") + ".");
  if (anchor.issue !== undefined && anchor.issue !== null && (!Number.isInteger(anchor.issue) || anchor.issue < 0))
    fail("Anchor issue must be a non-negative integer or null.");
  if (anchor.entry !== undefined && anchor.entry !== null && (!Number.isInteger(anchor.entry) || anchor.entry < 0))
    fail("Anchor entry must be a non-negative integer or null.");
  if (typeof anchor.label !== "string" || anchor.label.length < 1 || anchor.label.length > 200)
    fail("Anchor label must contain 1 to 200 characters.");
  return {
    kind: anchor.kind,
    issue: anchor.issue ?? null,
    entry: anchor.entry ?? null,
    label: anchor.label,
  };
}

function validateOrigin(origin) {
  if (origin === undefined || origin === null) return undefined;
  if (!origin || typeof origin !== "object" || Array.isArray(origin) || origin.kind !== "plan-preview" ||
      typeof origin.fileName !== "string" || !origin.fileName.trim() || origin.fileName.length > 200)
    fail("Thread origin must identify a plan preview and file name.");
  return { kind: "plan-preview", fileName: origin.fileName.trim() };
}

function validateMessage(text) {
  if (typeof text !== "string" || text.length < 1 || text.length > 10000)
    fail("Message must contain 1 to 10,000 characters.");
  return text;
}

function findThread(store, threadId) {
  if (typeof threadId !== "string" || !/^[a-f0-9]{32}$/i.test(threadId))
    fail("Invalid thread ID.");
  const thread = store.threads.find((candidate) => candidate.id === threadId);
  if (!thread) fail("Thread not found.", 404);
  return thread;
}

function saveChange(directory, expectedRevision, change) {
  if (!Number.isInteger(expectedRevision) || expectedRevision < 0)
    fail("A thread revision is required.", 409);
  outsideGit(directory);
  const current = readStore(directory);
  if (current.revision !== expectedRevision)
    fail("Another session changed these conversations. Reload before editing.", 409);
  const next = clone(current);
  const result = change(next);
  if (result.changed === false)
    return { ...current, thread: result.thread || null, changed: false };
  next.revision = current.revision + 1;
  atomicWrite(dataFile(directory), JSON.stringify(next, null, 2) + "\n");
  return { ...next, thread: result.thread || null, changed: true };
}

function newId() {
  return crypto.randomBytes(16).toString("hex");
}

function timestamp(now) { return clockTimestamp(now); }

export function readThreads(directory) {
  return clone(readStore(directory));
}

export function createThread(directory, { anchor, text, origin }, expectedRevision, now = systemClock) {
  const cleanAnchor = validateAnchor(anchor);
  const cleanOrigin = validateOrigin(origin);
  const message = validateMessage(text);
  const at = timestamp(now);
  const thread = {
    id: newId(),
    anchor: cleanAnchor,
    ...(cleanOrigin ? { origin: cleanOrigin } : {}),
    messages: [{ id: newId(), author: "operator", text: message, createdAt: at }],
    state: "sent",
    createdAt: at,
    updatedAt: at,
  };
  const result = saveChange(directory, expectedRevision, (store) => {
    store.threads.push(thread);
    return { thread };
  });
  return { revision: result.revision, thread: clone(thread) };
}

export function addMessage(directory, threadId, { author, text }, expectedRevision, now = systemClock) {
  if (!["operator", "maintainer"].includes(author))
    fail("Message author must be operator or maintainer.");
  const message = validateMessage(text);
  const result = saveChange(directory, expectedRevision, (store) => {
    const thread = findThread(store, threadId);
    if (thread.state === "closed" && author !== "operator")
      fail("A closed thread can only be reopened by an operator message.", 409);
    const at = timestamp(now);
    const added = { id: newId(), author, text: message, createdAt: at };
    thread.messages.push(added);
    thread.state = author === "operator" ? "sent" : "answered";
    thread.updatedAt = at;
    if (author === "operator") {
      delete thread.delivery;
      delete thread.deliveryReason;
    }
    return { thread };
  });
  return { revision: result.revision, thread: clone(result.thread) };
}

export function markThreadSeen(directory, threadId, expectedRevision, now = systemClock) {
  return markThreadsSeen(directory, [threadId], expectedRevision, now);
}

export function markThreadsSeen(directory, threadIds, expectedRevision, now = systemClock) {
  if (!Array.isArray(threadIds)) fail("Thread IDs must be an array.");
  const uniqueIds = [...new Set(threadIds)];
  const result = saveChange(directory, expectedRevision, (store) => {
    const threads = uniqueIds.map((threadId) => findThread(store, threadId));
    const unseen = threads.filter((thread) => thread.state === "sent");
    if (!unseen.length) return { changed: false, thread: threads[0] || null };
    for (const thread of unseen) {
      thread.state = "seen";
      thread.updatedAt = timestamp(now);
    }
    return { thread: unseen[0] };
  });
  return { revision: result.revision, threads: clone(result.threads), changed: result.changed };
}

export function closeThread(directory, threadId, expectedRevision, now = systemClock) {
  const result = saveChange(directory, expectedRevision, (store) => {
    const thread = findThread(store, threadId);
    if (thread.state === "closed") return { changed: false, thread };
    thread.state = "closed";
    thread.updatedAt = timestamp(now);
    return { thread };
  });
  return { revision: result.revision, thread: clone(result.thread) };
}

export function closeAllThreads(directory, expectedRevision, now = systemClock) {
  const result = saveChange(directory, expectedRevision, (store) => {
    const open = store.threads.filter((thread) => thread.state !== "closed");
    if (!open.length) return { changed: false };
    for (const thread of open) {
      thread.state = "closed";
      thread.updatedAt = timestamp(now);
    }
    return { changed: true };
  });
  return { revision: result.revision, threads: clone(result.threads), changed: result.changed };
}

export function listThreadsByState(directory, state) {
  if (state !== undefined && !THREAD_STATES.includes(state))
    fail("Unknown thread state: " + state + ".");
  const store = readStore(directory);
  return store.threads.filter((thread) => state === undefined || thread.state === state);
}

export function listThreadsByAnchor(directory, anchor) {
  const wanted = validateAnchor(anchor);
  const store = readStore(directory);
  return store.threads.filter((thread) =>
    thread.anchor.kind === wanted.kind &&
    thread.anchor.issue === wanted.issue &&
    thread.anchor.entry === wanted.entry &&
    thread.anchor.label === wanted.label
  );
}

export function updateThreadDelivery(directory, threadId, delivery, reason, expectedRevision) {
  if (delivery !== null && delivery !== "not_delivered")
    fail("Delivery must be not_delivered or null.");
  const result = saveChange(directory, expectedRevision, (store) => {
    const thread = findThread(store, threadId);
    if (delivery === null) {
      if (!Object.hasOwn(thread, "delivery") && !Object.hasOwn(thread, "deliveryReason"))
        return { changed: false, thread };
      delete thread.delivery;
      delete thread.deliveryReason;
    } else {
      thread.delivery = "not_delivered";
      thread.deliveryReason = String(reason || "Notification was not delivered.").slice(0, 1000);
    }
    return { thread };
  });
  return { revision: result.revision, thread: clone(result.thread) };
}
