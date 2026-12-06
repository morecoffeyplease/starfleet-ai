import fs from "node:fs";
import path from "node:path";

const statuses = { tracker: "Tracker", ready: "Ready", owned: "Owned", inProgress: "In Progress", waiting: "Waiting", done: "Done", todo: "To do" };
const readyRoomApprovalLabels = ["ready-room:approved", "ready-room:blocker-fix", "ready-room:investigate-only"];

export async function migrate(gh, config, argv, globalArgs) {
  const [action, ...rest] = argv;
  if (action === "preview") return preview(gh, config, globalArgs);
  if (action === "apply") return apply(gh, config, globalArgs);
  if (action === "undo") return undo(gh, config, globalArgs);
  throw new Error("Use backlog migrate preview --out FILE, migrate apply --file FILE, or migrate undo --file MANIFEST.");
}

function viewSetupInstructions(config) {
  const { milestone, priority, status, blockedBy } = config.fields;
  return `Turn off Show hierarchy in "${config.views.backlog}" and sort by "${milestone.name}" then "${priority.name}". `
    + `Keep "${status.name}" visible and hide the legacy "${blockedBy.name}" text field. `
    + `Use "${config.views.trackers}" for umbrella issues and sort it by "${milestone.name}".`;
}

async function preview(gh, config, args) {
  if (!args.out) throw new Error("Use backlog migrate preview --out FILE.");
  let project = await gh.project();
  const boardItems = await gh.projectItems();
  const repositories = new Map();
  for (const repository of config.repositories) {
    const key = `${repository.owner}/${repository.name}`;
    repositories.set(key, await gh.repositoryIssues(repository.owner, repository.name));
  }
  const rows = [];
  const milestoneRows = [];
  for (const [repo, issues] of repositories) {
    const byNumber = new Map(issues.map((issue) => [issue.number, { ...issue, repo }]));
    const boardByNumber = new Map(boardItems.filter((item) => item.issue.repository?.nameWithOwner === repo).map((item) => [item.issue.number, item]));
    const parentMap = new Map();
    for (const issue of issues) if (issue.parent?.number) parentMap.set(issue.number, Number(issue.parent.number));
    const milestoneIssues = issues.filter((issue) => issue.labels.includes("ready-room:milestone"));
    const milestoneNumbers = new Set(milestoneIssues.map((issue) => issue.number));
    const belongsToMilestone = (issue) => {
      let parent = parentMap.get(issue.number);
      const seen = new Set();
      while (parent && !seen.has(parent)) {
        if (milestoneNumbers.has(parent)) return parent;
        seen.add(parent);
        parent = parentMap.get(parent);
      }
      return null;
    };
    const orderedMilestones = orderMilestones(milestoneIssues);
    orderedMilestones.forEach((issue) => {
      if (milestoneRows.some((row) => row.title === issue.title)) return;
      milestoneRows.push({ repo, number: issue.number, title: issue.title, optionName: `${String(milestoneRows.length + 1).padStart(2, "0")} ${issue.title}`, description: section(issue.body, "Done means") });
    });
    for (const issue of issues) {
      const board = boardByNumber.get(issue.number);
      const labels = new Set(issue.labels);
      const parentMilestone = belongsToMilestone(issue);
      const readyRoomLabels = issue.labels.filter((label) => label.startsWith("ready-room:"));
      const approvalLabel = readyRoomApprovalLabels.find((label) => labels.has(label)) || null;
      const unapprovedMilestoneMember = !board && Boolean(parentMilestone) && !approvalLabel;
      const inReadyRoom = Boolean(parentMilestone) || Boolean(approvalLabel);
      const oldStatus = board?.fields[config.migration.legacyFields.status] ?? null;
      const isTracker = String(oldStatus || "").toLowerCase() === String(config.migration.statuses?.tracker || statuses.tracker).toLowerCase()
        || labels.has(config.trackerLabel);
      if (!board && !inReadyRoom && !isTracker) continue;
      const oldMilestone = board?.fields[config.migration.legacyFields.milestone] ?? null;
      const targetMilestone = parentMilestone ? byNumber.get(parentMilestone)?.title : oldMilestone;
      const nextMilestone = targetMilestone ? numberedMilestone(targetMilestone, milestoneRows) : null;
      const oldPriority = board?.fields[config.migration.legacyFields.priority] ?? null;
      const milestoneHold = parentMilestone && byNumber.get(parentMilestone)?.labels.includes("ready-room:on-hold");
      const oldHold = board?.fields[config.migration.legacyFields.hold] || (labels.has("ready-room:on-hold") || milestoneHold ? "Operator" : null);
      const oldNotes = board?.fields[config.migration.legacyFields.notes] ?? null;
      const oldLane = board?.fields[config.migration.legacyFields.lane] ?? null;
      const row = {
        repo, number: issue.number, title: issue.title, url: issue.url, state: issue.state,
        boardItemId: board?.id || null, contentId: issue.id,
        readyRoomLabels, readyRoomApprovalLabel: approvalLabel,
        old: { status: oldStatus, milestone: oldMilestone, priority: oldPriority, hold: oldHold, notes: oldNotes, lane: oldLane, tracker: labels.has(config.trackerLabel), trackerLabel: labels.has(config.trackerLabel) ? config.trackerLabel : null },
        next: { status: null, milestone: nextMilestone,
          priority: null, hold: normalizeHold(oldHold, config), notes: oldNotes, lane: oldLane, tracker: isTracker || labels.has(config.trackerLabel), trackerLabel: isTracker || labels.has(config.trackerLabel) ? config.trackerLabel : null },
        membershipAction: !board ? "add" : "stay", action: "stay", disposition: "mapped", reason: "Ready Room membership or existing board item.", requiresOperatorDecision: false,
      };
      if (board && row.old.milestone && row.next.milestone
        && row.old.milestone.replace(/^\d{2}\s+/, "") !== row.next.milestone.replace(/^\d{2}\s+/, "")) row.membershipAction = "move";
      const oldStatusNormalized = String(oldStatus || "").toLowerCase();
      const options = { ...statuses, ...(config.migration.statuses || {}) };
      // Migration order follows the approved decision: tracker, closed, then dispatch state.
      if (isTracker) {
        row.next.tracker = true;
        row.reason = "Tracker label is applied before any icebox decision.";
      }
      if (unapprovedMilestoneMember) {
        row.membershipAction = "not-approved";
        row.action = "not-approved";
        row.disposition = "not-approved-ready-room-member";
        row.discrepancy = true;
        row.reason = `Ready Room member is not approved (${readyRoomLabels.join(", ") || "no Ready Room label"}); remains in the icebox.`;
      } else if (issue.state === "CLOSED") {
        row.next.status = config.fields.status.options.done;
        row.action = "stay";
        row.reason = "Closed issue becomes Done regardless of its old Dispatch value.";
      } else if (isTracker) {
        row.next.status = config.fields.status.options.ready;
        row.action = "stay";
        row.reason = "Tracker is labeled and stays on the board before any icebox decision.";
      } else if (!board && parentMilestone && approvalLabel) {
        row.next.status = config.fields.status.options.ready;
        row.disposition = approvalLabel === "ready-room:investigate-only" ? "approved-investigation-only" : "ready-room-approved";
        row.action = "stay";
        row.reason = `Ready Room label ${approvalLabel} approves adding this issue as Ready in ${row.next.milestone}.`;
        if (approvalLabel === "ready-room:investigate-only") {
          row.next.notes = [row.next.notes, "Approved for investigation only."].filter(Boolean).join("\n");
          row.discrepancy = true;
        }
      } else if (oldStatusNormalized === String(options.done).toLowerCase()) {
        row.action = "review";
        row.disposition = "operator-review-open-done";
        row.requiresOperatorDecision = true;
        row.reason = "Open issue was marked Done; operator must choose its new Status and disposition.";
      } else if (oldStatusNormalized === String(options.ready).toLowerCase()) {
        row.next.status = config.fields.status.options.ready;
        row.reason = "Ready maps to Ready.";
      } else if ([options.owned, options.inProgress, options.waiting].some((value) => oldStatusNormalized === String(value).toLowerCase()) && oldLane) {
        row.next.status = config.fields.status.options.inProgress;
        row.reason = "Owned, In Progress, or Waiting with a Lane maps to In Progress.";
      } else if ([options.owned, options.inProgress].some((value) => oldStatusNormalized === String(value).toLowerCase())) {
        row.action = "review";
        row.disposition = "operator-review-missing-lane";
        row.requiresOperatorDecision = true;
        row.reason = "In Progress without a Lane; operator must choose its Lane and disposition.";
      } else if (oldStatusNormalized === String(options.waiting).toLowerCase()) {
        const approved = ["ready-room:approved", "ready-room:investigate-only", "ready-room:blocker-fix"].some((label) => labels.has(label));
        if (approved) {
          row.next.status = config.fields.status.options.ready;
          row.disposition = row.next.hold ? "approved-waiting-with-evidenced-hold" : "operator-review-no-hold-inferred";
          row.action = "stay";
          row.requiresOperatorDecision = !row.next.hold;
          row.reason = row.next.hold ? "Approved Waiting item without a Lane maps to Ready with its evidenced Hold." : "Approved Waiting item without a Lane maps to Ready for review; no hold is inferred.";
        } else {
          row.action = "review";
          row.disposition = "operator-review-approval";
          row.requiresOperatorDecision = true;
          row.reason = "Waiting item without a Lane has no Ready Room approval label; operator must choose its disposition.";
        }
      } else if (oldStatusNormalized === String(options.todo).toLowerCase()) {
        row.action = "icebox";
        row.membershipAction = "icebox";
        row.disposition = "confirm-icebox";
        row.requiresOperatorDecision = true;
        row.reason = "Open Todo item is proposed for the icebox and requires explicit operator confirmation.";
      } else {
        row.action = "review";
        row.disposition = "operator-review-unknown-dispatch";
        row.requiresOperatorDecision = true;
        row.reason = `Dispatch value "${oldStatus}" has no migration mapping.`;
      }
      if (targetMilestone && !row.next.milestone && row.action !== "icebox") {
        row.action = "review";
        row.disposition = "operator-review-missing-milestone";
        row.requiresOperatorDecision = true;
        row.reason = `Milestone "${targetMilestone}" has no matching Ready Room milestone record.`;
      }
      rows.push(row);
    }
    for (const issue of milestoneIssues) {
      if (!issue.blockedByComplete) throw new Error(`Issue #${issue.number}, field "Blocked by": migration could not read all milestone dependencies.`);
    }
  }
  assignNewPriorities(rows);
  const discrepancies = rows.filter((row) => row.discrepancy || row.reason.includes("marked Done") || row.reason.includes("without a Lane"));
  const data = { version: 1, createdAt: new Date().toISOString(), project: config.project, boardTitle: project.title, trackerLabel: config.trackerLabel,
    approved: false, applied: false, milestones: milestoneRows,
    priorityRule: "Within each milestone, lower old Priority comes first; equal or missing old Priority uses issue number ascending, then repository name ascending. Missing old Priority values follow numeric values.",
    discrepancies, rows,
    requiredViews: { backlog: "-closed:<@today-7d -label:" + config.trackerLabel, trackers: "-closed:<@today-7d label:" + config.trackerLabel },
    manualStep: viewSetupInstructions(config) };
  const output = args.out;
  if (args["dry-run"]) {
    console.log(`Dry run: would write ${rows.length} issue rows and ${discrepancies.length} discrepancies to ${output}.`);
    console.log(`- Would write the companion undo manifest to ${output}.undo.json.`);
    return;
  }
  const undoFile = `${output}.undo.json`;
  if (fs.existsSync(output) || fs.existsSync(undoFile)) throw new Error(`Refusing to overwrite an existing preview or undo manifest at ${output} or ${undoFile}. Choose a new output path.`);
  const undo = await snapshotUndo(gh, config, data);
  undo.preview = path.resolve(output);
  undo.previewed = true;
  undo.applied = false;
  undo.createdAt = new Date().toISOString();
  fs.mkdirSync(path.dirname(path.resolve(output)), { recursive: true });
  fs.writeFileSync(undoFile, `${JSON.stringify(undo, null, 2)}\n`, { encoding: "utf8", flag: "wx" });
  fs.writeFileSync(output, serializePreview(data, output), { encoding: "utf8", flag: "wx" });
  console.log(`Wrote migration preview for ${rows.length} issues to ${output}.`);
  console.log(`Wrote undo manifest with the current field values and order to ${undoFile}.`);
  console.log(`Discrepancies: ${discrepancies.length}. Icebox proposals require approvedAction: "icebox" before apply.`);
}

