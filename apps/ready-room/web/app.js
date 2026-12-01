const $ = (selector, root = document) => root.querySelector(selector);
const NS = "http://www.w3.org/2000/svg";
const PRINTABLE_WIDTH_PX = 277 * 96 / 25.4;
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
let currentPopover = null;
let currentPopoverAnchor = null;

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
  const container = control?.closest(".control-area, .entry-actions, .parked-actions, .action-wrap") || control?.parentElement;
  if (!container) return;
  container.querySelectorAll(":scope > .action-error").forEach((item) => item.remove());
  container.append(node("span", message, "action-error"));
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

function milestoneSelect(label, selected, includePlanning = false) {
  const select = node("select");
  select.setAttribute("aria-label", label);
  const milestones = valuesOf(state?.snapshot?.milestones);
  const hasSelected = milestones.some((milestone) => Number(milestone.number) === Number(selected));
  if (!hasSelected) {
    const prompt = node("option", "Choose a milestone");
    prompt.value = "";
    select.append(prompt);
  }
  for (const milestone of milestones) {
    const option = node("option", `${milestone.title} (#${milestone.number})`);
    option.value = String(milestone.number);
    option.selected = Number(milestone.number) === Number(selected);
    select.append(option);
  }
  if (includePlanning) {
    const option = node("option", "The next planning");
    option.value = "planning";
    select.append(option);
  }
  return select;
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
  return valuesOf(state?.snapshot?.items).find((item) => Number(item.number) === Number(number));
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
  append(card, "h3", title);
  return card;
}

function attentionLabeledRow(parent, label, value) {
  if (value === undefined || value === null || value === "") return null;
  const row = append(parent, "div", null, "attention-labeled-row");
  append(row, "span", label, "label");
  append(row, "span", value);
  return row;
}

