import test from "node:test";
import assert from "node:assert/strict";
import {
  addBlockerFix, addIssue, approveIssue, baselineMilestone, bringBackIssue, deferAddition,
  markNotForRoadmap, parkIssue, planPlacement, planRemoval, proposeIssue, splitIssue,
} from "../lib/decisions.mjs";
import { addComment, addLabel, attachSubIssue, ensureLabel, executeWrites, issueIdReference, readIssueForWrite, readIssueId, removeLabel } from "../lib/write.mjs";

const repo = "example-org/trailhead";
const issue = (number, extra = {}) => ({ number, repo, ...extra });
const path = (tail) => `/repos/${repo}/${tail}`;
const postLabelCreate = (name) => ({ method: "POST", path: path("labels"), body: { name, color: "ededed" } });
const postLabel = (number, name) => ({ method: "POST", path: path(`issues/${number}/labels`), body: { labels: [name] } });
const deleteLabel = (number, name) => ({ method: "DELETE", path: path(`issues/${number}/labels/${encodeURIComponent(name)}`), body: undefined });
const postComment = (number, body) => ({ method: "POST", path: path(`issues/${number}/comments`), body: { body } });
const getIssue = (number) => ({ method: "GET", path: path(`issues/${number}`), body: undefined });
const postSubIssue = (parent, child, replaceParent = false) => ({
  method: "POST", path: path(`issues/${parent}/sub_issues`),
  body: { sub_issue_id: { issueNumber: child }, replace_parent: replaceParent },
});

async function assertDryRun(plan, expected) {
  let called = false;
  const result = await executeWrites(plan.operations, async () => { called = true; throw new Error("dry-run called GitHub"); }, true, { config: { readOnly: false } });
  assert.deepEqual(result, expected);
  assert.equal(called, false);
}

function allowedRunner({ failAt = -1, errors = new Map(), issueId = 918273 } = {}) {
  const calls = [];
  const run = async (command, args, options = {}) => {
    assert.equal(command, "gh");
    const method = args[args.indexOf("--method") + 1];
    const resource = args[1];
    const allowed = method === "GET" && /^\/repos\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues\/\d+$/.test(resource)
      || method === "POST" && /^\/repos\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/labels$/.test(resource)
      || method === "POST" && /^\/repos\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues\/\d+\/labels$/.test(resource)
      || method === "DELETE" && /^\/repos\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues\/\d+\/labels\/.+$/.test(resource)
      || method === "POST" && /^\/repos\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues\/\d+\/comments$/.test(resource)
      || method === "POST" && /^\/repos\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues\/\d+\/sub_issues$/.test(resource)
      || method === "DELETE" && /^\/repos\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/issues\/\d+\/sub_issue$/.test(resource);
    assert.equal(allowed, true, `fake runner rejected ${method} ${resource}`);
    const index = calls.length;
    calls.push({ method, resource, body: options.input ? JSON.parse(options.input) : undefined });
    if (errors.has(index)) throw errors.get(index);
    if (index === failAt) throw Object.assign(new Error("HTTP 500: synthetic failure"), { status: 1, stderr: "HTTP 500: synthetic failure" });
    if (method === "GET") return JSON.stringify({ id: issueId, number: Number(resource.split("/").at(-1)) });
    return "{}";
  };
  return { calls, run };
}

test("approve into a milestone returns the exact dry-run call order and marker", async () => {
  const marker = "ready-room: approved\nby: Operator\non: 2026-12-01\nscope: fix\nref: Ready Room";
  const plan = approveIssue({ repo, issue: issue(10), milestone: 4, scope: "fix", ref: "Ready Room", by: "Operator", on: "2026-12-01" });
  assert.equal(plan.markerComment, marker);
  await assertDryRun(plan, [
    postLabelCreate("ready-room:approved"), postLabel(10, "ready-room:approved"),
    deleteLabel(10, "ready-room:proposed"), getIssue(10), postSubIssue(4, 10), postComment(10, marker),
  ]);
});

