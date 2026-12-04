import test from "node:test";
import assert from "node:assert/strict";
import { deriveProject, pullRequestStage, STAGES } from "../lib/derive.mjs";
import { blockedWorkstreamRoadmap, configFixture, rawFixture, snapshotFixture } from "./helpers.mjs";

const strategy = (ranking = ["Release path", "Core", "Quiet lane", "Stretch"], direction = "Keep the Trailhead map ready.") => ({
  path: "/state/trailhead/prioritization-strategy.md",
  ranking,
  direction,
  updatedAt: "2026-12-01T20:00:00.000Z",
  approvedBy: "Trailhead operator",
});

function addItem(raw, number, milestone, fields = {}) {
  raw.issues.push({
    number,
    title: `Trailhead sample item ${number}`,
    url: `https://github.com/example-org/trailhead/issues/${number}`,
    state: "OPEN",
    closedAt: null,
    updatedAt: "2026-12-01T21:00:00.000Z",
    body: "",
    labels: ["ready-room:approved"],
    parent: { number: milestone },
    subIssues: [],
    blockedBy: [],
    blocking: [],
    comments: [],
    crossReferences: [],
    ...fields,
  });
}

function addPullRequest(raw, number, issueNumbers, fields = {}) {
  const pullRequestNumber = number;
  raw.pullRequests.push({
    number,
    title: `Trailhead sample pull request ${number}`,
    url: `https://github.com/example-org/trailhead/pull/${number}`,
    state: "OPEN",
    authorAssociation: "MEMBER",
    isDraft: true,
    isInMergeQueue: false,
    baseRefName: "main",
    mergedAt: null,
    updatedAt: "2026-12-01T21:00:00.000Z",
    body: "",
    reviews: { totalCount: 0 },
    comments: [],
    timelineItems: [],
    reviewRequests: { totalCount: 0, nodes: [] },
    ...fields,
  });
  for (const number of issueNumbers) {
    const issue = raw.issues.find((candidate) => candidate.number === number);
    issue.crossReferences = [...new Set([...(issue.crossReferences || []), pullRequestNumber])];
  }
}

function placement(reason = "Confirmed by the maintainer") {
  return { reason, proposed: false, moved: false };
}

test("4.1 PR stage: merged targets, merge queue, draft review, building, and ignored close", () => {
  const raw = rawFixture();
  const byNumber = new Map(raw.pullRequests.map((pr) => [pr.number, pr]));
  const stage = (number) => pullRequestStage(byNumber.get(number), configFixture()).stage;
  assert.equal(stage(108), "on_main");
  assert.equal(stage(107), "on_integration");
  assert.equal(stage(106), "merged_other");
  assert.equal(stage(114), "landing");
  assert.equal(pullRequestStage(byNumber.get(104), configFixture()).round, 2);
  assert.equal(stage(103), "building");
  assert.equal(pullRequestStage({ ...byNumber.get(103), reviewRequests: { totalCount: 1 } }, { ...configFixture(), reviewRule: { type: "github_review" } }).stage, "review");
  assert.equal(pullRequestStage({ state: "CLOSED", mergedAt: null }, configFixture()).stage, "ignored");
});

test("4.2 entry stage: least advanced open PR, most advanced merge, checkbox verification, and not started", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  const item = snapshot.items.find((candidate) => candidate.number === 18);
  assert.deepEqual(item.entries.map((entry) => entry.stage), [
    "not_started", "on_main", "building", "review", "landing", "merged_other", "on_integration", "on_main",
    "not_started", "merged_other", "on_main", "building", "landing", "on_integration", "not_started", "building",
  ]);
  assert.equal(item.entries[1].unverified, true);
  assert.deepEqual(item.entries[11].prs, [112, 113]);
  assert.equal(item.entries[11].stage, "building");
  assert.equal(item.entries[8].blocker.satisfied, false);
  assert.equal(item.entries[9].blocker.satisfied, true);
  assert.equal(STAGES.length, 7);
});

