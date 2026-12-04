import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { planPlacement, planRemoval } from "../lib/decisions.mjs";
import { deriveProject } from "../lib/derive.mjs";
import { applyMembershipPlan, createStartingPlan, parseMembershipPlan, previewMembershipPlan } from "../lib/membership-plan.mjs";
import { membershipCommand, membershipPlanCommand } from "../lib/membership-commands.mjs";
import { configFixture, fakeGhRun, rawFixture } from "./helpers.mjs";
import { main } from "../bin/ready-room.mjs";

const repo = "example-org/trailhead";
const now = () => new Date("2026-12-01T12:00:00.000Z");

function issue(number, fields = {}) {
  return {
    number, title: `Trailhead issue ${number}`, url: `https://github.com/${repo}/issues/${number}`,
    state: "OPEN", labels: [], parent: null, subIssues: [], comments: [], body: "", blockedBy: [], blocking: [], crossReferences: [],
    ...fields,
  };
}

function milestone(number, children = []) {
  return issue(number, { title: `Trailhead milestone ${number}`, labels: ["ready-room:milestone"], subIssues: children });
}

function approvalComment(scope = "fix", ref = "Roadmap") {
  return { authorAssociation: "OWNER", body: `ready-room: approved\nby: Operator\non: 2026-12-01\nscope: ${scope}\nref: ${ref}`, createdAt: "2026-12-01T00:00:00Z" };
}

function statefulGitHub(rows) {
  const issues = new Map(rows.map((row) => [row.number, structuredClone(row)]));
  const calls = [];
  let failMatch = null;
  let dropMatch = null;
  const dbId = (number) => 100_000 + number;
  const numberForId = (id) => Number(id) - 100_000;
  const findIssueNumber = (resource) => Number(resource.match(/\/issues\/(\d+)/)?.[1]);
  const runner = async (_command, args, options = {}) => {
    const method = args[args.indexOf("--method") + 1];
    const resource = args[1];
    const body = options.input ? JSON.parse(options.input) : undefined;
    calls.push({ method, resource, body });
    if (failMatch?.(method, resource, body)) throw Object.assign(new Error("HTTP 500: fake failure"), { status: 1, stderr: "HTTP 500: fake failure" });
    if (method === "GET" && /\/issues\/\d+$/.test(resource)) {
      const number = findIssueNumber(resource);
      return JSON.stringify({ id: dbId(number), number });
    }
    if (method === "POST" && /\/issues\/\d+\/labels$/.test(resource)) {
      if (!dropMatch?.(method, resource, body)) {
        const target = issues.get(findIssueNumber(resource));
        target.labels = [...new Set([...(target.labels || []), ...(body.labels || [])])];
      }
      return "{}";
    }
    if (method === "POST" && /\/repos\/[^/]+\/[^/]+\/labels$/.test(resource)) return "{}";
    if (method === "DELETE" && /\/issues\/\d+\/labels\//.test(resource)) {
      const target = issues.get(findIssueNumber(resource));
      const name = decodeURIComponent(resource.split("/labels/").at(-1));
      target.labels = (target.labels || []).filter((label) => label !== name);
      return "{}";
    }
    if (method === "POST" && /\/issues\/\d+\/comments$/.test(resource)) {
      const target = issues.get(findIssueNumber(resource));
      if (!dropMatch?.(method, resource, body)) target.comments.push({ authorAssociation: "OWNER", body: body.body, createdAt: "2026-12-01T12:00:00Z" });
      return "{}";
    }
    if (method === "POST" && /\/issues\/\d+\/sub_issues$/.test(resource)) {
      const parentNumber = findIssueNumber(resource);
      const childNumber = numberForId(body.sub_issue_id);
      const child = issues.get(childNumber);
      const oldParent = Number(child.parent?.number || 0);
      if (body.replace_parent && oldParent) {
        const old = issues.get(oldParent);
        old.subIssues = old.subIssues.filter((number) => number !== childNumber);
      }
      child.parent = { number: parentNumber };
      const parent = issues.get(parentNumber);
      if (!parent.subIssues.includes(childNumber)) parent.subIssues.push(childNumber);
      return "{}";
    }
    if (method === "DELETE" && /\/issues\/\d+\/sub_issue$/.test(resource)) {
      const parentNumber = findIssueNumber(resource);
      const childNumber = numberForId(body.sub_issue_id);
      issues.get(parentNumber).subIssues = issues.get(parentNumber).subIssues.filter((number) => number !== childNumber);
      issues.get(childNumber).parent = null;
      return "{}";
    }
    throw new Error(`Unrecognized fake GitHub request: ${method} ${resource}`);
  };
  return {
    issues, calls, run: runner,
    readIssue: async (_run, number) => {
      const value = issues.get(Number(number));
      if (!value) throw Object.assign(new Error(`Issue #${number} is missing.`), { code: "GITHUB_ISSUE_NOT_FOUND" });
      return structuredClone(value);
    },
    readProject: async () => ({ issues: [...issues.values()].map((value) => structuredClone(value)), pullRequests: [], boardByIssue: {}, lanesByIssue: {}, asks: [] }),
    failWhen(predicate) { failMatch = predicate; },
    dropWhen(predicate) { dropMatch = predicate; },
  };
}

function createState() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-membership-"));
  const directory = path.join(root, "trailhead");
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  return { root, directory };
}

