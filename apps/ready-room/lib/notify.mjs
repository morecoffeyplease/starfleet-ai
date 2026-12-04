import {
  addMessage,
  createThread,
  readThreads,
  updateThreadDelivery,
} from "./threads.mjs";
import { readDecisionRequests, updateDecisionDelivery } from "./decision-requests.mjs";

const NOTIFY_TIMEOUT_MS = 10000;

function oneLine(value) {
  return String(value).replace(/[\r\n]+/g, " ");
}

function commandFailure(error) {
  if (error?.code === "ETIMEDOUT" || error?.name === "TimeoutError")
    return "Notification command timed out after " + NOTIFY_TIMEOUT_MS + " ms.";
  if (Number.isInteger(error?.status)) return `Notification command exited with status ${error.status}.`;
  return "Notification command failed.";
}

function safeLabel(value) {
  return String(value || "Roadmap item").replace(/[\u0000-\u001f\u007f-\u009f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 300) || "Roadmap item";
}

async function saveDelivery(directory, threadId, delivery, reason) {
  for (let attempt = 0; attempt < 5; attempt++) {
    const current = readThreads(directory);
    try {
      return updateThreadDelivery(directory, threadId, delivery, reason, current.revision);
    } catch (error) {
      if (error.status !== 409 || !String(error.message).startsWith("Another session changed")) throw error;
    }
  }
  throw Object.assign(new Error("Could not record notification delivery after concurrent updates."), { status: 409 });
}

export async function notifyMaintainer({ directory, threadId, projectName, config, run }) {
  const command = config?.maintainer?.notify;
  let delivery = "not_delivered";
  let reason;
  if (!Array.isArray(command) || command.length < 1 || typeof command[0] !== "string" || !command[0]) {
    reason = "No maintainer notification command is configured.";
  } else if (typeof run !== "function") {
    reason = "No notification command runner is available.";
  } else {
    const thread = readThreads(directory).threads.find((item) => item.id === threadId);
    if (!thread) throw new Error("Thread not found.");
    const origin = thread.origin?.kind === "plan-preview" && thread.origin.fileName
      ? " on plan preview \"" + oneLine(thread.origin.fileName) + "\""
      : "";
    const line = "Ready Room: new comment on \"" + oneLine(thread.anchor.label) + "\"" + origin + ". Run: ready-room inbox --project " + oneLine(projectName) + "\n";
    try {
      const result = await run(command[0], command.slice(1), {
        input: line,
        encoding: "utf8",
        timeout: NOTIFY_TIMEOUT_MS,
        maxBuffer: 1024 * 1024,
      });
      if (result?.error) throw result.error;
      if (result?.status !== undefined && result.status !== 0)
        throw Object.assign(new Error("notification command failed"), { status: result.status });
      delivery = null;
      reason = null;
    } catch (error) {
      reason = commandFailure(error);
    }
  }
  const updated = await saveDelivery(directory, threadId, delivery, reason);
  return {
    delivered: delivery === null,
    reason,
    revision: updated.revision,
    thread: updated.thread,
  };
}

export async function createOperatorThread(directory, input, { revision, projectName, config, run, now }) {
  const created = createThread(directory, input, revision, now);
  return notifyMaintainer({
    directory,
    threadId: created.thread.id,
    projectName,
    config,
    run,
  });
}

export async function addOperatorMessage(directory, threadId, text, { revision, projectName, config, run, now }) {
  addMessage(directory, threadId, { author: "operator", text }, revision, now);
  return notifyMaintainer({ directory, threadId, projectName, config, run });
}

async function saveDecisionDelivery(directory, decisionId, delivery, reason) {
  for (let attempt = 0; attempt < 5; attempt++) {
    const current = readDecisionRequests(directory);
    const decision = current.decisions.find((item) => item.id === decisionId);
    if (!decision || decision.state !== "requested") return { revision: current.revision, decision: decision || null };
    try {
      return updateDecisionDelivery(directory, decisionId, delivery, reason, current.revision);
    } catch (error) {
      if (error.status !== 409 || !String(error.message).startsWith("Another session changed")) throw error;
    }
  }
  throw Object.assign(new Error("Could not record notification delivery after concurrent updates."), { status: 409 });
}

export async function notifyDecisionRequest({ directory, decisionId, projectName, issueTitle, config, run, now }) {
  const command = config?.maintainer?.notify;
  let delivery = "not_delivered";
  let reason;
  if (!Array.isArray(command) || command.length < 1 || typeof command[0] !== "string" || !command[0]) {
    reason = "No maintainer notification command is configured.";
  } else if (typeof run !== "function") {
    reason = "No notification command runner is available.";
  } else {
    const line = `Ready Room: new decision on "${safeLabel(issueTitle)}". Run: ready-room decisions --project ${safeLabel(projectName)}\n`;
    try {
      const result = await run(command[0], command.slice(1), {
        input: line,
        encoding: "utf8",
        timeout: NOTIFY_TIMEOUT_MS,
        maxBuffer: 1024 * 1024,
      });
      if (result?.error) throw result.error;
      if (result?.status !== undefined && result.status !== 0)
        throw Object.assign(new Error("notification command failed"), { status: result.status });
      delivery = null;
      reason = null;
    } catch (error) {
      reason = commandFailure(error);
    }
  }
  const updated = await saveDecisionDelivery(directory, decisionId, delivery, reason, now);
  return {
    delivered: delivery === null,
    reason,
    revision: updated.revision,
    decision: updated.decision,
  };
}