test("4.3 item: counts, done, blockers, approval, and pill priority", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  const route = snapshot.items.find((item) => item.number === 18);
  assert.equal(route.total, 16);
  assert.deepEqual(Object.keys(route.counts), STAGES);
  assert.notEqual(route.pill, "Done");
  assert.equal(route.pill, "Landing");
  assert.equal(route.blockers[0].number, 901);
  assert.equal(snapshot.items.find((item) => item.number === 44).pill, "Blocked");
  assert.equal(snapshot.items.find((item) => item.number === 19).pill, "Done");
  const approvals = new Map(snapshot.items.map((item) => [item.number, item.approval]));
  assert.deepEqual([approvals.get(18), approvals.get(23), approvals.get(24), approvals.get(25), approvals.get(26), approvals.get(27), approvals.get(28)],
    ["approved", "investigate_only", "blocker_fix", "proposed", "parked", "declined", "unconfirmed"]);
});

test("a cross-reference without attribution stays a mention and never changes progress", () => {
  const raw = rawFixture();
  const before = deriveProject(raw, configFixture());
  addPullRequest(raw, 150, [18], { body: "A related route note without delivery attribution." });
  const snapshot = deriveProject(raw, configFixture());
  const beforeItem = before.items.find((item) => item.number === 18);
  const afterItem = snapshot.items.find((item) => item.number === 18);
  assert.deepEqual(afterItem.mentions, [130, 150]);
  assert.equal(afterItem.total, beforeItem.total);
  assert.deepEqual(afterItem.counts, beforeItem.counts);
  assert.deepEqual(afterItem.entries, beforeItem.entries);
  assert.deepEqual(snapshot.changes, before.changes);
  assert.equal(snapshot.milestones.find((milestone) => milestone.number === 1).total, before.milestones.find((milestone) => milestone.number === 1).total);
  assert.equal(snapshot.gaps.some((gap) => gap.code === "PR_UNATTRIBUTED" && gap.ref === "PR #150"), false);
});

test("a pull request closing an issue outside the read is a mention, not a gap", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1);
  addPullRequest(raw, 150, [50], { body: "Closes #999" });
  const snapshot = deriveProject(raw, configFixture());
  const item = snapshot.items.find((candidate) => candidate.number === 50);
  assert.deepEqual(item.mentions, [150]);
  assert.deepEqual(item.entries[0].prs, []);
  assert.equal(item.entries[0].stage, "not_started");
  assert.equal(snapshot.gaps.some((gap) => gap.code === "PR_UNATTRIBUTED" && gap.ref === "PR #150"), false);
});

test("a pull request naming a numbered item without an item list stays a gap", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { body: "- [ ] 1. Check the route" });
  addPullRequest(raw, 150, [50], { body: "Part of #50" });
  const snapshot = deriveProject(raw, configFixture());
  const item = snapshot.items.find((candidate) => candidate.number === 50);
  assert(item.entries.some((entry) => entry.id === 1 && entry.prs.length === 0));
  assert.equal(item.mentions, undefined);
  assert(snapshot.gaps.some((gap) => gap.code === "PR_UNATTRIBUTED" && gap.ref === "PR #150"));
});

test("plain checklists add a hint without creating entries or changing progress", () => {
  const raw = rawFixture();
  const issue = raw.issues.find((candidate) => candidate.number === 37);
  issue.body = "";
  const withoutChecklist = deriveProject(raw, configFixture());
  issue.body = "- [x] Mark the first section\n- [ ] Check the route note\n- [X] Confirm the map";
  const withChecklist = deriveProject(raw, configFixture());
  const item = withChecklist.items.find((candidate) => candidate.number === 37);
  const before = withoutChecklist.items.find((candidate) => candidate.number === 37);
  assert.deepEqual(item.checklistHint, { checked: 2, total: 3 });
  assert.deepEqual(item.entries, before.entries);
  assert.equal(item.total, before.total);
  assert.deepEqual(item.counts, before.counts);
  assert.deepEqual(withChecklist.queue, withoutChecklist.queue);
  assert.deepEqual(withChecklist.changes, withoutChecklist.changes);
  assert.equal(withChecklist.gaps.some((gap) => gap.code === "ENTRY_UNNUMBERED" && gap.ref === "issue #37"), false);
});

