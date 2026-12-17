import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { makeRunner, state, item, issue, expectSuccess } from "./helpers.mjs";

const ranked = (number, priority, extra = {}) => item(number, { "Status": "Ready", "Priority milestone": "01 Alpha", "Priority": priority, ...extra.fields }, extra);

test("list pages by the declared cursor and prints milestone priority, status, holds, blockers, and lane", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([
    ranked(1, 100), ranked(2, 200, { fields: { Hold: "Operator", Notes: "Waiting for a reply", "Blocked by": "#90" }, blockedBy: [{ number: 90, title: "Blocker", state: "OPEN" }] }),
    item(3, { Status: "In Progress", "Priority milestone": "02 Beta", Priority: 100, Lane: "Core" }),
  ]));
  const output = runner.json("list", "--json");
  assert.deepEqual(output.map((row) => row.number), [1, 2, 3]);
  assert.equal(output[1].hold, "Operator");
  assert.deepEqual(output[1].blockers, [90]);
  assert.equal(output[2].lane, "Core");
  const calls = runner.getState().calls.filter((call) => call.op === "BacklogItems");
  assert.equal(calls.length, 2, "more than one page was read");
  assert.equal(calls[1].variables.after, "cursor:2", "the declared $after variable supplied the next page");
});

test("guide prints without Git or configuration and doctor reports local state without API calls", (t) => {
  const runner = makeRunner(t);
  runner.setState(state());
  const guide = runner.run("guide", "--print");
  expectSuccess(t, guide);
  assert.match(guide.stdout, /Backlog command guide/);
  const doctor = runner.json("doctor", "--json");
  assert.equal(doctor.tool, "backlog");
  assert.equal(doctor.configuration.status, "configured");
  assert.equal(doctor.registration.status, "not-applicable");
  assert.equal(doctor.workers.status, "not-applicable");
  assert.equal(doctor.projectAccess.status, "not-checked");
  assert.equal(runner.getState().calls.length, 0, "doctor does not call GitHub");
});

test("add and remove approve to and return from the icebox with dry-run output", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([], [issue(12)]));
  const dry = runner.run("add", "12", "--milestone", "Alpha", "--bottom", "--dry-run");
  expectSuccess(t, dry);
  assert.match(dry.stdout, /Add issue #12/);
  assert.equal(runner.getState().project.items.length, 0);
  expectSuccess(t, runner.run("add", "12", "--milestone", "Alpha", "--bottom"));
  let current = runner.getState().project.items[0];
  assert.equal(current.fields.Status, "Ready");
  assert.equal(current.fields["Priority milestone"], "01 Alpha");
  assert.equal(current.fields.Priority, 100);
  expectSuccess(t, runner.run("remove", "12", "--dry-run"));
  assert.equal(runner.getState().project.items.length, 1);
  expectSuccess(t, runner.run("remove", "12"));
  assert.equal(runner.getState().project.items.length, 0);
});

test("repo-qualified references disambiguate issues across configured repositories", (t) => {
  const runner = makeRunner(t);
  runner.config.repositories.push({ owner: "other-org", name: "trailhead" });
  fs.writeFileSync(runner.configFile, JSON.stringify(runner.config, null, 2));
  runner.setState(state([
    ranked(1, 100),
    item(1, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 200 }, { repo: "other-org/trailhead" }),
  ], [issue(1), issue(1, { repo: "other-org/trailhead" })], { repositories: {
    "example-org/trailhead": [issue(1)],
    "other-org/trailhead": [issue(1, { repo: "other-org/trailhead" })],
  } }));
  const ambiguous = runner.run("remove", "1", "--dry-run");
  assert.notEqual(ambiguous.status, 0);
  assert.match(ambiguous.all, /ambiguous across configured repositories/);
  const qualified = runner.run("remove", "other-org/trailhead#1", "--dry-run");
  expectSuccess(t, qualified);
  assert.match(qualified.stdout, /Remove other-org\/trailhead#1/);
});