function orderMilestones(milestones) {
  const byId = new Map(milestones.map((issue) => [issue.number, issue]));
  const done = new Set();
  const result = [];
  const remaining = [...milestones];
  while (remaining.length) {
    let readyIndex = remaining.findIndex((issue) => issue.blockedBy.filter((row) => byId.has(Number(row.number))).every((row) => done.has(Number(row.number))));
    if (readyIndex < 0) readyIndex = 0;
    const [selected] = remaining.splice(readyIndex, 1);
    result.push(selected);
    done.add(selected.number);
  }
  return result;
}

function numberedMilestone(name, milestoneRows) {
  const title = String(name).replace(/^\d{2}\s+/, "");
  return milestoneRows.find((row) => row.title === title)?.optionName || null;
}
function normalizeHold(value, config) {
  if (!value) return null;
  const text = String(value).toLowerCase();
  if (text.includes("operator")) return config.fields.hold.options.operator;
  if (text.includes("fleet")) return config.fields.hold.options.fleet;
  return null;
}
function section(body, heading) {
  const match = String(body || "").match(new RegExp(`^## ${heading}\\s*\\n([\\s\\S]*?)(?=^## |\\s*$)`, "m"));
  return match?.[1]?.trim() || "";
}
function assignNewPriorities(rows) {
  const groups = new Map();
  for (const row of rows) {
    if (row.action === "icebox" || row.action === "not-approved" || row.next.tracker || !row.next.milestone) continue;
    const key = row.next.milestone;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  for (const group of groups.values()) {
    group.sort((a, b) => compareOldPriority(a.old.priority, b.old.priority) || a.number - b.number || a.repo.localeCompare(b.repo));
    group.forEach((row, index) => { row.next.priority = (index + 1) * 100; });
  }
}
function compareOldPriority(left, right) {
  const a = numberValue(left);
  const b = numberValue(right);
  return a < b ? -1 : a > b ? 1 : 0;
}
function numberValue(value) {
  if (value === null || value === undefined || value === "") return Number.POSITIVE_INFINITY;
  const number = Number(value);
  return Number.isFinite(number) ? number : Number.POSITIVE_INFINITY;
}

function serializePreview(data, output) {
  if (output.toLowerCase().endsWith(".json")) return `${JSON.stringify(data, null, 2)}\n`;
  const lines = ["# Backlog migration preview", "", `Project: ${data.project.owner} / ${data.project.number} (${data.boardTitle})`,
    `Created: ${data.createdAt}`, "", "Set `approved` to `true` in the data block after review.", "", "## Discrepancies", ""];
  if (!data.discrepancies.length) lines.push("None.");
  else for (const row of data.discrepancies) lines.push(`- ${row.repo}#${row.number} ${row.title}: ${row.reason}`);
  lines.push("", `Priority order: ${data.priorityRule}`, "", "## Per-issue preview", "", "| Issue | Ready Room labels | Old Status | New Status | Old milestone | New milestone | Old priority | New priority | Old hold | New hold | Notes | Lane | Tracker | Action |", "| --- | --- | --- | --- | --- | --- | --- | ---: | --- | --- | --- | --- | --- | --- |");
  for (const row of data.rows) lines.push(`| ${row.repo}#${row.number} ${escapeCell(row.title)} | ${escapeCell(row.readyRoomLabels?.join(", "))} | ${escapeCell(row.old.status)} | ${escapeCell(row.next.status)} | ${escapeCell(row.old.milestone)} | ${escapeCell(row.next.milestone)} | ${escapeCell(row.old.priority)} | ${escapeCell(row.next.priority)} | ${escapeCell(row.old.hold)} | ${escapeCell(row.next.hold)} | ${escapeCell(row.next.notes)} | ${escapeCell(row.next.lane)} | ${row.next.tracker ? "yes" : "no"} | ${row.membershipAction}: ${row.action} - ${escapeCell(row.reason)} |`);
  lines.push("", "## Required views", "", `- Backlog filter: \`${data.requiredViews.backlog}\``, `- Trackers filter: \`${data.requiredViews.trackers}\``,
    `- Manual step: ${data.manualStep}`, "", "Edit the JSON block to record operator decisions, then set `approved` to `true`.", "", "```backlog-json", JSON.stringify(data, null, 2), "```", "");
  return lines.join("\n");
}
function escapeCell(value) { return String(value ?? "").replaceAll("|", "\\|").replaceAll("\n", " "); }
function readPreview(file) {
  const text = fs.readFileSync(file, "utf8");
  if (file.toLowerCase().endsWith(".json")) return JSON.parse(text);
  const block = text.match(/```backlog-json\s*\n([\s\S]*?)\n```/);
  if (!block) throw new Error(`Migration preview ${file} has no backlog-json data block.`);
  return JSON.parse(block[1]);
}
function writePreview(file, data) { fs.writeFileSync(file, serializePreview(data, file), "utf8"); }

function findApplyingManifest(previewFile) {
  const directory = path.dirname(path.resolve(previewFile));
  const prefix = `${path.basename(previewFile)}.apply-`;
  const candidates = fs.readdirSync(directory).filter((name) => name.startsWith(prefix) && name.endsWith(".undo.json")).sort().reverse();
  for (const name of candidates) {
    const file = path.join(directory, name);
    try {
      const manifest = JSON.parse(fs.readFileSync(file, "utf8"));
      if (path.resolve(manifest.preview) === path.resolve(previewFile) && (manifest.applying || manifest.applied)) return file;
    } catch { /* Ignore unrelated or incomplete timestamped files. */ }
  }
  return null;
}

function newApplyManifestPath(previewFile) {
  const timestamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.(\d{3})Z$/, "-$1Z");
  const base = `${path.resolve(previewFile)}.apply-${timestamp}`;
  let file = `${base}.undo.json`;
  for (let suffix = 2; fs.existsSync(file); suffix += 1) file = `${base}-${suffix}.undo.json`;
  return file;
}

