import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { execFileSync } from "node:child_process";

export function fail(message) {
  throw new Error(message);
}

export function stateRoot(options = {}, env = process.env) {
  return path.resolve(
    options.state || env.READY_ROOM_HOME ||
      path.join(env.XDG_DATA_HOME || path.join(os.homedir(), ".local/share"), "starfleet-ai/ready-room"),
  );
}

export function projectId(name) {
  if (typeof name !== "string" || !/^[a-z0-9][a-z0-9-]{0,62}$/i.test(name))
    fail("Project name must use letters, numbers, and hyphens.");
  return name.toLowerCase();
}

export function projectHome(root, name) {
  return path.join(root, projectId(name));
}

export function outsideGit(directory) {
  const absolute = path.resolve(directory);
  for (let current = absolute; ; current = path.dirname(current)) {
    if (path.basename(current) === ".git" || fs.lstatSync(path.join(current, ".git"), { throwIfNoEntry: false }))
      fail("Ready Room state must be outside a Git repository.");
    if (path.dirname(current) === current) break;
  }
  let probe = absolute;
  while (!fs.existsSync(probe) && path.dirname(probe) !== probe) probe = path.dirname(probe);
  try {
    execFileSync("git", ["-C", probe, "rev-parse", "--git-dir"], {
      stdio: ["ignore", "ignore", "pipe"],
      env: { ...process.env, LC_ALL: "C" },
    });
  } catch (error) {
    if (error.status === 128 && /fatal: not a git repository\b/.test(String(error.stderr))) return;
    fail("Unable to check whether Ready Room state is in Git.");
  }
  fail("Ready Room state must be outside a Git repository.");
}

export function atomicWrite(file, contents) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const temporary = `${file}.${crypto.randomBytes(8).toString("hex")}.tmp`;
  const descriptor = fs.openSync(temporary, "wx", 0o600);
  try {
    fs.writeFileSync(descriptor, contents);
    fs.fsyncSync(descriptor);
  } catch (error) {
    try { fs.unlinkSync(temporary); } catch {}
    throw error;
  } finally {
    fs.closeSync(descriptor);
  }
  fs.renameSync(temporary, file);
}

export function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw new Error(`Could not read ${path.basename(file)}: ${error.message}`);
  }
}

export function validateConfig(config) {
  const required = ["name", "repo", "defaultBranch", "integrationBranches", "reviewRule", "laneOrder", "lanes", "operator", "watch"];
  const missing = required.filter((key) => !Object.hasOwn(config || {}, key));
  if (missing.length) return { valid: false, message: `Missing configuration fields: ${missing.join(", ")}.` };
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(config.repo))
    return { valid: false, message: "repo must be OWNER/REPOSITORY." };
  if (!Array.isArray(config.integrationBranches) || !Array.isArray(config.laneOrder) || !config.lanes || !config.operator || !config.watch)
    return { valid: false, message: "Configuration fields have invalid types." };
  if (config.readOnly !== undefined && typeof config.readOnly !== "boolean")
    return { valid: false, message: "readOnly must be true or false when configured." };
  if (config.timeZone !== undefined && config.timeZone !== null && (typeof config.timeZone !== "string" || !config.timeZone.trim()))
    return { valid: false, message: "timeZone must be a non-empty time zone string when configured." };
  if (!config.lanes.source || !["none", "project_field"].includes(config.lanes.source))
    return { valid: false, message: "lanes.source must be none or project_field." };
  if (config.projectBoard !== undefined) {
    const board = config.projectBoard;
    if (!board || typeof board !== "object" || Array.isArray(board) || typeof board.owner !== "string" || !board.owner.trim() || !Number.isInteger(board.number) || board.number < 1)
      return { valid: false, message: "projectBoard needs an owner and positive project number." };
    if (board.fields !== undefined && (!board.fields || typeof board.fields !== "object" || Array.isArray(board.fields)))
      return { valid: false, message: "projectBoard.fields must be an object." };
    const fields = board.fields || {};
    for (const role of ["lane", "dispatch", "waitingOn", "priority"]) {
      if (fields[role] !== undefined && (typeof fields[role] !== "string" || !fields[role].trim()))
        return { valid: false, message: `projectBoard.fields.${role} must be a non-empty field name.` };
    }
    if (fields.extra !== undefined && (!Array.isArray(fields.extra) || fields.extra.some((field) => typeof field !== "string" || !field.trim())))
      return { valid: false, message: "projectBoard.fields.extra must be a list of non-empty field names." };
    if (board.dispatchOptions !== undefined) {
      if (!board.dispatchOptions || typeof board.dispatchOptions !== "object" || Array.isArray(board.dispatchOptions))
        return { valid: false, message: "projectBoard.dispatchOptions must be an object." };
      for (const meaning of ["ready", "owned", "waiting", "decision", "tracker"]) {
        if (board.dispatchOptions[meaning] !== undefined && (typeof board.dispatchOptions[meaning] !== "string" || !board.dispatchOptions[meaning].trim()))
          return { valid: false, message: `projectBoard.dispatchOptions.${meaning} must be a non-empty option name.` };
      }
    }
  }
  if (!config.reviewRule || !["comment_prefix", "github_review"].includes(config.reviewRule.type))
    return { valid: false, message: "reviewRule.type must be comment_prefix or github_review." };
  if (config.pdf !== undefined && (!config.pdf || typeof config.pdf !== "object" || Array.isArray(config.pdf)))
    return { valid: false, message: "pdf must be an object." };
  if (config.pdf?.browser !== undefined && (typeof config.pdf.browser !== "string" || !config.pdf.browser.trim()))
    return { valid: false, message: "pdf.browser must be a non-empty path string." }
  if (config.watch.strategySlack !== undefined && (!Number.isFinite(config.watch.strategySlack) || config.watch.strategySlack < 0))
    return { valid: false, message: "watch.strategySlack must be a non-negative number." };
  return { valid: true, message: "Configuration is valid." };
}

export function starterConfig(name, repo) {
  return {
    name,
    repo,
    defaultBranch: "main",
    integrationBranches: [],
    reviewRule: { type: "comment_prefix", pattern: "^\\**Round (\\d+) of (\\d+)" },
    laneOrder: [],
    lanes: { source: "none" },
    operator: { name: "Roadmap operator" },
    watch: { stuckHours: 6, askHours: 2, mergeQueueAttempts: 3, strategySlack: 2 },
    timeZone: "UTC",
    readOnly: false,
  };
}

export function saveSnapshot(directory, snapshot) {
  outsideGit(directory);
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  const current = path.join(directory, "snapshot.json");
  const previous = path.join(directory, "snapshot.prev.json");
  if (fs.existsSync(current)) atomicWrite(previous, fs.readFileSync(current));
  atomicWrite(current, JSON.stringify(snapshot, null, 2) + "\n");
}

export function saveSnapshotFailure(directory, failure, at = new Date().toISOString()) {
  outsideGit(directory);
  atomicWrite(path.join(directory, "snapshot.failure.json"), JSON.stringify({ attemptedAt: at, ...failure }, null, 2) + "\n");
}

export function clearSnapshotFailure(directory) {
  const file = path.join(directory, "snapshot.failure.json");
  try { fs.unlinkSync(file); }
  catch (error) { if (error.code !== "ENOENT") throw error; }
}
