#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { spawnSync, execFileSync } from "node:child_process";
import { parseArgs } from "node:util";
import { fileURLToPath } from "node:url";
import { readFailureDetails, readProject } from "../lib/github.mjs";
import { deriveProject, checkGaps, nextDispatchItem } from "../lib/derive.mjs";
import { parseStrategyText, readStrategy, strategyFileContents } from "../lib/strategy.mjs";
import { atomicWrite, clearSnapshotFailure, outsideGit, projectHome, readJson, saveSnapshot, saveSnapshotFailure, starterConfig, stateRoot, validateConfig } from "../lib/store.mjs";
import { executeConversationCommand } from "../lib/conversation-commands.mjs";
import { runWriteCommand } from "../lib/write-commands.mjs";
import { membershipCommand, membershipPlanCommand, prepareMembershipPlan, previewText } from "../lib/membership-commands.mjs";
import { applyMembershipPlan } from "../lib/membership-plan.mjs";
import { carryOutDecisionRequest, listDecisionRequests, recordMaintainerOutcome } from "../lib/decision-commands.mjs";
import { readDecisionRequests } from "../lib/decision-requests.mjs";
import { writeHuman } from "../lib/terminal.mjs";
import { serveCommand, servePlanPageCommand } from "../lib/serve.mjs";
import { pdfCommand, resolveBrowser } from "../lib/pdf.mjs";
import { clockDate, clockTimestamp, systemClock } from "../lib/clock.mjs";

export const COMMAND_TABLE = Object.freeze([
  { name: "guide", usage: "guide --print", description: "Print the setup guide without reading state." },
  { name: "doctor", usage: "doctor [--project NAME] [--json]", description: "Inspect the installation and local project state without changing it." },
  { name: "init", usage: "init --project NAME --repo OWNER/REPOSITORY", description: "Create a starter local project configuration." },
  { name: "snapshot", usage: "snapshot --project NAME", description: "Read GitHub and save a derived snapshot." },
  { name: "check", usage: "check --project NAME [--json]", description: "Read GitHub and print contract gaps without writing state." },
  { name: "show", usage: "show --project NAME [milestone N | item N | queue | strategy | unplaced] [--json]", description: "Read the saved snapshot in plain text or JSON." },
  { name: "note", usage: "note ISSUE --project NAME --next TEXT [--blocked TEXT]", description: "Save a maintainer note for an issue." },
  { name: "briefing", usage: "briefing set|render --project NAME", description: "Save briefing sections or render the current briefing." },
  { name: "queue", usage: "queue move|confirm --project NAME", description: "Move queue items or confirm their proposed places." },
  { name: "next", usage: "next --project NAME [--lane NAME]", description: "Find the next unblocked queue item for a lane." },
  { name: "strategy", usage: "strategy show|path|set --project NAME [--file FILE --approved-by NAME]", description: "Read or update the prioritization strategy." },
  { name: "inbox", usage: "inbox --project NAME [--json]", description: "Print sent operator messages and mark their threads seen." },
  { name: "reply", usage: "reply THREAD - [--json]", description: "Add a maintainer reply from standard input." },
  { name: "threads", usage: "threads --project NAME [--status STATE] [--json]", description: "List project conversations." },
  { name: "decisions", usage: "decisions --project NAME [--json]", description: "List waiting operator decision requests for the roadmap maintainer." },
  { name: "decide", usage: "decide ID --project NAME [--dry-run] [--json] | --fail REASON", description: "Carry out or decline one waiting decision request." },
  { name: "approve", usage: "approve ISSUE --milestone N --project NAME [--dry-run] [--json]", description: "Approve a proposal into a milestone after its conversation." },
  { name: "park", usage: "park ISSUE --until N|planning --project NAME [--dry-run] [--json]", description: "Park a proposal until a milestone or the next planning." },
  { name: "decline", usage: "decline ISSUE --project NAME [--dry-run] [--json]", description: "Mark a proposal as not for this roadmap." },
  { name: "bring-back", usage: "bring-back ISSUE --project NAME [--dry-run] [--json]", description: "Bring a parked item back as a proposal." },
  { name: "add", usage: "add ISSUE... [--milestone N --scope fix|investigate --ref TEXT [--parent N] | --blocker-fix --blocks N] --project NAME [--dry-run] [--json]", description: "Register one or more approved issues in GitHub." },
  { name: "move", usage: "move ISSUE... (--milestone N | --parent N) --project NAME [--dry-run] [--json]", description: "Move roadmap items while keeping their own sub-issues attached." },
  { name: "remove", usage: "remove ISSUE... --project NAME [--dry-run] [--json]", description: "Remove roadmap membership while leaving issues open." },
  { name: "plan", usage: "plan start --project NAME --out FILE [--json] | plan preview|apply --project NAME --file FILE [--json] | plan page --project NAME --file FILE [--port N] [--json]", description: "Create, preview, display, or apply a reviewed membership plan." },
  { name: "split", usage: "split PARENT --into CHILD --entries N,N [--dry-run] [--json]", description: "Register a split issue and print the parent body edit." },
  { name: "propose", usage: "propose ISSUE --suggest MILESTONE [--message TEXT | -] [--dry-run] [--json]", description: "Label an issue proposed and return an opening message for the caller." },
  { name: "baseline", usage: "baseline MILESTONE [--dry-run] [--json]", description: "Write the milestone's current entry baseline marker." },
  { name: "serve", usage: "serve --project NAME [--port N]", description: "Serve the saved roadmap page on this computer." },
  { name: "pdf", usage: "pdf --project NAME [--out FILE] [--browser PATH] [--json]", description: "Export the saved roadmap page as a local PDF." },
]);

