import crypto from "node:crypto";
import path from "node:path";
import { atomicWrite, outsideGit, readJson } from "./store.mjs";
import { clockTimestamp, systemClock } from "./clock.mjs";

export const DECISION_REQUEST_STATES = Object.freeze(["requested", "done", "failed", "withdrawn", "resolved"]);
export const DECISION_REQUEST_ACTIONS = Object.freeze(["defer"]);
export const DECISION_OUTCOME_ACTIONS = Object.freeze(["approve", "park", "decline", "bring_back"]);

const emptyStore = () => ({ revision: 0, decisions: [] });
const dataFile = (directory) => path.join(directory, "decisions.json");
const fail = (message, status = 400) => { throw Object.assign(new Error(message), { status }); };

function readStore(directory) {
  const value = readJson(dataFile(directory)) || emptyStore();
  if (!value || !Number.isInteger(value.revision) || value.revision < 0 || !Array.isArray(value.decisions))
    fail("decisions.json has an invalid structure.");
  for (const decision of value.decisions) {
    if (!decision || typeof decision.id !== "string" || !(DECISION_REQUEST_ACTIONS.includes(decision.action) || DECISION_OUTCOME_ACTIONS.includes(decision.action)) ||
        !Number.isSafeInteger(decision.issue) || decision.issue < 1 || !DECISION_REQUEST_STATES.includes(decision.state))
      fail("decisions.json has an invalid decision request.");
  }
  return value;
}

function clone(value) { return JSON.parse(JSON.stringify(value)); }

function expected(value) {
  if (!Number.isInteger(value) || value < 0) fail("A decision revision is required.", 409);
}

function saveChange(directory, expectedRevision, change) {
  expected(expectedRevision);
  outsideGit(directory);
  const current = readStore(directory);
  if (current.revision !== expectedRevision)
    fail("Another session changed these decision requests. Reload before editing.", 409);
  const next = clone(current);
  const result = change(next);
  if (result.changed === false) return { ...current, decision: result.decision || null, changed: false };
  next.revision = current.revision + 1;
  atomicWrite(dataFile(directory), JSON.stringify(next, null, 2) + "\n");
  return { ...next, decision: result.decision || null, changed: true };
}

function findDecision(store, id) {
  if (typeof id !== "string" || !/^[a-f0-9]{32}$/i.test(id)) fail("Invalid decision request ID.");
  const decision = store.decisions.find((candidate) => candidate.id === id);
  if (!decision) fail("Decision request not found.", 404);
  return decision;
}

export function readDecisionRequests(directory) { return clone(readStore(directory)); }

export function createDecisionRequest(directory, input, expectedRevision, now = systemClock) {
  if (!input || typeof input !== "object" || Array.isArray(input)) fail("A decision request is required.");
  if (!DECISION_REQUEST_ACTIONS.includes(input.action)) fail("Use the conversation for proposal outcomes. Only defer requests are supported.");
  if (!Number.isSafeInteger(input.issue) || input.issue < 1) fail("Issue must be a positive integer.");
  const decision = {
    id: crypto.randomBytes(16).toString("hex"),
    action: input.action,
    issue: input.issue,
    milestone: input.milestone ?? null,
    until: input.until ?? null,
    reason: input.reason ?? null,
    requestedAt: clockTimestamp(now),
    state: "requested",
    result: null,
    resolvedAt: null,
  };
  const result = saveChange(directory, expectedRevision, (store) => {
    if (store.decisions.some((candidate) => candidate.issue === decision.issue && candidate.state === "requested"))
      fail(`A decision request is already waiting for issue #${decision.issue}.`, 409);
    store.decisions.push(decision);
    return { decision };
  });
  return { revision: result.revision, decision: clone(decision) };
}

export function updateDecisionDelivery(directory, id, delivery, reason, expectedRevision) {
  if (delivery !== null && delivery !== "not_delivered") fail("Delivery must be not_delivered or null.");
  const result = saveChange(directory, expectedRevision, (store) => {
    const decision = findDecision(store, id);
    if (decision.state !== "requested") fail("Only a waiting decision request can be notified.", 409);
    const value = delivery === null ? null : {
      delivery: "not_delivered",
      reason: String(reason || "Notification was not delivered.").slice(0, 1000),
    };
    if (JSON.stringify(decision.result) === JSON.stringify(value)) return { changed: false, decision };
    decision.result = value;
    return { decision };
  });
  return { revision: result.revision, decision: clone(result.decision) };
}

export function resolveDecisionRequest(directory, id, state, resultText, expectedRevision, now = systemClock) {
  if (!(["done", "failed"].includes(state))) fail("Decision result state must be done or failed.");
  if (typeof resultText !== "string" || !resultText.trim()) fail("A decision result is required.");
  const result = saveChange(directory, expectedRevision, (store) => {
    const decision = findDecision(store, id);
    if (decision.state !== "requested") fail("Decision request is already resolved.", 409);
    decision.state = state;
    decision.result = resultText.slice(0, 1000);
    decision.resolvedAt = clockTimestamp(now);
    return { decision };
  });
  return { revision: result.revision, decision: clone(result.decision) };
}

export function withdrawDecisionRequest(directory, id, expectedRevision, now = systemClock) {
  const result = saveChange(directory, expectedRevision, (store) => {
    const decision = findDecision(store, id);
    if (decision.state !== "requested") fail("Only a waiting decision request can be withdrawn.", 409);
    decision.state = "withdrawn";
    decision.result = "Withdrawn by the operator.";
    decision.resolvedAt = clockTimestamp(now);
    return { decision };
  });
  return { revision: result.revision, decision: clone(result.decision) };
}

export function recordDecisionOutcome(directory, input, expectedRevision, now = systemClock) {
  if (!input || typeof input !== "object" || Array.isArray(input)) fail("A decision outcome is required.");
  if (!DECISION_OUTCOME_ACTIONS.includes(input.action)) fail("Decision outcome action is not supported.");
  if (!Number.isSafeInteger(input.issue) || input.issue < 1) fail("Issue must be a positive integer.");
  if (!new Set(["completed", "partial", "failed"]).has(input.outcomeStatus)) fail("Decision outcome status must be completed, partial, or failed.");
  if (typeof input.result !== "string" || !input.result.trim()) fail("A decision outcome result is required.");
  const decision = {
    id: crypto.randomBytes(16).toString("hex"),
    action: input.action,
    issue: input.issue,
    milestone: input.milestone ?? null,
    until: input.until ?? null,
    reason: null,
    state: "resolved",
    outcomeStatus: input.outcomeStatus,
    result: input.result.slice(0, 1000),
    completedCalls: input.completedCalls || 0,
    totalCalls: input.totalCalls || 0,
    resolvedAt: clockTimestamp(now),
  };
  const saved = saveChange(directory, expectedRevision, (store) => {
    store.decisions.push(decision);
    return { decision };
  });
  return { revision: saved.revision, decision: clone(decision) };
}