async function apply(gh, config, args) {
  if (!args.file) throw new Error("Use backlog migrate apply --file FILE.");
  const data = readPreview(args.file);
  data.manualStep = viewSetupInstructions(config);
  const previewUndoFile = `${args.file}.undo.json`;
  if (!fs.existsSync(previewUndoFile)) throw new Error(`Undo manifest is required before apply: ${previewUndoFile}. Recreate a fresh migration preview.`);
  if (data.applied) { console.log("Migration preview is already applied. No GitHub requests sent."); return; }
  if (data.approved !== true) throw new Error("Migration preview is not approved. Set approved to true after operator review.");
  const pending = data.rows.filter((row) => !decisionResolved(row, config));
  if (pending.length) throw new Error(`Migration preview has ${pending.length} unresolved operator decision(s): ${pending.map((row) => `#${row.number}`).join(", ")}.`);
  if (args["dry-run"]) {
    const project = await gh.project();
    const items = await gh.projectItems();
    const missingFields = Object.entries(config.fields).filter(([, field]) => !project.fields.nodes.some((existing) => existing.name === field.name));
    console.log(`Dry run: apply ${data.rows.length} migration rows. A refreshed undo manifest will be written to a new timestamped file next to ${args.file}.`);
    for (const [role, field] of missingFields) {
      const options = role === "status" ? Object.values(config.fields.status.options)
        : role === "hold" ? Object.values(config.fields.hold.options)
          : role === "milestone" ? data.milestones.map((row) => row.optionName) : [];
      console.log(`- Create project field "${field.name}"${options.length ? ` with options ${options.join(", ")}` : ""}.`);
    }
    const optionSets = { status: Object.values(config.fields.status.options), hold: Object.values(config.fields.hold.options), milestone: data.milestones.map((row) => row.optionName) };
    for (const [role, names] of Object.entries(optionSets)) {
      const field = project.fields.nodes.find((candidate) => candidate.name === config.fields[role].name);
      if (!field) continue;
      const existingNames = (field.options || []).map((option) => option.name);
      if (JSON.stringify(existingNames) !== JSON.stringify(names)) console.log(`- Update ${field.name} options to ${names.join(", ")} while retaining ids for matching existing options.`);
    }
    for (const row of data.rows) {
      if (row.action === "not-approved") continue;
      const existing = items.find((item) => item.issue.number === row.number && item.issue.repository?.nameWithOwner === row.repo);
      if (row.action === "icebox" && row.approvedAction === "icebox") { if (existing) console.log(`- Remove #${row.number} from the project board.`); continue; }
      if (!existing) console.log(`- Add #${row.number} to the project board.`);
      for (const role of ["status", "milestone", "priority", "hold", "notes", "lane"]) {
        console.log(`- Set #${row.number} ${config.fields[role].name} = ${row.next[role] ?? "empty"}.`);
      }
      console.log(`- Set #${row.number} ${config.fields.blockedBy.name} from live native dependencies.`);
      if (row.next.tracker && !row.old.tracker) console.log(`- Add label "${config.trackerLabel}" to #${row.number}.`);
    }
    for (const name of [config.views.backlog, config.views.trackers]) console.log(`- Create or update the ${name} view filter.`);
    console.log(`- Manual step: ${data.manualStep}`);
    return;
  }
  let manifestFile = findApplyingManifest(args.file);
  let manifest = manifestFile ? JSON.parse(fs.readFileSync(manifestFile, "utf8")) : JSON.parse(fs.readFileSync(previewUndoFile, "utf8"));
  if (path.resolve(manifest.preview) !== path.resolve(args.file)) throw new Error(`Undo manifest ${manifestFile || previewUndoFile} does not belong to this preview.`);
  if (manifest.applied) { console.log("Migration preview is already applied. No GitHub requests sent."); return; }
  if (!manifestFile || manifestFile === path.resolve(previewUndoFile)) {
    if (!manifest.applying) {
      const refreshed = await snapshotUndo(gh, config, data);
      manifest = { ...refreshed, preview: path.resolve(args.file), previewed: true, applied: false,
        createdAt: manifest.createdAt, createdFields: manifest.createdFields || [], createdViews: manifest.createdViews || [], addedTrackerLabels: [] };
    }
    manifestFile = newApplyManifestPath(args.file);
    manifest.applying = true;
    fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, { encoding: "utf8", flag: "wx" });
    console.log(`Refreshed undo manifest with current field values and order: ${manifestFile}`);
  }
  manifest.applying = true;
  fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  await ensureFields(gh, config, data, async (field) => {
    manifest.createdFields.push(field);
    fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  });
  let project = await gh.project();
  for (const row of data.rows) {
    if (row.action === "not-approved") continue;
    const repository = row.repo.split("/");
    const existing = (await gh.projectItems()).find((item) => item.issue.number === row.number && item.issue.repository?.nameWithOwner === row.repo);
    if (row.action === "icebox" && row.approvedAction === "icebox") {
      if (existing) gh.graphql(`mutation BacklogDeleteForIcebox($project: ID!, $item: ID!) { deleteProjectV2Item(input: { projectId: $project, itemId: $item }) { deletedItemId } }`, { project: project.id, item: existing.id });
      continue;
    }
    let itemId = existing?.id;
    if (!itemId) {
      let plannedAdd = manifest.addedItems.find((entry) => entry.repo === row.repo && entry.number === row.number);
      if (!plannedAdd) {
        plannedAdd = { repo: row.repo, number: row.number, contentId: row.contentId, status: "pending" };
        manifest.addedItems.push(plannedAdd);
        fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
      }
      itemId = gh.graphql(`mutation BacklogMigrationAdd($project: ID!, $content: ID!) { addProjectV2ItemById(input: { projectId: $project, contentId: $content }) { item { id } } }`, { project: project.id, content: row.contentId }).addProjectV2ItemById.item.id;
      plannedAdd.itemId = itemId;
      plannedAdd.status = "added";
      fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
    }
    const write = async (role, value) => {
      const field = project.fields.nodes.find((candidate) => candidate.name === config.fields[role].name);
      if (!field) throw new Error(`Issue #${row.number}, field "${config.fields[role].name}": field was not created.`);
      try {
        if (role === "status" || role === "milestone" || role === "hold") {
          if (value === null || value === undefined) return await clearField(gh, project.id, itemId, field.id);
          const option = field.options?.find((candidate) => candidate.name === value);
          if (!option) throw new Error(`option "${value}" is missing.`);
          return await setSelect(gh, project.id, itemId, field.id, option.id);
        }
        if (role === "priority") return value === null || value === undefined ? await clearField(gh, project.id, itemId, field.id) : await setNumber(gh, project.id, itemId, field.id, value);
        return value === null || value === undefined || value === "" ? await clearField(gh, project.id, itemId, field.id) : await setText(gh, project.id, itemId, field.id, String(value));
      } catch (error) {
        throw new Error(`Issue #${row.number}, field "${field.name}": ${error.message}`);
      }
    };
    for (const role of ["status", "milestone", "priority", "hold", "notes", "lane"]) await write(role, row.next[role]);
    const issue = await gh.issue(repository[0], repository[1], row.number);
    const blockers = issue.blockedBy.filter((blocker) => String(blocker.state).toUpperCase() !== "CLOSED").map((blocker) => `#${blocker.number}`).join(", ");
    await write("blockedBy", blockers);
    if (row.next.tracker && !row.old.tracker) {
      if (!manifest.addedTrackerLabels.some((entry) => entry.repo === row.repo && entry.number === row.number)) {
        manifest.addedTrackerLabels.push({ repo: row.repo, number: row.number });
        fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
      }
      gh.rest(`repos/${repository[0]}/${repository[1]}/issues/${row.number}/labels`, { method: "POST", body: { labels: [config.trackerLabel] } });
    }
  }
  await ensureViews(gh, config, async (view) => {
    manifest.createdViews.push(view);
    fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  });
  manifest.applied = true;
  manifest.applying = false;
  manifest.appliedAt = new Date().toISOString();
  fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  data.applied = true;
  data.undoManifest = path.basename(manifestFile);
  writePreview(args.file, data);
  console.log(`Applied migration for ${data.rows.length} issue rows.`);
  console.log(`Undo manifest: ${manifestFile}`);
  console.log(`Manual step required: ${data.manualStep}`);
}