test("numbered entries mixed with plain checkboxes still raise ENTRY_UNNUMBERED", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { body: "- [ ] 1. Check the route\n- [ ] Confirm the map" });
  const snapshot = deriveProject(raw, configFixture());
  assert(snapshot.gaps.some((gap) => gap.code === "ENTRY_UNNUMBERED" && gap.ref === "issue #50"));
  assert.equal(snapshot.items.find((item) => item.number === 50).checklistHint, undefined);
});

test("struck-through checkboxes do not count toward a plain checklist hint", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { body: "- [ ] ~~Dropped route check~~\n- [x] Confirm the route sign\n- [ ] Check the map" });
  const snapshot = deriveProject(raw, configFixture());
  assert.deepEqual(snapshot.items.find((item) => item.number === 50).checklistHint, { checked: 1, total: 2 });
  assert.equal(snapshot.gaps.some((gap) => gap.code === "ENTRY_UNNUMBERED" && gap.ref === "issue #50"), false);
});

test("an issue without checkboxes keeps one fallback entry and no checklist hint", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1);
  const item = deriveProject(raw, configFixture()).items.find((candidate) => candidate.number === 50);
  assert.equal(item.total, 1);
  assert.equal(item.entries[0].id, 0);
  assert.equal(item.checklistHint, undefined);
});

test("4.4 milestone: dependency chain, baseline growth, pills, holds chain, and bars", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  const byNumber = new Map(snapshot.milestones.map((milestone) => [milestone.number, milestone]));
  assert.deepEqual([1, 2, 3, 4, 5].map((number) => byNumber.get(number).column), [0, 1, 2, 3, 4]);
  assert.equal(byNumber.get(1).baseline, 12);
  assert.equal(byNumber.get(1).growth, 4);
  assert.equal(byNumber.get(1).holdsChain, true);
  assert.equal(byNumber.get(2).pill, "Not started");
  assert.deepEqual(byNumber.get(6).span, [1, 3]);
  assert.deepEqual(byNumber.get(7).span, [0, 4]);
  assert.deepEqual(byNumber.get(8).span, [2, 4]);
});

test("a blocked workstream starts after its dependencies and Starts around can only move it later", () => {
  const raw = blockedWorkstreamRoadmap();
  const blocked = deriveProject(raw, configFixture());
  const blockedWorkstream = blocked.milestones.find((milestone) => milestone.number === 6);
  assert.deepEqual(blocked.milestones.filter((milestone) => milestone.kind === "gate").map((milestone) => milestone.column), [0, 1, 2, 3]);
  assert.deepEqual(blockedWorkstream.waitsOn, [4]);
  assert.equal(blockedWorkstream.column, 4);
  assert.deepEqual(blockedWorkstream.span, [4, 4]);

  const stretchRoadmap = blockedWorkstreamRoadmap();
  stretchRoadmap.issues.find((issue) => issue.number === 6).labels = ["ready-room:milestone", "ready-room:stretch"];
  const blockedStretch = deriveProject(stretchRoadmap, configFixture()).milestones.find((milestone) => milestone.number === 6);
  assert.equal(blockedStretch.kind, "stretch");
  assert.equal(blockedStretch.column, 4);
  assert.deepEqual(blockedStretch.span, [4, 4]);

  const earlierStart = blockedWorkstreamRoadmap();
  earlierStart.issues.find((issue) => issue.number === 6).body += "\n\n## Starts around\n#2";
  const constrained = deriveProject(earlierStart, configFixture()).milestones.find((milestone) => milestone.number === 6);
  assert.equal(constrained.column, 4);
  assert.deepEqual(constrained.span, [4, 4]);

  const laterStart = blockedWorkstreamRoadmap();
  const laterMilestone = laterStart.issues.find((issue) => issue.number === 6);
  laterMilestone.blockedBy = [{ number: 1, state: "OPEN" }];
  laterMilestone.body += "\n\n## Starts around\n#4";
  const movedLater = deriveProject(laterStart, configFixture()).milestones.find((milestone) => milestone.number === 6);
  assert.equal(movedLater.column, 3);
  assert.deepEqual(movedLater.span, [3, 3]);

  const unblocked = blockedWorkstreamRoadmap();
  unblocked.issues.find((issue) => issue.number === 6).blockedBy = [];
  const fromBeginning = deriveProject(unblocked, configFixture()).milestones.find((milestone) => milestone.number === 6);
  assert.equal(fromBeginning.column, 0);
  assert.deepEqual(fromBeginning.span, [0, 3]);
});