async function invokeMembership(gh, command, args, extra = {}) {
  let stdout = "";
  let stderr = "";
  const status = await membershipCommand(command, {
    project: "trailhead", state: extra.state, json: true, ...extra.flags,
  }, args, {
    run: gh.run, readIssue: gh.readIssue, now,
    writeStdout: (text) => { stdout += text; }, writeStderr: (text) => { stderr += text; },
  });
  return { status, stdout, stderr, report: JSON.parse(stdout || stderr || "{}") };
}

test("starting plan includes board rows and labelled issues without approving either", () => {
  const config = configFixture();
  const raw = {
    issues: [milestone(1), issue(10, { labels: ["ready-room:proposed"] })],
    boardByIssue: { 10: { lane: "Release path" }, 20: { dispatch: "Ready" } },
  };
  const plan = createStartingPlan(raw, config);
  assert.deepEqual(plan.issues.map((row) => row.number), [1, 10, 20]);
  const milestoneRow = plan.issues.find((row) => row.number === 1);
  assert.equal(milestoneRow.title, "Trailhead milestone 1");
  assert.deepEqual(milestoneRow.labels, ["ready-room:milestone"]);
  assert.equal(plan.issues.find((row) => row.number === 10).decision, null);
  assert.equal(plan.issues.find((row) => row.number === 10).title, "Trailhead issue 10");
  assert.deepEqual(plan.issues.find((row) => row.number === 10).labels, ["ready-room:proposed"]);
  assert.equal(plan.issues.find((row) => row.number === 10).parent, null);
  assert.equal(plan.issues.find((row) => row.number === 10).milestone, null);
  assert.equal(plan.issues.find((row) => row.number === 20).decision, null);
  assert.deepEqual(plan.issues.find((row) => row.number === 20).board, { dispatch: "Ready" });
});

test("plan preview reports every category, keeps an in-milestone parent, and refuses conflicts", () => {
  const config = configFixture();
  const first = milestone(1, [10]);
  const second = milestone(2);
  const parent = issue(10, { parent: { number: 1 }, subIssues: [11, 12, 17] });
  const kept = issue(11, { labels: ["ready-room:approved"], parent: { number: 10 }, comments: [approvalComment()] });
  const conflict = issue(12, { parent: { number: 10 } });
  const alternateParent = issue(13, { parent: { number: 1 } });
  const closed = issue(14, { state: "CLOSED" });
  const omitted = issue(17, { labels: ["ready-room:approved"], parent: { number: 1 }, subIssues: [18] });
  const raw = { issues: [first, second, parent, kept, conflict, closed, issue(15), issue(16), alternateParent, omitted, issue(18, { parent: { number: 17 } })], boardByIssue: { 10: { lane: "Core" }, 90: { lane: "Quiet" } } };
  const plan = parseMembershipPlan(JSON.stringify({
    version: 1, project: config.name, repo: config.repo,
    issues: [
      { number: 11, decision: { kind: "approved", parent: 13, scope: "fix", ref: "Roadmap" } },
      { number: 12, decision: { kind: "approved", milestone: 2, scope: "fix", ref: "Roadmap" } },
      { number: 14, decision: { kind: "proposed" } },
      { number: 10, decision: { kind: "approved", parent: 11, scope: "fix", ref: "Roadmap" } },
      { number: 16, decision: null },
      { number: 15, decision: { kind: "approved", milestone: 999, scope: "fix", ref: "Roadmap" } },
    ],
    omitted: [{ number: 17, reason: "Outside the agreed roadmap." }, { number: 88, reason: "No longer needed." }],
  }), config);
  const { preview } = previewMembershipPlan(plan, raw, config, { now });
  assert.deepEqual(preview.boardUnmentioned, [90]);
  assert.deepEqual(preview.missing, [88, 999]);
  assert.deepEqual(preview.closed, [14]);
  assert.deepEqual(preview.undecided, [16]);
  assert.equal(preview.keptLinks[0].issue, 11);
  assert.equal(preview.keptLinks[0].parent, 10);
  assert(preview.keptChildLinks.some((row) => row.parent === 17 && row.child === 18));
  assert.equal(preview.parentConflicts[0].issue, 12);
  assert(preview.errors.some((error) => /would create a parent cycle/.test(error.message)));
  assert(preview.errors.some((error) => /Create milestone issues manually/.test(error.message)));
  assert(preview.calls.some((row) => row.issue === 17 && row.kind === "omit"));
});