function decisionResolved(row, config) {
  if (!row.requiresOperatorDecision) return true;
  if (row.action === "icebox") return row.approvedAction === "icebox";
  if (row.action === "review") {
    if (!row.next.status) return false;
    if (row.state === "OPEN" && row.next.status === config.fields.status.options.done) return false;
    if (row.disposition === "operator-review-missing-lane") return Boolean(row.next.lane);
    if (row.disposition === "operator-review-missing-milestone") return Boolean(row.next.milestone);
    return true;
  }
  return row.action === "stay" && Boolean(row.next.status && row.next.hold && row.next.notes);
}

async function ensureFields(gh, config, data, onCreated) {
  let project = await gh.project();
  const required = {
    status: { dataType: "SINGLE_SELECT", options: Object.values(config.fields.status.options) },
    milestone: { dataType: "SINGLE_SELECT", options: data.milestones.map((row) => row.optionName) },
    priority: { dataType: "NUMBER" },
    hold: { dataType: "SINGLE_SELECT", options: Object.values(config.fields.hold.options) },
    notes: { dataType: "TEXT" }, blockedBy: { dataType: "TEXT" }, lane: { dataType: "TEXT" },
  };
  for (const [role, spec] of Object.entries(required)) {
    const existing = project.fields.nodes.find((field) => field.name === config.fields[role].name);
    if (existing) {
      if (spec.options) {
        const desired = spec.options.map((name) => ({ name, color: "GRAY", description: role === "milestone" ? data.milestones.find((row) => row.optionName === name)?.description || "" : "" }));
        const existingByLabel = new Map((existing.options || []).map((option) => [option.name.replace(/^\d{2}\s+/, ""), option]));
        const options = desired.map((option) => {
          const old = existingByLabel.get(option.name.replace(/^\d{2}\s+/, ""));
          return { ...(old?.id ? { id: old.id } : {}), ...option, color: old?.color || option.color };
        });
        if (JSON.stringify(existing.options.map(({ id, name }) => [id, name])) !== JSON.stringify(options.map(({ id, name }) => [id, name]))) {
          gh.graphql(`mutation BacklogEnsureFieldOptions($field: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]!) { updateProjectV2Field(input: { fieldId: $field, singleSelectOptions: $options }) { projectV2Field { ... on ProjectV2SingleSelectField { id name } } } }`, { field: existing.id, options });
          project = await gh.project();
        }
      }
      continue;
    }
    const input = { projectId: project.id, name: config.fields[role].name, dataType: spec.dataType };
    if (spec.options) input.singleSelectOptions = spec.options.map((name) => ({ name, color: "GRAY", description: role === "milestone" ? data.milestones.find((row) => row.optionName === name)?.description || "" : "" }));
    const created = gh.graphql(`mutation BacklogCreateField($input: CreateProjectV2FieldInput!) { createProjectV2Field(input: $input) { projectV2Field { ... on ProjectV2SingleSelectField { id name } ... on ProjectV2Field { id name } } } }`, { input }).createProjectV2Field.projectV2Field;
    if (onCreated) await onCreated(created);
    project = await gh.project();
  }
}

