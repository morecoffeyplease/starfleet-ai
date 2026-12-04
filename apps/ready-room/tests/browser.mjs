import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { inflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { deriveProject } from "../lib/derive.mjs";
import { applyMembershipPlan, previewMembershipPlan } from "../lib/membership-plan.mjs";
import { resolveBrowser } from "../lib/pdf.mjs";
import { startServer } from "../lib/server.mjs";
import { replyToThread } from "../lib/conversation-commands.mjs";
import { blockedWorkstreamRoadmap, configFixture, rawFixture } from "./helpers.mjs";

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
let previewApp;
let workstreamApp;
let normalApp;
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

async function expectGithubLink(locator, target, label) {
  assert.equal(await locator.count(), 1, `${label} link is unique`);
  assert.equal(await locator.getAttribute("href"), target, `${label} link target`);
  assert.equal(await locator.getAttribute("target"), "_blank", `${label} link opens in a new tab`);
  assert.equal(await locator.getAttribute("rel"), "noopener noreferrer", `${label} link protects the opener`);
}

async function inspectMapCollisions(page, selector) {
  return page.locator(selector).evaluateAll((canvases) => {
    const collisions = { cards: [], arrows: [] };
    for (const canvas of canvases) {
      const cards = [...canvas.querySelectorAll(".map-card")];
      const rects = new Map(cards.map((card) => [card, card.getBoundingClientRect()]));
      cards.forEach((card, index) => {
        const a = rects.get(card);
        cards.slice(index + 1).forEach((other) => {
          const b = rects.get(other);
          if (a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top)
            collisions.cards.push([card.dataset.milestone, other.dataset.milestone]);
        });
      });
      const svg = canvas.querySelector(".wires");
      const matrix = svg?.getScreenCTM();
      if (!svg || !matrix) continue;
      const svgRect = svg.getBoundingClientRect();
      for (const path of svg.querySelectorAll("path.wire")) {
        const group = path.closest("g[data-from][data-to]");
        const source = canvas.querySelector(`[data-milestone="${group?.dataset.from}"]`);
        const target = canvas.querySelector(`[data-milestone="${group?.dataset.to}"]`);
        const length = path.getTotalLength();
        for (let step = 1; step < 50; step += 1) {
          const point = path.getPointAtLength(length * step / 50);
          const screen = new DOMPoint(point.x, point.y).matrixTransform(matrix);
          if (screen.x < svgRect.left || screen.x > svgRect.right || screen.y < svgRect.top || screen.y > svgRect.bottom) continue;
          for (const card of cards) {
            if (card === source || card === target) continue;
            const box = rects.get(card);
            if (screen.x >= box.left - 2 && screen.x <= box.right + 2 && screen.y >= box.top - 2 && screen.y <= box.bottom + 2)
              collisions.arrows.push([group?.dataset.from, group?.dataset.to, card.dataset.milestone]);
          }
        }
      }
    }
    return collisions;
  });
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

function readPdfLinks(file) {
  const source = fs.readFileSync(file).toString("latin1");
  const objects = new Map();
  const starts = [...source.matchAll(/(?:^|\n)(\d+)\s+\d+\s+obj\b/g)];
  for (const start of starts) {
    const objectStart = start.index + start[0].lastIndexOf(start[1]);
    const bodyStart = objectStart + start[0].slice(start[0].lastIndexOf(start[1])).length;
    const end = source.indexOf("endobj", bodyStart);
    if (end >= 0) objects.set(Number(start[1]), source.slice(bodyStart, end));
  }
  return [...objects.values()]
    .filter((body) => /\/S\s*\/URI\b/.test(body))
    .flatMap((body) => [...body.matchAll(/\/URI\s*\(([^)]*)\)/g)].map((match) => match[1].replace(/\\([\\()])/g, "$1")));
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
  const firstGate = snapshot.milestones.find((milestone) => Number(milestone.number) === 100);
  snapshot.items.find((item) => Number(item.number) === 1002).url = "https://unsafe.example/issues/1002";
  const expandedItems = Array.from({ length: 9 }, (_, index) => {
    const number = 6000 + index;
    return {
      number,
      title: `Map expansion sample ${index + 1}`,
      ...(index === 0 ? {} : { url: `https://github.com/example-org/trailhead/issues/${number}` }),
      milestone: 100,
      parent: 100,
      lane: "Trail crew",
      approval: "approved",
      pill: index === 8 ? "Done" : "To do",
      counts: index === 8 ? { on_main: 1 } : { not_started: 1 },
      total: 1,
      blockers: [],
      closedAt: index === 8 ? "2026-12-01T17:15:00Z" : null,
      entries: [{ id: 1, text: `Complete expansion sample ${index + 1}.`, stage: index === 8 ? "on_main" : "not_started", round: null, of: null, unverified: false, blocker: null, prs: [] }],
    };
  });
  snapshot.items.push(...expandedItems);
  firstGate.items = [...firstGate.items, ...expandedItems.map((item) => item.number)];
  firstGate.total = 11;
  firstGate.baseline = 11;
  firstGate.counts = { ...firstGate.counts, not_started: 9, on_main: 1 };
  snapshot.queue.todo.push(99999);
  snapshot.items.find((item) => Number(item.number) === 4001).milestone = null;
  snapshot.unplaced = [
    { number: 6501, title: "Review the sample route signs", url: "https://github.com/example-org/trailhead/issues/6501", approval: "proposed", labels: ["ready-room:proposed"], parent: null, milestone: null, lane: "", dispatch: null, waitingOn: "", priority: null, boardFields: [], state: "OPEN", pill: "Unplaced", unplaced: true },
    { number: 6502, title: "Confirm the route map owner", url: "https://github.com/example-org/trailhead/issues/6502", approval: "approved", labels: ["ready-room:approved"], parent: null, milestone: null, lane: "Available", dispatch: "ready", waitingOn: "Waiting for the sample route", priority: 8, boardFields: [{ name: "Status", value: "In pilot" }], state: "OPEN", pill: "Unplaced", unplaced: true },
  ];
  snapshot.proposed.push(6501);
  snapshot.gaps.push({ code: "ITEM_APPROVED_UNPLACED", ref: "issue #6502", message: "Approved work is not under a milestone issue." });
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

  const expandedGate = page.locator('#map-view .gate-card[data-milestone="100"]');
  assert.equal(await expandedGate.locator(".map-issue-row:visible").count(), 8);
  assert.equal(await expandedGate.getByRole("button", { name: "Show all 11 issues", exact: true }).count(), 1);
  assert.equal(await expandedGate.locator('.map-issue-row[data-item="6000"] .issue-link').getAttribute("href"), "https://github.com/example-org/trailhead/issues/6000");
  assert.equal(await expandedGate.locator('.map-issue-row[data-item="1002"] .issue-link').count(), 0);
  assert.equal(await expandedGate.locator('.map-issue-row[data-item="1002"] .issue-reference').textContent(), "#1002 <img src=x onerror=alert(1)>");
  await expandedGate.getByRole("button", { name: "Show all 11 issues", exact: true }).click();
  assert.equal(await expandedGate.locator(".map-issue-row:visible").count(), 11);
  assert.equal(await expandedGate.locator(".map-issue-toggle").count(), 0);
  const expandedOrder = await expandedGate.locator(".map-issue-row").evaluateAll((rows) => rows.map((row) => Number(row.dataset.item)));
  assert.deepEqual(expandedOrder, [1001, 1002, 6000, 6001, 6002, 6003, 6004, 6005, 6006, 6007, 6008]);
  const expandedRects = await page.locator(".gate-card, .milestone-bar").evaluateAll((cards) => cards.map((card) => {
    const box = card.getBoundingClientRect();
    return { left: box.left, right: box.right, top: box.top, bottom: box.bottom };
  }));
  const expandedOverlap = expandedRects.some((a, index) => expandedRects.slice(index + 1).some((b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top));
  assert.equal(expandedOverlap, false);
  const expandedMapCollisions = await inspectMapCollisions(page, "#map-view .map-canvas");
  assert.deepEqual(expandedMapCollisions, { cards: [], arrows: [] }, "expanded Map cards do not overlap cards or arrows at 1440 pixels");
  const expandedLaneFits = await page.locator(".lane-band").evaluateAll((bands) => bands.every((band) => {
    const cards = [...document.querySelectorAll(".gate-card, .milestone-bar")].filter((card) => card.dataset.lane === band.dataset.lane);
    return band.getBoundingClientRect().height >= Math.max(...cards.map((card) => card.getBoundingClientRect().height)) + 39;
  }));
  assert.equal(expandedLaneFits, true);
  check(true, "Map issue lists show eight items, expand all 11 in place, order unfinished work before finished work, and reflow the lanes");

  const linkedMapItems = await page.locator('#map-view .gate-card[data-milestone="103"] .map-issue-row').evaluateAll((rows) => rows.map((row) => Number(row.dataset.item)));
  assert.deepEqual(linkedMapItems, [2004, 2003, 3001]);
  const workstreamItem = page.locator('#map-view .milestone-bar[data-milestone="110"] .map-issue-row[data-item="4002"]');
  assert.equal(await workstreamItem.locator(".issue-link").getAttribute("href"), "https://github.com/example-org/trailhead/issues/4002");
  assert.equal(await workstreamItem.locator(".map-issue-status").getAttribute("aria-label"), "Status: Building");
  check(true, "gate and workstream cards list their own issue records, with Queue order before finished items");

  const issueLinks = await page.locator(".issue-link").evaluateAll((links) => links.every((link) => {
    const url = new URL(link.href);
    return url.protocol === "https:" && url.hostname === "github.com" && link.target === "_blank" && link.rel === "noopener noreferrer";
  }));
  assert.equal(issueLinks, true);
  assert.equal(await page.locator(".issue-link[href^='https://unsafe.example/']").count(), 0);
  assert.equal(await page.locator(".new-item-list .issue-link[href*='/issues/99999']").count(), 0);
  check(true, "shared issue links open safe GitHub URLs in new tabs, reject unsafe URLs, and leave local-only numbers unlinked");

  const mapIssueLink = page.locator('#map-view .gate-card[data-milestone="100"] .map-issue-row[data-item="1001"] .issue-link');
  const originalPageUrl = page.url();
  await page.locator("#comment-mode").click();
  const pageCountBeforeCommentClick = context.pages().length;
  await mapIssueLink.click();
  await page.getByRole("dialog", { name: "Start a conversation" }).waitFor({ state: "visible" });
  assert.equal(page.url(), originalPageUrl);
  assert.equal(context.pages().length, pageCountBeforeCommentClick);
  assert.equal(await page.locator("#drill-view").isVisible(), false);
  await page.keyboard.press("Escape");
  await page.locator("#finish-comment-mode").click();
  const localGitHubResponse = (route) => route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>GitHub link target</title>" });
  await context.route("https://github.com/**", localGitHubResponse);
  const popupPromise = context.waitForEvent("page");
  await mapIssueLink.click();
  const issuePopup = await popupPromise;
  await issuePopup.waitForLoadState("domcontentloaded").catch(() => {});
  assert.equal(issuePopup.url(), "https://github.com/example-org/trailhead/issues/1001");
  assert.equal(page.url(), originalPageUrl);
  assert.equal(await page.locator("#drill-view").isVisible(), false);
  await issuePopup.close();
  await context.unroute("https://github.com/**", localGitHubResponse);
  check(true, "comment-mode issue clicks open a composer without navigation, while browsing opens the issue without the drill-in");

  await expectGithubLink(page.locator('#map-view .gate-card[data-milestone="100"] h3 .issue-link'), "https://github.com/example-org/trailhead/issues/100", "Map gate");
  await expectGithubLink(page.locator('#map-view .gate-card[data-milestone="100"] .map-issue-row[data-item="1001"] .issue-link'), "https://github.com/example-org/trailhead/issues/1001", "Map issue");
  await expectGithubLink(page.locator('#map-view .gate-card[data-milestone="101"] .map-label-row').filter({ hasText: "Waits on" }).locator(".issue-link"), "https://github.com/example-org/trailhead/issues/100", "Map waits on milestone");
  await expectGithubLink(page.locator('#watch-list .watch-card').filter({ hasText: "Add the second route entrance" }).locator("h3 .issue-link"), "https://github.com/example-org/trailhead/issues/2003", "watch-list item");
  await expectGithubLink(page.locator("#lane-list .lane-current-item .issue-link").filter({ hasText: "#1003" }), "https://github.com/example-org/trailhead/issues/1003", "lane current item");
  await expectGithubLink(page.locator("#attention-cards .attention-card").filter({ hasText: "Confirm sign wording" }).locator("p.meta .issue-link"), "https://github.com/example-org/trailhead/issues/2004", "attention decision item");
  await expectGithubLink(page.locator("#attention-cards .attention-card").filter({ has: page.locator(".kind-chip", { hasText: "Blocker fix" }) }).locator("h3 .issue-link"), "https://github.com/example-org/trailhead/issues/2004", "attention blocker fix");
  await expectGithubLink(page.locator("#attention-cards .attention-card").filter({ has: page.locator(".kind-chip", { hasText: "Conversation" }) }).locator("h3 .issue-link"), "https://github.com/example-org/trailhead/issues/2004", "conversation subject");
  await expectGithubLink(page.locator("#attention-cards .new-item-list .issue-link").filter({ hasText: "#4001" }), "https://github.com/example-org/trailhead/issues/4001", "new item");
  check(true, "Map, watch-list, lane, attention, and conversation subjects link their GitHub issue records");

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
  assert.equal(await page.locator('#queue-todo [data-item]').count(), 2);
  assert.equal(await page.locator('#queue-progress [data-item]').count(), 8);
  assert.equal(await page.locator('#queue-todo [data-item="99999"] .issue-title .issue-reference').textContent(), "#99999 Issue #99999");
  assert.equal(await page.locator('#queue-todo [data-item="99999"] .issue-title .issue-link').count(), 0);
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
  await expectGithubLink(page.locator('#queue-todo [data-item="1001"] .issue-title .issue-link'), "https://github.com/example-org/trailhead/issues/1001", "Queue row");
  await expectGithubLink(page.locator('#queue-todo [data-item="1001"] .milestone-chip .issue-link'), "https://github.com/example-org/trailhead/issues/100", "Queue milestone");
  await expectGithubLink(page.locator('#queue-progress [data-item="2002"] .detail-row').filter({ hasText: "Blocked by" }).locator(".issue-link"), "https://github.com/example-org/trailhead/issues/2001", "Queue blocker");
  await expectGithubLink(page.locator('#queue-progress [data-item="1003"] .detail-row').filter({ hasText: "Waits on" }).locator(".issue-link"), "https://github.com/example-org/trailhead/issues/100", "Queue waits on milestone");
  assert.equal(await page.locator('#queue-progress [data-item="1002"] .issue-title .issue-link').count(), 0);
  check(true, "Queue has all three row groups, placement details, edge tags, and escaped snapshot text");
  check(true, "Queue issue, milestone, blocker, and waits-on references use the shared safe links");
  const todoStatuses = await page.locator("#queue-todo .queue-row .pill").allTextContents();
  assert.ok(todoStatuses.every((status) => ["To do", "Blocked"].includes(status.trim())));
  check(true, "To do rows have no open stage status");
  assert.equal(await page.locator("#queue-done .queue-row.edge").count(), 0);
  check(true, "completed queue rows do not receive an edge highlight");

  await page.locator('.tab[data-view="proposed"]').click();
  assert.equal(await page.locator("#proposed-items [data-proposed-item]").count(), 4);
  assert.equal(await page.locator("#parked-items .parked-row").count(), 2);
  assert.equal(await page.locator("#unplaced-items .unplaced-row").count(), 1);
  assert.equal(await page.locator('#proposed-items [data-proposed-item="6501"] .proposal-summary .sub').textContent(), "Not yet placed");
  await expectGithubLink(page.locator('#proposed-items [data-proposed-item="6501"] .proposal-summary b .issue-link'), "https://github.com/example-org/trailhead/issues/6501", "unplaced proposal");
  const unplacedApproved = page.locator('#unplaced-items .unplaced-row').filter({ hasText: "Confirm the route map owner" });
  assert.match(await unplacedApproved.textContent(), /Approved/);
  assert.match(await unplacedApproved.textContent(), /Lane: Available/);
  assert.match(await unplacedApproved.textContent(), /Dispatch: Ready/);
  assert.match(await unplacedApproved.textContent(), /Priority: 8/);
  assert.match(await unplacedApproved.textContent(), /Status: In pilot/);
  assert.equal(await page.locator("#unplaced-items > p").textContent(), "These issues are approved but not yet under a milestone, so they are not in the Queue or offered to a lane.");
  await expectGithubLink(unplacedApproved.locator(".issue-title .issue-link"), "https://github.com/example-org/trailhead/issues/6502", "unplaced approved issue");
  await page.locator("#comment-mode").click();
  const unplacedPageUrl = page.url();
  await page.locator('#proposed-items [data-proposed-item="6501"] .proposal-summary b .issue-link').click();
  await page.getByRole("dialog", { name: "Start a conversation" }).waitFor({ state: "visible" });
  assert.equal(page.url(), unplacedPageUrl);
  await page.keyboard.press("Escape");
  await page.locator("#finish-comment-mode").click();
  check(true, "Unplaced shows approved board facts and an unplaced proposal, and comment mode anchors to the proposal");
  assert.equal(await page.locator('#proposed-view button[disabled][title="Available in a later version"]').count(), 0);
  assert.match(await page.locator('#proposed-items [data-proposed-item="4001"]').textContent(), /Added under #104 Complete the trail/);
  await expectGithubLink(page.locator('#proposed-items [data-proposed-item="4001"] .proposal-summary b .issue-link'), "https://github.com/example-org/trailhead/issues/4001", "proposal");
  await expectGithubLink(page.locator('#proposed-items [data-proposed-item="4001"] .proposal-summary .sub .issue-link'), "https://github.com/example-org/trailhead/issues/104", "proposal milestone");
  const returningParkedItem = page.locator("#parked-items .parked-row").filter({ hasText: "Explore a quiet rest stop" });
  assert.equal(await returningParkedItem.count(), 1);
  assert.match(await returningParkedItem.textContent(), /Waiting for: #104 Complete the trail/);
  await expectGithubLink(returningParkedItem.locator(".issue-title .issue-link"), "https://github.com/example-org/trailhead/issues/5001", "parked item");
  await expectGithubLink(returningParkedItem.locator(":scope > span").nth(1).locator(".issue-link"), "https://github.com/example-org/trailhead/issues/104", "parked destination milestone");
  check(true, "Proposed lists four proposals and two parked items with their milestone waiting points");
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
  assert.match(await parkedItem.textContent(), /Waiting for: #104 Complete the trail/);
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
  const proposalBadgeTarget = page.locator('#proposed-items [data-proposed-item="4001"]');
  await proposalBadgeTarget.scrollIntoViewIfNeeded();
  await page.waitForFunction(() => {
    const target = document.querySelector('#proposed-items [data-proposed-item="4001"]');
    return [...document.querySelectorAll(".conversation-marker")].some((item) => item.anchorTarget === target);
  });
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
  await page.locator('#map-view .gate-card[data-milestone="103"]').click({ position: { x: 40, y: 12 } });
  const itemProjections = [];
  for (const number of [2004, 2003, 3001]) {
    const mapProjection = await page.locator(`#map-view .gate-card[data-milestone="103"] .map-issue-row[data-item="${number}"]`).evaluate((row) => ({
      number: Number(row.dataset.item),
      title: row.querySelector(".issue-link, .issue-reference")?.textContent.trim(),
      status: row.querySelector(".issue-status-label")?.textContent.trim(),
      target: row.querySelector(".issue-link")?.href || null,
      checklistHint: row.querySelector(".checklist-hint")?.textContent.trim() || null,
    }));
    const drillProjection = await page.locator(`#drill-items .item-row[data-item="${number}"]`).evaluate((row) => ({
      number: Number(row.dataset.item),
      title: row.querySelector(".issue-link, .issue-reference")?.textContent.trim(),
      status: row.querySelector(".item-status")?.textContent.trim(),
      target: row.querySelector(".issue-link")?.href || null,
      checklistHint: row.querySelector(".checklist-hint")?.textContent.trim() || null,
    }));
    const queueProjection = await page.locator(`#queue-view .queue-row[data-item="${number}"]`).evaluate((row) => ({
      number: Number(row.dataset.item),
      title: row.querySelector(".issue-title .issue-link, .issue-title .issue-reference")?.textContent.trim(),
      status: row.querySelector(".pill")?.textContent.trim(),
      target: row.querySelector(".issue-title .issue-link")?.href || null,
      checklistHint: row.querySelector(".checklist-hint")?.textContent.trim() || null,
    }));
    assert.deepEqual(drillProjection, mapProjection, `item ${number} matches between Map and drill-in`);
    assert.deepEqual(queueProjection, mapProjection, `item ${number} matches between Map and Queue`);
    itemProjections.push(mapProjection);
  }
  check(true, `one snapshot record supplies the number, title, status, link target, and checklist hint for ${itemProjections.length} Map, drill-in, and Queue items`);
  await page.locator("#back-to-map").click();
  await page.locator('#map-view .gate-card[data-milestone="100"]').click({ position: { x: 40, y: 12 } });
  await page.locator("#drill-view").waitFor({ state: "visible" });
  await expectGithubLink(page.locator("#drill-title .issue-link"), "https://github.com/example-org/trailhead/issues/100", "drill-in milestone");
  await page.locator('#drill-items .item-row[data-item="1002"] .item-toggle').click();
  await expectGithubLink(page.locator('#drill-items .item-row[data-item="1002"] + .entries-row .issue-link'), "https://github.com/example-org/trailhead/pull/9001", "entry pull request");
  assert.equal(await page.locator('#drill-items .item-row[data-item="1002"] + .entries-row .issue-link').textContent(), "#9001 Keep route notes safe");
  check(true, "the drill-in milestone and entry pull request open their GitHub records");
  await page.locator("#back-to-map").click();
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
  assert.match(await innerRowComposer.locator(".popover-anchor-label").textContent(), /^About: Prepare the trail/);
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
  const replyButtonVisible = await milestoneConversation.locator(".popover-actions button.primary").evaluate((button) => {
    const rect = button.getBoundingClientRect();
    return rect.top >= 0 && rect.bottom <= innerHeight;
  });
  assert.equal(replyButtonVisible, true, "a comment reply stays within the viewport when its Map card is expanded");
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
  const blockerFixToggle = blockerFixItem.getByRole("button", { name: "Show entries for #2004 Unblock the route handoff", exact: true });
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
  assert.match(await page.locator('#proposed-items [data-proposed-item="4001"] .proposal-outcome').textContent(), /Approved into #104 Complete the trail/);
  assert.match(await page.locator('#proposed-items [data-proposed-item="4002"] .proposal-outcome').textContent(), /Parked until #104 Complete the trail/);
  await expectGithubLink(page.locator('#proposed-items [data-proposed-item="4001"] .proposal-outcome .issue-link'), "https://github.com/example-org/trailhead/issues/104", "approved outcome milestone");
  await expectGithubLink(page.locator('#proposed-items [data-proposed-item="4002"] .proposal-outcome .issue-link'), "https://github.com/example-org/trailhead/issues/104", "parked outcome milestone");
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
  assert.equal(await printPage.locator('#unplaced-items .unplaced-row').filter({ hasText: "Confirm the route map owner" }).count(), 1);
  assert.equal(await printPage.locator("#unplaced-items > p").textContent(), "These issues are approved but not yet under a milestone, so they are not in the Queue or offered to a lane.");
  assert.equal(await printPage.locator('#proposed-items [data-proposed-item="6501"]').count(), 1);
  const printGate = printPage.locator('#map-view .gate-card[data-milestone="100"]');
  assert.equal(await printGate.locator(".map-issue-row:visible").count(), 11);
  assert.equal(await printGate.locator(".map-issue-toggle").count(), 0);
  check(true, "print mode always displays all issues on the Map card without an expansion control");
  const printMapCollisions = await inspectMapCollisions(printPage, ".map-canvas");
  assert.deepEqual(printMapCollisions, { cards: [], arrows: [] }, "PDF Map cards do not overlap cards or arrows at 1440 pixels");
  check(true, "expanded Map cards and arrows do not overlap on screen or in the PDF layout");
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
  fs.copyFileSync(snapshotPath, path.join(exportState, "snapshot.json"));
  const exportPath = path.join(root, "sample.pdf");
  const exportResult = spawnSync(process.execPath, [
    path.join(here, "../bin/ready-room.mjs"), "pdf", "--project", "trailhead", "--state", exportRoot,
    "--out", exportPath, "--browser", browserExecutable,
  ], { cwd: path.join(here, ".."), encoding: "utf8" });
  assert.equal(exportResult.status, 0, `ready-room pdf exports the sample fixture: ${exportResult.stderr}`);
  const pdfPages = readPdfPages(exportPath);
  const pdfLinks = readPdfLinks(exportPath);
  assert.equal(pdfPages.length, 4 + printMeasurements.mapContinuations, "the sample PDF has one page per view plus each Map continuation");
  assert.ok(pdfPages.every((page) => page.hasText), "every exported PDF page contains printed text");
  assert.ok(pdfPages.every((page) => page.width <= 200 * 72 && page.height <= 200 * 72), "every exported PDF page stays below 200 inches");
  assert.ok(pdfPages[1].width > pdfPages[0].width && pdfPages[1].width > pdfPages[2].width && pdfPages[1].width > pdfPages[3].width, "the wider Map uses a wider PDF page");
  assert.ok(new Set(pdfPages.map((page) => `${page.width.toFixed(2)}x${page.height.toFixed(2)}`)).size > 1, "PDF page sizes vary with view content");
  const expectedMapLinks = [1001, ...Array.from({ length: 9 }, (_, index) => 6000 + index)].map((number) => `https://github.com/example-org/trailhead/issues/${number}`);
  assert.ok(expectedMapLinks.every((url) => pdfLinks.includes(url)), "the PDF contains working GitHub links for every safe issue shown on the expanded Map card");
  assert.ok([6501, 6502].every((number) => pdfLinks.includes(`https://github.com/example-org/trailhead/issues/${number}`)), "the PDF contains links for the unplaced proposal and approved issue");
  assert.equal(pdfLinks.some((url) => url.includes("unsafe.example")), false, "unsafe issue URLs do not become PDF links");
  const pdftotextPath = spawnSync("which", ["pdftotext"], { encoding: "utf8" }).status === 0 ? "pdftotext" : null;
  if (pdftotextPath) {
    const extracted = spawnSync(pdftotextPath, [exportPath, "-"], { encoding: "utf8" });
    assert.equal(extracted.status, 0, extracted.stderr);
    assert.ok(extracted.stdout.replace(/\s+/g, " ").includes("These issues are approved but not yet under a milestone, so they are not in the Queue or offered to a lane."));
    check(true, "the PDF includes the Unplaced explanation when approved rows are present");
  }
  check(true, `real PDF export has ${pdfPages.length} nonblank pages with per-view sizes: ${pdfPages.map((page) => `${page.width.toFixed(2)} x ${page.height.toFixed(2)} pt`).join(", ")}`);
  check(true, "real PDF links include every safe issue on the full Map card");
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

  const checklistItem = realSnapshot.items.find((item) => item.number === 37);
  assert.deepEqual(checklistItem.checklistHint, { checked: 6, total: 10 });
  await realPage.locator('.tab[data-view="map"]').click();
  const checklistMapRow = realPage.locator('#map-view .map-card[data-milestone="7"] .map-issue-row[data-item="37"]');
  assert.equal(await checklistMapRow.locator(".checklist-hint").textContent(), "6 of 10 checked");
  await realPage.locator('#map-view .map-card[data-milestone="7"]').click({ position: { x: 40, y: 12 } });
  const checklistDrillRow = realPage.locator('#drill-items .item-row[data-item="37"]');
  assert.equal(await checklistDrillRow.locator(".checklist-hint").textContent(), "6 of 10 checked");
  await realPage.locator('.tab[data-view="queue"]').click();
  const checklistQueueRow = realPage.locator('#queue-view .queue-row[data-item="37"]');
  assert.equal(await checklistQueueRow.locator(".checklist-hint").textContent(), "6 of 10 checked");
  const checklistProjections = await Promise.all([
    checklistMapRow.locator(".checklist-hint").textContent(),
    checklistDrillRow.locator(".checklist-hint").textContent(),
    checklistQueueRow.locator(".checklist-hint").textContent(),
  ]);
  assert.deepEqual(checklistProjections, Array(3).fill("6 of 10 checked"));
  check(true, "the derived checklist hint agrees across the Map issue list, item detail, and Queue row");

  assert.deepEqual(realSnapshot.items.find((item) => item.number === 18).mentions, [130]);
  await realPage.locator("#back-to-map").click();
  await realPage.locator('.tab[data-view="map"]').click();
  await realPage.locator('#map-view .map-card[data-milestone="1"]').click({ position: { x: 40, y: 12 } });
  const mentionedItem = realPage.locator('#drill-items .item-row[data-item="18"]');
  const mentionLink = mentionedItem.locator(".item-mentions .issue-link");
  assert.match(await mentionedItem.locator(".item-mentions").textContent(), /Mentions.*#130/);
  await expectGithubLink(mentionLink, "https://github.com/example-org/trailhead/pull/130", "mentioned pull request");
  await mentionedItem.locator(".item-toggle").click();
  const attributedPullRequests = await realPage.locator('#drill-items .item-row[data-item="18"] + .entries-row .issue-link').evaluateAll((links) => links.map((link) => link.href));
  assert(attributedPullRequests.length > 0);
  assert.equal(attributedPullRequests.includes("https://github.com/example-org/trailhead/pull/130"), false);
  check(true, "the item detail links a mention separately from its attributed entry pull requests");
  await realPage.close();
  await browser.close();
  browser = null;
  await app.close();
  app = null;

  const boardDirectory = makeRealSnapshotState("trailhead");
  const boardConfigPath = path.join(boardDirectory, "config.json");
  const boardConfig = JSON.parse(fs.readFileSync(boardConfigPath, "utf8"));
  boardConfig.projectBoard = {
    owner: "example-org",
    number: 7,
    fields: { lane: "Lane", dispatch: "Dispatch", waitingOn: "Waiting on", priority: "Priority", extra: ["Status", "Launch priority"] },
  };
  fs.writeFileSync(boardConfigPath, JSON.stringify(boardConfig, null, 2) + "\n");
  const boardSnapshotPath = path.join(boardDirectory, "snapshot.json");
  const boardSnapshot = JSON.parse(fs.readFileSync(boardSnapshotPath, "utf8"));
  boardSnapshot.board = {
    owner: "example-org", number: 7,
    fieldIds: { lane: "field-lane", dispatch: "field-dispatch", waitingOn: "field-wait", priority: "field-priority" },
    fieldIdsByProject: { "example-org:7": { lane: "field-lane", dispatch: "field-dispatch", waitingOn: "field-wait", priority: "field-priority" } },
    dispatchConfigured: true, dispatchAvailable: true, priorityConfigured: true, priorityAvailable: true, waitingOnConfigured: true, waitingOnAvailable: true,
  };
  const boardItems = new Map(boardSnapshot.items.map((item) => [Number(item.number), item]));
  for (const item of boardSnapshot.items) {
    item.dispatch = "unclassified";
    item.priority = null;
    item.waitingOn = "";
    item.boardFields = [];
  }
  const boardWork = (number, values) => Object.assign(boardItems.get(number), values);
  boardWork(20, { approval: "approved", pill: "To do", lane: "Core", assigned: true, dispatch: "owned", priority: 2 });
  boardWork(37, { dispatch: "ready", priority: 2, lane: "", assigned: false, waitingOn: "Waiting on #18 to confirm the route", boardFields: [{ name: "Status", value: "In pilot" }, { name: "Launch priority", value: "High" }] });
  boardWork(22, { approval: "approved", pill: "To do", dispatch: "ready", priority: null, lane: "Core", assigned: true });
  boardWork(18, { dispatch: "tracker", priority: null });
  boardWork(23, { approval: "approved", dispatch: "decision", priority: null });
  boardWork(34, { dispatch: "unclassified", priority: null });
  boardWork(25, { dispatch: null });
  boardWork(26, { dispatch: null });
  boardWork(38, { dispatch: null });
  boardItems.get(20).milestone = boardItems.get(37).milestone;
  boardSnapshot.queue = {
    todo: [20, 37].map((number) => ({ number, reason: "Priority 2", priority: 2, proposed: false, moved: false })),
    unranked: [{ number: 22, reason: "No priority number", proposed: false, moved: false }],
    priorityTies: [{ priority: 2, items: [20, 37] }],
    inProgress: [18],
    done: boardSnapshot.queue.done,
  };
  boardSnapshot.dispatch = { configured: true, ready: [37, 22], unassignedReady: [37], decisions: [23], unclassified: [34] };
  boardSnapshot.lanes.find((lane) => lane.name === "Core").current = [20];
  boardSnapshot.lanes.find((lane) => lane.name === "Core").ready = [22];
  for (const lane of boardSnapshot.lanes) {
    if (lane.name !== "Core") {
      lane.current = [];
      lane.ready = [];
    }
  }
  fs.writeFileSync(boardSnapshotPath, JSON.stringify(boardSnapshot, null, 2) + "\n");
  fs.writeFileSync(path.join(boardDirectory, "snapshot.failure.json"), JSON.stringify({
    attemptedAt: "2026-12-03T19:00:00.000Z", source: "board", query: "QUERY_PROJECT_ITEMS", message: "Synthetic board read failure.",
  }, null, 2) + "\n");
  app = await startServer({ stateDirectory: boardDirectory, port: 0, refreshSnapshot: async () => ({ ...boardSnapshot, takenAt: "2026-12-03T20:00:00.000Z" }) });
  browser = await chromium.launch({ headless: true, executablePath: browserExecutable });
  const boardPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const boardErrors = [];
  boardPage.on("pageerror", (error) => boardErrors.push(error.message));
  await boardPage.goto(app.url);
  await boardPage.locator('#app[data-ready="true"]').waitFor();
  assert.equal(await boardPage.locator("#snapshot-failure").isVisible(), true);
  assert.match(await boardPage.locator("#snapshot-failure").textContent(), /failed .*reading board \(QUERY_PROJECT_ITEMS\)/);
  await boardPage.locator('.tab[data-view="queue"]').click();
  const actualBoardQueue = await boardPage.locator("#queue-todo .queue-row").evaluateAll((rows) => rows.map((row) => Number(row.dataset.item)));
  const actualUnranked = await boardPage.locator("#queue-unranked .queue-row").evaluateAll((rows) => rows.map((row) => Number(row.dataset.item)));
  assert.deepEqual(actualBoardQueue, boardSnapshot.queue.todo.map((item) => item.number));
  assert.deepEqual(actualUnranked, boardSnapshot.queue.unranked.map((item) => item.number));
  assert.equal(await boardPage.locator('#queue-todo [data-item="20"] .dispatch-chip').first().textContent(), "Owned");
  assert.equal(await boardPage.locator('#queue-todo [data-item="37"] .dispatch-chip').first().textContent(), "Ready");
  for (const number of [20, 37]) {
    const row = boardPage.locator(`#queue-todo [data-item="${number}"]`);
    assert.equal(await row.locator(".detail-row .label").filter({ hasText: /^Dispatch$/ }).count(), 0);
    assert.equal(await row.locator(".detail-row .label").filter({ hasText: /^Priority$/ }).count(), 1);
    assert.equal(await row.locator(".detail-row .label").filter({ hasText: /^Why here$/ }).count(), 0);
  }
  const doneRow = boardPage.locator('#queue-done [data-item="38"]');
  assert.equal(await doneRow.locator(".dispatch-chip").count(), 0);
  assert.equal(await doneRow.locator(".detail-row .label").filter({ hasText: /^Dispatch$/ }).count(), 0);
  assert.equal(boardSnapshot.dispatch.unclassified.some((number) => [25, 26, 38].includes(number)), false);
  assert.equal(await boardPage.locator('#queue-todo [data-item="20"] .edge-tag').count(), 0);
  assert.equal(await boardPage.locator('#queue-todo [data-item="37"] .edge-tag').count(), 0);
  assert.match(await boardPage.locator('#queue-todo [data-item="20"]').textContent(), /No order is chosen between them/);
  const waitLink = boardPage.locator('#queue-todo [data-item="37"] .detail-row').filter({ hasText: "Waiting on" }).locator(".issue-link");
  await expectGithubLink(waitLink, "https://github.com/example-org/trailhead/issues/18", "board waiting-on issue reference");
  assert.match(await boardPage.locator('#queue-todo [data-item="37"]').textContent(), /In pilot.*Launch priority.*High/);
  assert.deepEqual(await boardPage.locator('#queue-todo [data-item="37"] .detail-row .label').evaluateAll((labels) => labels.filter((label) => ["Status", "Launch priority"].includes(label.textContent)).map((label) => label.textContent)), ["Status", "Launch priority"]);
  assert.equal(await boardPage.locator('#queue-todo [data-item="37"] .detail-row.board-field').count(), 2);
  assert.equal(await boardPage.locator('#queue-todo [data-item="37"] .detail-row .label').filter({ hasText: /^Launch priority$/ }).evaluate((label) => getComputedStyle(label).textTransform), "uppercase");
  await boardPage.locator('.tab[data-view="map"]').click();
  const coreLane = boardPage.locator("#lane-list .lane-row").filter({ hasText: "Core" });
  assert.deepEqual(await coreLane.locator(".lane-current .lane-work-item a").evaluateAll((links) => links.map((link) => Number(new URL(link.href).pathname.split("/").at(-1)))), [20]);
  assert.deepEqual(await coreLane.locator(".lane-ready .lane-work-item > a").evaluateAll((links) => links.map((link) => Number(new URL(link.href).pathname.split("/").at(-1)))), [22]);
  assert.equal(await coreLane.locator(".lane-work-item .detail-row").count(), 0);
  const readyForAnyLane = boardPage.locator("#lane-list .lane-unassigned-ready");
  assert.deepEqual(await readyForAnyLane.locator(".lane-work-item > a").evaluateAll((links) => links.map((link) => Number(new URL(link.href).pathname.split("/").at(-1)))), [37]);
  assert.equal(await readyForAnyLane.locator(".lane-work-item .detail-row").count(), 0);
  for (const lane of await boardPage.locator("#lane-list .lane-row").evaluateAll((rows) => rows.map((row) => row.dataset.lane || row.querySelector(".lane-name")?.textContent))) {
    if (lane === "Core") continue;
    const otherLane = boardPage.locator("#lane-list .lane-row").filter({ hasText: lane });
    assert.equal(await otherLane.locator(".lane-ready .lane-work-item > a").count(), 0);
  }
  const mapMilestone = boardSnapshot.milestones.find((milestone) => milestone.items.includes(37));
  const mapNumbers = await boardPage.locator(`#map-view .map-card[data-milestone="${mapMilestone.number}"] .map-issue-row`).evaluateAll((rows) => rows.map((row) => Number(row.dataset.item)));
  assert.deepEqual(mapNumbers.slice(0, 2), [20, 37]);
  const cliQueue = spawnSync(process.execPath, [
    path.join(here, "../bin/ready-room.mjs"), "show", "--project", "trailhead", "queue", "--json", "--state", path.dirname(boardDirectory),
  ], { cwd: path.join(here, ".."), encoding: "utf8" });
  assert.equal(cliQueue.status, 0, cliQueue.stderr);
  const cliQueueData = JSON.parse(cliQueue.stdout).queue;
  assert.deepEqual(cliQueueData.todo.map((item) => item.number), actualBoardQueue);
  assert.deepEqual(cliQueueData.unranked.map((item) => item.number), actualUnranked);
  const cliNext = spawnSync(process.execPath, [
    path.join(here, "../bin/ready-room.mjs"), "next", "--project", "trailhead", "--lane", "Core", "--json", "--state", path.dirname(boardDirectory),
  ], { cwd: path.join(here, ".."), encoding: "utf8" });
  assert.equal(cliNext.status, 0, cliNext.stderr);
  assert.equal(JSON.parse(cliNext.stdout).item.number, 22);
  assert.equal(Number(new URL(await coreLane.locator(".lane-ready .lane-work-item > a").first().getAttribute("href")).pathname.split("/").at(-1)), JSON.parse(cliNext.stdout).item.number);
  const cliNextUnassigned = spawnSync(process.execPath, [
    path.join(here, "../bin/ready-room.mjs"), "next", "--project", "trailhead", "--lane", "Release path", "--json", "--state", path.dirname(boardDirectory),
  ], { cwd: path.join(here, ".."), encoding: "utf8" });
  assert.equal(cliNextUnassigned.status, 0, cliNextUnassigned.stderr);
  assert.equal(JSON.parse(cliNextUnassigned.stdout).item.number, 37);
  assert.equal(Number(new URL(await readyForAnyLane.locator(".lane-work-item > a").first().getAttribute("href")).pathname.split("/").at(-1)), JSON.parse(cliNextUnassigned.stdout).item.number);
  const decisionCard = boardPage.locator("#attention-cards .attention-card").filter({ hasText: /board marks this item for an operator decision/i });
  assert.equal(await decisionCard.count(), 1);
  const boardMilestoneCard = boardPage.locator(`#map-view .map-card[data-milestone="${mapMilestone.number}"]`);
  await boardMilestoneCard.focus();
  await boardMilestoneCard.press("Enter");
  await boardPage.locator("#drill-view").waitFor({ state: "visible" });
  const detailWait = boardPage.locator('#drill-items [data-item="37"] .detail-row').filter({ hasText: "Waiting on" }).locator(".issue-link");
  await expectGithubLink(detailWait, "https://github.com/example-org/trailhead/issues/18", "item detail waiting-on issue reference");
  assert.deepEqual(boardErrors, []);
  check(true, "page and next agree on assigned and unassigned Ready work, while Queue rows show each board fact once");

  const boardPdf = path.join(root, "board-priority.pdf");
  const boardExport = spawnSync(process.execPath, [
    path.join(here, "../bin/ready-room.mjs"), "pdf", "--project", "trailhead", "--state", path.dirname(boardDirectory),
    "--out", boardPdf, "--browser", browserExecutable,
  ], { cwd: path.join(here, ".."), encoding: "utf8" });
  assert.equal(boardExport.status, 0, `board snapshot PDF exports: ${boardExport.stderr}`);
  const boardPdfPages = readPdfPages(boardPdf);
  const boardPdfLinks = readPdfLinks(boardPdf);
  assert.ok(boardPdfPages.every((page) => page.hasText));
  assert.ok(boardPdfLinks.includes("https://github.com/example-org/trailhead/issues/18"));
  if (pdftotextPath) {
    const extracted = spawnSync(pdftotextPath, [boardPdf, "-"], { encoding: "utf8" });
    assert.equal(extracted.status, 0, extracted.stderr);
    const normalizedBoardPdfText = extracted.stdout.replace(/\s+/g, " ");
    for (const text of ["latest snapshot read failed", "QUERY_PROJECT_ITEMS", "Unranked", "Shared priority", "In pilot", "Launch priority", "Waiting on #18", "Decision"])
      assert.ok(normalizedBoardPdfText.toLowerCase().includes(text.toLowerCase()), `PDF includes ${text}`);
    check(true, "the PDF retains snapshot age, failed-read notice, board order, tie, waiting text, Decision, and extra fields");
  }
  const cleared = await app.routes.dispatch({ method: "POST", url: "/api/refresh", headers: { authorization: `Bearer ${app.credential}` } });
  assert.equal(cleared.status, 200);
  assert.equal(fs.existsSync(path.join(boardDirectory, "snapshot.failure.json")), false);
  await boardPage.reload();
  await boardPage.locator('#app[data-ready="true"]').waitFor();
  assert.equal(await boardPage.locator("#snapshot-failure").isVisible(), false);
  check(true, "a successful snapshot clears the stale-read notice");
  await boardPage.close();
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
  emptySnapshot.unplaced = [];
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
  assert.equal(await emptyPage.locator("#unplaced-items > p").textContent(), "No approved items are waiting for a milestone.");
  assert.equal(await emptyPage.locator("#unplaced-items > p").filter({ hasText: "These issues are approved" }).count(), 0);
  assert.equal(await emptyPage.evaluate(() => document.documentElement.scrollWidth > 1440), false);
  assert.equal(await emptyPage.locator("#app").getAttribute("data-section-errors"), "0");
  check(true, "empty map names the milestone label and remains within the page width");
  if (pdftotextPath) {
    const emptyPdfRoot = path.join(root, "empty-pdf-state");
    const emptyPdfProject = path.join(emptyPdfRoot, "trailhead");
    fs.mkdirSync(emptyPdfProject, { recursive: true });
    for (const item of sourceNames) {
      const fileName = item === "config" ? "config.json" : item === "snapshot" ? "snapshot.json" : `${item}.json`;
      fs.copyFileSync(path.join(emptyDirectory, fileName), path.join(emptyPdfProject, fileName));
    }
    const emptyPdf = path.join(root, "empty.pdf");
    const emptyExport = spawnSync(process.execPath, [
      path.join(here, "../bin/ready-room.mjs"), "pdf", "--project", "trailhead", "--state", emptyPdfRoot,
      "--out", emptyPdf, "--browser", browserExecutable,
    ], { cwd: path.join(here, ".."), encoding: "utf8" });
    assert.equal(emptyExport.status, 0, `empty Ready Room PDF exports: ${emptyExport.stderr}`);
    const extracted = spawnSync(pdftotextPath, [emptyPdf, "-"], { encoding: "utf8" });
    assert.equal(extracted.status, 0, extracted.stderr);
    const emptyPdfText = extracted.stdout.replace(/\s+/g, " ");
    assert.ok(emptyPdfText.includes("No approved items are waiting for a milestone."));
    assert.equal(emptyPdfText.includes("These issues are approved but not yet under a milestone"), false);
    check(true, "the PDF keeps the empty Unplaced line and omits the explanation when no rows are present");
  }

  const planStateDirectory = path.join(root, "plan-preview-state");
  fs.mkdirSync(planStateDirectory, { recursive: true });
  const planConfig = configFixture();
  fs.writeFileSync(path.join(planStateDirectory, "config.json"), JSON.stringify(planConfig, null, 2) + "\n");
  const planRaw = rawFixture();
  delete planRaw.takenAt;
  planRaw.boardByIssue = {
    37: {
      lane: "Quiet lane",
      dispatch: "Ready",
      waitingOn: "Review the route handoff",
      priority: 4,
      boardFields: [{ name: "Launch window", value: "After route review" }],
    },
  };
  const plan = {
    version: 1,
    project: planConfig.name,
    repo: planConfig.repo,
    issues: [
      { number: 20, decision: { kind: "approved", milestone: 2, scope: "fix", ref: "Reviewed plan" } },
      { number: 37, decision: null },
    ],
    omitted: [{ number: 21, reason: "Outside this sample plan." }],
  };
  const previewNow = () => new Date("2026-12-03T12:00:00.000Z");
  const { preview, actions } = previewMembershipPlan(plan, planRaw, planConfig, { now: previewNow });
  assert.deepEqual(preview.errors, []);
  const simulatedRaw = applyMembershipPlan(planRaw, actions, { now: previewNow });
  const planSnapshot = deriveProject(simulatedRaw, planConfig, { now: previewNow });
  const planPreview = {
    fileName: "reviewed-plan.json",
    counts: { decided: 1, undecided: 1, omitted: 1 },
    undecidedIssues: preview.undecidedIssues,
  };
  previewApp = await startServer({ stateDirectory: planStateDirectory, port: 0, snapshot: planSnapshot, planPreview });
  const screenshots = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-plan-preview-shots-"));
  const wideScreenshot = path.join(screenshots, "plan-preview-comments-1440.png");
  const narrowScreenshot = path.join(screenshots, "plan-preview-comments-420.png");
  const planPage = await browser.newPage({ viewport: { width: 1440, height: 1200 }, deviceScaleFactor: 1 });
  await planPage.goto(previewApp.url);
  await planPage.locator('#app[data-ready="true"]').waitFor();
  const banner = planPage.locator("#plan-preview-banner");
  assert.equal(await banner.isVisible(), true);
  assert.match(await banner.textContent(), /Comments made here go to the maintainer\. Nothing is sent to GitHub/);
  assert.match(await banner.textContent(), /reviewed-plan\.json.*1 decided, 1 undecided, 1 omitted/);
  const undecidedRow = planPage.locator("#plan-undecided-list > li");
  assert.equal(await undecidedRow.count(), 1);
  assert.match(await undecidedRow.textContent(), /#37 Prepare the Trailhead map/);
  assert.match(await undecidedRow.textContent(), /Quiet lane.*Ready.*Review the route handoff.*Launch window: After route review/);
  assert.equal(await undecidedRow.locator("a").getAttribute("href"), "https://github.com/example-org/trailhead/issues/37");
  assert.equal(await undecidedRow.locator("a").getAttribute("target"), "_blank");
  assert.deepEqual(JSON.parse(await undecidedRow.getAttribute("data-anchor")), {
    kind: "item", issue: 37, entry: null, label: "#37 Prepare the Trailhead map",
  });
  const plannedMilestone = planPage.locator('#map-view .map-card[data-milestone="2"]');
  assert.equal(await plannedMilestone.count(), 1);
  assert.match(await plannedMilestone.textContent(), /#20 Repair the sample checklist/);
  assert.equal(await planPage.locator("#comment-mode").isVisible(), true);
  for (const label of ["Acknowledge", "Acknowledge all", "Defer it", "Withdraw", "Approve", "Park", "Decline"]) {
    assert.equal(await planPage.getByRole("button", { name: label, exact: true }).count(), 0, `${label} is unavailable on the plan page`);
  }
  assert.equal(await planPage.locator(".entry-actions, .defer-reason, .decision-confirm").count(), 0);
  for (const view of ["map", "queue", "proposed"]) {
    await planPage.locator(`.tab[data-view="${view}"]`).click();
    assert.equal(await banner.isVisible(), true, `the plan banner stays visible in ${view}`);
    assert.equal(await planPage.locator("#plan-undecided").isVisible(), true, `the undecided list stays visible in ${view}`);
  }
  await planPage.locator('.tab[data-view="map"]').click();
  await planPage.locator("#comment-mode").click();
  assert.equal(await planPage.locator("#comment-mode").getAttribute("aria-pressed"), "true");
  assert.equal(await planPage.locator("#comment-mode-bar").isVisible(), true);
  const planStrategy = planPage.locator("#strategy");
  assert.equal(JSON.parse(await planStrategy.getAttribute("data-anchor")).kind, "strategy");

  const startComment = async (anchor, message) => {
    await anchor.click();
    const composer = planPage.getByRole("dialog", { name: "Start a conversation" });
    await composer.locator("textarea").fill(message);
    await composer.getByRole("button", { name: "Send" }).click();
    await planPage.locator(".action-popover").filter({ hasText: message }).waitFor();
    assert.match(await planPage.locator(".action-popover").textContent(), new RegExp(message));
  };

  await planPage.locator('.tab[data-view="queue"]').click();
  await startComment(planStrategy, "Please keep the route safety goal at the top.");
  let planThreads = JSON.parse(fs.readFileSync(path.join(planStateDirectory, "threads.json"), "utf8"));
  const strategyThread = planThreads.threads.find((thread) => thread.anchor.kind === "strategy");
  assert.ok(strategyThread);
  assert.deepEqual(strategyThread.origin, { kind: "plan-preview", fileName: "reviewed-plan.json" });
  await planPage.getByRole("button", { name: "Close conversation" }).click();
  await planPage.locator('.tab[data-view="map"]').click();
  check(true, "plan comment mode supports a distinct strategy conversation");

  await startComment(
    plannedMilestone.locator('.map-issue-row a[data-anchor]').filter({ hasText: "Repair the sample checklist" }),
    "Please keep the repair item in this milestone.",
  );
  planThreads = JSON.parse(fs.readFileSync(path.join(planStateDirectory, "threads.json"), "utf8"));
  const itemThread = planThreads.threads.find((thread) => thread.anchor.issue === 20);
  assert.ok(itemThread);
  assert.deepEqual(itemThread.origin, { kind: "plan-preview", fileName: "reviewed-plan.json" });
  check(true, "plan comment mode is available at 1440 pixels and saves a comment on a planned item");

  await planPage.locator(".action-popover .popover-close").click();
  await startComment(plannedMilestone.locator(".map-count"), "Please move this milestone after the route review.");
  planThreads = JSON.parse(fs.readFileSync(path.join(planStateDirectory, "threads.json"), "utf8"));
  const milestoneThread = planThreads.threads.find((thread) => thread.anchor.kind === "milestone" && thread.anchor.issue === 2);
  assert.ok(milestoneThread);
  assert.deepEqual(milestoneThread.origin, { kind: "plan-preview", fileName: "reviewed-plan.json" });
  await planPage.getByRole("button", { name: "Close conversation" }).click();
  assert.equal(JSON.parse(fs.readFileSync(path.join(planStateDirectory, "threads.json"), "utf8")).threads.find((thread) => thread.id === milestoneThread.id).state, "closed");
  check(true, "plan comment mode starts a milestone conversation and keeps its GitHub actions unavailable");

  replyToThread(planStateDirectory, itemThread.id, "Keep it in milestone two after the route review.");
  await planPage.reload();
  await planPage.locator('#app[data-ready="true"]').waitFor();
  await planPage.locator("#comment-mode").click();
  assert.equal(await planPage.locator("#comment-mode").getAttribute("aria-pressed"), "true");
  const answeredMarker = planPage.locator(".conversation-marker");
  assert.ok(await answeredMarker.count() >= 1, "the answered conversation has a visible badge");
  await answeredMarker.first().click();
  assert.match(await planPage.locator(".action-popover").textContent(), /Keep it in milestone two after the route review/);
  assert.equal(await planPage.locator("#conversation-count").textContent(), "Conversations · 1 open");
  check(true, "a ready-room reply appears in the plan page's open conversation");

  await planPage.screenshot({ path: wideScreenshot, fullPage: true });
  await planPage.setViewportSize({ width: 420, height: 1000 });
  assert.equal(await planPage.locator("#comment-mode").isVisible(), true);
  assert.equal(await planPage.locator("#comment-mode").getAttribute("aria-pressed"), "true");
  assert.equal(await planPage.locator("#comment-mode-bar").isVisible(), true);
  assert.equal(await planPage.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true, "the preview page has no sideways scroll at 420 pixels");
  await planPage.screenshot({ path: narrowScreenshot, fullPage: true });
  check(true, "plan comment mode stays usable at 420 pixels with no sideways scroll");

  console.log(`SCREENSHOT ${wideScreenshot}`);
  console.log(`SCREENSHOT ${narrowScreenshot}`);

  await startComment(undecidedRow.locator("a"), "Keep this issue undecided until the board details are clear.");
  planThreads = JSON.parse(fs.readFileSync(path.join(planStateDirectory, "threads.json"), "utf8"));
  const undecidedThread = planThreads.threads.find((thread) => thread.anchor.issue === 37);
  assert.ok(undecidedThread);
  assert.deepEqual(undecidedThread.origin, { kind: "plan-preview", fileName: "reviewed-plan.json" });
  check(true, "issues with no decision yet accept anchored comments");

  const planPrintPage = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const planPrintUrl = new URL(previewApp.url);
  planPrintUrl.searchParams.set("print", "1");
  await planPrintPage.goto(planPrintUrl.toString());
  await planPrintPage.locator('#app[data-ready="true"]').waitFor();
  assert.equal(await planPrintPage.locator("#plan-preview-banner").isVisible(), true);
  assert.equal(await planPrintPage.locator("#plan-undecided-list > li").count(), 1);
  const planPdf = path.join(root, "plan-preview.pdf");
  await planPrintPage.pdf({ path: planPdf, printBackground: true });
  assert.ok(readPdfPages(planPdf).every((page) => page.hasText));
  if (pdftotextPath) {
    const extracted = spawnSync(pdftotextPath, [planPdf, "-"], { encoding: "utf8" });
    assert.equal(extracted.status, 0, extracted.stderr);
    const pdfText = extracted.stdout.replace(/\s+/g, " ");
    assert.ok(pdfText.includes("Comments made here go to the maintainer. Nothing is sent to GitHub"));
    assert.ok(pdfText.includes("reviewed-plan.json"));
    assert.ok(pdfText.includes("#37 Prepare the Trailhead map"));
    assert.equal(pdfText.includes("Please keep the repair item in this milestone"), false, "plan comments do not change PDF content");
  }
  check(true, "the plan banner and undecided issue are included in the printed PDF without plan comments");

  const notPlacedSnapshot = structuredClone(planSnapshot);
  notPlacedSnapshot.items = notPlacedSnapshot.items.filter((item) => Number(item.number) !== 37);
  notPlacedSnapshot.unplaced = notPlacedSnapshot.unplaced.filter((item) => Number(item.number) !== 37);
  for (const group of ["todo", "unranked", "inProgress", "done"]) {
    if (Array.isArray(notPlacedSnapshot.queue[group]))
      notPlacedSnapshot.queue[group] = notPlacedSnapshot.queue[group].filter((item) => Number(typeof item === "object" ? item.number : item) !== 37);
  }
  fs.writeFileSync(path.join(planStateDirectory, "snapshot.json"), JSON.stringify(notPlacedSnapshot, null, 2) + "\n");
  normalApp = await startServer({ stateDirectory: planStateDirectory, port: 0 });
  const normalPage = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await normalPage.goto(normalApp.url);
  await normalPage.locator('#app[data-ready="true"]').waitFor();
  assert.match(await normalPage.locator('#map-view .map-card[data-milestone="2"]').textContent(), /#20 Repair the sample checklist/);
  const attachedMarker = normalPage.locator(".conversation-marker");
  assert.ok(await attachedMarker.count() >= 1, "the plan conversation attaches to the item on the normal page after a snapshot");
  await attachedMarker.first().click();
  assert.match(await normalPage.locator(".action-popover").textContent(), /Keep it in milestone two after the route review/);
  check(true, "the plan-origin item conversation attaches after apply and a real snapshot");

  await normalPage.locator("#conversation-count").click();
  assert.equal(await normalPage.locator("#conversations-panel").isVisible(), true);
  const unplacedConversation = normalPage.locator(".conversation-menu-row").filter({ hasText: "#37 Prepare the Trailhead map" });
  assert.equal(await unplacedConversation.count(), 1);
  await unplacedConversation.getByRole("button", { name: "Open on the item" }).click();
  assert.match(await normalPage.locator(".action-popover").textContent(), /Keep this issue undecided until the board details are clear/);
  const appliedState = await normalPage.evaluate(async () => (await fetch("/api/state")).json());
  assert.equal(appliedState.snapshot.items.some((item) => Number(item.number) === 37), false);
  check(true, "a comment about an item that remains unplaced stays available from Conversations");

  await planPrintPage.close();
  await planPage.close();
  const workstreamDirectory = path.join(root, "blocked-workstream");
  fs.mkdirSync(workstreamDirectory, { recursive: true });
  const workstreamConfig = configFixture();
  const workstreamSnapshot = deriveProject(blockedWorkstreamRoadmap(), workstreamConfig);
  fs.writeFileSync(path.join(workstreamDirectory, "config.json"), JSON.stringify(workstreamConfig, null, 2) + "\n");
  fs.writeFileSync(path.join(workstreamDirectory, "snapshot.json"), JSON.stringify(workstreamSnapshot, null, 2) + "\n");
  workstreamApp = await startServer({ stateDirectory: workstreamDirectory, port: 0 });
  const workstreamPage = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 });
  const workstreamErrors = [];
  workstreamPage.on("pageerror", (error) => workstreamErrors.push(error.message));
  await workstreamPage.goto(workstreamApp.url);
  await workstreamPage.locator('#app[data-ready="true"]').waitFor();
  await workstreamPage.locator('.tab[data-view="map"]').click();
  const gates = workstreamPage.locator("#map-view .gate-card");
  assert.deepEqual(await gates.evaluateAll((cards) => cards.map((card) => Number(card.dataset.column))), [0, 1, 2, 3]);
  const workstreamBar = workstreamPage.locator('#map-view .milestone-bar[data-milestone="6"]');
  assert.equal(await workstreamBar.getAttribute("data-span"), "4,4");
  assert.equal(await workstreamPage.locator('#map-canvas g.dependency-arrow[data-from="4"][data-to="6"] path.wire').count(), 1);
  const wideLayout = await workstreamPage.evaluate(() => {
    const gate = document.querySelector('#map-view .gate-card[data-milestone="4"]');
    const workstream = document.querySelector('#map-view .milestone-bar[data-milestone="6"]');
    const canvas = document.querySelector("#map-canvas");
    const gateBox = gate.getBoundingClientRect();
    const workstreamBox = workstream.getBoundingClientRect();
    const canvasBox = canvas.getBoundingClientRect();
    return {
      columnStep: workstreamBox.left - gateBox.left,
      workstreamRight: workstreamBox.right,
      canvasRight: canvasBox.right,
      pageWidth: document.documentElement.scrollWidth,
    };
  });
  assert.equal(wideLayout.columnStep, 340, "W occupies the column after gate D");
  assert.ok(wideLayout.workstreamRight <= wideLayout.canvasRight, "the map canvas includes the workstream's column");
  assert.equal(wideLayout.pageWidth <= 1440, true, "the 1440 pixel page has no sideways scroll");
  assert.deepEqual(await inspectMapCollisions(workstreamPage, "#map-view .map-canvas"), { cards: [], arrows: [] });
  assert.deepEqual(workstreamErrors, []);
  check(true, "the 1440 pixel map puts W after D with a dependency arrow and no overlap or page scroll");
  const wideWorkstreamScreenshot = path.join(os.tmpdir(), "ready-room-blocked-workstream-1440.png");
  await workstreamPage.locator("#map-scroll").evaluate((scroll) => { scroll.scrollLeft = scroll.scrollWidth; });
  const wideWorkstreamVisible = await workstreamPage.locator("#map-scroll").evaluate((scroll) => {
    const scrollBox = scroll.getBoundingClientRect();
    const workstreamBox = scroll.querySelector('.milestone-bar[data-milestone="6"]').getBoundingClientRect();
    return workstreamBox.left >= scrollBox.left && workstreamBox.right <= scrollBox.right;
  });
  assert.equal(wideWorkstreamVisible, true, "W is visible in the 1440 pixel map scroller");
  await workstreamPage.locator("#map-view").screenshot({ path: wideWorkstreamScreenshot });

  await workstreamPage.setViewportSize({ width: 420, height: 1000 });
  await workstreamPage.locator("#map-scroll").evaluate((scroll) => {
    const workstream = scroll.querySelector('.milestone-bar[data-milestone="6"]');
    scroll.scrollLeft = Math.max(0, Math.min(scroll.scrollWidth - scroll.clientWidth, workstream.offsetLeft - 50));
  });
  const narrowLayout = await workstreamPage.evaluate(() => {
    const scroll = document.querySelector("#map-scroll");
    const workstream = document.querySelector('#map-view .milestone-bar[data-milestone="6"]');
    const scrollBox = scroll.getBoundingClientRect();
    const workstreamBox = workstream.getBoundingClientRect();
    return {
      pageWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
      workstreamVisible: workstreamBox.left >= scrollBox.left && workstreamBox.right <= scrollBox.right,
    };
  });
  assert.equal(narrowLayout.pageWidth <= narrowLayout.viewportWidth, true, "the 420 pixel page has no sideways scroll");
  assert.equal(narrowLayout.workstreamVisible, true, "W is visible in the 420 pixel map scroller");
  assert.deepEqual(await inspectMapCollisions(workstreamPage, "#map-view .map-canvas"), { cards: [], arrows: [] });
  assert.deepEqual(workstreamErrors, []);
  check(true, "the 420 pixel map keeps W in view without overlap or page scroll");
  const narrowWorkstreamScreenshot = path.join(os.tmpdir(), "ready-room-blocked-workstream-420.png");
  await workstreamPage.locator("#map-view").screenshot({ path: narrowWorkstreamScreenshot });
  console.log(`SCREENSHOT ${wideWorkstreamScreenshot}`);
  console.log(`SCREENSHOT ${narrowWorkstreamScreenshot}`);
  await workstreamPage.close();
  await normalPage.close();
} finally {
  await browser?.close().catch(() => {});
  await app?.close().catch(() => {});
  await emptyApp?.close().catch(() => {});
  await previewApp?.close().catch(() => {});
  await workstreamApp?.close().catch(() => {});
  await normalApp?.close().catch(() => {});
  fs.rmSync(root, { recursive: true, force: true });
}
