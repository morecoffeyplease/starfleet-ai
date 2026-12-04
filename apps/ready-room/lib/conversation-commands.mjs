import fs from "node:fs";
import path from "node:path";
import { projectHome, readJson, stateRoot, validateConfig } from "./store.mjs";
import {
  addMessage,
  listThreadsByState,
  markThreadsSeen,
  readThreads,
  THREAD_STATES,
} from "./threads.mjs";

function collectInbox(directory, projectName) {
  const current = readThreads(directory);
  const sent = current.threads.filter((thread) => thread.state === "sent");
  const messages = [];
  const printedMessageIds = new Map();
  for (const thread of sent) {
    let start = 0;
    for (let index = thread.messages.length - 1; index >= 0; index--) {
      if (thread.messages[index].author === "maintainer") {
        start = index + 1;
        break;
      }
    }
    for (const message of thread.messages.slice(start)) {
      if (message.author === "operator") {
        messages.push({
          threadId: thread.id,
          anchorLabel: thread.anchor.label,
          ...(thread.origin?.kind === "plan-preview" ? { origin: thread.origin } : {}),
          messageId: message.id,
          text: message.text,
        });
        const ids = printedMessageIds.get(thread.id) || new Set();
        ids.add(message.id);
        printedMessageIds.set(thread.id, ids);
      }
    }
  }
  return {
    data: { project: projectName, messages },
    threadIds: sent.filter((thread) => printedMessageIds.get(thread.id)?.has(thread.messages.at(-1)?.id)).map((thread) => thread.id),
    printedMessageIds,
    revision: current.revision,
  };
}

function markPrintedThreadsSeen(directory, collected, now) {
  if (!collected.threadIds.length) return;
  try {
    markThreadsSeen(directory, collected.threadIds, collected.revision, now);
  } catch (error) {
    if (error.status !== 409) throw error;
    const latest = readThreads(directory);
    const stillPrinted = latest.threads.filter((thread) =>
      thread.state === "sent" && collected.printedMessageIds.get(thread.id)?.has(thread.messages.at(-1)?.id),
    ).map((thread) => thread.id);
    if (stillPrinted.length) markThreadsSeen(directory, stillPrinted, latest.revision, now);
  }
}

export function inbox(directory, projectName, now) {
  const collected = collectInbox(directory, projectName);
  markPrintedThreadsSeen(directory, collected, now);
  return collected.data;
}

export function listProjectThreads(directory, projectName, state) {
  if (state !== undefined && !THREAD_STATES.includes(state))
    throw new Error("Unknown thread state: " + state + ".");
  return {
    project: projectName,
    threads: listThreadsByState(directory, state),
  };
}

export function replyToThread(directory, threadId, text, now) {
  const current = readThreads(directory);
  const result = addMessage(directory, threadId, { author: "maintainer", text }, current.revision, now);
  return {
    threadId: result.thread.id,
    state: result.thread.state,
    revision: result.revision,
  };
}

export function findThreadDirectory(root, threadId) {
  if (!fs.existsSync(root)) throw new Error("Thread not found.");
  const matches = [];
  for (const entry of fs.readdirSync(root, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const directory = path.join(root, entry.name);
    if (!fs.existsSync(path.join(directory, "threads.json"))) continue;
    if (readThreads(directory).threads.some((thread) => thread.id === threadId))
      matches.push(directory);
  }
  if (!matches.length) throw new Error("Thread not found.");
  if (matches.length > 1) throw new Error("Thread ID is present in more than one project.");
  return matches[0];
}

function projectState(flags) {
  if (!flags.project) throw new Error("Use --project NAME.");
  const directory = projectHome(stateRoot(flags), flags.project);
  const config = readJson(path.join(directory, "config.json"));
  if (!config)
    throw new Error("No local config for project " + flags.project + ". Run ready-room init --project " + flags.project + " --repo OWNER/REPOSITORY.");
  const validation = validateConfig(config);
  if (!validation.valid) throw new Error(validation.message);
  return { directory, config };
}

function inboxText(value) {
  if (!value.messages.length) return "Ready Room inbox: no new messages.";
  const lines = [
    "Ready Room inbox: " + value.messages.length + " new message" + (value.messages.length === 1 ? "." : "s."),
  ];
  for (const message of value.messages) {
    const origin = message.origin?.kind === "plan-preview" ? " [Plan preview: " + message.origin.fileName + "]" : "";
    lines.push("[" + message.threadId + "] " + message.anchorLabel + origin, message.text);
  }
  return lines.join("\n");
}

function threadsText(value) {
  if (!value.threads.length) return "Ready Room threads: no conversations.";
  const lines = [
    "Ready Room threads: " + value.threads.length + " conversation" + (value.threads.length === 1 ? "." : "s."),
  ];
  for (const thread of value.threads) {
    const latest = thread.messages.at(-1);
    lines.push("[" + thread.id + "] " + thread.state + " - " + thread.anchor.label);
    if (latest) lines.push("  " + latest.author + ": " + latest.text);
  }
  return lines.join("\n");
}

export function executeConversationCommand(command, { flags, positionals, readStdin, now }) {
  if (command === "inbox") {
    if (positionals.length !== 1) throw new Error("Use inbox --project NAME [--json].");
    const { directory, config } = projectState(flags);
    const collected = collectInbox(directory, config.name);
    return {
      data: collected.data,
      human: inboxText(collected.data),
      afterOutput: () => markPrintedThreadsSeen(directory, collected, now),
    };
  }
  if (command === "threads") {
    if (positionals.length !== 1) throw new Error("Use threads --project NAME [--status STATE] [--json].");
    const { directory, config } = projectState(flags);
    const threadState = flags.status;
    const data = listProjectThreads(directory, config.name, threadState);
    return { data, human: threadsText(data) };
  }
  if (command === "reply") {
    if (positionals.length !== 3 || positionals[2] !== "-")
      throw new Error("Use reply THREAD - [--json], with the message on standard input.");
    const directory = findThreadDirectory(stateRoot(flags), positionals[1]);
    const data = replyToThread(directory, positionals[1], readStdin(), now);
    return { data, human: "Reply recorded on thread " + data.threadId + "." };
  }
  throw new Error("Unknown conversation command: " + command + ".");
}
