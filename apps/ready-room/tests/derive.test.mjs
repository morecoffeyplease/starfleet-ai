import test from "node:test";
import assert from "node:assert/strict";
import { deriveProject, pullRequestStage, STAGES } from "../lib/derive.mjs";
import { configFixture, rawFixture, snapshotFixture } from "./helpers.mjs";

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

test("4.6 watch list: four signals, queue attempts, transitive bottleneck, quiet, and idle lane", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.deepEqual(Object.keys(snapshot.watch), ["stuck", "bottleneck", "quiet", "idleLane"]);
  assert.equal(snapshot.watch.stuck[0].pr, 114);
  assert.equal(snapshot.watch.stuck[0].label, "5 merge queue attempts");
  assert.equal(snapshot.watch.bottleneck[0].number, 41);
  assert.equal(snapshot.watch.bottleneck[0].waitsOnCount, 2);
  assert.equal(snapshot.watch.quiet[0].label, "No visible activity");
  assert.equal(snapshot.watch.idleLane[0].name, "Quiet lane");
});

test("4.7 queue: ordered to-do, in-progress, and recently closed sections", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.deepEqual(snapshot.queue, { todo: [37], inProgress: [18], done: [38] });
});

test("4.8 map layout: lane order, gate depth, workstream spans, and stretch start", () => {
  const snapshot = deriveProject(rawFixture(), configFixture());
  assert.deepEqual(snapshot.lanes.map((lane) => lane.name), ["Release path", "Core", "Quiet lane", "Stretch"]);
  assert.deepEqual(snapshot.milestones.find((item) => item.number === 5).span, [4, 4]);
  assert.deepEqual(snapshot.milestones.find((item) => item.number === 6).span, [1, 3]);
  assert.deepEqual(snapshot.milestones.find((item) => item.number === 8).span, [2, 4]);
});

test("the derived snapshot matches the checked-in Trailhead expected snapshot", () => {
  assert.deepEqual(deriveProject(rawFixture(), configFixture()), snapshotFixture());
});
