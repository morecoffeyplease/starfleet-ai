import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { startServer } from "../lib/server.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const fixture = path.join(here, "fixtures");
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

try {
  const stateDirectory = makeState("trailhead");
  app = await startServer({ stateDirectory, port: 0 });
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined,
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const errors = [];
  const requests = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (request) => requests.push(request.url()));
  await page.goto(app.url);
  await page.locator('#app[data-ready="true"]').waitFor();
  assert.equal(await page.locator("#app").getAttribute("data-section-errors"), "0");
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
  assert.equal(await page.locator('#proposed-view button[disabled][title="Available in a later version"]').count() > 0, true);
  assert.match(await page.locator('#proposed-items [data-proposed-item="4001"]').textContent(), /Added under Complete the trail \(#104\)/);
  assert.match(await page.locator("#parked-items .parked-row").first().textContent(), /Comes back: Complete the trail \(#104\)/);
  check(true, "Proposed lists three decisions and two parked items with milestone titles and disabled actions");
  const proposalControls = await page.locator("#proposed-items .proposal").evaluateAll((cards) => cards.every((card) => {
    const disabledLabels = [...card.querySelectorAll("button[disabled]")].map((button) => button.textContent.trim());
    return ["Approve", "Park until", "Not for this roadmap", "Reply"].every((label) => disabledLabels.includes(label)) && card.querySelector("textarea[disabled]");
  }));
  assert.equal(proposalControls, true);
  check(true, "each proposal has three disabled decisions and a disabled reply box");
  assert.match(await page.locator('#proposed-items [data-proposed-item="4001"]').textContent(), /Could we offer a printed route card for visitors\?/);
  check(true, "a proposal card shows its anchored conversation opening message");

  await page.locator('.tab[data-view="map"]').click();
  await page.locator("#map-view .gate-card").first().click();
  assert.equal(await page.locator("#drill-view").isVisible(), true);
  assert.equal(await page.locator("#drill-items .item-row").count() > 0, true);
  await page.locator("#back-to-map").click();
  assert.equal(await page.locator("#map-view").isVisible(), true);
  check(true, "milestone drill-in opens and returns to the map");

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
  assert.equal(await printPage.locator("#app").getAttribute("data-section-errors"), "0");
  assert.equal(await printPage.title(), "Ready Room roadmap");
  for (const selector of ["#briefing", "#map-view", "#queue-view", "#proposed-view"])
    assert.equal(await printPage.locator(selector).isVisible(), true, `${selector} should be visible in print mode`);
  assert.deepEqual(printRequests.filter((route) => route === "/api/state" || route === "/api/events"), []);
  const printMapFits = await printPage.evaluate(() => {
    const map = document.querySelector("#map-canvas").getBoundingClientRect();
    const content = document.querySelector(".wrap").getBoundingClientRect();
    return map.width <= content.width + 1;
  });
  assert.equal(printMapFits, true);
  assert.deepEqual(printErrors, []);
  check(true, "print mode draws inline without API requests, shows all views, fits the map, and sets the export title");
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
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined,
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
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined,
  });
  const nullPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const nullErrors = [];
  nullPage.on("pageerror", (error) => nullErrors.push(error.message));
  await nullPage.goto(nullApp.url);
  await nullPage.locator('#app[data-ready="true"]').waitFor();
  assert.equal(await nullPage.locator("#app").getAttribute("data-section-errors"), "0");
  assert.deepEqual(nullErrors, []);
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
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined,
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