test("move sets a milestone and priority, keeping priority gaps and renumbering only when no gap remains", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([
    ranked(1, 100), ranked(2, 101), ranked(3, 400),
    item(4, { Status: "Ready", "Priority milestone": "02 Beta", Priority: 100 }),
  ]));
  const dry = runner.run("move", "3", "--milestone", "Alpha", "--before", "2", "--dry-run");
  expectSuccess(t, dry);
  assert.match(dry.stdout, /Renumber #2 to 300/);
  assert.equal(runner.getState().project.items.find((row) => row.id === "item-3").fields.Priority, 400);
  expectSuccess(t, runner.run("move", "3", "--milestone", "Alpha", "--before", "2"));
  let current = runner.getState().project.items;
  assert.equal(current.find((row) => row.id === "item-1").fields.Priority, 100);
  assert.equal(current.find((row) => row.id === "item-3").fields.Priority, 200);
  assert.equal(current.find((row) => row.id === "item-2").fields.Priority, 300);
  expectSuccess(t, runner.run("move", "3", "--milestone", "Beta", "--bottom"));
  const moved = runner.getState().project.items.find((row) => row.id === "item-3");
  assert.equal(moved.fields["Priority milestone"], "02 Beta");
  assert.equal(moved.fields.Priority, 200);
});

test("holds preserve operator priority and clear removes only the selected hold", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([ranked(1, 100)]));
  expectSuccess(t, runner.run("hold", "set", "1", "--by", "fleet", "--note", "Wait for a check", "--dry-run"));
  assert.equal(runner.getState().project.items[0].fields.Hold, undefined);
  expectSuccess(t, runner.run("hold", "set", "1", "--by", "operator", "--note", "Wait for approval"));
  expectSuccess(t, runner.run("hold", "set", "1", "--by", "fleet", "--note", "Wait for a check"));
  assert.equal(runner.getState().project.items[0].fields.Hold, "Operator");
  expectSuccess(t, runner.run("hold", "clear", "1"));
  assert.equal(runner.getState().project.items[0].fields.Hold, "Operator", "clearing a Fleet hold leaves an Operator hold");
  assert.match(runner.getState().project.items[0].fields.Notes, /Hold by Operator: Wait for approval/);
  expectSuccess(t, runner.run("hold", "clear", "1", "--by", "operator"));
  assert.equal(runner.getState().project.items[0].fields.Hold, undefined);
  assert.doesNotMatch(runner.getState().project.items[0].fields.Notes || "", /Hold by Operator/);
});

test("depend add and remove write native blocked-by relationships through the configured repository", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([ranked(1, 100)], [issue(1), issue(2)]));
  expectSuccess(t, runner.run("depend", "add", "1", "--blocked-by", "2", "--dry-run"));
  assert.equal(runner.getState().repositories["example-org/trailhead"][0].blockedBy.length, 0);
  expectSuccess(t, runner.run("depend", "add", "1", "--blocked-by", "2"));
  assert.equal(runner.getState().repositories["example-org/trailhead"][0].blockedBy[0].number, 2);
  expectSuccess(t, runner.run("depend", "remove", "1", "--blocked-by", "2"));
  assert.equal(runner.getState().repositories["example-org/trailhead"][0].blockedBy.length, 0);
});

