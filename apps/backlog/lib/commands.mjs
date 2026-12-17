import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import { GitHub } from "./gh.mjs";
import { migrate } from "./migrate.mjs";

const ROLE_TYPES = { status: "single", milestone: "single", priority: "number", hold: "single", notes: "text", blockedBy: "text", lane: "text" };

export async function run(argv) {
  const args = parseArgs(argv);
  if (!args.positionals.length || args.positionals[0] === "help" || args.positionals[0] === "--help") {
    console.log(usage());
    return;
  }
  const configPath = args.config || process.env.BACKLOG_CONFIG || path.resolve("backlog.config.json");
  if (args.positionals[0] === "guide" && args.print) {
    const guide = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../guide.md");
    console.log(fs.readFileSync(guide, "utf8").trimEnd());
    return;
  }
  if (args.positionals[0] === "doctor") return doctor(configPath, args);
  const config = loadConfig(configPath);
  const gh = new GitHub(config);
  const [command, ...rest] = args.positionals;
  if (command === "migrate") return migrate(gh, config, rest, args);
  if (command === "list") return list(gh, config, args);
  if (command === "next") return next(gh, config, args);
  if (command === "check") return check(gh, config, args);
  if (command === "add") return add(gh, config, rest, args);
  if (command === "remove") return remove(gh, config, rest, args);
  if (command === "move") return move(gh, config, rest, args);
  if (command === "hold") return hold(gh, config, rest, args);
  if (command === "depend") return depend(gh, config, rest, args);
  if (command === "milestone") return milestone(gh, config, rest, args);
  throw new Error(`Unknown command: ${command}. Run backlog help for usage.`);
}

export function parseArgs(argv) {
  const positionals = [];
  const flags = {};
  for (let index = 0; index < argv.length; index++) {
    const token = argv[index];
    if (!token.startsWith("--")) { positionals.push(token); continue; }
    const name = token.slice(2);
    if (["json", "dry-run", "fix", "top", "bottom", "print", "help"].includes(name)) { flags[name] = true; continue; }
    if (index + 1 >= argv.length || argv[index + 1].startsWith("--")) throw new Error(`Option --${name} requires a value.`);
    flags[name] = argv[++index];
  }
  return { positionals, ...flags };
}

export function loadConfig(file) {
  let config;
  try { config = JSON.parse(fs.readFileSync(file, "utf8")); }
  catch (error) {
    if (error.code === "ENOENT") throw new Error(`Configuration file not found: ${file}. Copy config.example.json and pass it with --config.`);
    throw new Error(`Could not read configuration ${file}: ${error.message}`);
  }
  if (!config.project?.owner || !Number.isSafeInteger(Number(config.project?.number)) || Number(config.project.number) < 1) throw new Error("Configuration needs a positive project.number and project.owner.");
  if (!Array.isArray(config.repositories) || !config.repositories.length || config.repositories.some((repository) => !repository.owner || !repository.name)) throw new Error("Configuration needs repositories with owner and name.");
  for (const [role, kind] of Object.entries(ROLE_TYPES)) {
    const field = config.fields?.[role];
    if (!field?.name) throw new Error(`Configuration needs fields.${role}.name.`);
    if (kind === "single" && role !== "milestone" && !field.options) throw new Error(`Configuration needs fields.${role}.options.`);
  }
  for (const option of ["ready", "inProgress", "done"]) if (!config.fields.status.options?.[option]) throw new Error(`Configuration needs fields.status.options.${option}.`);
  for (const option of ["operator", "fleet"]) if (!config.fields.hold.options?.[option]) throw new Error(`Configuration needs fields.hold.options.${option}.`);
  config.trackerLabel ||= "tracker";
  config.views ||= { backlog: "Backlog", trackers: "Trackers" };
  config.migration ||= {};
  config.migration.legacyFields = { status: "Dispatch", milestone: "Priority milestone", lane: "Lane", notes: "Waiting on", priority: "Priority", hold: "Hold", ...config.migration.legacyFields };
  return config;
}

function usage() {
  return `backlog [--config FILE] <command>

Read: list [--lane NAME] [--json], next [--lane NAME] [--count N] [--json], check [--fix] [--dry-run]
Write: add ISSUE --milestone NAME [--before ISSUE|--after ISSUE|--top|--bottom] [--dry-run]
       remove ISSUE [--dry-run], move ISSUE --milestone NAME --before ISSUE|--after ISSUE|--top|--bottom [--dry-run]
       hold set ISSUE --by operator|fleet --note TEXT [--dry-run], hold clear ISSUE [--dry-run]
       depend add ISSUE --blocked-by ISSUE [--dry-run], depend remove ISSUE --blocked-by ISSUE [--dry-run]
       milestone add --name NAME [--before NAME|--after NAME] [--description TEXT] [--dry-run]
       milestone rename NAME --name NEW, milestone describe NAME --text TEXT, milestone order NAME...
       migrate preview --out FILE, migrate apply --file FILE [--dry-run], migrate undo --file MANIFEST [--dry-run]

Support: doctor [--json], guide --print

Every write supports --dry-run. Use --json on list, next, and check for structured output.`;
}