test("a plan can place a parent and its already attached children in either row order", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const config = configFixture();
  const planPath = path.join(state.root, "nested-plan.json");
  const parentRow = { number: 10, decision: { kind: "approved", milestone: 1, scope: "fix", ref: "Reviewed plan" } };
  const childRows = [11, 12].map((number) => ({ number, decision: { kind: "approved", parent: 10, scope: "fix", ref: "Reviewed plan" } }));
  const rowOrders = [[...childRows, parentRow], [parentRow, ...childRows]];

  for (const rows of rowOrders) {
    const plan = { version: 1, project: config.name, repo: config.repo, issues: rows, omitted: [] };
    fs.writeFileSync(planPath, JSON.stringify(plan, null, 2) + "\n");
    const gh = statefulGitHub([
      milestone(1),
      issue(10, { subIssues: [11, 12] }),
      issue(11, { parent: { number: 10 } }),
      issue(12, { parent: { number: 10 } }),
    ]);
    let page = null;
    let pageOutput = "";
    const pageStatus = await main(["plan", "page", "--project", "trailhead", "--file", planPath, "--state", state.root], {
      run: gh.run,
      readIssue: gh.readIssue,
      readProject: gh.readProject,
      now,
      servePlanPage: async (_flags, preview) => { page = preview; },
      writeStdout: (value) => { pageOutput += value; },
      writeStderr() {},
    });
    assert.equal(pageStatus, 0, pageOutput);
    assert.ok(page);
    const pageItems = new Map(page.snapshot.items.map((item) => [item.number, item]));
    assert.deepEqual([10, 11, 12].map((number) => [pageItems.get(number).milestone, pageItems.get(number).parent]), [[1, 1], [1, 10], [1, 10]]);
    assert.deepEqual(page.snapshot.milestones.find((item) => item.number === 1).items, [10, 11, 12]);

    let stdout = "";
    let stderr = "";
    const apply = () => membershipPlanCommand("apply", { project: "trailhead", state: state.root, file: planPath, json: true }, {
      run: gh.run,
      readIssue: gh.readIssue,
      readProject: gh.readProject,
      now,
      writeStdout: (value) => { stdout += value; },
      writeStderr: (value) => { stderr += value; },
    });
    const status = await apply();
    const report = JSON.parse(stdout || stderr);
    assert.equal(status, 0, JSON.stringify(report));
    assert.deepEqual(report.applied.map((row) => row.number), [10, 11, 12]);
    assert.deepEqual(report.parentConflicts, []);
    assert(childRows.every(({ number }) => report.keptLinks.some((link) => link.issue === number && link.parent === 10)));
    assert.equal(gh.calls.some((call) => call.method === "POST" && call.resource.endsWith("/issues/10/sub_issues")), false);
    const parentPlacementCall = gh.calls.findIndex((call) => call.method === "POST" && call.resource.endsWith("/issues/1/sub_issues"));
    const firstChildWrite = gh.calls.findIndex((call) => /\/issues\/(11|12)\//.test(call.resource));
    assert(parentPlacementCall >= 0);
    assert(firstChildWrite > parentPlacementCall);

    const callCount = gh.calls.length;
    stdout = "";
    stderr = "";
    const repeatedStatus = await apply();
    const repeated = JSON.parse(stdout || stderr);
    assert.equal(repeatedStatus, 0, JSON.stringify(repeated));
    assert.equal(gh.calls.length, callCount);
    assert(repeated.applied.every((row) => row.status === "already done"));
  }
});