test("milestone add, rename, describe, and order resubmit all option ids and preserve item values", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([ranked(1, 100), item(2, { Status: "Ready", "Priority milestone": "02 Beta", Priority: 100 })]));
  const dry = runner.run("milestone", "add", "--name", "Gamma", "--before", "Alpha", "--description", "Gamma done", "--dry-run");
  expectSuccess(t, dry);
  expectSuccess(t, runner.run("milestone", "add", "--name", "Gamma", "--before", "Alpha", "--description", "Gamma done"));
  let current = runner.getState();
  const milestoneOptions = current.project.fields.nodes.find((field) => field.name === "Priority milestone").options;
  assert.deepEqual(milestoneOptions.map((option) => option.name), ["01 Gamma", "02 Alpha", "03 Beta"]);
  assert.deepEqual(milestoneOptions.map((option) => option.color), ["GRAY", "PURPLE", "ORANGE"], "new option gets the default color while existing colors are retained");
  assert.equal(current.project.items.find((row) => row.id === "item-1").fields["Priority milestone"], "02 Alpha");
  const beforeIds = current.project.fields.nodes.find((field) => field.name === "Priority milestone").options.map((option) => option.id);
  expectSuccess(t, runner.run("milestone", "rename", "Alpha", "--name", "Launch"));
  current = runner.getState();
  assert.equal(current.project.items.find((row) => row.id === "item-1").fields["Priority milestone"], "02 Launch");
  const renameCall = current.calls.filter((call) => call.op === "UpdateMilestoneOptions").at(-1);
  assert.deepEqual(renameCall.variables.options.map((option) => option.id), beforeIds);
  assert.deepEqual(renameCall.variables.options.map((option) => option.color), ["GRAY", "PURPLE", "ORANGE"]);
  const dryDescribe = runner.run("milestone", "describe", "Launch", "--text", "A proposed description.", "--dry-run");
  expectSuccess(t, dryDescribe);
  assert.match(dryDescribe.stdout, /Dry run/);
  assert.equal(runner.getState().project.fields.nodes.find((field) => field.name === "Priority milestone").options.find((option) => option.name === "02 Launch").description, "Alpha done");
  expectSuccess(t, runner.run("milestone", "describe", "Launch", "--text", "The launch is complete."));
  const dryOrder = runner.run("milestone", "order", "Beta", "Gamma", "Launch", "--dry-run");
  expectSuccess(t, dryOrder);
  assert.deepEqual(runner.getState().project.fields.nodes.find((field) => field.name === "Priority milestone").options.map((option) => option.name), ["01 Gamma", "02 Launch", "03 Beta"]);
  expectSuccess(t, runner.run("milestone", "order", "Beta", "Launch", "Gamma"));
  current = runner.getState();
  const optionField = current.project.fields.nodes.find((field) => field.name === "Priority milestone");
  assert.deepEqual(optionField.options.map((option) => option.name), ["01 Beta", "02 Launch", "03 Gamma"]);
  assert.equal(current.project.items.find((row) => row.id === "item-1").fields["Priority milestone"], "02 Launch");
  assert.equal(optionField.options.find((option) => option.name === "02 Launch").description, "The launch is complete.");
  const orderCall = current.calls.filter((call) => call.op === "UpdateMilestoneOptions").at(-1);
  assert.equal(orderCall.variables.options.length, 3);
  assert.ok(orderCall.variables.options.every((option) => option.id));
});

test("next orders eligible work and reports trackers, holds, assigned lanes, blockers, and partial dependency reads", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([
    ranked(1, 200), ranked(2, 100, { fields: { Hold: "Fleet" } }),
    ranked(3, 300, { fields: { Lane: "Core" } }),
    ranked(4, 400, { blockedByIncomplete: true }),
    item(5, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 500 }, { labels: ["tracker"] }),
    ranked(6, 600, { blockedBy: [{ number: 90, title: "Open blocker", state: "OPEN" }] }),
    ranked(7, 150),
  ]));
  const result = runner.json("next", "--lane", "Core", "--count", "3", "--json");
  assert.deepEqual(result.candidates.map((row) => row.number), [7, 1]);
  assert.equal(result.candidates[0].requestedLane, "Core");
  assert.equal(result.unknown[0].number, 4);
  assert.equal(result.unknown[0].repository, "example-org/trailhead");
  assert.equal(result.unknown[0].reason, "blocked-by read is incomplete");
  assert.ok(result.excluded.some((row) => row.number === 2 && row.reason.includes("held")));
  assert.ok(result.excluded.some((row) => row.number === 3 && row.reason.includes("Lane")));
  assert.ok(result.excluded.some((row) => row.number === 5 && row.reason === "tracker"));
  assert.ok(result.excluded.some((row) => row.number === 6 && row.reason.includes("#90")));
  assert.match(result.note, /intended recipient context/);
});

test("next picks ranked delivery issues by milestone number and then numeric priority", (t) => {
  const runner = makeRunner(t);
  const fixture = state([
    ranked(1, 20),
    ranked(2, 3, { fields: { "Priority milestone": "02 Beta" } }),
    ranked(3, 10, { parent: 8, blockedBy: [{ number: 90, state: "CLOSED" }] }),
    ranked(4, 1, { blockedBy: [{ number: 91, state: "OPEN" }] }),
    ranked(5, 2, { fields: { Status: "In Progress" } }),
    ranked(6, null),
    ranked(7, 1, { fields: { "Priority milestone": null } }),
    ranked(8, 0, { labels: ["tracker"], subIssues: [3, 9] }),
    ranked(9, 0, { labels: ["tracker"], parent: 8 }),
  ]);
  fixture.project.items.push(ranked(10, 0));
  fixture.project.items.at(-1).issue.labelsIncomplete = true;
  fixture.project.fields.nodes.find((field) => field.name === "Priority milestone").options.reverse();
  runner.setState(fixture);

  const result = runner.json("next", "--count", "10", "--json");
  assert.deepEqual(result.candidates.map((row) => row.number), [3, 1, 2]);
  assert.ok(result.excluded.some((row) => row.number === 6 && row.reason === "missing numeric priority"));
  assert.ok(result.excluded.some((row) => row.number === 7 && row.reason === "missing numbered milestone"));
  assert.ok(result.excluded.some((row) => row.number === 8 && row.reason === "tracker"));
  assert.ok(result.excluded.some((row) => row.number === 9 && row.reason === "tracker"));
  assert.deepEqual(result.unknown.map(({ number, reason }) => [number, reason]), [
    [10, "label read is incomplete"],
  ]);
});