function doctor(configPath, args) {
  const nodeVersion = process.versions.node;
  const nodeMajor = Number(nodeVersion.split(".")[0]);
  const ghArgs = process.env.GH_BIN_SCRIPT ? [process.env.GH_BIN_SCRIPT, "--version"] : ["--version"];
  const gh = spawnSync(process.env.GH_BIN || "gh", ghArgs, { encoding: "utf8", env: process.env });
  let configured = false;
  let configError = null;
  try { loadConfig(configPath); configured = true; } catch (error) { configError = error.message; }
  const result = {
    tool: "backlog",
    installation: { status: nodeMajor >= 22 ? "ready" : "blocked", node: nodeVersion, entryPoint: path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..") },
    configuration: { status: configured ? "configured" : "missing-or-invalid", path: configPath, detail: configError },
    gh: { status: gh.status === 0 ? "installed" : "missing", detail: gh.status === 0 ? "gh command is available." : "Install GitHub CLI and make it available on PATH." },
    registration: { status: "not-applicable", detail: "Backlog has no session or resource registration." },
    workers: { status: "not-applicable", detail: "Backlog starts no worker or service." },
    projectAccess: { status: "not-checked", nextStep: "Run backlog list to confirm access to the configured project." },
  };
  const json = Boolean(args.json);
  if (json) console.log(JSON.stringify(result, null, 2));
  else {
    console.log(`Backlog: ${result.installation.status} (Node ${nodeVersion})`);
    console.log(`Configuration: ${result.configuration.status} (${configPath})${configError ? `: ${configError}` : ""}`);
    console.log(`GitHub CLI: ${result.gh.status}. ${result.gh.detail}`);
    console.log(`Registration: ${result.registration.status}. ${result.registration.detail}`);
    console.log(`Workers: ${result.workers.status}. ${result.workers.detail}`);
    console.log(`Project access: not checked. ${result.projectAccess.nextStep}`);
  }
  if (result.installation.status !== "ready" || result.configuration.status !== "configured" || result.gh.status !== "installed") process.exitCode = 1;
}

function fieldConfig(config, role) { return config.fields[role]; }
function fieldByRole(project, config, role) {
  const name = fieldConfig(config, role).name;
  const field = project.fields.nodes.find((candidate) => candidate.name === name);
  if (!field) throw new Error(`Project field "${name}" is missing.`);
  return field;
}
function issueName(item) { return `${issueReference(item.issue.repository?.nameWithOwner, item.issue.number)} ${item.issue.title}`; }
function issueReference(repository, number) { return repository ? `${repository}#${number}` : `#${number}`; }
function fieldValue(item, config, role) { return item.fields[fieldConfig(config, role).name] ?? null; }
function issueKey(item) { return `${item.issue.repository?.nameWithOwner || ""}#${item.issue.number}`; }
function isTracker(item, config) { return item.issue.labels.includes(config.trackerLabel); }
function milestoneLabel(option) { return option.name.replace(/^\d{2}\s+/, ""); }
function milestones(project, config) { return fieldByRole(project, config, "milestone").options || []; }
function milestoneOption(project, config, value) {
  const options = milestones(project, config);
  return options.find((option) => option.name === value || milestoneLabel(option) === value || option.id === value);
}
function orderedItems(items, project, config) {
  const opts = milestones(project, config);
  const order = new Map(opts.map((option, index) => [option.name, index]));
  return [...items].sort((a, b) => (order.get(fieldValue(a, config, "milestone")) ?? 999) - (order.get(fieldValue(b, config, "milestone")) ?? 999)
    || numberOrLast(fieldValue(a, config, "priority")) - numberOrLast(fieldValue(b, config, "priority"))
    || a.issue.number - b.issue.number);
}
function numberOrLast(value) { return typeof value === "number" ? value : Number.MAX_SAFE_INTEGER; }
function parseIssueReference(value, label = "Issue") {
  const qualified = String(value ?? "").match(/^([^/#\s]+\/[^/#\s]+)#(\d+)$/);
  if (qualified) return { number: Number(qualified[2]), repository: qualified[1] };
  const number = Number(String(value ?? "").replace(/^#/, ""));
  if (!Number.isSafeInteger(number) || number < 1) throw new Error(`${label} must be a positive issue number or OWNER/REPO#NUMBER.`);
  return { number, repository: null };
}
function boardItem(items, reference) {
  const matches = items.filter((item) => item.issue.number === reference.number
    && (!reference.repository || item.issue.repository?.nameWithOwner?.toLowerCase() === reference.repository.toLowerCase()));
  if (matches.length > 1) throw new Error(`Issue #${reference.number} is ambiguous across configured repositories; use OWNER/REPO#${reference.number}.`);
  return matches[0] || null;
}
function emit(value, json) { console.log(json ? JSON.stringify(value, null, 2) : value); }
function sayPlan(label, rows, dryRun) {
  if (dryRun) console.log(`Dry run: ${label}`);
  for (const row of rows) console.log(`- ${row}`);
}

async function list(gh, config, args) {
  const [project, items] = await Promise.all([gh.project(), gh.projectItems()]);
  const rows = orderedItems(items, project, config).filter((item) => !args.lane || fieldValue(item, config, "lane") === args.lane)
    .map((item) => ({ repository: item.issue.repository?.nameWithOwner, number: item.issue.number, title: item.issue.title, url: item.issue.url,
      milestone: fieldValue(item, config, "milestone"), priority: fieldValue(item, config, "priority"),
      status: fieldValue(item, config, "status"), hold: fieldValue(item, config, "hold"),
      blockers: item.issue.blockedBy.filter((row) => String(row.state).toUpperCase() !== "CLOSED").map((row) => Number(row.number)),
      blockersComplete: item.blockedByComplete, lane: fieldValue(item, config, "lane"), tracker: isTracker(item, config) }));
  emit(args.json ? rows : rows.map((row) => `${row.milestone || "Unmilestoned"} | ${row.priority ?? "unranked"} | ${row.status || "no status"} | ${row.hold || "no hold"} | ${row.blockersComplete ? row.blockers.map((n) => `#${n}`).join(", ") || "unblocked" : "blockers unknown"} | ${row.lane || "no lane"} | ${issueReference(row.repository, row.number)} ${row.title}`).join("\n") || "No board items.", args.json);
}

async function trackerPickupGate(gh, config, issue, issuesByKey) {
  const visited = new Set();
  for (let parent = issue.parent; parent; ) {
    const repository = parent.repository?.nameWithOwner;
    const key = issueReference(repository, parent.number);
    if (!repository || visited.has(key)) return { unknown: true, reason: "tracker ancestry could not be verified" };
    visited.add(key);
    if (!issuesByKey.has(key)) {
      const [owner, repo] = repository.split("/");
      try {
        issuesByKey.set(key, await gh.issue(owner, repo, parent.number));
      } catch {
        issuesByKey.set(key, null);
      }
    }
    const ancestor = issuesByKey.get(key);
    if (!ancestor?.labelsComplete) return { unknown: true, reason: `parent #${parent.number} label read is incomplete` };
    if (ancestor.labels.includes(config.trackerLabel)) {
      if (!ancestor.blockedByComplete) return { unknown: true, reason: `tracker #${parent.number} blocked-by read is incomplete` };
      const open = ancestor.blockedBy.filter((row) => String(row.state).toUpperCase() !== "CLOSED" && row.url !== issue.url);
      if (open.length) return { reason: `tracker #${parent.number} blocked by ${open.map((row) => `#${row.number}`).join(", ")}` };
    }
    parent = ancestor.parent;
  }
  return null;
}

async function next(gh, config, args) {
  const [project, items] = await Promise.all([gh.project(), gh.projectItems()]);
  const ordered = orderedItems(items, project, config);
  const milestoneRanks = new Map(milestones(project, config).map(({ name }) => [
    name, Number(name.match(/^\d+(?=\s)/)?.[0]),
  ]));
  const issuesByKey = new Map(items.map((item) => [issueKey(item), item.issue]));
  const candidates = [];
  const unknown = [];
  const excluded = [];
  for (const item of ordered) {
    const number = item.issue.number;
    const repository = item.issue.repository?.nameWithOwner;
    if (item.issue.state !== "OPEN") { excluded.push({ repository, number, reason: "issue is closed" }); continue; }
    if (isTracker(item, config)) { excluded.push({ repository, number, reason: "tracker" }); continue; }
    if (fieldValue(item, config, "status") !== fieldConfig(config, "status").options.ready) { excluded.push({ repository, number, reason: "not Ready" }); continue; }
    if (fieldValue(item, config, "lane")) {
      const assignedLane = fieldValue(item, config, "lane");
      if (!args.lane || assignedLane === args.lane) excluded.push({ repository, number, reason: "already has a Lane" });
      else excluded.push({ repository, number, reason: `assigned to Lane ${assignedLane}, not requested Lane ${args.lane}` });
      continue;
    }
    if (fieldValue(item, config, "hold")) { excluded.push({ repository, number, reason: `held by ${fieldValue(item, config, "hold")}` }); continue; }
    if (!item.issue.labelsComplete) { unknown.push({ repository, number, reason: "label read is incomplete" }); continue; }
    if (!item.blockedByComplete) { unknown.push({ repository, number, reason: "blocked-by read is incomplete" }); continue; }
    const open = item.issue.blockedBy.filter((row) => String(row.state).toUpperCase() !== "CLOSED");
    if (open.length) { excluded.push({ repository, number, reason: `blocked by ${open.map((row) => `#${row.number}`).join(", ")}` }); continue; }
    const milestone = fieldValue(item, config, "milestone");
    const priority = fieldValue(item, config, "priority");
    if (!Number.isSafeInteger(milestoneRanks.get(milestone))) { excluded.push({ repository, number, reason: "missing numbered milestone" }); continue; }
    if (!Number.isFinite(priority)) { excluded.push({ repository, number, reason: "missing numeric priority" }); continue; }
    const trackerGate = await trackerPickupGate(gh, config, item.issue, issuesByKey);
    if (trackerGate) {
      (trackerGate.unknown ? unknown : excluded).push({ repository, number, reason: trackerGate.reason });
      continue;
    }
    candidates.push({ repository, number, title: item.issue.title, url: item.issue.url, milestone, priority, lane: null, requestedLane: args.lane || null });
  }
  candidates.sort((a, b) => milestoneRanks.get(a.milestone) - milestoneRanks.get(b.milestone)
    || a.priority - b.priority || a.number - b.number);
  const count = args.count === undefined ? 5 : Number(args.count);
  if (!Number.isSafeInteger(count) || count < 1) throw new Error("--count must be a positive integer.");
  const result = { candidates: candidates.slice(0, count), unknown, excluded,
    note: "This reads the board, tracker labels and live issue dependencies. --lane sets the intended recipient context for unassigned candidates; Fleet must still check lane, worktree, and all-work holds before handoff." };
  emit(args.json ? result : ["Eligible candidates:", ...result.candidates.map((row) => `- ${issueReference(row.repository, row.number)} ${row.title} (${row.milestone}, ${row.priority})`),
    "Withheld because GitHub reads are incomplete:", ...(unknown.map((row) => `- ${issueReference(row.repository, row.number)}: ${row.reason}`)),
    "Excluded:", ...excluded.map((row) => `- ${issueReference(row.repository, row.number)}: ${row.reason}`), result.note].join("\n"), args.json);
}

async function check(gh, config, args) {
  const [project, items] = await Promise.all([gh.project(), gh.projectItems()]);
  const ordered = orderedItems(items, project, config);
  const openByKey = new Map(ordered.filter((item) => item.issue.state === "OPEN").map((item) => [issueKey(item), item]));
  const violations = [];
  const rule = (id, item, field, message) => violations.push({ rule: id, repository: item.issue.repository?.nameWithOwner, issue: item.issue.number, field, message });
  const priorities = new Map();
  for (const item of ordered) {
    const tracker = isTracker(item, config);
    const status = fieldValue(item, config, "status");
    const milestone = fieldValue(item, config, "milestone");
    const priority = fieldValue(item, config, "priority");
    if (item.issue.state === "OPEN" && !tracker && (!milestone || priority === null)) {
      rule("missing-rank", item, !milestone ? fieldConfig(config, "milestone").name : fieldConfig(config, "priority").name, "Open non-tracker needs a milestone and priority.");
    }
    if (item.issue.state === "OPEN" && !tracker && status === fieldConfig(config, "status").options.inProgress && !fieldValue(item, config, "lane")) {
      rule("in-progress-no-lane", item, fieldConfig(config, "lane").name, "In Progress issue has no Lane.");
    }
    if (fieldValue(item, config, "hold") && !String(fieldValue(item, config, "notes") || "").trim()) {
      rule("hold-no-notes", item, fieldConfig(config, "notes").name, "Hold needs Notes describing the hold and what lifts it.");
    }
    if ((item.issue.state === "CLOSED" && status !== fieldConfig(config, "status").options.done)
      || (item.issue.state === "OPEN" && status === fieldConfig(config, "status").options.done)) {
      rule("status-state-mismatch", item, fieldConfig(config, "status").name, item.issue.state === "CLOSED" ? "Closed issue is not Done." : "Open issue is marked Done.");
    }
    if (item.issue.state === "OPEN" && !tracker && milestone && priority !== null) {
      const key = `${milestone}:${priority}`;
      if (priorities.has(key)) rule("duplicate-priority", item, fieldConfig(config, "priority").name, `Priority ${priority} is also used by #${priorities.get(key)} in this milestone.`);
      else priorities.set(key, item.issue.number);
    }
  }
  const edges = new Map();
  for (const item of ordered) {
    const blockers = item.issue.blockedBy.filter((blocker) => String(blocker.state).toUpperCase() !== "CLOSED").map((row) => Number(row.number));
    edges.set(issueKey(item), blockers.map((blockerNumber) => `${item.issue.repository?.nameWithOwner || ""}#${blockerNumber}`));
    for (const blockerNumber of blockers) {
      const blocker = openByKey.get(`${item.issue.repository?.nameWithOwner || ""}#${blockerNumber}`);
      if (!blocker) {
        rule("icebox-blocker", item, "Blocked by", `Open blocker #${blockerNumber} is not on the board (icebox).`);
        continue;
      }
      if (isTracker(item, config) || isTracker(blocker, config)) continue;
      const mi = milestones(project, config);
      const targetOrder = new Map(mi.map((option, index) => [option.name, index]));
      const itemMilestoneOrder = targetOrder.get(fieldValue(item, config, "milestone"));
      const blockerMilestoneOrder = targetOrder.get(fieldValue(blocker, config, "milestone"));
      const itemRank = numberOrLast(fieldValue(item, config, "priority"));
      const blockerRank = numberOrLast(fieldValue(blocker, config, "priority"));
      if (itemMilestoneOrder !== undefined && blockerMilestoneOrder !== undefined
        && (itemMilestoneOrder < blockerMilestoneOrder || (itemMilestoneOrder === blockerMilestoneOrder && itemRank < blockerRank))) {
        rule("rank-before-blocker", item, fieldConfig(config, "priority").name, `Item is ranked ahead of open blocker #${blockerNumber}.`);
      }
    }
  }
  const cycleSeen = new Set();
  const cycleActive = new Set();
  function visit(key, stack) {
    if (cycleActive.has(key)) {
      const cycle = stack.slice(stack.indexOf(key));
      if (cycle.length) {
        const item = cycle.map((member) => openByKey.get(member)).filter(Boolean).sort((a, b) => a.issue.number - b.issue.number)[0];
        if (item && !cycleSeen.has(cycle.slice().sort().join(","))) {
          cycleSeen.add(cycle.slice().sort().join(","));
          rule("dependency-cycle", item, "Blocked by", `Dependency cycle includes ${cycle.map((member) => `#${openByKey.get(member)?.issue.number}`).join(" -> ")}.`);
        }
      }
      return;
    }
    if (stack.includes(key) || !openByKey.has(key)) return;
    cycleActive.add(key);
    stack.push(key);
    for (const dependency of edges.get(key) || []) visit(dependency, stack);
    stack.pop();
    cycleActive.delete(key);
  }
  for (const key of openByKey.keys()) visit(key, []);

  const sync = [];
  for (const item of ordered) {
    if (!item.blockedByComplete) continue;
    const expected = item.issue.blockedBy.filter((row) => String(row.state).toUpperCase() !== "CLOSED")
      .map((row) => `#${row.number}`).join(", ");
    if ((fieldValue(item, config, "blockedBy") || "") !== expected) {
      rule("blocked-by-stale", item, fieldConfig(config, "blockedBy").name, `Should be ${expected || "empty"} from native links.`);
      sync.push({ item, expected });
    }
  }
  if (args.fix) {
    const writes = sync.map(({ item, expected }) => ({ repository: item.issue.repository?.nameWithOwner, issue: item.issue.number, field: fieldConfig(config, "blockedBy").name, value: expected }));
    if (!args.json) sayPlan("sync Blocked by from complete native reads", writes.map((row) => `${row.repository ? `${row.repository}#` : "#"}${row.issue}: ${row.field} = ${row.value || "empty"}`), Boolean(args["dry-run"]));
    if (!args["dry-run"]) {
      const project = await gh.project();
      const projectId = project.id;
      const fieldId = fieldByRole(project, config, "blockedBy").id;
      for (const { item, expected } of sync) await withIssueField(item.issue.number, fieldConfig(config, "blockedBy").name, () => setText(gh, projectId, item.id, fieldId, expected));
    }
    if (args.json) {
      console.log(JSON.stringify({ violations, changes: writes, dryRun: Boolean(args["dry-run"]) }, null, 2));
      return;
    }
  }
  emit(args.json ? violations : violations.map((row) => `Rule ${row.rule}: ${row.repository ? `${row.repository}#${row.issue}` : `#${row.issue}`}, ${row.field}: ${row.message}`).join("\n") || "No hygiene issues.", args.json);
}

async function add(gh, config, positionals, args) {
  const reference = parseIssueReference(positionals[0]);
  const number = reference.number;
  const { project, items, target, placement } = await preparePlacement(gh, config, reference, args);
  if (boardItem(items, reference)) throw new Error(`Issue #${number} is already on the project board.`);
  const issue = await locateIssue(gh, config, reference);
  const tracker = issue.labels.includes(config.trackerLabel);
  const status = fieldConfig(config, "status").options.ready;
  const priority = tracker ? null : priorityForInsertion(items, project, config, target, placement, null);
  const plan = [`Add issue #${number} to project ${project.title}.`, `Set ${fieldConfig(config, "status").name} = ${status}.`,
    `Set ${fieldConfig(config, "milestone").name} = ${target.name}.`, tracker ? `Leave ${fieldConfig(config, "priority").name} empty because tracker issues are exempt from ranking.` : `Set ${fieldConfig(config, "priority").name} = ${priority}.`];
  sayPlan(`add #${number}`, plan, Boolean(args["dry-run"]));
  if (args["dry-run"]) return;
  const itemId = gh.graphql(`mutation AddBacklogItem($project: ID!, $content: ID!) {
    addProjectV2ItemById(input: { projectId: $project, contentId: $content }) { item { id } }
  }`, { project: project.id, content: issue.id }).addProjectV2ItemById.item.id;
  await withIssueField(number, fieldConfig(config, "status").name, () => setSelect(gh, project.id, itemId, fieldByRole(project, config, "status").id, findOption(fieldByRole(project, config, "status"), status).id));
  await withIssueField(number, fieldConfig(config, "milestone").name, () => setSelect(gh, project.id, itemId, fieldByRole(project, config, "milestone").id, target.id));
  if (!tracker) await withIssueField(number, fieldConfig(config, "priority").name, () => setNumber(gh, project.id, itemId, fieldByRole(project, config, "priority").id, priority));
}

async function remove(gh, config, positionals, args) {
  const reference = parseIssueReference(positionals[0]);
  const number = reference.number;
  const project = await gh.project();
  const item = boardItem(await gh.projectItems(), reference);
  if (!item) throw new Error(`Issue #${number}, field "Project board membership": issue is not on the project board.`);
  sayPlan(`remove #${number} to the icebox`, [`Remove ${issueName(item)} from ${project.title}.`], Boolean(args["dry-run"]));
  if (!args["dry-run"]) gh.graphql(`mutation RemoveBacklogItem($project: ID!, $item: ID!) {
    deleteProjectV2Item(input: { projectId: $project, itemId: $item }) { deletedItemId }
  }`, { project: project.id, item: item.id });
}

async function move(gh, config, positionals, args) {
  const reference = parseIssueReference(positionals[0]);
  const number = reference.number;
  const { project, items, target, placement } = await preparePlacement(gh, config, reference, args, true);
  const item = boardItem(items, reference);
  if (!item) throw new Error(`Issue #${number}, field "Project board membership": issue is not on the project board. Use backlog add to approve it.`);
  if (isTracker(item, config)) throw new Error(`Issue #${number}, field "${fieldConfig(config, "priority").name}": trackers are exempt from ranking and cannot be moved in pickup order.`);
  const priority = priorityForInsertion(items, project, config, target, placement, item.id);
  const rows = [`Set ${issueName(item)} ${fieldConfig(config, "milestone").name} = ${target.name}.`, `Set ${fieldConfig(config, "priority").name} = ${priority}.`];
  const renumber = placement.renumber || [];
  for (const row of renumber) rows.push(`Renumber #${row.number} to ${row.priority}.`);
  sayPlan(`move #${number}`, rows, Boolean(args["dry-run"]));
  if (args["dry-run"]) return;
  const projectId = project.id;
  await withIssueField(number, fieldConfig(config, "milestone").name, () => setSelect(gh, projectId, item.id, fieldByRole(project, config, "milestone").id, target.id));
  for (const row of renumber) await withIssueField(row.number, fieldConfig(config, "priority").name, () => setNumber(gh, projectId, row.itemId, fieldByRole(project, config, "priority").id, row.priority));
  await withIssueField(number, fieldConfig(config, "priority").name, () => setNumber(gh, projectId, item.id, fieldByRole(project, config, "priority").id, priority));
}

async function preparePlacement(gh, config, reference, args, requireExisting = false) {
  const project = await gh.project();
  const items = await gh.projectItems();
  const targetValue = args.milestone;
  if (!targetValue) throw new Error("Use --milestone NAME.");
  const target = milestoneOption(project, config, targetValue);
  if (!target) throw new Error(`Milestone "${targetValue}" does not exist. Run backlog milestone add first.`);
  const item = boardItem(items, reference);
  if (requireExisting && !item) throw new Error(`Issue #${reference.number}, field "Project board membership": issue is not on the project board.`);
  const placement = parsePlacement(args);
  return { project, items, target, placement, item };
}

function parsePlacement(args) {
  const modes = ["before", "after", "top", "bottom"].filter((key) => args[key] !== undefined && args[key] !== true);
  const positionalModes = ["top", "bottom"].filter((key) => args[key]);
  const count = modes.length + positionalModes.length;
  if (count !== 1) throw new Error("Choose exactly one of --before ISSUE, --after ISSUE, --top, or --bottom.");
  if (args.before !== undefined) return { kind: "before", issue: parseIssueReference(args.before, "Reference issue") };
  if (args.after !== undefined) return { kind: "after", issue: parseIssueReference(args.after, "Reference issue") };
  return { kind: args.top ? "top" : args.bottom ? "bottom" : modes[0] };
}

function priorityForInsertion(items, project, config, target, placement, excludedItemId) {
  const targetItems = items.filter((item) => item.id !== excludedItemId && fieldValue(item, config, "milestone") === target.name)
    .sort((a, b) => numberOrLast(fieldValue(a, config, "priority")) - numberOrLast(fieldValue(b, config, "priority")) || a.issue.number - b.issue.number);
  let index;
  if (placement.kind === "top") index = 0;
  else if (placement.kind === "bottom") index = targetItems.length;
  else {
    const matches = targetItems.map((item, index) => ({ item, index })).filter(({ item }) => item.issue.number === placement.issue.number
      && (!placement.issue.repository || item.issue.repository?.nameWithOwner?.toLowerCase() === placement.issue.repository.toLowerCase()));
    if (matches.length > 1) throw new Error(`Reference issue #${placement.issue.number} is ambiguous; use OWNER/REPO#${placement.issue.number}.`);
    const ref = matches[0]?.index ?? -1;
    if (ref < 0) throw new Error(`Reference issue #${placement.issue.number} is not in milestone "${milestoneLabel(target)}".`);
    index = placement.kind === "before" ? ref : ref + 1;
  }
  if (!targetItems.length) return 100;
  const prevValue = index ? fieldValue(targetItems[index - 1], config, "priority") : null;
  const nextValue = index < targetItems.length ? fieldValue(targetItems[index], config, "priority") : null;
  const prev = prevValue === null ? null : Number(prevValue);
  const next = nextValue === null ? null : Number(nextValue);
  const hasUnrankedNeighbor = (index > 0 && !Number.isFinite(prev)) || (index < targetItems.length && !Number.isFinite(next));
  if (prev === null && next === null && !hasUnrankedNeighbor) return 100;
  if (!hasUnrankedNeighbor && prev === null) return next - 100;
  if (!hasUnrankedNeighbor && next === null) return prev + 100;
  if (!hasUnrankedNeighbor && next - prev > 1) return Math.floor((prev + next) / 2);
  const sorted = [...targetItems];
  const plan = [];
  for (let i = 0; i < sorted.length; i++) {
    const priority = (i < index ? i + 1 : i + 2) * 100;
    plan.push({ number: sorted[i].issue.number, itemId: sorted[i].id, priority });
  }
  placement.renumber = plan;
  return (index + 1) * 100;
}

async function hold(gh, config, positionals, args) {
  const [action, issueRaw] = positionals;
  const reference = parseIssueReference(issueRaw);
  const number = reference.number;
  const project = await gh.project();
  const item = boardItem(await gh.projectItems(), reference);
  if (!item) throw new Error(`Issue #${number} is not on the project board; field "${fieldConfig(config, "hold").name}" cannot be changed.`);
  if (action === "set") {
    const by = String(args.by || "").toLowerCase();
    const optionName = by === "operator" ? fieldConfig(config, "hold").options.operator : by === "fleet" ? fieldConfig(config, "hold").options.fleet : null;
    if (!optionName) throw new Error("Use hold set ISSUE --by operator|fleet --note TEXT.");
    const note = String(args.note || "").replace(/[\r\n]+/g, " ").trim();
    if (!note) throw new Error(`Issue #${number}, field "${fieldConfig(config, "notes").name}": a hold note is required.`);
    const option = findOption(fieldByRole(project, config, "hold"), optionName);
    const currentHold = fieldValue(item, config, "hold");
    const noteField = fieldConfig(config, "notes").name;
    const oldNotes = String(fieldValue(item, config, "notes") || "");
    const current = parseHoldNotes(oldNotes);
    if (currentHold && !current[currentHold]) current[currentHold] = "Existing hold; details retained in Notes.";
    current[by === "operator" ? "Operator" : "Fleet"] = note;
    const newHold = current.Operator ? fieldConfig(config, "hold").options.operator : fieldConfig(config, "hold").options.fleet;
    const newNotes = [...current.base, ...["Fleet", "Operator"].filter((actor) => current[actor]).map((actor) => `Hold by ${actor}: ${current[actor]}`)].join("\n");
    const plan = [`Set issue #${number} ${fieldConfig(config, "hold").name} = ${newHold}.`, `Set issue #${number} ${noteField} = ${newNotes}.`];
    sayPlan(`set hold on #${number}`, plan, Boolean(args["dry-run"]));
    if (!args["dry-run"]) {
      const selected = findOption(fieldByRole(project, config, "hold"), newHold);
      await withIssueField(number, fieldConfig(config, "hold").name, () => setSelect(gh, project.id, item.id, fieldByRole(project, config, "hold").id, selected.id));
      await withIssueField(number, noteField, () => setText(gh, project.id, item.id, fieldByRole(project, config, "notes").id, newNotes));
    }
    return;
  }
  if (action === "clear") {
    const actor = String(args.by || "fleet").toLowerCase();
    if (!["fleet", "operator"].includes(actor)) throw new Error("Use hold clear ISSUE [--by fleet|operator].");
    const targetActor = actor === "operator" ? "Operator" : "Fleet";
    const currentHold = fieldValue(item, config, "hold");
    const noteField = fieldConfig(config, "notes").name;
    const oldNotes = String(fieldValue(item, config, "notes") || "");
    const parsed = parseHoldNotes(oldNotes);
    delete parsed[targetActor];
    const newNotes = [...parsed.base, ...["Fleet", "Operator"].filter((name) => parsed[name]).map((name) => `Hold by ${name}: ${parsed[name]}`)].join("\n");
    const remainingActor = parsed.Operator ? "Operator" : parsed.Fleet ? "Fleet" : null;
    const currentActor = currentHold === fieldConfig(config, "hold").options.operator ? "Operator" : currentHold === fieldConfig(config, "hold").options.fleet ? "Fleet" : null;
    const resultActor = remainingActor || (currentActor && currentActor !== targetActor ? currentActor : null);
    const plan = resultActor
      ? [`Keep issue #${number} ${fieldConfig(config, "hold").name} = ${resultActor}.`, `Set issue #${number} ${noteField} = ${newNotes || "empty"}.`]
      : [`Clear issue #${number} ${fieldConfig(config, "hold").name}.`, `Set issue #${number} ${noteField} = ${newNotes || "empty"}.`];
    sayPlan(`clear ${targetActor} hold on #${number}`, plan, Boolean(args["dry-run"]));
    if (!args["dry-run"]) {
      const holdField = fieldByRole(project, config, "hold");
      if (resultActor) await withIssueField(number, holdField.name, () => setSelect(gh, project.id, item.id, holdField.id, findOption(holdField, fieldConfig(config, "hold").options[resultActor.toLowerCase()]).id));
      else await withIssueField(number, holdField.name, () => clearField(gh, project.id, item.id, holdField.id));
      if (newNotes) await withIssueField(number, noteField, () => setText(gh, project.id, item.id, fieldByRole(project, config, "notes").id, newNotes));
      else await withIssueField(number, noteField, () => clearField(gh, project.id, item.id, fieldByRole(project, config, "notes").id));
    }
    return;
  }
  throw new Error("Use backlog hold set ISSUE or backlog hold clear ISSUE.");
}

function parseHoldNotes(text) {
  const result = { base: [], Fleet: null, Operator: null };
  for (const line of String(text || "").split("\n")) {
    const match = line.match(/^Hold by (Fleet|Operator):\s*(.*)$/);
    if (match) result[match[1]] = match[2];
    else if (line.trim()) result.base.push(line);
  }
  return result;
}

async function depend(gh, config, positionals, args) {
  const [action, issueRaw] = positionals;
  const reference = parseIssueReference(issueRaw);
  const blockerReference = parseIssueReference(args["blocked-by"], "Blocked-by issue");
  const number = reference.number;
  const blockedBy = blockerReference.number;
  if (number === blockedBy && (!reference.repository || !blockerReference.repository || reference.repository.toLowerCase() === blockerReference.repository.toLowerCase())) throw new Error(`Issue #${number} cannot depend on itself.`);
  const item = boardItem(await gh.projectItems(), reference);
  const ownerRepo = item?.issue.repository?.nameWithOwner || await repoForIssue(gh, config, reference);
  const blocker = await locateIssue(gh, config, blockerReference);
  const blockerRepo = blocker.repository.nameWithOwner;
  if (ownerRepo.toLowerCase() !== blockerRepo.toLowerCase()) throw new Error(`Issue #${blockedBy} is in ${blockerRepo}; GitHub blocked-by links must be in the same repository as #${number}.`);
  const [owner, repo] = ownerRepo.split("/");
  const method = action === "add" ? "POST" : action === "remove" ? "DELETE" : null;
  if (!method) throw new Error("Use backlog depend add|remove ISSUE --blocked-by ISSUE.");
  const dependencyPath = `repos/${owner}/${repo}/issues/${number}/dependencies/blocked_by`;
  const requestPath = action === "remove" ? `${dependencyPath}/${blocker.databaseId}` : dependencyPath;
  sayPlan(`${action} dependency #${number} blocked by #${blockedBy}`,
    [action === "remove" ? `DELETE ${requestPath} with no request body.` : `POST ${requestPath} with issue_id for #${blockedBy}.`], Boolean(args["dry-run"]));
  if (!args["dry-run"]) {
    try {
      const path = action === "remove" ? `${dependencyPath}/${blocker.databaseId}` : dependencyPath;
      gh.rest(path, { method, ...(action === "add" ? { body: { issue_id: blocker.databaseId } } : {}) });
    }
    catch (error) { throw new Error(`Issue #${number}, field "Blocked by": ${error.message}`); }
  }
}

async function milestone(gh, config, positionals, args) {
  const [action, ...rest] = positionals;
  const project = await gh.project();
  const field = fieldByRole(project, config, "milestone");
  const options = [...(field.options || [])];
  const find = (name) => {
    const found = options.find((option) => option.name === name || milestoneLabel(option) === name || option.id === name);
    if (!found) throw new Error(`Milestone "${name}" does not exist.`);
    return found;
  };
  let changed;
  if (action === "add") {
    const name = args.name;
    if (!name) throw new Error("Use milestone add --name NAME.");
    if (options.some((option) => milestoneLabel(option).toLowerCase() === name.toLowerCase())) throw new Error(`Milestone "${name}" already exists.`);
    const insertion = optionInsertion(options, args, milestoneLabel);
    const row = { name, description: String(args.description || "") };
    options.splice(insertion, 0, row);
    changed = options.map((option, index) => ({ ...option, name: numberedName(milestoneLabel(option), index + 1) }));
  } else if (action === "rename" || action === "describe") {
    const old = find(rest[0]);
    const index = options.findIndex((option) => option.id === old.id);
    if (action === "rename") {
      if (!args.name) throw new Error("Use milestone rename NAME --name NEW.");
      options[index] = { ...old, name: numberedName(args.name, index + 1) };
    } else {
      if (args.text === undefined) throw new Error("Use milestone describe NAME --text TEXT.");
      options[index] = { ...old, description: args.text };
    }
    changed = options.map((option, index) => ({ ...option, name: numberedName(milestoneLabel(option), index + 1) }));
  } else if (action === "order") {
    const names = rest;
    if (!names.length || names.length !== options.length) throw new Error(`milestone order requires all ${options.length} milestone names exactly once.`);
    const next = names.map(find);
    if (new Set(next.map((option) => option.id)).size !== options.length) throw new Error("milestone order repeats a milestone.");
    changed = next.map((option, index) => ({ ...option, name: numberedName(milestoneLabel(option), index + 1) }));
  } else throw new Error("Use backlog milestone add|rename|describe|order.");
  const payload = changed.map((option) => `${option.name}${option.description ? ` (${option.description})` : ""}`);
  sayPlan(`update all options for ${field.name}`, [`Submit every option in order: ${payload.join("; ")}.`, "Each existing option retains its id and every item value remains attached."], Boolean(args["dry-run"]));
  if (!args["dry-run"]) {
    const singleSelectOptions = changed.map((option) => ({ ...(option.id ? { id: option.id } : {}), name: option.name, color: option.color || "GRAY", description: option.description || "" }));
    gh.graphql(`mutation UpdateMilestoneOptions($field: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]!) {
      updateProjectV2Field(input: { fieldId: $field, singleSelectOptions: $options }) { projectV2Field { ... on ProjectV2SingleSelectField { id } } }
    }`, { field: field.id, options: singleSelectOptions });
  }
}

function numberedName(name, index) { return `${String(index).padStart(2, "0")} ${name}`; }
function optionInsertion(options, args, labeler) {
  const before = args.before;
  const after = args.after;
  if (Boolean(before) === Boolean(after)) throw new Error("Choose exactly one of --before NAME or --after NAME.");
  const index = options.findIndex((option) => option.name === before || labeler(option) === before);
  const afterIndex = options.findIndex((option) => option.name === after || labeler(option) === after);
  if (before && index < 0) throw new Error(`Milestone "${before}" does not exist.`);
  if (after && afterIndex < 0) throw new Error(`Milestone "${after}" does not exist.`);
  return before ? index : afterIndex + 1;
}

function findOption(field, name) {
  const option = field.options?.find((candidate) => candidate.name === name);
  if (!option) throw new Error(`Field "${field.name}" has no option "${name}".`);
  return option;
}

async function setSelect(gh, project, item, field, option) {
  gh.graphql(`mutation BacklogSetSelect($project: ID!, $item: ID!, $field: ID!, $option: String!) {
    updateProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field, value: { singleSelectOptionId: $option } }) { projectV2Item { id } }
  }`, { project, item, field, option });
}
async function setNumber(gh, project, item, field, value) {
  gh.graphql(`mutation BacklogSetNumber($project: ID!, $item: ID!, $field: ID!, $value: Float!) {
    updateProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field, value: { number: $value } }) { projectV2Item { id } }
  }`, { project, item, field, value });
}
async function setText(gh, project, item, field, value) {
  gh.graphql(`mutation BacklogSetText($project: ID!, $item: ID!, $field: ID!, $value: String!) {
    updateProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field, value: { text: $value } }) { projectV2Item { id } }
  }`, { project, item, field, value });
}
async function clearField(gh, project, item, field) {
  gh.graphql(`mutation BacklogClearField($project: ID!, $item: ID!, $field: ID!) {
    clearProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field }) { projectV2Item { id } }
  }`, { project, item, field });
}
async function withIssueField(number, field, action) {
  try { return await action(); }
  catch (error) { throw new Error(`Issue #${number}, field "${field}": ${error.message}`); }
}
async function locateIssue(gh, config, reference) {
  if (typeof reference === "number") reference = { number: reference, repository: null };
  const found = [];
  for (const repository of config.repositories) {
    const ownerRepo = `${repository.owner}/${repository.name}`;
    if (reference.repository && ownerRepo.toLowerCase() !== reference.repository.toLowerCase()) continue;
    const issue = await gh.issue(repository.owner, repository.name, reference.number);
    if (issue) found.push({ ...issue, repository: { nameWithOwner: ownerRepo } });
  }
  if (found.length > 1) throw new Error(`Issue #${reference.number} is ambiguous across configured repositories; use OWNER/REPO#${reference.number}.`);
  if (found.length === 1) return found[0];
  throw new Error(`Issue #${reference.number} was not found in the configured repository${reference.repository ? ` ${reference.repository}` : "s"}.`);
}
async function repoForIssue(gh, config, reference) {
  const issue = await locateIssue(gh, config, reference);
  return issue.repository.nameWithOwner;
}