test("4.5 asks: match, awaiting state, question, options, and unmatched warning", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.equal(snapshot.asks.length, 3);
  assert.equal(snapshot.asks[0].issue, 19);
  assert.equal(snapshot.asks[0].awaiting, true);
  assert.equal(snapshot.asks[0].question, "Which route should the sample use?");
  assert.deepEqual(snapshot.asks[0].options, ["A. North route", "B) South route"]);
  assert.equal(snapshot.asks[1].issue, null);
  assert.equal(snapshot.asks[1].awaiting, true);
  assert.equal(snapshot.asks[2].awaiting, false);
  assert(snapshot.gaps.some((gap) => gap.code === "ASK_NO_ISSUE"));
});

test("4.6 watch list: five signals, queue attempts, transitive bottleneck, quiet, and idle lane", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.deepEqual(Object.keys(snapshot.watch), ["stuck", "bottleneck", "quiet", "idleLane", "offStrategy"]);
  assert.equal(snapshot.watch.stuck[0].pr, 114);
  assert.equal(snapshot.watch.stuck[0].label, "5 merge queue attempts");
  assert.equal(snapshot.watch.bottleneck[0].number, 41);
  assert.equal(snapshot.watch.bottleneck[0].waitsOnCount, 2);
  assert.equal(snapshot.watch.quiet[0].label, "No visible activity");
  assert.equal(snapshot.watch.idleLane[0].name, "Quiet lane");
});

test("watch signals do not treat an unassigned goal lane as a worker lane", () => {
  const raw = rawFixture();
  delete raw.lanesByIssue[40];
  addItem(raw, 50, 8);
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy() });
  assert.equal(snapshot.items.find((item) => item.number === 50).assigned, false);
  assert.equal(snapshot.items.find((item) => item.number === 50).lane, "Stretch");
  assert.equal(snapshot.watch.idleLane.some((row) => row.name === "Stretch"), false);
});

test("4.7 queue: new to-do item gets a stored placement proposal", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.deepEqual(snapshot.queue, {
    todo: [{ number: 37, reason: "New, not yet placed", proposed: true, moved: false }],
    inProgress: [18],
    done: [38],
  });
});

test("queue proposal goes ahead of the first item it blocks", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { blocking: [{ number: 37, state: "OPEN" }] });
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy(), queueState: { order: [37], placements: { 37: placement() } } });
  assert.deepEqual(snapshot.queue.todo.map((row) => row.number), [50, 37]);
  assert.equal(snapshot.queue.todo[0].reason, "Ahead of #37, which it blocks");
});

test("queue proposal goes after items from the same milestone", () => {
  const raw = rawFixture();
  addItem(raw, 50, 7);
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy(), queueState: { order: [37], placements: { 37: placement() } } });
  assert.deepEqual(snapshot.queue.todo.map((row) => row.number), [37, 50]);
  assert.equal(snapshot.queue.todo[1].reason, "With the rest of Trailhead quiet workstream");
});

