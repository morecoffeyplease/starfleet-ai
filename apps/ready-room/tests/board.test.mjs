import test from "node:test";
import assert from "node:assert/strict";
import { readProject } from "../lib/github.mjs";
import { deriveProject, dispatchMeaning, nextDispatchItem } from "../lib/derive.mjs";
import { configFixture, fakeGhRun, rawFixture } from "./helpers.mjs";

const fieldDefinitions = [
  { id: "field-lane", name: "Lane", type: "text" },
  { id: "field-dispatch", name: "Dispatch", type: "single_select" },
  { id: "field-wait", name: "Waiting on", type: "text" },
  { id: "field-priority", name: "Priority", type: "number" },
  { id: "field-status", name: "Status", type: "single_select" },
  { id: "field-launch", name: "Launch priority", type: "single_select" },
];

function boardConfig() {
  return {
    ...configFixture(),
    lanes: { source: "none" },
    projectBoard: {
      owner: "trailhead-user",
      number: 7,
      fields: { lane: "Lane", dispatch: "Dispatch", waitingOn: "Waiting on", priority: "Priority", extra: ["Status", "Launch priority"] },
      dispatchOptions: { ready: "Ready", owned: "Owned", waiting: "Waiting", decision: "Decision", tracker: "Tracker" },
    },
  };
}

function rawBoard() {
  const raw = rawFixture();
  raw.projectBoard = {
    ownerType: "user",
    fields: structuredClone(fieldDefinitions),
    items: raw.issues.map((issue) => ({
      number: issue.number,
      values: issue.number === 18
        ? { Lane: "Core", Dispatch: "Ready", "Waiting on": "See #19 before continuing", Priority: 4, Status: "In pilot", "Launch priority": "High" }
        : {},
    })),
  };
  return raw;
}

function basicIssue(number, fields = {}) {
  return {
    number,
    title: `Trailhead work ${number}`,
    url: `https://github.com/example-org/trailhead/issues/${number}`,
    state: "OPEN",
    closedAt: null,
    updatedAt: "2026-12-02T12:00:00.000Z",
    body: "- [ ] 1. Complete the sample step",
    labels: ["ready-room:approved"],
    parent: { number: 1 },
    subIssues: [],
    blockedBy: [],
    blocking: [],
    comments: [],
    crossReferences: [],
    ...fields,
  };
}

function derivedBoardFixture() {
  const milestone = {
    number: 1,
    title: "Trailhead milestone",
    url: "https://github.com/example-org/trailhead/issues/1",
    state: "OPEN",
    closedAt: null,
    updatedAt: "2026-12-02T12:00:00.000Z",
    body: "## Done means\nThe sample works.\n\n## Belongs here\nRoute work.\n\n## Does not belong\nUnrelated work.\n\n## Lane\nCore",
    labels: ["ready-room:milestone", "ready-room:gate"],
    parent: null,
    subIssues: [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21],
    blockedBy: [], blocking: [], comments: [], crossReferences: [],
  };
  const issues = [
    milestone,
    basicIssue(10), basicIssue(11), basicIssue(12), basicIssue(13), basicIssue(14),
    basicIssue(15, { blockedBy: [{ number: 999, state: "OPEN" }] }),
    basicIssue(16), basicIssue(17), basicIssue(18),
    basicIssue(19, { labels: ["ready-room:proposed"] }),
    basicIssue(20, { labels: ["ready-room:parked"] }),
    basicIssue(21, { state: "CLOSED", closedAt: "2026-12-02T12:00:00.000Z" }),
    basicIssue(999, { parent: null, labels: [] }),
  ];
  const raw = {
    issues,
    pullRequests: [],
    lanesByIssue: { 15: "Core", 16: "Core" },
    boardByIssue: {
      10: { lane: null, dispatch: "Ready", priority: 2, waitingOn: "", boardFields: [{ name: "Status", value: "In pilot" }] },
      11: { lane: "Core", dispatch: "Ready", priority: 2, waitingOn: "", boardFields: [] },
      12: { dispatch: "Ready", priority: null, waitingOn: "", boardFields: [] },
      13: { dispatch: "Tracker", priority: null, waitingOn: "", boardFields: [] },
      14: { dispatch: "Decision", priority: null, waitingOn: "", boardFields: [] },
      15: { lane: "Core", dispatch: "Owned", priority: 3, waitingOn: "Waiting for #999 to close", boardFields: [] },
      16: { lane: "Core", dispatch: "Waiting", priority: null, waitingOn: "#10 needs review", boardFields: [] },
      17: { dispatch: "Later", priority: null, waitingOn: "", boardFields: [] },
      18: { dispatch: null, priority: null, waitingOn: "", boardFields: [] },
      19: { dispatch: "Ready", priority: null, waitingOn: "", boardFields: [] },
      20: { dispatch: "Ready", priority: null, waitingOn: "", boardFields: [] },
      21: { dispatch: "Ready", priority: null, waitingOn: "", boardFields: [] },
    },
    boardFieldIds: { "trailhead-user:7": { lane: "field-lane", dispatch: "field-dispatch", waitingOn: "field-wait", priority: "field-priority", "extra:Status": "field-status", "extra:Launch priority": "field-launch" } },
    boardFieldProblems: [],
    asks: [],
  };
  const config = boardConfig();
  return { raw, config };
}