async function ensureViews(gh, config, onCreated) {
  let project = await gh.project();
  const filters = [[config.views.backlog, `-closed:<@today-7d -label:${config.trackerLabel}`], [config.views.trackers, `-closed:<@today-7d label:${config.trackerLabel}`]];
  for (const [name, filter] of filters) {
    let view = project.views.nodes.find((candidate) => candidate.name === name);
    if (!view) {
      const created = gh.graphql(`mutation BacklogCreateView($project: ID!, $name: String!) { createProjectV2View(input: { projectId: $project, name: $name, layout: TABLE_LAYOUT }) { projectV2View { id name } } }`, { project: project.id, name }).createProjectV2View.projectV2View;
      if (onCreated) await onCreated(created);
      project = await gh.project();
      view = project.views.nodes.find((candidate) => candidate.name === name);
    }
    if (!view) throw new Error(`Could not read back project view "${name}" after creating it.`);
    if ((view.filter || "") !== filter) gh.graphql(`mutation BacklogUpdateViewFilter($view: ID!, $filter: String!) { updateProjectV2View(input: { viewId: $view, filter: $filter }) { projectV2View { id } } }`, { view: view.id, filter });
  }
}

async function snapshotUndo(gh, config, preview) {
  const project = await gh.project();
  const items = await gh.projectItems();
  const repos = new Map();
  for (const repo of config.repositories) repos.set(`${repo.owner}/${repo.name}`, await gh.repositoryIssues(repo.owner, repo.name));
  const rows = [];
  for (const item of items) {
    const repo = item.issue.repository?.nameWithOwner;
    const issue = repos.get(repo)?.find((row) => row.number === item.issue.number);
    rows.push({ repo, number: item.issue.number, contentId: item.issue.id, itemId: item.id,
      fields: item.fields, state: item.issue.state, tracker: item.issue.labels.includes(config.trackerLabel), databaseId: issue?.databaseId });
  }
  return { version: 1, projectId: project.id, fields: project.fields.nodes.map((field) => ({ id: field.id, name: field.name, typename: field.__typename, options: field.options || [] })),
    views: project.views.nodes, items: rows, initialIssues: preview.rows.map((row) => ({ repo: row.repo, number: row.number, contentId: row.contentId, tracker: row.old.tracker })), createdFields: [], createdViews: [], addedItems: [], addedTrackerLabels: [] };
}

