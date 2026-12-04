const $ = (selector, root = document) => root.querySelector(selector);
const NS = "http://www.w3.org/2000/svg";
const PRINT_LAYOUT_WIDTH_PX = 1440;
const PRINT_WRAP_PADDING_PX = 24;
const PRINT_MARGIN_MM = 10;
const PRINT_MARGIN_PX = PRINT_MARGIN_MM * 96 / 25.4;
const PRINT_MAX_PAGE_INCHES = 199;
const PRINT_MAX_CONTENT_PX = PRINT_MAX_PAGE_INCHES * 96 - PRINT_MARGIN_PX * 2;
const STAGES = [
  ["on_main", "On main", "stage-main"],
  ["on_integration", "On release candidate", "stage-integration"],
  ["landing", "Landing", "stage-landing"],
  ["merged_other", "Merged elsewhere", "stage-merged"],
  ["review", "Review and fixes", "stage-review"],
  ["building", "Building", "stage-building"],
  ["not_started", "Not started", "stage-none"],
];
const WATCH = [
  ["stuck", "Stuck"],
  ["bottleneck", "Bottleneck"],
  ["quiet", "No visible activity"],
  ["idleLane", "Idle lane"],
  ["offStrategy", "Off-strategy work"],
];
let state = null;
const initialStateNode = $("#initial-state");
const printMode = Boolean(initialStateNode);
let selectedView = "map";
let selectedMilestone = null;
let sectionErrors = 0;
let commentMode = false;
let conversationsPanelOpen = false;
let currentPopover = null;
let currentPopoverAnchor = null;
let heldStatePayload = null;
let stateLoadSequence = 0;
const entryRowStates = new Map();
const expandedMapCards = new Set();

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text !== undefined && text !== null) result.textContent = String(text);
  if (className) result.className = className;
  return result;
}

function append(parent, tag, text, className) {
  const child = node(tag, text, className);
  parent.append(child);
  return child;
}

function anchorElement(element, kind, issue, entry, label) {
  element.dataset.anchor = JSON.stringify({
    kind,
    issue: issue === undefined ? null : issue,
    entry: entry === undefined ? null : entry,
    label: String(label || "Roadmap detail").replace(/\s+/g, " ").trim().slice(0, 200),
  });
  return element;
}

function anchorData(element) {
  try { return JSON.parse(element?.dataset?.anchor || "null"); }
  catch { return null; }
}

function sameAnchor(left, right) {
  return Boolean(left && right && left.kind === right.kind && Number(left.issue ?? -1) === Number(right.issue ?? -1) && Number(left.entry ?? -1) === Number(right.entry ?? -1));
}

function addActionError(control, message) {
  const container = control?.closest(".action-popover, .control-area, .entry-actions, .parked-actions, .action-wrap") || control?.parentElement;
  if (!container) return;
  container.querySelectorAll(":scope > .action-error").forEach((item) => item.remove());
  container.append(node("span", message, "action-error"));
}

function entryRowKey(milestoneNumber, itemNumber) {
  return `${Number(milestoneNumber)}:${Number(itemNumber)}`;
}

function pruneEntryRowStates() {
  const milestones = new Set(valuesOf(state?.snapshot?.milestones).map((milestone) => Number(milestone.number)));
  const items = new Map(valuesOf(state?.snapshot?.items).map((item) => [Number(item.number), item]));
  for (const key of entryRowStates.keys()) {
    const [milestoneNumber, itemNumber] = key.split(":").map(Number);
    const item = items.get(itemNumber);
    if (!milestones.has(milestoneNumber) || !item || item.closed === true || item.closedAt || item.closed_at || item.state === "closed")
      entryRowStates.delete(key);
  }
}

function anchorStateKey(anchor) {
  return `${anchor?.kind || "detail"}:${anchor?.issue ?? ""}:${anchor?.entry ?? ""}`;
}

function setConversationsPanelOpen(open) {
  conversationsPanelOpen = Boolean(open);
  $("#conversations-panel").hidden = !conversationsPanelOpen;
  $("#conversation-count").setAttribute("aria-expanded", String(conversationsPanelOpen));
}

function preserveNewerLocalStores(payload) {
  if (!state) return payload;
  const merged = { ...payload };
  for (const key of ["threads", "acks", "decisions"]) {
    const currentRevision = Number.isInteger(state[key]?.revision) ? state[key].revision : -1;
    const incomingRevision = Number.isInteger(payload[key]?.revision) ? payload[key].revision : -1;
    if (currentRevision > incomingRevision) merged[key] = state[key];
  }
  return merged;
}

function clearDecisionDrafts(issueNumber) {
  for (const area of document.querySelectorAll("[data-decision-issue]")) {
    if (Number(area.dataset.decisionIssue) !== Number(issueNumber)) continue;
    const reason = area.querySelector(".defer-reason");
    if (reason) reason.value = "";
  }
}

function clearCompletedDecisionDrafts(previous, next) {
  const previousRequests = valuesOf(previous?.decisions);
  for (const request of valuesOf(next?.decisions)) {
    if (!previousRequests.some((item) => item.id === request.id && item.state === "requested")) continue;
    if (["done", "failed", "withdrawn"].includes(request.state)) clearDecisionDrafts(request.issue);
  }
}

function clearActionErrors(container) {
  container?.querySelectorAll(".action-error").forEach((item) => item.remove());
}

function makeButton(label, className = "button") {
  const button = node("button", label, className);
  button.type = "button";
  return button;
}

function readOnlyTitle() {
  return state?.config?.readOnly === true
    ? "This Ready Room project is read-only; GitHub writes are disabled."
    : "";
}

function safeNumber(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function safeLink(value, label, className = "") {
  let url;
  try { url = new URL(String(value)); } catch { return node("span", label, className); }
  if (url.protocol !== "https:") return node("span", label, className);
  const link = node("a", label, className);
  link.href = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function trustedGitHubUrl(value) {
  let url;
  try { url = new URL(String(value)); } catch { return null; }
  if (url.protocol !== "https:" || url.hostname !== "github.com" || url.username || url.password) return null;
  return url.href;
}

function configuredGitHubUrl(record, kind) {
  const number = Number(record?.number);
  if (!Number.isSafeInteger(number) || number <= 0) return null;
  if (record.url !== undefined && record.url !== null && String(record.url).trim() !== "")
    return trustedGitHubUrl(record.url);
  const repo = String(state?.config?.repo || "");
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]*\/[A-Za-z0-9][A-Za-z0-9._-]*$/.test(repo)) return null;
  return `https://github.com/${repo}/${kind === "pull" ? "pull" : "issues"}/${number}`;
}

function issueLabel(record, number = record?.number) {
  const title = record?.title ? String(record.title) : `Issue #${number}`;
  return `#${number} ${title}`;
}

function checklistHintText(item) {
  const hint = item?.checklistHint;
  return hint ? `${hint.checked} of ${hint.total} checked` : "";
}

function pullRequestByNumber(number) {
  return valuesOf(state?.snapshot?.prs).find((pr) => Number(pr.number) === Number(number)) || null;
}

function pullRequestReferences(numbers, item) {
  const fragment = document.createDocumentFragment();
  valuesOf(numbers).forEach((number, index) => {
    if (index) fragment.append(document.createTextNode(" · "));
    const pr = pullRequestByNumber(number);
    fragment.append(githubRecordLink(pr || { number }, {
      kind: "pull",
      label: `#${number}${pr?.title ? ` ${pr.title}` : ""}`,
      anchor: { kind: "item", issue: item.number, label: item.title },
    }));
  });
  return fragment;
}

function githubRecordLink(record, { kind = "issue", label, anchor, className = "" } = {}) {
  const number = Number(record?.number);
  const text = label || issueLabel(record, number);
  const href = configuredGitHubUrl(record, kind);
  if (!href) return node("span", text, "issue-reference");
  const link = node("a", text, `issue-link ${className}`.trim());
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  const anchorKind = anchor?.kind || (kind === "pull" ? "item" : kind === "milestone" ? "milestone" : "item");
  const anchorIssue = anchor?.issue ?? number;
  anchorElement(link, anchorKind, Number(anchorIssue), anchor?.entry ?? null, anchor?.label || text);
  return link;
}

function issueRecordByNumber(number) {
  return itemByNumber(number) || milestoneByNumber(number) || null;
}

function issueLinkForNumber(number, options = {}) {
  const record = options.kind === "milestone" ? milestoneByNumber(number) : issueRecordByNumber(number);
  if (!record) return node("span", options.label || issueLabel(null, number), "issue-reference");
  return githubRecordLink(record, { ...options, kind: options.kind === "milestone" ? "milestone" : "issue" });
}

function referenceFragment(numbers, { kind = "issue", anchor, separator = " · " } = {}) {
  const fragment = document.createDocumentFragment();
  valuesOf(numbers).forEach((number, index) => {
    if (index) fragment.append(document.createTextNode(separator));
    fragment.append(issueLinkForNumber(number, { kind, anchor }));
  });
  return fragment;
}

function appendReferences(parent, numbers, options = {}) {
  const fragment = referenceFragment(numbers, options);
  parent.append(fragment);
  return parent;
}

function richIssueText(value, anchor = null) {
  const text = String(value ?? "");
  const fragment = document.createDocumentFragment();
  const pattern = /#(\d+)\b/g;
  let cursor = 0;
  for (const match of text.matchAll(pattern)) {
    const number = Number(match[1]);
    const record = issueRecordByNumber(number);
    if (!record) continue;
    fragment.append(document.createTextNode(text.slice(cursor, match.index)));
    const title = String(record.title || "");
    let end = match.index + match[0].length;
    if (title && text.slice(end).startsWith(` ${title}`)) end += title.length + 1;
    fragment.append(githubRecordLink(record, { label: issueLabel(record, number), anchor }));
    cursor = end;
  }
  fragment.append(document.createTextNode(text.slice(cursor)));
  return fragment;
}

function formatTime(value, options = { dateStyle: "medium", timeStyle: "short" }) {
  if (!value) return "Not recorded";
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return String(value);
  return new Intl.DateTimeFormat(undefined, options).format(date);
}

function age(value) {
  const date = Date.parse(value || "");
  if (!Number.isFinite(date)) return "";
  const hours = Math.max(0, Math.floor((Date.now() - date) / 3_600_000));
  if (hours < 1) return "updated less than an hour ago";
  if (hours < 24) return `updated ${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.floor(hours / 24);
  return `updated ${days} day${days === 1 ? "" : "s"} ago`;
}

function waitingAge(value) {
  const opened = Date.parse(value || "");
  if (!Number.isFinite(opened)) return "waiting age unknown";
  const minutes = Math.max(0, Math.floor((Date.now() - opened) / 60_000));
  if (minutes < 60) return "waiting less than an hour";
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `waiting ${hours} hour${hours === 1 ? "" : "s"}`;
  const days = Math.floor(hours / 24);
  return `waiting ${days} day${days === 1 ? "" : "s"}`;
}

function valuesOf(list) {
  return Array.isArray(list) ? list : [];
}

function itemByNumber(number) {
  return [...valuesOf(state?.snapshot?.items), ...valuesOf(state?.snapshot?.unplaced)]
    .find((item) => Number(item.number) === Number(number));
}

function milestoneByNumber(number) {
  return valuesOf(state?.snapshot?.milestones).find((item) => Number(item.number) === Number(number));
}

function itemName(number) {
  const item = itemByNumber(number);
  return item ? item.title : `Issue #${number}`;
}

function milestoneName(number) {
  const milestone = milestoneByNumber(number);
  return milestone ? milestone.title : `Milestone #${number}`;
}

function decisionRequests() {
  return valuesOf(state?.decisions?.decisions);
}

function isPlanPreview() {
  return Boolean(state?.planPreview);
}

function decisionRequestForDisplay(number) {
  const requests = decisionRequests().filter((request) => Number(request.issue) === Number(number) && request.action === "defer" && request.state !== "withdrawn");
  return requests.find((request) => request.state === "requested") || requests.at(-1) || null;
}

function decisionDescription(request) {
  return request.action === "defer" ? "defer" : "";
}

function renderDecisionRequest(area, issueNumber) {
  const request = decisionRequestForDisplay(issueNumber);
  if (!request) return null;
  const status = append(area, "div", null, "decision-request-status");
  if (request.state === "requested") {
    append(status, "p", `Requested: ${decisionDescription(request)}. Waiting for the roadmap maintainer.`);
    if (!isPlanPreview() && request.result?.delivery === "not_delivered") {
      append(status, "p", `Not delivered: ${request.result.reason || "The notification could not be sent."}`, "delivery-warning");
      const resend = makeButton("Send again", "text-button");
      resend.addEventListener("click", () => retryDecisionRequest(request, resend, area));
      status.append(resend);
    }
    if (!isPlanPreview()) {
      const withdraw = makeButton("Withdraw", "text-button");
      withdraw.addEventListener("click", () => withdrawDecisionRequest(request, withdraw, area));
      status.append(withdraw);
    }
  } else if (request.state === "done") {
    append(status, "p", `Done: ${formatTime(request.resolvedAt)}.`);
  } else if (request.state === "failed") {
    append(status, "p", `The maintainer could not complete this: ${request.result || "No reason was recorded."}`);
  }
  return request;
}

function decisionRevision() {
  return Number.isInteger(state?.decisions?.revision) ? state.decisions.revision : 0;
}

function replaceDecisionState(payload) {
  if (!Array.isArray(payload?.decisions) || !Number.isInteger(payload?.revision)) return;
  state.decisions = { decisions: payload.decisions, revision: payload.revision };
}

function noteFor(number) {
  const notes = state?.notes || {};
  return notes[String(number)] || notes[number] || {};
}

function normalizedAckList() {
  if (Array.isArray(state?.acks)) return state.acks;
  if (Array.isArray(state?.acks?.acknowledged)) return state.acks.acknowledged;
  return [];
}

function acknowledged(issue, entry = undefined) {
  const unacknowledged = state?.unacknowledged;
  if (unacknowledged && Array.isArray(unacknowledged.blockerFix) && Array.isArray(unacknowledged.other)) {
    const id = entry === undefined ? `item:${issue}` : `entry:${issue}:${entry}`;
    return ![...unacknowledged.blockerFix, ...unacknowledged.other].some((addition) => addition.id === id);
  }
  const acknowledgements = normalizedAckList();
  if (acknowledgements.includes(`item:${issue}`) || acknowledgements.includes(`milestone:${issue}`)) return true;
  if (entry !== undefined && acknowledgements.includes(`entry:${issue}:${entry}`)) return true;
  return acknowledgements.some((record) => {
    if (record === issue || record === String(issue)) return entry === undefined;
    if (!record || typeof record !== "object") return false;
    const sameIssue = Number(record.issue ?? record.item ?? record.number) === Number(issue);
    if (!sameIssue) return false;
    if (entry === undefined) return record.all === true || record.entry === undefined;
    return record.entry === undefined || Number(record.entry) === Number(entry);
  });
}

function issueRefs(value) {
  if (!Array.isArray(value)) return [];
  return value.map((record) => typeof record === "object" && record !== null ? record.number ?? record.issue : record).filter((number) => Number.isFinite(Number(number))).map(Number);
}