function operation(call) {
  const query = call.args.find((argument) => argument.startsWith("query=")) || "";
  return query.match(/query\s+(\w+)/)?.[1] || "unknown";
}

test("Project V2 board reads support organization and user owners, typed values, and extra fields", async () => {
  for (const ownerType of ["organization", "user"]) {
    const raw = rawBoard();
    raw.projectBoard.ownerType = ownerType;
    const calls = [];
    const result = await readProject(boardConfig(), fakeGhRun(raw, 100, calls));
    assert.equal(result.boardByIssue[18].lane, "Core");
    assert.equal(result.boardByIssue[18].dispatch, "Ready");
    assert.equal(result.boardByIssue[18].waitingOn, "See #19 before continuing");
    assert.equal(result.boardByIssue[18].priority, 4);
    assert.deepEqual(result.boardByIssue[18].boardFields, [
      { name: "Status", value: "In pilot" },
      { name: "Launch priority", value: "High" },
    ]);
    assert.deepEqual(Object.keys(result.boardFieldIds["trailhead-user:7"]).sort(), ["dispatch", "extra:Launch priority", "extra:Status", "lane", "priority", "waitingOn"].sort());
    const query = calls.find((call) => operation(call) === "ReadyRoomProjectItems").args.find((argument) => argument.startsWith("query="));
    assert.match(query, /repositoryOwner\(login: \$owner\)/);
    assert.match(query, /\.\.\. on ProjectV2Owner/);
    assert.doesNotMatch(query, /organization\(login: \$owner\)|user\(login: \$owner\)/);
    assert.match(query, /ProjectV2ItemFieldNumberValue/);
  }
});

test("the recorded fake rejects the old dual-owner Project V2 query", async () => {
  const raw = rawBoard();
  raw.projectBoard.ownerType = "organization";
  const oldQuery = `query ReadyRoomProjectItems($owner: String!, $number: Int!, $after: String) {
    organization(login: $owner) { projectV2(number: $number) { id } }
    user(login: $owner) { projectV2(number: $number) { id } }
  }`;
  await assert.rejects(
    fakeGhRun(raw)("gh", ["api", "graphql", "-f", `query=${oldQuery}`, "-F", "owner=ButterTrip", "-F", "number=7"]),
    /Could not resolve to a User with the login of 'ButterTrip'/,
  );
});

test("every board field role can be omitted while the board identity remains configured", async () => {
  const config = boardConfig();
  delete config.projectBoard.fields;
  const result = await readProject(config, fakeGhRun(rawBoard()));
  assert.deepEqual(result.boardFieldIds["trailhead-user:7"], {});
  assert.equal(result.boardByIssue[18].lane, undefined);
  const snapshot = deriveProject({ ...derivedBoardFixture().raw, boardFieldIds: result.boardFieldIds }, config);
  assert.equal(snapshot.board.dispatchConfigured, false);
  assert.equal(snapshot.items.every((item) => item.dispatch === null && item.waitingOn === "" && item.priority === null), true);
});