test("approve can replace an existing parent when the caller asks", async () => {
  const plan = approveIssue({ repo, issue: issue(10), milestone: 4, scope: "fix", ref: "Ready Room", on: "2026-12-01", replaceParent: true });
  await assertDryRun(plan, [
    postLabelCreate("ready-room:approved"), postLabel(10, "ready-room:approved"), deleteLabel(10, "ready-room:proposed"),
    getIssue(10), postSubIssue(4, 10, true), postComment(10, plan.markerComment),
  ]);
});

test("park until a milestone returns the exact dry-run call order and marker", async () => {
  const marker = "ready-room: parked until milestone #6";
  const plan = parkIssue({ repo, issue: issue(10), until: 6 });
  assert.equal(plan.markerComment, marker);
  await assertDryRun(plan, [postLabelCreate("ready-room:parked"), postLabel(10, "ready-room:parked"), deleteLabel(10, "ready-room:proposed"), postComment(10, marker)]);
});

test("park until planning returns the exact dry-run call order and marker", async () => {
  const marker = "ready-room: parked until planning";
  const plan = parkIssue({ repo, issue: issue(10), until: "planning" });
  assert.equal(plan.markerComment, marker);
  await assertDryRun(plan, [postLabelCreate("ready-room:parked"), postLabel(10, "ready-room:parked"), deleteLabel(10, "ready-room:proposed"), postComment(10, marker)]);
});

test("mark not for this roadmap returns the exact dry-run call order", async () => {
  const plan = markNotForRoadmap({ repo, issue: issue(10) });
  await assertDryRun(plan, [
    postLabelCreate("ready-room:declined"), postLabel(10, "ready-room:declined"),
    deleteLabel(10, "ready-room:proposed"), deleteLabel(10, "ready-room:parked"),
  ]);
});

test("bring back returns the exact dry-run call order", async () => {
  const plan = bringBackIssue({ repo, issue: issue(10) });
  await assertDryRun(plan, [deleteLabel(10, "ready-room:parked"), postLabelCreate("ready-room:proposed"), postLabel(10, "ready-room:proposed")]);
});

test("defer an approved addition returns the exact dry-run call order and marker", async () => {
  const marker = "ready-room: deferred\nby: Operator\nreason: Needs a later planning pass";
  const plan = deferAddition({ repo, issue: issue(10), approval: "approved", reason: "Needs a later planning pass", by: "Operator" });
  assert.equal(plan.markerComment, marker);
  await assertDryRun(plan, [deleteLabel(10, "ready-room:approved"), postLabelCreate("ready-room:proposed"), postLabel(10, "ready-room:proposed"), postComment(10, marker)]);
});

test("defer a blocker-fix addition removes its blocker label", async () => {
  const plan = deferAddition({ repo, issue: issue(10), approval: "blocker_fix", reason: "Replan" });
  await assertDryRun(plan, [deleteLabel(10, "ready-room:blocker-fix"), postLabelCreate("ready-room:proposed"), postLabel(10, "ready-room:proposed"), postComment(10, plan.markerComment)]);
});

test("add approved work under its milestone returns the exact dry-run call order and marker", async () => {
  const marker = "ready-room: approved\nby: Operator\non: 2026-12-01\nscope: fix\nref: Issue tracker";
  const plan = addIssue({ repo, issue: issue(10), milestone: 4, scope: "fix", ref: "Issue tracker", by: "Operator", on: "2026-12-01" });
  assert.equal(plan.markerComment, marker);
  await assertDryRun(plan, [
    postLabelCreate("ready-room:approved"), postLabel(10, "ready-room:approved"), deleteLabel(10, "ready-room:proposed"),
    getIssue(10), postSubIssue(4, 10), postComment(10, marker),
  ]);
});

test("add investigate work under an optional parent uses the investigation label", async () => {
  const marker = "ready-room: approved\nby: Roadmap operator\non: 2026-12-01\nscope: investigate\nref: Ready Room";
  const plan = addIssue({ repo, issue: issue(10), milestone: 4, parent: issue(6), scope: "investigate", ref: "Ready Room", on: "2026-12-01" });
  assert.equal(plan.markerComment, marker);
  await assertDryRun(plan, [
    postLabelCreate("ready-room:investigate-only"), postLabel(10, "ready-room:investigate-only"), deleteLabel(10, "ready-room:proposed"),
    getIssue(10), postSubIssue(6, 10), postComment(10, marker),
  ]);
});