function itemFinished(item) {
  const status = String(item?.pill || "").toLowerCase();
  const closed = item?.closed === true || Boolean(item?.closedAt || item?.closed_at) || item?.state === "closed";
  const counts = item?.counts || {};
  const completed = safeNumber(counts.on_main) + safeNumber(counts.merged_other);
  const total = safeNumber(item?.total, Object.values(counts).reduce((sum, count) => sum + safeNumber(count), 0));
  return closed || /\b(done|complete|closed|finished)\b/.test(status) || (total > 0 && completed >= total);
}

function itemStatusLabel(item) {
  if (!item) return "";
  if (item.pill) return String(item.pill);
  if (itemFinished(item)) return "Done";
  const counts = item.counts || {};
  const labels = [
    ["review", "Review"],
    ["building", "Building"],
    ["landing", "Landing"],
    ["on_integration", "On integration"],
    ["not_started", "To do"],
    ["on_main", "On main"],
    ["merged_other", "Merged elsewhere"],
  ];
  return labels.find(([key]) => safeNumber(counts[key]) > 0)?.[1] || "To do";
}

const DISPATCH_LABELS = Object.freeze({
  owned: "Owned",
  ready: "Ready",
  waiting: "Waiting",
  decision: "Decision",
  tracker: "Tracker",
  unclassified: "Unclassified",
});

function itemDispatchLabel(item) {
  if (!item || item.closedAt || ["parked", "proposed"].includes(item.approval)) return "";
  if (item.dispatch) return DISPATCH_LABELS[item.dispatch] || "Unclassified";
  if (state.snapshot.board?.dispatchConfigured && state.snapshot.board.dispatchAvailable === false) return "Unavailable";
  return "";
}

function itemStatusStage(item) {
  const status = itemStatusLabel(item).toLowerCase();
  if (/\b(done|complete|closed|finished|on main)\b/.test(status)) return "stage-main";
  if (/integration|release candidate/.test(status)) return "stage-integration";
  if (/landing/.test(status)) return "stage-landing";
  if (/review|needs you|decision/.test(status)) return "stage-review";
  if (/build|progress|active/.test(status)) return "stage-building";
  if (/to do|not started|queued/.test(status)) return "stage-none";
  const counts = item?.counts || {};
  return STAGES.find(([key]) => safeNumber(counts[key]) > 0)?.[2] || "stage-none";
}

function queueIssueRank() {
  const order = [
    ...valuesOf(state?.snapshot?.queue?.todo),
    ...valuesOf(state?.snapshot?.queue?.unranked),
    ...valuesOf(state?.snapshot?.queue?.inProgress),
    ...valuesOf(state?.snapshot?.queue?.done),
  ].map((value) => Number(typeof value === "object" && value !== null ? value.number ?? value.issue : value));
  return new Map(order.map((number, index) => [number, index]));
}

function itemsForMilestone(milestone) {
  const rank = queueIssueRank();
  return valuesOf(state?.snapshot?.items)
    .map((item, index) => ({ item, index }))
    .filter(({ item }) => Number(item.milestone) === Number(milestone.number))
    .sort((left, right) => {
      const leftFinished = itemFinished(left.item);
      const rightFinished = itemFinished(right.item);
      if (leftFinished !== rightFinished) return leftFinished ? 1 : -1;
      const leftRank = rank.get(Number(left.item.number));
      const rightRank = rank.get(Number(right.item.number));
      if (leftRank !== undefined || rightRank !== undefined) {
        if (leftRank === undefined) return 1;
        if (rightRank === undefined) return -1;
        if (leftRank !== rightRank) return leftRank - rightRank;
      }
      return left.index - right.index;
    })
    .map(({ item }) => item);
}

function statusClass(value) {
  const status = String(value || "").toLowerCase();
  if (status.includes("done") || status === "closed") return "done";
  if (status.includes("block")) return "blocked";
  if (status.includes("you") || status.includes("waiting") || status.includes("decision")) return "needs-you";
  if (status.includes("hold")) return "on-hold";
  if (status.includes("progress") || status.includes("active") || status.includes("review") || status.includes("build") || status.includes("landing")) return "in-progress";
  return "";
}

function pill(value) {
  return node("span", value || "Not started", `pill ${statusClass(value)}`);
}

function stageBar(record, extraClass = "") {
  const counts = record?.counts || {};
  const total = Math.max(0, safeNumber(record?.total, Object.values(counts).reduce((sum, value) => sum + safeNumber(value), 0)));
  const bar = node("div", null, `stage-bar ${extraClass}`.trim());
  bar.setAttribute("role", "img");
  bar.setAttribute("aria-label", `${total} entries across roadmap stages`);
  const values = STAGES.map(([key, label, className]) => [key, label, className, safeNumber(counts[key])]);
  const otherCount = safeNumber(counts.merged_other);
  for (const [key, label, className, count] of values) {
    if (count <= 0) continue;
    const segment = node("span", null, className);
    segment.style.width = `${Math.max(0, total ? count / total * 100 : 0)}%`;
    segment.title = `${label}: ${count}`;
    segment.setAttribute("aria-hidden", "true");
    bar.append(segment);
  }
  if (total > 0 && !bar.childElementCount && otherCount === 0) {
    const segment = node("span", null, "stage-none");
    segment.style.width = "100%";
    bar.append(segment);
  }
  return bar;
}

function labelledRow(label, value, style = "") {
  if (value === undefined || value === null || value === "") return null;
  const row = node("div", null, `map-label-row ${style}`.trim());
  append(row, "span", label, "label");
  const content = append(row, "span", typeof value === "string" || typeof value === "number" ? value : "");
  if (value instanceof Node) content.replaceWith(value);
  return row;
}

function messageList(thread) {
  return valuesOf(thread?.messages || thread?.replies || thread?.thread);
}

function threadRecords() {
  if (Array.isArray(state?.threads)) return state.threads;
  return valuesOf(state?.threads?.threads);
}

function threadItemNumber(thread) {
  return Number(thread?.anchor?.issue ?? thread?.anchor?.item ?? thread?.item ?? thread?.issue ?? thread?.number ?? thread?.milestone);
}

function threadIsOpen(thread) {
  return thread?.closed !== true && thread?.status !== "closed" && thread?.state !== "closed";
}

function threadAnsweredByMaintainer(thread) {
  const operator = state?.config?.operator?.name;
  if (thread?.maintainerAnsweredLast === true || thread?.lastFromMaintainer === true) return true;
  if (thread?.lastAuthor && operator && thread.lastAuthor === operator) return true;
  const messages = messageList(thread);
  const last = messages.at(-1);
  return Boolean(last && (last.fromMaintainer || last.role === "maintainer" || last.author === "maintainer" || (operator && (last.author === operator || last.name === operator))));
}

function matchingThreads(number) {
  return threadRecords().filter((thread) => threadItemNumber(thread) === Number(number));
}

function milestoneDependentItemCount(number) {
  const milestones = valuesOf(state?.snapshot?.milestones);
  const seen = new Set([Number(number)]);
  const stack = [Number(number)];
  while (stack.length) {
    const current = stack.pop();
    for (const milestone of milestones) {
      if (issueRefs(milestone.waitsOn).includes(current) && !seen.has(Number(milestone.number))) {
        seen.add(Number(milestone.number));
        stack.push(Number(milestone.number));
      }
    }
  }
  const downstreamItems = valuesOf(state?.snapshot?.items).filter((item) => seen.has(Number(item.milestone)) && Number(item.milestone) !== Number(number));
  const directlyBlockedItems = valuesOf(state?.snapshot?.items).filter((item) => issueRefs(item.blockers).includes(Number(number)));
  return new Set([...downstreamItems, ...directlyBlockedItems].map((item) => Number(item.number))).size;
}

function attentionCard(title, kind) {
  const card = node("article", null, "attention-card");
  append(card, "span", kind, `kind-chip ${kind === "New" ? "new" : kind === "Conversation" ? "thread" : ""}`.trim());
  const heading = append(card, "h3");
  if (title instanceof Node) heading.append(title);
  else heading.textContent = String(title ?? "");
  return card;
}

function attentionLabeledRow(parent, label, value) {
  if (value === undefined || value === null || value === "") return null;
  const row = append(parent, "div", null, "attention-labeled-row");
  append(row, "span", label, "label");
  const content = append(row, "span");
  if (value instanceof Node) content.append(value);
  else content.textContent = String(value);
  return row;
}

function renderAttention() {
  const host = $("#attention-cards");
  host.replaceChildren();
  const snapshot = state.snapshot;
  const asks = valuesOf(snapshot.asks).filter((ask) => ask.awaiting === true).sort((a, b) => Date.parse(a.openedAt || 0) - Date.parse(b.openedAt || 0));
  const threads = threadRecords().filter((thread) => threadIsOpen(thread) && threadAnsweredByMaintainer(thread) &&
    !(isPlanPreview() && printMode && thread.origin?.kind === "plan-preview"));
  const blockerFixes = valuesOf(snapshot.items).filter((item) => ["blocker_fix", "blocker-fix"].includes(item.approval) && !acknowledged(item.number));
  const additions = valuesOf(snapshot.changes?.added).map((value) => typeof value === "object" ? value.number ?? value.issue : value).filter((number) => Number.isFinite(Number(number))).map(Number).filter((number) => !blockerFixes.some((item) => Number(item.number) === number));

  for (const ask of asks) {
    const title = ask.title || "A decision is waiting";
    const card = anchorElement(attentionCard(title, `Decision - ${waitingAge(ask.openedAt)}`), "ask", Number(ask.issue) || null, null, title);
    append(card, "p", `Decision opened ${formatTime(ask.openedAt)}.`, "meta");
    if (ask.question) append(card, "p", ask.question);
    if (ask.issue) {
      const matching = itemByNumber(ask.issue);
      const milestone = matching ? milestoneByNumber(matching.milestone) : milestoneByNumber(ask.issue);
      const record = matching || milestone || null;
      const issueLine = append(card, "p", null, "meta");
      issueLine.append(document.createTextNode("Issue: "));
      issueLine.append(record ? githubRecordLink(record) : node("span", `#${ask.issue} Issue #${ask.issue}`, "issue-reference"));
      if (milestone) {
        const holds = document.createDocumentFragment();
        holds.append(githubRecordLink(milestone, { kind: "milestone" }));
        holds.append(document.createTextNode(` and ${milestoneDependentItemCount(milestone.number)} items waiting on it.`));
        attentionLabeledRow(card, "Holds up", holds);
      }
    }
    if (valuesOf(ask.options).length) {
      attentionLabeledRow(card, "You choose", valuesOf(ask.options).join(" · "));
    }
    const footer = append(card, "div", null, "foot");
    if (ask.url) footer.append(safeLink(ask.url, "Answer in Discord ↗", "button discord-link"));
    const askButton = makeButton("Ask about this", "button");
    askButton.addEventListener("click", () => showNewConversation(card, anchorData(card)));
    footer.append(askButton);
    host.append(card);
  }

  for (const number of valuesOf(snapshot.dispatch?.decisions)) {
    const item = itemByNumber(number);
    if (!item) continue;
    const card = attentionCard(githubRecordLink(item), "Decision");
    append(card, "p", "The board marks this item for an operator decision.", "meta");
    anchorElement(card, "item", Number(item.number), null, item.title);
    host.append(card);
  }

  for (const thread of threads) {
    const number = threadItemNumber(thread);
    const record = Number.isFinite(number) ? issueRecordByNumber(number) : null;
    const title = record ? githubRecordLink(record) : thread.anchor?.label || (Number.isFinite(number) ? itemName(number) : "A conversation");
    const card = attentionCard(title, "Conversation");
    if (thread.anchor) card.dataset.anchor = JSON.stringify(thread.anchor);
    const last = messageList(thread).at(-1);
    append(card, "p", last?.text || last?.body || "The maintainer has replied.", "meta");
    const reply = append(card, "textarea", null, "reply");
    reply.placeholder = "Reply to the conversation";
    reply.dataset.uiStateKey = `attention-reply:${thread.id}`;
    const footer = append(card, "div", null, "foot");
    const replyButton = makeButton("Reply", "button primary");
    replyButton.addEventListener("click", () => sendThreadReply(thread.id, reply, replyButton));
    footer.append(replyButton);
    host.append(card);
  }

  for (const item of blockerFixes) {
    const card = attentionCard(githubRecordLink(item), "Blocker fix");
    append(card, "p", "Added to unblock other work.", "meta");
    anchorElement(card, "item", Number(item.number), null, item.title);
    if (!isPlanPreview()) {
      const acknowledge = makeButton("Acknowledge", "button");
      acknowledge.addEventListener("click", () => acknowledgeAddition(`item:${item.number}`, acknowledge));
      card.append(acknowledge);
    }
    host.append(card);
  }

  const remainingAdditions = additions.filter((number) => !acknowledged(number));
  if (remainingAdditions.length) {
    const card = attentionCard(`${remainingAdditions.length} new item${remainingAdditions.length === 1 ? "" : "s"} need a look`, "New");
    const list = append(card, "p", null, "meta new-item-list");
    appendReferences(list, remainingAdditions, { separator: " · " });
    if (!isPlanPreview()) {
      const acknowledge = makeButton("Acknowledge all", "button");
      acknowledge.addEventListener("click", () => acknowledgeAll(acknowledge));
      card.append(acknowledge);
    }
    host.append(card);
  }
  if (!host.childElementCount) append(host, "p", "Nothing needs your attention right now.", "meta");
  $("#attention-count").textContent = String(host.querySelectorAll(".attention-card").length);
}

function watchNumber(signal) {
  if (typeof signal === "number" || typeof signal === "string") return Number(signal);
  if (!signal || typeof signal !== "object") return NaN;
  const number = Number(signal.number ?? signal.issue ?? signal.item);
  return Number.isFinite(number) ? number : NaN;
}

function watchBlockedText(note) {
  const blocked = note?.blocked;
  if (blocked && typeof blocked === "object") return blocked.text || blocked.reason || "";
  return blocked || "";
}

function renderWatchCard(kind, signal) {
  const record = typeof signal === "object" && signal !== null ? signal : {};
  const number = watchNumber(signal);
  const item = Number.isFinite(number) ? itemByNumber(number) : null;
  const lane = record.name || item?.lane || "";
  const title = item?.title || record.title || (Number.isFinite(number) ? itemName(number) : "Roadmap signal");
  const note = Number.isFinite(number) ? noteFor(number) : {};
  const card = append($("#watch-list"), "article", null, "watch-card");
  anchorElement(card, "watch", Number.isFinite(number) ? number : null, null, title);
  append(card, "span", kind, "watch-kind");
  const heading = append(card, "h3");
  if (item) heading.append(githubRecordLink(item));
  else heading.textContent = title;
  const waitingOn = item?.waitingOn || "";
  if (waitingOn) detailLine(card, "Waiting on", richIssueText(waitingOn));
  const blocked = watchBlockedText(note);
  if (blocked && !waitingOn) anchorElement(detailLine(card, "Blocked by", richIssueText(blocked)), "blocker", Number.isFinite(number) ? number : null, null, `Blocked by: ${blocked}`);
  const nextText = record.nextStep || note.next || "No next step recorded.";
  anchorElement(detailLine(card, "Next step", richIssueText(nextText)), "next", Number.isFinite(number) ? number : null, null, `Next step: ${nextText}`);
  const refs = append(card, "div", null, "watch-refs");
  if (Number.isFinite(Number(record.pr))) {
    const pr = valuesOf(state.snapshot.prs).find((candidate) => Number(candidate.number) === Number(record.pr));
    if (pr) refs.append(githubRecordLink(pr, { kind: "pull", anchor: { kind: "watch", issue: number, label: title } }));
  }
  if (lane && lane !== title) append(refs, "span", lane, "watch-lane");
}

