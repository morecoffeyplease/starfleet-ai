import { addComment, addLabel, attachSubIssue, ensureLabel, issueIdReference, readIssueId, removeLabel, assertWritable } from "./write.mjs";
import { dateInTimeZone, systemClock } from "./clock.mjs";

const DEFAULT_LABELS = Object.freeze({
  milestone: "ready-room:milestone",
  gate: "ready-room:gate",
  workstream: "ready-room:workstream",
  stretch: "ready-room:stretch",
  onHold: "ready-room:on-hold",
  approved: "ready-room:approved",
  investigateOnly: "ready-room:investigate-only",
  blockerFix: "ready-room:blocker-fix",
  proposed: "ready-room:proposed",
  parked: "ready-room:parked",
  declined: "ready-room:declined",
});

function positiveNumber(value, label) {
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < 1) throw new Error(`${label} must be a positive issue number.`);
  return number;
}

function entryId(value) {
  const id = Number(value);
  if (!Number.isSafeInteger(id) || id < 0) throw new Error("Entry ids must be non-negative integers.");
  return id;
}

function cleanLine(value, label) {
  if (typeof value !== "string" || !value.trim()) throw new Error(`${label} must not be empty.`);
  return value.replace(/[\r\n]+/g, " ").replace(/\s+/g, " ").trim();
}

function day(value, now = systemClock, timeZone) {
  const result = value || dateInTimeZone(now, timeZone);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(result) || !Number.isFinite(Date.parse(`${result}T00:00:00Z`)))
    throw new Error("Date must use YYYY-MM-DD.");
  return result;
}

function label(config, key) {
  const configured = config?.labelNames ?? config?.labels;
  const value = Array.isArray(configured) ? configured[Object.keys(DEFAULT_LABELS).indexOf(key)] : configured?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : DEFAULT_LABELS[key];
}

function issueNumber(issue, labelName = "Issue") {
  if (typeof issue === "number" || typeof issue === "string") return positiveNumber(issue, labelName);
  if (!issue || typeof issue !== "object") throw new Error(`${labelName} is required.`);
  return positiveNumber(issue.number, labelName);
}

export function assertIssueRepository(repo, issue, labelName = "Issue") {
  if (typeof repo !== "string" || !/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo))
    throw new Error("Project config must name its GitHub repository as OWNER/REPOSITORY.");
  const sourceRepo = issue && typeof issue === "object"
    ? issue.repo || issue.repository || issue.repositoryFullName || null
    : null;
  if (sourceRepo && String(sourceRepo).toLowerCase() !== repo.toLowerCase())
    throw new Error(`${labelName} is in ${sourceRepo}, not the configured repository ${repo}.`);
  const url = issue?.repository_url || issue?.repositoryUrl;
  if (url) {
    const match = String(url).match(/github\.com\/repos?\/([^/]+\/[^/]+?)(?:\.git)?$/i);
    if (match && match[1].toLowerCase() !== repo.toLowerCase())
      throw new Error(`${labelName} is in ${match[1]}, not the configured repository ${repo}.`);
  }
  return issueNumber(issue, labelName);
}

function prepare(context, issue, labelName = "Issue") {
  if (!context || typeof context !== "object") throw new Error("Decision context is required.");
  const config = context.config || context;
  assertWritable(config);
  if (config.repo && context.repo && config.repo.toLowerCase() !== context.repo.toLowerCase())
    throw new Error(`Project config repository ${config.repo} does not match write target ${context.repo}.`);
  const number = assertIssueRepository(context.repo, issue, labelName);
  return { repo: context.repo, number, config };
}

function labelAdditions(repo, number, name) {
  return [ensureLabel(repo, name), addLabel(repo, number, name)];
}

function attachment(repo, parent, child, replaceParent = false) {
  return [readIssueId(repo, child), attachSubIssue(repo, parent, issueIdReference(child), replaceParent)];
}

function result(operations, markerComment = null, extra = {}) {
  return { operations, markerComment, ...extra };
}

