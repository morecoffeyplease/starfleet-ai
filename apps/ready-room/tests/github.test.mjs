import test from "node:test";
import assert from "node:assert/strict";
import { readIssueRecord, readProject } from "../lib/github.mjs";
import { configFixture, fakeGhRun, rawFixture } from "./helpers.mjs";

function operation(call) {
  const query = call.args.find((argument) => argument.startsWith("query=")) || "";
  return query.match(/query\s+(\w+)/)?.[1] || "unknown";
}

function variables(call) {
  const result = {};
  for (let index = 0; index < call.args.length; index++) if (call.args[index] === "-F") {
    const [key, ...parts] = call.args[++index].split("=");
    const name = key.replace(/\[\]$/, "");
    const value = parts.join("=");
    if (key.endsWith("[]")) {
      result[name] ||= [];
      result[name].push(value);
    } else result[name] = value;
  }
  return result;
}

function issue(number, fields = {}) {
  return {
    number,
    title: `Issue ${number}`,
    url: `https://github.com/example-org/trailhead/issues/${number}`,
    state: "OPEN",
    closedAt: null,
    updatedAt: "2026-12-01T21:00:00.000Z",
    body: "",
    labels: [],
    parent: null,
    subIssues: [],
    blockedBy: [],
    blocking: [],
    comments: [],
    crossReferences: [],
    ...fields,
  };
}

function pullRequest(number) {
  return {
    number,
    title: `PR ${number}`,
    url: `https://github.com/example-org/trailhead/pull/${number}`,
    state: "OPEN",
    isDraft: true,
    isInMergeQueue: false,
    baseRefName: "main",
    mergedAt: null,
    updatedAt: "2026-12-01T21:00:00.000Z",
    body: "",
    reviews: { totalCount: 0 },
    comments: [],
    reviewRequests: { totalCount: 0, nodes: [] },
    timelineItems: [],
  };
}

