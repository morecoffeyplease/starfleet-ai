import path from "node:path";
import { approveIssue, bringBackIssue, deferAddition, markNotForRoadmap, parkIssue } from "./decisions.mjs";
import { recordDecisionOutcome, resolveDecisionRequest, readDecisionRequests } from "./decision-requests.mjs";
import { executeWrites } from "./write.mjs";
import { projectHome, readJson, stateRoot, validateConfig } from "./store.mjs";
import { systemClock } from "./clock.mjs";

function project(flags) {
  if (!flags.project) throw new Error("Use --project NAME.");
  const directory = projectHome(stateRoot(flags), flags.project);
  const config = readJson(path.join(directory, "config.json"));
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const validation = validateConfig(config);
  if (!validation.valid) throw new Error(validation.message);
  return { directory, config, snapshot: readJson(path.join(directory, "snapshot.json")) };
}

function safeReason(value) {
  const reason = String(value || "The roadmap maintainer could not complete this request.")
    .split(/\r?\n/, 1)[0]
    .replace(/[\u0000-\u001f\u007f-\u009f]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!reason) throw new Error("Use --fail REASON with a short explanation.");
  return reason.slice(0, 1000);
}

function decisionPlan(request, config, snapshot) {
  const issue = snapshot?.items?.find((item) => Number(item.number) === request.issue);
  if (!issue) throw new Error(`Issue #${request.issue} is not present in the saved snapshot.`);
  const common = { repo: config.repo, config, issue: { ...issue, repo: config.repo } };
  if (request.action === "defer") return deferAddition({ ...common, approval: issue.approval, reason: request.reason, by: config.operator?.name || "Roadmap operator" });
  throw new Error("Only defer requests can be carried out with ready-room decide. Use the conversation for other outcomes.");
}

function storeResult(directory, id, state, result, now) {
  const current = readDecisionRequests(directory);
  return resolveDecisionRequest(directory, id, state, result, current.revision, now);
}

function callName(call) { return `${call.method} ${call.path}`; }

export function listDecisionRequests(flags, io = {}) {
  const { directory, snapshot } = project(flags);
  const store = readDecisionRequests(directory);
  const decisions = store.decisions
    .filter((request) => request.action === "defer" && request.state === "requested")
    .sort((left, right) => Date.parse(left.requestedAt) - Date.parse(right.requestedAt))
    .map((request) => {
      const issue = snapshot?.items?.find((item) => Number(item.number) === request.issue);
      const chosen = request.reason;
      return { id: request.id, action: request.action, issue: request.issue, title: issue?.title || `Issue #${request.issue}`, chosen };
    });
  const result = { decisions };
  if (flags.json) (io.writeStdout || process.stdout.write.bind(process.stdout))(JSON.stringify(result, null, 2) + "\n");
  else if (!decisions.length) (io.writeStdout || process.stdout.write.bind(process.stdout))("No decision requests are waiting.\n");
  else for (const request of decisions) {
    const choice = request.chosen ? ` - ${request.chosen}` : "";
    (io.writeStdout || process.stdout.write.bind(process.stdout))(`${request.id} ${request.action} #${request.issue} ${request.title}${choice}\n`);
  }
  return 0;
}

