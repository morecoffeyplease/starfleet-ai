import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { inflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { resolveBrowser } from "../lib/pdf.mjs";
import { startServer } from "../lib/server.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const fixture = path.join(here, "fixtures");
const browserCandidates = [process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE, chromium.executablePath(), resolveBrowser()?.path].filter(Boolean);
const browserExecutable = browserCandidates.find((candidate) => fs.existsSync(candidate));
if (!browserExecutable) {
  console.log("SKIP browser checks, including real PDF export: Chromium is unavailable; set PLAYWRIGHT_CHROMIUM_EXECUTABLE or install Playwright Chromium.");
  process.exit(0);
}
const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-browser-"));
const sourceNames = ["config", "snapshot", "briefing", "notes", "queue", "acks", "threads"];
let app;
let emptyApp;
let browser;

function makeState(name) {
  const directory = path.join(root, name);
  fs.mkdirSync(directory, { recursive: true });
  for (const item of sourceNames) {
    const destination = path.join(directory, item === "config" ? "config.json" : item === "snapshot" ? "snapshot.json" : `${item}.json`);
    fs.copyFileSync(path.join(fixture, `page.${item}.json`), destination);
  }
  return directory;
}

function makeRealSnapshotState(name) {
  const directory = path.join(root, name);
  fs.mkdirSync(directory, { recursive: true });
  fs.copyFileSync(path.join(fixture, "trailhead.snapshot.json"), path.join(directory, "snapshot.json"));
  fs.copyFileSync(path.join(fixture, "trailhead.config.json"), path.join(directory, "config.json"));
  return directory;
}

function check(condition, message) {
  assert.ok(condition, message);
  console.log(`PASS ${message}`);
}

function readPdfPages(file) {
  const source = fs.readFileSync(file).toString("latin1");
  const objects = new Map();
  const starts = [...source.matchAll(/(?:^|\n)(\d+)\s+\d+\s+obj\b/g)];
  for (const start of starts) {
    const objectStart = start.index + start[0].lastIndexOf(start[1]);
    const bodyStart = objectStart + start[0].slice(start[0].lastIndexOf(start[1])).length;
    const end = source.indexOf("endobj", bodyStart);
    if (end >= 0) objects.set(Number(start[1]), source.slice(bodyStart, end));
  }
  const root = source.match(/\/Root\s+(\d+)\s+\d+\s+R/);
  assert.ok(root, "the PDF catalog is present");
  const pages = [];
  const readPageTree = (number, inheritedBox = null) => {
    const body = objects.get(Number(number));
    assert.ok(body, `PDF object ${number} is present`);
    const boxMatch = body.match(/\/MediaBox\s*\[\s*(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s*\]/);
    const box = boxMatch ? boxMatch.slice(1).map(Number) : inheritedBox;
    if (/\/Type\s*\/Page\b/.test(body)) {
      const contentMatch = body.match(/\/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)/);
      const contentRefs = contentMatch ? [...contentMatch[1].matchAll(/(\d+)\s+\d+\s+R/g)].map((match) => Number(match[1])) : [];
      const hasText = contentRefs.some((contentNumber) => {
        const content = objects.get(contentNumber);
        if (!content) return false;
        const streamStart = content.indexOf("stream");
        const streamEnd = content.lastIndexOf("endstream");
        if (streamStart < 0 || streamEnd < streamStart) return false;
        let start = streamStart + "stream".length;
        if (content[start] === "\r") start += 1;
        if (content[start] === "\n") start += 1;
        let end = streamEnd;
        if (content[end - 1] === "\n") end -= 1;
        if (content[end - 1] === "\r") end -= 1;
        const bytes = Buffer.from(content.slice(start, end), "latin1");
        const decoded = /\/FlateDecode\b/.test(content.slice(0, streamStart)) ? inflateSync(bytes).toString("latin1") : bytes.toString("latin1");
        return /\b(?:Tj|TJ)\b/.test(decoded);
      });
      assert.ok(box, `PDF page object ${number} has a media box`);
      pages.push({ width: box[2] - box[0], height: box[3] - box[1], hasText });
      return;
    }
    const kids = body.match(/\/Kids\s*\[([^\]]*)\]/);
    if (kids) {
      for (const child of kids[1].matchAll(/(\d+)\s+\d+\s+R/g)) readPageTree(Number(child[1]), box);
    }
  };
  const catalog = objects.get(Number(root[1]));
  const pageTree = catalog?.match(/\/Pages\s+(\d+)\s+\d+\s+R/);
  assert.ok(pageTree, "the PDF page tree is present");
  readPageTree(Number(pageTree[1]));
  return pages;
}

async function assertCommentComposer(page, target, label, expectedView) {
  assert.equal(await target.count(), 1, `${label} test target is unique`);
  await target.click();
  const composer = page.getByRole("dialog", { name: "Start a conversation" });
  await composer.waitFor({ state: "visible" });
  assert.equal(await page.locator("#drill-view").isVisible(), false, `${label} does not open the drill-in`);
  assert.equal(await page.locator(expectedView).isVisible(), true, `${label} leaves the current view selected`);
  assert.equal(await page.locator("#conversations-panel").isVisible(), false, "the conversations panel does not cover the comment target");
  await page.keyboard.press("Escape");
  await composer.waitFor({ state: "detached" });
  check(true, `${label} opens a composer without changing views`);
}

async function pushAcknowledgementState(page, context, app, id) {
  const stateReload = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.origin === app.origin && url.pathname === "/api/state" && response.request().method() === "GET";
  }).then((response) => ({ response }), (error) => ({ error }));
  const pushPage = await context.newPage();
  try {
    await pushPage.goto(app.url);
    await pushPage.locator('#app[data-ready="true"]').waitFor();
    const status = await pushPage.evaluate(async (acknowledgementId) => {
      const response = await fetch("/api/acks", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ id: acknowledgementId }),
      });
      return response.status;
    }, id);
    assert.equal(status, 200, `the server accepts acknowledgement ${id}`);
    const reload = await stateReload;
    if (reload.error) throw reload.error;
    assert.equal(reload.response.status(), 200, "the connected page reloads after the server pushes state");
  } finally {
    await pushPage.close();
  }
}

async function discoverTextEntryElements(page) {
  return page.evaluate(() => {
    const isTextEntry = (element) =>
      element instanceof HTMLTextAreaElement ||
      (element instanceof HTMLInputElement && ["text", "search", "url", "tel", "email", "password"].includes(element.type)) ||
      element.isContentEditable;
    return [...document.querySelectorAll("input, textarea, [contenteditable]")]
      .filter(isTextEntry)
      .map((element) => ({
        key: element.dataset.uiStateKey || "",
        visible: element.isConnected && element.getClientRects().length > 0 && getComputedStyle(element).visibility !== "hidden",
      }));
  });
}

async function textEntryValue(page, key) {
  const field = page.locator(`[data-ui-state-key=${JSON.stringify(key)}]`);
  assert.equal(await field.count(), 1, `text entry key ${key} identifies one field`);
  return field.evaluate((element) => element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement ? element.value : element.textContent || "");
}

async function exerciseVisibleTextEntries(page, context, app, surface, drafts, exercised, surfaceCounts) {
  const fields = await discoverTextEntryElements(page);
  const keys = new Set();
  for (const field of fields) {
    assert.ok(field.key, `every text entry element has a stable key while walking ${surface}`);
    assert.equal(keys.has(field.key), false, `text entry key ${field.key} is unique while walking ${surface}`);
    keys.add(field.key);
  }
  const visibleFields = fields.filter((field) => field.visible);
  surfaceCounts.set(surface, visibleFields.length);
  for (const field of visibleFields) {
    if (exercised.has(field.key)) continue;
    const locator = page.locator(`[data-ui-state-key=${JSON.stringify(field.key)}]`);
    assert.equal(await locator.count(), 1);
    const value = `Saved draft ${drafts.size + 1} while walking ${surface}.`;
    await locator.fill(value);
    drafts.set(field.key, value);
    await pushAcknowledgementState(page, context, app, "item:4002");
    assert.equal(await page.locator("#refresh-notice").isVisible(), true, `${surface} shows the update bar for ${field.key}`);
    for (const [key, text] of drafts)
      assert.equal(await textEntryValue(page, key), text, `the draft in ${key} survives the pushed update while walking ${surface}`);
    await page.getByRole("button", { name: "Refresh", exact: true }).click();
    assert.equal(await page.locator("#refresh-notice").isVisible(), false);
    for (const [key, text] of drafts)
      assert.equal(await textEntryValue(page, key), text, `the draft in ${key} survives Refresh while walking ${surface}`);
    await locator.fill("");
    await locator.evaluate((element) => element.blur());
    drafts.delete(field.key);
    exercised.add(field.key);
  }
}

