import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { main } from "../bin/ready-room.mjs";
import { TEST_ROOT, configFixture, fakeGhRun, rawFixture, snapshotFixture } from "./helpers.mjs";

async function invoke(args, dependencies = {}) {
  let stdout = "";
  let stderr = "";
  const status = await main(args, {
    writeStdout: (chunk) => { stdout += String(chunk); },
    writeStderr: (chunk) => { stderr += String(chunk); },
    ...dependencies,
  });
  return { status, stdout, stderr };
}

function initProject(t, { priority = false, waitingOn = false } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-board-cli-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const project = path.join(root, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const config = configFixture();
  config.projectBoard = {
    owner: "example-org",
    number: 7,
    fields: { ...(priority ? { priority: "Priority" } : {}), ...(waitingOn ? { waitingOn: "Waiting on" } : {}) },
  };
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(config, null, 2) + "\n");
  return { root, project, config };
}

test("queue move and confirm refuse local changes when board priority is configured", async (t) => {
  const { root, project } = initProject(t, { priority: true });
  const queue = { order: [37], placements: { 37: { reason: "Proposed", proposed: true, moved: false } } };
  fs.writeFileSync(path.join(project, "queue.json"), JSON.stringify(queue, null, 2) + "\n");
  const before = fs.readFileSync(path.join(project, "queue.json"));
  for (const args of [
    ["queue", "move", "37", "--last", "--reason", "Move it", "--project", "trailhead", "--state", root],
    ["queue", "confirm", "37", "--project", "trailhead", "--state", root],
  ]) {
    const result = await invoke(args);
    assert.equal(result.status, 1);
    assert.match(result.stderr, /order is set by the priority number on the project board/);
    assert.deepEqual(fs.readFileSync(path.join(project, "queue.json")), before);
  }
});

test("show queue prints Unranked only when the snapshot has board priority configured", async (t) => {
  const unconfigured = initProject(t);
  const unconfiguredSnapshot = snapshotFixture();
  unconfiguredSnapshot.board = { priorityConfigured: false };
  fs.writeFileSync(path.join(unconfigured.project, "snapshot.json"), JSON.stringify(unconfiguredSnapshot, null, 2) + "\n");
  const unconfiguredResult = spawnSync(process.execPath, [path.join(TEST_ROOT, "bin/ready-room.mjs"), "show", "--project", "trailhead", "queue", "--state", unconfigured.root], { encoding: "utf8" });
  assert.equal(unconfiguredResult.status, 0, unconfiguredResult.stderr);
  assert.doesNotMatch(unconfiguredResult.stdout, /Unranked:/);

  const configured = initProject(t, { priority: true });
  const configuredSnapshot = snapshotFixture();
  configuredSnapshot.board = { priorityConfigured: true };
  configuredSnapshot.queue.unranked = [];
  fs.writeFileSync(path.join(configured.project, "snapshot.json"), JSON.stringify(configuredSnapshot, null, 2) + "\n");
  const configuredResult = spawnSync(process.execPath, [path.join(TEST_ROOT, "bin/ready-room.mjs"), "show", "--project", "trailhead", "queue", "--state", configured.root], { encoding: "utf8" });
  assert.equal(configuredResult.status, 0, configuredResult.stderr);
  assert.match(configuredResult.stdout, /Unranked:/);
});

test("note --blocked refuses board-owned waiting text while note --next still works", async (t) => {
  const { root, project } = initProject(t, { waitingOn: true });
  const snapshot = snapshotFixture();
  snapshot.items.find((item) => item.number === 37).waitingOn = "Waiting for #18 to confirm the route";
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshot, null, 2) + "\n");
  const refused = await invoke(["note", "37", "--project", "trailhead", "--state", root, "--next", "Review route", "--blocked", "Waiting on review"]);
  assert.equal(refused.status, 1);
  assert.match(refused.stderr, /Edit the board's Waiting on field instead/);
  assert.equal(fs.existsSync(path.join(project, "notes.json")), false);
  const saved = await invoke(["note", "37", "--project", "trailhead", "--state", root, "--next", "Review route", "--json"]);
  assert.equal(saved.status, 0, saved.stderr);
  assert.equal(JSON.parse(saved.stdout).next, "Review route");
  assert.equal(Object.hasOwn(JSON.parse(saved.stdout), "blocked"), false);
});