function renderWatch() {
  const host = $("#watch-list");
  host.replaceChildren();
  const watch = state.snapshot.watch || {};
  const lanesConfigured = state.config?.lanes?.source !== "none";
  let count = 0;
  for (const [key, label] of WATCH) {
    if (key === "idleLane" && !lanesConfigured) continue;
    const signals = valuesOf(watch[key]);
    for (const signal of signals) {
      renderWatchCard(label, signal);
      count += 1;
    }
  }
  if (!count) append(host, "p", "No current watch items.", "meta");
}

function renderLanes() {
  const block = $("#lanes-block");
  const host = $("#lane-list");
  host.replaceChildren();
  if (state.config?.lanes?.source === "none") {
    block.hidden = true;
    return;
  }
  block.hidden = false;
  const lanes = valuesOf(state.snapshot.lanes);
  const unassignedReady = valuesOf(state.snapshot.dispatch?.unassignedReady);
  if (state.snapshot.board?.dispatchConfigured && unassignedReady.length) {
    const list = append(host, "section", null, "lane-unassigned-ready lane-work-list");
    append(list, "h3", "Ready for any lane");
    for (const number of unassignedReady) {
      const item = itemByNumber(number);
      const entry = append(list, "div", null, "lane-work-item");
      entry.append(item ? githubRecordLink(item) : node("span", `#${number} ${itemName(number)}`, "issue-reference"));
    }
  }
  if (!lanes.length) {
    append(host, "p", "No lanes are active.", "meta");
    return;
  }
  for (const lane of lanes) {
    const row = append(host, "div", null, "lane-row");
    const itemNumber = typeof lane.item === "object" && lane.item !== null ? lane.item.number : lane.item;
    anchorElement(row, "lane", Number(itemNumber) || null, null, lane.name || "Lane");
    append(row, "span", lane.name || "Lane", "lane-name");
    row.append(pill(lane.pill || (lane.item ? "Active" : "Idle")));
    if (state.snapshot.board?.dispatchConfigured) {
      const lists = append(row, "div", null, "lane-work-lists");
      for (const [key, title] of [["current", "Work this lane holds"], ["ready", "Ready to take"]]) {
        const list = append(lists, "section", null, `lane-work-list lane-${key}`);
        append(list, "h3", title);
        const numbers = valuesOf(lane[key]);
        if (!numbers.length) append(list, "p", key === "current" ? "No current work." : "No ready work.", "meta");
        for (const number of numbers) {
          const item = itemByNumber(number);
          const entry = append(list, "div", null, "lane-work-item");
          entry.append(item ? githubRecordLink(item) : node("span", `#${number} ${itemName(number)}`, "issue-reference"));
        }
      }
    } else {
      const current = append(row, "span", null, "lane-current-item");
      if (itemNumber) {
        const item = itemByNumber(itemNumber);
        current.append(item ? githubRecordLink(item) : node("span", `#${itemNumber} ${itemName(itemNumber)}`, "issue-reference"));
      } else current.textContent = "No open item";
    }
  }
}

function milestoneRows(milestone) {
  const rows = [];
  const note = noteFor(milestone.number);
  let blocked = note.blocked;
  if (blocked && typeof blocked === "object") blocked = blocked.text || blocked.reason || "";
  if (/^no blocker recorded\.?$/i.test(String(blocked || "").trim())) blocked = "";
  if (!blocked) {
    const blockedItems = valuesOf(state.snapshot.items).filter((item) => Number(item.milestone) === Number(milestone.number) && issueRefs(item.blockers).length);
    if (blockedItems.length) {
      blocked = document.createDocumentFragment();
      blockedItems.forEach((item, index) => {
        if (index) blocked.append(document.createTextNode("; "));
        blocked.append(githubRecordLink(item));
        blocked.append(document.createTextNode(" waits on "));
        blocked.append(referenceFragment(issueRefs(item.blockers), { separator: ", " }));
      });
    }
  }
  if (milestone.kind !== "gate" && milestone.charter?.unlockedBy) rows.push(["Unlocked by", richIssueText(milestone.charter.unlockedBy), ""]);
  if (blocked) rows.push(["Blocked by", typeof blocked === "string" ? richIssueText(blocked) : blocked, "blocked"]);
  if (milestone.kind === "gate") {
    const upstream = issueRefs(milestone.waitsOn);
    if (upstream.length) rows.push(["Waits on", referenceFragment(upstream, { kind: "milestone" }), "waiting"]);
  }
  const ageText = age(note.updatedAt);
  rows.push(["Next step", richIssueText(`${note.next || "No next step recorded."}${ageText ? ` (${ageText})` : ""}`), "next"]);
  return rows;
}

function relatedAttentionCount(milestone) {
  const itemNumbers = new Set(itemsForMilestone(milestone).map((item) => Number(item.number)));
  const asks = valuesOf(state.snapshot.asks).filter((ask) => ask.awaiting && (Number(ask.issue) === Number(milestone.number) || itemNumbers.has(Number(ask.issue))));
  const additions = valuesOf(state.snapshot.changes?.added).filter((value) => {
    const number = Number(typeof value === "object" ? value.number ?? value.issue : value);
    return itemNumbers.has(number) && !acknowledged(number);
  });
  const blockerFixes = valuesOf(state.snapshot.items).filter((item) => itemNumbers.has(Number(item.number)) && ["blocker_fix", "blocker-fix"].includes(item.approval) && !acknowledged(item.number));
  return { decisions: asks.length, additions: additions.length + blockerFixes.length, conversations: itemNumbers.size ? threadRecords().filter((thread) => itemNumbers.has(threadItemNumber(thread))).length : 0 };
}

function addMapLabelRows(parent, milestone) {
  for (const [label, value, style] of milestoneRows(milestone)) {
    const row = labelledRow(label, value, style);
    if (row) {
      const kind = label === "Blocked by" ? "blocker" : label === "Next step" ? "next" : "milestone";
      anchorElement(row, kind, Number(milestone.number), null, label);
      parent.append(row);
    }
  }
}

function makeGateCard(milestone, position) {
  const card = node("article", null, "map-card gate-card");
  card.tabIndex = 0;
  card.setAttribute("role", "group");
  card.setAttribute("aria-label", `Gate ${issueLabel(milestone)}. Press Enter or Space to open details.`);
  anchorElement(card, "milestone", Number(milestone.number), null, milestone.title);
  card.dataset.milestone = String(milestone.number);
  card.dataset.column = String(safeNumber(milestone.column));
  card.dataset.lane = milestone.lane || "Unassigned";
  card.style.left = `${position.left}px`;
  card.style.top = `${position.top}px`;
  card.style.width = `${position.width}px`;
  card.addEventListener("click", (event) => {
    if (event.target instanceof Element && event.target.closest("a, button")) return;
    showDrill(Number(milestone.number));
  });
  card.addEventListener("keydown", (event) => {
    if (event.target !== card || !["Enter", " "].includes(event.key)) return;
    event.preventDefault();
    showDrill(Number(milestone.number));
  });
  const head = append(card, "div", null, "map-card-head");
  append(head, "span", milestone.kind || "Gate", "kind");
  head.append(pill(milestone.pill));
  const title = append(card, "h3");
  title.append(githubRecordLink(milestone, { kind: "milestone" }));
  card.append(stageBar(milestone));
  append(card, "div", `${safeNumber(milestone.counts?.on_main)} of ${safeNumber(milestone.total)} entries on main`, "map-count");
  addMapIssueList(card, milestone);
  addMapLabelRows(card, milestone);
  addMapBadges(card, milestone);
  return card;
}

function addMapBadges(parent, milestone) {
  const badges = append(parent, "div", null, "map-badges");
  const related = relatedAttentionCount(milestone);
  if (related.decisions) append(badges, "span", `${related.decisions} decision${related.decisions === 1 ? "" : "s"} for you`, "badge");
  if (related.additions) append(badges, "span", `${related.additions} new`, "badge new");
  if (safeNumber(milestone.growth) > 0) append(badges, "span", `+${milestone.growth} since approval`, "badge growth");
  if (related.conversations) append(badges, "span", `${related.conversations} conversation${related.conversations === 1 ? "" : "s"}`, "conversation-badge");
}

function makeMilestoneBar(milestone, position) {
  const button = node("article", null, `map-card milestone-bar ${milestone.kind === "stretch" ? "stretch" : ""}`.trim());
  button.tabIndex = 0;
  button.setAttribute("role", "group");
  button.setAttribute("aria-label", `${milestone.kind === "workstream" ? "Workstream" : "Stretch"} ${issueLabel(milestone)}. Press Enter or Space to open details.`);
  anchorElement(button, "milestone", Number(milestone.number), null, milestone.title);
  button.dataset.milestone = String(milestone.number);
  button.dataset.span = valuesOf(milestone.span).map((value) => safeNumber(value)).join(",");
  button.dataset.lane = milestone.lane || "Unassigned";
  button.style.left = `${position.left}px`;
  button.style.top = `${position.top}px`;
  button.style.width = `${position.width}px`;
  button.addEventListener("click", (event) => {
    if (event.target instanceof Element && event.target.closest("a, button")) return;
    showDrill(Number(milestone.number));
  });
  button.addEventListener("keydown", (event) => {
    if (event.target !== button || !["Enter", " "].includes(event.key)) return;
    event.preventDefault();
    showDrill(Number(milestone.number));
  });
  const top = append(button, "div", null, "map-card-head");
  append(top, "span", milestone.kind === "workstream" ? "Workstream" : "Stretch", "kind");
  top.append(pill(milestone.pill));
  const title = append(button, "h3");
  title.append(githubRecordLink(milestone, { kind: "milestone" }));
  button.append(stageBar(milestone));
  append(button, "div", `${safeNumber(milestone.counts?.on_main)} of ${safeNumber(milestone.total)} entries on main`, "map-count");
  addMapIssueList(button, milestone);
  addMapLabelRows(button, milestone);
  addMapBadges(button, milestone);
  return button;
}

function addMapIssueList(card, milestone) {
  const items = itemsForMilestone(milestone);
  const list = append(card, "div", null, "map-issue-list");
  const expanded = printMode || expandedMapCards.has(Number(milestone.number));
  const visibleCount = expanded ? items.length : Math.min(items.length, 8);
  const rows = items.map((item, index) => {
    const row = append(list, "div", null, "map-issue-row");
    row.dataset.item = String(item.number);
    const statusLabel = itemStatusLabel(item);
    const mark = append(row, "span", null, `map-issue-status ${itemStatusStage(item)}`);
    mark.setAttribute("role", "img");
    mark.setAttribute("aria-label", `Status: ${statusLabel}`);
    mark.title = statusLabel;
    const main = append(row, "div", null, "map-issue-main");
    main.append(githubRecordLink(item));
    const dispatch = state.snapshot.board?.dispatchConfigured ? itemDispatchLabel(item) : "";
    if (dispatch) append(main, "span", dispatch, "dispatch-chip");
    const checklistHint = checklistHintText(item);
    if (checklistHint) append(main, "span", checklistHint, "checklist-hint");
    append(row, "span", statusLabel, "issue-status-label");
    if (index >= visibleCount) row.hidden = true;
    return row;
  });
  if (!printMode && items.length > 8 && !expanded) {
    const showAll = makeButton(`Show all ${items.length} issues`, "map-issue-toggle");
    showAll.addEventListener("click", () => {
      expandedMapCards.add(Number(milestone.number));
      const scroll = $("#map-scroll");
      const top = scroll.scrollTop;
      const left = scroll.scrollLeft;
      renderMapContents();
      scroll.scrollTop = top;
      scroll.scrollLeft = left;
      syncAnchorTabStops();
      decorateConversationBadges();
    });
    list.append(showAll);
  }
}

function renderLegend() {
  const legend = $(".legend");
  legend.replaceChildren();
  for (const [, label, className] of STAGES) {
    const entry = append(legend, "span", null, "legend-item");
    append(entry, "i", null, `legend-color ${className}`);
    append(entry, "span", label);
  }
}

