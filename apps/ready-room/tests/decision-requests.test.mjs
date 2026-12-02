import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  createDecisionRequest,
  recordDecisionOutcome,
  readDecisionRequests,
  resolveDecisionRequest,
  updateDecisionDelivery,
  withdrawDecisionRequest,
} from "../lib/decision-requests.mjs";

function stateDirectory(t) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-decisions-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function create(directory, issue = 37) {
  return createDecisionRequest(directory, { action: "defer", issue, reason: "Needs a clearer scope" }, readDecisionRequests(directory).revision, () => new Date("2026-12-01T12:00:00.000Z"));
}

test("decision request writes are revisioned, atomic, and keep one waiting request per issue", (t) => {
  const directory = stateDirectory(t);
  const created = create(directory);
  assert.equal(created.revision, 1);
  assert.deepEqual(Object.keys(created.decision).sort(), [
    "action", "id", "issue", "milestone", "reason", "requestedAt", "resolvedAt", "result", "state", "until",
  ]);
  assert.equal(created.decision.action, "defer");
  assert.equal(created.decision.requestedAt, "2026-12-01T12:00:00.000Z");
  assert.equal(created.decision.state, "requested");
  assert.throws(() => createDecisionRequest(directory, { action: "approve", issue: 38 }, 1), /Use the conversation/);
  assert.throws(() => createDecisionRequest(directory, { action: "defer", issue: 37 }, 1), /already waiting for issue #37/);
  assert.throws(() => createDecisionRequest(directory, { action: "defer", issue: 38 }, 0), /Another session changed/);
  assert.equal(readDecisionRequests(directory).revision, 1);
  assert.deepEqual(fs.readdirSync(directory), ["decisions.json"]);
});

test("decision delivery status changes are revisioned and a request can be withdrawn", (t) => {
  const directory = stateDirectory(t);
  const created = create(directory);
  const failedDelivery = updateDecisionDelivery(directory, created.decision.id, "not_delivered", "Notifier unavailable.", 1);
  assert.equal(failedDelivery.revision, 2);
  assert.deepEqual(failedDelivery.decision.result, { delivery: "not_delivered", reason: "Notifier unavailable." });
  assert.throws(() => updateDecisionDelivery(directory, created.decision.id, null, null, 1), /Another session changed/);
  const resent = updateDecisionDelivery(directory, created.decision.id, null, null, 2);
  assert.equal(resent.revision, 3);
  assert.equal(resent.decision.result, null);
  const withdrawn = withdrawDecisionRequest(directory, created.decision.id, 3);
  assert.equal(withdrawn.revision, 4);
  assert.equal(withdrawn.decision.state, "withdrawn");
  assert.equal(typeof withdrawn.decision.resolvedAt, "string");
  assert.throws(() => withdrawDecisionRequest(directory, created.decision.id, 4), /Only a waiting decision request/);
});

test("done and failed are terminal request states with result and resolved time", (t) => {
  const directory = stateDirectory(t);
  const done = create(directory, 37).decision;
  const doneResult = resolveDecisionRequest(directory, done.id, "done", "Completed all GitHub calls.", 1);
  assert.equal(doneResult.revision, 2);
  assert.equal(doneResult.decision.state, "done");
  assert.equal(doneResult.decision.result, "Completed all GitHub calls.");
  assert.equal(typeof doneResult.decision.resolvedAt, "string");
  assert.throws(() => resolveDecisionRequest(directory, done.id, "failed", "No.", 2), /already resolved/);

  const failed = create(directory, 38).decision;
  const failedResult = resolveDecisionRequest(directory, failed.id, "failed", "No calls were completed.", 3);
  assert.equal(failedResult.decision.state, "failed");
  assert.equal(failedResult.decision.result, "No calls were completed.");
  assert.equal(typeof failedResult.decision.resolvedAt, "string");
});

test("maintainer outcomes are stored as resolved records with the injected clock", (t) => {
  const directory = stateDirectory(t);
  const result = recordDecisionOutcome(directory, {
    action: "approve",
    issue: 37,
    milestone: 7,
    outcomeStatus: "completed",
    result: "Completed all 4 GitHub changes.",
    completedCalls: 4,
    totalCalls: 4,
  }, 0, () => new Date("2026-12-01T23:59:00.000Z"));
  assert.equal(result.revision, 1);
  assert.equal(result.decision.state, "resolved");
  assert.equal(result.decision.action, "approve");
  assert.equal(result.decision.milestone, 7);
  assert.equal(result.decision.resolvedAt, "2026-12-01T23:59:00.000Z");
  assert.equal(readDecisionRequests(directory).decisions.length, 1);
});