export async function carryOutDecisionRequest(id, flags, options = {}) {
  if (!/^[a-f0-9]{32}$/i.test(String(id || ""))) throw new Error("Use a valid decision request ID.");
  const { directory, config, snapshot } = project(flags);
  const store = readDecisionRequests(directory);
  const request = store.decisions.find((item) => item.id === id);
  if (!request) throw new Error("Decision request not found.");
  if (request.state !== "requested") throw new Error("Decision request is already resolved.");
  if (request.action !== "defer") throw new Error("Only defer requests can be carried out with ready-room decide. Use the conversation for other outcomes.");

  if (flags.fail !== undefined) {
    if (flags["dry-run"]) throw new Error("Use either --fail REASON or --dry-run, not both.");
    if (!flags.fail.trim()) throw new Error("Use --fail REASON with a short explanation.");
    const result = safeReason(flags.fail);
    const updated = storeResult(directory, id, "failed", result, options.now);
    const value = { id, state: updated.decision.state, result: updated.decision.result, resolvedAt: updated.decision.resolvedAt };
    if (flags.json) (options.writeStdout || process.stdout.write.bind(process.stdout))(JSON.stringify(value, null, 2) + "\n");
    else (options.writeStdout || process.stdout.write.bind(process.stdout))(`Marked decision request ${id} failed.\n`);
    return 0;
  }

  let plan;
  try {
    if (!snapshot) throw new Error(`No saved snapshot for project ${flags.project}. Run ready-room snapshot --project ${flags.project}.`);
    plan = decisionPlan(request, config, snapshot);
  } catch (error) {
    if (flags["dry-run"]) throw error;
    const reason = `No GitHub calls were completed. The request could not be started: ${safeReason(error.message)}`;
    const updated = storeResult(directory, id, "failed", reason, options.now);
    const value = { id, state: updated.decision.state, result: updated.decision.result, resolvedAt: updated.decision.resolvedAt };
    (options.writeStderr || process.stderr.write.bind(process.stderr))(JSON.stringify(value) + "\n");
    return 1;
  }

  if (flags["dry-run"]) {
    const calls = await executeWrites(plan.operations, options.run || (async () => { throw new Error("Dry-run attempted to call GitHub."); }), true, { config });
    const value = { id, action: request.action, issue: request.issue, dryRun: true, calls };
    if (flags.json) (options.writeStdout || process.stdout.write.bind(process.stdout))(JSON.stringify(value, null, 2) + "\n");
    else {
      const write = options.writeStdout || process.stdout.write.bind(process.stdout);
      write("Dry run: no GitHub calls made.\n");
      for (const call of calls) write(`${callName(call)}${call.body === undefined ? "" : `\n${JSON.stringify(call.body, null, 2)}`}\n`);
    }
    return 0;
  }

  let outcome;
  try {
    outcome = await executeWrites(plan.operations, options.run, false, { config });
  } catch (error) {
    const reason = `No GitHub calls were completed. The request could not be started: ${safeReason(error.message)}`;
    const updated = storeResult(directory, id, "failed", reason, options.now);
    (options.writeStderr || process.stderr.write.bind(process.stderr))(JSON.stringify({ id, state: updated.decision.state, result: reason }) + "\n");
    return 1;
  }
  if (outcome.failed) {
    const completed = outcome.succeeded.length;
    const notAttempted = outcome.remaining.length;
    const reason = `Completed ${completed} of ${plan.operations.length} GitHub calls. One call failed${notAttempted ? `, and ${notAttempted} later ${notAttempted === 1 ? "call was" : "calls were"} not attempted` : ""}.`;
    const updated = storeResult(directory, id, "failed", reason, options.now);
    const value = { id, state: updated.decision.state, completed, failedCall: callName(outcome.failed.call), notAttempted, result: reason };
    (options.writeStderr || process.stderr.write.bind(process.stderr))(flags.json ? JSON.stringify(value, null, 2) + "\n" : `Decision request ${id} failed. ${reason}\n`);
    return 1;
  }
  const result = `Completed all ${outcome.succeeded.length} GitHub calls.`;
  const updated = storeResult(directory, id, "done", result, options.now);
  const value = { id, state: updated.decision.state, completed: outcome.succeeded.length, result, resolvedAt: updated.decision.resolvedAt };
  if (flags.json) (options.writeStdout || process.stdout.write.bind(process.stdout))(JSON.stringify(value, null, 2) + "\n");
  else (options.writeStdout || process.stdout.write.bind(process.stdout))(`Decision request ${id} completed.\n`);
  return 0;
}

function positiveNumber(value, label) {
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < 1) throw new Error(`${label} must be a positive integer.`);
  return number;
}

function outcomePlan(command, issue, flags, config, snapshot, now) {
  const common = { repo: config.repo, config, issue: { ...issue, repo: config.repo } };
  if (command === "approve") {
    if (!flags.milestone) throw new Error("Use approve ISSUE --milestone N --project NAME.");
    const milestone = positiveNumber(flags.milestone, "Milestone");
    if (!snapshot.milestones?.some((item) => Number(item.number) === milestone))
      throw new Error(`Milestone #${milestone} is not present in the saved snapshot.`);
    return { plan: approveIssue({ ...common, milestone, scope: "fix", ref: "Ready Room", by: config.operator?.name || "Roadmap maintainer", now }), milestone, until: null };
  }
  if (command === "park") {
    if (!flags.until) throw new Error("Use park ISSUE --until N|planning --project NAME.");
    const until = flags.until === "planning" ? "planning" : positiveNumber(flags.until, "Until milestone");
    if (until !== "planning" && !snapshot.milestones?.some((item) => Number(item.number) === until))
      throw new Error(`Milestone #${until} is not present in the saved snapshot.`);
    return { plan: parkIssue({ ...common, until }), milestone: null, until };
  }
  if (command === "decline") return { plan: markNotForRoadmap(common), milestone: null, until: null };
  if (command === "bring-back") return { plan: bringBackIssue(common), milestone: null, until: null };
  throw new Error(`Unknown maintainer outcome command: ${command}.`);
}