test("placement planning skips completed labels, marker, and parent calls on a repeat run", () => {
  const existing = issue(10, {
    labels: ["ready-room:approved"], parent: { number: 4 }, milestone: 4,
    comments: [{ authorAssociation: "OWNER", body: "ready-room: approved\nby: Operator\non: 2026-12-01\nscope: fix\nref: Roadmap", createdAt: "2026-12-01T00:00:00Z" }],
  });
  const plan = planPlacement({ repo, config: { repo, readOnly: false }, issue: existing, milestone: 4, scope: "fix", ref: "Roadmap", on: "2026-12-01" });
  assert.deepEqual(plan.operations, []);
  assert.equal(plan.keptParent, 4);
});

test("placement planning repairs only a missing approval label and keeps a nested parent inside the target milestone", async () => {
  const existing = issue(10, {
    labels: [], parent: { number: 6 }, milestone: 4,
    comments: [{ authorAssociation: "MEMBER", body: "ready-room: approved\nscope: fix\nref: Roadmap", createdAt: "2026-12-01T00:00:00Z" }],
  });
  const plan = planPlacement({ repo, config: { repo, readOnly: false }, issue: existing, milestone: 4, scope: "fix", ref: "Roadmap", currentMilestone: 4, on: "2026-12-01" });
  await assertDryRun(plan, [postLabelCreate("ready-room:approved"), postLabel(10, "ready-room:approved")]);
  assert.equal(plan.keptParent, 6);
});

test("add blocker-fix work attaches the issue under the issue it blocks", async () => {
  const plan = addBlockerFix({ repo, issue: issue(10), blocks: issue(8) });
  await assertDryRun(plan, [postLabelCreate("ready-room:blocker-fix"), postLabel(10, "ready-room:blocker-fix"), getIssue(10), postSubIssue(8, 10)]);
});

test("remove planning detaches only the selected item and removes its Ready Room labels", async () => {
  const plan = planRemoval({ repo, config: { repo, readOnly: false }, issue: issue(10, {
    labels: ["ready-room:approved", "ready-room:parked", "keep-this"], parent: { number: 4 },
  }) });
  await assertDryRun(plan, [
    getIssue(10),
    { method: "DELETE", path: path("issues/4/sub_issue"), body: { sub_issue_id: { issueNumber: 10 } } },
    deleteLabel(10, "ready-room:approved"), deleteLabel(10, "ready-room:parked"),
  ]);
  const fake = allowedRunner({ issueId: 501 });
  const result = await executeWrites(plan.operations, fake.run, false, { config: { repo, readOnly: false } });
  assert.equal(result.failed, null);
  assert.deepEqual(fake.calls[1], { method: "DELETE", resource: path("issues/4/sub_issue"), body: { sub_issue_id: 501 } });
});

test("move placement replaces only the selected issue parent and preserves child links", () => {
  const existing = issue(10, { labels: ["ready-room:approved"], parent: { number: 4 }, subIssues: [11, 12] });
  const plan = planPlacement({ repo, config: { repo, readOnly: false }, issue: existing, milestone: 7, scope: "fix", ref: "Roadmap", currentMilestone: 4, replaceParent: true, on: "2026-12-01" });
  const attachmentCall = plan.operations.find((call) => call.path.endsWith("/sub_issues"));
  assert.deepEqual(attachmentCall, postSubIssue(7, 10, true));
  assert.deepEqual(existing.subIssues, [11, 12]);
  assert.equal(plan.operations.some((call) => /\/issues\/(11|12)\/sub_issues/.test(call.path)), false);
});

test("split returns the exact dry-run call order, marker, and parent body edit", async () => {
  const marker = "ready-room: split from #18, entries 3, 4";
  const plan = splitIssue({ repo, parent: issue(18), child: issue(50), entries: [3, 4], parentEntries: [{ id: 3, text: "Prepare map" }, { id: 4, text: "Verify route" }] });
  assert.equal(plan.markerComment, marker);
  assert.deepEqual(plan.bodyEdit, { parent: 18, lines: ["- [ ] 3. ~~Prepare map~~", "- [ ] 4. ~~Verify route~~"] });
  await assertDryRun(plan, [postLabelCreate("ready-room:approved"), getIssue(50), postSubIssue(18, 50), postLabel(50, "ready-room:approved"), postComment(50, marker)]);
});