test("queue proposal follows the ranked goal position", () => {
  const raw = rawFixture();
  raw.issues.find((issue) => issue.number === 32).labels = ["ready-room:approved"];
  addItem(raw, 50, 3);
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy(), queueState: {
    order: [32, 37], placements: { 32: placement(), 37: placement() },
  } });
  assert.deepEqual(snapshot.queue.todo.map((row) => row.number), [32, 50, 37]);
  assert.equal(snapshot.queue.todo[1].reason, "By goal priority: Core is ranked 2");
});

test("queue proposal for an unranked goal goes last", () => {
  const raw = rawFixture();
  addItem(raw, 50, 8);
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy(["Release path", "Core", "Quiet lane"]), queueState: {
    order: [37], placements: { 37: placement() },
  } });
  assert.deepEqual(snapshot.queue.todo.map((row) => row.number), [37, 50]);
  assert.equal(snapshot.queue.todo[1].reason, "New, not yet placed");
});

test("snapshot never reorders confirmed items", () => {
  const raw = rawFixture();
  raw.issues.find((issue) => issue.number === 32).labels = ["ready-room:approved"];
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy(["Stretch", "Quiet lane", "Core", "Release path"]), queueState: {
    order: [37, 32], placements: { 37: placement("Quiet lane first"), 32: placement("Release path next") },
  } });
  assert.deepEqual(snapshot.queue.todo.map((row) => row.number), [37, 32]);
  assert.deepEqual(snapshot.queue.todo.map((row) => row.reason), ["Quiet lane first", "Release path next"]);
});

test("item leaving and re-entering To do receives a fresh proposal", () => {
  const raw = rawFixture();
  const state = { order: [37], placements: { 37: placement("Confirmed Trailhead position") } };
  raw.issues.find((issue) => issue.number === 37).labels = ["ready-room:declined"];
  const left = deriveProject(raw, configFixture(), { queueState: state, strategy: strategy() });
  assert.deepEqual(left.queue.todo, []);
  assert.deepEqual(left.queueState, { order: [], placements: {} });
  raw.issues.find((issue) => issue.number === 37).labels = ["ready-room:approved"];
  const returned = deriveProject(raw, configFixture(), { queueState: left.queueState, strategy: strategy() });
  assert.equal(returned.queue.todo[0].number, 37);
  assert.equal(returned.queue.todo[0].proposed, true);
  assert.equal(returned.queue.todo[0].moved, false);
});

test("NO_MILESTONES reports an empty roadmap", () => {
  const rawWithoutMilestones = rawFixture();
  rawWithoutMilestones.issues = rawWithoutMilestones.issues.filter((issue) => !issue.labels.includes("ready-room:milestone"));
  assert(deriveProject(rawWithoutMilestones, configFixture()).gaps.some((gap) => gap.code === "NO_MILESTONES"));
});

test("STRATEGY_MISSING reports an absent prioritization strategy", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.equal(snapshot.strategy, null);
  assert(snapshot.gaps.some((gap) => gap.code === "STRATEGY_MISSING"));
});

test("untrusted approval markers leave items unconfirmed and raise a marker author gap", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { labels: [] });
  raw.issues.find((issue) => issue.number === 50).comments = [{
    body: "ready-room: approved\nscope: fix",
    createdAt: "2026-12-01T21:00:00.000Z",
  }];
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy() });
  assert.equal(snapshot.items.find((item) => item.number === 50).approval, "unconfirmed");
  assert(snapshot.gaps.some((gap) => gap.code === "MARKER_UNTRUSTED_AUTHOR" && gap.ref === "issue #50"));
});