test("same-plan parents outside milestones and planned parent cycles name affected issues", () => {
  const config = configFixture();
  const outsidePlan = parseMembershipPlan(JSON.stringify({
    version: 1, project: config.name, repo: config.repo,
    issues: [
      { number: 11, decision: { kind: "approved", parent: 10, scope: "fix", ref: "Reviewed plan" } },
      { number: 10, decision: { kind: "approved", parent: 30, scope: "fix", ref: "Reviewed plan" } },
    ],
    omitted: [],
  }), config);
  const outside = previewMembershipPlan(outsidePlan, { issues: [milestone(1), issue(10), issue(11), issue(30)], boardByIssue: {} }, config, { now }).preview;
  assert(outside.errors.some((error) => error.issue === 11 && /Issue #11/.test(error.message) && /not inside a milestone/.test(error.message)));

  const cyclePlan = parseMembershipPlan(JSON.stringify({
    version: 1, project: config.name, repo: config.repo,
    issues: [
      { number: 11, decision: { kind: "approved", parent: 10, scope: "fix", ref: "Reviewed plan" } },
      { number: 10, decision: { kind: "approved", parent: 11, scope: "fix", ref: "Reviewed plan" } },
    ],
    omitted: [],
  }), config);
  const cycle = previewMembershipPlan(cyclePlan, { issues: [milestone(1), issue(10), issue(11)], boardByIssue: {} }, config, { now }).preview;
  assert(cycle.errors.some((error) => error.issue === 10 && /Issue #10/.test(error.message) && /parent cycle/.test(error.message)));
  assert(cycle.errors.some((error) => error.issue === 11 && /Issue #11/.test(error.message) && /parent cycle/.test(error.message)));
});

test("plan preview reports a GitHub missing-issue response as a row error", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const number = 99999999;
  const planPath = path.join(state.root, "missing-issue-plan.json");
  fs.writeFileSync(planPath, JSON.stringify({
    version: 1, project: "Trailhead", repo,
    issues: [{ number, decision: null }], omitted: [],
  }, null, 2) + "\n");
  const run = fakeGhRun({ issues: [], pullRequests: [], lanesByIssue: {} });
  let stdout = "";
  const status = await membershipPlanCommand("preview", { project: "trailhead", state: state.root, file: planPath, json: true }, {
    run,
    now,
    writeStdout: (value) => { stdout += value; },
    writeStderr() {},
  });
  const preview = JSON.parse(stdout);
  assert.equal(status, 1);
  assert.deepEqual(preview.missing, [number]);
  assert.deepEqual(preview.errors, [{ issue: number, message: `Issue #${number} does not exist.` }]);
});

test("closed issues and targets stay informational and decided issues are placed", () => {
  const config = configFixture();
  const closedMilestone = milestone(2, [3]);
  closedMilestone.state = "CLOSED";
  const raw = { issues: [
    milestone(1),
    closedMilestone,
    issue(3, { state: "CLOSED", parent: { number: 2 } }),
    issue(10, { state: "CLOSED" }),
    issue(11, { state: "CLOSED" }),
    issue(12),
  ], boardByIssue: {} };
  const plan = parseMembershipPlan(JSON.stringify({
    version: 1, project: config.name, repo: config.repo,
    issues: [
      { number: 10, decision: { kind: "approved", milestone: 2, scope: "fix", ref: "Roadmap" } },
      { number: 11, decision: null },
      { number: 12, decision: { kind: "approved", parent: 3, scope: "fix", ref: "Roadmap" } },
    ],
    omitted: [],
  }), config);
  const { preview } = previewMembershipPlan(plan, raw, config, { now });
  assert.deepEqual(preview.closed, [2, 3, 10, 11]);
  assert.deepEqual(preview.undecided, [11]);
  assert.deepEqual(preview.errors, []);
  assert(preview.calls.some((row) => row.issue === 10 && row.kind === "approved"));
  assert(preview.calls.some((row) => row.issue === 12 && row.parent === 3));
});

test("existing non-milestone targets name the missing label instead of appearing missing", () => {
  const config = configFixture();
  const raw = { issues: [milestone(1), issue(2), issue(3), issue(4), issue(5)], boardByIssue: {} };
  const plan = parseMembershipPlan(JSON.stringify({
    version: 1, project: config.name, repo: config.repo,
    issues: [
      { number: 3, decision: { kind: "approved", milestone: 2, scope: "fix", ref: "Roadmap" } },
      { number: 4, decision: { kind: "proposed", suggestedMilestone: 2 } },
      { number: 5, decision: { kind: "approved", milestone: 99999999, scope: "fix", ref: "Roadmap" } },
    ],
    omitted: [],
  }), config);
  const { preview } = previewMembershipPlan(plan, raw, config, { now });
  assert.deepEqual(preview.missing, [99999999]);
  assert(preview.errors.some((error) => error.issue === 3 && /Issue #2 exists but is not a milestone issue.*ready-room:milestone/.test(error.message)));
  assert(preview.errors.some((error) => error.issue === 4 && /Issue #2 exists but is not a milestone issue.*ready-room:milestone/.test(error.message)));
  assert(preview.errors.some((error) => error.issue === 5 && error.message === "Milestone #99999999 does not exist. Create milestone issues manually before apply."));
});

test("malformed plans report a line and a reason", () => {
  const config = configFixture();
  const malformed = `{
  "version": 1,
  "project": "Trailhead",
  "repo": "${repo}",
  "issues": [
    { "number": 10, "decision": { "kind": "unknown" } }
  ],
  "omitted": []
}`;
  assert.throws(() => parseMembershipPlan(malformed, config), /Plan line 6: decision kind must be approved, investigate-only, or proposed/);
  assert.throws(() => parseMembershipPlan("{\n  bad\n}", config), /Plan line 2: invalid JSON/);
});

test("add batches new and partly completed placements, reads them back, and repeats with no writes", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([
    milestone(1),
    issue(10),
    issue(11, { labels: ["ready-room:approved"], comments: [approvalComment("fix", "Roadmap intake")] }),
  ]);
  const first = await invokeMembership(gh, "add", ["10", "11"], {
    state: state.root,
    flags: { milestone: "1", scope: "fix", ref: "Roadmap intake" },
  });
  assert.equal(first.status, 0, first.stderr);
  assert.deepEqual(first.report.issues.map((row) => row.number), [10, 11]);
  assert(first.report.issues.every((row) => Object.values(row.readback).every(Boolean)));
  assert.deepEqual(first.report.issues[1].calls.map((call) => call.path), [
    "/repos/example-org/trailhead/issues/11",
    "/repos/example-org/trailhead/issues/1/sub_issues",
  ]);
  assert(gh.issues.get(10).labels.includes("ready-room:approved"));
  assert.equal(gh.issues.get(11).parent.number, 1);
  const afterFirst = gh.calls.length;
  const second = await invokeMembership(gh, "add", ["10", "11"], {
    state: state.root,
    flags: { milestone: "1", scope: "fix", ref: "Roadmap intake" },
  });
  assert.equal(second.status, 0, second.stderr);
  assert.equal(gh.calls.length, afterFirst);
  assert.deepEqual(second.report.issues.map((row) => row.status), ["already done", "already done"]);
  assert.deepEqual(second.report.ran, []);
});

test("batch dry-run lists every call for every issue and sends no writes", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([milestone(1), issue(10), issue(11)]);
  const result = await invokeMembership(gh, "add", ["10", "11"], {
    state: state.root,
    flags: { milestone: "1", scope: "fix", ref: "Roadmap", "dry-run": true },
  });
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.report.dryRun, true);
  assert.deepEqual(result.report.issues.map((row) => row.number), [10, 11]);
  assert(result.report.issues.every((row) => row.calls.length > 0));
  assert.equal(gh.calls.length, 0);
});

test("add keeps an existing parent inside the target milestone and reports why", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([
    milestone(1),
    issue(2, { parent: { number: 1 } }),
    issue(3, { parent: { number: 1 } }),
    issue(11, { parent: { number: 2 } }),
  ]);
  const result = await invokeMembership(gh, "add", ["11"], {
    state: state.root,
    flags: { milestone: "1", parent: "3", scope: "fix", ref: "Roadmap" },
  });
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.report.issues[0].reason, "Kept existing parent #2 inside milestone #1; no re-attachment was needed.");
  assert.equal(gh.calls.some((call) => call.resource.endsWith("/sub_issues")), false);
  assert.equal(gh.issues.get(11).parent.number, 2);
});

test("blocker-fix add batches issues under the blocked item and repeats without writes", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([
    milestone(1),
    issue(10, { parent: { number: 1 } }),
    issue(20), issue(21),
  ]);
  const flags = { "blocker-fix": true, blocks: "10" };
  const first = await invokeMembership(gh, "add", ["20", "21"], { state: state.root, flags });
  assert.equal(first.status, 0, first.stderr);
  assert(first.report.issues.every((row) => Object.values(row.readback).every(Boolean)));
  assert.deepEqual([20, 21].map((number) => gh.issues.get(number).parent.number), [10, 10]);
  assert(gh.issues.get(20).labels.includes("ready-room:blocker-fix"));
  const calls = gh.calls.length;
  const second = await invokeMembership(gh, "add", ["20", "21"], { state: state.root, flags });
  assert.equal(second.status, 0, second.stderr);
  assert.equal(gh.calls.length, calls);
  assert.deepEqual(second.report.issues.map((row) => row.status), ["already done", "already done"]);
});

test("plan apply handles investigate-only, proposed, and omitted decisions and repeats safely", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([
    milestone(1, [12]), issue(10), issue(11),
    issue(12, { labels: ["ready-room:approved", "keep-this"], parent: { number: 1 }, subIssues: [13] }),
    issue(13, { parent: { number: 12 } }),
  ]);
  const planPath = path.join(state.root, "trailhead-plan.json");
  fs.writeFileSync(planPath, JSON.stringify({
    version: 1, project: "Trailhead", repo,
    issues: [
      { number: 10, decision: { kind: "investigate-only", milestone: 1, ref: "Roadmap intake" } },
      { number: 11, decision: { kind: "proposed", suggestedMilestone: 1 } },
    ],
    omitted: [{ number: 12, reason: "Outside the agreed roadmap." }],
  }, null, 2) + "\n");
  const invoke = async () => {
    let stdout = "";
    let stderr = "";
    const status = await membershipPlanCommand("apply", { project: "trailhead", state: state.root, file: planPath, json: true }, {
      run: gh.run, readIssue: gh.readIssue, readProject: gh.readProject, now,
      writeStdout: (value) => { stdout += value; }, writeStderr: (value) => { stderr += value; },
    });
    return { status, result: JSON.parse(stdout || stderr) };
  };
  const first = await invoke();
  assert.equal(first.status, 0, JSON.stringify(first.result));
  assert.deepEqual(first.result.applied.map((row) => row.number), [10, 11, 12]);
  assert(gh.issues.get(10).labels.includes("ready-room:investigate-only"));
  assert(gh.issues.get(10).comments.some((comment) => /scope: investigate/.test(comment.body)));
  assert(gh.issues.get(11).labels.includes("ready-room:proposed"));
  assert.equal(gh.issues.get(11).parent, null);
  assert.deepEqual(gh.issues.get(12).labels, ["keep-this"]);
  assert.equal(gh.issues.get(12).parent, null);
  assert.equal(gh.issues.get(12).state, "OPEN");
  assert.deepEqual(gh.issues.get(12).subIssues, [13]);
  assert.equal(gh.issues.get(13).parent.number, 12);
  assert.equal(first.result.applied[2].readback.open, true);
  assert.equal(first.result.applied[2].readback.otherLabels, true);
  const calls = gh.calls.length;
  const second = await invoke();
  assert.equal(second.status, 0, JSON.stringify(second.result));
  assert.equal(gh.calls.length, calls);
  assert.deepEqual(second.result.applied.map((row) => row.status), ["already done", "already done", "already done"]);
});

test("the in-memory plan result matches the snapshot after fake plan apply", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const config = configFixture();
  const raw = {
    issues: [
      milestone(1, [13]),
      issue(10),
      issue(11),
      issue(12, { labels: ["ready-room:approved"] }),
      issue(13, { labels: ["ready-room:approved", "keep-this"], parent: { number: 1 }, subIssues: [14] }),
      issue(14, { parent: { number: 13 } }),
      issue(15),
    ],
    pullRequests: [],
    boardByIssue: { 15: { lane: "Quiet lane", dispatch: "Ready", priority: 4 } },
    lanesByIssue: {},
    asks: [],
  };
  const plan = {
    version: 1,
    project: config.name,
    repo: config.repo,
    issues: [
      { number: 10, decision: { kind: "approved", milestone: 1, scope: "fix", ref: "Reviewed plan" } },
      { number: 11, decision: { kind: "investigate-only", milestone: 1, ref: "Reviewed plan" } },
      { number: 12, decision: { kind: "proposed", suggestedMilestone: 1 } },
      { number: 15, decision: null },
    ],
    omitted: [{ number: 13, reason: "Outside the agreed roadmap." }],
  };
  const timestamp = () => new Date("2026-12-01T12:00:00.000Z");
  const before = JSON.stringify(raw);
  const { preview, actions } = previewMembershipPlan(plan, raw, config, { now: timestamp });
  assert.deepEqual(preview.undecidedIssues, [{
    number: 15,
    title: "Trailhead issue 15",
    url: `https://github.com/${repo}/issues/15`,
    board: { lane: "Quiet lane", dispatch: "Ready", priority: 4 },
  }]);
  const simulatedRaw = applyMembershipPlan(raw, actions, { now: timestamp });
  assert.equal(JSON.stringify(raw), before, "simulation does not mutate the GitHub read");
  const directlyDerivedSimulation = deriveProject(simulatedRaw, config, { now: timestamp });

  const planFile = path.join(state.root, "plan.json");
  fs.writeFileSync(planFile, JSON.stringify(plan, null, 2) + "\n");
  const gh = statefulGitHub(raw.issues);
  const readFakeIssues = gh.readProject;
  gh.readProject = async () => ({ ...structuredClone(raw), issues: (await readFakeIssues()).issues });
  let simulatedSnapshot = null;
  let pageOutput = "";
  let pageError = "";
  const pageStatus = await main(["plan", "page", "--project", "trailhead", "--file", planFile, "--state", state.root], {
    run: gh.run,
    readProject: gh.readProject,
    now: timestamp,
    servePlanPage: async (_flags, value) => { simulatedSnapshot = value.snapshot; },
    writeStdout: (value) => { pageOutput += value; },
    writeStderr: (value) => { pageError += value; },
  });
  assert.equal(pageStatus, 0, pageError || pageOutput);
  assert.ok(simulatedSnapshot);
  assert.deepEqual(simulatedSnapshot, directlyDerivedSimulation);
  let stdout = "";
  let stderr = "";
  const applied = await membershipPlanCommand("apply", { project: "trailhead", state: state.root, file: planFile, json: true }, {
    run: gh.run,
    readIssue: gh.readIssue,
    readProject: gh.readProject,
    now: timestamp,
    writeStdout: (value) => { stdout += value; },
    writeStderr: (value) => { stderr += value; },
  });
  assert.equal(applied, 0, stderr || stdout);
  let snapshotOutput = "";
  let snapshotError = "";
  const snapshotStatus = await main(["snapshot", "--project", "trailhead", "--state", state.root, "--json"], {
    run: gh.run,
    readProject: gh.readProject,
    now: timestamp,
    writeStdout: (value) => { snapshotOutput += value; },
    writeStderr: (value) => { snapshotError += value; },
  });
  assert.equal(snapshotStatus, 0, snapshotError || snapshotOutput);
  const realSnapshot = JSON.parse(snapshotOutput);
  const ignoredSnapshotFields = ["takenAt"];
  const withoutIgnoredFields = (snapshot) => {
    const value = structuredClone(snapshot);
    for (const field of ignoredSnapshotFields) delete value[field];
    return value;
  };
  assert.deepEqual(withoutIgnoredFields(simulatedSnapshot), withoutIgnoredFields(realSnapshot));
  assert.deepEqual(ignoredSnapshotFields, ["takenAt"]);
});

test("plan page reads a read-only project, serves the simulated snapshot, and requests no write shape", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const config = configFixture();
  config.readOnly = true;
  fs.writeFileSync(path.join(state.directory, "config.json"), JSON.stringify(config, null, 2) + "\n");
  const planFile = path.join(state.root, "page-plan.json");
  fs.writeFileSync(planFile, JSON.stringify({
    version: 1,
    project: config.name,
    repo: config.repo,
    issues: [
      { number: 20, decision: { kind: "approved", milestone: 2, scope: "fix", ref: "Reviewed plan" } },
      { number: 37, decision: null },
    ],
    omitted: [],
  }, null, 2) + "\n");
  const fixture = rawFixture();
  const calls = [];
  const ghRun = fakeGhRun(fixture, 100, calls);
  const before = fs.readdirSync(state.directory).map((name) => [name, fs.readFileSync(path.join(state.directory, name))]);
  let served = null;
  let stdout = "";
  const status = await main(["plan", "page", "--project", "trailhead", "--file", planFile, "--state", state.root, "--json"], {
    run: ghRun,
    now,
    servePlanPage: async (_flags, preview) => { served = preview; },
    writeStdout: (value) => { stdout += value; },
    writeStderr() {},
  });
  assert.equal(status, 0, stdout);
  assert.ok(served);
  assert.equal(served.snapshot.items.find((item) => item.number === 20).approval, "approved");
  assert.deepEqual(served.planPreview.counts, { decided: 1, undecided: 1, omitted: 0 });
  assert.equal(served.planPreview.undecidedIssues[0].number, 37);
  assert.ok(calls.length > 0, "the page reads GitHub data");
  assert.ok(calls.every(({ args }) => args[0] === "api" && args[1] === "graphql" && args.some((argument) => argument.startsWith("query="))));
  assert.equal(calls.some(({ args }) => args.some((argument) => argument.startsWith("query=") && /\bmutation\b/i.test(argument))), false);
  assert.equal(calls.some(({ args }) => args.some((argument) => ["--method", "-X", "--input", "-f", "-F"].includes(argument) && /^(?:POST|PUT|PATCH|DELETE)$/.test(args[args.indexOf(argument) + 1] || ""))), false);
  assert.deepEqual(fs.readdirSync(state.directory).map((name) => [name, fs.readFileSync(path.join(state.directory, name))]), before);
});

