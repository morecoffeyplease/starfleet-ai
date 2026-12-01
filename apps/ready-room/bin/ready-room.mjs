#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { spawnSync, execFileSync } from "node:child_process";
import { parseArgs } from "node:util";
import { fileURLToPath } from "node:url";
import { readProject } from "../lib/github.mjs";
import { deriveProject, checkGaps } from "../lib/derive.mjs";
import { atomicWrite, outsideGit, projectHome, readJson, saveSnapshot, starterConfig, stateRoot, validateConfig } from "../lib/store.mjs";

export const COMMAND_TABLE = Object.freeze([
  { name: "guide", usage: "guide --print", description: "Print the setup guide without reading state." },
  { name: "doctor", usage: "doctor [--project NAME] [--json]", description: "Inspect the installation and local project state without changing it." },
  { name: "init", usage: "init --project NAME --repo OWNER/REPOSITORY", description: "Create a starter local project configuration." },
  { name: "snapshot", usage: "snapshot --project NAME", description: "Read GitHub and save a derived snapshot." },
  { name: "check", usage: "check --project NAME [--json]", description: "Read GitHub and print contract gaps without writing state." },
  { name: "show", usage: "show --project NAME [milestone N | item N | queue] [--json]", description: "Read the saved snapshot in plain text or JSON." },
]);

const HELP = `Ready Room - a local GitHub roadmap reader\n\n${COMMAND_TABLE.map((command) => `${command.usage.padEnd(64)} ${command.description}`).join("\n")}\n\nOptions: --state DIR, --project NAME, --repo OWNER/REPOSITORY, --json, --help.\nState is local and must remain outside Git repositories.\n`;

function parse(argv) {
  const { values, positionals } = parseArgs({
    args: argv,
    allowPositionals: true,
    strict: true,
    options: {
      state: { type: "string" }, project: { type: "string" }, repo: { type: "string" },
      json: { type: "boolean" }, print: { type: "boolean" }, help: { type: "boolean" },
    },
  });
  return { values, positionals };
}

function printJson(value) {
  process.stdout.write(JSON.stringify(value, null, 2) + "\n");
}

function locateProject(flags) {
  if (!flags.project) throw new Error("Use --project NAME.");
  const root = stateRoot(flags);
  const directory = projectHome(root, flags.project);
  return { root, directory, configFile: path.join(directory, "config.json") };
}

function loadConfig(flags) {
  const location = locateProject(flags);
  const config = readJson(location.configFile);
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const result = validateConfig(config);
  if (!result.valid) throw new Error(result.message);
  return { ...location, config };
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

async function freshSnapshot(config) {
  const raw = await readProject(config, ghRun);
  raw.asks = askData(config);
  return deriveProject(raw, config);
}

function commandExists(command) {
  if (typeof command !== "string" || !command) return null;
  if (path.isAbsolute(command)) {
    try { fs.accessSync(command, fs.constants.X_OK); return fs.statSync(command).isFile() ? command : null; }
    catch { return null; }
  }
  const pathValue = process.env.PATH || "";
  for (const directory of pathValue.split(path.delimiter)) {
    const candidate = path.join(directory || ".", command);
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      if (fs.statSync(candidate).isFile()) return candidate;
    } catch {}
  }
  return null;
}