function renderMapContents() {
  const milestones = valuesOf(state.snapshot.milestones);
  $("#map-title").textContent = state.config?.mapTitle || "Roadmap path";
  $("#map-tab-count").textContent = String(milestones.length);
  renderLegend();
  const empty = $("#map-empty");
  const scroll = $("#map-scroll");
  const canvas = $("#map-canvas");
  canvas.replaceChildren();
  if (!milestones.length) {
    empty.hidden = false;
    empty.textContent = "This map is empty. Add a milestone issue with the ready-room:milestone label to start the roadmap.";
    scroll.hidden = true;
    return;
  }
  empty.hidden = true;
  scroll.hidden = false;
  const lanes = [...new Set(milestones.map((milestone) => milestone.lane || "Unassigned"))];
  const maxColumn = Math.max(0, ...milestones.flatMap((milestone) => [safeNumber(milestone.column), ...valuesOf(milestone.span).map((value) => safeNumber(value))]));
  const leftStart = 150;
  const columnStep = 340;
  const cardWidth = 280;
  const milestonePositions = new Map();
  const width = leftStart + (maxColumn + 1) * columnStep + 24;
  canvas.style.width = `${Math.max(width, 840)}px`;

  const svg = document.createElementNS(NS, "svg");
  svg.classList.add("wires");
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", "1");
  svg.setAttribute("viewBox", `0 0 ${width} 1`);
  svg.setAttribute("aria-label", "Milestone dependency arrows");
  const defs = document.createElementNS(NS, "defs");
  for (const [id, fill] of [["arrow-default", "#78838b"], ["arrow-hold", "#d99a2b"]]) {
    const marker = document.createElementNS(NS, "marker");
    marker.setAttribute("id", id);
    marker.setAttribute("viewBox", "0 0 10 10");
    marker.setAttribute("refX", "8");
    marker.setAttribute("refY", "5");
    marker.setAttribute("markerWidth", "6");
    marker.setAttribute("markerHeight", "6");
    marker.setAttribute("orient", "auto-start-reverse");
    const arrow = document.createElementNS(NS, "path");
    arrow.setAttribute("d", "M 0 0 L 10 5 L 0 10 z");
    arrow.setAttribute("fill", fill);
    marker.append(arrow);
    defs.append(marker);
  }
  svg.append(defs);
  canvas.append(svg);

  const entriesByLane = new Map(lanes.map((lane) => [lane, []]));
  for (const milestone of milestones) {
    const lane = milestone.lane || "Unassigned";
    const span = valuesOf(milestone.span).length === 2 ? valuesOf(milestone.span).map((value) => safeNumber(value)) : [safeNumber(milestone.column), safeNumber(milestone.column)];
    const start = Math.max(0, Math.min(span[0], span[1]));
    const end = Math.max(start, Math.max(span[0], span[1]));
    const left = leftStart + start * columnStep;
    const element = milestone.kind === "gate"
      ? makeGateCard(milestone, { left, top: 0, width: cardWidth })
      : makeMilestoneBar(milestone, { left, top: 0, width: Math.max(cardWidth, (end - start) * columnStep + cardWidth) });
    canvas.append(element);
    entriesByLane.get(lane).push({ milestone, element, start, end, left, width: Number.parseFloat(element.style.width), column: start });
  }

  let laneTop = 0;
  lanes.forEach((lane, index) => {
    const entries = entriesByLane.get(lane) || [];
    const rows = [];
    for (const entry of entries.sort((a, b) => a.start - b.start || a.end - b.end || safeNumber(a.milestone.number) - safeNumber(b.milestone.number))) {
      let row = rows.find((candidate) => candidate.every((placed) => entry.end < placed.start || entry.start > placed.end));
      if (!row) {
        row = [];
        rows.push(row);
      }
      row.push(entry);
      entry.height = entry.element.offsetHeight;
    }
    const rowHeights = rows.map((row) => Math.max(0, ...row.map((entry) => entry.height)));
    let rowTop = laneTop + 20;
    rows.forEach((row, rowIndex) => {
      for (const entry of row) {
        entry.top = rowTop;
        entry.element.style.top = `${rowTop}px`;
        milestonePositions.set(Number(entry.milestone.number), { left: entry.left, top: rowTop, width: entry.width, height: entry.height, column: entry.column, lane, row: rowIndex });
      }
      rowTop += rowHeights[rowIndex] + 12;
    });
    const contentHeight = rowHeights.reduce((sum, value) => sum + value, 0) + Math.max(0, rows.length - 1) * 12;
    const laneHeight = contentHeight + 40;
    const band = append(canvas, "div", null, `lane-band ${index % 2 ? "alt" : ""}`.trim());
    band.dataset.lane = lane;
    band.style.top = `${laneTop}px`;
    band.style.height = `${laneHeight}px`;
    const label = append(canvas, "div", null, "lane-label");
    anchorElement(label, "lane", null, null, lane);
    label.style.top = `${laneTop}px`;
    label.style.height = `${laneHeight}px`;
    append(label, "b", lane);
    laneTop += laneHeight;
  });

  const height = Math.max(laneTop, 140);
  canvas.style.height = `${height}px`;
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(height));
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  for (const target of milestones) {
    for (const sourceNumber of issueRefs(target.waitsOn)) {
      const source = milestoneByNumber(sourceNumber);
      const sourcePosition = milestonePositions.get(sourceNumber);
      const targetPosition = milestonePositions.get(Number(target.number));
      if (!source || !sourcePosition || !targetPosition) continue;
      const group = document.createElementNS(NS, "g");
      const holding = source.holdsChain === true;
      group.setAttribute("class", holding ? "holding-chain" : "dependency-arrow");
      group.dataset.from = String(sourceNumber);
      group.dataset.to = String(target.number);
      if (holding) group.setAttribute("aria-label", "holding the chain");
      const forward = sourcePosition.column <= targetPosition.column;
      const startX = forward ? sourcePosition.left + sourcePosition.width : sourcePosition.left;
      const endX = forward ? targetPosition.left : targetPosition.left + targetPosition.width;
      const path = document.createElementNS(NS, "path");
      path.setAttribute("class", holding ? "wire holding" : "wire");
      const sameRow = sourcePosition.lane === targetPosition.lane && sourcePosition.row === targetPosition.row;
      const sharedY = sourcePosition.top + Math.min(sourcePosition.height, targetPosition.height) / 2;
      const startY = sameRow ? sharedY : sourcePosition.top + sourcePosition.height / 2;
      const endY = sameRow ? sharedY : targetPosition.top + targetPosition.height / 2;
      if (sameRow) path.setAttribute("d", `M ${startX} ${startY} L ${endX} ${endY}`);
      else {
        const controlStartX = startX + (forward ? 40 : -40);
        const controlEndX = endX - (forward ? 40 : -40);
        path.setAttribute("d", `M ${startX} ${startY} C ${controlStartX} ${startY}, ${controlEndX} ${endY}, ${endX} ${endY}`);
      }
      path.setAttribute("marker-end", `url(#${holding ? "arrow-hold" : "arrow-default"})`);
      group.append(path);
      if (holding) {
        const label = document.createElementNS(NS, "text");
        label.setAttribute("class", "wire-label");
        label.setAttribute("text-anchor", "middle");
        label.setAttribute("x", String((startX + endX) / 2));
        label.setAttribute("y", String(Math.max(12, sourcePosition.top - 7)));
        label.textContent = "holding the chain";
        group.append(label);
      }
      svg.append(group);
    }
  }
}

function printAxisRanges(length, limit, intervals, axis) {
  if (length <= limit) return [[0, length]];
  const ranges = [];
  let start = 0;
  while (start < length) {
    let end = Math.min(length, start + limit);
    if (end < length) {
      while (true) {
        const crossing = intervals.filter((interval) => interval.start < end && interval.end > end);
        if (!crossing.length) break;
        end = Math.min(...crossing.map((interval) => interval.start));
      }
    }
    if (end <= start) throw new Error(`A Map card is larger than the printable page area on the ${axis} axis.`);
    ranges.push([start, end]);
    start = end;
  }
  return ranges;
}

function makeMapPrintContinuations(mapView) {
  const sourceCanvas = $("#map-canvas", mapView);
  const fullWidth = Math.max(Number.parseFloat(sourceCanvas.style.width) || 0, sourceCanvas.scrollWidth);
  const fullHeight = Math.max(Number.parseFloat(sourceCanvas.style.height) || 0, sourceCanvas.scrollHeight);
  const cards = [...sourceCanvas.querySelectorAll(".map-card")].map((card) => ({
    left: Number.parseFloat(card.style.left) || 0,
    top: Number.parseFloat(card.style.top) || 0,
    width: Number.parseFloat(card.style.width) || card.offsetWidth,
    height: card.offsetHeight,
  }));
  const canvasWidthLimit = PRINT_MAX_CONTENT_PX - PRINT_WRAP_PADDING_PX * 2 - 40;
  const canvasHeightLimit = PRINT_MAX_CONTENT_PX - 128;
  const horizontal = printAxisRanges(fullWidth, canvasWidthLimit, cards.map((card) => ({ start: card.left, end: card.left + card.width })), "horizontal");
  const vertical = printAxisRanges(fullHeight, canvasHeightLimit, cards.map((card) => ({ start: card.top, end: card.top + card.height })), "vertical");
  if (horizontal.length === 1 && vertical.length === 1) return [mapView];

  mapView.classList.add("has-map-continuations");
  const pages = [];
  const parent = mapView.parentElement;
  let insertionPoint = mapView;
  vertical.forEach(([top, bottom], verticalIndex) => {
    horizontal.forEach(([left, right], horizontalIndex) => {
      const view = verticalIndex === 0 && horizontalIndex === 0 ? mapView : mapView.cloneNode(true);
      if (view !== mapView) {
        view.removeAttribute("id");
        view.removeAttribute("role");
        view.classList.add("map-print-continuation");
        $(".print-page-title", view).textContent = "Map continued";
      }
      const canvas = sourceCanvas.cloneNode(true);
      const width = right - left;
      const height = bottom - top;
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      canvas.style.minHeight = "0";
      canvas.replaceChildren();
      for (const sourceChild of sourceCanvas.children) {
        const child = sourceChild.cloneNode(true);
        if (child.classList.contains("map-card")) {
          const card = {
            left: Number.parseFloat(sourceChild.style.left) || 0,
            top: Number.parseFloat(sourceChild.style.top) || 0,
            width: Number.parseFloat(sourceChild.style.width) || sourceChild.offsetWidth,
            height: sourceChild.offsetHeight,
          };
          if (card.left < left || card.left + card.width > right || card.top < top || card.top + card.height > bottom) continue;
          child.style.left = `${card.left - left}px`;
          child.style.top = `${card.top - top}px`;
        } else if (child.classList.contains("lane-band") || child.classList.contains("lane-label")) {
          const laneTop = Number.parseFloat(sourceChild.style.top) || 0;
          const laneHeight = Number.parseFloat(sourceChild.style.height) || sourceChild.offsetHeight;
          const visibleTop = Math.max(top, laneTop);
          const visibleBottom = Math.min(bottom, laneTop + laneHeight);
          if (visibleBottom <= visibleTop) continue;
          child.style.top = `${visibleTop - top}px`;
          child.style.height = `${visibleBottom - visibleTop}px`;
          child.style.left = "0px";
          if (child.classList.contains("lane-band")) {
            child.style.right = "auto";
            child.style.width = `${width}px`;
          }
        } else if (child.classList.contains("wires")) {
          child.setAttribute("width", String(width));
          child.setAttribute("height", String(height));
          child.setAttribute("viewBox", `${left} ${top} ${width} ${height}`);
        }
        canvas.append(child);
      }
      const scroll = $("#map-scroll", view);
      scroll.replaceChildren(canvas);
      scroll.style.width = `${width}px`;
      scroll.style.maxWidth = "none";
      scroll.style.overflow = "visible";
      view.style.width = `${width + 38}px`;
      view.dataset.printMapTile = `${horizontalIndex + 1}-${verticalIndex + 1}`;
      if (view !== mapView) {
        parent.insertBefore(view, insertionPoint.nextSibling);
        insertionPoint = view;
      }
      pages.push(view);
    });
  });
  return pages;
}

function setupPrintPages() {
  const wrap = $(".wrap");
  const top = $(".top");
  wrap.style.width = `${PRINT_LAYOUT_WIDTH_PX}px`;
  wrap.style.maxWidth = "none";
  wrap.style.padding = `0 ${PRINT_WRAP_PADDING_PX}px`;
  top.style.width = `${PRINT_LAYOUT_WIDTH_PX}px`;
  top.style.maxWidth = "none";

  const mapPages = makeMapPrintContinuations($("#map-view"));
  const views = [
    ["briefing", $("#briefing")],
    ...mapPages.map((view, index) => [index ? `map-${index + 1}` : "map", view]),
    ["queue", $("#queue-view")],
    ["proposed", $("#proposed-view")],
  ];
  const cssSheet = [...document.styleSheets].find((sheet) => sheet.href && new URL(sheet.href, location.href).pathname.endsWith("/app.css"));
  if (!cssSheet) throw new Error("The print stylesheet was not available.");

  for (const [name, view] of views) {
    const measuredWidth = Math.max(view.getBoundingClientRect().width, view.scrollWidth);
    if (name === "map") view.style.width = `${measuredWidth}px`;
    const viewWidth = Math.max(view.getBoundingClientRect().width, view.scrollWidth);
    const contentWidth = Math.max(PRINT_LAYOUT_WIDTH_PX, viewWidth + PRINT_WRAP_PADDING_PX * 2);
    const viewHeight = Math.max(view.getBoundingClientRect().height, view.scrollHeight);
    const contentHeight = Math.min(PRINT_MAX_CONTENT_PX, viewHeight + (name === "briefing" ? top.getBoundingClientRect().height : 0));
    const pageWidth = contentWidth + PRINT_MARGIN_PX * 2;
    const pageHeight = contentHeight + PRINT_MARGIN_PX * 2;
    const pageName = `ready-room-${name}`;
    view.style.setProperty("page", pageName);
    view.dataset.printPageName = pageName;
    view.dataset.printPageWidthPx = String(pageWidth);
    view.dataset.printPageHeightPx = String(pageHeight);
    view.dataset.printContentWidthPx = String(contentWidth);
    view.dataset.printContentHeightPx = String(contentHeight);
    cssSheet.insertRule(`@page ${pageName} { size: ${pageWidth}px ${pageHeight}px; margin: ${PRINT_MARGIN_MM}mm; }`, cssSheet.cssRules.length);
  }
  top.style.setProperty("page", "ready-room-briefing");
  document.documentElement.style.setProperty("page", "ready-room-briefing");
  document.documentElement.dataset.printMaxPageInches = String(PRINT_MAX_PAGE_INCHES);
}

function renderMap() {
  const mapView = $("#map-view");
  const wasHidden = mapView.hidden;
  mapView.hidden = false;
  try {
    renderMapContents();
  } finally {
    mapView.hidden = wasHidden;
  }
}

function strategyContent() {
  const strategy = state.snapshot.strategy;
  const host = $("#strategy");
  host.replaceChildren();
  anchorElement(host, "strategy", null, null, "Prioritization strategy");
  append(host, "h2", "Prioritization strategy");
  if (!strategy || !valuesOf(strategy.ranking).length) {
    append(host, "p", "No prioritization strategy has been set.");
    return;
  }
  const columns = append(host, "div", null, "strategy-content");
  const ranking = append(columns, "ol");
  for (const goal of valuesOf(strategy.ranking)) append(ranking, "li").append(richIssueText(goal));
  append(columns, "p").append(richIssueText(strategy.direction || "No direction paragraph is recorded."));
  append(host, "p", `Last changed ${formatTime(strategy.updatedAt)}${strategy.approvedBy ? ` · approved by ${strategy.approvedBy}` : ""}.`, "strategy-meta");
}

function queueRecord(value) {
  const record = typeof value === "object" && value !== null ? value : { number: value };
  const number = Number(record.number ?? record.issue);
  const saved = state.queue?.placements?.[String(number)] || state.queue?.placements?.[number] || {};
  return { ...saved, ...record, number, reason: record.reason || saved.reason || "No placement reason recorded.", moved: record.moved === true || saved.moved === true };
}

function queueItemCell(row) {
  const td = node("td");
  const item = itemByNumber(row.number);
  const title = append(td, "span", null, "issue-title");
  title.append(item ? githubRecordLink(item) : node("span", issueLabel(null, row.number), "issue-reference"));
  append(td, "div", item?.lane ? `Lane: ${item.lane}` : "Lane not set", "sub");
  const checklistHint = checklistHintText(item);
  if (checklistHint) append(td, "div", checklistHint, "sub checklist-hint");
  return td;
}

function milestoneChip(item) {
  const milestone = item ? milestoneByNumber(item.milestone) : null;
  const kind = milestone?.kind || "gate";
  const style = kind === "workstream" ? "workstream" : kind === "stretch" ? "stretch" : "";
  const chip = node("span", null, `milestone-chip ${style}`.trim());
  if (milestone) chip.append(githubRecordLink(milestone, { kind: "milestone" }));
  else chip.textContent = item?.milestone ? `Milestone #${item.milestone}` : "No milestone";
  return chip;
}

function detailLine(parent, label, value, className = "") {
  if (value === undefined || value === null || value === "") return;
  const row = append(parent, "div", null, `detail-row ${className}`.trim());
  append(row, "span", label, "label");
  const content = append(row, "span");
  if (value instanceof Node) content.append(value);
  else content.textContent = String(value);
  return row;
}

