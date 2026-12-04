import fs from "node:fs";
import path from "node:path";
import { addIssue, planPlacement, planRemoval } from "./decisions.mjs";
import { assertWritable, executeWrites } from "./write.mjs";
import { readIssueRecord, readProject } from "./github.mjs";
import { createStartingPlan, parseMembershipPlan, previewMembershipPlan } from "./membership-plan.mjs";
import { atomicWrite, outsideGit, projectHome, readJson, stateRoot, validateConfig } from "./store.mjs";
import { stripTerminalControls } from "./terminal.mjs";
import { dateInTimeZone, systemClock } from "./clock.mjs";

const DEFAULT_LABELS = Object.freeze({
  milestone: "ready-room:milestone", approved: "ready-room:approved",
  investigateOnly: "ready-room:investigate-only", blockerFix: "ready-room:blocker-fix",
  proposed: "ready-room:proposed", parked: "ready-room:parked", declined: "ready-room:declined",
});

function labelNames(config) {
  const configured = config.labelNames ?? config.labels ?? {};
  return Object.fromEntries(Object.entries(DEFAULT_LABELS).map(([key, fallback]) => [key,
    typeof configured[key] === "string" && configured[key].trim() ? configured[key].trim() : fallback]));
}

function labelsOf(issue) {
  return new Set((issue?.labels || []).map((value) => typeof value === "string" ? value : value?.name).filter(Boolean));
}

function loadProject(flags) {
  if (!flags.project) throw new Error("Use --project NAME.");
  const directory = projectHome(stateRoot(flags), flags.project);
  const config = readJson(path.join(directory, "config.json"));
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const validation = validateConfig(config);
  if (!validation.valid) throw new Error(validation.message);
  return { directory, config };
}

function positiveNumber(value, label) {
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < 1) throw new Error(`${label} must be a positive issue number.`);
  return number;
}