function renderAttention() {
  const host = $("#attention-cards");
  host.replaceChildren();
  const snapshot = state.snapshot;
  const asks = valuesOf(snapshot.asks).filter((ask) => ask.awaiting === true).sort((a, b) => Date.parse(a.openedAt || 0) - Date.parse(b.openedAt || 0));
  const threads = threadRecords().filter((thread) => threadIsOpen(thread) && threadAnsweredByMaintainer(thread));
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
      const issueUrl = matching?.url || milestone?.url;
      const issueTitle = matching?.title || milestone?.title || `Issue #${ask.issue}`;
      const issueLine = append(card, "p", null, "meta");
      issueLine.append(document.createTextNode("Issue: "));
      issueLine.append(safeLink(issueUrl, `#${ask.issue} ${issueTitle}`, "meta"));
      if (milestone) {
        attentionLabeledRow(card, "Holds up", `${milestone.title} and ${milestoneDependentItemCount(milestone.number)} items waiting on it.`);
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

  for (const thread of threads) {
    const number = threadItemNumber(thread);
    const title = thread.anchor?.label || (Number.isFinite(number) ? itemName(number) : "A conversation");
    const card = attentionCard(title, "Conversation");
    if (thread.anchor) card.dataset.anchor = JSON.stringify(thread.anchor);
    const last = messageList(thread).at(-1);
    append(card, "p", last?.text || last?.body || "The maintainer has replied.", "meta");
    const reply = append(card, "textarea", null, "reply");
    reply.placeholder = "Reply to the conversation";
    const footer = append(card, "div", null, "foot");
    const replyButton = makeButton("Reply", "button primary");
    replyButton.addEventListener("click", () => sendThreadReply(thread.id, reply, replyButton));
    footer.append(replyButton);
    host.append(card);
  }

  for (const item of blockerFixes) {
    const card = attentionCard(item.title, "Blocker fix");
    append(card, "p", `Issue #${item.number} was added to unblock other work.`, "meta");
    anchorElement(card, "item", Number(item.number), null, item.title);
    const acknowledge = makeButton("Acknowledge", "button");
    acknowledge.addEventListener("click", () => acknowledgeAddition(`item:${item.number}`, acknowledge));
    card.append(acknowledge);
    host.append(card);
  }

  const remainingAdditions = additions.filter((number) => !acknowledged(number));
  if (remainingAdditions.length) {
    const card = attentionCard(`${remainingAdditions.length} new item${remainingAdditions.length === 1 ? "" : "s"} need a look`, "New");
    append(card, "p", remainingAdditions.map((number) => `#${number} ${itemName(number)}`).join(" · "), "meta");
    const acknowledge = makeButton("Acknowledge all", "button");
    acknowledge.addEventListener("click", () => acknowledgeAll(acknowledge));
    card.append(acknowledge);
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
  const title = record.title || item?.title || (Number.isFinite(number) ? itemName(number) : "Roadmap signal");
  const note = Number.isFinite(number) ? noteFor(number) : {};
  const card = append($("#watch-list"), "article", null, "watch-card");
  anchorElement(card, "watch", Number.isFinite(number) ? number : null, null, title);
  append(card, "span", kind, "watch-kind");
  append(card, "h3", title);
  const blocked = watchBlockedText(note);
  if (blocked) anchorElement(detailLine(card, "Blocked by", blocked, "watch-detail"), "blocker", Number.isFinite(number) ? number : null, null, `Blocked by: ${blocked}`);
  const nextText = record.nextStep || note.next || "No next step recorded.";
  anchorElement(detailLine(card, "Next step", nextText, "watch-detail"), "next", Number.isFinite(number) ? number : null, null, `Next step: ${nextText}`);
  const refs = append(card, "div", null, "watch-refs");
  if (Number.isFinite(number)) {
    refs.append(safeLink(item?.url, `#${number} ${item?.title || record.title || itemName(number)}`));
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
    append(row, "span", itemNumber ? `#${itemNumber} ${itemName(itemNumber)}` : "No open item");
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
    if (blockedItems.length) blocked = blockedItems.map((item) => `${item.title} waits on ${issueRefs(item.blockers).map((number) => `#${number} ${itemName(number)}`).join(", ")}`).join("; ");
  }
  if (milestone.kind !== "gate" && milestone.charter?.unlockedBy) rows.push(["Unlocked by", milestone.charter.unlockedBy, ""]);
  if (blocked) rows.push(["Blocked by", blocked, "blocked"]);
  if (milestone.kind === "gate") {
    const upstream = issueRefs(milestone.waitsOn).map((number) => milestoneName(number));
    if (upstream.length) rows.push(["Waits on", upstream.join(" · "), "waiting"]);
  }
  const ageText = age(note.updatedAt);
  rows.push(["Next step", `${note.next || "No next step recorded."}${ageText ? ` (${ageText})` : ""}`, "next"]);
  return rows;
}

function relatedAttentionCount(milestone) {
  const itemNumbers = new Set(valuesOf(milestone.items).map(Number));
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
      anchorElement(row, kind, Number(milestone.number), null, `${label}: ${value}`);
      parent.append(row);
    }
  }
}

function makeGateCard(milestone, position) {
  const card = node("button", null, "map-card gate-card");
  card.type = "button";
  anchorElement(card, "milestone", Number(milestone.number), null, milestone.title);
  card.dataset.milestone = String(milestone.number);
  card.dataset.column = String(safeNumber(milestone.column));
  card.dataset.lane = milestone.lane || "Unassigned";
  card.style.left = `${position.left}px`;
  card.style.top = `${position.top}px`;
  card.style.width = `${position.width}px`;
  card.addEventListener("click", () => showDrill(Number(milestone.number)));
  const head = append(card, "div", null, "map-card-head");
  append(head, "span", milestone.kind || "Gate", "kind");
  head.append(pill(milestone.pill));
  append(card, "h3", milestone.title);
  card.append(stageBar(milestone));
  append(card, "div", `${safeNumber(milestone.counts?.on_main)} of ${safeNumber(milestone.total)} entries on main`, "map-count");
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
  const button = node("button", null, `map-card milestone-bar ${milestone.kind === "stretch" ? "stretch" : ""}`.trim());
  button.type = "button";
  anchorElement(button, "milestone", Number(milestone.number), null, milestone.title);
  button.dataset.milestone = String(milestone.number);
  button.dataset.span = valuesOf(milestone.span).map((value) => safeNumber(value)).join(",");
  button.dataset.lane = milestone.lane || "Unassigned";
  button.style.left = `${position.left}px`;
  button.style.top = `${position.top}px`;
  button.style.width = `${position.width}px`;
  button.addEventListener("click", () => showDrill(Number(milestone.number)));
  const top = append(button, "div", null, "map-card-head");
  append(top, "span", milestone.kind === "workstream" ? "Workstream" : "Stretch", "kind");
  top.append(pill(milestone.pill));
  append(button, "h3", milestone.title);
  button.append(stageBar(milestone));
  append(button, "div", `${safeNumber(milestone.counts?.on_main)} of ${safeNumber(milestone.total)} entries on main`, "map-count");
  addMapLabelRows(button, milestone);
  addMapBadges(button, milestone);
  return button;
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
  if (printMode) {
    const layoutWidth = Math.max(width, PRINTABLE_WIDTH_PX);
    canvas.style.width = `${layoutWidth}px`;
    svg.setAttribute("width", String(layoutWidth));
    svg.setAttribute("viewBox", `0 0 ${layoutWidth} ${height}`);
    const scale = Math.min(1, PRINTABLE_WIDTH_PX / layoutWidth);
    const canvasHeight = Number.parseFloat(canvas.style.height) || height;
    canvas.style.transformOrigin = "top left";
    canvas.style.transform = `scale(${scale})`;
    canvas.style.marginBottom = `${-canvasHeight * (1 - scale)}px`;
    canvas.dataset.printScale = String(scale);
    canvas.dataset.printTargetWidth = String(PRINTABLE_WIDTH_PX);
  }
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
  append(host, "h2", "Prioritization strategy");
  if (!strategy || !valuesOf(strategy.ranking).length) {
    append(host, "p", "No prioritization strategy has been set.");
    return;
  }
  const columns = append(host, "div", null, "strategy-content");
  const ranking = append(columns, "ol");
  for (const goal of valuesOf(strategy.ranking)) append(ranking, "li", goal);
  append(columns, "p", strategy.direction || "No direction paragraph is recorded.");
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
  const title = node("a", `#${row.number} ${item?.title || `Issue #${row.number}`}`, "issue-title");
  if (item?.url) {
    const link = safeLink(item.url, `#${row.number} ${item.title}`, "issue-title");
    td.append(link);
  } else td.append(title);
  append(td, "div", item?.lane ? `Lane: ${item.lane}` : "Lane not set", "sub");
  return td;
}

function milestoneChip(item) {
  const milestone = item ? milestoneByNumber(item.milestone) : null;
  const kind = milestone?.kind || "gate";
  const style = kind === "workstream" ? "workstream" : kind === "stretch" ? "stretch" : "";
  return node("span", milestone ? milestone.title : item?.milestone ? `Milestone #${item.milestone}` : "No milestone", `milestone-chip ${style}`.trim());
}

function detailLine(parent, label, value, className = "") {
  if (value === undefined || value === null || value === "") return;
  const row = append(parent, "div", null, `detail-row ${className}`.trim());
  append(row, "span", label, "label");
  append(row, "span", value);
  return row;
}

function renderQueueDetails(parent, item, section, placement) {
  const note = item ? noteFor(item.number) : {};
  if (section === "todo") {
    if (placement.moved) {
      detailLine(parent, "Moved", `“${placement.reason}”`, "moved-detail");
    } else {
      detailLine(parent, "Why here", placement.reason);
    }
    if (placement.proposed) append(parent, "span", "Proposed place", "kind-chip new");
    const next = detailLine(parent, "Goes to", note.next || "No next step recorded.");
    if (next && item) anchorElement(next, "next", Number(item.number), null, `Next step: ${note.next || "No next step recorded."}`);
    return;
  }
  if (section === "done") {
    detailLine(parent, "Result", item?.closedAt ? `Closed ${formatTime(item.closedAt)}` : "Complete");
    return;
  }
  const blockers = issueRefs(item?.blockers).map((number) => `#${number} ${itemName(number)}`).join(" · ");
  if (placement.proposed) append(parent, "span", "Proposed place", "kind-chip new");
  if (blockers) anchorElement(detailLine(parent, "Blocked by", blockers), "blocker", Number(item?.number), null, `Blocked by: ${blockers}`);
  const milestone = milestoneByNumber(item?.milestone);
  if (milestone && issueRefs(milestone.waitsOn).length) detailLine(parent, "Waits on", issueRefs(milestone.waitsOn).map(milestoneName).join(" · "));
  const next = detailLine(parent, "Next step", note.next || "No next step recorded.");
  if (next && item) anchorElement(next, "next", Number(item.number), null, `Next step: ${note.next || "No next step recorded."}`);
}

function renderQueue() {
  const snapshotQueue = state.snapshot.queue || {};
  const todo = valuesOf(snapshotQueue.todo).map((record) => queueRecord(record));
  const inProgress = valuesOf(snapshotQueue.inProgress).map((record) => queueRecord(record));
  const done = valuesOf(snapshotQueue.done).map((record) => queueRecord(record));
  const sections = [["todo", "To do", todo, "#queue-todo"], ["in-progress", "In progress", inProgress, "#queue-progress"], ["done", "Done in the last 24 hours", done, "#queue-done"]];
  const total = todo.length + inProgress.length + done.length;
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
      const edge = (key === "todo" && index === 0) || (key === "in-progress" && index === rows.length - 1);
      const row = append(body, "tr", null, `queue-row ${placement.moved ? "moved" : ""} ${edge ? "edge" : ""}`.trim());
      row.dataset.item = String(placement.number);
      const item = itemByNumber(placement.number);
      anchorElement(row, "queue", Number(placement.number), null, item?.title || `Issue #${placement.number}`);
      const status = append(row, "td", null);
      status.append(pill(item?.pill || (key === "done" ? "Done" : key === "in-progress" ? "In progress" : "To do")));
      if (edge) append(status, "span", key === "todo" ? "Next to assign" : "Closest to done", "edge-tag");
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
  return matches.at(-1);
}

function renderProposalOpening(thread, parent) {
  const opening = messageList(thread)[0];
  if (!opening) return;
  const row = append(parent, "div", null, "thread-message proposal-opening");
  append(row, "b", opening.author || opening.name || opening.role || "Proposer");
  append(row, "span", opening.text || opening.body || "");
}

function renderProposal(item, origin) {
  const details = node("details", null, "proposal");
  details.open = true;
  anchorElement(details, "proposal", Number(item.number), null, item.title);
  details.dataset.proposedItem = String(item.number);
  const summary = append(details, "summary");
  const summaryText = append(summary, "span", null, "proposal-summary");
  append(summaryText, "b", item.title);
  append(summaryText, "span", `#${item.number} · ${origin}`, "sub");
  summary.append(node("span", "Proposed", "kind-chip new"));
  const currentThread = proposalThread(item.number);
  if (printMode && !messageList(currentThread).length) return details;
  const body = append(details, "div", null, "proposal-body");
  const thread = append(body, "section", null, "proposal-thread");
  renderInlineThread(currentThread, thread);
  if (!messageList(currentThread).length) body.classList.add("empty-proposal-body");
  const reply = append(thread, "textarea", null, "reply");
  reply.placeholder = "Reply in this conversation";
  const replyButton = makeButton("Reply", "button");
  replyButton.addEventListener("click", () => sendThreadReply(currentThread?.id, reply, replyButton, anchorData(details)));
  thread.append(replyButton);
  const decision = append(body, "section", null, "decision-control control-area");
  decision.dataset.decisionIssue = String(item.number);
  const approveRow = append(decision, "div", null, "control-row");
  const approveSelect = milestoneSelect("Approval milestone", item.milestone);
  approveSelect.dataset.approveMilestone = "true";
  approveSelect.disabled = state.config?.readOnly === true;
  approveSelect.title = readOnlyTitle();
  approveRow.append(approveSelect);
  const approve = makeButton("Approve", "button primary");
  approve.disabled = state.config?.readOnly === true;
  approve.title = readOnlyTitle();
  approve.addEventListener("click", () => previewDecision({ action: "approve", issue: Number(item.number), milestone: Number(approveSelect.value) || null }, approve, decision));
  approveRow.append(approve);
  const parkRow = append(decision, "div", null, "control-row");
  const parkSelect = milestoneSelect("Park until milestone or planning", null, true);
  parkSelect.disabled = state.config?.readOnly === true;
  parkSelect.title = readOnlyTitle();
  parkRow.append(parkSelect);
  const park = makeButton("Park until", "button");
  park.disabled = state.config?.readOnly === true;
  park.title = readOnlyTitle();
  park.addEventListener("click", () => previewDecision({ action: "park", issue: Number(item.number), until: parkSelect.value === "planning" ? "planning" : Number(parkSelect.value) || null }, park, decision));
  parkRow.append(park);
  const decline = makeButton("Not for this roadmap", "button");
  decline.disabled = state.config?.readOnly === true;
  decline.title = readOnlyTitle();
  decline.addEventListener("click", () => previewDecision({ action: "decline", issue: Number(item.number) }, decline, decision));
  decision.append(decline);
  for (const action of ["approve", "park", "decline"]) {
    const priorResult = decisionNotices.get(`${item.number}:${action}`);
    if (priorResult?.failed || priorResult?.refreshError) showDecisionResult(decision, priorResult);
  }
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
  proposed.replaceChildren();
  parked.replaceChildren();
  const proposedItems = valuesOf(state.snapshot.proposed).map((value) => typeof value === "object" ? itemByNumber(value.number) || value : itemByNumber(value)).filter(Boolean);
  const parkedItems = valuesOf(state.snapshot.parked).map((value) => {
    const record = typeof value === "object" ? value : { number: value };
    return { ...record, item: itemByNumber(record.number) };
  });
  $("#proposed-tab-count").textContent = String(proposedItems.length);
  if (!proposedItems.length) append(proposed, "p", "No proposed items.", "meta");
  for (const item of proposedItems) {
    const origin = item.parent ? `Added under ${milestoneReference(item.parent)}` : item.milestone ? `Suggested for ${milestoneReference(item.milestone)}` : "Recently added";
    proposed.append(renderProposal(item, origin));
  }
  if (!parkedItems.length) append(parked, "p", "No parked items.", "meta");
  for (const record of parkedItems) {
    const row = append(parked, "div", null, "parked-row");
    const item = record.item;
    anchorElement(row, "proposal", Number(record.number), null, item?.title || `Issue #${record.number}`);
    append(row, "span", item ? `#${item.number} ${item.title}` : `Issue #${record.number}`, "issue-title");
    append(row, "span", `Comes back: ${destinationLabel(record.until)}`);
    const actions = append(row, "span", null, "parked-actions");
    actions.dataset.decisionIssue = String(record.number);
    const bringBack = makeButton("Bring back now", "button");
    bringBack.disabled = state.config?.readOnly === true;
    bringBack.title = readOnlyTitle();
    bringBack.addEventListener("click", () => previewDecision({ action: "bring_back", issue: Number(record.number) }, bringBack, actions));
    actions.append(bringBack);
    const drop = makeButton("Drop it", "button");
    drop.disabled = state.config?.readOnly === true;
    drop.title = readOnlyTitle();
    drop.addEventListener("click", () => previewDecision({ action: "decline", issue: Number(record.number) }, drop, actions));
    actions.append(drop);
    for (const action of ["bring_back", "decline"]) {
      const priorResult = decisionNotices.get(`${record.number}:${action}`);
      if (priorResult?.failed || priorResult?.refreshError) showDecisionResult(actions, priorResult);
    }
  }
}

function itemEntryRow(item, entry) {
  const row = node("div", null, "entry-row");
  anchorElement(row, "entry", Number(item.number), Number(entry.id), entry.text || `Entry ${entry.id}`);
  append(row, "span", entry.id ?? 0, "num");
  const text = append(row, "span", entry.text || "");
  if (entry.blocker) {
    const blocker = typeof entry.blocker === "object" ? entry.blocker.title || entry.blocker.text || entry.blocker.number : entry.blocker;
    const blockerLine = append(text, "span", ` Blocked by ${blocker}`, "sub");
    anchorElement(blockerLine, "blocker", Number(item.number), Number(entry.id), `Blocked by ${blocker}`);
  }
  append(row, "span", entry.stage || "not started", `pill ${statusClass(entry.stage)}`);
  const prs = append(row, "span");
  for (const number of valuesOf(entry.prs)) {
    const pr = valuesOf(state.snapshot.prs).find((candidate) => Number(candidate.number) === Number(number));
    if (prs.childElementCount) prs.append(document.createTextNode(" · "));
    if (pr?.url) prs.append(safeLink(pr.url, `PR #${number}`));
    else prs.append(document.createTextNode(`PR #${number}`));
  }
  const actions = append(row, "span", null, "entry-actions");
  actions.dataset.decisionIssue = String(item.number);
  if (!acknowledged(item.number, entry.id)) {
    const acknowledge = makeButton("Acknowledge", "button");
    acknowledge.addEventListener("click", () => acknowledgeAddition(`entry:${item.number}:${entry.id}`, acknowledge));
    actions.append(acknowledge);
    const reason = append(actions, "input", null, "defer-reason");
    reason.type = "text";
    reason.placeholder = "Reason for deferring";
    reason.setAttribute("aria-label", `Reason for deferring entry ${entry.id}`);
    const defer = makeButton("Defer", "button");
    defer.disabled = state.config?.readOnly === true;
    defer.title = readOnlyTitle();
    defer.addEventListener("click", () => previewDecision({ action: "defer", issue: Number(item.number), reason: reason.value.trim() || null }, defer, actions));
    actions.append(defer);
    const priorResult = decisionNotices.get(`${item.number}:defer`);
    if (priorResult?.failed || priorResult?.refreshError) showDecisionResult(actions, priorResult);
  }
  return row;
}

function renderDrillItems(milestone) {
  const host = $("#drill-items");
  host.replaceChildren();
  const items = valuesOf(state.snapshot.items).filter((item) => Number(item.milestone) === Number(milestone.number));
  $("#drill-item-count").textContent = String(items.length);
  for (const item of items) {
    const row = append(host, "tr", null, "item-row");
    anchorElement(row, "item", Number(item.number), null, item.title);
    const itemCell = append(row, "td");
    const toggle = append(itemCell, "button", `#${item.number} ${item.title}`, "item-toggle");
    toggle.type = "button";
    append(itemCell, "div", item.pill || item.approval || "", "sub");
    const lane = append(row, "td", item.lane || "Not assigned");
    lane.className = "sub";
    const progress = append(row, "td", null);
    progress.append(stageBar(item));
    const stateCell = append(row, "td");
    const blockers = issueRefs(item.blockers).map((number) => `#${number} ${itemName(number)}`).join(" · ");
    if (blockers) anchorElement(detailLine(stateCell, "Blocked by", blockers), "blocker", Number(item.number), null, `Blocked by: ${blockers}`);
    const nextText = noteFor(item.number).next || "No next step recorded.";
    anchorElement(detailLine(stateCell, "Next step", nextText), "next", Number(item.number), null, `Next step: ${nextText}`);
    const entryRow = append(host, "tr", null, "entries-row");
    entryRow.hidden = true;
    const entryCell = append(entryRow, "td");
    entryCell.colSpan = 4;
    const list = append(entryCell, "div");
    const entries = valuesOf(item.entries);
    if (!entries.length) append(list, "p", "No entries recorded.", "meta");
    for (const entry of entries) list.append(itemEntryRow(item, entry));
    toggle.setAttribute("aria-expanded", "false");
    toggle.addEventListener("click", () => {
      entryRow.hidden = !entryRow.hidden;
      toggle.setAttribute("aria-expanded", String(!entryRow.hidden));
    });
  }
}

function renderDrillAttention(milestone) {
  const host = $("#drill-attention");
  host.replaceChildren();
  const itemNumbers = new Set(valuesOf(milestone.items).map(Number));
  const asks = valuesOf(state.snapshot.asks).filter((ask) => ask.awaiting && (Number(ask.issue) === Number(milestone.number) || itemNumbers.has(Number(ask.issue))));
  const items = valuesOf(state.snapshot.items).filter((item) => itemNumbers.has(Number(item.number)) && (["blocker_fix", "blocker-fix"].includes(item.approval) || !acknowledged(item.number)));
  for (const ask of asks) {
    const card = append(host, "div", null, "aside-card");
    append(card, "b", ask.title || "Decision needed");
    append(card, "p", ask.question || "A decision is waiting.");
  }
  for (const item of items) {
    const card = append(host, "div", null, "aside-card");
    append(card, "b", item.title);
    append(card, "p", `#${item.number} · ${item.approval || "New item"}`);
  }
  if (!host.childElementCount) append(host, "p", "No milestone-specific decisions are waiting.", "meta");
}

function renderDrill(milestone) {
  $("#drill-error").hidden = true;
  $("#drill-title").textContent = milestone.title;
  anchorElement($("#drill-title"), "milestone", Number(milestone.number), null, milestone.title);
  $("#drill-kind").textContent = milestone.kind || "Milestone";
  const drillPill = $("#drill-pill");
  drillPill.replaceWith(pill(milestone.pill));
  const newPill = $("#drill-view .drill-heading .pill");
  newPill.id = "drill-pill";
  const link = $("#drill-link");
  if (milestone.url) {
    const safe = safeLink(milestone.url, "Open milestone ↗");
    if (safe instanceof HTMLAnchorElement) {
      link.href = safe.href;
      link.hidden = false;
    } else link.hidden = true;
  } else link.hidden = true;
  const rowHost = $("#drill-rows");
  rowHost.replaceChildren();
    for (const [label, value, style] of milestoneRows(milestone)) {
    const row = labelledRow(label, value, style);
      if (row) {
        const kind = label === "Blocked by" ? "blocker" : label === "Next step" ? "next" : "milestone";
        anchorElement(row, kind, Number(milestone.number), null, `${label}: ${value}`);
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

function showActionPopover(anchorElementNode, heading, renderContent) {
  closeActionPopover();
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
  let top = rect.bottom + 8;
  if (top + currentPopover.offsetHeight > window.innerHeight - 12) top = Math.max(12, rect.top - currentPopover.offsetHeight - 8);
  currentPopover.style.left = `${left}px`;
  currentPopover.style.top = `${top}px`;
  currentPopover.style.width = `${width}px`;
}

function closeActionPopover() {
  const returnFocus = currentPopoverAnchor;
  currentPopover?.remove();
  currentPopover = null;
  currentPopoverAnchor = null;
  if (returnFocus?.isConnected) returnFocus.focus?.({ preventScroll: true });
}

function showNewConversation(element, anchor, text = "", error = "") {
  if (!anchor) return;
  const popover = showActionPopover(element, "Start a conversation", (host) => {
    append(host, "p", `About: ${anchor.label}`, "popover-anchor-label");
    const textarea = append(host, "textarea", null, "reply popover-text");
    textarea.setAttribute("aria-label", "Conversation message");
    textarea.placeholder = "Write a comment";
    textarea.value = text;
    const feedback = append(host, "p", error, "action-error");
    feedback.hidden = !error;
    const actions = append(host, "div", null, "popover-actions");
    const send = makeButton("Send", "button primary");
    send.addEventListener("click", () => createConversation(anchor, textarea, send));
    actions.append(send);
  });
  popover.querySelector("textarea")?.focus({ preventScroll: true });
}

function deliveryStatus(thread, message, index) {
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

function renderInlineThread(thread, host) {
  for (const [index, message] of messageList(thread).entries()) {
    const row = append(host, "div", null, "thread-message");
    append(row, "b", message.author === "operator" ? "You" : message.author || message.name || "Maintainer");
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
      const target = findAnchorElement(anchor);
      return showNewConversation(target, anchor, text, "Your message was not sent yet. Conversations changed, so they have been reloaded.");
    }
    if (!response.ok) return addActionError(control, payload.error || "Your message could not be sent.");
    replaceThreadState(payload);
    await loadState();
    const target = findAnchorElement(anchor);
    const thread = threadRecords().filter((item) => sameAnchor(item.anchor, anchor)).at(-1);
    if (thread) showConversationThread(thread, target || currentPopoverAnchor);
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
      const latest = threadId ? threadRecords().find((item) => item.id === threadId) : null;
      const target = findAnchorElement(latest?.anchor || anchor);
      if (latest) showConversationThread(latest, target, { replyText: text, error: "Your message was not sent yet. Conversations changed, so they have been reloaded." });
      else showNewConversation(target, anchor, text, "Your message was not sent yet. Conversations changed, so they have been reloaded.");
      return;
    }
    if (!response.ok) return addActionError(control, payload.error || "Your reply could not be sent.");
    replaceThreadState(payload);
    await loadState();
    const latest = threadRecords().find((item) => item.id === threadId) || threadRecords().filter((item) => sameAnchor(item.anchor, anchor)).at(-1);
    if (latest) showConversationThread(latest, findAnchorElement(latest.anchor) || $("#conversation-count"));
  } catch (error) {
    addActionError(control, error.message || "Your reply could not be sent.");
  }
}

function showConversationThread(thread, element, { replyText = "", error = "" } = {}) {
  if (!thread || !element) return;
  const popover = showActionPopover(element, thread.anchor?.label || "Conversation", (host) => {
    const messages = append(host, "div", null, "popover-messages");
    renderInlineThread(thread, messages);
    const reply = append(host, "textarea", null, "reply popover-text");
    reply.setAttribute("aria-label", "Reply to conversation");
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
  popover.querySelector("textarea")?.focus({ preventScroll: true });
}

async function retryNotification(threadId, control) {
  try {
    const { response, payload } = await postAction(`/api/threads/${encodeURIComponent(threadId)}/retry`, { revision: threadRevision() });
    if (!response.ok) return addActionError(control, payload.error || "The notification could not be sent again.");
    replaceThreadState(payload);
    await loadState();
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
    closeActionPopover();
    replaceThreadState(payload);
    await loadState();
  } catch (error) {
    addActionError(control, error.message || "The conversation could not be closed.");
  }
}

function focusThread(thread) {
  const anchor = thread.anchor;
  if (anchor?.kind === "queue") selectView("queue");
  else if (anchor?.kind === "proposal") selectView("proposed");
  else if (["milestone", "item", "entry", "blocker", "next"].includes(anchor?.kind)) selectView("map");
  showHome();
  const item = Number.isFinite(Number(anchor?.issue)) ? itemByNumber(anchor.issue) : null;
  if (item && ["item", "entry", "blocker", "next"].includes(anchor?.kind)) {
    const milestone = milestoneByNumber(item.milestone);
    if (milestone) showDrill(milestone.number);
  }
  const target = findAnchorElement(anchor);
  if (target) {
    target.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
    showConversationThread(thread, target);
  }
}

function renderConversations() {
  const open = threadRecords().filter(threadIsOpen);
  const host = $("#conversation-list");
  host.replaceChildren();
  if (!open.length) append(host, "p", "No open conversations.", "meta");
  for (const thread of open) {
    const row = append(host, "div", null, "conversation-menu-row");
    append(row, "span", `${thread.anchor?.label || "Conversation"} · ${messageList(thread).length} messages`);
    const openButton = makeButton("Open on the item", "text-button");
    openButton.addEventListener("click", () => {
      $("#conversations-panel").hidden = true;
      $("#conversation-count").setAttribute("aria-expanded", "false");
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
    replaceThreadState(payload);
    await loadState();
  } catch (error) {
    addActionError(control, error.message || "Conversations could not be closed.");
  }
}

async function acknowledgeAddition(id, control) {
  clearActionErrors(control.parentElement);
  try {
    const { response, payload } = await postAction("/api/acks", { id });
    if (!response.ok) return addActionError(control, payload.error || "The addition could not be acknowledged.");
    await loadState();
  } catch (error) {
    addActionError(control, error.message || "The addition could not be acknowledged.");
  }
}

async function acknowledgeAll(control) {
  clearActionErrors(control.parentElement);
  try {
    const { response, payload } = await postAction("/api/acks/all", {});
    if (!response.ok) return addActionError(control, payload.error || "The additions could not be acknowledged.");
    await loadState();
  } catch (error) {
    addActionError(control, error.message || "The additions could not be acknowledged.");
  }
}

const decisionNotices = new Map();

function showDecisionResult(area, body) {
  const result = append(area, "div", null, "decision-result");
  const groups = [
    ["Done", body.done || []],
    ["Failed", body.failed ? [`${body.failed.action} ${body.failed.reason}`] : []],
    ["Not attempted", body.remaining || []],
  ];
  for (const [label, lines] of groups) {
    if (!lines.length) continue;
    append(result, "b", label);
    const list = append(result, "ul");
    for (const line of lines) append(list, "li", line);
  }
  if (body.refreshError) append(result, "p", body.refreshError, "action-error");
  return result;
}

async function previewDecision(request, control, area) {
  clearActionErrors(area);
  area.querySelectorAll(".decision-preview, .decision-result").forEach((item) => item.remove());
  if (state.config?.readOnly === true) return addActionError(control, readOnlyTitle());
  if (request.action === "approve" && !request.milestone) return addActionError(control, "Choose a milestone before approving this proposal.");
  if (request.action === "park" && !request.until) return addActionError(control, "Choose a milestone or the next planning before parking this proposal.");
  if (request.action === "defer" && !request.reason) return addActionError(control, "Enter a reason before deferring this addition.");
  try {
    const { response, payload } = await postAction("/api/decisions", request);
    if (!response.ok) return addActionError(control, payload.error || "The decision preview could not be prepared.");
    const preview = append(area, "div", null, "decision-preview");
    append(preview, "b", "This will change on GitHub:");
    const list = append(preview, "ul");
    for (const line of valuesOf(payload.preview)) append(list, "li", line);
    const actions = append(preview, "div", null, "preview-actions");
    const confirm = makeButton("Confirm", "button primary");
    const cancel = makeButton("Cancel", "button");
    cancel.addEventListener("click", () => preview.remove());
    confirm.addEventListener("click", async () => {
      confirm.disabled = true;
      cancel.disabled = true;
      try {
        const result = await postAction("/api/decisions", { ...request, confirm: true });
        if (!result.response.ok && !result.payload.done?.length) {
          confirm.disabled = false;
          cancel.disabled = false;
          return addActionError(control, result.payload.error || "The confirmed decision could not be completed.");
        }
        const key = `${request.issue}:${request.action}`;
        decisionNotices.set(key, result.payload);
        preview.remove();
        const resultArea = document.querySelector(`[data-decision-issue="${request.issue}"]`) || area;
        if (result.payload.failed || result.payload.refreshError) showDecisionResult(resultArea, result.payload);
        if (!result.payload.failed) await loadState();
      } catch (error) {
        confirm.disabled = false;
        cancel.disabled = false;
        addActionError(control, error.message || "The confirmed decision could not be completed.");
      }
    });
    actions.append(confirm, cancel);
  } catch (error) {
    addActionError(control, error.message || "The decision preview could not be prepared.");
  }
}

function decorateConversationBadges() {
  document.querySelectorAll(".conversation-marker").forEach((marker) => marker.remove());
  if (printMode) return;
  for (const element of document.querySelectorAll("[data-anchor]")) {
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) continue;
    const thread = threadRecords().filter((item) => threadIsOpen(item) && sameAnchor(item.anchor, anchorData(element))).at(-1);
    if (!thread) continue;
    const badge = makeButton(String(messageList(thread).length), `conversation-marker ${thread.state === "answered" ? "answered" : ""}`.trim());
    badge.setAttribute("aria-label", `Open conversation with ${messageList(thread).length} messages`);
    badge.title = `${messageList(thread).length} messages`;
    badge.style.left = `${Math.max(4, Math.min(rect.right - 23, window.innerWidth - 30))}px`;
    badge.style.top = `${Math.max(4, rect.top + 4)}px`;
    badge.anchorTarget = element;
    badge.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      showConversationThread(thread, element);
    });
    document.body.append(badge);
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
  for (const badge of document.querySelectorAll(".conversation-marker")) {
    const element = badge.anchorTarget;
    if (!element?.isConnected) {
      badge.remove();
      continue;
    }
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) {
      badge.hidden = true;
      continue;
    }
    badge.hidden = false;
    badge.style.left = `${Math.max(4, Math.min(rect.right - 23, window.innerWidth - 30))}px`;
    badge.style.top = `${Math.max(4, rect.top + 4)}px`;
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
    else if (!$("#conversations-panel").hidden) {
      $("#conversations-panel").hidden = true;
      $("#conversation-count").setAttribute("aria-expanded", "false");
    }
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
  const panel = $("#conversations-panel");
  panel.hidden = !panel.hidden;
  $("#conversation-count").setAttribute("aria-expanded", String(!panel.hidden));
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
  $("#project-name").textContent = state.snapshot.project || state.config?.name || "Roadmap";
  $("#snapshot-time").textContent = `Snapshot · ${formatTime(state.snapshot.takenAt)}`;
  const threads = threadRecords().filter(threadIsOpen).length;
  $("#conversation-count").textContent = `Conversations · ${threads} open`;
  renderConversations();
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
  progress.textContent = briefing.progress || "No progress summary has been written.";
  anchorElement(progress, "briefing", null, null, "Progress");
  const focus = $("#briefing-focus");
  focus.textContent = briefing.focus || "No current focus has been written.";
  anchorElement(focus, "briefing", null, null, "Focus");
  const scope = $("#briefing-scope");
  scope.textContent = briefing.scope || "No scope changes have been written.";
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

function render() {
  sectionErrors = 0;
  $("#app").dataset.sectionErrors = "0";
  renderSection("header", ".top", renderHeader);
  renderSection("briefing", "#briefing-error", renderBriefing);
  renderSection("attention", "#attention-cards", renderAttention);
  renderSection("watch list", "#watch-list", renderWatch);
  renderSection("lanes", "#lanes-block", renderLanes);
  renderSection("map", "#map-view", renderMap);
  renderSection("queue", "#queue-view", renderQueue);
  renderSection("proposed", "#proposed-view", renderProposed);
  $("#app").dataset.ready = "true";
  if (printMode) {
    $("#home-view").hidden = false;
    $("#drill-view").hidden = true;
    for (const name of ["map", "queue", "proposed"]) $(`#${name}-view`).hidden = false;
    if (sectionErrors === 0) document.title = "Ready Room roadmap";
  } else if (selectedMilestone !== null) showDrill(selectedMilestone);
  else selectView(selectedView);
  if (!printMode) {
    syncAnchorTabStops();
    decorateConversationBadges();
  }
}

async function loadState() {
  const response = await fetch("/api/state", { headers: { Accept: "application/json" } });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `Could not load roadmap state (${response.status}).`);
  state = payload;
  $("#load-error").hidden = true;
  render();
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
