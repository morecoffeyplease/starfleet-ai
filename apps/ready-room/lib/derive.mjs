import { clockTimestamp, systemClock } from "./clock.mjs";

export const STAGES = ["not_started", "building", "review", "landing", "merged_other", "on_integration", "on_main"];
const STAGE_ORDER = new Map(STAGES.map((stage, index) => [stage, index]));
const OPEN_STAGES = new Set(["building", "review", "landing"]);
const COUNT_TEMPLATE = () => Object.fromEntries(STAGES.map((stage) => [stage, 0]));
const labelSet = (issue) => new Set((issue.labels || []).map((label) => typeof label === "string" ? label : label.name));
const labelsFor = (issue) => labelSet(issue);
const issueRef = (number) => `#${number}`;
const TRUSTED_ASSOCIATIONS = new Set(["OWNER", "MEMBER", "COLLABORATOR"]);

function trustedAuthor(association) {
  return TRUSTED_ASSOCIATIONS.has(String(association || "").toUpperCase());
}

function addGap(gaps, code, ref, message) {
  gaps.push({ code, ref, message });
}

function addGapOnce(gaps, code, ref, message) {
  if (!gaps.some((gap) => gap.code === code && gap.ref === ref)) addGap(gaps, code, ref, message);
}

const DEFAULT_DISPATCH_OPTIONS = Object.freeze({
  ready: "Ready", owned: "Owned", waiting: "Waiting", decision: "Decision", tracker: "Tracker",
});

export function dispatchMeaning(value, projectBoard = {}) {
  if (typeof value !== "string" || !value.trim()) return "unclassified";
  const options = { ...DEFAULT_DISPATCH_OPTIONS, ...(projectBoard.dispatchOptions || {}) };
  const match = Object.entries(options).find(([, option]) => option === value.trim());
  return match?.[0] || "unclassified";
}

export function isQueueEligible(item) {
  return item.approval === "approved" && !item.done && !item.entries.some((entry) => OPEN_STAGES.has(entry.stage));
}

export function isPriorityRequired(item, dispatchConfigured = false) {
  if (String(item.state || "OPEN").toUpperCase() !== "OPEN" || item.approval !== "approved" || item.done || item.dispatch === "tracker") return false;
  return !dispatchConfigured || item.dispatch === "ready" || item.dispatch === "owned";
}

export function comparePriority(left, right) {
  const leftRank = typeof left.priority === "number" ? left.priority : Number.POSITIVE_INFINITY;
  const rightRank = typeof right.priority === "number" ? right.priority : Number.POSITIVE_INFINITY;
  return leftRank - rightRank || left.number - right.number;
}

export function orderByPriority(items, priorityConfigured = true) {
  return [...items].sort(priorityConfigured ? comparePriority : (left, right) => left.number - right.number);
}

export function isOfferable(item, dispatchConfigured = false) {
  if (!isQueueEligible(item) || item.approval === "parked" || item.approval === "proposed" || item.dispatch === "tracker") return false;
  if ((item.blockers || []).some((blocker) => !blocker.satisfied)) return false;
  return !dispatchConfigured || item.dispatch === "ready";
}

export function nextDispatchItem(snapshot, laneName = null) {
  if (laneName) {
    const lane = (snapshot.lanes || []).find((candidate) => candidate.name === laneName);
    const number = lane?.ready?.[0] ?? snapshot.dispatch?.unassignedReady?.[0];
    return (snapshot.items || []).find((item) => item.number === number) || null;
  }
  const number = snapshot.dispatch?.ready?.[0];
  return (snapshot.items || []).find((item) => item.number === number) || null;
}

function section(body, title) {
  const lines = String(body || "").split(/\r?\n/);
  const start = lines.findIndex((line) => line.trim() === `## ${title}`);
  if (start < 0) return "";
  let end = lines.length;
  for (let index = start + 1; index < lines.length; index++) {
    if (/^##\s+/.test(lines[index].trim())) { end = index; break; }
  }
  return lines.slice(start + 1, end).join("\n").trim();
}

function parseIssueConventions(issue) {
  const parsed = [];
  const seen = new Set();
  const checkboxes = [];
  const entryGaps = [];
  let hasUnnumberedCheckbox = false;
  for (const line of String(issue.body || "").split(/\r?\n/)) {
    const match = line.match(/^\s*- \[([ xX])\] (\d+)\. (.+)$/);
    if (match) {
      let text = match[3].trim();
      if (/^~~.*~~$/.test(text)) continue;
      checkboxes.push(match[1].toLowerCase() === "x");
      if (seen.has(Number(match[2]))) addGap(entryGaps, "ENTRY_DUPLICATE_ID", `issue ${issueRef(issue.number)}`, `Entry ${match[2]} is repeated.`);
      seen.add(Number(match[2]));
      const blockerMatch = text.match(/\s+\(blocked by (PR )?#(\d+)(?: on ([^)]+))?\)\s*$/);
      let blocker = null;
      if (blockerMatch) {
        blocker = {
          kind: blockerMatch[1] ? "pr" : "issue",
          number: Number(blockerMatch[2]),
          branch: blockerMatch[3]?.trim() || null,
          satisfied: false,
        };
        text = text.slice(0, blockerMatch.index).trim();
      }
      parsed.push({ id: Number(match[2]), text, checked: match[1].toLowerCase() === "x", blocker });
    } else if (/^\s*- \[[ xX]\]/.test(line)) {
      const checkbox = line.match(/^\s*- \[([ xX])\]\s+(.+?)\s*$/);
      const struckThrough = checkbox && /^~~.*~~$/.test(checkbox[2].trim());
      if (!struckThrough) hasUnnumberedCheckbox = true;
      if (checkbox && !struckThrough) {
        checkboxes.push(checkbox[1].toLowerCase() === "x");
      }
    }
  }
  if (parsed.length && hasUnnumberedCheckbox)
    addGap(entryGaps, "ENTRY_UNNUMBERED", `issue ${issueRef(issue.number)}`, "A checkbox entry needs a number and a period.");
  return {
    entries: parsed,
    gaps: entryGaps,
    checklistHint: parsed.length === 0 && checkboxes.length
      ? { checked: checkboxes.filter(Boolean).length, total: checkboxes.length }
      : null,
  };
}

function latestMarkers(issue, gaps = []) {
  const found = {};
  for (const comment of [...(issue.comments || [])].sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)))) {
    const line = String(comment.body || "").split(/\r?\n/, 1)[0].trim();
    if (!line.startsWith("ready-room:")) continue;
    if (!trustedAuthor(comment.authorAssociation)) {
      addGapOnce(gaps, "MARKER_UNTRUSTED_AUTHOR", `issue #${issue.number}`, "A Ready Room marker was ignored because its author association is not trusted.");
      continue;
    }
    if (line.startsWith("ready-room: approved")) found.approval = comment.body;
    else if (line.startsWith("ready-room: parked")) found.parked = line;
    else if (line.startsWith("ready-room: baseline")) found.baseline = line;
    else if (line.startsWith("ready-room: split from")) found.split = line;
    else if (line.startsWith("ready-room: deferred")) found.deferred = comment.body;
  }
  return found;
}