test("board field definitions and item field values continue through their cursors", async () => {
  const raw = rawBoard();
  const extras = Array.from({ length: 97 }, (_, index) => `Extra ${index}`);
  const coreFields = raw.projectBoard.fields.filter((field) => !["Priority", "Status", "Launch priority"].includes(field.name));
  raw.projectBoard.fields = [
    ...coreFields,
    { id: "field-status", name: "Status", type: "single_select" },
    { id: "field-launch", name: "Launch priority", type: "single_select" },
    ...extras.map((name, index) => ({ id: `field-extra-${index}`, name, type: "text" })),
    { id: "field-priority", name: "Priority", type: "number" },
  ];
  const item = raw.projectBoard.items.find((candidate) => candidate.number === 18);
  for (const [index, name] of extras.entries()) item.values[name] = `Value ${index}`;
  const config = boardConfig();
  config.projectBoard.fields.extra = ["Status", "Launch priority", ...extras];
  const calls = [];
  const result = await readProject(config, fakeGhRun(raw, 100, calls));
  assert.equal(result.boardByIssue[18].priority, 4);
  assert.equal(result.boardByIssue[18].boardFields.length, 99);
  assert.deepEqual(result.boardByIssue[18].boardFields.at(-1), { name: "Extra 96", value: "Value 96" });
  const fieldsQuery = calls.find((call) => operation(call) === "ReadyRoomProjectFields").args.find((argument) => argument.startsWith("query="));
  assert.match(fieldsQuery, /repositoryOwner\(login: \$owner\)/);
  assert.match(fieldsQuery, /\.\.\. on ProjectV2Owner/);
  assert(calls.some((call) => operation(call) === "ReadyRoomProjectFields"));
  assert(calls.some((call) => operation(call) === "ReadyRoomProjectItemFields"));
});

test("empty and unknown dispatch options are unclassified, while a missing field has a named gap", async () => {
  const raw = rawBoard();
  raw.projectBoard.items.find((item) => item.number === 18).values.Dispatch = "Later";
  raw.projectBoard.items.find((item) => item.number === 19).values.Dispatch = "";
  const result = await readProject(boardConfig(), fakeGhRun(raw));
  assert.equal(result.boardByIssue[18].dispatch, "Later");
  assert.equal(result.boardByIssue[19]?.dispatch, undefined);
  const unclassifiedInput = derivedBoardFixture();
  unclassifiedInput.raw.boardByIssue[10].dispatch = "Later";
  unclassifiedInput.raw.boardByIssue[11].dispatch = null;
  const unclassified = deriveProject(unclassifiedInput.raw, unclassifiedInput.config);
  assert.equal(unclassified.items.find((item) => item.number === 10).dispatch, "unclassified");
  assert.equal(unclassified.items.find((item) => item.number === 11).dispatch, "unclassified");

  const config = boardConfig();
  config.projectBoard.fields.dispatch = "Missing dispatch field";
  const missing = await readProject(config, fakeGhRun(raw));
  assert(missing.boardFieldProblems.some((problem) => problem.code === "BOARD_FIELD_MISSING" && problem.ref === "board field Missing dispatch field"));
  assert.equal(missing.boardByIssue[18].dispatch, undefined);
  const snapshot = deriveProject({ ...derivedBoardFixture().raw, boardFieldProblems: missing.boardFieldProblems }, config);
  assert(snapshot.gaps.some((gap) => gap.code === "BOARD_FIELD_MISSING" && gap.ref === "board field Missing dispatch field"));
  assert.equal(snapshot.items.find((item) => item.number === 10).dispatch, null);
  assert.deepEqual(snapshot.dispatch.unclassified, []);
});

test("dispatch option names can be mapped by project config", () => {
  const config = boardConfig();
  config.projectBoard.dispatchOptions = { ready: "Go", owned: "Held", waiting: "Paused", decision: "Ask", tracker: "Reference" };
  assert.deepEqual(["Go", "Held", "Paused", "Ask", "Reference"].map((value) => dispatchMeaning(value, config.projectBoard)), ["ready", "owned", "waiting", "decision", "tracker"]);
  assert.equal(dispatchMeaning("Ready", config.projectBoard), "unclassified");
});

test("field ids survive snapshots and a renamed configured field is reported by name", async () => {
  const raw = rawBoard();
  const config = boardConfig();
  const initial = await readProject(config, fakeGhRun(raw));
  const remembered = { "trailhead-user:7": initial.boardFieldIds["trailhead-user:7"] };
  raw.projectBoard.fields.find((field) => field.id === "field-priority").name = "Urgency";
  const renamed = await readProject(config, fakeGhRun(raw), { boardFieldIds: remembered });
  assert(renamed.boardFieldProblems.some((problem) => problem.code === "BOARD_FIELD_RENAMED" && problem.role === "priority" && problem.ref === "board field Priority"));
  assert.equal(renamed.boardFieldIds["trailhead-user:7"].priority, "field-priority");
  const snapshot = deriveProject({ ...derivedBoardFixture().raw, boardFieldIds: renamed.boardFieldIds, boardFieldProblems: renamed.boardFieldProblems }, config);
  assert.equal(snapshot.board.priorityAvailable, false);
  assert(snapshot.gaps.some((gap) => gap.code === "BOARD_FIELD_RENAMED" && gap.ref === "board field Priority"));
  assert.equal(snapshot.gaps.some((gap) => gap.code === "BOARD_PRIORITY_UNRANKED"), false);
});