test("split accepts the synthetic entry zero used for an item with no checklist entries", async () => {
  const plan = splitIssue({ repo, parent: issue(18), child: issue(50), entries: [0], parentEntries: [{ id: 0, text: "Single-item issue" }] });
  assert.equal(plan.markerComment, "ready-room: split from #18, entries 0");
  assert.deepEqual(plan.bodyEdit.lines, ["- [ ] 0. ~~Single-item issue~~"]);
});

test("split preserves a checked parent entry in the printed body edit", () => {
  const plan = splitIssue({ repo, parent: issue(18), child: issue(50), entries: [3], parentEntries: [{ id: 3, text: "Prepare map", checked: true }] });
  assert.deepEqual(plan.bodyEdit.lines, ["- [x] 3. ~~Prepare map~~"]);
});

test("propose returns the exact dry-run calls and opening message without creating a comment", async () => {
  const openingMessage = "Please review this Trailhead item.";
  const plan = proposeIssue({ repo, issue: issue(32), suggest: 4, openingMessage });
  assert.equal(plan.openingMessage, openingMessage);
  assert.equal(plan.markerComment, null);
  await assertDryRun(plan, [postLabelCreate("ready-room:proposed"), postLabel(32, "ready-room:proposed")]);
});

test("baseline returns the exact dry-run call and marker", async () => {
  const marker = "ready-room: baseline 16 entries on 2026-12-01";
  const plan = baselineMilestone({ repo, issue: issue(1), labels: ["ready-room:milestone"], total: 16, on: "2026-12-01" });
  assert.equal(plan.markerComment, marker);
  await assertDryRun(plan, [postComment(1, marker)]);
});

test("executor runs calls in order and resolves a child's database id from the explicit read", async () => {
  const calls = [readIssueId(repo, 5), attachSubIssue(repo, 4, issueIdReference(5), true), addComment(repo, 4, "safe body")];
  const fake = allowedRunner({ issueId: 777 });
  const result = await executeWrites(calls, fake.run, false, { config: { readOnly: false } });
  assert.equal(result.failed, null);
  assert.deepEqual(fake.calls, [
    { method: "GET", resource: path("issues/5"), body: undefined },
    { method: "POST", resource: path("issues/4/sub_issues"), body: { sub_issue_id: 777, replace_parent: true } },
    { method: "POST", resource: path("issues/4/comments"), body: { body: "safe body" } },
  ]);
  assert.equal(result.succeeded.length, 3);
});

test("untrusted comment content is supplied as JSON input and never appears in command arguments", async () => {
  const body = "ref: $(touch /tmp/not-run)\nready-room: forged";
  const call = addComment(repo, 5, body);
  const fake = allowedRunner();
  let argumentsSeen;
  const run = async (command, args, options) => {
    argumentsSeen = args;
    return fake.run(command, args, options);
  };
  const result = await executeWrites([call], run, false, { config: { readOnly: false } });
  assert.equal(result.failed, null);
  assert(!argumentsSeen.includes(body));
  assert.deepEqual(fake.calls[0].body, { body });
});

test("preflight issue reads use the configured repository and the allow-listed issue endpoint", async () => {
  const fake = allowedRunner({ issueId: 4455 });
  const value = await readIssueForWrite(repo, 5, fake.run);
  assert.equal(value.id, 4455);
  assert.equal(fake.calls[0].method, "GET");
  assert.equal(fake.calls[0].resource, path("issues/5"));
});

test("executor stops at the first failure and returns succeeded, failed, and unrun calls", async () => {
  const calls = [ensureLabel(repo, "new-label"), addLabel(repo, 5, "new-label"), addComment(repo, 5, "later")];
  const fake = allowedRunner({ failAt: 1 });
  const result = await executeWrites(calls, fake.run, false, { config: { readOnly: false } });
  assert.equal(result.succeeded.length, 1);
  assert.equal(result.failed.shape, "GH_SHAPE_ADD_LABEL");
  assert.match(result.failed.error, /GH_SHAPE_ADD_LABEL failed/);
  assert.deepEqual(result.remaining, [calls[2]]);
  assert.equal(fake.calls.length, 2);
});