async function ensureEntriesOpen(itemRow) {
  const entryRow = itemRow.locator("xpath=following-sibling::tr[1]").locator(".entry-row").first();
  if (!(await entryRow.isVisible())) await itemRow.locator(".item-toggle").click();
  assert.equal(await entryRow.isVisible(), true, "the item's entries row is open");
  assert.equal(await itemRow.locator(".item-toggle").getAttribute("aria-expanded"), "true");
  return entryRow;
}

try {
  const stateDirectory = makeState("trailhead");
  const snapshotPath = path.join(stateDirectory, "snapshot.json");
  const snapshot = JSON.parse(fs.readFileSync(snapshotPath, "utf8"));
  snapshot.items.find((item) => Number(item.number) === 4001).milestone = null;
  fs.writeFileSync(snapshotPath, JSON.stringify(snapshot, null, 2) + "\n");
  const commandCalls = [];
  const decisionPosts = [];
  app = await startServer({
    stateDirectory,
    projectName: "trailhead",
    port: 0,
    run: async (command, args, options) => {
      commandCalls.push({ command, args, options });
      if (args[0] === "api" && args[1]?.match(/\/issues\/(\d+)$/)) {
        const number = Number(args[1].match(/\/issues\/(\d+)$/)[1]);
        return { status: 0, stdout: JSON.stringify({ id: number + 10000, number }) };
      }
      return { status: 0, stdout: "{}" };
    },
  });
  browser = await chromium.launch({
    headless: true,
    executablePath: browserExecutable,
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const errors = [];
  const requests = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (request) => requests.push(request.url()));
  page.on("request", (request) => {
    if (request.url().endsWith("/api/decisions") && request.method() === "POST") {
      try { decisionPosts.push(request.postDataJSON()); }
      catch {}
    }
  });
  const eventStreamConnected = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/events");
  await page.goto(app.url);
  await page.locator('#app[data-ready="true"]').waitFor();
  await eventStreamConnected;
  assert.equal(await page.locator("#app").getAttribute("data-section-errors"), "0");
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);
  check(true, "every page section draws without a section error");

  const columns = await page.locator(".gate-card").evaluateAll((cards) => cards.map((card) => Number(card.dataset.column)));
  assert.deepEqual(columns, [0, 1, 2, 3, 4]);
  assert.equal(await page.locator(".gate-card").count(), 5);
  check(true, "five gate cards follow their snapshot columns");

  const gateTops = await page.locator(".gate-card").evaluateAll((cards) => cards.map((card) => card.getBoundingClientRect().top));
  assert.ok(gateTops.every((top) => Math.abs(top - gateTops[0]) < 1));
  check(true, "all five gate cards share the same top edge");

  const cardRects = await page.locator(".gate-card, .milestone-bar").evaluateAll((cards) => cards.map((card) => {
    const box = card.getBoundingClientRect();
    return { left: box.left, right: box.right, top: box.top, bottom: box.bottom };
  }));
  const cardsOverlap = cardRects.some((a, index) => cardRects.slice(index + 1).some((b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top));
  assert.equal(cardsOverlap, false);
  check(true, "no gate card or milestone bar overlaps another card");

  const titledCards = await page.locator(".gate-card, .milestone-bar").evaluateAll((cards) => cards.every((card) => card.querySelector("h3")?.textContent.trim()));
  assert.equal(titledCards, true);
  check(true, "every gate card and milestone bar has a title");

  const mapLaneNames = await page.locator(".lane-label b").allTextContents();
  assert.deepEqual(mapLaneNames, ["Main path", "Route guide", "Volunteer planning", "Stretch ideas"]);
  assert.equal(await page.locator(".column-label").count(), 0);
  check(true, "goal lanes use their own names and do not show column labels");

  const laneFits = await page.locator(".lane-band").evaluateAll((bands) => bands.every((band) => {
    const cards = [...document.querySelectorAll(".gate-card, .milestone-bar")].filter((card) => card.dataset.lane === band.dataset.lane);
    const tallest = Math.max(...cards.map((card) => card.getBoundingClientRect().height));
    return band.getBoundingClientRect().height - tallest <= 60;
  }));
  assert.equal(laneFits, true);
  check(true, "each lane band fits its tallest card with the intended padding");

  const bars = await page.locator(".milestone-bar").evaluateAll((cards) => cards.map((card) => ({ milestone: card.dataset.milestone, span: card.dataset.span })));
  assert.deepEqual(bars, [
    { milestone: "110", span: "0,2" },
    { milestone: "111", span: "2,3" },
    { milestone: "120", span: "1,4" },
  ]);
  assert.equal(await page.locator('#map-canvas g.holding-chain[data-from="100"][data-to="101"] path.wire.holding').count(), 1);
  assert.equal(await page.locator('#map-canvas g.holding-chain[data-from="100"][data-to="101"]').getAttribute("aria-label"), "holding the chain");
  check(true, "workstream and stretch bars use their spans, with the amber chain arrow");

  const amberPath = await page.locator('#map-canvas g.holding-chain[data-from="100"][data-to="101"] path.wire.holding').getAttribute("d");
  const line = amberPath.match(/^M ([\d.]+) ([\d.]+) L ([\d.]+) ([\d.]+)$/);
  assert.ok(line);
  assert.equal(Number(line[2]), Number(line[4]));
  const gateEdges = await page.locator('.gate-card[data-milestone="100"], .gate-card[data-milestone="101"]').evaluateAll((cards) => {
    const canvas = document.querySelector("#map-canvas").getBoundingClientRect();
    return cards.map((card) => {
      const box = card.getBoundingClientRect();
      return { left: box.left - canvas.left, right: box.right - canvas.left };
    });
  });
  assert.equal(Number(line[1]), gateEdges[0].right);
  assert.equal(Number(line[3]), gateEdges[1].left);
  check(true, "the amber dependency arrow is a straight line between gate edges");

  const holdingLabel = await page.locator('#map-canvas g.holding-chain[data-from="100"][data-to="101"] .wire-label').evaluate((label) => {
    const box = label.getBoundingClientRect();
    const canvas = document.querySelector("#map-canvas").getBoundingClientRect();
    const cards = [...document.querySelectorAll(".gate-card, .milestone-bar")].map((card) => card.getBoundingClientRect());
    const overlap = cards.some((card) => box.left < card.right && box.right > card.left && box.top < card.bottom && box.bottom > card.top);
    return { inside: box.left >= canvas.left && box.right <= canvas.right && box.top >= canvas.top && box.bottom <= canvas.bottom, overlap };
  });
  assert.equal(holdingLabel.inside, true);
  assert.equal(holdingLabel.overlap, false);
  check(true, "the holding label stays inside the canvas and clear of every card");

  assert.equal(await page.locator("#map-title").textContent(), "Trailhead delivery map");
  const idleLaneWatch = page.locator("#watch-list .watch-card").filter({ has: page.locator(".watch-kind", { hasText: "Idle lane" }) });
  assert.equal(await idleLaneWatch.locator(".watch-lane").count(), 1);
  assert.equal(await idleLaneWatch.locator(".watch-lane").textContent(), "Trail crew");
  assert.equal(await page.locator('.milestone-bar[data-milestone="120"] .map-label-row').filter({ hasText: "Blocked by" }).count(), 0);
  assert.equal(await page.getByText("No blocker recorded.").count(), 0);
  const externalUrls = requests.filter((url) => new URL(url).origin !== app.origin);
  assert.deepEqual(externalUrls, []);
  check(true, "snapshot text is rendered as text and page requests stay on the local server");

  await page.locator('.tab[data-view="queue"]').click();
  assert.equal(await page.locator('#queue-todo [data-item]').count(), 1);
  assert.equal(await page.locator('#queue-progress [data-item]').count(), 8);
  assert.equal(await page.locator('#queue-done [data-item]').count(), 3);
  assert.equal(await page.locator("#queue-view table.queue-table").count(), 1);
  assert.equal(await page.locator("#queue-view .edge-tag").count(), 2);
  assert.equal(await page.locator("#queue-view .queue-row.edge").count(), 2);
  assert.equal(await page.locator('#queue-progress [data-item="1003"].moved').count(), 1);
  assert.equal(await page.locator('#queue-progress [data-item="1004"] .kind-chip.new').count(), 1);
  assert.equal(await page.locator('#queue-todo [data-item="1001"] .edge-tag').textContent(), "Next to assign");
  assert.equal(await page.locator('#queue-progress [data-item="2003"] .edge-tag').textContent(), "Closest to done");
  assert.equal(await page.locator('#queue-progress [data-item="1002"]').getByText("<img src=x onerror=alert(1)>").count(), 1);
  assert.equal(await page.locator("img").count(), 0);
  check(true, "Queue has all three row groups, placement details, edge tags, and escaped snapshot text");
  const todoStatuses = await page.locator("#queue-todo .queue-row .pill").allTextContents();
  assert.ok(todoStatuses.every((status) => ["To do", "Blocked"].includes(status.trim())));
  check(true, "To do rows have no open stage status");
  assert.equal(await page.locator("#queue-done .queue-row.edge").count(), 0);
  check(true, "completed queue rows do not receive an edge highlight");

  await page.locator('.tab[data-view="proposed"]').click();
  assert.equal(await page.locator("#proposed-items [data-proposed-item]").count(), 3);
  assert.equal(await page.locator("#parked-items .parked-row").count(), 2);
  assert.equal(await page.locator('#proposed-view button[disabled][title="Available in a later version"]').count(), 0);
  assert.match(await page.locator('#proposed-items [data-proposed-item="4001"]').textContent(), /Added under Complete the trail \(#104\)/);
  const returningParkedItem = page.locator("#parked-items .parked-row").filter({ hasText: "Explore a quiet rest stop" });
  assert.equal(await returningParkedItem.count(), 1);
  assert.match(await returningParkedItem.textContent(), /Waiting for: Complete the trail/);
  check(true, "Proposed lists three proposals and two parked items with their milestone waiting points");
  const proposal = page.locator('#proposed-items [data-proposed-item="4001"]');
  assert.equal(await proposal.count(), 1);
  assert.equal(await proposal.locator(".proposal-thread").isVisible(), true);
  assert.match(await proposal.locator(".proposal-thread").textContent(), /Could we offer a printed route card for visitors\?/);
  const proposalMessageLabels = await proposal.locator(".proposal-thread .thread-message b").allTextContents();
  assert.deepEqual(proposalMessageLabels, ["You", "You"]);
  for (const label of ["Approve", "Park until", "Not for this roadmap", "Bring back now", "Drop it", "Defer it"])
    assert.equal(await proposal.getByRole("button", { name: label, exact: true }).count(), 0, `${label} is not a proposal control`);
  assert.equal(await proposal.locator("select").count(), 0);
  assert.equal(await proposal.locator("textarea:not([disabled])").count(), 1);
  check(true, "a proposal keeps its full conversation and reply box open without decision controls");
  const emptyProposal = page.locator('#proposed-items [data-proposed-item="4002"]');
  assert.equal(await emptyProposal.count(), 1);
  const emptyMessage = emptyProposal.getByText("No message yet. Write the first one.", { exact: true });
  assert.equal(await emptyMessage.count(), 1);
  assert.equal(await emptyProposal.locator("textarea:not([disabled])").count(), 1);
  assert.equal(await emptyProposal.evaluate((card) => Boolean(card.querySelector(".proposal-thread .meta")?.compareDocumentPosition(card.querySelector(".proposal-thread textarea")) & Node.DOCUMENT_POSITION_FOLLOWING)), true);
  check(true, "a proposal without messages invites the first comment above its reply box");
  const replyText = "The card should include the water stop and distance.";
  const proposalReply = proposal.locator(".proposal-thread textarea");
  assert.equal(await proposalReply.count(), 1);
  await proposalReply.fill(replyText);
  assert.equal(await page.locator("#attention-cards .attention-card").filter({ hasText: "4 new items need a look" }).count(), 1);
  await pushAcknowledgementState(page, context, app, "item:4002");
  assert.equal(await page.locator("#refresh-notice").isVisible(), true);
  assert.equal(await page.locator("#refresh-notice").getByText("Roadmap updated.", { exact: true }).count(), 1);
  assert.equal(await page.locator("#attention-cards .attention-card").filter({ hasText: "4 new items need a look" }).count(), 1);
  assert.equal(await proposalReply.inputValue(), replyText);
  assert.equal(await page.locator("#proposed-view").isVisible(), true);
  assert.equal(await page.locator('.tab[data-view="proposed"]').getAttribute("aria-selected"), "true");
  const refreshButton = page.getByRole("button", { name: "Refresh", exact: true });
  assert.equal(await refreshButton.count(), 1);
  await refreshButton.click();
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);
  assert.equal(await page.locator("#attention-cards .attention-card").filter({ hasText: "3 new items need a look" }).count(), 1);
  assert.equal(await proposalReply.inputValue(), replyText);
  check(true, "a held update waits while a reply is being written, then Refresh applies it and keeps the draft");
  const proposalReplyButton = proposal.locator(".proposal-thread").getByRole("button", { name: "Reply", exact: true });
  assert.equal(await proposalReplyButton.count(), 1);
  const proposalReplyResponse = page.waitForResponse((response) => /\/api\/threads\/[a-f0-9]+\/messages$/.test(new URL(response.url()).pathname) && response.request().method() === "POST");
  await proposalReplyButton.click();
  assert.equal((await proposalReplyResponse).status(), 200);
  const proposalConversation = page.getByRole("dialog", { name: "Printed route card" });
  await proposalConversation.waitFor({ state: "visible" });
  assert.equal(await page.getByRole("dialog").count(), 1);
  await proposalConversation.getByText(replyText, { exact: true }).waitFor({ state: "visible" });
  assert.equal(await proposalConversation.getByRole("textbox", { name: "Reply to conversation" }).inputValue(), "");
  assert.deepEqual(await proposal.locator(".proposal-thread .thread-message b").allTextContents(), ["You", "You", "You"]);
  await proposalConversation.getByRole("button", { name: "Hide this panel", exact: true }).click();
  await proposalConversation.waitFor({ state: "detached" });
  assert.equal(await page.getByRole("dialog").count(), 0);
  await pushAcknowledgementState(page, context, app, "entry:1005:4");
  assert.equal(await page.getByRole("dialog").count(), 0);
  check(true, "replying adds an operator message labeled You");
  const parkedItem = page.locator("#parked-items .parked-row").filter({ hasText: "Explore a quiet rest stop" });
  assert.equal(await parkedItem.count(), 1);
  assert.match(await parkedItem.textContent(), /Waiting for: Complete the trail/);
  const parkedComment = parkedItem.getByRole("button", { name: "Comment", exact: true });
  assert.equal(await parkedComment.count(), 1);
  await parkedComment.click();
  const parkedComposer = page.getByRole("dialog", { name: "Start a conversation" });
  await parkedComposer.waitFor({ state: "visible" });
  await parkedComposer.locator("textarea").fill("Check the rest stop distance.");
  const parkedSend = parkedComposer.getByRole("button", { name: "Send", exact: true });
  assert.equal(await parkedSend.count(), 1);
  await parkedSend.click();
  const parkedConversation = page.getByRole("dialog", { name: "Explore a quiet rest stop" });
  await parkedConversation.waitFor({ state: "visible" });
  assert.equal(await page.getByRole("dialog").count(), 1);
  assert.equal(await page.getByRole("dialog").first().getAttribute("aria-label"), "Explore a quiet rest stop");
  await parkedConversation.getByText("Check the rest stop distance.", { exact: true }).waitFor({ state: "visible" });
  assert.deepEqual(await parkedConversation.locator(".thread-message b").allTextContents(), ["You"]);
  await parkedConversation.getByRole("button", { name: "Close conversation", exact: true }).click();
  await page.locator("#conversation-count").filter({ hasText: "2 open" }).waitFor({ state: "visible" });
  assert.equal(await page.getByRole("dialog").count(), 0);
  await pushAcknowledgementState(page, context, app, "entry:5001:1");
  assert.equal(await page.getByRole("dialog").count(), 0);
  await parkedItem.getByRole("button", { name: "Comment", exact: true }).click();
  const reopenedParkedConversation = page.getByRole("dialog", { name: "Explore a quiet rest stop" });
  await reopenedParkedConversation.waitFor({ state: "visible" });
  await reopenedParkedConversation.getByRole("button", { name: "Hide this panel", exact: true }).click();
  await reopenedParkedConversation.waitFor({ state: "detached" });
  assert.equal(await page.getByRole("dialog").count(), 0);
  await pushAcknowledgementState(page, context, app, "entry:5002:1");
  assert.equal(await page.getByRole("dialog").count(), 0);
  check(true, "a parked row opens its thread and labels the operator's comment You");
  const badgeVisibility = await page.evaluate(() => {
    const target = document.querySelector('#proposed-items [data-proposed-item="4001"]');
    const badge = [...document.querySelectorAll(".conversation-marker")].find((item) => item.anchorTarget === target);
    if (!target || !badge) return { found: false };
    const parent = target.parentElement;
    const area = document.createElement("div");
    const originalStyle = target.getAttribute("style");
    area.style.cssText = "position:fixed;z-index:1;top:0;left:12px;width:320px;height:34px;overflow:auto";
    parent.insertBefore(area, target);
    area.append(target);
    const refresh = () => window.dispatchEvent(new Event("scroll"));
    refresh();
    const hiddenUnderHeader = badge.hidden;
    area.style.top = "80px";
    refresh();
    const visibleInsideArea = !badge.hidden && Number.parseFloat(badge.style.top) >= 80;
    target.style.transform = "translateY(100px)";
    refresh();
    const hiddenOutsideArea = badge.hidden;
    if (originalStyle === null) target.removeAttribute("style");
    else target.setAttribute("style", originalStyle);
    parent.insertBefore(target, area);
    area.remove();
    refresh();
    return { found: true, hiddenUnderHeader, visibleInsideArea, hiddenOutsideArea };
  });
  assert.deepEqual(badgeVisibility, { found: true, hiddenUnderHeader: true, visibleInsideArea: true, hiddenOutsideArea: true });
  check(true, "conversation badges stay below the sticky header and inside their scrolling area");

  await page.locator('.tab[data-view="map"]').click();
  await page.locator('#map-view .gate-card[data-milestone="100"]').click({ position: { x: 40, y: 12 } });
  assert.equal(await page.locator("#drill-view").isVisible(), true);
  assert.equal(await page.locator("#drill-items .item-row").count() > 0, true);
  await page.locator("#back-to-map").click();
  assert.equal(await page.locator("#map-view").isVisible(), true);
  check(true, "milestone drill-in opens and returns to the map");

  await page.locator("#comment-mode").click();
  assert.equal(await page.locator("#comment-mode-bar").isVisible(), true);
  await page.locator("#finish-comment-mode").click();
  assert.equal(await page.locator("#comment-mode-bar").isVisible(), false);
  await pushAcknowledgementState(page, context, app, "entry:2001:2");
  assert.equal(await page.locator("#comment-mode-bar").isVisible(), false);
  assert.equal(await page.locator("#app").evaluate((element) => element.classList.contains("comment-mode")), false);
  check(true, "Done leaves comment mode closed after a pushed state update");
  await page.locator("#comment-mode").click();
  await page.locator("#conversation-count").filter({ hasText: "2 open" }).waitFor({ state: "visible" });
  const milestoneCard = page.locator('#map-view .gate-card[data-milestone="100"]');
  assert.equal(await milestoneCard.count(), 1);
  const milestoneCardSize = await milestoneCard.evaluate((card) => ({ width: card.offsetWidth, height: card.offsetHeight }));
  await milestoneCard.click({ position: { x: milestoneCardSize.width / 2, y: milestoneCardSize.height / 2 } });
  const innerRowComposer = page.getByRole("dialog", { name: "Start a conversation" });
  await innerRowComposer.waitFor({ state: "visible" });
  assert.match(await innerRowComposer.locator(".popover-anchor-label").textContent(), /^About: Blocked by:/);
  assert.equal(await page.locator("#drill-view").isVisible(), false);
  await innerRowComposer.getByRole("button", { name: "Hide this panel" }).click();
  await innerRowComposer.waitFor({ state: "detached" });
  await page.locator("#conversation-count").filter({ hasText: "2 open" }).waitFor({ state: "visible" });

  await milestoneCard.click({ position: { x: 40, y: 12 } });
  const milestoneComposer = page.getByRole("dialog", { name: "Start a conversation" });
  await milestoneComposer.waitFor({ state: "visible" });
  assert.equal(await page.locator("#drill-view").isVisible(), false);
  assert.equal(await page.locator("#map-view").isVisible(), true);
  await milestoneComposer.locator("textarea").fill("Please explain the route milestone.");
  await milestoneComposer.locator(".popover-actions button").click();
  const milestoneConversation = page.getByRole("dialog", { name: "Prepare the trail" });
  await milestoneConversation.waitFor({ state: "visible" });
  await milestoneConversation.getByText("Please explain the route milestone.", { exact: true }).waitFor({ state: "visible" });
  await page.locator("#conversation-count").filter({ hasText: "3 open" }).waitFor({ state: "visible" });
  const gateCardBadgeCount = () => page.locator(".conversation-marker").evaluateAll((badges) => {
    const target = document.querySelector('#map-view .gate-card[data-milestone="100"]');
    return badges.filter((badge) => badge.anchorTarget === target).length;
  });
  assert.equal(await gateCardBadgeCount(), 1);
  await milestoneConversation.locator("textarea").fill("Add a short progress note.");
  await milestoneConversation.locator(".popover-actions button.primary").click();
  const repliedMilestoneConversation = page.getByRole("dialog", { name: "Prepare the trail" });
  await repliedMilestoneConversation.getByText("Add a short progress note.", { exact: true }).waitFor({ state: "visible" });
  await page.locator("#conversation-count").filter({ hasText: "3 open" }).waitFor({ state: "visible" });
  assert.equal(await gateCardBadgeCount(), 1);
  await repliedMilestoneConversation.getByRole("button", { name: "Close conversation", exact: true }).click();
  await page.locator("#conversation-count").filter({ hasText: "2 open" }).waitFor({ state: "visible" });
  check(true, "comment mode starts a milestone conversation, shows its badge, accepts a reply, and closes the thread");

  await page.locator('.tab[data-view="queue"]').click();
  await assertCommentComposer(page, page.locator('#queue-progress .queue-row[data-item="1002"] > td:first-child .pill'), "a Queue row", "#queue-view");

  await page.locator('.tab[data-view="map"]').click();
  await assertCommentComposer(page, page.locator('#watch-list > .watch-card[data-anchor*="2003"] h3'), "a watch-list card", "#map-view");
  await assertCommentComposer(page, page.locator('#lane-list > .lane-row[data-anchor*="1002"] .lane-name'), "a lane row", "#map-view");

  const answerInDiscord = page.locator('#attention-cards a.discord-link[href*="333333333333333333"]');
  assert.equal(await answerInDiscord.count(), 1);
  const pageUrlBeforeDiscordClick = page.url();
  const requestsBeforeDiscordClick = requests.length;
  await answerInDiscord.evaluate((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      link.dataset.testNavigationPrevented = "true";
    }, { once: true });
  });
  await answerInDiscord.click();
  assert.equal(await answerInDiscord.getAttribute("data-test-navigation-prevented"), "true");
  assert.equal(page.url(), pageUrlBeforeDiscordClick);
  assert.equal(await page.locator(".action-popover").count(), 0);
  assert.deepEqual(requests.slice(requestsBeforeDiscordClick).filter((url) => new URL(url).origin !== app.origin), []);
  assert.equal(await page.locator("#map-view").isVisible(), true);
  check(true, "Answer in Discord remains a working link, navigates nowhere in the test, and opens no composer");

  await page.locator('.tab[data-view="map"]').click();
  await page.locator("#browse-mode").click();
  await page.locator('#map-view .gate-card[data-milestone="100"]').click({ position: { x: 40, y: 12 } });
  assert.equal(await page.locator("#drill-view").isVisible(), true);
  assert.equal(await page.locator(".action-popover").count(), 0);
  await page.locator("#back-to-map").click();
  const trialWindowAsk = page.locator('#attention-cards .attention-card[data-anchor*="1002"]');
  assert.equal(await trialWindowAsk.count(), 1);
  await trialWindowAsk.getByRole("button", { name: "Ask about this" }).click();
  const askComposer = page.getByRole("dialog", { name: "Start a conversation" });
  await askComposer.waitFor({ state: "visible" });
  await askComposer.locator("textarea").fill("Could you clarify the trial window?");
  await askComposer.locator(".popover-actions button").click();
  const askConversation = page.getByRole("dialog", { name: "Choose a trial window" });
  await askConversation.waitFor({ state: "visible" });
  await askConversation.getByText("Could you clarify the trial window?", { exact: true }).waitFor({ state: "visible" });
  await page.locator("#conversation-count").filter({ hasText: "3 open" }).waitFor({ state: "visible" });
  await askConversation.getByRole("button", { name: "Close conversation" }).click();
  check(true, "Ask about this starts a conversation outside comment mode while ordinary browsing does not");

  await page.locator('#map-view .gate-card[data-milestone="103"]').click({ position: { x: 40, y: 12 } });
  assert.equal(await page.locator("#drill-view").isVisible(), true);
  const blockerFixItem = page.locator("#drill-items .item-row").filter({ hasText: "Unblock the route handoff" });
  assert.equal(await blockerFixItem.count(), 1);
  const blockerFixToggle = blockerFixItem.getByRole("button", { name: /#2004 Unblock the route handoff/ });
  await blockerFixToggle.click();
  const deferEntry = blockerFixItem.locator("xpath=following-sibling::tr[1]").locator(".entry-row").first();
  assert.equal(await deferEntry.count(), 1);
  assert.equal(await deferEntry.isVisible(), true);
  assert.equal(await blockerFixToggle.getAttribute("aria-expanded"), "true");
  const deferArea = deferEntry.locator(".entry-actions");
  assert.equal(await deferArea.count(), 1);
  const deferReason = deferArea.getByRole("textbox", { name: "Reason for deferring entry 1" });
  assert.equal(await deferReason.count(), 1);
  await deferReason.fill("Wait for the route handoff wording.");
  const deferButton = deferArea.getByRole("button", { name: "Defer it", exact: true });
  assert.equal(await deferButton.count(), 1);
  await deferButton.click();
  const firstDeferConfirmation = deferArea.locator(".decision-confirm");
  assert.equal(await firstDeferConfirmation.count(), 1);
  assert.equal(await firstDeferConfirmation.getByText("Send this defer request to the roadmap maintainer?", { exact: true }).count(), 1);
  assert.equal(await page.locator("#attention-cards .attention-card").filter({ hasText: "3 new items need a look" }).count(), 1);
  await pushAcknowledgementState(page, context, app, "item:4001");
  assert.equal(await firstDeferConfirmation.isVisible(), true);
  assert.equal(await page.locator("#refresh-notice").isVisible(), true);
  assert.equal(await deferReason.inputValue(), "Wait for the route handoff wording.");
  assert.equal(await deferEntry.isVisible(), true);
  assert.equal(await blockerFixToggle.getAttribute("aria-expanded"), "true");
  check(true, "a pushed state update waits while the defer confirmation is open");
  const cancelDefer = firstDeferConfirmation.getByRole("button", { name: "Cancel", exact: true });
  await cancelDefer.click();
  await firstDeferConfirmation.waitFor({ state: "detached" });
  assert.equal(await page.locator("#refresh-notice").isVisible(), true);
  assert.equal(await deferReason.inputValue(), "Wait for the route handoff wording.");
  check(true, "canceling a defer confirmation keeps its draft and holds the update");
  await refreshButton.click();
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);
  assert.equal(await deferReason.inputValue(), "Wait for the route handoff wording.");
  assert.equal(await page.locator("#attention-cards .attention-card").filter({ hasText: "2 new items need a look" }).count(), 1);
  assert.equal(await deferEntry.isVisible(), true);
  check(true, "Refresh applies the held update and keeps the defer reason");
  const canceledConfirmation = deferArea.locator(".decision-confirm");
  await deferArea.getByRole("button", { name: "Defer it", exact: true }).click();
  assert.equal(await canceledConfirmation.count(), 1);
  assert.equal(await deferArea.locator(".action-error").count(), 0);
  await canceledConfirmation.getByRole("button", { name: "Cancel", exact: true }).click();
  await canceledConfirmation.waitFor({ state: "detached" });
  await deferArea.getByRole("button", { name: "Defer it", exact: true }).click();
  assert.equal(await canceledConfirmation.count(), 1);
  await pushAcknowledgementState(page, context, app, "entry:2004:2");
  assert.equal(await page.locator("#refresh-notice").isVisible(), true);
  await deferReason.fill("");
  await canceledConfirmation.getByRole("button", { name: "Cancel", exact: true }).click();
  await canceledConfirmation.waitFor({ state: "detached" });
  assert.equal(await deferReason.inputValue(), "");
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);
  check(true, "catch-up applies when the confirmation closes and the reason is empty");
  await blockerFixToggle.click();
  assert.equal(await deferEntry.isVisible(), false);
  assert.equal(await blockerFixToggle.getAttribute("aria-expanded"), "false");
  await pushAcknowledgementState(page, context, app, "entry:2004:2");
  assert.equal(await deferEntry.isVisible(), false);
  assert.equal(await blockerFixToggle.getAttribute("aria-expanded"), "false");
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);
  check(true, "a pushed state update keeps an entry row collapsed after the person closes it");
  await blockerFixToggle.click();
  assert.equal(await deferEntry.isVisible(), true);
  assert.equal(await deferArea.locator(".decision-confirm").count(), 0);
  assert.equal(await page.getByRole("dialog").count(), 0);
  assert.equal(await page.locator(".decision-confirm").count(), 0);
  await pushAcknowledgementState(page, context, app, "entry:1002:1");
  assert.equal(await page.getByRole("dialog").count(), 0);
  assert.equal(await page.locator(".decision-confirm").count(), 0);
  assert.equal(decisionPosts.length, 0);
  const secondDeferButton = deferArea.getByRole("button", { name: "Defer it", exact: true });
  assert.equal(await secondDeferButton.count(), 1);
  await deferReason.fill("Wait for the route handoff wording.");
  await secondDeferButton.click();
  const deferConfirmation = deferArea.locator(".decision-confirm");
  assert.equal(await deferConfirmation.count(), 1);
  const sendDefer = deferConfirmation.getByRole("button", { name: "Send to the maintainer", exact: true });
  assert.equal(await sendDefer.count(), 1);
  const deferResponse = page.waitForResponse((response) => response.url().endsWith("/api/decisions") && response.request().method() === "POST");
  await sendDefer.click();
  assert.equal((await deferResponse).status(), 200);
  const decisionStorePath = path.join(stateDirectory, "decisions.json");
  const savedRequest = JSON.parse(fs.readFileSync(decisionStorePath, "utf8")).decisions[0];
  const requestId = savedRequest.id;
  assert.equal(typeof requestId, "string");
  assert.deepEqual(decisionPosts, [{ action: "defer", issue: 2004, reason: "Wait for the route handoff wording.", revision: 0 }]);
  const waitingLine = "Requested: defer. Waiting for the roadmap maintainer.";
  await deferArea.getByText(waitingLine, { exact: true }).waitFor({ state: "visible" });
  assert.equal(await deferArea.getByText(waitingLine, { exact: true }).count(), 1);
  assert.equal(await deferEntry.isVisible(), true);
  assert.equal(await blockerFixToggle.getAttribute("aria-expanded"), "true");
  assert.equal(await deferArea.locator(".decision-confirm").count(), 0);
  assert.equal(commandCalls.length, 0);
  const withdrawButton = deferArea.getByRole("button", { name: "Withdraw", exact: true });
  assert.equal(await withdrawButton.count(), 1);
  const withdrawResponse = page.waitForResponse((response) => response.url().endsWith(`/api/decisions/${requestId}/withdraw`) && response.request().method() === "POST");
  await withdrawButton.click();
  assert.equal((await withdrawResponse).status(), 200);
  await deferArea.getByText(waitingLine, { exact: true }).waitFor({ state: "detached" });
  assert.equal(await deferArea.getByRole("button", { name: "Defer it", exact: true }).count(), 1);
  assert.equal(await deferEntry.isVisible(), true);
  assert.equal(await blockerFixToggle.getAttribute("aria-expanded"), "true");
  await pushAcknowledgementState(page, context, app, "entry:1003:2");
  assert.equal(await deferArea.getByText(waitingLine, { exact: true }).count(), 0);
  assert.equal(await deferArea.getByRole("button", { name: "Defer it", exact: true }).count(), 1);
  assert.equal(await deferEntry.isVisible(), true);
  await page.setViewportSize({ width: 1440, height: 500 });
  const scrollBeforePush = await page.evaluate(() => {
    window.scrollTo(0, document.documentElement.scrollHeight);
    return window.scrollY;
  });
  assert.ok(scrollBeforePush > 0, "the drill-in can be scrolled before the pushed update");
  await page.locator("#conversation-count").click();
  assert.equal(await page.locator("#conversations-panel").isVisible(), true);
  await pushAcknowledgementState(page, context, app, "entry:3003:1");
  assert.equal(await page.locator("#drill-view").isVisible(), true);
  assert.equal(await deferEntry.isVisible(), true);
  assert.equal(await blockerFixToggle.getAttribute("aria-expanded"), "true");
  assert.equal(await page.locator("#conversations-panel").isVisible(), true);
  assert.equal(await page.locator("#conversation-count").getAttribute("aria-expanded"), "true");
  assert.equal(await page.evaluate(() => window.scrollY), scrollBeforePush);
  check(true, "a pushed state update keeps the drill-in, expanded entry, open conversations panel, and scroll position");
  await page.locator("#conversation-count").click();
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.locator("#back-to-map").click();
  check(true, "Defer it confirms once, waits for the maintainer, and Withdraw restores the action");

  const sweptDrafts = new Map();
  const sweptTextEntryKeys = new Set();
  const sweptSurfaceCounts = new Map();
  await page.locator('.tab[data-view="map"]').click();
  await exerciseVisibleTextEntries(page, context, app, "Map", sweptDrafts, sweptTextEntryKeys, sweptSurfaceCounts);
  await page.locator('.tab[data-view="queue"]').click();
  await exerciseVisibleTextEntries(page, context, app, "Queue", sweptDrafts, sweptTextEntryKeys, sweptSurfaceCounts);
  await page.locator('.tab[data-view="proposed"]').click();
  await exerciseVisibleTextEntries(page, context, app, "Proposed", sweptDrafts, sweptTextEntryKeys, sweptSurfaceCounts);
  assert.ok(sweptSurfaceCounts.get("Proposed") > 0, "Proposed exposes a discovered text entry element");
  await page.locator('.tab[data-view="map"]').click();
  await page.locator('#map-view .gate-card[data-milestone="103"]').click({ position: { x: 40, y: 12 } });
  const sweptDrillItem = page.locator("#drill-items .item-row").filter({ hasText: "Unblock the route handoff" });
  await ensureEntriesOpen(sweptDrillItem);
  await exerciseVisibleTextEntries(page, context, app, "drill-in", sweptDrafts, sweptTextEntryKeys, sweptSurfaceCounts);
  assert.ok(sweptSurfaceCounts.get("drill-in") > 0, "the open drill-in exposes a discovered text entry element");
  await page.locator("#back-to-map").click();
  await page.locator("#comment-mode").click();
  await page.locator("#map-canvas .lane-label b").first().click();
  const sweptComposer = page.getByRole("dialog", { name: "Start a conversation" });
  await sweptComposer.waitFor({ state: "visible" });
  await exerciseVisibleTextEntries(page, context, app, "composer", sweptDrafts, sweptTextEntryKeys, sweptSurfaceCounts);
  assert.ok(sweptSurfaceCounts.get("composer") > 0, "the open composer exposes a discovered text entry element");
  await page.keyboard.press("Escape");
  await sweptComposer.waitFor({ state: "detached" });
  await page.locator("#finish-comment-mode").click();
  await page.locator("#conversation-count").click();
  const sweptThreadRow = page.locator("#conversation-list .conversation-menu-row").filter({ hasText: "Route handoff wording" });
  await sweptThreadRow.getByRole("button", { name: "Open on the item", exact: true }).click();
  const sweptThread = page.getByRole("dialog", { name: "Route handoff wording" });
  await sweptThread.waitFor({ state: "visible" });
  await exerciseVisibleTextEntries(page, context, app, "thread", sweptDrafts, sweptTextEntryKeys, sweptSurfaceCounts);
  assert.ok(sweptSurfaceCounts.get("thread") > 0, "the open thread exposes a discovered text entry element");
  await sweptThread.getByRole("button", { name: "Hide this panel", exact: true }).click();
  assert.ok(sweptTextEntryKeys.size > 0, "the page walk found text entry elements to exercise");
  await page.reload();
  await page.locator('#app[data-ready="true"]').waitFor();
  check(true, `all ${sweptTextEntryKeys.size} discovered text entry elements keep their text through pushed updates and Refresh across Map, Queue, Proposed, drill-in, composer, and thread`);

  await page.locator("#conversation-count").click();
  const handoffThreadRow = page.locator("#conversation-list .conversation-menu-row").filter({ hasText: "Route handoff wording" });
  await handoffThreadRow.getByRole("button", { name: "Open on the item", exact: true }).click();
  const handoffThread = page.getByRole("dialog", { name: "Route handoff wording" });
  await handoffThread.waitFor({ state: "visible" });
  const threadDraft = "Keep this unsent reply after the roadmap refresh.";
  await handoffThread.getByRole("textbox", { name: "Reply to conversation" }).fill(threadDraft);
  await pushAcknowledgementState(page, context, app, "milestone:101");
  assert.equal(await page.locator("#refresh-notice").isVisible(), true);
  assert.equal(await handoffThread.isVisible(), true);
  assert.equal(await handoffThread.getByRole("textbox", { name: "Reply to conversation" }).inputValue(), threadDraft);
  check(true, "a pushed state update waits while a conversation thread is open");
  await handoffThread.getByRole("button", { name: "Hide this panel", exact: true }).click();
  await page.locator("#back-to-map").click();
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);

  const blockerCard = page.locator("#attention-cards .attention-card").filter({ hasText: "Blocker fix" });
  assert.equal(await blockerCard.count(), 1);
  await blockerCard.getByRole("button", { name: "Acknowledge" }).click();
  await blockerCard.waitFor({ state: "detached" });
  const newCard = page.locator("#attention-cards .attention-card").filter({ hasText: "new items need a look" });
  assert.equal(await newCard.count(), 1);
  await newCard.getByRole("button", { name: "Acknowledge all" }).click();
  await page.locator("#attention-cards .kind-chip.new").waitFor({ state: "detached" });
  assert.equal(await page.locator("#attention-cards .kind-chip.new").count(), 0);
  check(true, "the operator can acknowledge one blocker fix and all remaining new items");

  const resolvedAt = "2026-12-01T20:00:00.000Z";
  const storedRequest = {
    ...savedRequest,
    state: "done",
    result: "Completed all four GitHub calls.",
    resolvedAt,
  };
  const outcomes = [
    { id: "1".repeat(32), action: "approve", issue: 4001, milestone: 104, until: null, state: "resolved", outcomeStatus: "completed", result: "Completed all GitHub calls.", resolvedAt: "2026-12-01T20:01:00.000Z" },
    { id: "2".repeat(32), action: "park", issue: 4002, milestone: null, until: 104, state: "resolved", outcomeStatus: "completed", result: "Completed all GitHub calls.", resolvedAt: "2026-12-01T20:02:00.000Z" },
    { id: "3".repeat(32), action: "decline", issue: 4003, milestone: null, until: null, state: "resolved", outcomeStatus: "completed", result: "Completed all GitHub calls.", resolvedAt: "2026-12-01T20:03:00.000Z" },
    { id: "4".repeat(32), action: "bring_back", issue: 5001, milestone: null, until: null, state: "resolved", outcomeStatus: "completed", result: "Completed all GitHub calls.", resolvedAt: "2026-12-01T20:04:00.000Z" },
    { id: "5".repeat(32), action: "park", issue: 5002, milestone: null, until: "planning", state: "resolved", outcomeStatus: "completed", result: "Completed all GitHub calls.", resolvedAt: "2026-12-01T20:05:00.000Z" },
  ];
  fs.writeFileSync(decisionStorePath, JSON.stringify({ revision: 3, decisions: [storedRequest, ...outcomes] }, null, 2) + "\n");
  await page.reload();
  await page.locator('#app[data-ready="true"]').waitFor();
  await page.locator('.tab[data-view="proposed"]').click();
  assert.equal(await page.locator('#proposed-items [data-proposed-item="4001"]').getByText("Approved into Complete the trail", { exact: true }).count(), 1);
  assert.equal(await page.locator('#proposed-items [data-proposed-item="4002"]').getByText("Parked until Complete the trail", { exact: true }).count(), 1);
  assert.equal(await page.locator('#proposed-items [data-proposed-item="4003"]').getByText("Not for this roadmap", { exact: true }).count(), 1);
  assert.equal(await page.locator("#parked-items .parked-row").filter({ hasText: "Explore a quiet rest stop" }).getByText("Brought back", { exact: true }).count(), 1);
  assert.equal(await page.locator("#parked-items .parked-row").filter({ hasText: "Look at trail lighting" }).getByText("Parked until the next planning", { exact: true }).count(), 1);
  check(true, "the page shows each maintainer outcome in plain words until the next snapshot");

  await page.locator('.tab[data-view="map"]').click();
  await page.locator('#map-view .gate-card[data-milestone="103"]').click({ position: { x: 40, y: 12 } });
  const doneItem = page.locator("#drill-items .item-row").filter({ hasText: "Unblock the route handoff" });
  assert.equal(await doneItem.count(), 1);
  const doneEntry = await ensureEntriesOpen(doneItem);
  const doneLine = doneEntry.locator(".decision-request-status p").filter({ hasText: /^Done:/ });
  assert.equal(await doneLine.count(), 1);
  assert.match(await doneLine.textContent(), /2026/);

  fs.writeFileSync(decisionStorePath, JSON.stringify({ revision: 4, decisions: [{ ...storedRequest, state: "failed", result: "The next marker could not be added." }, ...outcomes] }, null, 2) + "\n");
  await page.reload();
  await page.locator('#app[data-ready="true"]').waitFor();
  await page.locator('#map-view .gate-card[data-milestone="103"]').click({ position: { x: 40, y: 12 } });
  const failedItem = page.locator("#drill-items .item-row").filter({ hasText: "Unblock the route handoff" });
  assert.equal(await failedItem.count(), 1);
  const failedEntry = await ensureEntriesOpen(failedItem);
  assert.equal(await failedEntry.getByText("The maintainer could not complete this: The next marker could not be added.", { exact: true }).count(), 1);
  check(true, "completed and failed defer requests keep their recorded result");
  assert.deepEqual(requests.filter((url) => new URL(url).origin !== app.origin), []);
  check(true, "conversation and defer requests stay on the local Ready Room server");

  await page.locator("#back-to-map").click();
  await page.locator('.tab[data-view="map"]').click();
  await page.locator("#comment-mode").click();
  const staleMilestoneCard = page.locator('#map-view .gate-card[data-milestone="101"]');
  assert.equal(await staleMilestoneCard.count(), 1);
  await staleMilestoneCard.click({ position: { x: 40, y: 12 } });
  const staleText = "Please keep this draft after a stale revision.";
  await page.locator(".action-popover textarea").fill(staleText);
  await pushAcknowledgementState(page, context, app, "milestone:102");
  assert.equal(await page.locator("#refresh-notice").isVisible(), true);
  assert.equal(await page.locator(".action-popover").isVisible(), true);
  assert.equal(await page.locator(".action-popover textarea").inputValue(), staleText);
  check(true, "a pushed state update waits while a comment composer is open");
  const threadsFile = path.join(stateDirectory, "threads.json");
  const threadsStore = JSON.parse(fs.readFileSync(threadsFile, "utf8"));
  threadsStore.revision += 1;
  fs.writeFileSync(threadsFile, JSON.stringify(threadsStore, null, 2) + "\n");
  await page.locator(".action-popover .popover-actions button").click();
  await page.locator(".action-popover .action-error").filter({ hasText: "Your message was not sent yet" }).waitFor({ state: "visible" });
  assert.equal(await page.locator(".action-popover textarea").inputValue(), staleText);
  assert.equal(await page.locator("#refresh-notice").isVisible(), true);
  assert.equal(await page.locator(".action-popover .action-error").filter({ hasText: "Your message was not sent yet" }).count(), 1);
  await page.keyboard.press("Escape");
  assert.equal(await page.getByRole("dialog").count(), 0);
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);
  await pushAcknowledgementState(page, context, app, "milestone:103");
  assert.equal(await page.getByRole("dialog").count(), 0);
  assert.equal(await page.locator(".action-popover").count(), 0);
  assert.equal(await page.locator("#refresh-notice").isVisible(), false);
  await fs.promises.writeFile(path.join(stateDirectory, "config.json"), JSON.stringify({ ...JSON.parse(fs.readFileSync(path.join(stateDirectory, "config.json"), "utf8")), readOnly: true }, null, 2) + "\n");
  await fs.promises.writeFile(path.join(stateDirectory, "acks.json"), JSON.stringify({ revision: 0, acknowledged: [] }, null, 2) + "\n");
  await page.reload();
  await page.locator('#app[data-ready="true"]').waitFor();
  await page.locator('#map-view .gate-card[data-milestone="103"]').click({ position: { x: 40, y: 12 } });
  const readOnlyItem = page.locator("#drill-items .item-row").filter({ hasText: "Unblock the route handoff" });
  assert.equal(await readOnlyItem.count(), 1);
  const readOnlyEntry = await ensureEntriesOpen(readOnlyItem);
  const readOnlyButton = readOnlyEntry.getByRole("button", { name: "Defer it", exact: true });
  assert.equal(await readOnlyButton.count(), 1);
  assert.equal(await readOnlyButton.isVisible(), true);
  assert.equal(await readOnlyButton.isDisabled(), true);
  assert.equal(await readOnlyButton.getAttribute("title"), "This Ready Room project is read-only; GitHub writes are disabled.");
  check(true, "stale revisions keep the typed message and read-only projects disable defer requests with the server message");

  const documentWidth = await page.evaluate(() => document.documentElement.scrollWidth);
  assert.equal(documentWidth > 1440, false);
  check(true, "1440 pixel page has no horizontal overflow");
  assert.deepEqual(errors, []);
  assert.equal(await page.locator("#app").getAttribute("data-section-errors"), "0");
  check(true, "the page records no browser errors and no failed sections");

  const printPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const printErrors = [];
  const printRequests = [];
  printPage.on("pageerror", (error) => printErrors.push(error.message));
  printPage.on("request", (request) => printRequests.push(new URL(request.url()).pathname));
  const printUrl = new URL(app.url);
  printUrl.searchParams.set("print", "1");
  await printPage.goto(printUrl.toString());
  await printPage.locator('#app[data-ready="true"]').waitFor();
  await printPage.emulateMedia({ media: "print" });
  assert.equal(await printPage.locator("#app").getAttribute("data-section-errors"), "0");
  assert.equal(await printPage.title(), "Ready Room roadmap");
  for (const selector of ["#briefing", "#map-view", "#queue-view", "#proposed-view"])
    assert.equal(await printPage.locator(selector).isVisible(), true, `${selector} should be visible in print mode`);
  assert.deepEqual(printRequests.filter((route) => route === "/api/state" || route === "/api/events"), []);
  const printMeasurements = await printPage.evaluate(() => {
    const viewSelectors = ["#briefing", "#map-view", "#queue-view", "#proposed-view"];
    const fontSelectors = [
      "#attention-cards .attention-card h3",
      "#map-view .gate-card h3",
      "#queue-view .issue-title",
      "#proposed-view .proposal-summary b",
    ];
    const views = viewSelectors.map((selector) => {
      const view = document.querySelector(selector);
      const contentWidth = Number(view.dataset.printContentWidthPx);
      const pageWidth = Number(view.dataset.printPageWidthPx);
      const pageHeight = Number(view.dataset.printPageHeightPx);
      return { selector, scrollWidth: view.scrollWidth, contentWidth, pageWidth, pageHeight };
    });
    const fonts = fontSelectors.map((selector) => {
      const element = document.querySelector(selector);
      return element ? getComputedStyle(element).fontSize : null;
    });
    const scaled = [...document.querySelectorAll("*")].filter((element) => {
      const style = getComputedStyle(element);
      return style.transform !== "none" || Number(style.zoom) !== 1;
    }).map((element) => element.tagName.toLowerCase() + (element.id ? `#${element.id}` : ""));
    return { views, fonts, scaled, mapContinuations: document.querySelectorAll(".map-print-continuation").length };
  });
  assert.deepEqual(printMeasurements.scaled, [], "print mode applies no transform or zoom");
  assert.deepEqual(printMeasurements.fonts, ["14px", "14px", "14px", "14px"], "matching card titles use the same font size in every view");
  for (const view of printMeasurements.views) {
    assert.ok(view.scrollWidth + 48 <= view.contentWidth + 1, `${view.selector} content fits within its page width`);
    assert.ok(view.pageWidth <= 200 * 96 && view.pageHeight <= 200 * 96, `${view.selector} page stays below 200 inches`);
  }
  assert.equal(await printPage.locator('#proposed-items [data-proposed-item="4002"] .proposal-body').count(), 0);
  assert.deepEqual(printErrors, []);
  check(true, "print mode keeps one scale, fits every view width, omits an empty proposal body, and sets the export title");

  const exportRoot = path.join(root, "pdf-export-state");
  const exportState = path.join(exportRoot, "trailhead");
  fs.mkdirSync(exportState, { recursive: true });
  for (const item of sourceNames) {
    const destination = path.join(exportState, item === "config" ? "config.json" : item === "snapshot" ? "snapshot.json" : `${item}.json`);
    fs.copyFileSync(path.join(fixture, `page.${item}.json`), destination);
  }
  const exportPath = path.join(root, "sample.pdf");
  const exportResult = spawnSync(process.execPath, [
    path.join(here, "../bin/ready-room.mjs"), "pdf", "--project", "trailhead", "--state", exportRoot,
    "--out", exportPath, "--browser", browserExecutable,
  ], { cwd: path.join(here, ".."), encoding: "utf8" });
  assert.equal(exportResult.status, 0, `ready-room pdf exports the sample fixture: ${exportResult.stderr}`);
  const pdfPages = readPdfPages(exportPath);
  assert.equal(pdfPages.length, 4 + printMeasurements.mapContinuations, "the sample PDF has one page per view plus each Map continuation");
  assert.ok(pdfPages.every((page) => page.hasText), "every exported PDF page contains printed text");
  assert.ok(pdfPages.every((page) => page.width <= 200 * 72 && page.height <= 200 * 72), "every exported PDF page stays below 200 inches");
  assert.ok(pdfPages[1].width > pdfPages[0].width && pdfPages[1].width > pdfPages[2].width && pdfPages[1].width > pdfPages[3].width, "the wider Map uses a wider PDF page");
  assert.ok(new Set(pdfPages.map((page) => `${page.width.toFixed(2)}x${page.height.toFixed(2)}`)).size > 1, "PDF page sizes vary with view content");
  check(true, `real PDF export has ${pdfPages.length} nonblank pages with per-view sizes: ${pdfPages.map((page) => `${page.width.toFixed(2)} x ${page.height.toFixed(2)} pt`).join(", ")}`);
  await printPage.close();

  await page.close();
  await browser.close();
  browser = null;
  await app.close();
  app = null;

  const realDirectory = makeRealSnapshotState("real-snapshot");
  app = await startServer({ stateDirectory: realDirectory, port: 0 });
  browser = await chromium.launch({
    headless: true,
    executablePath: browserExecutable,
  });
  const realPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const realErrors = [];
  realPage.on("pageerror", (error) => realErrors.push(error.message));
  await realPage.goto(app.url);
  await realPage.locator('#app[data-ready="true"]').waitFor();
  const realSnapshot = JSON.parse(fs.readFileSync(path.join(fixture, "trailhead.snapshot.json"), "utf8"));
  assert.equal(await realPage.locator('#app[data-ready="true"]').count(), 1);
  assert.equal(await realPage.locator("#app").getAttribute("data-section-errors"), "0");
  assert.equal(realErrors.length, 0);
  assert.equal(await realPage.locator(".gate-card").count(), realSnapshot.milestones.filter((milestone) => milestone.kind === "gate").length);
  assert.equal(await realPage.locator(".milestone-bar").count(), realSnapshot.milestones.filter((milestone) => milestone.kind !== "gate").length);
  await realPage.locator('.tab[data-view="queue"]').click();
  for (const [selector, expected] of [
    ["#queue-todo", realSnapshot.queue.todo.map((item) => item.number)],
    ["#queue-progress", realSnapshot.queue.inProgress],
    ["#queue-done", realSnapshot.queue.done],
  ]) {
    const actual = await realPage.locator(`${selector} .queue-row`).evaluateAll((rows) => rows.map((row) => Number(row.dataset.item)));
    assert.deepEqual(actual, expected);
  }
  check(true, "the page renders the deriveProject snapshot shape and exact Queue groups");
  await realPage.close();
  await browser.close();
  browser = null;
  await app.close();
  app = null;

  const nullDirectory = makeState("null-state");
  const nullFields = JSON.parse(fs.readFileSync(path.join(fixture, "page.null-state.json"), "utf8"));
  const nullSnapshot = JSON.parse(fs.readFileSync(path.join(nullDirectory, "snapshot.json"), "utf8"));
  const idleLane = nullSnapshot.lanes.find((lane) => lane.name === nullFields.lane.name);
  assert.ok(idleLane);
  idleLane.item = nullFields.lane.item;
  nullSnapshot.strategy = nullFields.strategy;
  fs.writeFileSync(path.join(nullDirectory, "snapshot.json"), JSON.stringify(nullSnapshot, null, 2) + "\n");
  const nullApp = await startServer({ stateDirectory: nullDirectory, port: 0 });
  app = nullApp;
  browser = await chromium.launch({
    headless: true,
    executablePath: browserExecutable,
  });
  const nullPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const nullErrors = [];
  nullPage.on("pageerror", (error) => nullErrors.push(error.message));
  await nullPage.goto(nullApp.url);
  await nullPage.locator('#app[data-ready="true"]').waitFor();
  assert.equal(await nullPage.locator("#app").getAttribute("data-section-errors"), "0");
  assert.deepEqual(nullErrors, []);
  await nullPage.locator('.tab[data-view="queue"]').click();
  await nullPage.locator("#strategy").waitFor({ state: "visible" });
  assert.match(await nullPage.locator("#strategy").textContent(), /No prioritization strategy has been set\./);
  check(true, "null idle lane items and a null strategy render with no section errors");
  await nullPage.close();
  await browser.close();
  browser = null;
  await nullApp.close();
  app = null;

  const emptyDirectory = makeState("empty");
  const emptySnapshot = JSON.parse(fs.readFileSync(path.join(emptyDirectory, "snapshot.json"), "utf8"));
  emptySnapshot.milestones = [];
  emptySnapshot.items = [];
  emptySnapshot.queue = { todo: [], inProgress: [], done: [] };
  emptySnapshot.proposed = [];
  emptySnapshot.parked = [];
  fs.writeFileSync(path.join(emptyDirectory, "snapshot.json"), JSON.stringify(emptySnapshot, null, 2) + "\n");
  emptyApp = await startServer({ stateDirectory: emptyDirectory, port: 0 });
  browser = await chromium.launch({
    headless: true,
    executablePath: browserExecutable,
  });
  const emptyPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await emptyPage.goto(emptyApp.url);
  await emptyPage.locator('#app[data-ready="true"]').waitFor();
  await emptyPage.locator("#map-empty").waitFor({ state: "visible" });
  assert.match(await emptyPage.locator("#map-empty").textContent(), /ready-room:milestone/);
  assert.equal(await emptyPage.evaluate(() => document.documentElement.scrollWidth > 1440), false);
  assert.equal(await emptyPage.locator("#app").getAttribute("data-section-errors"), "0");
  check(true, "empty map names the milestone label and remains within the page width");
} finally {
  await browser?.close().catch(() => {});
  await app?.close().catch(() => {});
  await emptyApp?.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
}