test("dispatch, priority, lane lists, and blocker evidence share one derived result", () => {
  const { raw, config } = derivedBoardFixture();
  const snapshot = deriveProject(raw, config);
  assert.deepEqual(snapshot.queue.todo.map((row) => row.number), [10, 11, 15]);
  assert.deepEqual(snapshot.queue.unranked.map((row) => row.number), [12]);
  assert.deepEqual(snapshot.queue.priorityTies, [{ priority: 2, items: [10, 11] }]);
  assert(snapshot.gaps.some((gap) => gap.code === "BOARD_PRIORITY_TIE" && gap.ref === "priority 2"));
  assert(snapshot.gaps.some((gap) => gap.code === "BOARD_PRIORITY_UNRANKED" && gap.ref === "issue #12"));
  for (const number of [13, 14, 16, 17, 18, 19, 20, 21])
    assert.equal(snapshot.gaps.some((gap) => gap.code === "BOARD_PRIORITY_UNRANKED" && gap.ref === `issue #${number}`), false);
  assert.equal(snapshot.items.find((item) => item.number === 17).dispatch, "unclassified");
  assert.equal(snapshot.items.find((item) => item.number === 18).dispatch, "unclassified");
  for (const number of [19, 20, 21]) assert.equal(snapshot.items.find((item) => item.number === number).dispatch, null);
  for (const number of [19, 20, 21]) assert.equal(snapshot.dispatch.unclassified.includes(number), false);
  assert.deepEqual(snapshot.dispatch.decisions, [14]);
  assert.deepEqual(snapshot.lanes.find((lane) => lane.name === "Core").current, [15]);
  assert.deepEqual(snapshot.lanes.find((lane) => lane.name === "Core").ready, [11]);
  assert.deepEqual(snapshot.dispatch.ready, [10, 11, 12]);
  assert.deepEqual(snapshot.dispatch.unassignedReady, [10, 12]);
  assert.equal(snapshot.items.find((item) => item.number === 11).assigned, true);
  assert.equal(nextDispatchItem(snapshot, "Core").number, 11);
  assert.equal(nextDispatchItem(snapshot, "Other lane").number, 10);
  assert.equal(snapshot.items.find((item) => item.number === 16).pill, "To do");
  assert.equal(snapshot.items.find((item) => item.number === 16).blockers.length, 0);
  assert.equal(snapshot.items.find((item) => item.number === 15).waitingOn, "Waiting for #999 to close");
  assert.equal(snapshot.items.find((item) => item.number === 15).blockers[0].number, 999);
  assert.deepEqual(snapshot.items.find((item) => item.number === 10).boardFields, [{ name: "Status", value: "In pilot" }]);
});

test("Ready work with an open GitHub blocker remains ranked but is not offered", () => {
  const { raw, config } = derivedBoardFixture();
  raw.issues.find((issue) => issue.number === 10).blockedBy = [{ number: 999, state: "OPEN" }];
  const snapshot = deriveProject(raw, config);
  assert.equal(snapshot.queue.todo.find((item) => item.number === 10).priority, 2);
  assert.equal(snapshot.dispatch.ready.includes(10), false);
  assert.equal(snapshot.lanes.find((lane) => lane.name === "Core").ready.includes(10), false);
});

test("without a board, the original Queue shape and lane behavior remain in place", () => {
  const raw = rawFixture();
  const config = configFixture();
  const snapshot = deriveProject(raw, config);
  assert.deepEqual(snapshot.board, { owner: "example-org", number: 7, fieldIds: {}, fieldIdsByProject: {}, dispatchConfigured: false, dispatchAvailable: false, priorityConfigured: false, priorityAvailable: false, waitingOnConfigured: false, waitingOnAvailable: false });
  assert.equal(Object.hasOwn(snapshot.queue, "unranked"), false);
  assert.equal(snapshot.items.every((item) => item.dispatch === null && item.priority === null), true);
});