function markerScope(body) {
  const match = String(body || "").match(/^scope:\s*(fix|investigate)\s*$/m);
  if (match?.[1] === "investigate") return "investigate_only";
  if (match?.[1] === "fix") return "approved";
  return null;
}

function approval(issue, gaps) {
  const labels = labelsFor(issue);
  if (labels.has("ready-room:approved")) return "approved";
  if (labels.has("ready-room:investigate-only")) return "investigate_only";
  if (labels.has("ready-room:blocker-fix")) return "blocker_fix";
  if (labels.has("ready-room:proposed")) return "proposed";
  if (labels.has("ready-room:parked")) return "parked";
  if (labels.has("ready-room:declined")) return "declined";
  return markerScope(latestMarkers(issue, gaps).approval) || "unconfirmed";
}

function glob(pattern) {
  return new RegExp(`^${String(pattern).split("*").map((part) => part.replace(/[|\\{}()[\]^$+?.]/g, "\\$&")).join(".*")}$`);
}

function integrationLabel(branch, config) {
  for (const item of config.integrationBranches || []) {
    const pattern = typeof item === "string" ? item : item.pattern;
    if (pattern && glob(pattern).test(branch || "")) return true;
  }
  return false;
}

function reviewMarker(pr, config, gaps) {
  if (config.reviewRule?.type === "github_review") {
    return (pr.reviews?.totalCount || 0) > 0 || (pr.reviewRequests?.totalCount || 0) > 0 || pr.reviewRequested === true
      ? { matched: true, round: null, of: null }
      : { matched: false, round: null, of: null };
  }
  const pattern = config.reviewRule?.pattern || "^\\**Round (\\d+) of (\\d+)";
  let expression;
  try { expression = new RegExp(pattern); }
  catch { expression = /^\*\*Round (\d+) of (\d+)/; }
  for (const comment of pr.comments || []) {
    if (!trustedAuthor(comment.authorAssociation)) {
      const issueNumbers = new Set(pr.referencedIssueNumbers || []);
      const relation = parseAttribution(pr);
      if (relation) issueNumbers.add(relation.issue);
      for (const number of issueNumbers)
        addGapOnce(gaps, "MARKER_UNTRUSTED_AUTHOR", `issue #${number}`, "A fix-round comment was ignored because its author association is not trusted.");
      continue;
    }
    const firstLine = String(comment.body || "").split(/\r?\n/, 1)[0];
    const match = firstLine.match(expression);
    if (match) return { matched: true, round: Number(match[1]) || null, of: Number(match[2]) || null };
    if (/Round/i.test(firstLine) && /of/i.test(firstLine))
      addGap(gaps, "ROUND_COMMENT_MALFORMED", `PR #${pr.number}`, "A fix-round comment does not match the configured pattern.");
  }
  return { matched: false, round: null, of: null };
}

export function pullRequestStage(pr, config, gaps = []) {
  const merged = Boolean(pr.mergedAt) || String(pr.state).toUpperCase() === "MERGED";
  const base = pr.baseRefName || "";
  if (merged) {
    if (base === config.defaultBranch) return { stage: "on_main" };
    if (integrationLabel(base, config)) return { stage: "on_integration" };
    return { stage: "merged_other" };
  }
  if (String(pr.state).toUpperCase() === "CLOSED") return { stage: "ignored" };
  if (String(pr.state).toUpperCase() !== "OPEN") return { stage: "ignored" };
  if (pr.isInMergeQueue || (pr.timelineItems || []).some((event) => /AddedToMergeQueueEvent/.test(event.__typename || event.type || "")) || !pr.isDraft)
    return { stage: "landing" };
  const review = reviewMarker(pr, config, gaps);
  if (review.matched) return { stage: "review", round: review.round, of: review.of };
  return { stage: "building" };
}

function askIndex(rawAsks, config, issueNumbers) {
  const asks = [];
  const repoMatch = config.asks?.repoMatch || "";
  for (const ask of rawAsks || []) {
    const messages = ask.messages || [];
    const first = messages[0] || {};
    const last = messages.at(-1) || {};
    const latestByOperator = last.role === "operator" || last.author === config.operator?.name;
    const awaiting = ask.urgency !== "fyi" && !latestByOperator;
    const number = String(ask.title || "").match(/#(\d+)/)?.[1];
    const repoMatches = !repoMatch || String(ask.title || "").toLowerCase().includes(repoMatch.toLowerCase());
    const parsedIssue = number && repoMatches ? Number(number) : null;
    const issue = parsedIssue && issueNumbers.has(parsedIssue) ? parsedIssue : null;
    const firstBody = String(first.body || first.text || "");
    const nonempty = firstBody.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    const options = nonempty.filter((line) => /^(?:\*\*)?[A-D](?:[.)]|\*\*)/.test(line));
    asks.push({
      id: ask.id,
      title: ask.title || "",
      url: ask.url || "",
      urgency: ask.urgency || "normal",
      awaiting,
      openedAt: ask.openedAt || "",
      issue,
      question: nonempty.at(-1) || "",
      options,
    });
  }
  return asks;
}

