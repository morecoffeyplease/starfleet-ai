import { planPlacement, planProposal, planRemoval } from "./decisions.mjs";
import { clockTimestamp, dateInTimeZone, systemClock } from "./clock.mjs";

function labelsOf(issue) {
  return new Set((issue?.labels || []).map((value) => typeof value === "string" ? value : value?.name).filter(Boolean));
}

function cleanIssueNumber(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function lineForIssue(source, number, fallbackIndex = 0) {
  if (cleanIssueNumber(number)) {
    const match = new RegExp(`\\"number\\"\\s*:\\s*${number}\\b`).exec(source);
    if (match) return source.slice(0, match.index).split(/\r?\n/).length;
  }
  const matches = [...source.matchAll(/"number"\s*:/g)];
  const match = matches[fallbackIndex];
  return match ? source.slice(0, match.index).split(/\r?\n/).length : 1;
}

function planError(source, message, number, index) {
  const line = lineForIssue(source, number, index);
  throw new Error(`Plan line ${line}: ${message}`);
}

function object(value) {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

export function parseMembershipPlan(source, config = {}) {
  let plan;
  try { plan = JSON.parse(source); }
  catch (error) {
    const position = Number(String(error.message).match(/position (\d+)/i)?.[1]);
    const line = Number.isFinite(position) ? String(source).slice(0, position).split(/\r?\n/).length : 1;
    throw new Error(`Plan line ${line}: invalid JSON: ${error.message}`);
  }
  if (!object(plan)) throw new Error("Plan line 1: the plan must be a JSON object.");
  if (plan.version !== 1) throw new Error("Plan line 1: version must be 1.");
  if (typeof plan.project !== "string" || !plan.project.trim()) throw new Error("Plan line 1: project must be a non-empty name.");
  if (config.name && plan.project.toLowerCase() !== config.name.toLowerCase()) throw new Error("Plan line 1: project does not match the selected Ready Room project.");
  if (plan.repo !== config.repo) throw new Error("Plan line 1: repo does not match the selected Ready Room project.");
  if (!Array.isArray(plan.issues)) throw new Error("Plan line 1: issues must be a list.");
  if (!Array.isArray(plan.omitted)) throw new Error("Plan line 1: omitted must be a list.");
  const seen = new Set();
  for (let index = 0; index < plan.issues.length; index += 1) {
    const row = plan.issues[index];
    if (!object(row) || !cleanIssueNumber(row.number)) planError(source, "each issue row needs a positive integer number.", row?.number, index);
    if (seen.has(row.number)) planError(source, `issue #${row.number} is listed more than once.`, row.number, index);
    seen.add(row.number);
    if (row.decision === null || row.decision === undefined) continue;
    if (!object(row.decision)) planError(source, "decision must be an object or null.", row.number, index);
    const decision = row.decision;
    if (decision.kind === "approved" || decision.kind === "investigate-only") {
      if (Number(Boolean(decision.milestone)) + Number(Boolean(decision.parent)) !== 1)
        planError(source, "a placement needs exactly one milestone or parent.", row.number, index);
      if (decision.kind === "approved" && !["fix", "investigate"].includes(decision.scope))
        planError(source, "approved placement scope must be fix or investigate.", row.number, index);
      if (typeof decision.ref !== "string" || !decision.ref.trim())
        planError(source, "placement ref must be a non-empty string.", row.number, index);
      if (decision.milestone && !cleanIssueNumber(decision.milestone))
        planError(source, "milestone must be a positive integer.", row.number, index);
      if (decision.parent && !cleanIssueNumber(decision.parent))
        planError(source, "parent must be a positive integer.", row.number, index);
    } else if (decision.kind === "proposed") {
      if (decision.suggestedMilestone !== undefined && !cleanIssueNumber(decision.suggestedMilestone))
        planError(source, "suggestedMilestone must be a positive integer.", row.number, index);
    } else {
      planError(source, "decision kind must be approved, investigate-only, or proposed.", row.number, index);
    }
  }
  for (let index = 0; index < plan.omitted.length; index += 1) {
    const row = plan.omitted[index];
    if (!object(row) || !cleanIssueNumber(row.number)) planError(source, "each omitted row needs a positive integer number.", row?.number, plan.issues.length + index);
    if (seen.has(row.number)) planError(source, `issue #${row.number} is listed more than once.`, row.number, plan.issues.length + index);
    seen.add(row.number);
    if (typeof row.reason !== "string" || !row.reason.trim()) planError(source, "an omitted issue needs a reason.", row.number, plan.issues.length + index);
  }
  return plan;
}

function parentIndex(raw) {
  const byNumber = new Map((raw.issues || []).map((issue) => [issue.number, issue]));
  const parents = new Map();
  for (const issue of raw.issues || []) if (issue.parent?.number) parents.set(issue.number, Number(issue.parent.number));
  for (const issue of raw.issues || []) for (const number of issue.subIssues || []) if (!parents.has(number)) parents.set(number, issue.number);
  return { byNumber, parents };
}

function nearestMilestone(number, parents, byNumber, milestoneLabel) {
  const seen = new Set();
  let current = number;
  while (parents.has(current) && !seen.has(current)) {
    seen.add(current);
    current = parents.get(current);
    if (labelsOf(byNumber.get(current)).has(milestoneLabel)) return current;
  }
  return null;
}

function wouldCreateCycle(issueNumber, targetNumber, parents) {
  const seen = new Set();
  let current = targetNumber;
  while (current && !seen.has(current)) {
    if (current === issueNumber) return true;
    seen.add(current);
    current = parents.get(current) || null;
  }
  return false;
}

function projectedParents(plan, parents) {
  const result = new Map(parents);
  for (const row of plan.issues) {
    if (row.decision?.kind === "approved" || row.decision?.kind === "investigate-only")
      result.set(row.number, Number(row.decision.parent || row.decision.milestone));
  }
  for (const row of plan.omitted) result.delete(row.number);
  return result;
}

function orderPlacementActions(actions, plan) {
  const actionByNumber = new Map(actions.map((action) => [action.number, action]));
  const decisionByNumber = new Map(plan.issues.map((row) => [row.number, row.decision]));
  const remaining = [...actions];
  const ordered = [];
  while (remaining.length) {
    const index = remaining.findIndex((action) => {
      const decision = decisionByNumber.get(action.number);
      if (decision?.kind !== "approved" && decision?.kind !== "investigate-only") return true;
      const parent = Number(decision.parent || decision.milestone);
      const parentAction = actionByNumber.get(parent);
      return !parentAction || parentAction.expected?.parent === undefined || !remaining.includes(parentAction);
    });
    if (index < 0) return [...ordered, ...remaining];
    ordered.push(remaining.splice(index, 1)[0]);
  }
  return ordered;
}

export function createStartingPlan(raw, config) {
  const { byNumber, parents } = parentIndex(raw);
  const labelNames = config.labelNames ?? config.labels ?? {};
  const milestoneLabel = typeof labelNames.milestone === "string" ? labelNames.milestone : "ready-room:milestone";
  const boardNumbers = Object.keys(raw.boardByIssue || {}).map(Number);
  const selected = new Set([
    ...boardNumbers,
    ...(raw.issues || []).filter((issue) => [...labelsOf(issue)].some((name) => name.startsWith("ready-room:"))).map((issue) => issue.number),
  ]);
  return {
    version: 1,
    project: config.name,
    repo: config.repo,
    instructions: "Set a decision only after the operator and roadmap maintainer agree. Board rows do not approve placement.",
    issues: [...selected].sort((a, b) => a - b).map((number) => {
      const issue = byNumber.get(number);
      if (!issue) return {
        number, title: "", labels: [], parent: null, milestone: null,
        board: raw.boardByIssue?.[number] || null, decision: null,
      };
      const parent = parents.get(number) || issue.parent?.number || null;
      return {
        number,
        title: issue.title || "",
        labels: [...labelsOf(issue)].sort(),
        parent,
        milestone: nearestMilestone(number, parents, byNumber, milestoneLabel),
        board: raw.boardByIssue?.[number] || null,
        decision: null,
      };
    }),
    omitted: [],
  };
}

function intendedParent(decision, milestone) {
  return decision.parent || milestone;
}

function addError(errors, number, message) {
  errors.push({ issue: number ?? null, message });
}

function isClosed(issue) {
  return String(issue?.state || "OPEN").toUpperCase() !== "OPEN";
}

function recordKeptChildLinks(preview, issue, omittedNumbers) {
  for (const child of issue.subIssues || []) {
    const number = Number(child);
    if (!Number.isSafeInteger(number) || omittedNumbers.has(number)) continue;
    preview.keptChildLinks.push({ parent: issue.number, child: number, reason: `Child #${number} stays attached to #${issue.number}.` });
  }
}

export function previewMembershipPlan(plan, raw, config, options = {}) {
  const { byNumber, parents } = parentIndex(raw);
  const projected = projectedParents(plan, parents);
  const labels = config.labelNames ?? config.labels ?? {};
  const milestoneLabel = typeof labels.milestone === "string" ? labels.milestone : "ready-room:milestone";
  const milestoneByNumber = new Map((raw.issues || []).filter((issue) => labelsOf(issue).has(milestoneLabel)).map((issue) => [issue.number, issue]));
  const boardNumbers = new Set(Object.keys(raw.boardByIssue || {}).map(Number));
  const mentioned = new Set([...plan.issues.map((row) => row.number), ...plan.omitted.map((row) => row.number)]);
  const preview = {
    project: config.name,
    dryRun: true,
    alreadyPlanned: [],
    calls: [],
    boardUnmentioned: [...boardNumbers].filter((number) => !mentioned.has(number)).sort((a, b) => a - b),
    missing: [],
    closed: [],
    keptLinks: [],
    keptChildLinks: [],
    parentConflicts: [],
    undecided: [],
    errors: [],
  };
  const actions = [];
  const omittedNumbers = new Set(plan.omitted.map((row) => row.number));
  const issueRows = [...plan.issues.map((row) => ({ ...row, omission: null })), ...plan.omitted.map((row) => ({ number: row.number, decision: { kind: "omit", reason: row.reason }, omission: row }))];

  for (const row of issueRows) {
    const issue = byNumber.get(row.number);
    if (!issue) {
      preview.missing.push(row.number);
      addError(preview.errors, row.number, `Issue #${row.number} does not exist.`);
      continue;
    }
    if (isClosed(issue)) preview.closed.push(row.number);
    if (labelsOf(issue).has(milestoneLabel)) {
      if (row.decision?.kind === "omit" || row.decision?.kind === "approved" || row.decision?.kind === "investigate-only" || row.decision?.kind === "proposed")
        addError(preview.errors, row.number, `Issue #${row.number} is a milestone issue; milestone issues cannot be placed or removed by a membership plan.`);
      continue;
    }
    const decision = row.decision;
    if (!decision) {
      preview.undecided.push(row.number);
      continue;
    }
    if (decision.kind === "omit") {
      const result = planRemoval({ repo: config.repo, config, issue });
      const action = { number: row.number, kind: "omit", operations: result.operations, expected: {
        removeMembership: true,
        otherLabels: [...labelsOf(issue)].filter((name) => !name.startsWith("ready-room:")).sort(),
        children: issue.subIssues || [],
      } };
      actions.push(action);
      preview.calls.push({ issue: row.number, kind: "omit", reason: row.omission.reason, statusLabel: null, parent: null, calls: result.operations });
      recordKeptChildLinks(preview, issue, omittedNumbers);
      if (!result.operations.length) preview.alreadyPlanned.push(row.number);
      continue;
    }
    if (decision.kind === "proposed") {
      if (decision.suggestedMilestone) {
        const suggestedMilestone = byNumber.get(decision.suggestedMilestone);
        if (!suggestedMilestone) {
          preview.missing.push(decision.suggestedMilestone);
          addError(preview.errors, row.number, `Milestone #${decision.suggestedMilestone} does not exist. Create milestone issues manually before apply.`);
          continue;
        }
        if (!milestoneByNumber.has(decision.suggestedMilestone)) {
          addError(preview.errors, row.number, `Issue #${decision.suggestedMilestone} exists but is not a milestone issue. It lacks the "${milestoneLabel}" label.`);
          continue;
        }
        if (isClosed(suggestedMilestone)) preview.closed.push(decision.suggestedMilestone);
      }
      const result = planProposal({ repo: config.repo, config, issue });
      const action = { number: row.number, kind: "proposed", operations: result.operations, expected: { proposed: true } };
      actions.push(action);
      preview.calls.push({ issue: row.number, kind: "proposed", statusLabel: labels.proposed || "ready-room:proposed", suggestedMilestone: decision.suggestedMilestone ?? null, calls: result.operations });
      const currentParent = parents.get(row.number) || issue.parent?.number || null;
      if (currentParent) preview.keptLinks.push({ issue: row.number, parent: currentParent, reason: "Proposed status keeps the existing parent link." });
      recordKeptChildLinks(preview, issue, omittedNumbers);
      if (!result.operations.length) preview.alreadyPlanned.push(row.number);
      continue;
    }

    const targetNumber = intendedParent(decision, decision.milestone);
    if (decision.milestone) {
      const milestone = byNumber.get(decision.milestone);
      if (!milestone) {
        preview.missing.push(decision.milestone);
        addError(preview.errors, row.number, `Milestone #${decision.milestone} does not exist. Create milestone issues manually before apply.`);
        continue;
      }
      if (!milestoneByNumber.has(decision.milestone)) {
        addError(preview.errors, row.number, `Issue #${decision.milestone} exists but is not a milestone issue. It lacks the "${milestoneLabel}" label.`);
        continue;
      }
      if (isClosed(milestone)) preview.closed.push(decision.milestone);
    }
    const target = byNumber.get(targetNumber);
    if (!target) {
      preview.missing.push(targetNumber);
      addError(preview.errors, row.number, `Target issue #${targetNumber} does not exist.`);
      continue;
    }
    if (isClosed(target)) preview.closed.push(targetNumber);
    if (wouldCreateCycle(row.number, targetNumber, parents) || wouldCreateCycle(row.number, targetNumber, projected)) {
      addError(preview.errors, row.number, `Issue #${row.number} cannot be placed under parent #${targetNumber} because it would create a parent cycle.`);
      continue;
    }
    const targetIsMilestone = labelsOf(target).has(milestoneLabel);
    const targetMilestone = targetIsMilestone ? targetNumber : nearestMilestone(targetNumber, projected, byNumber, milestoneLabel);
    if (!targetMilestone) {
      addError(preview.errors, row.number, `Issue #${row.number} cannot be placed under parent #${targetNumber} because that parent is not inside a milestone issue.`);
      continue;
    }
    if (decision.milestone && targetMilestone !== decision.milestone) {
      addError(preview.errors, row.number, `Parent #${targetNumber} is under milestone #${targetMilestone}, not planned milestone #${decision.milestone}.`);
      continue;
    }
    const currentParent = parents.get(row.number) || issue.parent?.number || null;
    const currentMilestone = nearestMilestone(row.number, parents, byNumber, milestoneLabel);
    if (currentParent && currentParent !== targetNumber && currentMilestone !== targetMilestone) {
      preview.parentConflicts.push({ issue: row.number, currentParent, target: targetNumber });
      addError(preview.errors, row.number, `Placing issue #${row.number} under #${targetNumber} would replace its existing parent #${currentParent}. Use ready-room move for an explicit move.`);
      continue;
    }
    const scope = decision.kind === "investigate-only" ? "investigate" : decision.scope;
    let result;
    try {
      result = planPlacement({
        repo: config.repo, config, issue, milestone: targetMilestone,
        ...(decision.parent ? { parent: decision.parent } : {}),
        scope, ref: decision.ref, on: dateInTimeZone(options.now || systemClock, config.timeZone),
        currentMilestone, currentParent,
      });
    } catch (error) {
      preview.parentConflicts.push({ issue: row.number, currentParent, target: targetNumber });
      addError(preview.errors, row.number, error.message);
      continue;
    }
    if (result.keptParent) preview.keptLinks.push({ issue: row.number, parent: result.keptParent, reason: result.keptParent === targetNumber ? "Already attached to the planned parent." : `Parent #${result.keptParent} is already inside milestone #${targetMilestone}; keeping that link.` });
    const action = {
      number: row.number,
      kind: decision.kind,
      operations: result.operations,
      expected: { statusLabel: result.statusLabel, scope, ref: result.ref, parent: result.parent, milestone: targetMilestone, keptParent: result.keptParent },
    };
    actions.push(action);
    preview.calls.push({
      issue: row.number, kind: decision.kind, statusLabel: result.statusLabel,
      scope, ref: result.ref, milestone: targetMilestone, parent: result.parent,
      keptParent: result.keptParent, calls: result.operations,
    });
    recordKeptChildLinks(preview, issue, omittedNumbers);
    if (!result.operations.length) preview.alreadyPlanned.push(row.number);
  }
  preview.alreadyPlanned.sort((a, b) => a - b);
  preview.undecided.sort((a, b) => a - b);
  preview.undecidedIssues = preview.undecided.map((number) => {
    const issue = byNumber.get(number);
    return {
      number,
      title: issue?.title || "",
      url: issue?.url || "",
      board: raw.boardByIssue?.[number] || null,
    };
  });
  preview.missing = [...new Set(preview.missing)].sort((a, b) => a - b);
  preview.closed = [...new Set(preview.closed)].sort((a, b) => a - b);
  const orderedActions = orderPlacementActions(actions, plan);
  const callsByIssue = new Map(preview.calls.map((call) => [call.issue, call]));
  preview.calls = orderedActions.map((action) => callsByIssue.get(action.number)).filter(Boolean);
  return { preview, actions: orderedActions };
}

function issueByNumber(raw, number) {
  return (raw.issues || []).find((issue) => Number(issue.number) === Number(number)) || null;
}

function setParent(raw, issue, parentNumber) {
  const previous = Number(issue.parent?.number || 0) || null;
  if (previous === parentNumber) return;
  if (previous) {
    const oldParent = issueByNumber(raw, previous);
    if (oldParent) oldParent.subIssues = (oldParent.subIssues || []).filter((number) => Number(number) !== Number(issue.number));
  }
  issue.parent = parentNumber ? { number: parentNumber } : null;
  if (parentNumber) {
    const parent = issueByNumber(raw, parentNumber);
    if (parent) parent.subIssues = [...new Set([...(parent.subIssues || []), Number(issue.number)])];
  }
}

function applyOperation(raw, operation, now) {
  const issuePath = operation.path.match(/\/issues\/(\d+)(?:\/|$)/);
  const parentPath = operation.path.match(/\/issues\/(\d+)\/sub_issues?$/);
  if (operation.method === "POST" && issuePath && /\/labels$/.test(operation.path)) {
    const issue = issueByNumber(raw, Number(issuePath[1]));
    if (issue) issue.labels = [...new Set([...(issue.labels || []).map((label) => typeof label === "string" ? label : label?.name).filter(Boolean), ...(operation.body?.labels || [])])];
    return;
  }
  if (operation.method === "DELETE" && issuePath && /\/labels\//.test(operation.path)) {
    const issue = issueByNumber(raw, Number(issuePath[1]));
    const label = decodeURIComponent(operation.path.split("/labels/").at(-1));
    if (issue) issue.labels = (issue.labels || []).map((value) => typeof value === "string" ? value : value?.name).filter((name) => name && name !== label);
    return;
  }
  if (operation.method === "POST" && issuePath && /\/comments$/.test(operation.path)) {
    const issue = issueByNumber(raw, Number(issuePath[1]));
    if (issue) issue.comments = [...(issue.comments || []), {
      authorAssociation: "OWNER",
      body: operation.body?.body || "",
      createdAt: clockTimestamp(now),
    }];
    return;
  }
  if ((operation.method === "POST" || operation.method === "DELETE") && parentPath) {
    const parentNumber = Number(parentPath[1]);
    const childNumber = Number(operation.body?.sub_issue_id?.issueNumber || operation.body?.sub_issue_id || 0);
    const child = issueByNumber(raw, childNumber);
    if (!child) return;
    if (operation.method === "POST") setParent(raw, child, parentNumber);
    else if (Number(child.parent?.number) === parentNumber) setParent(raw, child, null);
  }
}

export function applyMembershipPlan(raw, actions, options = {}) {
  const result = structuredClone(raw);
  const now = options.now || systemClock;
  for (const action of actions) for (const operation of action.operations || []) applyOperation(result, operation, now);
  return result;
}