function renderQueueDetails(parent, item, section, placement) {
  const note = item ? noteFor(item.number) : {};
  if (item && typeof item.priority === "number") detailLine(parent, "Priority", item.priority);
  for (const field of valuesOf(item?.boardFields)) detailLine(parent, field.name, field.value, "board-field");
  if (item?.waitingOn) detailLine(parent, "Waiting on", richIssueText(item.waitingOn));
  const tie = item && (state.snapshot.queue?.priorityTies || []).find((group) => group.items.includes(Number(item.number)));
  if (tie) detailLine(parent, "Shared priority", `Priority ${tie.priority} is shared by ${tie.items.map((number) => `#${number}`).join(", ")}. No order is chosen between them.`);
  const blockers = issueRefs(item?.blockers);
  if (blockers.length) anchorElement(detailLine(parent, "Blocked by", referenceFragment(blockers)), "blocker", Number(item.number), null, `Blocked by: ${blockers.map((number) => `#${number} ${itemName(number)}`).join(" · ")}`);
  if (section === "todo" || section === "unranked") {
    if (placement.moved) {
      detailLine(parent, "Moved", richIssueText(`“${placement.reason}”`), "moved-detail");
    } else if (typeof item?.priority !== "number") {
      detailLine(parent, "Why here", richIssueText(placement.reason));
    }
    if (placement.proposed) append(parent, "span", "Proposed place", "kind-chip new");
    const nextText = note.next || "No next step recorded.";
    const next = detailLine(parent, "Goes to", richIssueText(nextText));
    if (next && item) anchorElement(next, "next", Number(item.number), null, `Next step: ${note.next || "No next step recorded."}`);
    return;
  }
  if (section === "done") {
    detailLine(parent, "Result", item?.closedAt ? `Closed ${formatTime(item.closedAt)}` : "Complete");
    return;
  }
  if (placement.proposed) append(parent, "span", "Proposed place", "kind-chip new");
  const milestone = milestoneByNumber(item?.milestone);
  if (milestone && issueRefs(milestone.waitsOn).length) detailLine(parent, "Waits on", referenceFragment(issueRefs(milestone.waitsOn), { kind: "milestone" }));
  const nextText = note.next || "No next step recorded.";
  const next = detailLine(parent, "Next step", richIssueText(nextText));
  if (next && item) anchorElement(next, "next", Number(item.number), null, `Next step: ${note.next || "No next step recorded."}`);
}

function renderQueue() {
  const snapshotQueue = state.snapshot.queue || {};
  const todo = valuesOf(snapshotQueue.todo).map((record) => queueRecord(record));
  const unranked = valuesOf(snapshotQueue.unranked).map((record) => queueRecord(record));
  const inProgress = valuesOf(snapshotQueue.inProgress).map((record) => queueRecord(record));
  const done = valuesOf(snapshotQueue.done).map((record) => queueRecord(record));
  const sections = [["todo", "To do", todo, "#queue-todo"], ["unranked", "Unranked", unranked, "#queue-unranked"], ["in-progress", "In progress", inProgress, "#queue-progress"], ["done", "Done in the last 24 hours", done, "#queue-done"]];
  const total = todo.length + unranked.length + inProgress.length + done.length;
  $("#queue-tab-count").textContent = String(total);
  strategyContent();
  for (const [key, label, rows, selector] of sections) {
    const body = $(selector);
    body.replaceChildren();
    const sectionRow = append(body, "tr", null, "queue-section");
    const sectionCell = append(sectionRow, "td", null);
    sectionCell.colSpan = 5;
    sectionCell.append(document.createTextNode(label));
    append(sectionCell, "span", `${rows.length} item${rows.length === 1 ? "" : "s"}`);
    rows.forEach((placement, index) => {
      const tied = (snapshotQueue.priorityTies || []).some((group) => group.items.includes(placement.number));
      const edge = !tied && ((key === "todo" && index === 0) || (key === "in-progress" && index === rows.length - 1));
      const row = append(body, "tr", null, `queue-row ${placement.moved ? "moved" : ""} ${edge ? "edge" : ""}`.trim());
      row.dataset.item = String(placement.number);
      const item = itemByNumber(placement.number);
      anchorElement(row, "queue", Number(placement.number), null, item?.title || `Issue #${placement.number}`);
      const status = append(row, "td", null);
      status.append(pill(itemStatusLabel(item) || (key === "done" ? "Done" : key === "in-progress" ? "In progress" : "To do")));
      const dispatch = state.snapshot.board?.dispatchConfigured ? itemDispatchLabel(item) : "";
      if (dispatch) append(status, "span", dispatch, "dispatch-chip");
      if (edge) append(status, "span", key === "todo" ? "Next to assign" : "Closest to done", "edge-tag");
      if (tied) append(status, "span", "Shared priority", "dispatch-chip tie-chip");
      row.append(queueItemCell(placement));
      const milestoneCell = append(row, "td", null);
      milestoneCell.append(milestoneChip(item));
      const progress = append(row, "td", null);
      progress.append(stageBar(item || {}));
      const details = append(row, "td", null);
      renderQueueDetails(details, item, key, placement);
    });
  }
}

function proposalThread(number) {
  const matches = matchingThreads(number);
  return matches.filter((thread) => thread.anchor?.kind === "proposal").at(-1) ||
    matches.filter((thread) => thread.anchor?.kind === "item" && thread.origin?.kind === "plan-preview").at(-1);
}

function recordedOutcome(number) {
  return decisionRequests()
    .filter((decision) => Number(decision.issue) === Number(number) && decision.state === "resolved" && ["approve", "park", "decline", "bring_back"].includes(decision.action))
    .sort((left, right) => Date.parse(right.resolvedAt || "") - Date.parse(left.resolvedAt || ""))[0] || null;
}

function outcomeText(decision) {
  if (!decision) return "";
  if (decision.outcomeStatus === "partial") return `Maintainer update stopped after ${decision.completedCalls || 0} of ${decision.totalCalls || 0} GitHub calls.`;
  if (decision.outcomeStatus === "failed") return "Maintainer update failed before any GitHub calls were completed.";
  if (decision.action === "approve") return `Approved into ${milestoneName(decision.milestone)}`;
  if (decision.action === "park") return `Parked until ${decision.until === "planning" ? "the next planning" : milestoneName(decision.until)}`;
  if (decision.action === "decline") return "Not for this roadmap";
  if (decision.action === "bring_back") return "Brought back";
  return "";
}

function outcomeContent(decision) {
  const content = document.createDocumentFragment();
  if (!decision) return content;
  if (decision.action === "approve") {
    content.append(document.createTextNode("Approved into "));
    content.append(issueLinkForNumber(decision.milestone, { kind: "milestone" }));
  } else if (decision.action === "park" && decision.until !== "planning") {
    content.append(document.createTextNode("Parked until "));
    content.append(issueLinkForNumber(decision.until, { kind: "milestone" }));
  } else content.append(document.createTextNode(outcomeText(decision)));
  return content;
}

function milestoneReferenceLink(number) {
  const milestone = milestoneByNumber(number);
  if (!milestone) return node("span", `#${number}`, "issue-reference");
  return githubRecordLink(milestone, { kind: "milestone" });
}

function destinationContent(value) {
  const match = String(value || "").match(/\bmilestone\s+#?(\d+)\b/i);
  if (!match) return node("span", value || "Planning");
  const content = document.createDocumentFragment();
  content.append(document.createTextNode(String(value).slice(0, match.index)));
  content.append(milestoneReferenceLink(Number(match[1])));
  content.append(document.createTextNode(String(value).slice(match.index + match[0].length)));
  return content;
}

function renderProposal(item, origin) {
  const details = node("article", null, "proposal");
  const anchorKind = isPlanPreview() ? "item" : "proposal";
  anchorElement(details, anchorKind, Number(item.number), null, item.title);
  details.dataset.proposedItem = String(item.number);
  const summary = append(details, "header", null, "proposal-header");
  const summaryText = append(summary, "span", null, "proposal-summary");
  const title = append(summaryText, "b");
  title.append(githubRecordLink(item, { anchor: { kind: anchorKind, issue: item.number, label: item.title } }));
  const originLine = append(summaryText, "span", null, "sub");
  if (item.unplaced) {
    originLine.textContent = "Not yet placed";
  } else if (item.parent) {
    originLine.append(document.createTextNode("Added under "));
    originLine.append(milestoneReferenceLink(item.parent));
  } else if (item.milestone) {
    originLine.append(document.createTextNode("Suggested for "));
    originLine.append(milestoneReferenceLink(item.milestone));
  } else originLine.textContent = "Recently added";
  summary.append(node("span", "Proposed", "kind-chip new"));
  if (isPlanPreview() && printMode) return details;
  const currentThread = proposalThread(item.number);
  if (printMode && !messageList(currentThread).length) return details;
  const body = append(details, "div", null, "proposal-body");
  const recordedDecision = recordedOutcome(item.number);
  if (recordedDecision) {
    const outcome = append(body, "p", null, "proposal-outcome");
    outcome.append(outcomeContent(recordedDecision));
  }
  const thread = append(body, "section", null, "proposal-thread");
  renderInlineThread(currentThread, thread, item.proposerName || item.proposer?.name || item.proposer || "");
  if (!messageList(currentThread).length) {
    body.classList.add("empty-proposal-body");
    append(thread, "p", "No message yet. Write the first one.", "meta");
  }
  const reply = append(thread, "textarea", null, "reply");
  reply.placeholder = "Reply in this conversation";
  reply.dataset.uiStateKey = `proposal-reply:${Number(item.number)}`;
  const replyButton = makeButton("Reply", "button");
  replyButton.addEventListener("click", () => sendThreadReply(currentThread?.id, reply, replyButton, anchorData(details)));
  thread.append(replyButton);
  return details;
}

function milestoneReference(number) {
  const milestone = milestoneByNumber(number);
  return milestone ? `${milestone.title} (#${milestone.number})` : `#${number}`;
}

function destinationLabel(value) {
  const match = String(value || "").match(/\bmilestone\s+#?(\d+)\b/i);
  return match ? milestoneReference(Number(match[1])) : value || "Planning";
}

function renderProposed() {
  const proposed = $("#proposed-items");
  const parked = $("#parked-items");
  const unplaced = $("#unplaced-items");
  proposed.replaceChildren();
  parked.replaceChildren();
  unplaced.replaceChildren();
  const proposedItems = valuesOf(state.snapshot.proposed).map((value) => typeof value === "object" ? itemByNumber(value.number) || value : itemByNumber(value)).filter(Boolean);
  const unplacedItems = valuesOf(state.snapshot.unplaced).filter((item) => ["approved", "investigate_only"].includes(item.approval));
  const parkedItems = valuesOf(state.snapshot.parked).map((value) => {
    const record = typeof value === "object" ? value : { number: value };
    return { ...record, item: itemByNumber(record.number) };
  });
  $("#proposed-tab-count").textContent = String(proposedItems.length);
  if (!unplacedItems.length) append(unplaced, "p", "No approved items are waiting for a milestone.", "meta");
  else append(unplaced, "p", "These issues are approved but not yet under a milestone, so they are not in the Queue or offered to a lane.", "meta");
  for (const item of unplacedItems) {
    const row = append(unplaced, "div", null, "parked-row unplaced-row");
    const anchorKind = isPlanPreview() ? "item" : "proposal";
    anchorElement(row, anchorKind, Number(item.number), null, item.title || `Issue #${item.number}`);
    const title = append(row, "span", null, "issue-title");
    title.append(githubRecordLink(item, { anchor: { kind: anchorKind, issue: item.number, label: item.title } }));
    const details = append(row, "span", null, "unplaced-details");
    const facts = [`${item.approval === "investigate_only" ? "Investigate-only" : "Approved"}`];
    if (item.parent) facts.push(`Parent #${item.parent}`);
    if (item.lane) facts.push(`Lane: ${item.lane}`);
    const dispatch = itemDispatchLabel(item);
    if (dispatch) facts.push(`Dispatch: ${dispatch}`);
    if (item.waitingOn) facts.push(`Waiting on: ${item.waitingOn}`);
    if (typeof item.priority === "number") facts.push(`Priority: ${item.priority}`);
    for (const field of valuesOf(item.boardFields)) facts.push(`${field.name}: ${field.value}`);
    details.textContent = facts.join(" · ");
    const actions = append(row, "div", null, "parked-actions");
    const comment = makeButton("Comment", "button");
    comment.addEventListener("click", () => {
      const thread = proposalThread(item.number);
      if (thread) showConversationThread(thread, comment);
      else showNewConversation(comment, anchorData(row));
    });
    actions.append(comment);
  }
  if (!proposedItems.length) append(proposed, "p", "No proposed items.", "meta");
  for (const item of proposedItems) {
    const origin = item.parent ? `Added under ${milestoneReference(item.parent)}` : item.milestone ? `Suggested for ${milestoneReference(item.milestone)}` : "Recently added";
    proposed.append(renderProposal(item, origin));
  }
  if (!parkedItems.length) append(parked, "p", "No parked items.", "meta");
  for (const record of parkedItems) {
    const row = append(parked, "div", null, "parked-row");
    const item = record.item;
    const anchorKind = isPlanPreview() ? "item" : "proposal";
    anchorElement(row, anchorKind, Number(record.number), null, item?.title || `Issue #${record.number}`);
    const issueTitle = append(row, "span", null, "issue-title");
    issueTitle.append(item ? githubRecordLink(item, { anchor: { kind: anchorKind, issue: record.number, label: item.title } }) : node("span", issueLabel(null, record.number), "issue-reference"));
    const status = append(row, "span");
    const decision = recordedOutcome(record.number);
    if (decision) status.append(outcomeContent(decision));
    else {
      status.append(document.createTextNode("Waiting for: "));
      status.append(destinationContent(record.until));
    }
    const actions = append(row, "div", null, "parked-actions");
    const comment = makeButton("Comment", "button");
    comment.addEventListener("click", () => {
      const thread = proposalThread(record.number);
      if (thread) showConversationThread(thread, comment);
      else showNewConversation(comment, anchorData(row));
    });
    actions.append(comment);
  }
}

function itemEntryRow(item, entry, milestoneNumber) {
  const row = node("div", null, "entry-row");
  anchorElement(row, "entry", Number(item.number), Number(entry.id), entry.text || `Entry ${entry.id}`);
  append(row, "span", entry.id ?? 0, "num");
  const text = append(row, "span", entry.text || "");
  if (entry.blocker) {
    const blockerLine = append(text, "span", null, "sub");
    blockerLine.append(document.createTextNode(" Blocked by "));
    if (typeof entry.blocker === "object" && entry.blocker !== null && Number.isFinite(Number(entry.blocker.number))) {
      const blocker = issueRecordByNumber(entry.blocker.number) || entry.blocker;
      blockerLine.append(githubRecordLink(blocker));
    } else if (Number.isFinite(Number(entry.blocker)) && String(entry.blocker).trim() !== "") {
      blockerLine.append(issueLinkForNumber(entry.blocker));
    } else blockerLine.append(richIssueText(typeof entry.blocker === "object" ? entry.blocker.title || entry.blocker.text || "" : entry.blocker));
    anchorElement(blockerLine, "blocker", Number(item.number), Number(entry.id), "Blocked by issue");
  }
  append(row, "span", entry.stage || "not started", `pill ${statusClass(entry.stage)}`);
  const prs = append(row, "span");
  for (const number of valuesOf(entry.prs)) {
    const pr = valuesOf(state.snapshot.prs).find((candidate) => Number(candidate.number) === Number(number));
    if (prs.childElementCount) prs.append(document.createTextNode(" · "));
    if (pr) prs.append(githubRecordLink(pr, { kind: "pull", anchor: { kind: "entry", issue: item.number, entry: entry.id, label: entry.text || `Entry ${entry.id}` } }));
    else prs.append(node("span", `PR #${number}`, "issue-reference"));
  }
  if (isPlanPreview()) return row;
  const actions = append(row, "span", null, "entry-actions");
  actions.dataset.decisionIssue = String(item.number);
  const request = decisionRequestForDisplay(item.number);
  const pending = request?.state === "requested" ? request : null;
  if (request) renderDecisionRequest(actions, item.number);
  if (!acknowledged(item.number, entry.id)) {
    const acknowledge = makeButton("Acknowledge", "button");
    acknowledge.addEventListener("click", () => acknowledgeAddition(`entry:${item.number}:${entry.id}`, acknowledge));
    actions.append(acknowledge);
    const reason = append(actions, "input", null, "defer-reason");
    reason.type = "text";
    reason.dataset.uiStateKey = `defer-reason:${Number(milestoneNumber)}:${Number(item.number)}:${Number(entry.id)}`;
    reason.placeholder = "Reason for deferring";
    reason.setAttribute("aria-label", `Reason for deferring entry ${entry.id}`);
    const defer = makeButton("Defer it", "button");
    defer.disabled = state.config?.readOnly === true || Boolean(pending);
    defer.title = readOnlyTitle();
    defer.addEventListener("click", () => sendDecisionRequest({ action: "defer", issue: Number(item.number), reason: reason.value.trim() || null }, defer, actions));
    actions.append(defer);
  }
  return row;
}

function renderDrillItems(milestone) {
  const host = $("#drill-items");
  host.replaceChildren();
  const items = itemsForMilestone(milestone);
  $("#drill-item-count").textContent = String(items.length);
  for (const item of items) {
    const row = append(host, "tr", null, "item-row");
    row.dataset.item = String(item.number);
    anchorElement(row, "item", Number(item.number), null, item.title);
    const itemCell = append(row, "td");
    itemCell.append(githubRecordLink(item));
    const toggle = append(itemCell, "button", "Entries", "item-toggle");
    toggle.type = "button";
    toggle.setAttribute("aria-label", `Show entries for ${issueLabel(item)}`);
    append(itemCell, "div", itemStatusLabel(item), "pill item-status");
    const checklistHint = checklistHintText(item);
    if (checklistHint) append(itemCell, "div", checklistHint, "sub checklist-hint");
    const lane = append(row, "td", item.lane || "Not assigned");
    lane.className = "sub";
    const progress = append(row, "td", null);
    progress.append(stageBar(item));
    const stateCell = append(row, "td");
    const blockers = issueRefs(item.blockers);
    if (blockers.length) anchorElement(detailLine(stateCell, "Blocked by", referenceFragment(blockers)), "blocker", Number(item.number), null, `Blocked by: ${blockers.map((number) => `#${number} ${itemName(number)}`).join(" · ")}`);
    if (item.waitingOn) detailLine(stateCell, "Waiting on", richIssueText(item.waitingOn));
    const nextText = noteFor(item.number).next || "No next step recorded.";
    anchorElement(detailLine(stateCell, "Next step", richIssueText(nextText)), "next", Number(item.number), null, `Next step: ${nextText}`);
    if (valuesOf(item.mentions).length)
      detailLine(stateCell, "Mentions", pullRequestReferences(item.mentions, item), "item-mentions");
    const entryRow = append(host, "tr", null, "entries-row");
    entryRow.hidden = true;
    const entryCell = append(entryRow, "td");
    entryCell.colSpan = 4;
    const list = append(entryCell, "div");
    const entries = valuesOf(item.entries);
    if (!entries.length) append(list, "p", "No entries recorded.", "meta");
    for (const entry of entries) list.append(itemEntryRow(item, entry, milestone.number));
    const key = entryRowKey(milestone.number, item.number);
    const isOpen = entryRowStates.get(key) === true;
    entryRow.hidden = !isOpen;
    toggle.setAttribute("aria-expanded", String(isOpen));
    toggle.addEventListener("click", () => {
      entryRow.hidden = !entryRow.hidden;
      const expanded = !entryRow.hidden;
      if (expanded) entryRowStates.set(key, true);
      else entryRowStates.delete(key);
      toggle.setAttribute("aria-expanded", String(expanded));
      queueHeldStateCheck();
    });
  }
}

function renderDrillAttention(milestone) {
  const host = $("#drill-attention");
  host.replaceChildren();
  const milestoneItems = itemsForMilestone(milestone);
  const itemNumbers = new Set(milestoneItems.map((item) => Number(item.number)));
  const asks = valuesOf(state.snapshot.asks).filter((ask) => ask.awaiting && (Number(ask.issue) === Number(milestone.number) || itemNumbers.has(Number(ask.issue))));
  const items = milestoneItems.filter((item) => ["blocker_fix", "blocker-fix"].includes(item.approval) || !acknowledged(item.number));
  for (const ask of asks) {
    const card = append(host, "div", null, "aside-card");
    append(card, "b", ask.title || "Decision needed");
    append(card, "p", ask.question || "A decision is waiting.");
    if (ask.issue) {
      const issue = append(card, "p", null, "meta");
      issue.append(document.createTextNode("Issue: "));
      issue.append(issueLinkForNumber(ask.issue));
    }
  }
  for (const item of items) {
    const card = append(host, "div", null, "aside-card");
    const title = append(card, "b");
    title.append(githubRecordLink(item));
    append(card, "p", item.approval || "New item");
  }
  if (!host.childElementCount) append(host, "p", "No milestone-specific decisions are waiting.", "meta");
}

function renderDrill(milestone) {
  $("#drill-error").hidden = true;
  const title = $("#drill-title");
  title.replaceChildren(githubRecordLink(milestone, { kind: "milestone" }));
  $("#drill-kind").textContent = milestone.kind || "Milestone";
  const drillPill = $("#drill-pill");
  drillPill.replaceWith(pill(milestone.pill));
  const newPill = $("#drill-view .drill-heading .pill");
  newPill.id = "drill-pill";
  const rowHost = $("#drill-rows");
  rowHost.replaceChildren();
  for (const [label, value, style] of milestoneRows(milestone)) {
    const row = labelledRow(label, value, style);
    if (row) {
      const kind = label === "Blocked by" ? "blocker" : label === "Next step" ? "next" : "milestone";
      anchorElement(row, kind, Number(milestone.number), null, `${label} for ${milestone.title}`);
      rowHost.append(row);
    }
  }
  $("#charter-done").textContent = milestone.charter?.doneMeans || "Not recorded.";
  $("#charter-belongs").textContent = milestone.charter?.belongs || "Not recorded.";
  $("#charter-outside").textContent = milestone.charter?.doesNotBelong || "Not recorded.";
  $("#drill-scope").textContent = `${safeNumber(milestone.total)} entries now. Baseline: ${safeNumber(milestone.baseline)} entries. ${safeNumber(milestone.growth)} added since.`;
  const stageHost = $("#drill-stage-bar");
  stageHost.replaceChildren(stageBar(milestone, "drill-stage"));
  renderDrillItems(milestone);
  renderDrillAttention(milestone);
  window.scrollTo({ top: 0, behavior: "auto" });
}

function showDrill(number) {
  const milestone = milestoneByNumber(number);
  if (!milestone) return;
  selectedMilestone = number;
  $("#home-view").hidden = true;
  $("#drill-view").hidden = false;
  renderSection("drill-in", "#drill-error", () => renderDrill(milestone));
  if (!printMode) decorateConversationBadges();
}

function showHome() {
  selectedMilestone = null;
  $("#home-view").hidden = false;
  $("#drill-view").hidden = true;
  selectView(selectedView);
  window.scrollTo({ top: 0, behavior: "auto" });
  if (!printMode) decorateConversationBadges();
}

async function postAction(route, body) {
  const response = await fetch(route, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  let payload = {};
  try { payload = await response.json(); }
  catch { payload = { error: "The server returned an unreadable response." }; }
  return { response, payload };
}

function replaceThreadState(payload) {
  if (!Array.isArray(payload?.threads) || !Number.isInteger(payload?.revision)) return;
  state.threads = { ...(state.threads || {}), threads: payload.threads, revision: payload.revision };
}

function threadRevision() {
  return Number.isInteger(state?.threads?.revision) ? state.threads.revision : 0;
}

function findAnchorElement(wanted) {
  return [...document.querySelectorAll("[data-anchor]")].find((element) => {
    if (!sameAnchor(anchorData(element), wanted)) return false;
    const rect = element.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }) || null;
}

function textEntryElements(root = document) {
  return [...root.querySelectorAll("input, textarea, [contenteditable]")].filter((element) =>
    element instanceof HTMLTextAreaElement ||
    (element instanceof HTMLInputElement && ["text", "search", "url", "tel", "email", "password"].includes(element.type)) ||
    element.isContentEditable
  );
}

function textEntryValue(element) {
  return element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement
    ? element.value
    : element.textContent || "";
}

function setTextEntryValue(element, value) {
  if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) element.value = value;
  else element.textContent = value;
}

function textEntryKey(element) {
  const key = element.dataset.uiStateKey?.trim();
  if (!key) throw new Error("A text entry element is missing its data-ui-state-key.");
  return key;
}

function assertTextEntryKeys() {
  const keys = new Set();
  for (const element of textEntryElements()) {
    const key = textEntryKey(element);
    if (keys.has(key)) throw new Error(`Text entry key is not unique: ${key}`);
    keys.add(key);
  }
}

function showActionPopover(anchorElementNode, heading, renderContent) {
  closeActionPopover({ applyHeld: false });
  const popover = node("section", null, "action-popover");
  popover.setAttribute("role", "dialog");
  popover.setAttribute("aria-label", heading);
  append(popover, "div", heading, "action-popover-heading");
  const hide = makeButton("Hide", "popover-close");
  hide.setAttribute("aria-label", "Hide this panel");
  hide.addEventListener("click", closeActionPopover);
  popover.append(hide);
  renderContent(popover);
  document.body.append(popover);
  assertTextEntryKeys();
  currentPopover = popover;
  currentPopoverAnchor = anchorElementNode;
  positionActionPopover();
  return popover;
}

function positionActionPopover() {
  if (!currentPopover || !currentPopoverAnchor?.isConnected) return;
  const rect = currentPopoverAnchor.getBoundingClientRect();
  const width = Math.min(380, window.innerWidth - 24);
  const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
  const height = currentPopover.offsetHeight;
  let top = rect.bottom + 8;
  if (top + height > window.innerHeight - 12) top = rect.top - height - 8;
  top = Math.max(12, Math.min(top, Math.max(12, window.innerHeight - height - 12)));
  currentPopover.style.left = `${left}px`;
  currentPopover.style.top = `${top}px`;
  currentPopover.style.width = `${width}px`;
}

function closeActionPopover({ restoreFocus = true, applyHeld = true } = {}) {
  const returnFocus = currentPopoverAnchor;
  currentPopover?.remove();
  currentPopover = null;
  currentPopoverAnchor = null;
  if (restoreFocus && returnFocus?.isConnected) returnFocus.focus?.({ preventScroll: true });
  if (applyHeld) maybeApplyHeldState();
}

function showNewConversation(element, anchor, text = "", error = "", { focus = true } = {}) {
  if (!anchor) return;
  const popover = showActionPopover(element, "Start a conversation", (host) => {
    append(host, "p", `About: ${anchor.label}`, "popover-anchor-label");
    const textarea = append(host, "textarea", null, "reply popover-text");
    textarea.setAttribute("aria-label", "Conversation message");
    textarea.dataset.uiStateKey = `popover-new:${anchorStateKey(anchor)}`;
    textarea.placeholder = "Write a comment";
    textarea.value = text;
    const feedback = append(host, "p", error, "action-error");
    feedback.hidden = !error;
    const actions = append(host, "div", null, "popover-actions");
    const send = makeButton("Send", "button primary");
    send.addEventListener("click", () => createConversation(anchor, textarea, send));
    actions.append(send);
  });
  popover.dataset.uiConversationMode = "new";
  popover.dataset.uiAnchor = JSON.stringify(anchor);
  if (focus) popover.querySelector("textarea")?.focus({ preventScroll: true });
}

function deliveryStatus(thread, message, index) {
  if (thread.anchor?.kind === "proposal" && index === 0) return null;
  if (message.author !== "operator") return null;
  const messages = messageList(thread);
  const lastOperatorIndex = messages.map((item, position) => item.author === "operator" ? position : -1).filter((position) => position >= 0).at(-1);
  const wasAnswered = messages.slice(index + 1).some((item) => item.author === "maintainer");
  if (thread.delivery === "not_delivered" && index === lastOperatorIndex)
    return { label: "Not delivered", reason: thread.deliveryReason || "The notification was not delivered." };
  if (wasAnswered || (index === lastOperatorIndex && thread.state === "answered")) return { label: "Answered" };
  if (index === lastOperatorIndex && thread.state === "seen") return { label: "Seen" };
  return { label: "Sent" };
}

function messageAuthorLabel(thread, message, proposerName) {
  if (message.author === "operator") return "You";
  if (message.author === "maintainer" || message.role === "maintainer") return "Maintainer";
  if (message.author === "proposer" || message.role === "proposer")
    return message.proposerName || thread?.proposerName || thread?.proposer?.name || proposerName || message.name || "Proposer";
  return message.name || "Maintainer";
}

function renderInlineThread(thread, host, proposerName = "") {
  for (const [index, message] of messageList(thread).entries()) {
    const row = append(host, "div", null, "thread-message");
    append(row, "b", messageAuthorLabel(thread, message, proposerName));
    append(row, "span", message.text || message.body || "");
    const delivery = deliveryStatus(thread, message, index);
    if (delivery) {
      const status = append(row, "div", null, "message-delivery");
      append(status, "span", delivery.label);
      if (delivery.reason) {
        append(status, "span", `: ${delivery.reason}`);
        if (messageList(thread).at(-1)?.id === message.id) {
          const retry = makeButton("Send again", "text-button");
          retry.addEventListener("click", () => retryNotification(thread.id, retry));
          status.append(retry);
        }
      }
    }
  }
}

async function createConversation(anchor, textarea, control) {
  const text = textarea.value;
  if (!text.trim()) return addActionError(control, "Write a message before sending.");
  clearActionErrors(currentPopover);
  try {
    const { response, payload } = await postAction("/api/threads", { anchor, text, revision: threadRevision() });
    if (response.status === 409) {
      await loadState();
      if (control.isConnected) addActionError(control, "Your message was not sent yet. Conversations changed, so they have been reloaded.");
      return;
    }
    if (!response.ok) return addActionError(control, payload.error || "Your message could not be sent.");
    textarea.value = "";
    closeActionPopover({ applyHeld: false });
    replaceThreadState(payload);
    await loadState({ force: true });
    const thread = threadRecords().filter((item) => sameAnchor(item.anchor, anchor) && threadIsOpen(item)).at(-1);
    if (thread) showConversationThread(thread, findAnchorElement(anchor) || $("#conversation-count"));
  } catch (error) {
    addActionError(control, error.message || "Your message could not be sent.");
  }
}

async function sendThreadReply(threadId, textarea, control, anchor = null) {
  const text = textarea.value;
  if (!text.trim()) return addActionError(control, "Write a reply before sending.");
  clearActionErrors(control.closest(".control-area, .attention-card") || control.parentElement);
  const route = threadId ? `/api/threads/${encodeURIComponent(threadId)}/messages` : "/api/threads";
  const body = threadId ? { text, revision: threadRevision() } : { anchor, text, revision: threadRevision() };
  try {
    const { response, payload } = await postAction(route, body);
    if (response.status === 409) {
      await loadState();
      if (control.isConnected) addActionError(control, "Your message was not sent yet. Conversations changed, so they have been reloaded.");
      return;
    }
    if (!response.ok) return addActionError(control, payload.error || "Your reply could not be sent.");
    textarea.value = "";
    replaceThreadState(payload);
    await loadState({ force: true });
    const latest = threadRecords().find((item) => item.id === threadId && threadIsOpen(item)) || threadRecords().filter((item) => sameAnchor(item.anchor, anchor) && threadIsOpen(item)).at(-1);
    if (latest) showConversationThread(latest, findAnchorElement(latest.anchor) || $("#conversation-count"));
  } catch (error) {
    addActionError(control, error.message || "Your reply could not be sent.");
  }
}

function showConversationThread(thread, element, { replyText = "", error = "", focus = true, popoverScrollTop = 0, messagesScrollTop = 0 } = {}) {
  if (!thread || !element) return;
  const popover = showActionPopover(element, thread.anchor?.label || "Conversation", (host) => {
    const record = issueRecordByNumber(threadItemNumber(thread));
    if (record) {
      const subject = append(host, "p", null, "popover-anchor-label conversation-subject");
      subject.append(githubRecordLink(record));
    }
    const messages = append(host, "div", null, "popover-messages");
    renderInlineThread(thread, messages);
    const reply = append(host, "textarea", null, "reply popover-text");
    reply.setAttribute("aria-label", "Reply to conversation");
    reply.dataset.uiStateKey = `popover-thread:${thread.id}`;
    reply.placeholder = "Write a reply";
    reply.value = replyText;
    const feedback = append(host, "p", error, "action-error");
    feedback.hidden = !error;
    const actions = append(host, "div", null, "popover-actions");
    const send = makeButton("Reply", "button primary");
    send.addEventListener("click", () => sendThreadReply(thread.id, reply, send, thread.anchor));
    actions.append(send);
    const close = makeButton("Close conversation", "button");
    close.setAttribute("aria-label", "Close conversation");
    close.addEventListener("click", () => closeConversation(thread.id, close));
    actions.append(close);
  });
  popover.dataset.uiConversationMode = "thread";
  popover.dataset.uiThreadId = String(thread.id);
  popover.threadRecord = thread;
  popover.scrollTop = popoverScrollTop;
  const messages = popover.querySelector(".popover-messages");
  if (messages) messages.scrollTop = messagesScrollTop;
  if (focus) popover.querySelector("textarea")?.focus({ preventScroll: true });
}

async function retryNotification(threadId, control) {
  try {
    const { response, payload } = await postAction(`/api/threads/${encodeURIComponent(threadId)}/retry`, { revision: threadRevision() });
    if (!response.ok) return addActionError(control, payload.error || "The notification could not be sent again.");
    replaceThreadState(payload);
    await loadState({ force: true });
    const thread = threadRecords().find((item) => item.id === threadId);
    if (thread) showConversationThread(thread, findAnchorElement(thread.anchor) || $("#conversation-count"));
  } catch (error) {
    addActionError(control, error.message || "The notification could not be sent again.");
  }
}

async function closeConversation(threadId, control) {
  try {
    const { response, payload } = await postAction(`/api/threads/${encodeURIComponent(threadId)}/close`, { revision: threadRevision() });
    if (response.status === 409) {
      await loadState();
      return addActionError(control, "Conversations changed. Reloaded the latest list; close was not applied.");
    }
    if (!response.ok) return addActionError(control, payload.error || "The conversation could not be closed.");
    closeActionPopover({ applyHeld: false });
    replaceThreadState(payload);
    await loadState({ force: true });
  } catch (error) {
    addActionError(control, error.message || "The conversation could not be closed.");
  }
}

function closePopoverIfThreadIsNotOpen(threads) {
  const threadId = currentPopover?.dataset.uiThreadId;
  if (!threadId) return;
  const thread = valuesOf(threads).find((item) => item.id === threadId);
  if (!thread || !threadIsOpen(thread)) closeActionPopover({ applyHeld: false });
}

function focusThread(thread) {
  const anchor = thread.anchor;
  if (anchor?.kind === "queue" || anchor?.kind === "strategy") selectView("queue");
  else if (anchor?.kind === "proposal") selectView("proposed");
  else if (["milestone", "item", "entry", "blocker", "next"].includes(anchor?.kind)) selectView("map");
  showHome();
  const item = Number.isFinite(Number(anchor?.issue)) ? itemByNumber(anchor.issue) : null;
  if (item && ["item", "entry", "blocker", "next"].includes(anchor?.kind)) {
    const milestone = milestoneByNumber(item.milestone);
    if (milestone) showDrill(milestone.number);
  }
  let target = findAnchorElement(anchor);
  if (!target && anchor?.kind === "item" && thread.origin?.kind === "plan-preview")
    target = findAnchorElement({ ...anchor, kind: "proposal" });
  target ||= $("#conversation-count");
  target.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
  showConversationThread(thread, target);
}

function renderConversations() {
  const open = threadRecords().filter(threadIsOpen);
  const host = $("#conversation-list");
  host.replaceChildren();
  if (!open.length) append(host, "p", "No open conversations.", "meta");
  for (const thread of open) {
    const row = append(host, "div", null, "conversation-menu-row");
    const summary = append(row, "span");
    const record = issueRecordByNumber(threadItemNumber(thread));
    if (record) {
      summary.append(githubRecordLink(record));
      if (thread.anchor?.label && thread.anchor.label !== record.title)
        summary.append(document.createTextNode(` · ${thread.anchor.label}`));
    }
    else summary.append(document.createTextNode(thread.anchor?.label || "Conversation"));
    summary.append(document.createTextNode(` · ${messageList(thread).length} messages`));
    const openButton = makeButton("Open on the item", "text-button");
    openButton.addEventListener("click", () => {
      setConversationsPanelOpen(false);
      focusThread(thread);
    });
    row.append(openButton);
  }
  $("#close-all-conversations").disabled = open.length === 0;
}

async function closeAllConversations(control) {
  try {
    const { response, payload } = await postAction("/api/threads/close-all", { revision: threadRevision() });
    if (response.status === 409) {
      await loadState();
      return addActionError(control, "Conversations changed. Reloaded the latest list; close all was not applied.");
    }
    if (!response.ok) return addActionError(control, payload.error || "Conversations could not be closed.");
    closePopoverIfThreadIsNotOpen(payload.threads);
    replaceThreadState(payload);
    await loadState({ force: true });
  } catch (error) {
    addActionError(control, error.message || "Conversations could not be closed.");
  }
}

async function acknowledgeAddition(id, control) {
  clearActionErrors(control.parentElement);
  try {
    const { response, payload } = await postAction("/api/acks", { id });
    if (!response.ok) return addActionError(control, payload.error || "The addition could not be acknowledged.");
    await loadState({ force: true });
  } catch (error) {
    addActionError(control, error.message || "The addition could not be acknowledged.");
  }
}

async function acknowledgeAll(control) {
  clearActionErrors(control.parentElement);
  try {
    const { response, payload } = await postAction("/api/acks/all", {});
    if (!response.ok) return addActionError(control, payload.error || "The additions could not be acknowledged.");
    await loadState({ force: true });
  } catch (error) {
    addActionError(control, error.message || "The additions could not be acknowledged.");
  }
}

function findDecisionArea(issueNumber, fallback) {
  return [...document.querySelectorAll("[data-decision-issue]")].find((element) => Number(element.dataset.decisionIssue) === Number(issueNumber)) || fallback;
}

function renderDecisionConfirmation(request, control, area) {
  const confirm = append(area, "div", null, "decision-confirm");
  append(confirm, "span", "Send this defer request to the roadmap maintainer?");
  const actions = append(confirm, "div", null, "decision-confirm-actions");
  const send = makeButton("Send to the maintainer", "button primary");
  const cancel = makeButton("Cancel", "button");
  cancel.addEventListener("click", () => {
    confirm.remove();
    maybeApplyHeldState();
  });
  send.addEventListener("click", async () => {
    send.disabled = true;
    cancel.disabled = true;
    try {
      const result = await postAction("/api/decisions", { ...request, revision: decisionRevision() });
      if (!result.response.ok) {
        send.disabled = false;
        cancel.disabled = false;
        const message = result.payload.error || "The decision request could not be sent.";
        if (result.response.status === 409) await loadState();
        return addActionError(findDecisionArea(request.issue, area), message);
      }
      const currentArea = findDecisionArea(request.issue, area);
      currentArea?.querySelectorAll(".decision-confirm").forEach((item) => item.remove());
      const reason = currentArea?.querySelector(".defer-reason");
      if (reason) reason.value = "";
      replaceDecisionState(result.payload);
      await loadState({ force: true });
    } catch (error) {
      send.disabled = false;
      cancel.disabled = false;
      addActionError(findDecisionArea(request.issue, area), error.message || "The decision request could not be sent.");
    }
  });
  actions.append(send, cancel);
}

async function sendDecisionRequest(request, control, area) {
  clearActionErrors(area);
  area.querySelectorAll(".decision-confirm").forEach((item) => item.remove());
  if (state.config?.readOnly === true) return addActionError(control, readOnlyTitle());
  if (request.action === "defer" && !request.reason) return addActionError(control, "Enter a reason before deferring this addition.");
  renderDecisionConfirmation(request, control, area);
}

async function withdrawDecisionRequest(request, control, area) {
  control.disabled = true;
  try {
    const { response, payload } = await postAction(`/api/decisions/${request.id}/withdraw`, { revision: decisionRevision() });
    if (!response.ok) {
      if (response.status === 409) await loadState();
      return addActionError(findDecisionArea(request.issue, area), payload.error || "The decision request could not be withdrawn.");
    }
    clearDecisionDrafts(request.issue);
    replaceDecisionState(payload);
    await loadState({ force: true });
  } catch (error) {
    control.disabled = false;
    addActionError(findDecisionArea(request.issue, area), error.message || "The decision request could not be withdrawn.");
  }
}

async function retryDecisionRequest(request, control, area) {
  control.disabled = true;
  try {
    const { response, payload } = await postAction(`/api/decisions/${request.id}/retry`, { revision: decisionRevision() });
    if (!response.ok) {
      if (response.status === 409) await loadState();
      return addActionError(findDecisionArea(request.issue, area), payload.error || "The notification could not be sent again.");
    }
    replaceDecisionState(payload);
    await loadState({ force: true });
  } catch (error) {
    control.disabled = false;
    addActionError(findDecisionArea(request.issue, area), error.message || "The notification could not be sent again.");
  }
}

function conversationBadgePosition(element) {
  const rect = element.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const visible = { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
  for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
    const style = window.getComputedStyle(parent);
    const clipX = /^(auto|scroll|hidden|clip)$/.test(style.overflowX);
    const clipY = /^(auto|scroll|hidden|clip)$/.test(style.overflowY);
    if (!clipX && !clipY) continue;
    const bounds = parent.getBoundingClientRect();
    const left = bounds.left + parent.clientLeft;
    const top = bounds.top + parent.clientTop;
    if (clipX) {
      visible.left = Math.max(visible.left, left);
      visible.right = Math.min(visible.right, left + parent.clientWidth);
    }
    if (clipY) {
      visible.top = Math.max(visible.top, top);
      visible.bottom = Math.min(visible.bottom, top + parent.clientHeight);
    }
  }
  const header = document.querySelector(".top");
  if (header) visible.top = Math.max(visible.top, header.getBoundingClientRect().bottom);
  const intersection = {
    left: Math.max(rect.left, visible.left),
    top: Math.max(rect.top, visible.top),
    right: Math.min(rect.right, visible.right),
    bottom: Math.min(rect.bottom, visible.bottom),
  };
  const size = 22;
  if (intersection.right <= intersection.left || intersection.bottom <= intersection.top || visible.right - visible.left < size || visible.bottom - visible.top < size) return null;
  return {
    left: Math.min(Math.max(rect.right - 23, visible.left), visible.right - size),
    top: Math.min(Math.max(rect.top + 4, visible.top), visible.bottom - size),
  };
}

function openConversationFor(element) {
  const anchor = anchorData(element);
  const exact = threadRecords().filter((item) => threadIsOpen(item) && sameAnchor(item.anchor, anchor)).at(-1);
  if (exact || anchor?.kind !== "proposal") return exact;
  return threadRecords().filter((item) => threadIsOpen(item) && item.anchor?.kind === "item" &&
    item.origin?.kind === "plan-preview" && threadItemNumber(item) === Number(anchor.issue)).at(-1);
}

function addConversationBadge(element, position, thread) {
  const badge = makeButton(String(messageList(thread).length), `conversation-marker ${thread.state === "answered" ? "answered" : ""}`.trim());
  badge.setAttribute("aria-label", `Open conversation with ${messageList(thread).length} messages`);
  badge.title = `${messageList(thread).length} messages`;
  badge.style.left = `${position.left}px`;
  badge.style.top = `${position.top}px`;
  badge.anchorTarget = element;
  badge.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    showConversationThread(thread, element);
  });
  document.body.append(badge);
}

function decorateConversationBadges() {
  document.querySelectorAll(".conversation-marker").forEach((marker) => marker.remove());
  if (printMode) return;
  for (const element of document.querySelectorAll("[data-anchor]")) {
    const position = conversationBadgePosition(element);
    if (!position) continue;
    const thread = openConversationFor(element);
    if (thread) addConversationBadge(element, position, thread);
  }
}

function setCommentMode(on) {
  commentMode = on;
  $("#browse-mode").classList.toggle("active", !on);
  $("#comment-mode").classList.toggle("active", on);
  $("#browse-mode").setAttribute("aria-pressed", String(!on));
  $("#comment-mode").setAttribute("aria-pressed", String(on));
  $("#app").classList.toggle("comment-mode", on);
  $("#comment-mode-bar").hidden = !on;
  syncAnchorTabStops();
  if (!on) document.querySelectorAll(".comment-highlight").forEach((item) => item.classList.remove("comment-highlight"));
}

function syncAnchorTabStops() {
  for (const element of document.querySelectorAll("[data-anchor]")) {
    if (commentMode && !printMode) {
      if (!Object.hasOwn(element.dataset, "commentOriginalTabindex"))
        element.dataset.commentOriginalTabindex = element.getAttribute("tabindex") ?? "none";
      element.tabIndex = 0;
      if (!element.hasAttribute("aria-label")) element.setAttribute("aria-label", `Comment on ${anchorData(element)?.label || "roadmap detail"}`);
    } else if (Object.hasOwn(element.dataset, "commentOriginalTabindex")) {
      const original = element.dataset.commentOriginalTabindex;
      if (original === "none") element.removeAttribute("tabindex");
      else element.setAttribute("tabindex", original);
      delete element.dataset.commentOriginalTabindex;
      if (element.getAttribute("aria-label") === `Comment on ${anchorData(element)?.label || "roadmap detail"}`)
        element.removeAttribute("aria-label");
    }
  }
}

function repositionConversationBadges() {
  const existingTargets = new Set();
  for (const badge of document.querySelectorAll(".conversation-marker")) {
    const element = badge.anchorTarget;
    if (!element?.isConnected) {
      badge.remove();
      continue;
    }
    existingTargets.add(element);
    const position = conversationBadgePosition(element);
    if (!position) {
      badge.hidden = true;
      continue;
    }
    badge.hidden = false;
    badge.style.left = `${position.left}px`;
    badge.style.top = `${position.top}px`;
  }
  if (!printMode) {
    for (const element of document.querySelectorAll("[data-anchor]")) {
      if (existingTargets.has(element)) continue;
      const position = conversationBadgePosition(element);
      if (!position) continue;
      const thread = openConversationFor(element);
      if (thread) addConversationBadge(element, position, thread);
    }
  }
  positionActionPopover();
}

function handleCommentClick(event) {
  if (!commentMode || printMode) return;
  const target = event.target instanceof Element ? event.target : null;
  if (!target || currentPopover?.contains(target) || target.closest(".conversation-marker")) return;
  const element = target.closest("[data-anchor]");
  if (!element) return;
  const control = target.closest("a, button, textarea, input, select");
  if (control && element.contains(control) && control !== element) return;
  const anchor = anchorData(element);
  if (!anchor) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  showNewConversation(element, anchor);
}

document.addEventListener("pointerover", (event) => {
  if (!commentMode || printMode) return;
  const target = event.target instanceof Element ? event.target.closest("[data-anchor]") : null;
  if (target) target.classList.add("comment-highlight");
});
document.addEventListener("pointerout", (event) => {
  if (!(event.target instanceof Element)) return;
  const anchor = event.target.closest("[data-anchor]");
  if (anchor && (!(event.relatedTarget instanceof Node) || !anchor.contains(event.relatedTarget)))
    anchor.classList.remove("comment-highlight");
});
document.addEventListener("click", handleCommentClick, true);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (currentPopover) closeActionPopover();
    else if (conversationsPanelOpen) setConversationsPanelOpen(false);
    return;
  }
  if (commentMode && !printMode && (event.key === "Enter" || event.key === " ") && event.target instanceof Element) {
    const element = event.target.closest("[data-anchor]");
    const native = event.target.closest("button, a, input, textarea, select");
    if (element && !native) {
      event.preventDefault();
      showNewConversation(element, anchorData(element));
      return;
    }
  }
  if (event.key !== "Enter" || !(event.metaKey || event.ctrlKey) || !(event.target instanceof HTMLTextAreaElement)) return;
  const textarea = event.target;
  const submit = textarea.closest(".action-popover")?.querySelector(".popover-actions button.primary") ||
    textarea.closest(".proposal-thread")?.querySelector("button");
  if (submit) {
    event.preventDefault();
    submit.click();
  }
});