test("plan page stops on preview errors and prints the same errors as plan preview", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const planFile = path.join(state.root, "bad-plan.json");
  fs.writeFileSync(planFile, JSON.stringify({
    version: 1,
    project: "Trailhead",
    repo,
    issues: [{ number: 10, decision: { kind: "approved", milestone: 999, scope: "fix", ref: "Reviewed plan" } }],
    omitted: [],
  }, null, 2) + "\n");
  const raw = { issues: [milestone(1), issue(10)], pullRequests: [], boardByIssue: {}, lanesByIssue: {}, asks: [] };
  const common = { readProject: async () => structuredClone(raw), now };
  let previewOutput = "";
  const previewStatus = await main(["plan", "preview", "--project", "trailhead", "--file", planFile, "--state", state.root], {
    ...common,
    writeStdout: (value) => { previewOutput += value; },
    writeStderr() {},
  });
  let pageOutput = "";
  let served = false;
  const pageStatus = await main(["plan", "page", "--project", "trailhead", "--file", planFile, "--state", state.root], {
    ...common,
    servePlanPage: async () => { served = true; },
    writeStdout: (value) => { pageOutput += value; },
    writeStderr() {},
  });
  assert.equal(previewStatus, 1);
  assert.equal(pageStatus, 1);
  assert.equal(served, false);
  assert.equal(pageOutput, previewOutput);
  assert.match(pageOutput, /Milestone #999 does not exist/);
});