function doctor(flags) {
  const checks = [];
  checks.push({ name: "installation", status: "ready", detail: "The Ready Room command is running.", next: "none" });
  const gh = commandExists("gh");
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
    let snapshot = null, snapshotError = null;
    try { snapshot = readJson(path.join(location.directory, "snapshot.json")); }
    catch (error) { snapshotError = error.message; }
    const taken = snapshot?.takenAt ? Date.parse(snapshot.takenAt) : NaN;
    const ageHours = Number.isFinite(taken) ? Math.max(0, Math.round((Date.now() - taken) / 3600000 * 10) / 10) : null;
    checks.push({ name: "snapshot", status: snapshot && Number.isFinite(taken) ? "ready" : "unknown", detail: snapshotError || (snapshot ? ageHours === null ? "Snapshot timestamp is invalid." : `Last read ${snapshot.takenAt} (${ageHours} hours ago).` : "No saved snapshot is present."), ageHours, next: snapshot && Number.isFinite(taken) ? "Run ready-room snapshot when a refresh is needed." : `Run ready-room snapshot --project ${flags.project} after setup.` });
    const commandCheck = (name, value) => {
      if (!value) return { name, status: "not_configured", detail: `No ${name === "asks_command" ? "asks" : "maintainer notification"} command is configured.`, next: "none" };
      const command = Array.isArray(value) ? value[0] : null;
      const available = commandExists(command);
      return { name, status: available ? "configured" : "unknown", detail: available ? `Command is configured and ${command} is available; it was not run.` : "A command is configured, but its executable is unavailable.", next: available ? "none" : "Check the configured executable and PATH." };
    };
    checks.push(commandCheck("asks_command", config?.asks?.command));
    checks.push(commandCheck("maintainer_notify", config?.maintainer?.notify));
  } else {
    checks.push({ name: "configuration", status: "unknown", detail: "No project was selected for inspection.", next: "Pass --project NAME or run ready-room init." });
    checks.push({ name: "snapshot", status: "unknown", detail: "No project was selected for inspection.", next: "Pass --project NAME." });
    checks.push({ name: "asks_command", status: "not_configured", detail: "No project was selected for inspection.", next: "none" });
    checks.push({ name: "maintainer_notify", status: "not_configured", detail: "No project was selected for inspection.", next: "none" });
  }
  const status = checks.some((check) => check.status === "unknown") ? "unknown" : "ready";
  return { schema_version: 1, status, checks };
}

function humanDoctor(report) {
  console.log(`Ready Room doctor: ${report.status}`);
  for (const check of report.checks) {
    console.log(`${check.name.replaceAll("_", " ")}: ${check.status} - ${check.detail}`);
    if (check.next !== "none") console.log(`  Next: ${check.next}`);
  }
  console.log("Configured commands do not prove that GitHub, asks, or notifications were observed to work.");
}

function humanCheck(gaps) {
  if (!gaps.length) {
    console.log("Ready Room check: no contract gaps.");
    return;
  }
  console.log(`Ready Room check: ${gaps.length} contract gap${gaps.length === 1 ? "" : "s"}.`);
  for (const gap of gaps) console.log(`${gap.code} - ${gap.ref}: ${gap.message}`);
}

function humanShow(value) {
  console.log(`${value.project} roadmap snapshot from ${value.takenAt}`);
  console.log(`${value.milestones.length} milestones, ${value.items.length} items, ${value.gaps.length} contract gaps.`);
}

