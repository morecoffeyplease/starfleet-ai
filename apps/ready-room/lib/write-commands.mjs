import fs from "node:fs";
import path from "node:path";
import { addBlockerFix, addIssue, baselineMilestone, proposeIssue, splitIssue } from "./decisions.mjs";
import { assertWritable, executeWrites, readIssueForWrite } from "./write.mjs";
import { projectHome, readJson, stateRoot, validateConfig } from "./store.mjs";
import { stripTerminalControls } from "./terminal.mjs";
import { systemClock } from "./clock.mjs";
import { dateInTimeZone } from "./clock.mjs";

function loadProject(flags) {
  if (!flags.project) throw new Error("Use --project NAME.");
  const directory = projectHome(stateRoot(flags), flags.project);
  const config = readJson(path.join(directory, "config.json"));
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const validation = validateConfig(config);
  if (!validation.valid) throw new Error(validation.message);
  assertWritable(config);
  return { directory, config, snapshot: readJson(path.join(directory, "snapshot.json")) };
}

export function parseIssueReference(value, configuredRepo, label = "Issue") {
  if (typeof value !== "string" || !value.trim()) throw new Error(`${label} is required.`);
  const input = value.trim();
  let repo = configuredRepo;
  let match = input.match(/^([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)#(\d+)$/);
  if (!match) match = input.match(/^https?:\/\/github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/issues\/(\d+)\/?$/i);
  if (match) {
    repo = match[1];
    if (repo.toLowerCase() !== configuredRepo.toLowerCase())
      throw new Error(`${label} is in ${repo}, not the configured repository ${configuredRepo}.`);
    const number = Number(match[2]);
    if (!Number.isSafeInteger(number) || number < 1) throw new Error(`${label} must be a positive issue number.`);
    return number;
  }
  match = input.match(/^#?(\d+)$/);
  if (!match) throw new Error(`${label} must be an issue number, OWNER/REPOSITORY#N, or GitHub issue URL.`);
  const number = Number(match[1]);
  if (!Number.isSafeInteger(number) || number < 1) throw new Error(`${label} must be a positive issue number.`);
  return number;
}

function snapshotItem(snapshot, number) {
  return snapshot?.items?.find((item) => item.number === number) || null;
}

function snapshotMilestone(snapshot, number) {
  return snapshot?.milestones?.find((item) => item.number === number) || null;
}

function parseEntries(value) {
  if (typeof value !== "string" || !value.trim()) throw new Error("Use --entries with comma-separated entry ids.");
  const parts = value.split(",").map((part) => part.trim());
  if (parts.some((part) => !/^\d+$/.test(part))) throw new Error("Entry ids must be comma-separated non-negative integers.");
  const ids = [...new Set(parts.map(Number))];
  if (ids.some((id) => !Number.isSafeInteger(id) || id < 0)) throw new Error("Entry ids must be non-negative integers.");
  return ids;
}

function labelsOf(issue) {
  return new Set((issue?.labels || []).map((value) => typeof value === "string" ? value : value.name));
}

function configuredLabel(config, key, fallback) {
  const configured = config.labelNames ?? config.labels;
  const keys = ["milestone", "gate", "workstream", "stretch", "onHold", "approved", "investigateOnly", "blockerFix", "proposed", "parked", "declined"];
  const value = Array.isArray(configured) ? configured[keys.indexOf(key)] : configured?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : fallback;
}

function parentEntries(body) {
  const entries = [];
  for (const line of String(body || "").split(/\r?\n/)) {
    const match = line.match(/^\s*- \[([ xX])\] (\d+)\. (.+)$/);
    if (!match || /^~~.*~~$/.test(match[3].trim())) continue;
    entries.push({ id: Number(match[2]), text: match[3].trim(), checked: match[1].toLowerCase() === "x" });
  }
  return entries;
}

async function currentMilestone(repo, issue, config, snapshot, run) {
  const milestoneLabel = configuredLabel(config, "milestone", "ready-room:milestone");
  const visited = new Set();
  let current = issue;
  for (let depth = 0; current && depth < 20; depth++) {
    if (visited.has(Number(current.number))) break;
    visited.add(Number(current.number));
    if (labelsOf(current).has(milestoneLabel)) return Number(current.number);
    const parent = Number(current.parent?.number);
    if (!Number.isSafeInteger(parent) || parent < 1) break;
    current = await readIssueForWrite(repo, parent, run);
  }
  return snapshot?.items?.find((item) => item.number === Number(issue.number))?.milestone ?? null;
}

async function preflight(command, flags, positionals, config, snapshot, run) {
  const repo = config.repo;
  if (command === "add") {
    const number = parseIssueReference(positionals[0], repo);
    const target = await readIssueForWrite(repo, number, run);
    if (flags["blocker-fix"]) {
      await readIssueForWrite(repo, parseIssueReference(flags.blocks, repo, "Issue being blocked"), run);
      return { issue: { ...target, repo } };
    }
    const milestone = parseIssueReference(flags.milestone, repo, "Milestone");
    const approved = labelsOf(target).has(configuredLabel(config, "approved", "ready-room:approved"));
    const underMilestone = await currentMilestone(repo, target, config, snapshot, run);
    if (approved && underMilestone === milestone)
      throw new Error(`Issue #${number} is already approved under milestone #${milestone}.`);
    return { issue: { ...target, repo, approval: approved ? "approved" : null, milestone: underMilestone } };
  }
  if (command === "split") {
    const parent = await readIssueForWrite(repo, parseIssueReference(positionals[0], repo, "Parent issue"), run);
    const child = await readIssueForWrite(repo, parseIssueReference(flags.into, repo, "Child issue"), run);
    return { parent, child, parentEntries: parentEntries(parent.body) };
  }
  if (command === "propose") {
    const issue = await readIssueForWrite(repo, parseIssueReference(positionals[0], repo), run);
    return { issue };
  }
  if (command === "baseline") {
    const issue = await readIssueForWrite(repo, parseIssueReference(positionals[0], repo, "Milestone"), run);
    return { issue };
  }
  return {};
}

function openingMessage(flags, positionals, io) {
  if (flags.message !== undefined) return flags.message;
  if (positionals.includes("-")) return io.stdin?.() ?? "";
  return "";
}

function makePlan(command, flags, positionals, context, io) {
  const { config, snapshot } = context;
  const repo = config.repo;
  if (command === "add") {
    const number = parseIssueReference(positionals[0], repo);
    const issue = { number, repo, ...snapshotItem(snapshot, number), ...(context.preflight?.issue || {}) };
    if (flags["blocker-fix"]) {
      if (flags.milestone || flags.scope || flags.ref || flags.parent) throw new Error("Use --blocker-fix with --blocks N instead of --milestone, --scope, --ref, or --parent.");
      const blocks = parseIssueReference(flags.blocks, repo, "Issue being blocked");
      return addBlockerFix({ repo, config, issue, blocks: { number: blocks, repo } });
    }
    if (!flags.milestone || !flags.scope || flags.ref === undefined) throw new Error("Use add ISSUE --milestone N --scope fix|investigate --ref TEXT [--parent N].");
    const milestone = parseIssueReference(flags.milestone, repo, "Milestone");
    const parent = flags.parent ? { number: parseIssueReference(flags.parent, repo, "Parent issue"), repo } : undefined;
    return addIssue({ repo, config, issue, milestone, scope: flags.scope, ref: flags.ref, parent, now: context.now });
  }
  if (command === "split") {
    const parentNumber = parseIssueReference(positionals[0], repo, "Parent issue");
    const childNumber = parseIssueReference(flags.into, repo, "Child issue");
    const parentItem = snapshotItem(snapshot, parentNumber);
    if (!parentItem && !context.preflight?.parentEntries) throw new Error(`Parent issue #${parentNumber} is not present in the saved snapshot.`);
    const entries = parseEntries(flags.entries);
    return splitIssue({
      repo, config,
      parent: { number: parentNumber, repo, ...(context.preflight?.parent || {}) },
      child: { number: childNumber, repo, ...(context.preflight?.child || {}) },
      entries,
      parentEntries: context.preflight?.parentEntries || parentItem?.entries,
    });
  }
  if (command === "propose") {
    const number = parseIssueReference(positionals[0], repo);
    const suggest = parseIssueReference(flags.suggest, repo, "Suggested milestone");
    return proposeIssue({ repo, config, issue: { number, repo, ...(context.preflight?.issue || {}) }, suggest, openingMessage: openingMessage(flags, positionals, io) });
  }
  if (command === "baseline") {
    const number = parseIssueReference(positionals[0], repo, "Milestone");
    const milestone = snapshotMilestone(snapshot, number);
    if (!milestone) throw new Error(`Issue #${number} is not present as a milestone in the saved snapshot.`);
    return baselineMilestone({ repo, config, issue: { number, repo, ...(context.preflight?.issue || {}) }, labels: context.preflight?.issue?.labels || [configuredLabel(config, "milestone", "ready-room:milestone")], total: milestone.total, now: context.now, on: dateInTimeZone(context.now || systemClock, config.timeZone) });
  }
  throw new Error(`Unknown write command: ${command}.`);
}

function printable(value) {
  return JSON.stringify(value, (key, entry) => {
    if (entry && typeof entry === "object" && Object.keys(entry).length === 1 && Number.isSafeInteger(entry.issueNumber))
      return `<database id from issue #${entry.issueNumber}>`;
    return entry;
  }, 2);
}

function printCall(call, write) {
  write(stripTerminalControls(`${call.method} ${call.path}\n`));
  if (call.body !== undefined) write(stripTerminalControls(`${printable(call.body)}\n`));
}

export async function runWriteCommand(command, flags, positionals, options = {}) {
  const io = { stdin: options.stdin || (() => fs.readFileSync(0, "utf8")) };
  const writeStdout = options.writeStdout || process.stdout.write.bind(process.stdout);
  const writeStderr = options.writeStderr || process.stderr.write.bind(process.stderr);
  const human = (text, write = writeStdout) => write(stripTerminalControls(text));
  const { config, snapshot } = loadProject(flags);
  const live = flags["dry-run"] ? {} : await preflight(command, flags, positionals, config, snapshot, options.run);
  const plan = makePlan(command, flags, positionals, { config, snapshot, preflight: live, now: options.now || systemClock }, io);
  if (flags["dry-run"]) {
    const calls = await executeWrites(plan.operations, options.run || (async () => { throw new Error("Dry-run attempted to call GitHub."); }), true, { config });
    if (flags.json) {
      writeStdout(JSON.stringify({
        dryRun: true,
        calls,
        ...(plan.markerComment ? { markerComment: plan.markerComment } : {}),
        ...(plan.openingMessage !== undefined ? { openingMessage: plan.openingMessage } : {}),
        ...(plan.bodyEdit ? { bodyEdit: plan.bodyEdit } : {}),
      }, null, 2) + "\n");
    } else {
      human("Dry run: no GitHub writes made.\n");
      for (const call of calls) printCall(call, writeStdout);
      if (plan.markerComment) human(`Marker comment:\n${plan.markerComment}\n`);
      if (plan.openingMessage !== undefined) human(`Opening message to store:\n${plan.openingMessage}\n`);
      if (plan.bodyEdit) {
        human(`Body edit for parent #${plan.bodyEdit.parent}:\n`);
        for (const line of plan.bodyEdit.lines) human(`${line}\n`);
      }
    }
    return 0;
  }
  const outcome = await executeWrites(plan.operations, options.run, false, {
    config,
    onSuccess: (call, result) => {
      const write = flags.json ? writeStderr : writeStdout;
      human(`${call.method === "GET" ? "Read" : "Completed"} ${call.method} ${call.path}${result.tolerated ? ` (${result.tolerated})` : ""}.\n`, write);
    },
  });
  if (flags.json) {
    writeStdout(JSON.stringify({
      dryRun: false,
      calls: outcome.succeeded.map((item) => item.call),
      failed: outcome.failed,
      remaining: outcome.remaining,
      ...(plan.markerComment ? { markerComment: plan.markerComment } : {}),
      ...(plan.openingMessage !== undefined ? { openingMessage: plan.openingMessage } : {}),
      ...(plan.bodyEdit ? { bodyEdit: plan.bodyEdit } : {}),
    }, null, 2) + "\n");
  }
  if (outcome.failed) {
    human(`Write stopped after ${outcome.succeeded.length} successful call${outcome.succeeded.length === 1 ? "" : "s"}.\n`, writeStderr);
    human(`Failed: ${outcome.failed.call.method} ${outcome.failed.call.path} (${outcome.failed.error})\n`, writeStderr);
    if (!flags.json) {
      for (const call of outcome.remaining) human(`Not run: ${call.method} ${call.path}\n`, writeStderr);
    }
    return 1;
  }
  if (flags.json) return 0;
  if (plan.markerComment) human(`Marker comment:\n${plan.markerComment}\n`);
  if (plan.openingMessage !== undefined) human(`Opening message to store:\n${plan.openingMessage}\n`);
  if (plan.bodyEdit) {
    human(`Body edit for parent #${plan.bodyEdit.parent}:\n`);
    for (const line of plan.bodyEdit.lines) human(`${line}\n`);
  }
  return 0;
}