$("#browse-mode").addEventListener("click", () => setCommentMode(false));
$("#comment-mode").addEventListener("click", () => setCommentMode(true));
$("#finish-comment-mode").addEventListener("click", () => setCommentMode(false));
$("#conversation-count").addEventListener("click", () => {
  setConversationsPanelOpen(!conversationsPanelOpen);
});
$("#close-all-conversations").addEventListener("click", (event) => closeAllConversations(event.currentTarget));
window.addEventListener("scroll", repositionConversationBadges, true);
window.addEventListener("resize", repositionConversationBadges);

function selectView(view) {
  selectedView = view;
  for (const button of document.querySelectorAll(".tab")) {
    const active = button.dataset.view === view;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  }
  for (const name of ["map", "queue", "proposed"]) $(`#${name}-view`).hidden = name !== view;
  if (!printMode) decorateConversationBadges();
}

function renderHeader() {
  $("#comment-mode").hidden = false;
  $("#conversation-count").hidden = false;
  $("#project-name").textContent = state.snapshot.project || state.config?.name || "Roadmap";
  $("#snapshot-time").textContent = `Snapshot · ${formatTime(state.snapshot.takenAt)} · ${age(state.snapshot.takenAt).replace(/^updated /, "saved ")}`;
  const failure = state.snapshotFailure;
  const failureNotice = $("#snapshot-failure");
  failureNotice.hidden = !failure;
  failureNotice.textContent = failure
    ? `The latest snapshot read failed at ${formatTime(failure.attemptedAt)} while reading ${failure.source} (${failure.query}). The saved roadmap snapshot is from ${formatTime(state.snapshot.takenAt)}.`
    : "";
  const threads = threadRecords().filter(threadIsOpen).length;
  $("#conversation-count").textContent = `Conversations · ${threads} open`;
  renderConversations();
}

