import test from "node:test";
import assert from "node:assert/strict";
import { readProject } from "../lib/github.mjs";
import { configFixture, fakeGhRun, rawFixture } from "./helpers.mjs";

test("readProject uses only the injected GitHub runner and normalizes the Trailhead fixture", async () => {
  const raw = rawFixture();
  const calls = [];
  const result = await readProject(configFixture(), fakeGhRun(raw, 100, calls));
  assert.equal(result.issues.length, raw.issues.length);
  assert.equal(result.pullRequests.length, raw.pullRequests.length);
  assert.deepEqual(result.issues, raw.issues);
  assert.deepEqual(result.pullRequests, raw.pullRequests);
  assert.deepEqual(result.lanesByIssue, raw.lanesByIssue);
  assert(calls.length > raw.issues.length + raw.pullRequests.length);
  assert(calls.every((call) => call.command === "gh"));
});

test("readProject follows every top-level and nested connection cursor", async () => {
  const raw = rawFixture();
  const calls = [];
  const result = await readProject(configFixture(), fakeGhRun(raw, 1, calls));
  assert.deepEqual(result.issues, raw.issues);
  assert.deepEqual(result.pullRequests, raw.pullRequests);
  assert(calls.some((call) => call.args.includes("-F") && call.args.some((arg) => arg.startsWith("after=1"))));
  assert(calls.filter((call) => call.args.some((arg) => arg.includes("ReadyRoomIssueDetails"))).length > raw.issues.length);
});

test("GitHub schema errors name the query constant that needs correction", async () => {
  const raw = rawFixture();
  const runner = fakeGhRun(raw);
  await assert.rejects(
    readProject(configFixture(), async (command, args, options) => {
      const query = args.find((arg) => arg.startsWith("query=")) || "";
      if (query.includes("ReadyRoomRepositoryPullRequests")) return JSON.stringify({ errors: [{ message: "Cannot query field isInMergeQueue" }] });
      return runner(command, args, options);
    }),
    /QUERY_REPOSITORY_PULL_REQUESTS failed: Cannot query field isInMergeQueue/,
  );
});