const HELP = `Ready Room - a local GitHub roadmap reader\n\n${COMMAND_TABLE.map((command) => `${command.usage.padEnd(64)} ${command.description}`).join("\n")}\n\nOptions include --state DIR, --project NAME, --repo OWNER/REPOSITORY, --port N, --out FILE, --browser PATH, --next TEXT, --blocked TEXT, --progress TEXT, --focus TEXT, --scope TEXT, --before ISSUE, --after ISSUE, --first, --last, --reason TEXT, --fail REASON, --lane NAME, --file FILE, --approved-by NAME, --milestone N, --ref TEXT, --parent N, --blocks N, --into N, --entries N,N, --suggest N, --message TEXT, --status STATE, --dry-run, --json, and --help.\nState is local and must remain outside Git repositories.\n`;

function parse(argv) {
  const { values, positionals } = parseArgs({
    args: argv,
    allowPositionals: true,
    strict: true,
    options: {
      state: { type: "string" }, project: { type: "string" }, repo: { type: "string" },
      port: { type: "string" }, out: { type: "string" }, browser: { type: "string" },
      json: { type: "boolean" }, print: { type: "boolean" }, help: { type: "boolean" },
      next: { type: "string" }, blocked: { type: "string" }, progress: { type: "string" }, focus: { type: "string" }, scope: { type: "string" },
      before: { type: "string" }, after: { type: "string" }, first: { type: "boolean" }, last: { type: "boolean" }, reason: { type: "string" },
      lane: { type: "string" }, file: { type: "string" }, "approved-by": { type: "string" },
      status: { type: "string" }, "dry-run": { type: "boolean" }, milestone: { type: "string" }, until: { type: "string" }, ref: { type: "string" },
      parent: { type: "string" }, "blocker-fix": { type: "boolean" }, blocks: { type: "string" }, into: { type: "string" },
      entries: { type: "string" }, suggest: { type: "string" }, message: { type: "string" },
      fail: { type: "string" },
    },
  });
  return { values, positionals };
}

function printJson(value, write = (text) => process.stdout.write(text)) {
  write(JSON.stringify(value, null, 2) + "\n");
}

function locateProject(flags, allowSingle = false) {
  const root = stateRoot(flags);
  let project = flags.project;
  if (!project && allowSingle) {
    let projects = [];
    try { projects = fs.readdirSync(root, { withFileTypes: true }).filter((entry) => entry.isDirectory()).map((entry) => entry.name); }
    catch (error) { if (error.code !== "ENOENT") throw error; }
    if (projects.length === 1) project = projects[0];
    else if (projects.length > 1) throw new Error("Several projects have local state; pass --project NAME.");
  }
  if (!project) throw new Error("Use --project NAME.");
  const directory = projectHome(root, project);
  return { root, directory, project, configFile: path.join(directory, "config.json") };
}

function stateFile(location, name) {
  return path.join(location.directory, name);
}

function writeJsonState(directory, name, value) {
  outsideGit(directory);
  atomicWrite(path.join(directory, name), JSON.stringify(value, null, 2) + "\n");
}

function requireIssueNumber(value, label = "issue") {
  const number = Number(value);
  if (!Number.isInteger(number) || number <= 0) throw new Error(`Use a positive ${label} number.`);
  return number;
}

function ageHours(timestamp, now = systemClock) {
  const parsed = Date.parse(timestamp || "");
  return Number.isFinite(parsed) ? Math.max(0, Math.round((clockDate(now).getTime() - parsed) / 3600000 * 10) / 10) : null;
}

function snapshotStrategy(snapshot) {
  if (!snapshot.strategy) throw new Error("The saved snapshot has no prioritization strategy.");
  return snapshot.strategy;
}

function renderStrategy(strategy) {
  const lines = ["Prioritization strategy", "Goals in priority order:"];
  strategy.ranking.forEach((lane, index) => lines.push(`${index + 1}. ${lane}`));
  lines.push("Direction:", strategy.direction || "Not written");
  if (strategy.updatedAt) lines.push(`Updated: ${strategy.updatedAt}${strategy.approvedBy ? `; approved by ${strategy.approvedBy}` : ""}`);
  return lines.join("\n");
}