function renderPlanPreview() {
  const preview = state?.planPreview || null;
  const banner = $("#plan-preview-banner");
  const list = $("#plan-undecided");
  $("#app").dataset.planPreview = String(Boolean(preview));
  banner.hidden = !preview;
  list.hidden = !preview;
  if (!preview) return;
  const counts = preview.counts || {};
  $("#plan-preview-copy").textContent = `Comments made here go to the maintainer. Nothing is sent to GitHub. Plan file: ${preview.fileName || "unknown"}. ${Number(counts.decided) || 0} decided, ${Number(counts.undecided) || 0} undecided, ${Number(counts.omitted) || 0} omitted.`;
  $("#plan-undecided-count").textContent = String(Number(counts.undecided) || 0);
  const host = $("#plan-undecided-list");
  host.replaceChildren();
  for (const issue of valuesOf(preview.undecidedIssues)) {
    const row = append(host, "li", null, "plan-undecided-row");
    const label = issueLabel(issue);
    anchorElement(row, "item", Number(issue.number), null, label);
    const title = append(row, "div", null, "plan-undecided-title");
    title.append(githubRecordLink(issue, { label, anchor: { kind: "item", issue: issue.number, label } }));
    const facts = [];
    const board = issue.board || {};
    if (board.lane) facts.push(`Lane: ${board.lane}`);
    if (board.dispatch) facts.push(`Dispatch: ${board.dispatch}`);
    if (board.waitingOn) facts.push(`Waiting on: ${board.waitingOn}`);
    if (typeof board.priority === "number") facts.push(`Priority: ${board.priority}`);
    for (const field of valuesOf(board.boardFields)) facts.push(`${field.name}: ${field.value}`);
    append(row, "div", facts.length ? facts.join(" · ") : "No board facts recorded.", "plan-undecided-facts");
  }
}