export function approvalMarker({ by = "Roadmap operator", on, scope = "fix", ref = "Ready Room", now = systemClock, timeZone } = {}) {
  if (!["fix", "investigate"].includes(scope)) throw new Error("Approval scope must be fix or investigate.");
  return [
    "ready-room: approved",
    `by: ${cleanLine(by, "Approver name")}`,
    `on: ${day(on, now, timeZone)}`,
    `scope: ${scope}`,
    `ref: ${cleanLine(ref, "Approval reference")}`,
  ].join("\n");
}

export function parkedMarker(until) {
  if (until === "planning") return "ready-room: parked until planning";
  return `ready-room: parked until milestone #${positiveNumber(until, "Milestone")}`;
}

export function deferredMarker({ by = "Roadmap operator", reason } = {}) {
  return ["ready-room: deferred", `by: ${cleanLine(by, "Operator name")}`, `reason: ${cleanLine(reason, "Deferral reason")}`].join("\n");
}

export function splitMarker(parent, entries) {
  const parentNumber = issueNumber(parent, "Parent issue");
  const ids = [...new Set((entries || []).map(entryId))];
  if (!ids.length) throw new Error("A split must include at least one entry id.");
  return `ready-room: split from #${parentNumber}, entries ${ids.join(", ")}`;
}

export function approveIssue(context) {
  const { repo, number, config } = prepare(context, context.issue);
  const milestone = positiveNumber(context.milestone, "Milestone");
  const scope = context.scope || "fix";
  if (!["fix", "investigate"].includes(scope)) throw new Error("Approval scope must be fix or investigate.");
  const statusLabel = label(config, scope === "investigate" ? "investigateOnly" : "approved");
  const markerComment = approvalMarker({ by: context.by || "Roadmap operator", on: context.on, scope, ref: context.ref || "Ready Room", now: context.now, timeZone: config.timeZone });
  const operations = [
    ...labelAdditions(repo, number, statusLabel),
    removeLabel(repo, number, label(config, "proposed")),
    ...attachment(repo, milestone, number, context.replaceParent === true),
    addComment(repo, number, markerComment),
  ];
  return result(operations, markerComment);
}

export function parkIssue(context) {
  const { repo, number, config } = prepare(context, context.issue);
  const markerComment = parkedMarker(context.until);
  return result([
    ...labelAdditions(repo, number, label(config, "parked")),
    removeLabel(repo, number, label(config, "proposed")),
    addComment(repo, number, markerComment),
  ], markerComment);
}

export function markNotForRoadmap(context) {
  const { repo, number, config } = prepare(context, context.issue);
  return result([
    ...labelAdditions(repo, number, label(config, "declined")),
    removeLabel(repo, number, label(config, "proposed")),
    removeLabel(repo, number, label(config, "parked")),
  ]);
}

export function bringBackIssue(context) {
  const { repo, number, config } = prepare(context, context.issue);
  return result([
    removeLabel(repo, number, label(config, "parked")),
    ...labelAdditions(repo, number, label(config, "proposed")),
  ]);
}

export function deferAddition(context) {
  const { repo, number, config } = prepare(context, context.issue);
  const previous = context.approval || context.issue?.approval;
  const oldLabel = previous === "blocker_fix" ? label(config, "blockerFix") : previous === "approved" ? label(config, "approved") : null;
  if (!oldLabel) throw new Error("Defer requires an approved or blocker-fix addition.");
  const markerComment = deferredMarker({ by: context.by || "Roadmap operator", reason: context.reason });
  return result([
    removeLabel(repo, number, oldLabel),
    ...labelAdditions(repo, number, label(config, "proposed")),
    addComment(repo, number, markerComment),
  ], markerComment);
}