test("readProject uses only the injected GitHub runner and normalizes the Trailhead fixture", async () => {
  const raw = rawFixture();
  const calls = [];
  const result = await readProject(configFixture(), fakeGhRun(raw, 100, calls));
  assert.equal(result.issues.length, raw.issues.length);
  assert.equal(result.pullRequests.length, raw.pullRequests.length);
  assert.deepEqual([...result.issues].sort((a, b) => a.number - b.number), [...raw.issues].sort((a, b) => a.number - b.number));
  assert.deepEqual([...result.pullRequests].sort((a, b) => a.number - b.number), [...raw.pullRequests].sort((a, b) => a.number - b.number));
  assert.deepEqual(result.lanesByIssue, raw.lanesByIssue);
  const issueQuery = calls.find((call) => operation(call) === "ReadyRoomIssue").args.find((argument) => argument.startsWith("query="));
  const pullRequestQuery = calls.find((call) => operation(call) === "ReadyRoomPullRequest").args.find((argument) => argument.startsWith("query="));
  assert.match(issueQuery, /comments\(first: 100, after: \$commentsAfter\) \{ nodes \{ authorAssociation body createdAt \}/);
  assert.match(pullRequestQuery, /isDraft isInMergeQueue authorAssociation baseRefName/);
  assert.match(pullRequestQuery, /comments\(first: 100, after: \$commentsAfter\) \{ nodes \{ authorAssociation body createdAt \}/);
  assert(calls.every((call) => call.command === "gh"));
});

test("readProject reads labelled roots and milestone trees, then only referenced pull requests", async () => {
  const raw = {
    issues: [
      issue(1, { labels: ["ready-room:milestone", "ready-room:gate"], subIssues: [2], blockedBy: [{ number: 98, state: "OPEN" }] }),
      issue(2, { parent: { number: 1 }, subIssues: [3] }),
      issue(3, { parent: { number: 2 }, crossReferences: [101], subIssues: [4] }),
      issue(4, { parent: { number: 3 }, body: "- [ ] 1. Finish route (blocked by PR #102 on release/alpha)" }),
      issue(90, { labels: ["ready-room:approved"] }),
      issue(98),
      issue(99),
    ],
    pullRequests: [pullRequest(101), pullRequest(102), pullRequest(103)],
    lanesByIssue: {},
  };
  const config = { ...configFixture(), lanes: { source: "none" } };
  const calls = [];
  const result = await readProject(config, fakeGhRun(raw, 100, calls));
  const issueCalls = calls.filter((call) => operation(call) === "ReadyRoomIssue");
  const prCalls = calls.filter((call) => operation(call) === "ReadyRoomPullRequest");
  assert.deepEqual(issueCalls.map((call) => Number(variables(call).number)), [1, 90, 2, 3, 4]);
  assert.deepEqual(result.issues.map((item) => item.number), [1, 90, 2, 3, 4]);
  assert.deepEqual(prCalls.map((call) => Number(variables(call).number)), [101, 102]);
  assert.deepEqual(result.pullRequests.map((item) => item.number), [101, 102]);
  assert(!issueCalls.some((call) => Number(variables(call).number) === 99));
  assert(!issueCalls.some((call) => Number(variables(call).number) === 98));
  assert(!prCalls.some((call) => Number(variables(call).number) === 103));
  assert.match(issueCalls[0].args.find((argument) => argument.startsWith("query=")), /blockedBy\(first: 100, after: \$blockedByAfter\) \{ nodes \{ number state title url \}/);
});

test("readProject terminates sub-issue cycles and requests each issue once", async () => {
  const raw = {
    issues: [
      issue(1, { labels: ["ready-room:milestone", "ready-room:gate"], subIssues: [2] }),
      issue(2, { parent: { number: 1 }, subIssues: [1] }),
    ],
    pullRequests: [],
    lanesByIssue: {},
  };
  const calls = [];
  await readProject({ ...configFixture(), lanes: { source: "none" } }, fakeGhRun(raw, 100, calls));
  const issueCalls = calls.filter((call) => operation(call) === "ReadyRoomIssue");
  assert.deepEqual(issueCalls.map((call) => Number(variables(call).number)), [1, 2]);
});

test("readProject uses configured label names and defaults for the remaining contract labels", async () => {
  const raw = {
    issues: [issue(7, { labels: ["roadmap:milestone"] })],
    pullRequests: [],
    lanesByIssue: {},
  };
  const config = { ...configFixture(), labels: { milestone: "roadmap:milestone" }, lanes: { source: "none" } };
  const calls = [];
  const result = await readProject(config, fakeGhRun(raw, 100, calls));
  const labels = variables(calls.find((call) => operation(call) === "ReadyRoomRepositoryIssues")).labels;
  assert.equal(labels.length, 11);
  assert(labels.includes("roadmap:milestone"));
  assert(labels.includes("ready-room:declined"));
  assert.deepEqual(result.issues.map((item) => item.number), [7]);
});

test("Trailhead snapshot read uses 54 gh calls with no repository-wide pull request scan", async () => {
  const calls = [];
  await readProject(configFixture(), fakeGhRun(rawFixture(), 100, calls));
  const counts = Object.fromEntries([...new Set(calls.map(operation))].map((name) => [name, calls.filter((call) => operation(call) === name).length]));
  assert.equal(calls.length, 54, "1 labelled issue list + 34 unique issue reads + 18 referenced PR reads + 1 project-item lane read");
  assert.deepEqual(counts, {
    ReadyRoomRepositoryIssues: 1,
    ReadyRoomIssue: 34,
    ReadyRoomPullRequest: 18,
    ReadyRoomProjectItems: 1,
  });
  const boardQuery = calls.find((call) => operation(call) === "ReadyRoomProjectItems").args.find((argument) => argument.startsWith("query="));
  assert.match(boardQuery, /repositoryOwner\(login: \$owner\)/);
  assert.match(boardQuery, /\.\.\. on ProjectV2Owner/);
  assert.doesNotMatch(boardQuery, /organization\(login: \$owner\)|user\(login: \$owner\)/);
});

test("readProject follows every top-level and nested connection cursor", async () => {
  const raw = rawFixture();
  const calls = [];
  const result = await readProject(configFixture(), fakeGhRun(raw, 1, calls));
  assert.deepEqual([...result.issues].sort((a, b) => a.number - b.number), [...raw.issues].sort((a, b) => a.number - b.number));
  assert.deepEqual([...result.pullRequests].sort((a, b) => a.number - b.number), [...raw.pullRequests].sort((a, b) => a.number - b.number));
  assert(calls.some((call) => call.args.includes("-F") && call.args.some((argument) => argument === "after=1")));
  assert(calls.filter((call) => operation(call) === "ReadyRoomIssue").length > raw.issues.length);
  assert(calls.some((call) => variables(call).timelineAfter === "1"));
  assert(calls.some((call) => variables(call).labelsAfter === "1"));
});

test("readIssueRecord pages cross-references with the cursor variable declared by its query", async () => {
  const crossReferences = Array.from({ length: 237 }, (_, index) => 101 + index);
  const raw = {
    issues: [issue(42, { crossReferences })],
    pullRequests: [],
    lanesByIssue: {},
  };
  const calls = [];
  const result = await readIssueRecord(fakeGhRun(raw, 100, calls), 42, "example-org/trailhead");
  assert.deepEqual(result.crossReferences, crossReferences);
  assert(calls.some((call) => operation(call) === "ReadyRoomIssue" && variables(call).timelineAfter === "100"));
  assert(calls.some((call) => operation(call) === "ReadyRoomIssue" && variables(call).timelineAfter === "200"));
  assert(calls.every((call) => variables(call).timelineItemsAfter === undefined));
});

test("fake pagination follows declared cursors for issue, pull request, and project connections", async () => {
  const comment = (index) => ({ authorAssociation: "OWNER", body: `Comment ${index}`, createdAt: `2026-12-0${index}T00:00:00Z` });
  const raw = {
    issues: [
      issue(1, {
        labels: ["ready-room:milestone", "ready-room:gate", "another-label"],
        subIssues: [2, 3],
        blockedBy: [{ number: 90, state: "OPEN" }, { number: 91, state: "CLOSED" }],
        blocking: [{ number: 92, state: "OPEN" }, { number: 93, state: "CLOSED" }],
        comments: [comment(1), comment(2)],
        crossReferences: [101, 102],
      }),
      issue(2, { parent: { number: 1 } }),
      issue(3, { parent: { number: 1 } }),
      issue(4, { labels: ["ready-room:approved"] }),
    ],
    pullRequests: [{
      ...pullRequest(101),
      comments: [comment(1), comment(2)],
      timelineItems: [{ __typename: "ReadyForReviewEvent" }, { __typename: "ConvertToDraftEvent" }],
      reviewRequests: { totalCount: 2, nodes: [{ id: "request-1" }, { id: "request-2" }] },
      reviews: { totalCount: 2, nodes: [{ id: "review-1" }, { id: "review-2" }] },
    }, pullRequest(102)],
    projectBoard: {
      ownerType: "organization",
      fields: [
        { id: "field-lane", name: "Lane", type: "text" },
        { id: "field-focus", name: "Focus", type: "text" },
      ],
      items: [
        { number: 2, values: { Lane: "Release path", Focus: "Sample route" } },
        { number: 3, values: { Lane: "Core", Focus: "Map" } },
      ],
    },
    lanesByIssue: {},
  };
  const config = {
    ...configFixture(),
    lanes: { source: "none" },
    projectBoard: { owner: "example-org", number: 7, fields: { lane: "Lane", extra: ["Focus"] } },
  };
  const calls = [];
  const result = await readProject(config, fakeGhRun(raw, 1, calls));
  const calledWithCursor = (queryName, field, value = "1", number = null) => calls.some((call) =>
    operation(call) === queryName && variables(call)[field] === value && (number === null || Number(variables(call).number) === number));

  assert(calledWithCursor("ReadyRoomRepositoryIssues", "after"));
  for (const cursor of ["labelsAfter", "subIssuesAfter", "blockedByAfter", "blockingAfter", "commentsAfter", "timelineAfter"])
    assert(calledWithCursor("ReadyRoomIssue", cursor, "1", 1), `issue query follows ${cursor}`);
  for (const cursor of ["commentsAfter", "timelineAfter", "reviewRequestsAfter", "reviewsAfter"])
    assert(calledWithCursor("ReadyRoomPullRequest", cursor, "1", 101), `pull request query follows ${cursor}`);
  assert(calledWithCursor("ReadyRoomProjectItems", "after"));
  assert(calledWithCursor("ReadyRoomProjectFields", "after"));
  assert(calledWithCursor("ReadyRoomProjectItemFields", "after"));
  assert.equal(result.issues.find((item) => item.number === 1).crossReferences.length, 2);
  assert.equal(result.pullRequests.find((item) => item.number === 101).reviews.totalCount, 2);
  assert.equal(result.pullRequests.find((item) => item.number === 101).reviewRequests.nodes.length, 2);
  assert.equal(result.boardByIssue[2].lane, "Release path");
  assert.deepEqual(result.boardByIssue[2].boardFields, [{ name: "Focus", value: "Sample route" }]);
});

test("fake GitHub rejects unlabelled repository issue queries and every repository pull request query", async () => {
  const run = fakeGhRun(rawFixture());
  await assert.rejects(
    run("gh", ["api", "graphql", "-f", "query=query BadIssueRead { repository { issues(first: 100) { nodes { number } } } }"]),
    /requires a labels filter on repository\.issues/,
  );
  await assert.rejects(
    run("gh", ["api", "graphql", "-f", "query=query BadPullRequestRead { repository { pullRequests(first: 100) { nodes { number } } } }"]),
    /rejects repository\.pullRequests queries/,
  );
});

test("GitHub schema errors name the query constant that needs correction", async () => {
  const raw = rawFixture();
  const runner = fakeGhRun(raw);
  await assert.rejects(
    readProject(configFixture(), async (command, args, options) => {
      const query = args.find((arg) => arg.startsWith("query=")) || "";
      if (query.includes("ReadyRoomPullRequest(")) return JSON.stringify({ errors: [{ message: "Cannot query field isInMergeQueue" }] });
      return runner(command, args, options);
    }),
    /QUERY_PULL_REQUEST failed: Cannot query field isInMergeQueue/,
  );
});