test("next withholds a delivery when a tracker ancestor has an open native blocker", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([
    ranked(1, 1, { parent: 8 }),
    ranked(2, 2),
    ranked(8, 0, { labels: ["tracker"], parent: 9 }),
  ], [
    issue(9, { labels: ["tracker"], blockedBy: [{ number: 90, state: "OPEN" }] }),
  ]));

  const result = runner.json("next", "--json");
  assert.deepEqual(result.candidates.map((row) => row.number), [2]);
  assert.ok(result.excluded.some((row) => row.number === 1 && row.reason === "tracker #9 blocked by #90"));
});

test("check reports all nine hygiene rules and fix changes only Blocked by from complete reads", (t) => {
  const runner = makeRunner(t);
  runner.setState(state([
    item(1, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 100, "Blocked by": "#999", Notes: "preserve", Lane: "Keep" }, { blockedBy: [{ number: 2, title: "Later", state: "OPEN" }] }),
    ranked(2, 300), ranked(3, 300),
    item(4, { Status: "In Progress", "Priority milestone": "01 Alpha", Priority: 100, Hold: "Fleet", "Blocked by": "#77" }, { blockedByIncomplete: true }),
    item(5, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 100 }, { blockedBy: [{ number: 6, title: "Cycle", state: "OPEN" }] }),
    item(6, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 200 }, { blockedBy: [{ number: 5, title: "Cycle", state: "OPEN" }] }),
    item(7, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 500 }, { blockedBy: [{ number: 99, title: "Icebox", state: "OPEN" }] }),
    item(8, { Status: "In Progress", Hold: "Operator" }),
    item(9, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 900 }, { state: "CLOSED" }),
    item(10, { Status: "Done", "Priority milestone": "01 Alpha", Priority: 1000 }),
    item(11, { Status: "Ready", "Priority milestone": "01 Alpha", Priority: 20 }, { labels: ["tracker"] }),
  ]));
  const result = runner.json("check", "--json");
  const rules = new Set(result.map((row) => row.rule));
  const expectedRules = ["missing-rank", "duplicate-priority", "rank-before-blocker", "dependency-cycle", "blocked-by-stale", "hold-no-notes", "icebox-blocker", "in-progress-no-lane", "status-state-mismatch"];
  for (const expected of expectedRules) assert.ok(rules.has(expected), `expected rule ${expected}`);
  assert.equal(rules.size, 9, "check reports exactly the nine documented hygiene rules");
  const before = runner.getState();
  const dry = runner.run("check", "--fix", "--dry-run");
  expectSuccess(t, dry);
  assert.match(dry.stdout, /Dry run/);
  assert.equal(runner.getState().project.items.find((row) => row.id === "item-1").fields["Blocked by"], "#999");
  const jsonDry = runner.json("check", "--fix", "--dry-run", "--json");
  assert.equal(jsonDry.dryRun, true);
  assert.ok(jsonDry.changes.every((change) => change.field === "Blocked by"));
  assert.equal(runner.getState().project.items.find((row) => row.id === "item-1").fields["Blocked by"], "#999");
  const fixed = runner.run("check", "--fix");
  expectSuccess(t, fixed);
  const after = runner.getState();
  assert.equal(after.project.items.find((row) => row.id === "item-1").fields.Notes, "preserve");
  assert.equal(after.project.items.find((row) => row.id === "item-1").fields.Lane, "Keep");
  assert.equal(after.project.items.find((row) => row.id === "item-1").fields["Blocked by"], "#2");
  assert.equal(after.project.items.find((row) => row.id === "item-4").fields["Blocked by"], "#77", "partial read did not clear an existing value");
  const fixCalls = after.calls.slice(before.calls.length).filter((call) => call.op.startsWith("BacklogSet"));
  assert.ok(fixCalls.length > 0);
  assert.ok(fixCalls.every((call) => call.op === "BacklogSetText" && call.variables.field === "f-blocked"), "fix writes only the Blocked by field");
});