function parseAttribution(pr) {
  const lines = String(pr.body || "").split(/\r?\n/);
  for (const line of lines) {
    const explicit = line.match(/\bPart of #(\d+)\s*:\s*items\s+([\d,\s]+)/i);
    if (explicit) return { issue: Number(explicit[1]), entries: explicit[2].split(",").map((n) => Number(n.trim())).filter(Number.isFinite), explicit: true };
    const simple = line.match(/\b(?:Part of|Closes) #(\d+)\b/i);
    if (simple) return { issue: Number(simple[1]), entries: null, explicit: false };
  }
  return null;
}

function classifyRoadmapConventions(issues, pullRequests, gaps, itemIssueNumbers) {
  const issueByNumber = new Map(issues.map((issue) => [issue.number, issue]));
  const issueConventions = new Map(issues.map((issue) => {
    const parsed = parseIssueConventions(issue);
    return [issue.number, { ...parsed, gaps: itemIssueNumbers.has(issue.number) ? parsed.gaps : [] }];
  }));
  const attributed = new Map();
  const mentions = new Map();
  for (const pr of pullRequests) {
    const referenceIssues = new Set(issues.filter((issue) => (issue.crossReferences || []).includes(pr.number)).map((issue) => issue.number));
    const merged = Boolean(pr.mergedAt) || String(pr.state).toUpperCase() === "MERGED";
    const untrustedOpen = String(pr.state).toUpperCase() === "OPEN" && !merged && !trustedAuthor(pr.authorAssociation);
    if (untrustedOpen)
      addGapOnce(gaps, "PR_UNTRUSTED_AUTHOR", `PR #${pr.number}`, "An open pull request with an untrusted author association was not attributed.");

    const relation = parseAttribution(pr);
    let attributedIssue = null;
    let entryIds = relation?.entries;
    if (!untrustedOpen && relation && referenceIssues.has(relation.issue) && issueByNumber.has(relation.issue)) {
      const conventions = issueConventions.get(relation.issue);
      if (entryIds === null) {
        if (conventions.entries.length) {
          addGap(gaps, "PR_UNATTRIBUTED", `PR #${pr.number}`, "This item has numbered entries, so the pull request needs an item list.");
        } else {
          attributedIssue = relation.issue;
          entryIds = [0];
        }
      } else {
        attributedIssue = relation.issue;
      }
    }

    if (attributedIssue !== null) {
      const target = attributed.get(attributedIssue) || new Map();
      for (const entryId of entryIds) {
        const list = target.get(entryId) || [];
        list.push(pr.number);
        target.set(entryId, list);
      }
      attributed.set(attributedIssue, target);
    }
    for (const number of referenceIssues) {
      if (number === relation?.issue) continue;
      const list = mentions.get(number) || [];
      list.push(pr.number);
      mentions.set(number, list);
    }
  }
  return { issueConventions, attributed, mentions };
}

function getIssueParents(issues) {
  const parent = new Map();
  for (const issue of issues) if (issue.parent?.number) parent.set(issue.number, issue.parent.number);
  for (const issue of issues) for (const number of issue.subIssues || []) if (!parent.has(number)) parent.set(number, issue.number);
  return parent;
}

function nearestMilestone(number, parents, milestoneByNumber, issueByNumber) {
  const seen = new Set();
  let current = number;
  while (parents.has(current) && !seen.has(current)) {
    seen.add(current);
    current = parents.get(current);
    if (milestoneByNumber.has(current)) return current;
    if (!issueByNumber.has(current)) return null;
  }
  return null;
}

function buildItemRelations(items, issues, parents) {
  const byNumber = new Map(items.map((item) => [item.number, item]));
  for (const item of items) {
    item.parent = parents.get(item.number) || item.milestone;
    const issue = issues.get(item.number);
    item._blockedBy = (issue.blockedBy || []).filter((blocker) => String(blocker.state).toUpperCase() === "OPEN").map((blocker) => blocker.number);
    item._blocking = (issue.blocking || []).filter((blocked) => String(typeof blocked === "number" ? "OPEN" : blocked.state).toUpperCase() === "OPEN")
      .map((blocked) => typeof blocked === "number" ? blocked : blocked.number);
  }
  return byNumber;
}

function relationCycleGaps(items, gaps) {
  const color = new Map();
  const stack = [];
  const numbers = new Set(items.map((item) => item.number));
  const seenCycles = new Set();
  function visit(number) {
    if (color.get(number) === 1) {
      const start = stack.indexOf(number);
      const cycle = stack.slice(start).concat(number);
      const key = [...new Set(cycle)].sort((a, b) => a - b).join(",");
      if (!seenCycles.has(key)) {
        seenCycles.add(key);
        addGap(gaps, "DEPENDENCY_CYCLE", cycle.map(issueRef).join(" -> "), "An item dependency cycle was found; the cycle is not followed.");
      }
      return;
    }
    if (color.get(number) === 2) return;
    color.set(number, 1);
    stack.push(number);
    const item = items.find((candidate) => candidate.number === number);
    for (const blocked of item?._blockedBy || []) if (numbers.has(blocked)) visit(blocked);
    stack.pop();
    color.set(number, 2);
  }
  for (const number of numbers) visit(number);
}

function openIssue(blocker, issueByNumber) {
  const issue = issueByNumber.get(blocker.number);
  return Boolean(issue && String(issue.state).toUpperCase() === "OPEN");
}

function itemStage(entry, prs) {
  const attributed = entry.prs.map((number) => prs.get(number)).filter(Boolean);
  const open = attributed.filter((pr) => OPEN_STAGES.has(pr.stage));
  if (open.length) {
    const least = open.reduce((best, pr) => STAGE_ORDER.get(pr.stage) < STAGE_ORDER.get(best.stage) ? pr : best);
    return { stage: least.stage, round: least.round ?? null, of: least.of ?? null, prs: attributed };
  }
  const merged = attributed.filter((pr) => ["merged_other", "on_integration", "on_main"].includes(pr.stage));
  if (merged.length) {
    const most = merged.reduce((best, pr) => STAGE_ORDER.get(pr.stage) > STAGE_ORDER.get(best.stage) ? pr : best);
    return { stage: most.stage, round: null, of: null, prs: attributed };
  }
  if (entry.checked) return { stage: "on_main", round: null, of: null, unverified: true, prs: attributed };
  return { stage: "not_started", round: null, of: null, prs: attributed };
}

function blockerSummary(issue, entry, issueByNumber, prs) {
  const blockers = [];
  for (const number of issue.blockedBy || []) {
    const target = typeof number === "number" ? issueByNumber.get(number) : issueByNumber.get(number.number);
    if (target && String(target.state).toUpperCase() === "OPEN") blockers.push({ kind: "issue", number: target.number, satisfied: false });
  }
  const blocker = entry.blocker;
  if (blocker) {
    if (blocker.kind === "issue") blocker.satisfied = !openIssue(blocker, issueByNumber);
    else {
      const pr = prs.get(blocker.number);
      blocker.satisfied = Boolean(pr && ["merged_other", "on_integration", "on_main"].includes(pr.stage) && pr.base === blocker.branch);
    }
    if (!blocker.satisfied) blockers.push({ ...blocker });
  }
  return blockers;
}

function itemPill(item, matchingAsks) {
  if (item.done) return "Done";
  if (matchingAsks.some((ask) => ask.awaiting)) return "Needs you";
  const unfinished = item.entries.filter((entry) => entry.stage !== "on_main");
  if (unfinished.length && unfinished.every((entry) => entry.blockers.length)) return "Blocked";
  const open = item.entries.filter((entry) => OPEN_STAGES.has(entry.stage));
  if (!open.length) return "To do";
  const most = open.reduce((best, entry) => STAGE_ORDER.get(entry.stage) > STAGE_ORDER.get(best.stage) ? entry : best);
  if (most.stage === "landing") return "Landing";
  if (most.stage === "review") return most.round && most.of ? `Fix round ${most.round} of ${most.of}` : "In review";
  return "Building";
}

function openStageCount(entries) {
  return entries.filter((entry) => OPEN_STAGES.has(entry.stage)).length;
}

function milestoneKind(labels) {
  for (const kind of ["gate", "workstream", "stretch"]) if (labels.has(`ready-room:${kind}`)) return kind;
  return null;
}

function deriveMilestoneColumns(milestones, gaps) {
  const byNumber = new Map(milestones.map((milestone) => [milestone.number, milestone]));
  const columns = new Map(), visiting = new Set();
  function column(number) {
    if (columns.has(number)) return columns.get(number);
    if (visiting.has(number)) return 0;
    visiting.add(number);
    const milestone = byNumber.get(number);
    const value = milestone.waitsOn.length ? Math.max(...milestone.waitsOn.map((dependency) => column(dependency) + 1)) : 0;
    visiting.delete(number);
    columns.set(number, value);
    return value;
  }
  for (const milestone of milestones) milestone.column = column(milestone.number);
  const maxColumn = Math.max(0, ...milestones.map((milestone) => milestone.column));
  for (const milestone of milestones) {
    if (milestone.kind === "gate") milestone.span = [milestone.column, milestone.column];
    else {
      const startRef = Number(section(milestone._body, "Starts around").match(/#(\d+)/)?.[1]);
      const aroundColumn = byNumber.get(startRef)?.column ?? 0;
      const start = Math.max(milestone.column, aroundColumn);
      const dependents = milestones.filter((other) => other.waitsOn.includes(milestone.number));
      const end = dependents.length ? Math.max(start, Math.min(...dependents.map((item) => item.column)) - 1) : Math.max(start, maxColumn);
      milestone.column = start;
      milestone.span = [start, end];
    }
  }
  for (const milestone of milestones) {
    if (milestone.waitsOn.some((number) => !byNumber.has(number))) addGap(gaps, "MILESTONE_NO_KIND", `milestone ${issueRef(milestone.number)}`, "A dependency points to an issue that is not a milestone.");
  }
}

function transitiveDependents(number, itemsByNumber) {
  const seen = new Set(), stack = [number];
  while (stack.length) {
    const current = stack.pop();
    for (const item of itemsByNumber.values()) {
      if (item._blockedBy.includes(current) && item.number !== number && !seen.has(item.number)) {
        seen.add(item.number);
        stack.push(item.number);
      }
    }
  }
  return seen;
}

function goalLane(item, milestonesByNumber) {
  return milestonesByNumber.get(item.milestone)?.lane || "";
}

function isTodo(item) {
  return isQueueEligible(item);
}

function normalizeQueueState(value) {
  const order = Array.isArray(value?.order) ? value.order.filter((number) => Number.isInteger(number) && number > 0) : [];
  const uniqueOrder = [...new Set(order)];
  const placements = value?.placements && typeof value.placements === "object" && !Array.isArray(value.placements)
    ? value.placements
    : {};
  return { order: uniqueOrder, placements: { ...placements } };
}

export function reconcileQueue(items, milestones, storedQueue = null, strategy = null) {
  const state = normalizeQueueState(storedQueue);
  const eligible = items.filter(isTodo);
  const byNumber = new Map(eligible.map((item) => [item.number, item]));
  const milestonesByNumber = new Map(milestones.map((milestone) => [milestone.number, milestone]));
  state.order = state.order.filter((number) => byNumber.has(number));
  state.placements = Object.fromEntries(Object.entries(state.placements).filter(([number]) => state.order.includes(Number(number))));
  const ranking = Array.isArray(strategy?.ranking) ? strategy.ranking : [];
  const proposals = [];

  for (const item of eligible.filter((candidate) => !state.order.includes(candidate.number)).sort((a, b) => a.number - b.number)) {
    const blocking = state.order.find((number) => item._blocking?.includes(number) ||
      byNumber.get(number)?.blockers.some((blocker) => blocker.number === item.number && !blocker.satisfied));
    let index = state.order.length;
    let reason = "New, not yet placed";
    if (blocking !== undefined) {
      index = state.order.indexOf(blocking);
      reason = `Ahead of #${blocking}, which it blocks`;
    } else {
      const sameMilestone = state.order.filter((number) => byNumber.get(number)?.milestone === item.milestone);
      if (sameMilestone.length) {
        const lastIndex = Math.max(...sameMilestone.map((number) => state.order.indexOf(number)));
        index = lastIndex + 1;
        reason = `With the rest of ${milestonesByNumber.get(item.milestone)?.title || `#${item.milestone}`}`;
      } else {
        const lane = goalLane(item, milestonesByNumber);
        const rank = ranking.indexOf(lane);
        if (rank >= 0) {
          const sameOrHigher = state.order.filter((number) => {
            const otherLane = goalLane(byNumber.get(number), milestonesByNumber);
            const otherRank = ranking.indexOf(otherLane);
            return otherRank >= 0 && otherRank <= rank;
          });
          index = sameOrHigher.length
            ? Math.max(...sameOrHigher.map((number) => state.order.indexOf(number))) + 1
            : 0;
          reason = `By goal priority: ${lane} is ranked ${rank + 1}`;
        }
      }
    }
    state.order.splice(index, 0, item.number);
    state.placements[item.number] = { reason, proposed: true, moved: false };
    proposals.push({ number: item.number, reason });
  }

  for (const number of state.order) {
    const placement = state.placements[number];
    state.placements[number] = placement && typeof placement === "object"
      ? { reason: String(placement.reason || "Previously placed"), proposed: Boolean(placement.proposed), moved: Boolean(placement.moved) }
      : { reason: "Previously placed", proposed: false, moved: false };
  }
  const todo = state.order.map((number) => {
    const placement = state.placements[number];
    return { number, reason: placement.reason, proposed: placement.proposed, moved: placement.moved };
  });
  return { queue: { todo }, state, proposals };
}

function validateStrategy(milestones, strategy, gaps) {
  if (!strategy || strategy.exists === false) {
    addGap(gaps, "STRATEGY_MISSING", "prioritization strategy", "Set a prioritization strategy for this project.");
    return;
  }
  const ranking = strategy.ranking || [];
  const openLanes = new Set(milestones.filter((milestone) => !milestone.closed).map((milestone) => milestone.lane).filter(Boolean));
  for (const lane of openLanes) if (!ranking.includes(lane))
    addGap(gaps, "STRATEGY_GOAL_UNRANKED", `lane ${lane}`, `Lane ${lane} has open milestones but is not ranked in the prioritization strategy.`);
  for (const lane of ranking) if (!milestones.some((milestone) => !milestone.closed && milestone.lane === lane))
    addGap(gaps, "STRATEGY_GOAL_FINISHED", `lane ${lane}`, `Ranked lane ${lane} has no open milestone.`);
  const closedNumbers = new Set(milestones.filter((milestone) => milestone.closed).map((milestone) => milestone.number));
  for (const match of String(strategy.direction || "").matchAll(/#(\d+)\b/g)) {
    const number = Number(match[1]);
    if (closedNumbers.has(number)) addGap(gaps, "STRATEGY_NAMES_CLOSED_MILESTONE", `milestone #${number}`, `The prioritization strategy direction refers to closed milestone #${number}.`);
  }
}

function addQueueGaps(queue, items, gaps) {
  const byNumber = new Map(items.map((item) => [item.number, item]));
  const order = queue.todo.map((row) => row.number);
  for (let index = 0; index < order.length; index++) {
    const item = byNumber.get(order[index]);
    if (!item?.blockers.length) continue;
    const unblockedAfter = order.slice(index + 1).filter((number) => !byNumber.get(number)?.blockers.length).length;
    if (unblockedAfter >= 3)
      addGap(gaps, "QUEUE_ORDER_STALE", `issue #${item.number}`, `Blocked item #${item.number} sits ahead of ${unblockedAfter} unblocked items in the queue.`);
  }
}

function deriveChanges(snapshot, baseline, fallback = {}) {
  if (!baseline) return {
    since: fallback.since || "",
    entriesDone: fallback.entriesDone || [],
    stageMoves: fallback.stageMoves || [],
    added: fallback.added || [],
    removed: fallback.removed || [],
    splits: fallback.splits || [],
  };
  const priorItems = new Map((baseline.items || []).map((item) => [item.number, item]));
  const currentItems = new Map(snapshot.items.map((item) => [item.number, item]));
  const priorEntries = new Map((baseline.items || []).flatMap((item) => item.entries.map((entry) => [`${item.number}:${entry.id}`, entry])));
  const entriesDone = [], stageMoves = [];
  for (const item of snapshot.items) for (const entry of item.entries) {
    const before = priorEntries.get(`${item.number}:${entry.id}`);
    if (!before) continue;
    if (before.stage !== "on_main" && entry.stage === "on_main") entriesDone.push({ number: item.number, entry: entry.id, text: entry.text });
    if (before.stage !== entry.stage) stageMoves.push({ number: item.number, entry: entry.id, from: before.stage, to: entry.stage });
  }
  const added = [...currentItems.keys()].filter((number) => !priorItems.has(number)).sort((a, b) => a - b);
  const removed = [...priorItems.keys()].filter((number) => !currentItems.has(number)).sort((a, b) => a - b);
  const priorSplits = new Set((baseline.changes?.splits || []).map((entry) => JSON.stringify(entry)));
  const splits = (fallback.splits || []).filter((entry) => !priorSplits.has(JSON.stringify(entry)));
  return { since: baseline.takenAt || "", entriesDone, stageMoves, added, removed, splits };
}

function deriveWatch(items, milestones, issues, prs, config, asks, now, strategy) {
  const notes = new Map(Object.entries(issues).map(([number, issue]) => [Number(number), issue]));
  const stuck = [];
  for (const item of items) {
    if (item.approval !== "approved") continue;
    for (const entry of item.entries) for (const number of entry.prs) {
      const pr = prs.find((candidate) => candidate.number === number);
      if (!pr || !OPEN_STAGES.has(pr.stage)) continue;
      const attempts = pr.mergeQueueAttempts || 0;
      const lastRound = pr.round && pr.of && pr.round >= pr.of;
      if (attempts >= (config.watch?.mergeQueueAttempts || 3) || lastRound)
        stuck.push({ number: item.number, title: item.title, pr: number, label: lastRound ? `Fix round ${pr.round} of ${pr.of}` : `${attempts} merge queue attempts`, nextStep: notes.get(item.number)?.next || "" });
    }
  }
  const openItems = items.filter((item) => String(item.state).toUpperCase() === "OPEN");
  const bottleneck = openItems.map((item) => ({ item, count: transitiveDependents(item.number, new Map(items.map((candidate) => [candidate.number, candidate]))).size }))
    .filter((row) => row.count >= 2)
    .sort((a, b) => b.count - a.count || a.item.number - b.item.number)
    .slice(0, 3)
    .map(({ item, count }) => ({ number: item.number, title: item.title, waitsOnCount: count, nextStep: notes.get(item.number)?.next || "" }));
  const quiet = [];
  const nowMs = Date.parse(now);
  const stuckMs = Math.max(0, Number(config.watch?.stuckHours || 6)) * 3600000;
  for (const item of items) {
    if (item.approval !== "approved" || !item.entries.some((entry) => OPEN_STAGES.has(entry.stage))) continue;
    const issue = notes.get(item.number);
    const dates = [issue?.updatedAt, ...item.entries.flatMap((entry) => entry.prs.map((number) => prs.find((pr) => pr.number === number)).filter((pr) => pr && OPEN_STAGES.has(pr.stage)).map((pr) => pr.updatedAt))].filter(Boolean).map(Date.parse);
    const latest = Math.max(0, ...dates);
    if (latest && nowMs - latest >= stuckMs) quiet.push({ number: item.number, title: item.title, label: "No visible activity", nextStep: issue?.next || "" });
  }
  const lanes = [...new Set(items.filter((item) => item.assigned).map((item) => item.lane).filter(Boolean))];
  const idleLane = [];
  for (const lane of lanes) {
    const laneItems = items.filter((item) => item.lane === lane);
    if (laneItems.some((item) => item.entries.some((entry) => OPEN_STAGES.has(entry.stage)))) continue;
    const available = laneItems.find((item) => item.approval === "approved" && !item.blockers.length && item.entries.every((entry) => !entry.prs.length));
    if (available) idleLane.push({ name: lane, number: available.number, title: available.title, nextStep: notes.get(available.number)?.next || "" });
  }
  const ranking = strategy?.ranking || [];
  const milestoneByNumber = new Map(milestones.map((milestone) => [milestone.number, milestone]));
  const strategySlack = Math.max(0, Number(config.watch?.strategySlack ?? 2));
  const offStrategy = [];
  for (const lane of lanes) {
    const active = items.filter((item) => item.lane === lane && item.entries.some((entry) => OPEN_STAGES.has(entry.stage)));
    for (const item of active) {
      const itemGoal = goalLane(item, milestoneByNumber);
      const itemRank = ranking.indexOf(itemGoal);
      if (itemRank < 0) continue;
      const available = items.filter((candidate) => {
        const candidateRank = ranking.indexOf(goalLane(candidate, milestoneByNumber));
        return candidateRank >= 0 && candidateRank < itemRank && isTodo(candidate) && !candidate.blockers.length &&
          (!candidate.assigned || candidate.lane === lane);
      }).length;
      if (available > strategySlack) offStrategy.push({
        lane,
        number: item.number,
        title: item.title,
        goal: itemGoal,
        higherPriorityItems: available,
        nextStep: notes.get(item.number)?.next || "",
      });
    }
  }
  return { stuck, bottleneck, quiet, idleLane, offStrategy };
}

function deriveQueue(items, milestones, now, storedQueue, strategy, priorityConfigured = false, priorityAvailable = true, dispatchConfigured = false) {
  const byNumber = new Map(items.map((item) => [item.number, item]));
  const reconciled = reconcileQueue(items, milestones, storedQueue, strategy);
  const inProgress = items.filter((item) => item.entries.some((entry) => OPEN_STAGES.has(entry.stage)));
  inProgress.sort(priorityConfigured ? comparePriority : (a, b) => {
    const fraction = (item) => item.entries.filter((entry) => entry.stage === "on_main").length / Math.max(1, item.entries.length);
    if (fraction(a) !== fraction(b)) return fraction(a) - fraction(b);
    const advanced = (item) => Math.max(...item.entries.filter((entry) => OPEN_STAGES.has(entry.stage)).map((entry) => STAGE_ORDER.get(entry.stage)));
    return advanced(a) - advanced(b) || a.number - b.number;
  });
  const cutoff = Date.parse(now) - 24 * 60 * 60 * 1000;
  const done = items.filter((item) => String(item.state).toUpperCase() === "CLOSED" && Date.parse(item.closedAt || "") >= cutoff)
    .sort((a, b) => Date.parse(b.closedAt) - Date.parse(a.closedAt));
  const queue = priorityConfigured
    ? (() => {
      const eligible = items.filter(isQueueEligible).filter((item) => item.dispatch !== "tracker" && (!dispatchConfigured || item.dispatch === "ready" || item.dispatch === "owned"));
      const ranked = priorityAvailable
        ? orderByPriority(eligible.filter((item) => typeof item.priority === "number"))
        : orderByPriority(eligible);
      const unrankedCandidates = dispatchConfigured ? eligible.filter((item) => item.dispatch === "ready") : eligible;
      const unranked = priorityAvailable ? orderByPriority(unrankedCandidates.filter((item) => typeof item.priority !== "number")) : [];
      const priorityGroups = new Map();
      for (const item of items.filter((candidate) => priorityAvailable && isPriorityRequired(candidate, dispatchConfigured) && typeof candidate.priority === "number"))
        priorityGroups.set(item.priority, [...(priorityGroups.get(item.priority) || []), item.number]);
      return {
        todo: ranked.map((item) => ({ number: item.number, reason: priorityAvailable ? `Priority ${item.priority}` : "Priority field needs attention", proposed: false, moved: false, ...(priorityAvailable ? { priority: item.priority } : {}) })),
        unranked: unranked.map((item) => ({ number: item.number, reason: "No priority number", proposed: false, moved: false })),
        priorityTies: [...priorityGroups].filter(([, numbers]) => numbers.length > 1).map(([priority, numbers]) => ({ priority, items: numbers.sort((a, b) => a - b) })),
        inProgress: inProgress.map((item) => item.number), done: done.map((item) => item.number),
      };
    })()
    : { ...reconciled.queue, inProgress: inProgress.map((item) => item.number), done: done.map((item) => item.number) };
  return {
    queue,
    state: reconciled.state,
    proposals: reconciled.proposals,
    byNumber,
  };
}

export function deriveProject(raw, config, options = {}) {
  const takenAt = options.takenAt || raw.takenAt || clockTimestamp(options.now || systemClock);
  const gaps = [];
  for (const problem of raw.boardFieldProblems || []) addGap(gaps, problem.code, problem.ref, problem.message);
  const issueByNumber = new Map((raw.issues || []).map((issue) => [issue.number, issue]));
  const parentNumbers = getIssueParents(raw.issues || []);
  const milestonesRaw = (raw.issues || []).filter((issue) => labelsFor(issue).has("ready-room:milestone"));
  if (milestonesRaw.length === 0)
    addGap(gaps, "NO_MILESTONES", "roadmap", "The roadmap is empty; add an issue with the ready-room:milestone label.");
  const milestoneByNumber = new Map(milestonesRaw.map((issue) => [issue.number, issue]));
  const itemIssues = (raw.issues || []).filter((issue) => !milestoneByNumber.has(issue.number) && nearestMilestone(issue.number, parentNumbers, milestoneByNumber, issueByNumber));
  const itemIssueNumbers = new Set(itemIssues.map((issue) => issue.number));
  const approvalLabels = ["ready-room:approved", "ready-room:investigate-only", "ready-room:proposed", "ready-room:parked"];
  const unplacedRaw = (raw.issues || []).filter((issue) => !milestoneByNumber.has(issue.number) &&
    !nearestMilestone(issue.number, parentNumbers, milestoneByNumber, issueByNumber) &&
    approvalLabels.some((name) => labelsFor(issue).has(name)));
  const referencedIssueNumbers = new Map();
  for (const issue of raw.issues || []) {
    const referencedPullRequests = new Set(issue.crossReferences || []);
    for (const match of String(issue.body || "").matchAll(/\(blocked by PR #(\d+) on [^)]+\)/g))
      referencedPullRequests.add(Number(match[1]));
    for (const number of referencedPullRequests) {
      const references = referencedIssueNumbers.get(number) || [];
      references.push(issue.number);
      referencedIssueNumbers.set(number, references);
    }
  }
  const prByNumber = new Map();
  const prs = (raw.pullRequests || []).map((pr) => {
    const result = pullRequestStage({ ...pr, referencedIssueNumbers: referencedIssueNumbers.get(pr.number) || [] }, config, gaps);
    const converted = {
      number: pr.number, title: pr.title || "", url: pr.url || "", stage: result.stage,
      base: pr.baseRefName || "", updatedAt: pr.updatedAt || "", round: result.round || null,
      of: result.of || null, isDraft: Boolean(pr.isDraft), isInMergeQueue: Boolean(pr.isInMergeQueue),
      mergeQueueAttempts: (pr.timelineItems || []).filter((event) => /AddedToMergeQueueEvent|ADDED_TO_MERGE_QUEUE_EVENT/.test(event.__typename || event.type || "")).length,
      mergedAt: pr.mergedAt || null,
    };
    prByNumber.set(pr.number, converted);
    return converted;
  });
  const conventions = classifyRoadmapConventions(raw.issues || [], raw.pullRequests || [], gaps, itemIssueNumbers);
  const asks = askIndex(raw.asks || [], config, new Set(issueByNumber.keys()));
  for (const ask of asks) if (ask.awaiting && !ask.issue)
    addGap(gaps, "ASK_NO_ISSUE", `ask ${ask.id || "unknown"}`, "An awaiting ask does not match a roadmap issue.");
  const configuredBoard = config.projectBoard || (config.lanes?.source === "project_field"
    ? { owner: config.lanes.owner, number: config.lanes.number, fields: { lane: config.lanes.field } }
    : null);
  const primaryBoardIds = configuredBoard
    ? raw.boardFieldIds?.[`${configuredBoard.owner}:${configuredBoard.number}`] || raw.primaryBoard?.fieldIds || {}
    : {};
  const primaryBoardIdentity = configuredBoard ? `${configuredBoard.owner}:${configuredBoard.number}` : "";
  const hasFieldProblem = (role) => (raw.boardFieldProblems || []).some((problem) => problem.role === role && (!problem.board || problem.board === primaryBoardIdentity));
  const dispatchConfigured = Boolean(config.projectBoard?.fields?.dispatch);
  const priorityConfigured = Boolean(config.projectBoard?.fields?.priority);
  const waitingOnConfigured = Boolean(config.projectBoard?.fields?.waitingOn);
  const dispatchAvailable = dispatchConfigured && Boolean(primaryBoardIds.dispatch) && !hasFieldProblem("dispatch");
  const priorityAvailable = priorityConfigured && Boolean(primaryBoardIds.priority) && !hasFieldProblem("priority");
  const waitingOnAvailable = waitingOnConfigured && Boolean(primaryBoardIds.waitingOn) && !hasFieldProblem("waitingOn");
  const items = [];
  for (const issue of itemIssues) {
    const milestone = nearestMilestone(issue.number, parentNumbers, milestoneByNumber, issueByNumber);
    const issueConventions = conventions.issueConventions.get(issue.number);
    gaps.push(...issueConventions.gaps);
    const parsed = issueConventions.entries;
    const sourceEntries = parsed.length ? parsed : [{ id: 0, text: issue.title || "", checked: false, blocker: null }];
    const itemApproval = approval(issue, gaps);
    if (itemApproval === "unconfirmed") addGap(gaps, "ITEM_UNCONFIRMED", `issue #${issue.number}`, "The item has no roadmap approval label or marker.");
    const entryMap = conventions.attributed.get(issue.number) || new Map();
    const entries = sourceEntries.map((source) => {
      const state = itemStage({ ...source, prs: entryMap.get(source.id) || [] }, prByNumber);
      const blockers = blockerSummary(issue, source, issueByNumber, prByNumber);
      return {
        id: source.id, text: source.text, stage: state.stage,
        ...(state.round ? { round: state.round } : {}),
        ...(state.of ? { of: state.of } : {}),
        unverified: Boolean(state.unverified),
        blocker: source.blocker ? { ...source.blocker } : null,
        prs: entryMap.get(source.id) || [],
        blockers,
      };
    });
    const counts = COUNT_TEMPLATE();
    for (const entry of entries) counts[entry.stage] = (counts[entry.stage] || 0) + 1;
    const boardRecord = raw.boardByIssue?.[issue.number] || {};
    const dispatchExpected = String(issue.state || "OPEN").toUpperCase() === "OPEN" && !["parked", "proposed"].includes(itemApproval);
    const boardDispatch = dispatchAvailable && dispatchExpected ? dispatchMeaning(boardRecord.dispatch, config.projectBoard) : null;
    const item = {
      number: issue.number, title: issue.title || "", url: issue.url || "", milestone,
      parent: issue.parent?.number || milestone, lane: raw.lanesByIssue?.[issue.number] || boardRecord.lane || "",
      dispatch: boardDispatch,
      waitingOn: waitingOnAvailable && typeof boardRecord.waitingOn === "string" ? boardRecord.waitingOn : "",
      priority: priorityAvailable && typeof boardRecord.priority === "number" && Number.isFinite(boardRecord.priority) ? boardRecord.priority : null,
      boardFields: Array.isArray(boardRecord.boardFields) ? boardRecord.boardFields : [],
      assigned: Boolean(raw.lanesByIssue?.[issue.number] || boardRecord.lane),
      approval: itemApproval, pill: "", counts, total: entries.length,
      blockers: [...new Map(entries.flatMap((entry) => entry.blockers).map((blocker) => [`${blocker.kind}:${blocker.number}`, blocker])).values()],
      closedAt: issue.closedAt || null, state: issue.state || "OPEN", entries,
      ...(issueConventions.checklistHint ? { checklistHint: issueConventions.checklistHint } : {}),
      ...(conventions.mentions.has(issue.number) ? { mentions: conventions.mentions.get(issue.number) } : {}),
    };
    item.done = String(issue.state).toUpperCase() === "CLOSED" || entries.every((entry) => entry.stage === "on_main");
    item.pill = itemPill(item, asks.filter((ask) => ask.issue === item.number));
    if (priorityAvailable && isPriorityRequired(item, dispatchAvailable) && item.priority === null)
      addGap(gaps, "BOARD_PRIORITY_UNRANKED", `issue #${item.number}`, `Dispatchable item #${item.number} has no number in the configured priority field.`);
    const split = latestMarkers(issue, gaps).split;
    if (split && !/entries\s+\d+(?:\s*,\s*\d+)*/i.test(split)) addGap(gaps, "SPLIT_TOOK_NO_ENTRIES", `issue #${issue.number}`, "The split marker does not name any entry IDs.");
    items.push(item);
  }
  const unplaced = unplacedRaw.map((issue) => {
    const itemApproval = approval(issue, gaps);
    const boardRecord = raw.boardByIssue?.[issue.number] || {};
    const parent = parentNumbers.get(issue.number) || issue.parent?.number || null;
    if (itemApproval === "approved") addGap(gaps, "ITEM_APPROVED_UNPLACED", `issue #${issue.number}`, "Approved work is not under a milestone issue.");
    if (itemApproval === "investigate_only") addGap(gaps, "ITEM_INVESTIGATE_ONLY_UNPLACED", `issue #${issue.number}`, "Investigate-only work is not under a milestone issue.");
    return {
      number: issue.number, title: issue.title || "", url: issue.url || "", approval: itemApproval,
      labels: [...labelsFor(issue)].sort(), parent, milestone: null,
      lane: raw.lanesByIssue?.[issue.number] || boardRecord.lane || "",
      dispatch: dispatchAvailable ? dispatchMeaning(boardRecord.dispatch, config.projectBoard) : null,
      waitingOn: waitingOnAvailable && typeof boardRecord.waitingOn === "string" ? boardRecord.waitingOn : "",
      priority: priorityAvailable && typeof boardRecord.priority === "number" && Number.isFinite(boardRecord.priority) ? boardRecord.priority : null,
      boardFields: Array.isArray(boardRecord.boardFields) ? boardRecord.boardFields : [],
      state: issue.state || "OPEN", pill: "Unplaced", unplaced: true,
    };
  });
  buildItemRelations(items, issueByNumber, parentNumbers);
  relationCycleGaps(items, gaps);
  if (priorityAvailable) {
    const rankedByValue = new Map();
    for (const item of items.filter((candidate) => isPriorityRequired(candidate, dispatchAvailable) && candidate.priority !== null))
      rankedByValue.set(item.priority, [...(rankedByValue.get(item.priority) || []), item.number]);
    for (const [priority, numbers] of rankedByValue) if (numbers.length > 1)
      addGap(gaps, "BOARD_PRIORITY_TIE", `priority ${priority}`, `Items ${numbers.sort((a, b) => a - b).map((number) => `#${number}`).join(", ")} share this priority number.`);
  }

  const milestones = milestonesRaw.map((issue) => {
    const labels = labelsFor(issue);
    const kinds = ["gate", "workstream", "stretch"].filter((value) => labels.has(`ready-room:${value}`));
    const kind = milestoneKind(labels);
    if (kinds.length !== 1) addGap(gaps, "MILESTONE_NO_KIND", `milestone #${issue.number}`, "Choose exactly one milestone kind label.");
    const lane = section(issue.body, "Lane").split(/\r?\n/)[0]?.trim() || "";
    const charter = {
      doneMeans: section(issue.body, "Done means"),
      belongs: section(issue.body, "Belongs here"),
      doesNotBelong: section(issue.body, "Does not belong"),
      unlockedBy: section(issue.body, "Unlocked by"),
    };
    if (!charter.doneMeans || !charter.belongs || !charter.doesNotBelong) addGap(gaps, "MILESTONE_CHARTER_EMPTY", `milestone #${issue.number}`, "Fill in Done means, Belongs here, and Does not belong.");
    if (!lane) addGap(gaps, "MILESTONE_NO_LANE", `milestone #${issue.number}`, "Add one lane name under ## Lane.");
    const childItems = items.filter((item) => item.milestone === issue.number);
    if (String(issue.state).toUpperCase() === "OPEN" && childItems.length === 0) addGap(gaps, "MILESTONE_NO_ITEMS", `milestone #${issue.number}`, "An open milestone needs at least one roadmap item.");
    const counts = COUNT_TEMPLATE();
    for (const item of childItems) for (const [stage, count] of Object.entries(item.counts)) counts[stage] += count;
    const total = childItems.reduce((sum, item) => sum + item.total, 0);
    const blockers = (issue.blockedBy || []).filter((blocker) => String(blocker.state).toUpperCase() === "OPEN").map((blocker) => blocker.number);
    const waitsOn = blockers.filter((number) => milestoneByNumber.has(number));
    const marker = latestMarkers(issue, gaps).baseline?.match(/^ready-room: baseline (\d+) entries on (\d{4}-\d{2}-\d{2})/);
    const baseline = marker ? Number(marker[1]) : 0;
    return {
      number: issue.number, title: issue.title || "", url: issue.url || "", kind: kind || "gate",
      lane, closed: String(issue.state).toUpperCase() === "CLOSED", charter, waitsOn,
      holdsChain: false, pill: "", counts, total, baseline, growth: total - baseline,
      column: 0, span: [0, 0], items: childItems.map((item) => item.number), _body: issue.body || "",
      _issue: issue, _blockerNote: raw.notes?.[issue.number]?.blocked || "",
    };
  });
  const milestoneByNo = new Map(milestones.map((milestone) => [milestone.number, milestone]));
  for (const item of items) if (!item.lane) item.lane = milestoneByNo.get(item.milestone)?.lane || "";
  const strategy = options.strategy || null;
  validateStrategy(milestones, strategy, gaps);
  for (const milestone of milestones) {
    milestone.holdsChain = !milestone.closed && milestone.waitsOn.length === 0 && milestones.some((other) => !other.closed && other.waitsOn.includes(milestone.number));
    const matchingAsk = asks.some((ask) => ask.awaiting && (ask.issue === milestone.number || milestone.items.includes(ask.issue)));
    const openEntries = items.filter((item) => item.milestone === milestone.number).flatMap((item) => item.entries).filter((entry) => OPEN_STAGES.has(entry.stage)).length;
    if (milestone.closed) milestone.pill = "Done";
    else if (labelsFor(milestone._issue).has("ready-room:on-hold")) milestone.pill = "On hold";
    else if (milestone.waitsOn.length || !milestone.counts.building && !milestone.counts.review && !milestone.counts.landing && !milestone.counts.merged_other && !milestone.counts.on_integration && !milestone.counts.on_main) milestone.pill = "Not started";
    else if (matchingAsk && !openEntries) milestone.pill = "Waiting on you";
    else if (milestone._blockerNote) milestone.pill = "Blocked";
    else milestone.pill = "In progress";
  }
  // A project-wide dependency cycle is reported without recursing further.
  const milestoneColors = new Map();
  const milestoneStack = [];
  function checkMilestoneCycle(number) {
    if (milestoneColors.get(number) === 1) {
      addGap(gaps, "DEPENDENCY_CYCLE", milestoneStack.concat(number).map(issueRef).join(" -> "), "A milestone dependency cycle was found; the cycle is not followed.");
      return;
    }
    if (milestoneColors.get(number) === 2) return;
    milestoneColors.set(number, 1); milestoneStack.push(number);
    for (const blocked of milestoneByNo.get(number)?.waitsOn || []) checkMilestoneCycle(blocked);
    milestoneStack.pop(); milestoneColors.set(number, 2);
  }
  for (const milestone of milestones) checkMilestoneCycle(milestone.number);
  deriveMilestoneColumns(milestones, gaps);

  const itemByNumber = new Map(items.map((item) => [item.number, item]));
  const proposalItems = [...items, ...unplaced];
  const proposed = proposalItems.filter((item) => item.approval === "proposed").map((item) => item.number);
  const parked = proposalItems.filter((item) => item.approval === "parked").map((item) => {
    const parkedMarker = latestMarkers(issueByNumber.get(item.number), gaps).parked || "";
    const until = parkedMarker.match(/until\s+(.+)$/)?.[1] || "planning";
    return { number: item.number, until };
  });
  const lanesOrdered = [...new Set(milestones.map((milestone) => milestone.lane).filter(Boolean))]
    .sort((a, b) => {
      const left = (config.laneOrder || []).indexOf(a), right = (config.laneOrder || []).indexOf(b);
      return (left < 0 ? 999 : left) - (right < 0 ? 999 : right) || a.localeCompare(b);
    });
  const priorityWorkOrder = (candidates) => orderByPriority(candidates, priorityAvailable);
  const lanes = lanesOrdered.map((name) => {
    const laneItems = items.filter((item) => item.lane === name);
    const active = laneItems.find((item) => item.entries.some((entry) => OPEN_STAGES.has(entry.stage)));
    const lane = { name, pill: active ? "Active" : "Quiet", item: active?.number ?? laneItems[0]?.number ?? null };
    if (dispatchConfigured) {
      lane.current = priorityWorkOrder(items.filter((item) => item.dispatch === "owned" && item.lane === name)).map((item) => item.number);
      lane.ready = priorityWorkOrder(items.filter((item) => item.dispatch === "ready" && item.assigned && item.lane === name && isOfferable(item, true))).map((item) => item.number);
    }
    return lane;
  });
  const notes = Object.fromEntries((raw.issues || []).map((issue) => [issue.number, {
    ...(raw.notes?.[issue.number] || {}), updatedAt: issue.updatedAt,
  }]));
  const watch = deriveWatch(items, milestones, notes, prs, config, asks, takenAt, strategy);
  const queueResult = deriveQueue(items, milestones, takenAt, options.queueState, strategy, priorityConfigured, priorityAvailable, dispatchAvailable);
  const queue = queueResult.queue;
  const availableReadyItems = dispatchConfigured
    ? priorityWorkOrder(items.filter((item) => item.dispatch === "ready" && isOfferable(item, true)))
    : [];
  const readyItems = availableReadyItems.map((item) => item.number);
  const unassignedReadyItems = availableReadyItems.filter((item) => !item.assigned).map((item) => item.number);
  const decisionItems = dispatchConfigured ? items.filter((item) => item.dispatch === "decision").map((item) => item.number) : [];
  const unclassifiedItems = dispatchConfigured ? items.filter((item) => item.dispatch === "unclassified").map((item) => item.number) : [];
  const since = raw.changes?.since || "";
  const snapshotBoardConfig = config.projectBoard || (config.lanes?.source === "project_field"
    ? { owner: config.lanes.owner, number: config.lanes.number }
    : null);
  const snapshot = {
    version: 1,
    takenAt,
    project: config.name,
    milestones: milestones.map(({ _body, _issue, _blockerNote, ...milestone }) => milestone),
    items: items.map(({ _blockedBy, _blocking, state, done, ...item }) => ({
      ...item,
      entries: item.entries.map(({ blockers: _entryBlockers, ...entry }) => entry),
    })),
    unplaced,
    prs: prs.map(({ isDraft, isInMergeQueue, mergeQueueAttempts, mergedAt, round, of, ...pr }) => ({ ...pr, ...(round ? { round } : {}), ...(of ? { of } : {}) })),
    asks,
    lanes,
    board: snapshotBoardConfig ? {
      owner: snapshotBoardConfig.owner,
      number: snapshotBoardConfig.number,
      fieldIds: raw.boardFieldIds?.[`${snapshotBoardConfig.owner}:${snapshotBoardConfig.number}`] || raw.primaryBoard?.fieldIds || {},
      fieldIdsByProject: raw.boardFieldIds || {},
      dispatchConfigured,
      dispatchAvailable,
      priorityConfigured,
      priorityAvailable,
      waitingOnConfigured,
      waitingOnAvailable,
    } : null,
    dispatch: dispatchConfigured ? { configured: true, ready: readyItems, unassignedReady: unassignedReadyItems, decisions: decisionItems, unclassified: unclassifiedItems } : null,
    watch,
    queue,
    strategy: strategy ? {
      path: strategy.path || "",
      ranking: strategy.ranking || [],
      direction: strategy.direction || "",
      updatedAt: strategy.updatedAt || "",
      approvedBy: strategy.approvedBy || "",
    } : null,
    proposed,
    parked,
    changes: { since, entriesDone: raw.changes?.entriesDone || [], stageMoves: raw.changes?.stageMoves || [], added: raw.changes?.added || [], removed: raw.changes?.removed || [], splits: raw.changes?.splits || [] },
    gaps,
  };
  snapshot.changes = deriveChanges(snapshot, options.briefingSnapshot || null, raw.changes || {});
  addQueueGaps(queue, items, gaps);
  Object.defineProperty(snapshot, "queueState", { value: queueResult.state, enumerable: false });
  Object.defineProperty(snapshot, "queueProposals", { value: queueResult.proposals, enumerable: false });
  return snapshot;
}

export function checkGaps(snapshot) {
  return snapshot.gaps;
}