test("a readback mismatch fails the batch with the mismatch fields", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([milestone(1), issue(10)]);
  gh.dropWhen((method, resource) => method === "POST" && resource.endsWith("/issues/10/labels"));
  const result = await invokeMembership(gh, "add", ["10"], { state: state.root, flags: { milestone: "1", scope: "fix", ref: "Roadmap" } });
  assert.equal(result.status, 1);
  assert.equal(result.report.failed.stage, "readback");
  assert.equal(result.report.failed.readback.label, false);
});

test("an untrusted marker cannot satisfy approval readback", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const untrusted = approvalComment();
  untrusted.authorAssociation = "NONE";
  const gh = statefulGitHub([milestone(1), issue(10, { comments: [untrusted] })]);
  gh.dropWhen((method, resource) => method === "POST" && resource.endsWith("/comments"));
  const result = await invokeMembership(gh, "add", ["10"], {
    state: state.root,
    flags: { milestone: "1", scope: "fix", ref: "Roadmap" },
  });
  assert.equal(result.status, 1);
  assert.equal(result.report.failed.stage, "readback");
  assert.equal(result.report.failed.readback.marker, false);
});

test("plan apply refuses preview errors before making any writes", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([milestone(1), issue(10)]);
  const planPath = path.join(state.root, "trailhead-plan.json");
  fs.writeFileSync(planPath, JSON.stringify({
    version: 1, project: "Trailhead", repo,
    issues: [{ number: 10, decision: { kind: "approved", milestone: 999, scope: "fix", ref: "Roadmap" } }],
    omitted: [],
  }, null, 2) + "\n");
  let stdout = "";
  let stderr = "";
  const status = await membershipPlanCommand("apply", { project: "trailhead", state: state.root, file: planPath, json: true }, {
    run: gh.run, readIssue: gh.readIssue, readProject: gh.readProject, now,
    writeStdout: (value) => { stdout += value; }, writeStderr: (value) => { stderr += value; },
  });
  assert.equal(status, 1);
  const report = JSON.parse(stdout || stderr);
  assert.equal(report.failed.stage, "preview");
  assert.deepEqual(report.notAttempted, [10]);
  assert.equal(gh.calls.length, 0);
});

