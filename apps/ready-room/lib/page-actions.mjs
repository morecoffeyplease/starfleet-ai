import {
  acknowledgeAll,
  acknowledgeOne,
  getUnacknowledgedAdditions,
} from "./acks.mjs";
import {
  approveIssue,
  bringBackIssue,
  deferAddition,
  markNotForRoadmap,
  parkIssue,
} from "./decisions.mjs";
import { addOperatorMessage, createOperatorThread, notifyMaintainer } from "./notify.mjs";
import { executeWrites } from "./write.mjs";
import { addMessage, closeAllThreads, closeThread, readThreads } from "./threads.mjs";

const ANCHOR_KINDS = new Set([
  "milestone", "item", "entry", "blocker", "next", "lane", "briefing", "watch", "queue", "proposal", "ask",
]);
const DECISION_ACTIONS = new Set(["approve", "park", "decline", "bring_back", "defer"]);
const THREAD_TEXT_LIMIT = 10000;
const ANCHOR_LABEL_LIMIT = 200;

function fail(message, status = 400) {
  throw Object.assign(new Error(message), { status });
}

function isRecord(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function requestBody(body) {
  if (!isRecord(body)) fail("body must be an object.");
  return body;
}

function requireField(body, field) {
  if (!Object.hasOwn(body, field)) fail(`${field} is required.`);
  return body[field];
}

function validateRevision(value) {
  if (!Number.isInteger(value) || value < 0) fail("revision must be a non-negative integer.");
  return value;
}

function validatePositiveInteger(value, field) {
  if (!Number.isSafeInteger(value) || value < 1) fail(`${field} must be a positive integer.`);
  return value;
}

function validateText(value, field, { min = 1, max = THREAD_TEXT_LIMIT } = {}) {
  if (typeof value !== "string" || value.length < min || value.length > max)
    fail(`${field} must contain ${min} to ${max} characters.`);
  return value;
}

function validateAnchor(value) {
  if (!isRecord(value)) fail("anchor must be an object.");
  if (typeof value.kind !== "string" || !ANCHOR_KINDS.has(value.kind))
    fail("anchor.kind must be a supported anchor kind.");
  if (value.issue !== undefined && value.issue !== null && (!Number.isInteger(value.issue) || value.issue < 0))
    fail("anchor.issue must be a non-negative integer or null.");
  if (value.entry !== undefined && value.entry !== null && (!Number.isInteger(value.entry) || value.entry < 0))
    fail("anchor.entry must be a non-negative integer or null.");
  if (typeof value.label !== "string" || value.label.length < 1 || value.label.length > ANCHOR_LABEL_LIMIT)
    fail("anchor.label must contain 1 to 200 characters.");
  return value;
}

function knownRoute(route) {
  return route === "/api/threads" ||
    route === "/api/threads/close-all" ||
    route === "/api/acks" ||
    route === "/api/acks/all" ||
    route === "/api/decisions" ||
    /^\/api\/threads\/[^/]+\/(?:messages|close|retry)$/.test(route);
}

function routeMatch(route) {
  if (route === "/api/threads") return { kind: "thread-create" };
  if (route === "/api/threads/close-all") return { kind: "thread-close-all" };
  if (route === "/api/acks") return { kind: "ack-one" };
  if (route === "/api/acks/all") return { kind: "ack-all" };
  if (route === "/api/decisions") return { kind: "decision" };
  const match = route.match(/^\/api\/threads\/([^/]+)\/(messages|close|retry)$/);
  if (match) return { kind: match[2] === "messages" ? "thread-message" : match[2] === "retry" ? "thread-retry" : "thread-close", id: match[1] };
  return null;
}

function sanitizeLine(value, protectedText = "") {
  let line = String(value ?? "Request failed.").split(/\r?\n/, 1)[0]
    .replace(/[\u0000-\u001f\u007f-\u009f]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  line = line
    .replace(/(?:file:\/\/)?\/(?:[A-Za-z0-9._-]+\/){2,}[^\s:]*/g, "[path]")
    .replace(/\b[A-Za-z]:\\[^\s]+/g, "[path]");
  if (protectedText) line = line.split(protectedText).join("[redacted]");
  if (!line) line = "Request failed.";
  if (!/[.!?]$/.test(line)) line += ".";
  return line.slice(0, 1000);
}

function errorResult(error, protectedText = "") {
  const status = Number.isInteger(error?.status) && error.status >= 400 && error.status <= 599 ? error.status : 400;
  return { status, body: { error: sanitizeLine(error?.message, protectedText) } };
}

function safeDelivery(delivery, protectedText) {
  return {
    delivered: delivery.delivered === true,
    reason: delivery.reason ? sanitizeLine(delivery.reason, protectedText) : null,
  };
}

function notificationRunner(run) {
  if (typeof run !== "function") return run;
  return async (...args) => {
    try {
      const result = await run(...args);
      if (!result?.error) return result;
      const timeout = result.error?.code === "ETIMEDOUT" || result.error?.name === "TimeoutError";
      const error = new Error(timeout ? "Notification command timed out." : "Notification command failed.");
      if (timeout) error.code = "ETIMEDOUT";
      return { ...result, error };
    } catch (cause) {
      const timeout = cause?.code === "ETIMEDOUT" || cause?.name === "TimeoutError";
      const error = new Error(timeout ? "Notification command timed out." : "Notification command failed.");
      if (timeout) error.code = "ETIMEDOUT";
      throw error;
    }
  };
}

function currentThreads(context) {
  const current = readThreads(context.stateDirectory);
  return { threads: current.threads, revision: current.revision };
}

function staleThreadResponse(context, expectedRevision, error, protectedText) {
  if (error?.status !== 409 || !Number.isInteger(expectedRevision)) return null;
  try {
    const current = currentThreads(context);
    if (current.revision !== expectedRevision) return { status: 409, body: current };
  } catch {
    return null;
  }
  return errorResult(error, protectedText);
}

function cleanTitle(value, fallback) {
  const title = String(value || fallback).replace(/[\u0000-\u001f\u007f-\u009f]/g, " ").replace(/\s+/g, " ").trim();
  return title || fallback;
}

function snapshotIssue(snapshot, number) {
  return snapshot?.items?.find((item) => Number(item.number) === number) || null;
}

function snapshotMilestone(snapshot, number) {
  return snapshot?.milestones?.find((item) => Number(item.number) === number) || null;
}

function issueLabel(snapshot, number) {
  const item = snapshotIssue(snapshot, number) || snapshotMilestone(snapshot, number);
  return `#${number} ${cleanTitle(item?.title, `Issue ${number}`)}`;
}

function numberFromCandidate(candidate) {
  const number = typeof candidate === "number" ? candidate : Number(candidate?.number);
  return Number.isSafeInteger(number) ? number : null;
}

function actionIssue(snapshot, action, number) {
  const inProposed = (snapshot?.proposed || []).some((entry) => numberFromCandidate(entry) === number);
  const inParked = (snapshot?.parked || []).some((entry) => numberFromCandidate(entry) === number);
  if (action === "bring_back" && !inParked) return null;
  if (action === "decline" && !inProposed && !inParked) return null;
  if (["approve", "park"].includes(action) && !inProposed) return null;
  return snapshotIssue(snapshot, number);
}

function unacknowledgedIssue(context, number) {
  const additions = getUnacknowledgedAdditions(context.stateDirectory, context.snapshot);
  return [...additions.blockerFix, ...additions.other].some((addition) =>
    addition.id === `item:${number}` || addition.id.startsWith(`entry:${number}:`),
  );
}

function decisionPlan(action, { issue, milestone, until, reason, config, now }) {
  const common = { repo: config?.repo, config, issue };
  if (action === "approve") {
    const date = typeof now === "function" ? now() : new Date();
    return approveIssue({ ...common, milestone, scope: "fix", ref: "Ready Room", by: config?.operator?.name || "Roadmap operator", on: date.toISOString().slice(0, 10) });
  }
  if (action === "park") return parkIssue({ ...common, until });
  if (action === "decline") return markNotForRoadmap(common);
  if (action === "bring_back") return bringBackIssue(common);
  if (action === "defer") return deferAddition({ ...common, approval: issue.approval, reason, by: config?.operator?.name || "Roadmap operator" });
  fail("action must be approve, park, decline, bring_back, or defer.");
}

function validateDecisionBody(value) {
  const body = requestBody(value);
  const action = requireField(body, "action");
  if (typeof action !== "string" || !DECISION_ACTIONS.has(action))
    fail("action must be approve, park, decline, bring_back, or defer.");
  const issue = validatePositiveInteger(requireField(body, "issue"), "issue");
  if (body.confirm !== undefined && typeof body.confirm !== "boolean") fail("confirm must be a boolean.");
  if (action === "approve") validatePositiveInteger(requireField(body, "milestone"), "milestone");
  if (action === "park") {
    const until = requireField(body, "until");
    if (until !== "planning") validatePositiveInteger(until, "until");
  }
  if (action === "defer") validateText(requireField(body, "reason"), "reason");
  return body;
}

function describeCall(call, snapshot) {
  const issueMatch = call.path.match(/\/issues\/(\d+)(?:\/|$)/);
  const number = issueMatch ? Number(issueMatch[1]) : null;
  const target = number ? issueLabel(snapshot, number) : null;
  if (call.method === "GET" && number) return `Read ${target} to resolve its GitHub ID.`;
  if (call.method === "POST" && /\/repos\/[^/]+\/[^/]+\/labels$/.test(call.path))
    return `Create the label ${JSON.stringify(call.body?.name)} in the configured repository.`;
  if (call.method === "POST" && /\/issues\/\d+\/labels$/.test(call.path))
    return `Add the label ${JSON.stringify(call.body?.labels?.[0])} to ${target}.`;
  if (call.method === "DELETE" && /\/issues\/\d+\/labels\//.test(call.path)) {
    const encoded = call.path.split("/labels/").at(-1);
    let label;
    try { label = decodeURIComponent(encoded); } catch { label = encoded; }
    return `Remove the label ${JSON.stringify(label)} from ${target}.`;
  }
  if (call.method === "POST" && /\/issues\/\d+\/comments$/.test(call.path)) {
    const marker = String(call.body?.body || "").split(/\r?\n/, 1)[0];
    const action = marker === "ready-room: approved" ? "approved" : marker === "ready-room: deferred" ? "deferred" : marker.startsWith("ready-room: parked") ? "parked" : "Ready Room";
    return `Add the ${action} marker to ${target}.`;
  }
  if (call.method === "POST" && /\/issues\/\d+\/sub_issues$/.test(call.path)) {
    const childNumber = typeof call.body?.sub_issue_id === "object" ? call.body.sub_issue_id.issueNumber : null;
    return childNumber ? `Attach ${issueLabel(snapshot, childNumber)} under ${target}.` : `Attach a sub-issue under ${target}.`;
  }
  return `${call.method} a GitHub change for ${target || "the configured repository"}.`;
}

function decisionCalls(action, input) {
  const plan = decisionPlan(action, input);
  return plan.operations;
}

async function handleThreadAction(route, bodyValue, context) {
  let revision;
  let createdText = "";
  try {
    const body = requestBody(bodyValue);
    revision = validateRevision(requireField(body, "revision"));
    if (route.kind === "thread-create") {
      const anchor = validateAnchor(requireField(body, "anchor"));
      const text = validateText(requireField(body, "text"), "text");
      createdText = text;
      const notification = await createOperatorThread(context.stateDirectory, { anchor, text }, {
        revision,
        projectName: context.projectName,
        config: context.config,
        run: notificationRunner(context.run),
      });
      const latest = currentThreads(context);
      return { status: 200, body: { ...latest, delivery: safeDelivery(notification, createdText) } };
    }
    if (route.kind === "thread-message") {
      const text = validateText(requireField(body, "text"), "text");
      createdText = text;
      const notification = await addOperatorMessage(context.stateDirectory, route.id, text, {
        revision,
        projectName: context.projectName,
        config: context.config,
        run: notificationRunner(context.run),
      });
      const latest = currentThreads(context);
      return { status: 200, body: { ...latest, delivery: safeDelivery(notification, createdText) } };
    }
    if (route.kind === "thread-close") {
      closeThread(context.stateDirectory, route.id, revision);
      return { status: 200, body: { ...currentThreads(context), delivery: null } };
    }
    if (route.kind === "thread-retry") {
      const store = currentThreads(context);
      if (store.revision !== revision) fail("Another session changed these conversations. Reload before editing.", 409);
      const thread = store.threads.find((candidate) => candidate.id === route.id);
      if (!thread) fail("Thread not found.", 404);
      if (!thread.messages.some((message) => message.author === "operator") || thread.delivery !== "not_delivered")
        fail("This conversation has no undelivered operator message to send again.", 409);
      const delivery = await notifyMaintainer({
        directory: context.stateDirectory,
        threadId: route.id,
        projectName: context.projectName,
        config: context.config,
        run: notificationRunner(context.run),
      });
      return { status: 200, body: { ...currentThreads(context), delivery: safeDelivery(delivery, "") } };
    }
    closeAllThreads(context.stateDirectory, revision);
    return { status: 200, body: { ...currentThreads(context), delivery: null } };
  } catch (error) {
    return staleThreadResponse(context, revision, error, createdText) || errorResult(error, createdText);
  }
}

function handleAck(route, bodyValue, context) {
  try {
    let acknowledged;
    if (route.kind === "ack-one") {
      const body = requestBody(bodyValue);
      const id = requireField(body, "id");
      if (typeof id !== "string" || !id) fail("id must be a non-empty string.");
      acknowledged = acknowledgeOne(context.stateDirectory, context.snapshot, id);
    } else {
      if (bodyValue !== undefined && !isRecord(bodyValue)) fail("body must be an object when provided.");
      acknowledged = acknowledgeAll(context.stateDirectory, context.snapshot);
    }
    return {
      status: 200,
      body: {
        acknowledged: acknowledged.acknowledged,
        unacknowledged: getUnacknowledgedAdditions(context.stateDirectory, context.snapshot),
      },
    };
  } catch (error) {
    return errorResult(error);
  }
}

async function handleDecision(bodyValue, context) {
  let body;
  try {
    body = validateDecisionBody(bodyValue);
    if (context.config?.readOnly === true)
      return { status: 403, body: { error: "This Ready Room project is read-only; GitHub writes are disabled." } };
    const issue = snapshotIssue(context.snapshot, body.issue);
    if (!issue) return { status: 409, body: { error: "The issue is not present in the current snapshot." } };
    const proposedOrParked = actionIssue(context.snapshot, body.action, body.issue);
    if (body.action !== "defer" && !proposedOrParked)
      return { status: 409, body: { error: `Issue #${body.issue} is not in the current proposed or parked lists for this action.` } };
    if (body.action === "defer" && !unacknowledgedIssue(context, body.issue))
      return { status: 409, body: { error: `Issue #${body.issue} is not an unacknowledged addition.` } };
    if (body.action === "defer" && !["approved", "blocker_fix"].includes(issue.approval))
      return { status: 409, body: { error: `Issue #${body.issue} is not an approved or blocker-fix addition.` } };
    if (body.action === "approve" && !snapshotMilestone(context.snapshot, body.milestone))
      return { status: 409, body: { error: `Milestone #${body.milestone} is not present in the current snapshot.` } };
    if (body.action === "park" && body.until !== "planning" && !snapshotMilestone(context.snapshot, Number(body.until)))
      return { status: 409, body: { error: `Milestone #${body.until} is not present in the current snapshot.` } };

    const input = {
      issue: { ...issue, repo: context.config?.repo },
      milestone: body.milestone,
      until: body.until,
      reason: body.reason,
      config: context.config,
      now: context.now,
    };
    const calls = decisionCalls(body.action, input);
    if (body.confirm !== true) {
      const dryRunRunner = async () => { throw new Error("The decision preview attempted a GitHub call."); };
      const dryRunCalls = await executeWrites(calls, dryRunRunner, true, { config: context.config });
      return { status: 200, body: { preview: dryRunCalls.map((call) => describeCall(call, context.snapshot)) } };
    }

    const outcome = await executeWrites(calls, context.run, false, { config: context.config });
    const done = outcome.succeeded.map((item) => describeCall(item.call, context.snapshot));
    const failed = outcome.failed ? {
      action: describeCall(outcome.failed.call, context.snapshot),
      reason: sanitizeLine(outcome.failed.error),
    } : null;
    const remaining = outcome.remaining.map((call) => describeCall(call, context.snapshot));
    return { status: failed ? 502 : 200, body: { done, failed, remaining } };
  } catch (error) {
    return errorResult(error, typeof body?.reason === "string" ? body.reason : "");
  }
}

export async function handlePageAction({ method, route, body }, context) {
  if (!knownRoute(route)) return { status: 404, body: { error: "Page action route not found." } };
  if (method !== "POST") return { status: 405, body: { error: "Page action routes require POST." } };
  const match = routeMatch(route);
  if (match.kind.startsWith("thread-")) return handleThreadAction(match, body, context || {});
  if (match.kind.startsWith("ack-")) return handleAck(match, body, context || {});
  return handleDecision(body, context || {});
}