function writeCall(call, write) {
  write(`${call.method} ${call.path}${call.body === undefined ? "" : `\n${JSON.stringify(call.body, null, 2)}`}\n`);
}

export async function recordMaintainerOutcome(command, flags, positionals, options = {}) {
  if (!flags.project) throw new Error(`Use ${command} ISSUE --project NAME.`);
  if (positionals.length !== 1) throw new Error(`Use ${command} ISSUE --project NAME.`);
  const number = positiveNumber(positionals[0], "Issue");
  const { directory, config, snapshot } = project(flags);
  if (!snapshot) throw new Error(`No saved snapshot for project ${flags.project}. Run ready-room snapshot --project ${flags.project}.`);
  const issue = snapshot.items?.find((item) => Number(item.number) === number);
  if (!issue) throw new Error(`Issue #${number} is not present in the saved snapshot.`);
  const now = options.now || systemClock;
  const { plan, milestone, until } = outcomePlan(command, issue, flags, config, snapshot, now);
  const run = options.run || (async () => { throw new Error("Dry-run attempted to call GitHub."); });
  const write = options.writeStdout || process.stdout.write.bind(process.stdout);
  const writeError = options.writeStderr || process.stderr.write.bind(process.stderr);
  if (flags["dry-run"]) {
    const calls = await executeWrites(plan.operations, run, true, { config });
    if (flags.json) write(JSON.stringify({ action: command, issue: number, dryRun: true, calls }, null, 2) + "\n");
    else {
      write("Dry run: no GitHub changes made.\n");
      for (const call of calls) writeCall(call, write);
    }
    return 0;
  }

  let outcome;
  try {
    outcome = await executeWrites(plan.operations, run, false, {
      config,
      onSuccess: (call) => { if (call.method !== "GET") writeError(`Completed ${call.method} ${call.path}.\n`); },
    });
  } catch {
    const result = "No GitHub calls were completed. The maintainer update did not start.";
    try {
      const current = readDecisionRequests(directory);
      recordDecisionOutcome(directory, {
        action: command === "bring-back" ? "bring_back" : command,
        issue: number,
        milestone,
        until,
        outcomeStatus: "failed",
        result,
        completedCalls: 0,
        totalCalls: plan.operations.length,
      }, current.revision, now);
    } catch {
      writeError(`${result} The outcome could not be saved in decisions.json.\n`);
      return 1;
    }
    writeError(`${result} The failed outcome was recorded.\n`);
    return 1;
  }

  const completedCalls = outcome.succeeded.length;
  const totalCalls = plan.operations.length;
  const outcomeStatus = outcome.failed ? "partial" : "completed";
  const result = outcome.failed
    ? `Completed ${completedCalls} of ${totalCalls} GitHub calls. ${outcome.failed.call.method} ${outcome.failed.call.path} failed; ${outcome.remaining.length} later calls were not attempted.`
    : `Completed all ${completedCalls} GitHub calls.`;
  let saved;
  try {
    const current = readDecisionRequests(directory);
    saved = recordDecisionOutcome(directory, {
      action: command === "bring-back" ? "bring_back" : command,
      issue: number,
      milestone,
      until,
      outcomeStatus,
      result,
      completedCalls,
      totalCalls,
    }, current.revision, now);
  } catch {
    writeError(`GitHub changes: ${completedCalls} completed, ${totalCalls - completedCalls} not completed. The outcome could not be saved in decisions.json.\n`);
    return 1;
  }

  const value = { action: command, issue: number, state: "resolved", outcomeStatus, completedCalls, totalCalls, result, resolvedAt: saved.decision.resolvedAt };
  if (flags.json) (outcome.failed ? writeError : write)(JSON.stringify(value, null, 2) + "\n");
  else if (outcome.failed) writeError(`Maintainer update stopped after ${completedCalls} completed calls. ${outcome.failed.call.method} ${outcome.failed.call.path} failed; ${outcome.remaining.length} later calls were not attempted. The outcome was recorded.\n`);
  else write(`Maintainer outcome recorded for issue #${number}.\n`);
  return outcome.failed ? 1 : 0;
}