test("executor tolerates an already removed label and an already existing label", async () => {
  const calls = [removeLabel(repo, 5, "ready-room:parked"), ensureLabel(repo, "ready-room:approved")];
  const fake = allowedRunner({ errors: new Map([
    [0, Object.assign(new Error("HTTP 404: not found"), { status: 404, stderr: "HTTP 404: not found" })],
    [1, Object.assign(new Error("HTTP 422: name already exists"), { status: 422, stderr: "HTTP 422: name already exists" })],
  ]) });
  const result = await executeWrites(calls, fake.run, false, { config: { readOnly: false } });
  assert.equal(result.failed, null);
  assert.deepEqual(result.succeeded.map((item) => item.tolerated), ["already removed (404)", "already exists (422)"]);
});

test("executor dry-run returns calls and never invokes the fake runner", async () => {
  const calls = [addComment(repo, 5, "no write")];
  const result = await executeWrites(calls, async () => { throw new Error("fake run must not be called"); }, true, { config: { readOnly: false } });
  assert.deepEqual(result, calls);
});

test("executor refuses unknown GitHub calls before any runner invocation, including dry-run", async () => {
  const calls = [addComment(repo, 5, "valid but must not run"), { method: "PATCH", path: path("issues/5"), body: { title: "unsafe" } }];
  for (const dryRun of [true, false]) {
    let called = false;
    await assert.rejects(
      executeWrites(calls, async () => { called = true; return "{}"; }, dryRun, { config: { readOnly: false } }),
      /PATCH \/repos\/example-org\/trailhead\/issues\/5: UNKNOWN_GITHUB_WRITE_SHAPE/,
    );
    assert.equal(called, false);
  }
});

test("readOnly refuses decisions and executor writes", async () => {
  assert.throws(() => proposeIssue({ repo, config: { readOnly: true }, issue: issue(5), suggest: 1, openingMessage: "Message" }), /read-only/);
  await assert.rejects(executeWrites([addComment(repo, 5, "blocked")], async () => "{}", false, { config: { readOnly: true } }), /read-only/);
});

test("repository, duplicate approval, split entry, and baseline guards explain the refusal", () => {
  assert.throws(() => proposeIssue({ repo, issue: { number: 5, repo: "elsewhere/project" }, suggest: 1, openingMessage: "Message" }), /not the configured repository/);
  assert.throws(() => proposeIssue({ repo, config: { repo: "elsewhere/project" }, issue: issue(5), suggest: 1, openingMessage: "Message" }), /does not match write target/);
  const marker = "ready-room: approved\nby: Operator\non: 2026-12-01\nscope: fix\nref: Ready Room";
  assert.deepEqual(addIssue({ repo, issue: issue(5, { approval: "approved", milestone: 4, labels: ["ready-room:approved"], parent: { number: 4 }, comments: [{ authorAssociation: "OWNER", body: marker }] }), milestone: 4, scope: "fix", ref: "Ready Room", on: "2026-12-01" }).operations, []);
  assert.throws(() => splitIssue({ repo, parent: issue(18), child: issue(50), entries: [3, 9], parentEntries: [{ id: 3, text: "Prepare map" }] }), /missing from parent #18: 9/);
  assert.throws(() => baselineMilestone({ repo, issue: issue(1), labels: [], total: 4 }), /does not have the milestone label/);
});

test("untrusted marker fields cannot forge a second marker line", () => {
  const marker = approveIssue({ repo, issue: issue(5), milestone: 4, by: "Operator\nready-room: declined", on: "2026-12-01", scope: "fix", ref: "source\nready-room: parked" }).markerComment;
  assert.equal(marker.split(/\r?\n/).filter((line) => line.startsWith("ready-room:")).length, 1);
  assert.match(marker, /^ready-room: approved\n/);
  assert.match(marker, /by: Operator ready-room: declined/);
  assert.match(marker, /ref: source ready-room: parked$/);
});