test("plan apply stops on the first failed call and resumes from current GitHub state", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([milestone(1), issue(10), issue(11)]);
  const planPath = path.join(state.root, "trailhead-plan.json");
  const plan = {
    version: 1, project: "Trailhead", repo,
    issues: [10, 11].map((number) => ({ number, decision: { kind: "approved", milestone: 1, scope: "fix", ref: "Roadmap" } })),
    omitted: [],
  };
  fs.writeFileSync(planPath, JSON.stringify(plan, null, 2) + "\n");
  gh.failWhen((method, resource) => method === "POST" && resource.endsWith("/issues/11/labels"));
  const invoke = async () => {
    let stdout = "";
    let stderr = "";
    const status = await membershipPlanCommand("apply", { project: "trailhead", state: state.root, file: planPath, json: true }, {
      run: gh.run, readIssue: gh.readIssue, readProject: gh.readProject, now,
      writeStdout: (value) => { stdout += value; }, writeStderr: (value) => { stderr += value; },
    });
    return { status, result: JSON.parse(stdout || stderr) };
  };
  const partial = await invoke();
  assert.equal(partial.status, 1, JSON.stringify(partial));
  assert.equal(partial.result.applied.length, 2, JSON.stringify(partial.result));
  assert.deepEqual(partial.result.applied.map((row) => row.number), [10, 11]);
  assert.equal(partial.result.applied[1].status, "partial");
  assert.equal(partial.result.applied[1].readback.label, false);
  assert.equal(partial.result.failed.issue, 11, JSON.stringify(partial.result));
  assert.match(partial.result.failed.call.path, /\/issues\/11\/labels$/);
  assert(partial.result.notAttempted.some((value) => typeof value === "object" && value.path.endsWith("/issues/1/sub_issues")));
  assert(gh.issues.get(10).labels.includes("ready-room:approved"));
  assert.equal(gh.issues.get(11).labels.includes("ready-room:approved"), false);
  gh.failWhen(null);
  const resumed = await invoke();
  assert.equal(resumed.status, 0);
  assert.equal(resumed.result.applied.length, 2);
  assert.deepEqual(resumed.result.applied.map((row) => row.number), [10, 11]);
  assert.deepEqual(resumed.result.applied[0].calls, []);
  assert(gh.issues.get(11).labels.includes("ready-room:approved"));
});