function renderQueue(snapshot) {
  const sections = [
    ["todo", "To do"],
    ...(snapshot.board?.priorityConfigured ? [["unranked", "Unranked"]] : []),
    ["inProgress", "In progress"],
    ["done", "Done in the last 24 hours"],
  ];
  const lines = [];
  for (const [key, title] of sections) {
    lines.push(`${title}:`);
    for (const row of snapshot.queue[key] || []) {
      const number = typeof row === "number" ? row : row.number;
      const item = snapshot.items.find((candidate) => candidate.number === number);
      const milestone = snapshot.milestones.find((candidate) => candidate.number === item?.milestone);
      const description = item ? `#${number} ${item.title} (${milestone?.title || `milestone #${item.milestone}`})` : `#${number}`;
      if (key === "todo" && typeof row === "object") {
        const state = [row.proposed ? "Proposed" : "", row.moved ? "Moved" : ""].filter(Boolean).join(", ");
        const tie = (snapshot.queue.priorityTies || []).some((group) => group.items.includes(number));
        lines.push(`  ${description} - ${row.reason}${tie ? " [shared priority]" : ""}${state ? ` [${state}]` : ""}`);
      } else lines.push(`  ${description}`);
    }
    if (key === "todo") for (const tie of snapshot.queue.priorityTies || [])
      lines.push(`  Shared priority ${tie.priority}: ${tie.items.map((number) => `#${number}`).join(", ")}; no order is chosen between them.`);
  }
  return lines.join("\n");
}

function renderBriefing(snapshot, briefing) {
  const attention = [];
  for (const ask of snapshot.asks.filter((item) => item.awaiting))
    attention.push(`- Ask: ${ask.title}${ask.question ? ` - ${ask.question}` : ""}`);
  for (const number of snapshot.dispatch?.decisions || []) {
    const item = snapshot.items.find((candidate) => candidate.number === number);
    if (item) attention.push(`- Board decision: #${item.number} ${item.title}`);
  }
  for (const [signal, rows] of Object.entries(snapshot.watch || {})) for (const row of rows) {
    const reference = row.number ? `#${row.number} ${row.title}` : row.name || "";
    attention.push(`- ${signal}: ${reference}${row.nextStep ? ` - ${row.nextStep}` : ""}`);
  }
  for (const gap of snapshot.gaps || []) attention.push(`- ${gap.code}: ${gap.ref} - ${gap.message}`);
  const lines = [
    `# ${snapshot.project} briefing`,
    "",
    "## Progress",
    briefing.progress,
    "",
    "## Focus",
    briefing.focus,
    "",
    "## Needs your attention",
    attention.length ? attention.join("\n") : "Nothing needs your attention.",
    "",
    "## Scope changes",
    briefing.scope,
    "",
    "## Lanes",
  ];
  for (const lane of snapshot.lanes || []) {
    const item = snapshot.items.find((candidate) => candidate.number === lane.item);
    lines.push(`- ${lane.name}: ${lane.pill}${item ? ` (#${item.number} ${item.title})` : ""}`);
  }
  return lines.join("\n");
}

function loadConfig(flags) {
  const location = locateProject(flags);
  const config = readJson(location.configFile);
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const result = validateConfig(config);
  if (!result.valid) throw new Error(result.message);
  return { ...location, config };
}

function optionalConfig(location) {
  const config = readJson(location.configFile);
  if (!config) return null;
  const result = validateConfig(config);
  if (!result.valid) throw new Error(result.message);
  return config;
}

function ghRun(command, args, options) {
  return execFileSync(command, args, { ...options, encoding: "utf8" });
}

function askData(config) {
  if (!config.asks?.command) return [];
  const [command, ...args] = config.asks.command;
  if (!command || !Array.isArray(config.asks.command)) throw new Error("asks.command must be a non-empty command array.");
  const output = execFileSync(command, args, { encoding: "utf8", timeout: 30000, maxBuffer: 8 * 1024 * 1024 });
  try {
    const parsed = JSON.parse(output);
    return Array.isArray(parsed) ? parsed : parsed.asks || [];
  } catch (error) {
    throw new Error(`The configured asks command did not return JSON: ${error.message}`);
  }
}

function deriveSnapshot(location, config, raw, now = systemClock) {
  raw.asks = askData(config);
  raw.notes = { ...(raw.notes || {}), ...(readJson(path.join(location.directory, "notes.json")) || {}) };
  const strategyFile = path.join(location.directory, "prioritization-strategy.md");
  const strategy = readStrategy(strategyFile);
  return deriveProject(raw, config, {
    queueState: readJson(path.join(location.directory, "queue.json")),
    strategy,
    briefingSnapshot: readJson(path.join(location.directory, "snapshot.briefing.json")),
    now,
  });
}

async function freshSnapshot(location, config, run = ghRun, now = systemClock, liveProject = readProject) {
  const previous = readJson(stateFile(location, "snapshot.json"));
  const raw = await liveProject(config, run, { boardFieldIds: previous?.board?.fieldIdsByProject || {} });
  return deriveSnapshot(location, config, raw, now);
}

function commandExists(command, pathValue = process.env.PATH || "") {
  if (typeof command !== "string" || !command) return null;
  if (path.isAbsolute(command)) {
    try { fs.accessSync(command, fs.constants.X_OK); return fs.statSync(command).isFile() ? command : null; }
    catch { return null; }
  }
  for (const directory of pathValue.split(path.delimiter)) {
    const candidate = path.join(directory || ".", command);
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      if (fs.statSync(candidate).isFile()) return candidate;
    } catch {}
  }
  return null;
}

function doctor(flags, dependencies = {}) {
  const checks = [];
  checks.push({ name: "installation", status: "ready", detail: "The Ready Room command is running.", next: "none" });
  const gh = commandExists("gh", dependencies.env?.PATH);
  let ghStatus = "unknown", ghDetail = "GitHub CLI is not available on PATH.", ghNext = "Install GitHub CLI and complete gh auth login.";
  if (gh) {
    const result = spawnSync(gh, ["auth", "status"], { encoding: "utf8", timeout: 10000, stdio: ["ignore", "pipe", "pipe"] });
    ghStatus = result.status === 0 ? "ready" : "unknown";
    ghDetail = result.status === 0 ? "A GitHub CLI login is configured." : "GitHub CLI login could not be confirmed.";
    ghNext = result.status === 0 ? "none" : "Run gh auth login, then inspect its status.";
  }
  checks.push({ name: "github_login", status: ghStatus, detail: ghDetail, next: ghNext });
  let location = null;
  let config = null;
  if (flags.project) {
    location = locateProject(flags);
    let configError = null;
    try { config = readJson(location.configFile); }
    catch (error) { configError = error.message; }
    const valid = config ? validateConfig(config) : { valid: false, message: configError || "No local project config is present." };
    checks.push({ name: "configuration", status: valid.valid ? "ready" : "unknown", detail: valid.message, next: valid.valid ? "none" : `Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.` });
    const selectedBrowser = resolveBrowser({ browser: flags.browser, env: dependencies.env || process.env, config, exists: dependencies.browserExists });
    checks.push(selectedBrowser
      ? { name: "pdf_browser", status: "ready", detail: selectedBrowser.name, next: "none" }
      : { name: "pdf_browser", status: "not_configured", detail: "No supported Chromium browser file was found.", next: "Set --browser PATH, READY_ROOM_BROWSER, or pdf.browser in the project config, or install Chrome, Chromium, Microsoft Edge, or Brave Browser." });
    let snapshot = null, snapshotError = null;
    try { snapshot = readJson(path.join(location.directory, "snapshot.json")); }
    catch (error) { snapshotError = error.message; }
    const snapshotFailure = readJson(path.join(location.directory, "snapshot.failure.json"));
    const snapshotAge = ageHours(snapshot?.takenAt, dependencies.now);
    const snapshotReady = Boolean(snapshot && snapshotAge !== null && !snapshotFailure);
    const snapshotDetail = snapshotError || (snapshot ? snapshotAge === null ? "Snapshot timestamp is invalid." : `Last good snapshot ${snapshot.takenAt} (${snapshotAge} hours ago).${snapshotFailure ? ` Latest read failed at ${snapshotFailure.attemptedAt} while reading ${snapshotFailure.source} (${snapshotFailure.query}): ${snapshotFailure.message}` : ""}` : "No saved snapshot is present.");
    checks.push({ name: "snapshot", status: snapshotReady ? "ready" : "unknown", detail: snapshotDetail, ageHours: snapshotAge, latestFailure: snapshotFailure || null, next: snapshotReady ? "Run ready-room snapshot when a refresh is needed." : `Run ready-room snapshot --project ${flags.project} after setup.` });
    const strategyPath = stateFile(location, "prioritization-strategy.md");
    let strategy = null, strategyError = null;
    try { strategy = readStrategy(strategyPath); }
    catch (error) { strategyError = error.message; }
    checks.push({ name: "prioritization_strategy", status: strategy ? "ready" : "unknown", detail: strategyError || (strategy ? `Prioritization strategy exists at ${strategyPath}.` : "No prioritization strategy is present."), next: strategy ? "none" : `Run ready-room strategy set --project ${flags.project} --file FILE --approved-by NAME.` });
    let briefing = null, briefingError = null, briefingSnapshot = null;
    try { briefing = readJson(stateFile(location, "briefing.json")); }
    catch (error) { briefingError = error.message; }
    try { briefingSnapshot = readJson(stateFile(location, "snapshot.briefing.json")); }
    catch (error) { briefingError ||= error.message; }
    const briefingTimestamp = briefing?.updatedAt || briefingSnapshot?.takenAt || "";
    const briefingAge = ageHours(briefingTimestamp, dependencies.now);
    checks.push({ name: "briefing", status: briefing && briefingAge !== null ? "ready" : "unknown", detail: briefingError || (briefing && briefingAge !== null ? `Last set ${briefingTimestamp} (${briefingAge} hours ago).` : "No saved briefing is present."), ageHours: briefingAge, next: briefing && briefingAge !== null ? "Run ready-room briefing set after the next snapshot when the briefing changes." : `Run ready-room briefing set --project ${flags.project} after the first snapshot.` });
    try {
      const requests = readDecisionRequests(location.directory).decisions.filter((request) => request.state === "requested");
      const oldest = requests.reduce((value, request) => !value || Date.parse(request.requestedAt) < Date.parse(value.requestedAt) ? request : value, null);
      const oldestAgeHours = oldest ? ageHours(oldest.requestedAt, dependencies.now) : null;
      checks.push({
        name: "decision_requests",
        status: "ready",
        detail: oldest ? `${requests.length} waiting; oldest is ${oldestAgeHours} hours old.` : "No decision requests are waiting.",
        waiting: requests.length,
        oldestAgeHours,
        next: requests.length ? `Run ready-room decisions --project ${flags.project} to review them.` : "none",
      });
    } catch (error) {
      checks.push({ name: "decision_requests", status: "unknown", detail: error.message, waiting: null, oldestAgeHours: null, next: "Check the local decisions.json state file." });
    }
    const commandCheck = (name, value) => {
      if (!value) return { name, status: "not_configured", detail: `No ${name === "asks_command" ? "asks" : "maintainer notification"} command is configured.`, next: "none" };
      const command = Array.isArray(value) ? value[0] : null;
      const available = commandExists(command, dependencies.env?.PATH);
      return { name, status: available ? "configured" : "unknown", detail: available ? `Command is configured and ${command} is available; it was not run.` : "A command is configured, but its executable is unavailable.", next: available ? "none" : "Check the configured executable and PATH." };
    };
    checks.push(commandCheck("asks_command", config?.asks?.command));
    checks.push(commandCheck("maintainer_notify", config?.maintainer?.notify));
  } else {
    checks.push({ name: "configuration", status: "unknown", detail: "No project was selected for inspection.", next: "Pass --project NAME or run ready-room init." });
    const selectedBrowser = resolveBrowser({ browser: flags.browser, env: dependencies.env || process.env, exists: dependencies.browserExists });
    checks.push(selectedBrowser
      ? { name: "pdf_browser", status: "ready", detail: selectedBrowser.name, next: "none" }
      : { name: "pdf_browser", status: "not_configured", detail: "No supported Chromium browser file was found.", next: "Set --browser PATH, READY_ROOM_BROWSER, or pdf.browser in the project config, or install Chrome, Chromium, Microsoft Edge, or Brave Browser." });
    checks.push({ name: "snapshot", status: "unknown", detail: "No project was selected for inspection.", next: "Pass --project NAME." });
    checks.push({ name: "prioritization_strategy", status: "unknown", detail: "No project was selected for inspection.", next: "Pass --project NAME." });
    checks.push({ name: "briefing", status: "unknown", detail: "No project was selected for inspection.", next: "Pass --project NAME." });
    checks.push({ name: "decision_requests", status: "unknown", detail: "No project was selected for inspection.", waiting: null, oldestAgeHours: null, next: "Pass --project NAME." });
    checks.push({ name: "asks_command", status: "not_configured", detail: "No project was selected for inspection.", next: "none" });
    checks.push({ name: "maintainer_notify", status: "not_configured", detail: "No project was selected for inspection.", next: "none" });
  }
  const status = checks.some((check) => check.status === "unknown") ? "unknown" : "ready";
  return { schema_version: 1, status, checks };
}

function humanLog(text) {
  writeHuman(`${text}\n`);
}

function humanDoctor(report) {
  humanLog(`Ready Room doctor: ${report.status}`);
  for (const check of report.checks) {
    humanLog(`${check.name.replaceAll("_", " ")}: ${check.status} - ${check.detail}`);
    if (check.next !== "none") humanLog(`  Next: ${check.next}`);
  }
  humanLog("Configured commands do not prove that GitHub, asks, or notifications were observed to work.");
}

function humanCheck(snapshot) {
  const gaps = checkGaps(snapshot);
  if (gaps.some((gap) => gap.code === "NO_MILESTONES")) {
    humanLog("The roadmap is empty; add an issue with the ready-room:milestone label.");
    return;
  }
  if (!gaps.length) {
    humanLog("Ready Room check: no contract gaps.");
  } else {
    humanLog(`Ready Room check: ${gaps.length} contract gap${gaps.length === 1 ? "" : "s"}.`);
    for (const gap of gaps) humanLog(`${gap.code} - ${gap.ref}: ${gap.message}`);
  }
  if (snapshot.queueProposals?.length) {
    humanLog("Queue proposals:");
    for (const proposal of snapshot.queueProposals) humanLog(`#${proposal.number} - ${proposal.reason}`);
  }
}

function snapshotAgeText(value, now = systemClock) {
  const hours = ageHours(value, now);
  if (hours === null) return "age unknown";
  if (hours < 1) return "less than an hour old";
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} old`;
  const days = Math.floor(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} old`;
}

function humanShow(value, failure = null, now = systemClock) {
  humanLog(`${value.project} roadmap snapshot from ${value.takenAt}`);
  humanLog(`Snapshot age: ${snapshotAgeText(value.takenAt, now)}.`);
  if (failure) humanLog(`Latest read failed at ${failure.attemptedAt} while reading ${failure.source} (${failure.query}): ${failure.message}`);
  humanLog(`${value.milestones.length} milestones, ${value.items.length} placed items, ${(value.unplaced || []).length} unplaced issues, ${value.gaps.length} contract gaps.`);
}

export async function main(argv = process.argv.slice(2), dependencies = {}) {
  const writeStdout = dependencies.writeStdout || ((text) => process.stdout.write(text));
  const writeStderr = dependencies.writeStderr || ((text) => process.stderr.write(text));
  const now = dependencies.now || systemClock;
  let parsed;
  try { parsed = parse(argv); }
  catch (error) { writeStderr(`ready-room: ${error.message}\n`); return 2; }
  const { values: flags, positionals } = parsed;
  const command = positionals[0];
  if (!command || flags.help) {
    writeStdout(HELP);
    return 0;
  }
  try {
    if (!COMMAND_TABLE.some((entry) => entry.name === command)) throw new Error(`Unknown command: ${command}`);
    if (command === "guide") {
      if (!flags.print) throw new Error("Use ready-room guide --print.");
      writeStdout(fs.readFileSync(new URL("../guide.md", import.meta.url), "utf8"));
      return 0;
    }
    if (command === "doctor") {
      const report = doctor(flags, { ...dependencies, now });
      if (flags.json) printJson(report, writeStdout); else humanDoctor(report);
      return report.status === "unknown" ? 4 : 0;
    }
    if (command === "decisions") return listDecisionRequests(flags, { writeStdout });
    if (command === "decide") {
      if (positionals.length !== 2) throw new Error("Use decide ID --project NAME [--dry-run] [--json] or decide ID --project NAME --fail REASON.");
      return await carryOutDecisionRequest(positionals[1], flags, { run: dependencies.run || ghRun, writeStdout, writeStderr, now });
    }
    if (["approve", "park", "decline", "bring-back"].includes(command))
      return await recordMaintainerOutcome(command, flags, positionals.slice(1), { run: dependencies.run || ghRun, writeStdout, writeStderr, now });
    if (["add", "move", "remove"].includes(command))
      return await membershipCommand(command, flags, positionals.slice(1), { run: dependencies.run || ghRun, readIssue: dependencies.readIssue, now, writeStdout, writeStderr });
    if (command === "plan") {
      const action = positionals[1];
      if (!action || positionals.length !== 2)
        throw new Error("Use plan start --project NAME --out FILE, plan preview|apply --project NAME --file FILE, or plan page --project NAME --file FILE [--port N] [--json].");
      if (action === "page") {
        const prepared = await prepareMembershipPlan(flags, {
          run: dependencies.run || ghRun,
          readProject: dependencies.readProject,
          now,
        });
        if (prepared.preview.errors.length) {
          if (flags.json) printJson(prepared.preview, writeStdout);
          else writeStdout(previewText(prepared.preview));
          return 1;
        }
        const simulatedRaw = applyMembershipPlan(prepared.raw, prepared.actions, { now });
        const snapshot = deriveSnapshot({ directory: prepared.directory }, prepared.config, simulatedRaw, now);
        const planPreview = {
          fileName: path.basename(prepared.file),
          counts: {
            decided: prepared.plan.issues.filter((row) => row.decision !== null && row.decision !== undefined).length,
            undecided: prepared.preview.undecided.length,
            omitted: prepared.plan.omitted.length,
          },
          undecidedIssues: prepared.preview.undecidedIssues,
        };
        const servePreview = dependencies.servePlanPage || servePlanPageCommand;
        await servePreview(flags, { stateDirectory: prepared.directory, snapshot, planPreview }, { now, writeStdout, run: dependencies.run || ghRun });
        return 0;
      }
      return await membershipPlanCommand(action, flags, { run: dependencies.run || ghRun, readIssue: dependencies.readIssue, readProject: dependencies.readProject, now, writeStdout, writeStderr });
    }
    if (["split", "propose", "baseline"].includes(command))
      return await runWriteCommand(command, flags, positionals.slice(1), { run: dependencies.run || ghRun, now, writeStdout, writeStderr });
    if (command === "init") {
      const { directory, configFile } = locateProject(flags);
      if (!flags.repo || !/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(flags.repo)) throw new Error("Use --repo OWNER/REPOSITORY.");
      outsideGit(directory);
      if (fs.existsSync(configFile)) throw new Error(`Project ${flags.project} already has a config.`);
      fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
      const config = starterConfig(flags.project, flags.repo);
      atomicWrite(configFile, JSON.stringify(config, null, 2) + "\n");
      const result = { project: config.name, repo: config.repo };
      if (flags.json) printJson(result, writeStdout); else humanLog(`Initialized project ${config.name} for ${config.repo}.`);
      return 0;
    }
    if (["inbox", "reply", "threads"].includes(command)) {
      const output = executeConversationCommand(command, {
        flags,
        positionals,
        readStdin: () => dependencies.readStdin ? dependencies.readStdin() : fs.readFileSync(0, "utf8"),
        now,
      });
      if (flags.json) printJson(output.data, writeStdout);
      else writeStdout(output.human + "\n");
      output.afterOutput?.();
      return 0;
    }
    if (command === "serve") {
      await serveCommand(flags, (config, directory) => freshSnapshot({ directory }, config, dependencies.run || ghRun, now, dependencies.readProject || readProject), dependencies.run || ghRun, now);
      return 0;
    }
    if (command === "pdf") {
      const result = await pdfCommand(flags, { ...dependencies.pdf, now });
      if (flags.json) printJson(result, writeStdout); else writeStdout(`${result.path}\n`);
      return 0;
    }
    const location = locateProject(flags, ["note", "briefing", "queue", "next", "strategy"].includes(command));
    if (command === "snapshot") {
      const { config } = loadConfig(flags);
      let snapshot;
      try { snapshot = await freshSnapshot(location, config, dependencies.run || ghRun, now, dependencies.readProject || readProject); }
      catch (error) {
        saveSnapshotFailure(location.directory, readFailureDetails(error), clockTimestamp(now));
        throw error;
      }
      writeJsonState(location.directory, "queue.json", snapshot.queueState);
      saveSnapshot(location.directory, snapshot);
      clearSnapshotFailure(location.directory);
      if (flags.json) printJson(snapshot, writeStdout); else humanLog(`Saved snapshot for ${snapshot.project}: ${snapshot.items.length} items and ${snapshot.gaps.length} contract gaps.`);
      return 0;
    }
    if (command === "check") {
      const { config } = loadConfig(flags);
      const snapshot = await freshSnapshot(location, config, dependencies.run || ghRun, now, dependencies.readProject || readProject);
      const gaps = checkGaps(snapshot);
      if (flags.json) printJson({
        gaps,
        gapCounts: Object.fromEntries([...new Set(gaps.map((gap) => gap.code))].sort().map((code) => [code, gaps.filter((gap) => gap.code === code).length])),
        queueProposals: snapshot.queueProposals || [],
      }, writeStdout);
      else humanCheck(snapshot);
      return gaps.length ? 3 : 0;
    }
    if (command === "note") {
      const issue = requireIssueNumber(positionals[1]);
      if (!flags.next?.trim()) throw new Error("Use --next TEXT with a non-empty next step.");
      const config = optionalConfig(location);
      if (flags.blocked?.trim() && config?.projectBoard?.fields?.waitingOn) {
        const snapshot = readJson(stateFile(location, "snapshot.json"));
        const item = snapshot?.items?.find((candidate) => candidate.number === issue);
        if (item?.waitingOn?.trim()) throw new Error(`Issue #${issue} has waiting-on text from the project board. Edit the board's ${config.projectBoard.fields.waitingOn} field instead.`);
      }
      outsideGit(location.directory);
      const file = stateFile(location, "notes.json");
      const notes = readJson(file) || {};
      const note = { next: flags.next.trim(), ...(flags.blocked?.trim() ? { blocked: flags.blocked.trim() } : {}), updatedAt: clockTimestamp(now) };
      notes[issue] = note;
      writeJsonState(location.directory, "notes.json", notes);
      if (flags.json) printJson({ number: issue, ...note }, writeStdout); else humanLog(`Saved maintainer note for #${issue}.`);
      return 0;
    }
    if (command === "briefing") {
      const action = positionals[1];
      if (action === "set") {
        for (const [flag, value] of [["--progress", flags.progress], ["--focus", flags.focus], ["--scope", flags.scope]])
          if (!value?.trim()) throw new Error(`Use ${flag} TEXT with a non-empty section.`);
        const snapshotFile = stateFile(location, "snapshot.json");
        if (!fs.existsSync(snapshotFile)) throw new Error(`No saved snapshot for project ${location.project}. Run ready-room snapshot --project ${location.project}.`);
        const snapshotBytes = fs.readFileSync(snapshotFile);
        const briefing = {
          progress: flags.progress.trim(),
          focus: flags.focus.trim(),
          scope: flags.scope.trim(),
          updatedAt: clockTimestamp(now),
        };
        outsideGit(location.directory);
        atomicWrite(stateFile(location, "snapshot.briefing.json"), snapshotBytes);
        writeJsonState(location.directory, "briefing.json", briefing);
        if (flags.json) printJson(briefing, writeStdout); else humanLog(`Saved briefing for ${location.project}.`);
        return 0;
      }
      if (action === "render") {
        const snapshot = readJson(stateFile(location, "snapshot.json"));
        const briefing = readJson(stateFile(location, "briefing.json"));
        if (!snapshot || !briefing) throw new Error(`No saved briefing for project ${location.project}. Run ready-room briefing set --project ${location.project} after a snapshot.`);
        const markdown = renderBriefing(snapshot, briefing);
        if (flags.json) printJson({ markdown }); else writeHuman(`${markdown}\n`);
        return 0;
      }
      throw new Error("Use briefing set or briefing render.");
    }
    if (command === "queue") {
      const action = positionals[1];
      const config = optionalConfig(location);
      if (config?.projectBoard?.fields?.priority)
        throw new Error("Queue order is set by the priority number on the project board. Edit that field to change the order.");
      const file = stateFile(location, "queue.json");
      const queue = readJson(file);
      if (!queue || !Array.isArray(queue.order)) throw new Error(`No stored queue for project ${location.project}. Run ready-room snapshot --project ${location.project}.`);
      queue.placements ||= {};
      if (action === "confirm") {
        const numbers = positionals.slice(2).map((value) => requireIssueNumber(value));
        if (!numbers.length) throw new Error("Use queue confirm ISSUE...");
        for (const number of numbers) {
          const placement = queue.placements[number];
          if (!queue.order.includes(number) || !placement?.proposed) throw new Error(`#${number} does not have a proposed queue place to confirm.`);
          placement.proposed = false;
        }
        writeJsonState(location.directory, "queue.json", queue);
        const result = { confirmed: numbers, order: queue.order };
        if (flags.json) printJson(result, writeStdout); else humanLog(`Confirmed queue place for ${numbers.map((number) => `#${number}`).join(", ")}.`);
        return 0;
      }
      if (action === "move") {
        const number = requireIssueNumber(positionals[2]);
        const reason = flags.reason?.trim();
        if (!reason) throw new Error("Use --reason TEXT when moving a queue item.");
        const destinations = [flags.before !== undefined, flags.after !== undefined, Boolean(flags.first), Boolean(flags.last)].filter(Boolean).length;
        if (destinations !== 1) throw new Error("Choose exactly one of --before ISSUE, --after ISSUE, --first, or --last.");
        const currentIndex = queue.order.indexOf(number);
        if (currentIndex < 0) throw new Error(`#${number} is not in the stored queue.`);
        const target = flags.before !== undefined ? requireIssueNumber(flags.before) : flags.after !== undefined ? requireIssueNumber(flags.after) : null;
        if (target === number) throw new Error("A queue item cannot be moved relative to itself.");
        if (target !== null && !queue.order.includes(target)) throw new Error(`#${target} is not in the stored queue.`);
        queue.order.splice(currentIndex, 1);
        let index = queue.order.length;
        if (flags.first) index = 0;
        else if (target !== null) index = queue.order.indexOf(target) + (flags.after !== undefined ? 1 : 0);
        queue.order.splice(index, 0, number);
        queue.placements[number] = { reason, proposed: false, moved: true };
        writeJsonState(location.directory, "queue.json", queue);
        const result = { number, order: queue.order, placement: queue.placements[number] };
        if (flags.json) printJson(result, writeStdout); else humanLog(`Moved #${number} in the queue: ${reason}`);
        return 0;
      }
      throw new Error("Use queue move or queue confirm.");
    }
    if (command === "next") {
      const snapshot = readJson(stateFile(location, "snapshot.json"));
      if (!snapshot) throw new Error(`No saved snapshot for project ${location.project}. Run ready-room snapshot --project ${location.project}.`);
      let result;
      if (snapshot.dispatch?.configured) result = nextDispatchItem(snapshot, flags.lane || null);
      else {
        const item = (snapshot.queue?.todo || []).find((row) => {
          const candidate = snapshot.items.find((entry) => entry.number === row.number);
          if (!candidate || row.proposed || candidate.approval === "proposed" || candidate.approval === "parked") return false;
          if ((candidate.blockers || []).some((blocker) => !blocker.satisfied)) return false;
          if (flags.lane && candidate.assigned && candidate.lane !== flags.lane) return false;
          return true;
        });
        result = item ? snapshot.items.find((candidate) => candidate.number === item.number) : null;
      }
      if (flags.json) printJson({ item: result }, writeStdout);
      else if (!result) humanLog("No ready item is available.");
      else {
        const milestone = snapshot.milestones.find((candidate) => candidate.number === result.milestone);
        humanLog(`#${result.number} ${result.title} (${milestone?.title || `milestone #${result.milestone}`})`);
      }
      return 0;
    }
    if (command === "strategy") {
      const action = positionals[1];
      const file = stateFile(location, "prioritization-strategy.md");
      if (action === "path") {
        if (flags.json) printJson({ path: file }, writeStdout); else humanLog(file);
        return 0;
      }
      if (action === "show") {
        const strategy = readStrategy(file);
      if (!strategy) throw new Error(`No prioritization strategy for project ${location.project}. Run ready-room strategy set --project ${location.project} --file FILE --approved-by NAME.`);
        if (flags.json) printJson(strategy, writeStdout); else humanLog(renderStrategy(strategy));
        return 0;
      }
      if (action === "set") {
        if (!flags.file || !flags["approved-by"]?.trim()) throw new Error("Use --file FILE --approved-by NAME.");
        if (/[\r\n]/.test(flags["approved-by"])) throw new Error("--approved-by must be one line.");
        const source = fs.readFileSync(path.resolve(flags.file), "utf8");
        parseStrategyText(source);
        const updatedAt = clockTimestamp(now);
        outsideGit(location.directory);
        if (fs.existsSync(file)) atomicWrite(stateFile(location, "prioritization-strategy.prev.md"), fs.readFileSync(file));
        atomicWrite(file, strategyFileContents(source, flags["approved-by"].trim(), updatedAt));
        const strategy = readStrategy(file);
        if (flags.json) printJson(strategy, writeStdout); else humanLog(`Saved prioritization strategy approved by ${strategy.approvedBy}.`);
        return 0;
      }
      throw new Error("Use strategy show, strategy path, or strategy set.");
    }
    const snapshot = readJson(path.join(location.directory, "snapshot.json"));
    if (!snapshot) throw new Error(`No saved snapshot for project ${flags.project}. Run ready-room snapshot --project ${flags.project}.`);
    const snapshotFailure = readJson(stateFile(location, "snapshot.failure.json"));
    const kind = positionals[1] || "summary";
    let selected = snapshot;
    if (kind === "milestone") selected = snapshot.milestones.find((item) => item.number === Number(positionals[2]));
    else if (kind === "item") selected = snapshot.items.find((item) => item.number === Number(positionals[2]));
    else if (kind === "queue") selected = { project: snapshot.project, queue: snapshot.queue };
    else if (kind === "strategy") selected = snapshotStrategy(snapshot);
    else if (kind === "unplaced") selected = { unplaced: snapshot.unplaced || [] };
    else if (kind !== "summary") throw new Error("Use show [milestone N | item N | queue | strategy | unplaced].");
    if (!selected) throw new Error(`${kind} not found in snapshot.`);
    if (flags.json) printJson({ ...selected, snapshotRead: { ageHours: ageHours(snapshot.takenAt, now), latestFailure: snapshotFailure } }, writeStdout);
    else if (kind === "unplaced") {
      humanLog(`Snapshot age: ${snapshotAgeText(snapshot.takenAt, now)}.`);
      if (snapshotFailure) humanLog(`Latest read failed at ${snapshotFailure.attemptedAt} while reading ${snapshotFailure.source} (${snapshotFailure.query}): ${snapshotFailure.message}`);
      if (!selected.unplaced.length) humanLog("No unplaced issues.");
      for (const item of selected.unplaced) humanLog(`#${item.number} ${item.title} - ${item.approval}${item.parent ? `; parent #${item.parent}` : ""}`);
    }
    else if (kind === "queue") {
      humanLog(`Snapshot age: ${snapshotAgeText(snapshot.takenAt, now)}.`);
      if (snapshotFailure) humanLog(`Latest read failed at ${snapshotFailure.attemptedAt} while reading ${snapshotFailure.source} (${snapshotFailure.query}): ${snapshotFailure.message}`);
      humanLog(renderQueue(snapshot));
    }
    else if (kind === "strategy") {
      humanLog(`Snapshot age: ${snapshotAgeText(snapshot.takenAt, now)}.`);
      if (snapshotFailure) humanLog(`Latest read failed at ${snapshotFailure.attemptedAt} while reading ${snapshotFailure.source} (${snapshotFailure.query}): ${snapshotFailure.message}`);
      humanLog(renderStrategy(selected));
    }
    else if (kind === "milestone") {
      humanLog(`Snapshot age: ${snapshotAgeText(snapshot.takenAt, now)}.`);
      if (snapshotFailure) humanLog(`Latest read failed at ${snapshotFailure.attemptedAt} while reading ${snapshotFailure.source} (${snapshotFailure.query}): ${snapshotFailure.message}`);
      humanLog(`${selected.title} (#${selected.number})`);
      humanLog(`Status: ${selected.pill}`);
      humanLog(`Lane: ${selected.lane || "Not assigned"}`);
      humanLog(`Done means: ${selected.charter.doneMeans || "Not written"}`);
      for (const number of selected.items) {
        const item = snapshot.items.find((candidate) => candidate.number === number);
        if (item) humanLog(`  #${item.number} ${item.title} - ${item.pill}`);
      }
    } else if (kind === "item") {
      humanLog(`Snapshot age: ${snapshotAgeText(snapshot.takenAt, now)}.`);
      if (snapshotFailure) humanLog(`Latest read failed at ${snapshotFailure.attemptedAt} while reading ${snapshotFailure.source} (${snapshotFailure.query}): ${snapshotFailure.message}`);
      humanLog(`${selected.title} (#${selected.number})`);
      humanLog(`Milestone: #${selected.milestone}`);
      humanLog(`Approval: ${selected.approval}; status: ${selected.pill}`);
      for (const entry of selected.entries) humanLog(`  [${entry.stage}] ${entry.id}. ${entry.text}`);
    } else humanShow(snapshot, snapshotFailure, now);
    return 0;
  } catch (error) {
    writeStderr(`ready-room: ${error.message}\n`);
    return error.message?.startsWith("QUERY_") ? 1 : 1;
  }
}

if (process.argv[1]) {
  let invoked = path.resolve(process.argv[1]);
  try { invoked = fs.realpathSync(invoked); } catch {}
  if (invoked === fileURLToPath(import.meta.url)) process.exitCode = await main();
}