test("untrusted open pull requests are not attributed to entries", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { body: "- [ ] 1. Review the route sample", crossReferences: [150] });
  raw.pullRequests.push({
    number: 150, title: "Review the route sample", url: "https://github.com/example-org/trailhead/pull/150",
    state: "OPEN", authorAssociation: "NONE", isDraft: true, isInMergeQueue: false,
    baseRefName: "main", mergedAt: null, updatedAt: "2026-12-01T21:00:00.000Z",
    body: "Part of #50: items 1", reviews: { totalCount: 0 }, comments: [], timelineItems: [],
    reviewRequests: { totalCount: 0, nodes: [] },
  });
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy() });
  assert.deepEqual(snapshot.items.find((item) => item.number === 50).entries[0].prs, []);
  assert(snapshot.gaps.some((gap) => gap.code === "PR_UNTRUSTED_AUTHOR" && gap.ref === "PR #150"));
});

test("untrusted merged pull requests remain attributed because a maintainer merged them", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { body: "- [ ] 1. Review the route sample", crossReferences: [151] });
  raw.pullRequests.push({
    number: 151, title: "Review the route sample", url: "https://github.com/example-org/trailhead/pull/151",
    state: "MERGED", authorAssociation: "NONE", isDraft: false, isInMergeQueue: false,
    baseRefName: "main", mergedAt: "2026-12-01T21:00:00.000Z", updatedAt: "2026-12-01T21:00:00.000Z",
    body: "Part of #50: items 1", reviews: { totalCount: 0 }, comments: [], timelineItems: [],
    reviewRequests: { totalCount: 0, nodes: [] },
  });
  const snapshot = deriveProject(raw, configFixture(), { strategy: strategy() });
  assert.deepEqual(snapshot.items.find((item) => item.number === 50).entries[0].prs, [151]);
  assert.equal(snapshot.items.find((item) => item.number === 50).entries[0].stage, "on_main");
  assert.equal(snapshot.gaps.some((gap) => gap.code === "PR_UNTRUSTED_AUTHOR" && gap.ref === "PR #151"), false);
});

test("untrusted fix-round comments do not move a pull request into review", () => {
  const pr = {
    number: 150, state: "OPEN", isDraft: true, baseRefName: "main", mergedAt: null,
    body: "Part of #50: items 1", referencedIssueNumbers: [50],
    comments: [{ authorAssociation: "NONE", body: "Round 2 of 3" }],
  };
  const gaps = [];
  assert.equal(pullRequestStage(pr, configFixture(), gaps).stage, "building");
  assert(gaps.some((gap) => gap.code === "MARKER_UNTRUSTED_AUTHOR" && gap.ref === "issue #50"));
});

test("STRATEGY_GOAL_UNRANKED reports an open lane missing from the ranking", () => {
  const unranked = deriveProject(rawFixture(), configFixture(), { strategy: strategy(["Release path"]) });
  assert(unranked.gaps.some((gap) => gap.code === "STRATEGY_GOAL_UNRANKED"));
});

test("STRATEGY_GOAL_FINISHED reports a ranked lane with no open milestone", () => {
  const rawWithClosedLane = rawFixture();
  addItem(rawWithClosedLane, 50, 1);
  rawWithClosedLane.issues.push({
    number: 99, title: "Trailhead archived milestone", url: "https://github.com/example-org/trailhead/issues/99",
    state: "CLOSED", closedAt: "2026-11-30T00:00:00.000Z", updatedAt: "2026-11-30T00:00:00.000Z",
    body: "## Done means\nComplete.\n\n## Belongs here\nRoadmap work.\n\n## Does not belong\nOther work.\n\n## Lane\nArchived",
    labels: ["ready-room:milestone", "ready-room:gate"], parent: null, subIssues: [], blockedBy: [], blocking: [], comments: [], crossReferences: [],
  });
  const fullRanking = ["Release path", "Core", "Quiet lane", "Stretch", "Archived"];
  const finished = deriveProject(rawWithClosedLane, configFixture(), { strategy: strategy(fullRanking) });
  assert(finished.gaps.some((gap) => gap.code === "STRATEGY_GOAL_FINISHED" && gap.ref === "lane Archived"));
});