export async function main(argv = process.argv.slice(2)) {
  let parsed;
  try { parsed = parse(argv); }
  catch (error) { console.error(`ready-room: ${error.message}`); return 2; }
  const { values: flags, positionals } = parsed;
  const command = positionals[0];
  if (!command || flags.help) {
    process.stdout.write(HELP);
    return 0;
  }
  try {
    if (!COMMAND_TABLE.some((entry) => entry.name === command)) throw new Error(`Unknown command: ${command}`);
    if (command === "guide") {
      if (!flags.print) throw new Error("Use ready-room guide --print.");
      process.stdout.write(fs.readFileSync(new URL("../guide.md", import.meta.url), "utf8"));
      return 0;
    }
    if (command === "doctor") {
      const report = doctor(flags);
      if (flags.json) printJson(report); else humanDoctor(report);
      return report.status === "unknown" ? 4 : 0;
    }
    if (command === "init") {
      const { directory, configFile } = locateProject(flags);
      if (!flags.repo || !/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(flags.repo)) throw new Error("Use --repo OWNER/REPOSITORY.");
      outsideGit(directory);
      if (fs.existsSync(configFile)) throw new Error(`Project ${flags.project} already has a config.`);
      fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
      const config = starterConfig(flags.project, flags.repo);
      atomicWrite(configFile, JSON.stringify(config, null, 2) + "\n");
      const result = { project: config.name, repo: config.repo };
      if (flags.json) printJson(result); else console.log(`Initialized project ${config.name} for ${config.repo}.`);
      return 0;
    }
    const location = locateProject(flags);
    if (command === "snapshot") {
      const { config } = loadConfig(flags);
      const snapshot = await freshSnapshot(config);
      saveSnapshot(location.directory, snapshot);
      if (flags.json) printJson(snapshot); else console.log(`Saved snapshot for ${snapshot.project}: ${snapshot.items.length} items and ${snapshot.gaps.length} contract gaps.`);
      return 0;
    }
    if (command === "check") {
      const { config } = loadConfig(flags);
      const snapshot = await freshSnapshot(config);
      const gaps = checkGaps(snapshot);
      if (flags.json) printJson({ gaps, gapCounts: Object.fromEntries([...new Set(gaps.map((gap) => gap.code))].sort().map((code) => [code, gaps.filter((gap) => gap.code === code).length])) });
      else humanCheck(gaps);
      return gaps.length ? 3 : 0;
    }
    const snapshot = readJson(path.join(location.directory, "snapshot.json"));
    if (!snapshot) throw new Error(`No saved snapshot for project ${flags.project}. Run ready-room snapshot --project ${flags.project}.`);
    const kind = positionals[1] || "summary";
    let selected = snapshot;
    if (kind === "milestone") selected = snapshot.milestones.find((item) => item.number === Number(positionals[2]));
    else if (kind === "item") selected = snapshot.items.find((item) => item.number === Number(positionals[2]));
    else if (kind === "queue") selected = { project: snapshot.project, queue: snapshot.queue };
    else if (kind !== "summary") throw new Error("Use show [milestone N | item N | queue].");
    if (!selected) throw new Error(`${kind} not found in snapshot.`);
    if (flags.json) printJson(selected);
    else if (kind === "queue") {
      for (const [section, numbers] of Object.entries(snapshot.queue)) {
        const title = section === "todo" ? "To do" : section === "inProgress" ? "In progress" : "Done in the last 24 hours";
        console.log(`${title}:`);
        for (const number of numbers) {
          const item = snapshot.items.find((candidate) => candidate.number === number);
          console.log(`  ${item ? `#${number} ${item.title}` : `#${number}`}`);
        }
      }
    }
    else if (kind === "milestone") {
      console.log(`${selected.title} (#${selected.number})`);
      console.log(`Status: ${selected.pill}`);
      console.log(`Lane: ${selected.lane || "Not assigned"}`);
      console.log(`Done means: ${selected.charter.doneMeans || "Not written"}`);
      for (const number of selected.items) {
        const item = snapshot.items.find((candidate) => candidate.number === number);
        if (item) console.log(`  #${item.number} ${item.title} - ${item.pill}`);
      }
    } else if (kind === "item") {
      console.log(`${selected.title} (#${selected.number})`);
      console.log(`Milestone: #${selected.milestone}`);
      console.log(`Approval: ${selected.approval}; status: ${selected.pill}`);
      for (const entry of selected.entries) console.log(`  [${entry.stage}] ${entry.id}. ${entry.text}`);
    } else humanShow(snapshot);
    return 0;
  } catch (error) {
    console.error(`ready-room: ${error.message}`);
    return error.message?.startsWith("QUERY_") ? 1 : 1;
  }
}

if (process.argv[1]) {
  let invoked = path.resolve(process.argv[1]);
  try { invoked = fs.realpathSync(invoked); } catch {}
  if (invoked === fileURLToPath(import.meta.url)) process.exitCode = await main();
}