export function parseMembershipIssue(value, repo, label = "Issue") {
  if (typeof value !== "string" || !value.trim()) throw new Error(`${label} is required.`);
  const input = value.trim();
  let match = input.match(/^([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)#(\d+)$/);
  if (!match) match = input.match(/^https?:\/\/github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/issues\/(\d+)\/?$/i);
  if (match && match[1].toLowerCase() !== repo.toLowerCase()) throw new Error(`${label} is in ${match[1]}, not the configured repository ${repo}.`);
  const digits = match ? match[2] : input.replace(/^#/, "");
  if (!/^\d+$/.test(digits)) throw new Error(`${label} must be an issue number, OWNER/REPOSITORY#N, or GitHub issue URL.`);
  return positiveNumber(digits, label);
}

function issueIsMilestone(issue, config) {
  return labelsOf(issue).has(labelNames(config).milestone);
}

async function fetchIssue(number, repo, run, cache, readIssue = readIssueRecord) {
  if (!cache.has(number)) cache.set(number, await readIssue(run, number, repo));
  return cache.get(number);
}

async function milestoneFor(issue, repo, config, run, cache, readIssue) {
  const visited = new Set();
  let current = issue;
  while (current && !visited.has(Number(current.number))) {
    const number = Number(current.number);
    visited.add(number);
    if (issueIsMilestone(current, config)) return number;
    const parent = Number(current.parent?.number || 0);
    if (!Number.isSafeInteger(parent) || parent < 1) return null;
    current = await fetchIssue(parent, repo, run, cache, readIssue);
  }
  return null;
}

async function ensureTargetNotDescendant(target, issueNumber, repo, run, cache, readIssue) {
  const visited = new Set();
  let current = target;
  while (current && !visited.has(Number(current.number))) {
    const number = Number(current.number);
    if (number === issueNumber) throw new Error(`Target #${number} is inside issue #${issueNumber}; this placement would create a parent cycle.`);
    visited.add(number);
    const parent = Number(current.parent?.number || 0);
    current = Number.isSafeInteger(parent) && parent > 0 ? await fetchIssue(parent, repo, run, cache, readIssue) : null;
  }
}

function markerDetails(issue) {
  const comments = [...(issue.comments || [])].sort((a, b) => String(a.createdAt || "").localeCompare(String(b.createdAt || "")));
  for (let index = comments.length - 1; index >= 0; index -= 1) {
    if (!["OWNER", "MEMBER", "COLLABORATOR"].includes(String(comments[index].authorAssociation || "").toUpperCase())) continue;
    const body = String(comments[index].body || "");
    if (body.split(/\r?\n/, 1)[0].trim() !== "ready-room: approved") continue;
    const scope = body.match(/^scope:\s*(fix|investigate)\s*$/m)?.[1];
    const ref = body.match(/^ref:\s*(.+)\s*$/m)?.[1]?.trim();
    if (scope && ref) return { scope, ref };
  }
  return null;
}

function markerMatches(issue, expected) {
  if (!expected?.scope || !expected?.ref) return true;
  return (issue.comments || []).some((comment) => {
    if (!["OWNER", "MEMBER", "COLLABORATOR"].includes(String(comment.authorAssociation || "").toUpperCase())) return false;
    const body = String(comment.body || "");
    return body.split(/\r?\n/, 1)[0].trim() === "ready-room: approved" &&
      body.match(/^scope:\s*(fix|investigate)\s*$/m)?.[1] === expected.scope &&
      body.match(/^ref:\s*(.+)\s*$/m)?.[1]?.trim() === expected.ref;
  });
}

function sameNumbers(left, right) {
  return [...new Set(left || [])].sort((a, b) => a - b).join(",") === [...new Set(right || [])].sort((a, b) => a - b).join(",");
}

function sameStrings(left, right) {
  return [...new Set(left || [])].sort().join("\0") === [...new Set(right || [])].sort().join("\0");
}

function verifyReadback(issue, action, config) {
  const names = labelNames(config);
  const currentLabels = labelsOf(issue);
  const expected = action.expected || {};
  const readback = { number: action.number, label: true, marker: true, parent: true, children: true };
  if (expected.statusLabel) readback.label = currentLabels.has(expected.statusLabel);
  if (expected.scope && expected.ref) readback.marker = markerMatches(issue, expected);
  if (Object.hasOwn(expected, "parent")) readback.parent = Number(issue.parent?.number || 0) === Number(expected.parent || 0);
  if (expected.keptParent) readback.parent = Number(issue.parent?.number || 0) === Number(expected.keptParent);
  if (expected.removeMembership) {
    readback.label = ![...currentLabels].some((name) => name.startsWith("ready-room:"));
    readback.parent = !issue.parent?.number;
    readback.open = String(issue.state || "").toUpperCase() === "OPEN";
    const otherLabels = [...currentLabels].filter((name) => !name.startsWith("ready-room:")).sort();
    readback.otherLabels = sameStrings(otherLabels, expected.otherLabels || []);
  }
  if (expected.proposed) {
    const otherStatusLabels = [names.approved, names.investigateOnly, names.blockerFix, names.parked, names.declined];
    readback.label = currentLabels.has(names.proposed) && !otherStatusLabels.some((name) => currentLabels.has(name));
  }
  if (expected.children) readback.children = sameNumbers(issue.subIssues || [], expected.children);
  return readback;
}

function safeJson(value) {
  return stripTerminalControls(JSON.stringify(value, null, 2)) + "\n";
}

function human(value, write = (text) => process.stdout.write(text)) {
  write(stripTerminalControls(value));
}

function reportText(report) {
  const lines = [report.dryRun ? "Dry run: no GitHub writes made." : report.failed ? "Membership update stopped." : "Membership update complete."];
  for (const item of report.issues || report.applied || []) {
    const state = item.readback ? (Object.values(item.readback).every(Boolean) ? "verified" : "readback mismatch") : item.status;
    lines.push(`#${item.number}: ${state}${item.reason ? ` - ${item.reason}` : ""}`);
    if (item.readback) lines.push(`  Readback: ${Object.entries(item.readback).filter(([key]) => key !== "number").map(([key, matches]) => `${key} ${matches ? "matches" : "mismatch"}`).join(", ")}.`);
    for (const call of item.calls || []) {
      lines.push(`  ${call.method} ${call.path}`);
      if (call.body !== undefined) lines.push(`  ${JSON.stringify(call.body)}`);
    }
  }
  if (report.failed) lines.push(`Failed: ${report.failed.message || report.failed.error || "unknown failure"}`);
  for (const item of report.notAttempted || []) lines.push(`Not attempted: ${typeof item === "number" ? `issue #${item}` : `${item.method} ${item.path}`}`);
  return lines.join("\n") + "\n";
}

export function previewText(preview) {
  const lines = [`Plan preview for ${preview.project}.`];
  const addList = (title, rows, format = (row) => String(row)) => {
    lines.push(`${title}: ${rows.length ? rows.map(format).join("; ") : "none"}`);
  };
  addList("Undecided issues", preview.undecided, (number) => `#${number}`);
  addList("Already as planned", preview.alreadyPlanned, (number) => `#${number}`);
  addList("Board issues not mentioned", preview.boardUnmentioned, (number) => `#${number}`);
  addList("Missing issues", preview.missing, (number) => `#${number}`);
  addList("Closed issues", preview.closed, (number) => `#${number}`);
  addList("Parent links to keep", preview.keptLinks, (row) => `#${row.issue} keeps #${row.parent} (${row.reason})`);
  addList("Child links to keep", preview.keptChildLinks, (row) => `#${row.child} stays attached to #${row.parent}`);
  addList("Parent conflicts", preview.parentConflicts, (row) => `#${row.issue} has #${row.currentParent}, planned #${row.target}`);
  lines.push("Calls to apply:");
  if (!preview.calls.length) lines.push("  none");
  for (const item of preview.calls) {
    lines.push(`  #${item.issue} (${item.kind}):`);
    if (item.kind === "approved" || item.kind === "investigate-only") {
      lines.push(`    Intended: ${item.statusLabel}; milestone #${item.milestone}; parent #${item.parent}${item.keptParent && item.keptParent !== item.parent ? `; keeping current parent #${item.keptParent}` : ""}.`);
      if (item.scope) lines.push(`    Approval: scope ${item.scope}; ref ${item.ref}.`);
    } else if (item.kind === "proposed") {
      lines.push(`    Intended: ${item.statusLabel}${item.suggestedMilestone ? `; suggested milestone #${item.suggestedMilestone}` : ""}.`);
    } else if (item.kind === "omit") {
      lines.push(`    Intended: remove roadmap membership; reason ${item.reason}.`);
    }
    if (!item.calls.length) lines.push("    already done");
    for (const call of item.calls) {
      lines.push(`    ${call.method} ${call.path}`);
      if (call.body !== undefined) lines.push(`    ${JSON.stringify(call.body)}`);
    }
  }
  if (preview.errors.length) {
    lines.push("Errors:");
    for (const error of preview.errors) lines.push(`  #${error.issue ?? "plan"}: ${error.message}`);
  } else lines.push("Errors: none");
  lines.push(`Undecided count: ${preview.undecided.length}. Use ready-room plan page --project ${preview.project} --file FILE to see the plan on the roadmap page.`);
  return lines.join("\n") + "\n";
}

async function executeActions(actions, { config, run, readIssue = readIssueRecord, dryRun = false } = {}) {
  const reports = [];
  const ran = [];
  for (let index = 0; index < actions.length; index += 1) {
    const action = actions[index];
    if (dryRun) {
      const checked = await executeWrites(action.operations, run, true, { config });
      reports.push({ number: action.number, status: checked.length ? "planned" : "already done", calls: checked, reason: action.reason });
      continue;
    }
    const outcome = await executeWrites(action.operations, run, false, { config });
    ran.push(...outcome.succeeded.map((entry) => entry.call));
    if (outcome.failed) {
      let partialReadback = null;
      let readbackError = null;
      try { partialReadback = verifyReadback(await readIssue(run, action.number, config.repo), action, config); }
      catch (error) { readbackError = error.message; }
      const partial = {
        number: action.number,
        status: "partial",
        calls: outcome.succeeded.map((entry) => entry.call),
        ...(partialReadback ? { readback: partialReadback } : {}),
        ...(readbackError ? { readbackError } : {}),
        reason: action.reason,
      };
      const report = {
        dryRun: false,
        issues: [...reports, partial],
        ran,
        failed: { issue: action.number, ...outcome.failed },
        notAttempted: [...outcome.remaining, ...actions.slice(index + 1).map((item) => item.number)],
      };
      return { status: 1, report };
    }
    let current;
    try { current = await readIssue(run, action.number, config.repo); }
    catch (error) {
      const report = {
        dryRun: false, issues: reports, ran,
        failed: { issue: action.number, stage: "readback", message: error.message },
        notAttempted: actions.slice(index + 1).map((item) => item.number),
      };
      return { status: 1, report };
    }
    const readback = verifyReadback(current, action, config);
    reports.push({ number: action.number, status: action.operations.length ? "applied" : "already done", calls: action.operations, readback, reason: action.reason });
    if (!Object.values(readback).every(Boolean)) {
      const report = {
        dryRun: false, issues: reports, ran,
        failed: { issue: action.number, stage: "readback", message: `Readback did not match the intended label, marker, parent, or child links for issue #${action.number}.`, readback },
        notAttempted: actions.slice(index + 1).map((item) => item.number),
      };
      return { status: 1, report };
    }
  }
  const report = { dryRun, issues: reports, ran, failed: null, notAttempted: [] };
  return { status: 0, report };
}

function emit(report, flags, io) {
  const write = report.failed ? io.writeStderr : io.writeStdout;
  if (flags.json) write(safeJson(report));
  else human(reportText(report), write);
  return report.failed ? 1 : 0;
}

export async function membershipCommand(command, flags, positionals, options = {}) {
  const io = {
    writeStdout: options.writeStdout || process.stdout.write.bind(process.stdout),
    writeStderr: options.writeStderr || process.stderr.write.bind(process.stderr),
  };
  const { config } = loadProject(flags);
  const run = options.run || (async () => { throw new Error("No GitHub runner is configured."); });
  const readIssue = options.readIssue || readIssueRecord;
  const now = options.now || systemClock;
  const cache = new Map();
  const numbers = positionals.map((value) => parseMembershipIssue(value, config.repo));
  if (!numbers.length) throw new Error(`Use ${command} ISSUE... with the required placement options.`);
  if (new Set(numbers).size !== numbers.length) throw new Error("An issue can appear only once in a batch.");
  const names = labelNames(config);
  const actions = [];

  if (command === "add") {
    if (flags["blocker-fix"]) {
      if (flags.milestone || flags.scope || flags.ref || flags.parent) throw new Error("Use --blocker-fix with --blocks N instead of --milestone, --scope, --ref, or --parent.");
      const blocks = parseMembershipIssue(flags.blocks, config.repo, "Issue being blocked");
      const target = await fetchIssue(blocks, config.repo, run, cache, readIssue);
      if (issueIsMilestone(target, config)) throw new Error(`Issue #${blocks} is a milestone issue; blocker fixes must attach to a roadmap item.`);
      const targetMilestone = await milestoneFor(target, config.repo, config, run, cache, readIssue);
      if (!targetMilestone) throw new Error(`Issue #${blocks} is not under a milestone issue.`);
      for (const number of numbers) {
        const issue = await fetchIssue(number, config.repo, run, cache, readIssue);
        if (issueIsMilestone(issue, config)) throw new Error(`Issue #${number} is a milestone issue.`);
        await ensureTargetNotDescendant(target, number, config.repo, run, cache, readIssue);
        const currentMilestone = await milestoneFor(issue, config.repo, config, run, cache, readIssue);
        const plan = planPlacement({
          repo: config.repo, config, issue: { ...issue, milestone: currentMilestone },
          milestone: targetMilestone, parent: { number: blocks }, statusLabel: names.blockerFix,
          currentMilestone, currentParent: issue.parent?.number || null,
        });
        actions.push({ number, operations: plan.operations, expected: {
          statusLabel: names.blockerFix, parent: plan.keptParent || plan.parent, children: issue.subIssues || [],
        } });
      }
    } else {
      if (!flags.milestone || !["fix", "investigate"].includes(flags.scope) || flags.ref === undefined)
        throw new Error("Use add ISSUE... --milestone N --scope fix|investigate --ref TEXT [--parent N].");
      const milestone = parseMembershipIssue(flags.milestone, config.repo, "Milestone");
      const targetMilestoneIssue = await fetchIssue(milestone, config.repo, run, cache, readIssue);
      if (!issueIsMilestone(targetMilestoneIssue, config)) throw new Error(`Issue #${milestone} is not a milestone issue.`);
      const parent = flags.parent ? parseMembershipIssue(flags.parent, config.repo, "Parent") : milestone;
      const parentIssue = parent === milestone ? targetMilestoneIssue : await fetchIssue(parent, config.repo, run, cache, readIssue);
      const parentMilestone = parent === milestone ? milestone : await milestoneFor(parentIssue, config.repo, config, run, cache, readIssue);
      if (parent !== milestone && parentMilestone !== milestone) throw new Error(`Parent #${parent} is not inside milestone #${milestone}.`);
      for (const number of numbers) {
        const live = await fetchIssue(number, config.repo, run, cache, readIssue);
        if (issueIsMilestone(live, config)) throw new Error(`Issue #${number} is a milestone issue.`);
        await ensureTargetNotDescendant(parentIssue, number, config.repo, run, cache, readIssue);
        const currentMilestone = await milestoneFor(live, config.repo, config, run, cache, readIssue);
        const plan = addIssue({
          repo: config.repo, config, issue: { ...live, milestone: currentMilestone }, milestone,
          ...(parent === milestone ? {} : { parent: { number: parent } }),
          currentMilestone, scope: flags.scope, ref: flags.ref, on: dateInTimeZone(now, config.timeZone), now,
        });
        const expectedParent = plan.placement.keptParent || plan.placement.parent;
        actions.push({
          number, operations: plan.operations,
          expected: { statusLabel: plan.placement.statusLabel, scope: flags.scope, ref: String(flags.ref).replace(/[\r\n]+/g, " ").trim(), parent: expectedParent, children: live.subIssues || [] },
          reason: plan.placement.keptParent ? `Kept existing parent #${plan.placement.keptParent} inside milestone #${milestone}; no re-attachment was needed.` : undefined,
        });
      }
    }
  } else if (command === "move") {
    const targetFlags = Number(Boolean(flags.milestone)) + Number(Boolean(flags.parent));
    if (targetFlags !== 1) throw new Error("Use move ISSUE --milestone N or move ISSUE --parent N.");
    const requestedTarget = parseMembershipIssue(flags.parent || flags.milestone, config.repo, flags.parent ? "Parent" : "Milestone");
    const target = await fetchIssue(requestedTarget, config.repo, run, cache, readIssue);
    const targetIsMilestone = issueIsMilestone(target, config);
    const targetMilestone = targetIsMilestone ? requestedTarget : await milestoneFor(target, config.repo, config, run, cache, readIssue);
    if (!targetMilestone) throw new Error(`Target #${requestedTarget} is not inside a milestone issue.`);
    if (flags.milestone && !targetIsMilestone) throw new Error(`Issue #${requestedTarget} is not a milestone issue.`);
    for (const number of numbers) {
      const live = await fetchIssue(number, config.repo, run, cache, readIssue);
      if (issueIsMilestone(live, config)) throw new Error(`Issue #${number} is a milestone issue and cannot be moved.`);
      await ensureTargetNotDescendant(target, number, config.repo, run, cache, readIssue);
      const currentLabels = labelsOf(live);
      const status = currentLabels.has(names.approved) ? "approved" : currentLabels.has(names.investigateOnly) ? "investigate_only" : null;
      if (!status) throw new Error(`Issue #${number} needs an approved or investigate-only label before it can be moved.`);
      const marker = markerDetails(live);
      if (!marker) throw new Error(`Issue #${number} has no approval marker with a scope and reference to preserve.`);
      const currentMilestone = await milestoneFor(live, config.repo, config, run, cache, readIssue);
      const currentParent = Number(live.parent?.number || 0) || null;
      const parent = flags.parent ? { number: requestedTarget } : undefined;
      const plan = planPlacement({
        repo: config.repo, config, issue: { ...live, milestone: currentMilestone }, milestone: targetMilestone,
        ...(parent ? { parent } : {}), scope: marker.scope, ref: marker.ref,
        currentMilestone, currentParent, replaceParent: Boolean(currentParent && currentParent !== (parent?.number || requestedTarget)),
        on: dateInTimeZone(now, config.timeZone), now,
      });
      actions.push({ number, operations: plan.operations, expected: {
        statusLabel: status === "approved" ? names.approved : names.investigateOnly,
        scope: marker.scope, ref: marker.ref, parent: plan.keptParent || plan.parent, children: live.subIssues || [],
      } });
    }
  } else if (command === "remove") {
    for (const number of numbers) {
      const live = await fetchIssue(number, config.repo, run, cache, readIssue);
      if (issueIsMilestone(live, config)) throw new Error(`Issue #${number} is a milestone issue and cannot be removed.`);
      const plan = planRemoval({ repo: config.repo, config, issue: live });
      actions.push({ number, operations: plan.operations, expected: {
        removeMembership: true, otherLabels: [...labelsOf(live)].filter((name) => !name.startsWith("ready-room:")).sort(),
        children: live.subIssues || [],
      } });
    }
  } else throw new Error(`Unknown membership command ${command}.`);

  if (!flags["dry-run"]) assertWritable(config);
  const result = await executeActions(actions, {
    config, run, readIssue, dryRun: flags["dry-run"],
  });
  return emit(result.report, flags, io);
}

function planFile(flags, mode) {
  const source = mode === "start" ? flags.out : flags.file;
  if (!source) throw new Error(mode === "start" ? "Use plan start --project NAME --out FILE." : `Use plan ${mode} --project NAME --file FILE.`);
  const file = path.resolve(source);
  outsideGit(path.dirname(file));
  return file;
}

export async function membershipPlanCommand(action, flags, options = {}) {
  const io = {
    writeStdout: options.writeStdout || process.stdout.write.bind(process.stdout),
    writeStderr: options.writeStderr || process.stderr.write.bind(process.stderr),
  };
  const run = options.run || (async () => { throw new Error("No GitHub runner is configured."); });
  if (action === "start") {
    const { config } = loadProject(flags);
    const file = planFile(flags, action);
    const liveProject = options.readProject || readProject;
    const raw = await liveProject(config, run, { includeBoardIssues: true });
    const plan = createStartingPlan(raw, config);
    atomicWrite(file, JSON.stringify(plan, null, 2) + "\n");
    const result = { path: file, rows: plan.issues.length, undecided: plan.issues.map((row) => row.number) };
    if (flags.json) io.writeStdout(safeJson(result));
    else human(`Wrote ${plan.issues.length} undecided rows to ${file}.\n`, io.writeStdout);
    return 0;
  }
  const prepared = await prepareMembershipPlan(flags, options);
  const { config, plan, raw, preview, actions } = prepared;
  if (action === "preview") {
    if (flags.json) io.writeStdout(safeJson(preview));
    else human(previewText(preview), io.writeStdout);
    return preview.errors.length ? 1 : 0;
  }
  if (action !== "apply") throw new Error("Use plan start, plan preview, or plan apply.");
  assertWritable(config);
  if (preview.errors.length) {
    const notAttempted = [...plan.issues.filter((row) => row.decision).map((row) => row.number), ...plan.omitted.map((row) => row.number)];
    const report = { ...preview, dryRun: false, applied: [], failed: { stage: "preview", message: `${preview.errors.length} preview error(s); no writes were made.` }, notAttempted };
    if (flags.json) io.writeStdout(safeJson(report));
    else human(`${reportText(report)}${preview.errors.map((error) => `Error: ${error.message}\n`).join("")}`, io.writeStderr);
    return 1;
  }
  const applied = await executeActions(actions, { config, run, readIssue: options.readIssue || readIssueRecord });
  const report = { ...preview, dryRun: false, applied: applied.report.issues, ran: applied.report.ran, failed: applied.report.failed, notAttempted: applied.report.notAttempted };
  if (flags.json) (report.failed ? io.writeStderr : io.writeStdout)(safeJson(report));
  else human(reportText(report), report.failed ? io.writeStderr : io.writeStdout);
  return applied.status;
}

export async function prepareMembershipPlan(flags = {}, options = {}) {
  const { directory, config } = loadProject(flags);
  const run = options.run || (async () => { throw new Error("No GitHub runner is configured."); });
  const liveProject = options.readProject || readProject;
  const file = planFile(flags, "preview");
  let source;
  try { source = fs.readFileSync(file, "utf8"); }
  catch (error) { throw new Error(`Could not read plan file ${file}: ${error.message}`); }
  const plan = parseMembershipPlan(source, config);
  const previousSnapshot = readJson(path.join(directory, "snapshot.json"));
  const raw = await liveProject(config, run, {
    boardFieldIds: previousSnapshot?.board?.fieldIdsByProject || {},
    includeBoardIssues: true,
    includeIssueNumbers: [...plan.issues, ...plan.omitted].map((row) => row.number),
    includeTreeRoots: plan.issues.filter((row) => ["approved", "investigate-only"].includes(row.decision?.kind)).map((row) => row.number),
  });
  const { preview, actions } = previewMembershipPlan(plan, raw, config, { now: options.now || systemClock });
  return { directory, config, file, plan, raw, preview, actions };
}