test("STRATEGY_NAMES_CLOSED_MILESTONE reports a closed milestone named in Direction", () => {
  const closedReference = deriveProject(rawFixture(), configFixture(), { strategy: strategy(undefined, "The route follows milestone #92.") });
  assert(closedReference.gaps.some((gap) => gap.code === "STRATEGY_NAMES_CLOSED_MILESTONE" && gap.ref === "milestone #92"));
});

test("QUEUE_ORDER_STALE reports a blocked item ahead of three unblocked items", () => {
  const raw = rawFixture();
  addItem(raw, 50, 1, { body: "- [ ] 1. Wait for the dependency (blocked by #51)" });
  addItem(raw, 51, 1, { labels: ["ready-room:declined"] });
  addItem(raw, 52, 1);
  addItem(raw, 53, 1);
  addItem(raw, 54, 1);
  const queueState = { order: [50, 52, 53, 54], placements: Object.fromEntries([50, 52, 53, 54].map((number) => [number, placement()])) };
  const snapshot = deriveProject(raw, configFixture(), { queueState, strategy: strategy() });
  assert(snapshot.gaps.some((gap) => gap.code === "QUEUE_ORDER_STALE" && gap.ref === "issue #50"));
});

test("offStrategy appears only when higher-priority ready work exceeds strategySlack", () => {
  function offStrategySnapshot(readyCount) {
    const raw = rawFixture();
    addItem(raw, 49, 3, { body: "- [ ] 1. Build the core sample", crossReferences: [149] });
    raw.lanesByIssue[49] = "Core";
    raw.pullRequests.push({
      number: 149, title: "Build the core sample", url: "https://github.com/example-org/trailhead/pull/149",
      state: "OPEN", authorAssociation: "MEMBER", isDraft: true, isInMergeQueue: false, baseRefName: "main", mergedAt: null,
      updatedAt: "2026-12-01T21:00:00.000Z", body: "Part of #49: items 1", reviews: { totalCount: 0 }, comments: [], timelineItems: [],
      reviewRequests: { totalCount: 0, nodes: [] },
    });
    for (let index = 0; index < readyCount; index++) addItem(raw, 50 + index, 1);
    const config = configFixture();
    config.watch.strategySlack = 2;
    return deriveProject(raw, config, { strategy: strategy() });
  }
  assert.equal(offStrategySnapshot(1).watch.offStrategy.length, 0);
  assert.equal(offStrategySnapshot(2).watch.offStrategy.length, 0);
  const above = offStrategySnapshot(3);
  assert.equal(above.watch.offStrategy.length, 1);
  assert.equal(above.watch.offStrategy[0].lane, "Core");
  assert.equal(above.watch.offStrategy[0].higherPriorityItems, 3);
  assert.equal(above.watch.offStrategy[0].nextStep, "");
});

test("snapshot changes are measured from the snapshot saved with the last briefing", () => {
  const baseline = structuredClone(snapshotFixture());
  baseline.takenAt = "2026-12-01T18:00:00.000Z";
  const route = baseline.items.find((item) => item.number === 18);
  route.entries.find((entry) => entry.id === 1).stage = "review";
  route.entries.find((entry) => entry.id === 2).stage = "building";
  baseline.items = baseline.items.filter((item) => item.number !== 37);
  baseline.items.push({ number: 999, entries: [] });
  const raw = rawFixture();
  raw.changes = { since: "wrong baseline", entriesDone: ["ignored"], stageMoves: [], added: [], removed: [], splits: [] };
  const snapshot = deriveProject(raw, configFixture(), { briefingSnapshot: baseline });
  assert.equal(snapshot.changes.since, baseline.takenAt);
  assert(snapshot.changes.entriesDone.some((entry) => entry.number === 18 && entry.entry === 2));
  assert(snapshot.changes.stageMoves.some((move) => move.number === 18 && move.entry === 1 && move.from === "review" && move.to === "not_started"));
  assert(snapshot.changes.stageMoves.some((move) => move.number === 18 && move.entry === 2 && move.from === "building" && move.to === "on_main"));
  assert.deepEqual(snapshot.changes.added, [37]);
  assert.deepEqual(snapshot.changes.removed, [999]);
  assert.deepEqual(snapshot.changes.entriesDone.some((entry) => entry === "ignored"), false);
});