export function addIssue(context) {
  const { repo, number, config } = prepare(context, context.issue);
  const milestone = positiveNumber(context.milestone, "Milestone");
  const scope = context.scope;
  if (!["fix", "investigate"].includes(scope)) throw new Error("Add requires --scope fix or --scope investigate.");
  if (context.issue?.approval === "approved" && Number(context.issue.milestone) === milestone)
    throw new Error(`Issue #${number} is already approved under milestone #${milestone}.`);
  const ref = cleanLine(context.ref, "Reference");
  const parent = context.parent === undefined || context.parent === null ? milestone : assertIssueRepository(repo, context.parent, "Parent issue");
  const statusLabel = label(config, scope === "investigate" ? "investigateOnly" : "approved");
  const markerComment = approvalMarker({ by: context.by || "Roadmap operator", on: context.on, scope, ref, now: context.now, timeZone: config.timeZone });
  return result([
    ...labelAdditions(repo, number, statusLabel),
    removeLabel(repo, number, label(config, "proposed")),
    ...attachment(repo, parent, number, context.replaceParent === true),
    addComment(repo, number, markerComment),
  ], markerComment);
}

export function addBlockerFix(context) {
  const { repo, number, config } = prepare(context, context.issue);
  const blocks = assertIssueRepository(repo, context.blocks, "Issue being blocked");
  return result([
    ...labelAdditions(repo, number, label(config, "blockerFix")),
    ...attachment(repo, blocks, number, false),
  ]);
}

export function splitIssue(context) {
  const { repo, number: parentNumber, config } = prepare(context, context.parent, "Parent issue");
  const childNumber = assertIssueRepository(repo, context.child, "Child issue");
  const ids = [...new Set((context.entries || []).map(entryId))];
  if (!ids.length) throw new Error("A split must include at least one entry id.");
  const present = new Set((context.parentEntries || []).map((entry) => Number(typeof entry === "object" ? entry.id : entry)));
  const missing = ids.filter((id) => !present.has(id));
  if (missing.length) throw new Error(`Entry ids missing from parent #${parentNumber}: ${missing.join(", " )}.`);
  const markerComment = splitMarker(parentNumber, ids);
  const bodyEdit = ids.map((id) => {
    const entry = (context.parentEntries || []).find((candidate) => Number(typeof candidate === "object" ? candidate.id : candidate) === id);
    const text = typeof entry === "object" ? cleanLine(entry.text || `Entry ${id}`, `Entry ${id}`) : `Entry ${id}`;
    const checked = typeof entry === "object" && entry.checked === true;
    return `- [${checked ? "x" : " "}] ${id}. ~~${text}~~`;
  });
  const approvedLabel = label(config, "approved");
  return result([
    ensureLabel(repo, approvedLabel),
    ...attachment(repo, parentNumber, childNumber, false),
    addLabel(repo, childNumber, approvedLabel),
    addComment(repo, childNumber, markerComment),
  ], markerComment, { bodyEdit: { parent: parentNumber, lines: bodyEdit } });
}

export function proposeIssue(context) {
  const { repo, number, config } = prepare(context, context.issue);
  const milestone = positiveNumber(context.suggest, "Suggested milestone");
  const openingMessage = typeof context.openingMessage === "string" ? context.openingMessage : "";
  if (!openingMessage.trim()) throw new Error("Propose needs an opening message for the caller to store.");
  return result(labelAdditions(repo, number, label(config, "proposed")), null, { openingMessage, suggest: milestone });
}

export function baselineMilestone(context) {
  const { repo, number, config } = prepare(context, context.issue, "Milestone issue");
  const labels = new Set((context.labels || context.issue?.labels || []).map((value) => typeof value === "string" ? value : value.name));
  if (!labels.has(context.milestoneLabel || label(config, "milestone")))
    throw new Error(`Issue #${number} does not have the milestone label.`);
  const total = Number(context.total);
  if (!Number.isSafeInteger(total) || total < 0) throw new Error("Baseline entry count must be a non-negative integer.");
  const markerComment = `ready-room: baseline ${total} entries on ${day(context.on, context.now, config.timeZone)}`;
  return result([addComment(repo, number, markerComment)], markerComment);
}