async function undo(gh, config, args) {
  if (!args.file) throw new Error("Use backlog migrate undo --file MANIFEST.");
  const manifest = JSON.parse(fs.readFileSync(args.file, "utf8"));
  if (manifest.undone) { console.log("Undo manifest is already restored. No GitHub requests sent."); return; }
  if (args["dry-run"]) {
    const project = await gh.project();
    const current = await gh.projectItems();
    console.log(`Dry run: restore ${manifest.items.length} original board items and their field values.`);
    const addedItems = new Set((manifest.addedItems || []).map((item) => `${item.repo}#${item.number}`));
    for (const item of current) if (addedItems.has(`${item.issue.repository?.nameWithOwner}#${item.issue.number}`)) console.log(`- Remove migration-added #${item.issue.number} from the project board.`);
    for (const item of manifest.items) console.log(`- Restore #${item.number} in ${item.repo} with ${Object.keys(item.fields).length} saved field values and its saved priority order.`);
    for (const field of manifest.fields) if (field.options?.length) console.log(`- Restore all ${field.options.length} saved options and their order for field "${field.name}".`);
    for (const view of manifest.views) console.log(`- Restore the saved filter for view "${view.name}".`);
    for (const issue of manifest.addedTrackerLabels || []) console.log(`- Remove label "${config.trackerLabel}" from #${issue.number} in ${issue.repo}.`);
    for (const field of manifest.createdFields || []) console.log(`- Delete migration-created field "${field.name}" where GitHub allows.`);
    for (const view of manifest.createdViews || []) console.log(`- Delete migration-created view "${view.name}" where GitHub allows.`);
    console.log(`- GitHub audit timestamps cannot be reversed and manual view sort and grouping cannot be restored by the API (${project.title}).`);
    return;
  }
  let project = await gh.project();
  const current = await gh.projectItems();
  const original = new Map(manifest.items.map((item) => [`${item.repo}#${item.number}`, item]));
  const addedItems = new Set((manifest.addedItems || []).map((item) => `${item.repo}#${item.number}`));
  const errors = [];
  for (const row of current) {
    const key = `${row.issue.repository?.nameWithOwner}#${row.issue.number}`;
    if (addedItems.has(key) && !original.has(key)) {
      try { gh.graphql(`mutation BacklogUndoRemove($project: ID!, $item: ID!) { deleteProjectV2Item(input: { projectId: $project, itemId: $item }) { deletedItemId } }`, { project: project.id, item: row.id }); }
      catch (error) { errors.push(`Could not remove migration-added #${row.issue.number}: ${error.message}`); }
    }
  }
  for (const [key, row] of original) {
    let item = current.find((candidate) => `${candidate.issue.repository?.nameWithOwner}#${candidate.issue.number}` === key);
    if (!item) {
      const [owner, name] = row.repo.split("/");
      const issue = await gh.issue(owner, name, row.number);
      try {
        const itemId = gh.graphql(`mutation BacklogUndoRestore($project: ID!, $content: ID!) { addProjectV2ItemById(input: { projectId: $project, contentId: $content }) { item { id } } }`, { project: project.id, content: issue.id }).addProjectV2ItemById.item.id;
        item = { id: itemId };
      } catch (error) { errors.push(`Could not restore #${row.number} to the board: ${error.message}`); continue; }
    }
  }
  for (const field of manifest.fields) {
    if (!field.options?.length) continue;
    const currentField = project.fields.nodes.find((candidate) => candidate.id === field.id);
    if (!currentField) continue;
    const mutation = `mutation BacklogUndoOptions($field: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]!) { updateProjectV2Field(input: { fieldId: $field, singleSelectOptions: $options }) { projectV2Field { ... on ProjectV2SingleSelectField { id name } } } }`;
    try { gh.graphql(mutation, { field: field.id, options: field.options.map(({ id, name, description, color }) => ({ id, name, color: color || "GRAY", description: description || "" })) }); }
    catch (error) {
      try {
        gh.graphql(mutation, { field: field.id, options: field.options.map(({ name, description, color }) => ({ name, color: color || "GRAY", description: description || "" })) });
        console.log(`Recreated options for field "${field.name}" because GitHub would not accept the deleted option ids.`);
      } catch (retryError) { errors.push(`Could not restore option order for field "${field.name}": ${retryError.message}`); }
    }
  }
  project = await gh.project();
  for (const [key, row] of original) {
    const item = (await gh.projectItems()).find((candidate) => `${candidate.issue.repository?.nameWithOwner}#${candidate.issue.number}` === key);
    if (!item) { errors.push(`Could not read restored issue #${row.number} from ${row.repo}.`); continue; }
    for (const field of manifest.fields) {
      const value = row.fields[field.name];
      const currentField = project.fields.nodes.find((candidate) => candidate.id === field.id);
      if (!currentField) continue;
      try {
        if (value === undefined || value === null) await clearField(gh, project.id, item.id, currentField.id);
        else if (currentField.options) {
          const option = currentField.options.find((candidate) => candidate.name === value);
          if (option) await setSelect(gh, project.id, item.id, currentField.id, option.id);
          else errors.push(`Could not restore #${row.number}, field "${field.name}": option "${value}" is unavailable.`);
        } else if (typeof value === "number") await setNumber(gh, project.id, item.id, currentField.id, value);
        else await setText(gh, project.id, item.id, currentField.id, String(value));
      } catch (error) { errors.push(`Could not restore #${row.number}, field "${field.name}": ${error.message}`); }
    }
  }
  for (const view of manifest.views) {
    const currentView = project.views.nodes.find((candidate) => candidate.name === view.name);
    if (currentView && view.filter !== currentView.filter) {
      try { gh.graphql(`mutation BacklogUndoView($view: ID!, $filter: String!) { updateProjectV2View(input: { viewId: $view, filter: $filter }) { projectV2View { id } } }`, { view: currentView.id, filter: view.filter || "" }); }
      catch (error) { errors.push(`Could not restore filter for view "${view.name}": ${error.message}`); }
    }
  }
  for (const issue of manifest.addedTrackerLabels || []) {
    const [owner, name] = issue.repo.split("/");
    try { gh.rest(`repos/${owner}/${name}/issues/${issue.number}/labels/${encodeURIComponent(config.trackerLabel)}`, { method: "DELETE" }); }
    catch (error) { if (!String(error.message).includes("404")) errors.push(`Could not remove tracker label from #${issue.number}: ${error.message}`); }
  }
  for (const field of manifest.createdFields || []) {
    try { gh.graphql(`mutation BacklogUndoDeleteField($field: ID!) { deleteProjectV2Field(input: { fieldId: $field }) { projectV2Field { ... on ProjectV2Field { id name } ... on ProjectV2SingleSelectField { id name } } } }`, { field: field.id }); }
    catch (error) { errors.push(`Could not delete migration-created field "${field.name}": ${error.message}`); }
  }
  for (const view of manifest.createdViews || []) {
    try { gh.graphql(`mutation BacklogUndoDeleteView($view: ID!) { deleteProjectV2View(input: { viewId: $view }) { projectV2View { id } } }`, { view: view.id }); }
    catch (error) { errors.push(`Could not delete migration-created view "${view.name}": ${error.message}`); }
  }
  manifest.undone = errors.length === 0;
  if (manifest.undone) manifest.undoneAt = new Date().toISOString();
  manifest.undoErrors = errors;
  fs.writeFileSync(args.file, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  console.log(`Restored original board values and membership from ${args.file}.`);
  console.log("GitHub audit timestamps cannot be reversed. Backlog sort and grouping remain a manual view setting.");
  if (errors.length) for (const error of errors) console.error(`Could not restore: ${error}`);
  if (errors.length) process.exitCode = 1;
}

async function setSelect(gh, project, item, field, option) { gh.graphql(`mutation BacklogUndoSetSelect($project: ID!, $item: ID!, $field: ID!, $option: String!) { updateProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field, value: { singleSelectOptionId: $option } }) { projectV2Item { id } } }`, { project, item, field, option }); }
async function setNumber(gh, project, item, field, value) { gh.graphql(`mutation BacklogUndoSetNumber($project: ID!, $item: ID!, $field: ID!, $value: Float!) { updateProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field, value: { number: $value } }) { projectV2Item { id } } }`, { project, item, field, value }); }
async function setText(gh, project, item, field, value) { gh.graphql(`mutation BacklogUndoSetText($project: ID!, $item: ID!, $field: ID!, $value: String!) { updateProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field, value: { text: $value } }) { projectV2Item { id } } }`, { project, item, field, value }); }
async function clearField(gh, project, item, field) { gh.graphql(`mutation BacklogUndoClear($project: ID!, $item: ID!, $field: ID!) { clearProjectV2ItemFieldValue(input: { projectId: $project, itemId: $item, fieldId: $field }) { projectV2Item { id } } }`, { project, item, field }); }