test("4.8 map layout: lane order, gate depth, workstream spans, and stretch start", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.deepEqual(snapshot.lanes.map((lane) => lane.name), ["Release path", "Core", "Quiet lane", "Stretch"]);
  assert.deepEqual(snapshot.milestones.find((item) => item.number === 5).span, [4, 4]);
  assert.deepEqual(snapshot.milestones.find((item) => item.number === 6).span, [1, 3]);
  assert.deepEqual(snapshot.milestones.find((item) => item.number === 8).span, [2, 4]);
});

test("the derived snapshot matches the checked-in Trailhead expected snapshot", () => {
  const expected = snapshotFixture();
  expected.unplaced = [];
  assert.deepEqual(deriveProject(rawFixture(), configFixture()), expected);
});

test("labelled issues without milestone ancestry stay in Unplaced and never enter roadmap work lists", () => {
  const raw = rawFixture();
  const makeUnplaced = (number, title, label) => ({
    number, title, url: `https://github.com/example-org/trailhead/issues/${number}`, state: "OPEN", labels: [label],
    parent: null, subIssues: [], blockedBy: [], blocking: [], comments: [], crossReferences: [], body: "",
  });
  raw.issues.push(
    makeUnplaced(8001, "Unplaced approved work", "ready-room:approved"),
    makeUnplaced(8002, "Unplaced investigation", "ready-room:investigate-only"),
    makeUnplaced(8003, "Unplaced proposal", "ready-room:proposed"),
    makeUnplaced(8004, "Unplaced parked issue", "ready-room:parked"),
  );
  raw.boardByIssue ||= {};
  raw.boardByIssue[8001] = { lane: "Quiet lane", dispatch: "Ready", waitingOn: "Needs owner", priority: 9, boardFields: [{ name: "Status", value: "Review" }] };
  const config = configFixture();
  config.projectBoard = { owner: "example-org", number: 7, fields: { priority: "Priority" } };
  raw.boardFieldIds = { "example-org:7": { priority: "priority-field-id" } };
  const snapshot = deriveProject(raw, config);
  assert.deepEqual(snapshot.unplaced.map((item) => [item.number, item.approval]), [
    [8001, "approved"], [8002, "investigate_only"], [8003, "proposed"], [8004, "parked"],
  ]);
  assert.deepEqual(snapshot.unplaced[0].boardFields, [{ name: "Status", value: "Review" }]);
  assert.deepEqual(snapshot.unplaced[0].priority, 9);
  assert.deepEqual(snapshot.proposed.includes(8003), true);
  assert(snapshot.parked.some((item) => item.number === 8004));
  assert(snapshot.gaps.some((gap) => gap.code === "ITEM_APPROVED_UNPLACED" && gap.ref === "issue #8001"));
  assert(snapshot.gaps.some((gap) => gap.code === "ITEM_INVESTIGATE_ONLY_UNPLACED" && gap.ref === "issue #8002"));
  assert.equal(snapshot.gaps.some((gap) => ["ITEM_APPROVED_UNPLACED", "ITEM_INVESTIGATE_ONLY_UNPLACED"].includes(gap.code) && ["issue #8003", "issue #8004"].includes(gap.ref)), false);
  assert.deepEqual(snapshot.items.some((item) => [8001, 8002, 8003, 8004].includes(item.number)), false);
  assert.deepEqual(snapshot.queue.todo.some((item) => [8001, 8002, 8003, 8004].includes(item.number)), false);
  assert.deepEqual(snapshot.lanes.flatMap((lane) => [lane.current, lane.ready].flat()).some((number) => [8001, 8002, 8003, 8004].includes(number)), false);
});