test("a failed issues, pull requests, or board read keeps the last snapshot and queue bytes", async (t) => {
  for (const [query, operation, source] of [["QUERY_ISSUE", "ReadyRoomIssue", "issues"], ["QUERY_PULL_REQUEST", "ReadyRoomPullRequest", "pull requests"], ["QUERY_PROJECT_ITEMS", "ReadyRoomProjectItems", "board"]]) {
    const { root, project } = initProject(t);
    const snapshotBytes = Buffer.from(JSON.stringify(snapshotFixture(), null, 2) + "\n");
    const queueBytes = Buffer.from(JSON.stringify({ order: [37], placements: {} }, null, 2) + "\n");
    fs.writeFileSync(path.join(project, "snapshot.json"), snapshotBytes);
    fs.writeFileSync(path.join(project, "queue.json"), queueBytes);
    const delegate = fakeGhRun(rawFixture());
    const result = await invoke(["snapshot", "--project", "trailhead", "--state", root], {
      now: () => new Date("2026-12-03T20:00:00.000Z"),
      run: async (command, args, options) => {
        const queryText = args.find((argument) => argument.startsWith("query=")) || "";
        if (queryText.includes(`query ${operation}(`)) throw new Error(`${query} failed: synthetic failure`);
        return delegate(command, args, options);
      },
    });
    assert.equal(result.status, 1, `${query}: ${result.stderr}`);
    assert.match(result.stderr, new RegExp(query));
    assert.deepEqual(fs.readFileSync(path.join(project, "snapshot.json")), snapshotBytes);
    assert.deepEqual(fs.readFileSync(path.join(project, "queue.json")), queueBytes);
    const failure = JSON.parse(fs.readFileSync(path.join(project, "snapshot.failure.json"), "utf8"));
    assert.equal(failure.attemptedAt, "2026-12-03T20:00:00.000Z");
    assert.equal(failure.source, source);
    assert.equal(failure.query, query);
  }
});

test("a missing board owner or project number keeps the last snapshot and records a clear board failure", async (t) => {
  const raw = rawFixture();
  raw.projectBoards = {
    "example-org:7": { ownerType: "organization", fields: [], items: [] },
  };
  for (const [owner, number, expectedMessage] of [
    ["missing-org", 7, 'could not find GitHub owner "missing-org"'],
    ["example-org", 8, 'could not find project board #8 under owner "example-org"'],
  ]) {
    const { root, project, config } = initProject(t);
    config.projectBoard.owner = owner;
    config.projectBoard.number = number;
    fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(config, null, 2) + "\n");
    const snapshotBytes = Buffer.from(JSON.stringify(snapshotFixture(), null, 2) + "\n");
    const queueBytes = Buffer.from(JSON.stringify({ order: [37], placements: {} }, null, 2) + "\n");
    fs.writeFileSync(path.join(project, "snapshot.json"), snapshotBytes);
    fs.writeFileSync(path.join(project, "queue.json"), queueBytes);

    const result = await invoke(["snapshot", "--project", "trailhead", "--state", root], {
      now: () => new Date("2026-12-03T20:00:00.000Z"),
      run: fakeGhRun(raw),
    });
    assert.equal(result.status, 1, result.stderr);
    assert.match(result.stderr, /QUERY_PROJECT_ITEMS/);
    assert.match(result.stderr, new RegExp(expectedMessage.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
    assert.deepEqual(fs.readFileSync(path.join(project, "snapshot.json")), snapshotBytes);
    assert.deepEqual(fs.readFileSync(path.join(project, "queue.json")), queueBytes);
    const failure = JSON.parse(fs.readFileSync(path.join(project, "snapshot.failure.json"), "utf8"));
    assert.equal(failure.attemptedAt, "2026-12-03T20:00:00.000Z");
    assert.equal(failure.source, "board");
    assert.equal(failure.query, "QUERY_PROJECT_ITEMS");
    assert.match(failure.message, new RegExp(expectedMessage.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
  }
});

test("a successful snapshot clears the saved failure", async (t) => {
  const { root, project } = initProject(t);
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(project, "snapshot.failure.json"), JSON.stringify({ attemptedAt: "2026-12-03T19:00:00.000Z", source: "board", query: "QUERY_PROJECT_ITEMS", message: "Failed." }) + "\n");
  const result = await invoke(["snapshot", "--project", "trailhead", "--state", root, "--json"], { run: fakeGhRun(rawFixture()) });
  assert.equal(result.status, 0, result.stderr);
  assert.equal(fs.existsSync(path.join(project, "snapshot.failure.json")), false);
});

test("show and doctor report saved snapshot age and the latest failed source", async (t) => {
  const { root, project } = initProject(t);
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(project, "snapshot.failure.json"), JSON.stringify({
    attemptedAt: "2026-12-03T19:00:00.000Z", source: "board", query: "QUERY_PROJECT_ITEMS", message: "Synthetic board failure.",
  }) + "\n");
  const shown = spawnSync(process.execPath, [path.join(TEST_ROOT, "bin/ready-room.mjs"), "show", "--project", "trailhead", "--state", root], { encoding: "utf8" });
  assert.equal(shown.status, 0, shown.stderr);
  assert.match(shown.stdout, /Snapshot age: \d+ day(s)? old/);
  assert.match(shown.stdout, /Latest read failed at 2026-12-03T19:00:00.000Z while reading board \(QUERY_PROJECT_ITEMS\)/);
  const doctor = await invoke(["doctor", "--project", "trailhead", "--state", root, "--json"], { env: { ...process.env, PATH: path.dirname(process.execPath) }, browserExists: () => false, now: () => new Date("2026-12-03T20:00:00.000Z") });
  const snapshotCheck = JSON.parse(doctor.stdout).checks.find((check) => check.name === "snapshot");
  assert.equal(snapshotCheck.status, "unknown");
  assert.equal(snapshotCheck.latestFailure.source, "board");
  assert.match(snapshotCheck.detail, /Last good snapshot .* hours ago\)\. Latest read failed/);
});