function renderBriefing() {
  $("#briefing-error").hidden = true;
  const briefing = state.briefing || {};
  const briefingUpdatedAt = briefing.updatedAt || briefing.writtenAt;
  $("#briefing-time").textContent = briefingUpdatedAt ? `Written ${formatTime(briefingUpdatedAt)}` : "No briefing has been written";
  const nextBriefing = briefing.nextAt || state.config?.briefing?.nextAt;
  $("#next-briefing").textContent = nextBriefing ? `Next · ${formatTime(nextBriefing)}` : "Next update · not scheduled";
  const history = $("#briefing-history");
  const historyUrl = state.config?.briefingHistoryUrl || state.config?.briefing?.historyUrl;
  if (historyUrl) {
    const safe = safeLink(historyUrl, "Earlier briefings");
    if (safe instanceof HTMLAnchorElement) {
      history.href = safe.href;
      history.hidden = false;
    }
  }
  const progress = $("#briefing-progress");
  progress.replaceChildren(richIssueText(briefing.progress || "No progress summary has been written."));
  anchorElement(progress, "briefing", null, null, "Progress");
  const focus = $("#briefing-focus");
  focus.replaceChildren(richIssueText(briefing.focus || "No current focus has been written."));
  anchorElement(focus, "briefing", null, null, "Focus");
  const scope = $("#briefing-scope");
  scope.replaceChildren(richIssueText(briefing.scope || "No scope changes have been written."));
  anchorElement(scope, "briefing", null, null, "Scope changes");
}

function renderSection(name, selector, renderContent) {
  const target = $(selector);
  if (!target) return;
  try {
    target.classList.remove("section-failed");
    renderContent();
  } catch {
    sectionErrors += 1;
    if (name === "drill-in" || name === "briefing") {
      target.textContent = "This section could not be drawn.";
      target.hidden = false;
    } else {
      target.replaceChildren(node("p", "This section could not be drawn.", "section-error"));
      target.classList.add("section-failed");
    }
  }
  $("#app").dataset.sectionErrors = String(sectionErrors);
}

function captureViewState() {
  const scrollers = [...document.querySelectorAll("*")]
    .filter((element) => element.scrollTop !== 0 || element.scrollLeft !== 0)
    .map((element) => ({ element, top: element.scrollTop, left: element.scrollLeft }));
  return {
    scrollX: window.scrollX,
    scrollY: window.scrollY,
    scrollers,
  };
}

function captureEditableDrafts() {
  assertTextEntryKeys();
  return textEntryElements()
    .filter((field) => textEntryValue(field) !== "")
    .map((field) => ({ key: textEntryKey(field), value: textEntryValue(field) }));
}

function restoreEditableDrafts(drafts) {
  if (!drafts?.length) return;
  const fields = new Map(textEntryElements().map((field) => [textEntryKey(field), field]));
  for (const draft of drafts) {
    const field = fields.get(draft.key);
    if (field) setTextEntryValue(field, draft.value);
  }
}

function restoreViewState(viewState) {
  if (!viewState || printMode) return;
  setConversationsPanelOpen(conversationsPanelOpen);
  for (const saved of viewState.scrollers) {
    if (!saved.element.isConnected) continue;
    saved.element.scrollTop = saved.top;
    saved.element.scrollLeft = saved.left;
  }
  window.scrollTo(viewState.scrollX, viewState.scrollY);
}

function refreshOpenThreadPopover() {
  if (currentPopover?.dataset.uiConversationMode !== "thread") return;
  const thread = threadRecords().find((item) => item.id === currentPopover.dataset.uiThreadId);
  if (!thread) return;
  const messages = currentPopover.querySelector(".popover-messages");
  if (messages) {
    messages.replaceChildren();
    renderInlineThread(thread, messages);
  }
  const title = thread.anchor?.label || "Conversation";
  currentPopover.setAttribute("aria-label", title);
  const heading = currentPopover.querySelector(".action-popover-heading");
  if (heading) heading.textContent = title;
  currentPopover.threadRecord = thread;
}

function render({ preservePopover = false, drafts = null } = {}) {
  const viewState = printMode ? null : captureViewState();
  const previousPopoverAnchor = preservePopover ? anchorData(currentPopoverAnchor) : null;
  if (!printMode && !preservePopover) closeActionPopover({ restoreFocus: false, applyHeld: false });
  if (!printMode) pruneEntryRowStates();
  sectionErrors = 0;
  $("#app").dataset.sectionErrors = "0";
  renderPlanPreview();
  renderSection("header", ".top", renderHeader);
  renderSection("briefing", "#briefing-error", renderBriefing);
  renderSection("attention", "#attention-cards", renderAttention);
  renderSection("watch list", "#watch-list", renderWatch);
  renderSection("lanes", "#lanes-block", renderLanes);
  renderSection("map", "#map-view", renderMap);
  renderSection("queue", "#queue-view", renderQueue);
  renderSection("proposed", "#proposed-view", renderProposed);
  assertTextEntryKeys();
  if (printMode) {
    $("#home-view").hidden = false;
    $("#drill-view").hidden = true;
    for (const name of ["map", "queue", "proposed"]) $(`#${name}-view`).hidden = false;
    setupPrintPages();
    if (sectionErrors === 0) document.title = "Ready Room roadmap";
  } else if (selectedMilestone !== null) showDrill(selectedMilestone);
  else selectView(selectedView);
  $("#app").dataset.ready = "true";
  if (!printMode) {
    syncAnchorTabStops();
    restoreViewState(viewState);
    restoreEditableDrafts(drafts);
    if (preservePopover && currentPopover) {
      refreshOpenThreadPopover();
      const thread = currentPopover.dataset.uiConversationMode === "thread"
        ? threadRecords().find((item) => item.id === currentPopover.dataset.uiThreadId)
        : null;
      const wantedAnchor = thread?.anchor || (() => {
        try { return JSON.parse(currentPopover.dataset.uiAnchor || "null"); }
        catch { return previousPopoverAnchor; }
      })() || previousPopoverAnchor;
      currentPopoverAnchor = findAnchorElement(wantedAnchor) || $("#conversation-count");
      positionActionPopover();
    }
    decorateConversationBadges();
  }
}

function setRefreshNotice(visible) {
  $("#refresh-notice").hidden = !visible;
}

function hasOpenWork() {
  const isDrawn = (element) => element.isConnected && !element.hidden && element.getClientRects().length > 0 && getComputedStyle(element).visibility !== "hidden";
  if ([...document.querySelectorAll('dialog[open], [role="dialog"], [role="alertdialog"], [popover]:popover-open, .decision-confirm')].some(isDrawn)) return true;
  if ([...document.querySelectorAll(".action-error")].some((item) => isDrawn(item) && item.textContent.trim())) return true;
  const activeElement = document.activeElement;
  return textEntryElements().some((field) => textEntryValue(field) !== "" || field === activeElement || field.contains(activeElement));
}

function applyStatePayload(payload, { preserveOpenWork = false } = {}) {
  const nextState = preserveNewerLocalStores(payload);
  clearCompletedDecisionDrafts(state, nextState);
  state = nextState;
  $("#load-error").hidden = true;
  render({
    preservePopover: preserveOpenWork,
    drafts: captureEditableDrafts(),
  });
}

function applyHeldState({ preserveOpenWork = false } = {}) {
  if (!heldStatePayload) return;
  const payload = heldStatePayload;
  heldStatePayload = null;
  setRefreshNotice(false);
  applyStatePayload(payload, { preserveOpenWork });
}

function maybeApplyHeldState() {
  if (!heldStatePayload || hasOpenWork()) return;
  applyHeldState();
}

function queueHeldStateCheck() {
  queueMicrotask(maybeApplyHeldState);
}

document.addEventListener("input", queueHeldStateCheck);
document.addEventListener("focusout", queueHeldStateCheck);

$("#refresh-held-state").addEventListener("click", () => applyHeldState({ preserveOpenWork: true }));

async function loadState({ force = false } = {}) {
  const sequence = ++stateLoadSequence;
  const response = await fetch("/api/state", { headers: { Accept: "application/json" } });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `Could not load roadmap state (${response.status}).`);
  if (sequence !== stateLoadSequence) return;
  if (!force && state && hasOpenWork()) {
    heldStatePayload = payload;
    setRefreshNotice(true);
    return;
  }
  heldStatePayload = null;
  setRefreshNotice(false);
  applyStatePayload(payload);
}

$("#collapse-briefing").addEventListener("click", (event) => {
  const briefing = $("#briefing");
  const shut = briefing.classList.toggle("shut");
  event.currentTarget.textContent = shut ? "Expand" : "Collapse";
  event.currentTarget.setAttribute("aria-expanded", String(!shut));
});
$("#back-to-map").addEventListener("click", showHome);
for (const button of document.querySelectorAll(".tab")) button.addEventListener("click", () => selectView(button.dataset.view));

if (printMode) {
  document.documentElement.classList.add("print-mode");
  try {
    state = JSON.parse(initialStateNode.textContent);
    render();
  } catch (error) {
    $("#load-error").hidden = false;
    $("#load-error").textContent = error.message;
    $("#app").dataset.ready = "error";
  }
} else {
  loadState().catch((error) => {
    $("#load-error").hidden = false;
    $("#load-error").textContent = error.message;
    $("#app").dataset.ready = "error";
  });

  const events = new EventSource("/api/events");
  events.addEventListener("state", () => loadState().catch((error) => {
    $("#load-error").hidden = false;
    $("#load-error").textContent = error.message;
  }));
}