test("move preserves the moved issue's child links, and remove leaves the issue open with other labels", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([
    milestone(1, [20]), milestone(2),
    issue(20, { labels: ["ready-room:approved", "keep-this"], parent: { number: 1 }, subIssues: [21], comments: [approvalComment()] }),
    issue(21, { parent: { number: 20 } }),
  ]);
  const moved = await invokeMembership(gh, "move", ["20"], { state: state.root, flags: { milestone: "2" } });
  assert.equal(moved.status, 0, moved.stderr);
  assert.equal(gh.issues.get(20).parent.number, 2);
  assert.deepEqual(gh.issues.get(20).subIssues, [21]);
  assert.equal(gh.issues.get(21).parent.number, 20);
  const removed = await invokeMembership(gh, "remove", ["20"], { state: state.root });
  assert.equal(removed.status, 0, removed.stderr);
  assert.equal(removed.report.issues[0].readback.open, true);
  assert.equal(removed.report.issues[0].readback.otherLabels, true);
  assert.equal(gh.issues.get(20).parent, null);
  assert.deepEqual(gh.issues.get(20).labels, ["keep-this"]);
  assert.equal(gh.issues.get(20).state, "OPEN");
  assert.deepEqual(gh.issues.get(20).subIssues, [21]);
  assert.equal(gh.issues.get(21).parent.number, 20);
  assert.equal(gh.calls.some((call) => call.resource.includes("projects")), false);
});

test("move and remove dry-runs show every call without changing GitHub state", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([
    milestone(1), milestone(2),
    issue(10, { labels: ["ready-room:approved"], parent: { number: 1 }, comments: [approvalComment()] }),
    issue(20, { labels: ["ready-room:approved", "keep-this"], parent: { number: 1 } }),
  ]);
  const moved = await invokeMembership(gh, "move", ["10"], { state: state.root, flags: { milestone: "2", "dry-run": true } });
  const removed = await invokeMembership(gh, "remove", ["20"], { state: state.root, flags: { "dry-run": true } });
  assert.equal(moved.status, 0, moved.stderr);
  assert.equal(removed.status, 0, removed.stderr);
  assert(moved.report.issues[0].calls.some((call) => call.path.endsWith("/sub_issues")));
  assert(removed.report.issues[0].calls.some((call) => call.path.endsWith("/sub_issue")));
  assert.equal(gh.calls.length, 0);
  assert.equal(gh.issues.get(10).parent.number, 1);
  assert.deepEqual(gh.issues.get(20).labels, ["ready-room:approved", "keep-this"]);
});

test("move and remove refuse milestone issues, and readOnly refuses writes", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const gh = statefulGitHub([milestone(1), milestone(2), issue(10, { labels: ["ready-room:approved"], parent: { number: 1 }, comments: [approvalComment()] })]);
  await assert.rejects(membershipCommand("move", { project: "trailhead", state: state.root, milestone: "2" }, ["1"], { run: gh.run, readIssue: gh.readIssue }), /milestone issue and cannot be moved/);
  await assert.rejects(membershipCommand("remove", { project: "trailhead", state: state.root }, ["1"], { run: gh.run, readIssue: gh.readIssue }), /milestone issue and cannot be removed/);
  const config = configFixture();
  config.readOnly = true;
  fs.writeFileSync(path.join(state.directory, "config.json"), JSON.stringify(config, null, 2) + "\n");
  const before = gh.calls.length;
  await assert.rejects(membershipCommand("remove", { project: "trailhead", state: state.root }, ["10"], { run: gh.run, readIssue: gh.readIssue }), /read-only/);
  assert.equal(gh.calls.length, before);
});

test("plan preview on a readOnly project has no writes and a starting plan writes outside repositories", async (t) => {
  const state = createState();
  t.after(() => fs.rmSync(state.root, { recursive: true, force: true }));
  const config = configFixture();
  config.readOnly = true;
  fs.writeFileSync(path.join(state.directory, "config.json"), JSON.stringify(config, null, 2) + "\n");
  const gh = statefulGitHub([milestone(1), issue(10, { labels: ["ready-room:proposed"] })]);
  const planPath = path.join(state.root, "starting-plan.json");
  let stdout = "";
  await membershipPlanCommand("start", { project: "trailhead", state: state.root, out: planPath, json: true }, {
    run: gh.run, readProject: async () => ({ issues: [...gh.issues.values()], boardByIssue: { 10: { lane: "Release path" }, 30: { lane: "Quiet lane" } } }),
    writeStdout: (value) => { stdout += value; }, writeStderr() {},
  });
  const starting = JSON.parse(fs.readFileSync(planPath, "utf8"));
  assert.equal(starting.issues.find((row) => row.number === 10).decision, null);
  assert.equal(starting.issues.find((row) => row.number === 30).decision, null);
  assert.equal(JSON.parse(stdout).rows, 3);
  const previewPath = path.join(state.root, "preview-plan.json");
  fs.writeFileSync(previewPath, JSON.stringify({ version: 1, project: "Trailhead", repo, issues: [{ number: 10, decision: null }], omitted: [] }, null, 2) + "\n");
  let previewOutput = "";
  const previewStatus = await membershipPlanCommand("preview", { project: "trailhead", state: state.root, file: previewPath, json: true }, {
    run: gh.run, readProject: gh.readProject,
    writeStdout: (value) => { previewOutput += value; }, writeStderr() {},
  });
  assert.equal(previewStatus, 0);
  assert.equal(JSON.parse(previewOutput).undecided[0], 10);
  assert.equal(gh.calls.length, 0);
});
