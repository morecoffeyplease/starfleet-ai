import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { COMMAND_TABLE, main } from "../bin/ready-room.mjs";
import { createDecisionRequest, readDecisionRequests } from "../lib/decision-requests.mjs";
import { FIXTURES, TEST_ROOT, configFixture, snapshotFixture } from "./helpers.mjs";

const CLI = path.join(TEST_ROOT, "bin/ready-room.mjs");
const quote = (value) => "'" + value.replaceAll("'", "'\\''") + "'";

function treeSnapshot(directory) {
  const result = {};
  if (!fs.existsSync(directory)) return result;
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const file = path.join(directory, entry.name);
    const info = fs.lstatSync(file);
    result[entry.name] = { mode: info.mode, mtime: info.mtimeMs, type: entry.isDirectory() ? "directory" : entry.isSymbolicLink() ? "link" : "file" };
    if (entry.isFile()) result[entry.name].bytes = fs.readFileSync(file);
    if (entry.isDirectory()) result[entry.name].children = treeSnapshot(file);
  }
  return result;
}

function runCli(args, options = {}) {
  return spawnSync(process.execPath, [CLI, ...args], { encoding: "utf8", timeout: 30000, ...options });
}

function shellWords(value) {
  return [...value.matchAll(/"([^\"]*)"|'([^']*)'|(\S+)/g)].map((match) => match[1] ?? match[2] ?? match[3]);
}

function normalizeDynamicDates(value) {
  if (typeof value === "string") return value.replace(/on: \d{4}-\d{2}-\d{2}/g, "on: <date>").replace(/\d+ entries on \d{4}-\d{2}-\d{2}/g, "<count> entries on <date>");
  if (Array.isArray(value)) return value.map(normalizeDynamicDates);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([key, entry]) => [key, normalizeDynamicDates(entry)]));
  return value;
}

const EXAMPLE_THREAD_ID = "a".repeat(32);
const EXAMPLE_MESSAGE_ID = "b".repeat(32);

function seedConversation(directory, state = "sent") {
  const project = path.join(directory, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(project, "threads.json"), JSON.stringify({
    revision: 0,
    threads: [{
      id: EXAMPLE_THREAD_ID,
      anchor: { kind: "blocker", issue: 18, entry: 2, label: "Map blocker" },
      messages: [{
        id: EXAMPLE_MESSAGE_ID,
        author: "operator",
        text: "Please explain the map blocker.",
        createdAt: "2026-12-01T12:00:00.000Z",
      }],
      state,
      createdAt: "2026-12-01T12:00:00.000Z",
      updatedAt: "2026-12-01T12:00:00.000Z",
    }],
  }, null, 2) + "\n");
}

function seedDecisionState(root, action = "defer") {
  const project = path.join(root, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  const request = createDecisionRequest(project, { action, issue: 37, reason: "Needs a clearer scope" }, 0, () => new Date("2026-12-01T12:00:00.000Z")).decision;
  return { project, request };
}

async function invokeMain(args, dependencies = {}) {
  let stdout = "";
  let stderr = "";
  const status = await main(args, {
    writeStdout: (chunk) => { stdout += String(chunk); },
    writeStderr: (chunk) => { stderr += String(chunk); },
    ...dependencies,
  });
  return { status, stdout, stderr };
}

function fakeGhDirectory(directory) {
  fs.mkdirSync(directory, { recursive: true });
  const executable = path.join(directory, "gh");
  const fake = path.join(TEST_ROOT, "tests/fake-gh.mjs");
  fs.writeFileSync(executable, `#!/bin/sh\nexec ${quote(process.execPath)} ${quote(fake)} "$@"\n`, { mode: 0o755 });
  fs.chmodSync(executable, 0o755);
  return directory;
}

test("guide prints unchanged and doctor reads without creating state", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-guide-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const home = path.join(temporary, "nonexistent-home");
  const expected = fs.readFileSync(path.join(TEST_ROOT, "guide.md"), "utf8");
  const environment = { ...process.env, HOME: home, READY_ROOM_HOME: path.join(home, "state"), PATH: path.join(temporary, "empty-path") };
  const guide = runCli(["guide", "--print"], { cwd: temporary, env: environment });
  assert.equal(guide.status, 0, guide.stderr);
  assert.equal(guide.stdout, expected);
  assert.equal(fs.existsSync(home), false);
  const before = treeSnapshot(temporary);
  const report = runCli(["doctor", "--json"], { cwd: temporary, env: environment });
  assert.equal(report.status, 4, report.stderr);
  assert.equal(JSON.parse(report.stdout).status, "unknown");
  assert.deepEqual(treeSnapshot(temporary), before);
});

test("fake GitHub exits like gh when a queried issue does not exist", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-fake-gh-missing-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const fixture = path.join(temporary, "fixture.json");
  fs.writeFileSync(fixture, JSON.stringify({ issues: [], pullRequests: [], lanesByIssue: {} }) + "\n");
  const query = "query ReadyRoomIssue($number: Int!) { repository(owner: \"example-org\", name: \"trailhead\") { issue(number: $number) { number } } }";
  const result = spawnSync(process.execPath, [path.join(TEST_ROOT, "tests/fake-gh.mjs"), "api", "graphql", "-f", `query=${query}`, "-F", "number=99999999"], {
    encoding: "utf8",
    env: { ...process.env, READY_ROOM_FAKE_GH_FIXTURE: fixture },
  });
  assert.equal(result.status, 1);
  assert.equal(result.stderr.trim(), "Could not resolve to an Issue with the number of 99999999.");
});

test("installed guide works from outside its source checkout without creating state", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-install-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const prefix = path.join(temporary, "runtime");
  const bin = path.join(temporary, "bin");
  const install = spawnSync(process.execPath, [path.join(TEST_ROOT, "install.mjs"), "--prefix", prefix, "--bin", bin], { encoding: "utf8", timeout: 30000 });
  assert.equal(install.status, 0, install.stderr);
  assert.equal(fs.existsSync(path.join(prefix, "current/web/index.html")), true);
  assert.equal(fs.existsSync(path.join(prefix, "current/web/app.js")), true);
  const home = path.join(temporary, "no-home");
  const guide = spawnSync(path.join(bin, "ready-room"), ["guide", "--print"], {
    cwd: temporary,
    env: { HOME: home, READY_ROOM_HOME: path.join(home, "state"), PATH: path.dirname(process.execPath) },
    encoding: "utf8",
    timeout: 10000,
  });
  assert.equal(guide.status, 0, guide.stderr);
  assert.equal(guide.stdout, fs.readFileSync(path.join(TEST_ROOT, "guide.md"), "utf8"));
  assert.equal(fs.existsSync(home), false);
});

test("command table stays covered by the agent guide and CLI reference", () => {
  const guide = fs.readFileSync(path.join(TEST_ROOT, "guide.md"), "utf8");
  const reference = fs.readFileSync(path.join(TEST_ROOT, "docs/cli.md"), "utf8");
  for (const { name } of COMMAND_TABLE) {
    assert.match(guide, new RegExp(`ready-room\\s+${name}\\b`), `${name} missing from guide.md`);
    assert.match(reference, new RegExp(`ready-room\\s+${name}\\b`), `${name} missing from docs/cli.md`);
  }
});

test("decisions lists only waiting defer requests oldest first", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-decision-list-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const { project, request } = seedDecisionState(root);
  const current = readDecisionRequests(project);
  const second = createDecisionRequest(project, { action: "defer", issue: 38, reason: "Wait for route research" }, current.revision, () => new Date("2026-12-01T12:00:01.000Z")).decision;
  const third = createDecisionRequest(project, { action: "defer", issue: 39, reason: "Review after the field visit" }, readDecisionRequests(project).revision, () => new Date("2026-12-01T12:00:02.000Z")).decision;
  const store = readDecisionRequests(project);
  store.decisions[2].state = "done";
  store.decisions[2].result = "Completed all GitHub changes.";
  store.decisions[2].resolvedAt = "2026-12-01T12:01:00.000Z";
  fs.writeFileSync(path.join(project, "decisions.json"), JSON.stringify(store, null, 2) + "\n");
  const result = await invokeMain(["decisions", "--project", "trailhead", "--state", root, "--json"]);
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), {
    decisions: [
      { id: request.id, action: "defer", issue: 37, title: "Prepare the Trailhead map", chosen: "Needs a clearer scope" },
      { id: second.id, action: "defer", issue: 38, title: "Complete the sample checklist", chosen: "Wait for route research" },
    ],
  });
});

test("decide dry-run prints its exact calls and leaves the request unchanged", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-decision-dry-run-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const { project, request } = seedDecisionState(root);
  const before = fs.readFileSync(path.join(project, "decisions.json"));
  let runCount = 0;
  const result = await invokeMain(["decide", request.id, "--project", "trailhead", "--state", root, "--dry-run", "--json"], {
    run: async () => { runCount += 1; throw new Error("Dry-run attempted a call."); },
  });
  assert.equal(result.status, 0, result.stderr);
  const output = JSON.parse(result.stdout);
  assert.equal(output.dryRun, true);
  assert.deepEqual(output.calls, [
    { method: "DELETE", path: "/repos/example-org/trailhead/issues/37/labels/ready-room%3Aapproved" },
    { method: "POST", path: "/repos/example-org/trailhead/labels", body: { name: "ready-room:proposed", color: "ededed" } },
    { method: "POST", path: "/repos/example-org/trailhead/issues/37/labels", body: { labels: ["ready-room:proposed"] } },
    { method: "POST", path: "/repos/example-org/trailhead/issues/37/comments", body: { body: "ready-room: deferred\nby: Roadmap operator\nreason: Needs a clearer scope" } },
  ]);
  assert.equal(runCount, 0);
  assert.deepEqual(fs.readFileSync(path.join(project, "decisions.json")), before);
  assert.equal(readDecisionRequests(project).decisions[0].state, "requested");
});

test("decide marks full success done and partial success failed with completed and unattempted counts", async (t) => {
  const successRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-decision-success-"));
  const partialRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-decision-partial-"));
  t.after(() => fs.rmSync(successRoot, { recursive: true, force: true }));
  t.after(() => fs.rmSync(partialRoot, { recursive: true, force: true }));
  const success = seedDecisionState(successRoot);
  let successCalls = 0;
  const completed = await invokeMain(["decide", success.request.id, "--project", "trailhead", "--state", successRoot, "--json"], {
    run: async () => { successCalls += 1; return { status: 0, stdout: "ok" }; },
  });
  assert.equal(completed.status, 0, completed.stderr);
  assert.equal(successCalls, 4);
  assert.equal(readDecisionRequests(success.project).decisions[0].state, "done");

  const partial = seedDecisionState(partialRoot);
  let partialCalls = 0;
  const failed = await invokeMain(["decide", partial.request.id, "--project", "trailhead", "--state", partialRoot, "--json"], {
    run: async () => {
      partialCalls += 1;
      return partialCalls === 1 ? { status: 0, stdout: "ok" } : { status: 1, stderr: "private command detail" };
    },
  });
  assert.equal(failed.status, 1);
  const stored = readDecisionRequests(partial.project).decisions[0];
  assert.equal(stored.state, "failed");
  assert.match(stored.result, /Completed 1 of 4 GitHub calls/);
  assert.match(stored.result, /2 later calls were not attempted/);
  assert.doesNotMatch(stored.result, /private command detail/);
  assert.equal(JSON.parse(failed.stderr).completed, 1);
});

test("decide --fail makes no GitHub calls, and unknown or resolved ids are refused", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-decision-fail-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const { project, request } = seedDecisionState(root);
  let calls = 0;
  const refused = await invokeMain(["decide", "c".repeat(32), "--project", "trailhead", "--state", root], { run: async () => { calls += 1; } });
  assert.equal(refused.status, 1);
  assert.match(refused.stderr, /not found/);
  const declined = await invokeMain(["decide", request.id, "--project", "trailhead", "--state", root, "--fail", "Needs a clearer milestone"], {
    run: async () => { calls += 1; },
  });
  assert.equal(declined.status, 0, declined.stderr);
  assert.equal(readDecisionRequests(project).decisions[0].state, "failed");
  assert.equal(readDecisionRequests(project).decisions[0].result, "Needs a clearer milestone");
  const repeated = await invokeMain(["decide", request.id, "--project", "trailhead", "--state", root, "--dry-run"]);
  assert.equal(repeated.status, 1);
  assert.match(repeated.stderr, /already resolved/);
  assert.equal(calls, 0);
});

test("maintainer outcome commands dry-run exact calls, save success, and report partial failure", async (t) => {
  const commands = [
    {
      name: "approve",
      options: ["--milestone", "1"],
      action: "approve",
      calls: [
        { method: "POST", path: "/repos/example-org/trailhead/labels", body: { name: "ready-room:approved", color: "ededed" } },
        { method: "POST", path: "/repos/example-org/trailhead/issues/37/labels", body: { labels: ["ready-room:approved"] } },
        { method: "DELETE", path: "/repos/example-org/trailhead/issues/37/labels/ready-room%3Aproposed" },
        { method: "GET", path: "/repos/example-org/trailhead/issues/37" },
        { method: "POST", path: "/repos/example-org/trailhead/issues/1/sub_issues", body: { sub_issue_id: { issueNumber: 37 }, replace_parent: false } },
        { method: "POST", path: "/repos/example-org/trailhead/issues/37/comments", body: { body: "ready-room: approved\nby: Roadmap operator\non: 2026-12-01\nscope: fix\nref: Ready Room" } },
      ],
    },
    {
      name: "park",
      options: ["--until", "2"],
      action: "park",
      until: 2,
      calls: [
        { method: "POST", path: "/repos/example-org/trailhead/labels", body: { name: "ready-room:parked", color: "ededed" } },
        { method: "POST", path: "/repos/example-org/trailhead/issues/37/labels", body: { labels: ["ready-room:parked"] } },
        { method: "DELETE", path: "/repos/example-org/trailhead/issues/37/labels/ready-room%3Aproposed" },
        { method: "POST", path: "/repos/example-org/trailhead/issues/37/comments", body: { body: "ready-room: parked until milestone #2" } },
      ],
    },
    {
      name: "decline",
      options: [],
      action: "decline",
      calls: [
        { method: "POST", path: "/repos/example-org/trailhead/labels", body: { name: "ready-room:declined", color: "ededed" } },
        { method: "POST", path: "/repos/example-org/trailhead/issues/37/labels", body: { labels: ["ready-room:declined"] } },
        { method: "DELETE", path: "/repos/example-org/trailhead/issues/37/labels/ready-room%3Aproposed" },
        { method: "DELETE", path: "/repos/example-org/trailhead/issues/37/labels/ready-room%3Aparked" },
      ],
    },
    {
      name: "bring-back",
      options: [],
      action: "bring_back",
      calls: [
        { method: "DELETE", path: "/repos/example-org/trailhead/issues/37/labels/ready-room%3Aparked" },
        { method: "POST", path: "/repos/example-org/trailhead/labels", body: { name: "ready-room:proposed", color: "ededed" } },
        { method: "POST", path: "/repos/example-org/trailhead/issues/37/labels", body: { labels: ["ready-room:proposed"] } },
      ],
    },
  ];
  const now = () => new Date("2026-12-01T12:00:00.000Z");
  const createProject = (root) => {
    const project = path.join(root, "trailhead");
    fs.mkdirSync(project, { recursive: true });
    fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
    fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
    return project;
  };

  for (const command of commands) {
    await t.test(command.name, async (subtest) => {
      const dryRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-outcome-dry-"));
      const successRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-outcome-success-"));
      const partialRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-outcome-partial-"));
      subtest.after(() => fs.rmSync(dryRoot, { recursive: true, force: true }));
      subtest.after(() => fs.rmSync(successRoot, { recursive: true, force: true }));
      subtest.after(() => fs.rmSync(partialRoot, { recursive: true, force: true }));
      const dryProject = createProject(dryRoot);
      const before = treeSnapshot(dryRoot);
      let dryCalls = 0;
      const dry = await invokeMain([command.name, "37", ...command.options, "--project", "trailhead", "--state", dryRoot, "--dry-run", "--json"], {
        now,
        run: async () => { dryCalls += 1; throw new Error("A dry run made a GitHub call."); },
      });
      assert.equal(dry.status, 0, dry.stderr);
      assert.deepEqual(JSON.parse(dry.stdout), { action: command.name, issue: 37, dryRun: true, calls: command.calls });
      assert.equal(dryCalls, 0);
      assert.deepEqual(treeSnapshot(dryRoot), before);
      assert.equal(fs.existsSync(path.join(dryProject, "decisions.json")), false);

      const successProject = createProject(successRoot);
      let successfulCalls = 0;
      const success = await invokeMain([command.name, "37", ...command.options, "--project", "trailhead", "--state", successRoot, "--json"], {
        now,
        run: async (_executable, args) => {
          successfulCalls += 1;
          return args[3] === "GET" ? { status: 0, stdout: JSON.stringify({ id: 3700, number: 37 }) } : { status: 0, stdout: "ok" };
        },
      });
      assert.equal(success.status, 0, success.stderr);
      assert.equal(successfulCalls, command.calls.length);
      const successOutput = JSON.parse(success.stdout);
      assert.equal(successOutput.state, "resolved");
      assert.equal(successOutput.outcomeStatus, "completed");
      const savedSuccess = readDecisionRequests(successProject).decisions[0];
      assert.equal(savedSuccess.action, command.action);
      assert.equal(savedSuccess.state, "resolved");
      assert.equal(savedSuccess.outcomeStatus, "completed");
      assert.equal(savedSuccess.milestone, command.name === "approve" ? 1 : null);
      assert.equal(savedSuccess.until, command.until ?? null);

      const partialProject = createProject(partialRoot);
      let attempted = 0;
      const partial = await invokeMain([command.name, "37", ...command.options, "--project", "trailhead", "--state", partialRoot], {
        now,
        run: async () => {
          attempted += 1;
          return attempted === 2 ? { status: 1, stderr: "private credential detail" } : { status: 0, stdout: "ok" };
        },
      });
      assert.equal(partial.status, 1);
      const failedPath = command.calls[1].path;
      const notAttempted = command.calls.length - 2;
      assert.match(partial.stderr, new RegExp(`Completed ${command.calls[0].method} ${command.calls[0].path}`));
      assert.match(partial.stderr, new RegExp(`${command.calls[1].method} ${failedPath} failed`));
      assert.match(partial.stderr, new RegExp(`${notAttempted} later calls were not attempted`));
      assert.doesNotMatch(partial.stderr, /private credential detail/);
      const savedPartial = readDecisionRequests(partialProject).decisions[0];
      assert.equal(savedPartial.action, command.action);
      assert.equal(savedPartial.state, "resolved");
      assert.equal(savedPartial.outcomeStatus, "partial");
      assert.equal(savedPartial.completedCalls, 1);
      assert.equal(savedPartial.totalCalls, command.calls.length);
      assert.match(savedPartial.result, new RegExp(`${command.calls[1].method} ${failedPath} failed`));
      assert.match(savedPartial.result, new RegExp(`${notAttempted} later calls were not attempted`));
    });
  }
});

test("park accepts the next planning as its waiting point", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-park-planning-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const project = path.join(root, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  const result = await invokeMain(["park", "37", "--until", "planning", "--project", "trailhead", "--state", root, "--dry-run", "--json"]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(JSON.parse(result.stdout).calls.at(-1).body.body, "ready-room: parked until planning");
});

test("every documented JSON example is produced by its command with a pinned clock", async (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-example-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const directory = path.join(temporary, "trailhead");
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  const markdown = fs.readFileSync(path.join(TEST_ROOT, "docs/cli.md"), "utf8");
  const examples = [...markdown.matchAll(/<!-- example: (ready-room [^\n]+) -->\n```json\n([\s\S]*?)\n```/g)];
  assert.equal(examples.length, 12, "Expected the snapshot, conversation, membership, plan, write command, and PDF JSON examples.");
  const now = () => new Date("2026-12-01T12:00:00.000Z");
  for (const [, commandLine, expectedText] of examples) {
    const args = shellWords(commandLine.trim()).slice(1);
    let input;
    if (/\b(inbox|threads|reply)\b/.test(commandLine)) {
      seedConversation(temporary, commandLine.includes("threads") ? "seen" : "sent");
      if (commandLine.includes("reply")) input = "The map follows the marked river route.\n";
    }
    const dependencies = {
      now,
      ...(input === undefined ? {} : { readStdin: () => input }),
    };
    if (args[0] === "show" && args.includes("unplaced")) {
      const snapshot = snapshotFixture();
      snapshot.unplaced = [{
        number: 41, title: "Review the sample route", url: "https://github.com/example-org/trailhead/issues/41",
        approval: "approved", labels: ["ready-room:approved"], parent: null, milestone: null,
        lane: "Release path", dispatch: null, waitingOn: "", priority: null, boardFields: [],
        state: "OPEN", pill: "Unplaced", unplaced: true,
      }];
      fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshot, null, 2) + "\n");
    }
    if (args[0] === "add") {
      const records = new Map([
        [1, { number: 1, title: "Trailhead milestone", state: "OPEN", labels: ["ready-room:milestone"], parent: null, comments: [], subIssues: [] }],
        ...[999, 1000].map((number) => [number, { number, title: `Trailhead issue ${number}`, state: "OPEN", labels: [], parent: null, comments: [], subIssues: [] }]),
      ]);
      dependencies.readIssue = async (_run, number) => structuredClone(records.get(Number(number)));
      dependencies.run = async () => { throw new Error("A dry-run example attempted a GitHub request."); };
    }
    if (args[0] === "plan" && args[1] === "preview") {
      const planPath = path.join(temporary, "trailhead-plan.json");
      fs.writeFileSync(planPath, JSON.stringify({
        version: 1, project: "Trailhead", repo: "example-org/trailhead",
        issues: [{ number: 41, decision: { kind: "approved", milestone: 7, scope: "fix", ref: "Roadmap intake" } }],
        omitted: [],
      }, null, 2) + "\n");
      args[args.indexOf("--file") + 1] = planPath;
      dependencies.readProject = async () => ({
        issues: [
          { number: 7, title: "Trailhead milestone", url: "https://github.com/example-org/trailhead/issues/7", state: "OPEN", labels: ["ready-room:milestone"], parent: null, subIssues: [], comments: [] },
          { number: 41, title: "Review the sample route", url: "https://github.com/example-org/trailhead/issues/41", state: "OPEN", labels: [], parent: null, subIssues: [], comments: [] },
        ],
        pullRequests: [], boardByIssue: {}, lanesByIssue: {}, asks: [],
      });
    }
    if (args[0] === "pdf") {
      dependencies.pdf = {
          browserExists: () => true,
          now,
          run: async (_browser, browserArgs) => {
            const target = browserArgs.find((argument) => argument.startsWith("--print-to-pdf=")).slice("--print-to-pdf=".length);
            const pdf = Buffer.alloc(1200, 0x20);
            pdf.write("%PDF-1.7", 0, "ascii");
            pdf.write("/Title (Ready Room roadmap)", 32, "latin1");
            fs.writeFileSync(target, pdf);
            return { stdout: "", stderr: "" };
          },
      };
    }
    const result = await invokeMain([...args, "--state", temporary], dependencies);
    assert.equal(result.status, 0, result.stderr);
    const actual = JSON.parse(result.stdout);
    if (args[0] === "pdf") actual.path = "<absolute path to PDF>";
    assert.deepEqual(actual, JSON.parse(expectedText));
  }
});

test("every documented JSON example runs just before and after UTC midnight", async (t) => {
  const markdown = fs.readFileSync(path.join(TEST_ROOT, "docs/cli.md"), "utf8");
  const examples = [...markdown.matchAll(/<!-- example: (ready-room [^\n]+) -->\n```json\n([\s\S]*?)\n```/g)];
  assert.equal(examples.length, 12, "Expected every documented JSON example.");
  const seenDateCommands = new Set();
  for (const instant of ["2026-12-01T23:59:59.000Z", "2026-12-02T00:00:01.000Z"]) {
    const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-example-midnight-"));
    t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
    const directory = path.join(temporary, "trailhead");
    fs.mkdirSync(directory, { recursive: true });
    const config = configFixture();
    config.timeZone = "UTC";
    fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(config, null, 2) + "\n");
    fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
    const now = () => new Date(instant);
    for (const [, commandLine, expectedText] of examples) {
      const args = shellWords(commandLine.trim()).slice(1);
      let input;
      if (/\b(inbox|threads|reply)\b/.test(commandLine)) {
        seedConversation(temporary, commandLine.includes("threads") ? "seen" : "sent");
        if (commandLine.includes("reply")) input = "The map follows the marked river route.\n";
      }
      const dependencies = { now, ...(input === undefined ? {} : { readStdin: () => input }) };
      if (args[0] === "show" && args.includes("unplaced")) {
        const snapshot = snapshotFixture();
        snapshot.unplaced = [{
          number: 41, title: "Review the sample route", url: "https://github.com/example-org/trailhead/issues/41",
          approval: "approved", labels: ["ready-room:approved"], parent: null, milestone: null,
          lane: "Release path", dispatch: null, waitingOn: "", priority: null, boardFields: [],
          state: "OPEN", pill: "Unplaced", unplaced: true,
        }];
        fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshot, null, 2) + "\n");
      }
      if (args[0] === "add") {
        const records = new Map([
          [1, { number: 1, title: "Trailhead milestone", state: "OPEN", labels: ["ready-room:milestone"], parent: null, comments: [], subIssues: [] }],
          ...[999, 1000].map((number) => [number, { number, title: `Trailhead issue ${number}`, state: "OPEN", labels: [], parent: null, comments: [], subIssues: [] }]),
        ]);
        dependencies.readIssue = async (_run, number) => structuredClone(records.get(Number(number)));
        dependencies.run = async () => { throw new Error("A dry-run example attempted a GitHub request."); };
      }
      if (args[0] === "plan" && args[1] === "preview") {
        const planPath = path.join(temporary, "trailhead-plan.json");
        fs.writeFileSync(planPath, JSON.stringify({
          version: 1, project: "Trailhead", repo: "example-org/trailhead",
          issues: [{ number: 41, decision: { kind: "approved", milestone: 7, scope: "fix", ref: "Roadmap intake" } }],
          omitted: [],
        }, null, 2) + "\n");
        args[args.indexOf("--file") + 1] = planPath;
        dependencies.readProject = async () => ({
          issues: [
            { number: 7, title: "Trailhead milestone", url: "https://github.com/example-org/trailhead/issues/7", state: "OPEN", labels: ["ready-room:milestone"], parent: null, subIssues: [], comments: [] },
            { number: 41, title: "Review the sample route", url: "https://github.com/example-org/trailhead/issues/41", state: "OPEN", labels: [], parent: null, subIssues: [], comments: [] },
          ],
          pullRequests: [], boardByIssue: {}, lanesByIssue: {}, asks: [],
        });
      }
      if (args[0] === "pdf") {
        dependencies.pdf = {
          browserExists: () => true,
          now,
          run: async (_browser, browserArgs) => {
            const target = browserArgs.find((argument) => argument.startsWith("--print-to-pdf=")).slice("--print-to-pdf=".length);
            const pdf = Buffer.alloc(1200, 0x20);
            pdf.write("%PDF-1.7", 0, "ascii");
            pdf.write("/Title (Ready Room roadmap)", 32, "latin1");
            fs.writeFileSync(target, pdf);
            return { stdout: "", stderr: "" };
          },
        };
      }
      const result = await invokeMain([...args, "--state", temporary], dependencies);
      assert.equal(result.status, 0, `${commandLine}: ${result.stderr}`);
      const actual = JSON.parse(result.stdout);
      if (args[0] === "pdf") actual.path = "<absolute path to PDF>";
      const expectedDate = instant.slice(0, 10);
      const serialized = JSON.stringify(actual);
      const expected = JSON.parse(expectedText);
      if (expected.snapshotRead) {
        const takenAt = Date.parse(snapshotFixture().takenAt);
        expected.snapshotRead.ageHours = Math.max(0, Math.round((Date.parse(instant) - takenAt) / 3600000 * 10) / 10);
      }
      if (args[0] === "add") {
        assert.match(serialized, new RegExp(`on: ${expectedDate}`));
        seenDateCommands.add("add");
      }
      if (args[0] === "baseline") {
        assert.match(serialized, new RegExp(`\\d+ entries on ${expectedDate}`));
        seenDateCommands.add("baseline");
      }
      assert.deepEqual(normalizeDynamicDates(actual), normalizeDynamicDates(expected), commandLine);
    }
  }
  assert.deepEqual([...seenDateCommands].sort(), ["add", "baseline"]);
});

test("threads uses --status for filtering while --state selects the state directory", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-thread-status-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  seedConversation(temporary, "sent");
  const result = runCli(["threads", "--project", "trailhead", "--state", temporary, "--status", "sent", "--json"], { cwd: temporary });
  assert.equal(result.status, 0, result.stderr);
  assert.equal(JSON.parse(result.stdout).threads.length, 1);
  assert.equal(JSON.parse(result.stdout).threads[0].state, "sent");
});

test("human item output strips terminal control characters while JSON preserves source text", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-terminal-output-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const directory = path.join(temporary, "trailhead");
  fs.mkdirSync(directory, { recursive: true });
  const snapshot = snapshotFixture();
  snapshot.items[0].title = "Trailhead \u001b[31mroute\u001b[0m";
  fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshot, null, 2) + "\n");
  const human = runCli(["show", "--project", "trailhead", "item", String(snapshot.items[0].number), "--state", temporary]);
  assert.equal(human.status, 0, human.stderr);
  assert.equal(human.stdout.includes("\u001b"), false);
  assert.match(human.stdout, /Trailhead \[31mroute\[0m/);
  const json = runCli(["show", "--project", "trailhead", "item", String(snapshot.items[0].number), "--state", temporary, "--json"]);
  assert.equal(json.status, 0, json.stderr);
  assert.equal(JSON.parse(json.stdout).title, "Trailhead \u001b[31mroute\u001b[0m");
});

test("write commands dry-run from fixture state and enforce configured repository and readOnly guards", async (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-write-cli-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const directory = path.join(temporary, "trailhead");
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  const env = { ...process.env, PATH: path.join(temporary, "empty-path") };
  const dryRun = runCli(["propose", "998", "--suggest", "1", "--message", "Review Trailhead", "--project", "trailhead", "--dry-run", "--json", "--state", temporary], { cwd: temporary, env });
  assert.equal(dryRun.status, 0, dryRun.stderr);
  assert.equal(JSON.parse(dryRun.stdout).dryRun, true);
  assert.equal(JSON.parse(dryRun.stdout).calls.length, 2);
  assert.match(runCli(["add", "elsewhere/project#998", "--milestone", "1", "--scope", "fix", "--ref", "Ready Room", "--project", "trailhead", "--dry-run", "--state", temporary], { cwd: temporary, env }).stderr, /not the configured repository/);
  const alreadyApproved = await invokeMain(["add", "18", "--milestone", "1", "--scope", "fix", "--ref", "Ready Room", "--project", "trailhead", "--dry-run", "--json", "--state", temporary], {
    readIssue: async (_run, number) => Number(number) === 1
      ? { number: 1, state: "OPEN", labels: ["ready-room:milestone"], parent: null, comments: [], subIssues: [] }
      : { number: 18, state: "OPEN", labels: ["ready-room:approved"], parent: { number: 1 }, comments: [{ authorAssociation: "OWNER", body: "ready-room: approved\nby: Roadmap operator\non: 2026-12-01\nscope: fix\nref: Ready Room" }], subIssues: [] },
  });
  assert.equal(alreadyApproved.status, 0, alreadyApproved.stderr);
  assert.equal(JSON.parse(alreadyApproved.stdout).issues[0].status, "already done");
  assert.deepEqual(JSON.parse(alreadyApproved.stdout).issues[0].calls, []);
  assert.match(runCli(["split", "18", "--into", "998", "--entries", "999", "--project", "trailhead", "--dry-run", "--state", temporary], { cwd: temporary, env }).stderr, /missing from parent #18: 999/);
  const readonlyConfig = configFixture();
  readonlyConfig.readOnly = true;
  fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(readonlyConfig, null, 2) + "\n");
  assert.match(runCli(["propose", "998", "--suggest", "1", "--message", "Review Trailhead", "--project", "trailhead", "--dry-run", "--state", temporary], { cwd: temporary, env }).stderr, /read-only/);
});

test("inbox JSON marks threads seen and reply reads its message from stdin", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-inbox-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  seedConversation(temporary);
  const inboxResult = runCli(["inbox", "--project", "trailhead", "--json", "--state", temporary], { cwd: temporary });
  assert.equal(inboxResult.status, 0, inboxResult.stderr);
  assert.equal(JSON.parse(inboxResult.stdout).messages[0].text, "Please explain the map blocker.");
  const project = path.join(temporary, "trailhead");
  assert.equal(JSON.parse(fs.readFileSync(path.join(project, "threads.json"), "utf8")).threads[0].state, "seen");
  const replyResult = runCli(["reply", EXAMPLE_THREAD_ID, "-", "--json", "--state", temporary], {
    cwd: temporary,
    input: "The map follows the marked river route.\n",
  });
  assert.equal(replyResult.status, 0, replyResult.stderr);
  assert.deepEqual(JSON.parse(replyResult.stdout), { threadId: EXAMPLE_THREAD_ID, state: "answered", revision: 2 });
  const saved = JSON.parse(fs.readFileSync(path.join(project, "threads.json"), "utf8"));
  assert.equal(saved.threads[0].messages.at(-1).text, "The map follows the marked river route.\n");
});

test("check prints the fixture gap codes, exits 3, and writes no state", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-check-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  const bin = fakeGhDirectory(path.join(temporary, "fake-bin"));
  fs.mkdirSync(project, { recursive: true });
  const config = configFixture();
  config.asks.command = [process.execPath, path.join(TEST_ROOT, "tests/fake-asks.mjs")];
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(config, null, 2) + "\n");
  const env = { ...process.env, READY_ROOM_FAKE_GH_FIXTURE: path.join(FIXTURES, "trailhead.raw.json"), PATH: bin };
  const before = treeSnapshot(state);
  const result = runCli(["check", "--project", "trailhead", "--state", state], { cwd: temporary, env });
  assert.equal(result.status, 3, result.stderr);
  const codes = result.stdout.split(/\r?\n/).filter((line) => /^[A-Z_]+ - /.test(line)).map((line) => line.split(" - ")[0]);
  assert.deepEqual(codes, snapshotFixture().gaps.map((gap) => gap.code));
  assert.doesNotMatch(result.stdout, /Verify the sample route/);
  assert.match(result.stdout, /Queue proposals:\n#37 - New, not yet placed/);
  const json = runCli(["check", "--project", "trailhead", "--json", "--state", state], { cwd: temporary, env });
  assert.equal(json.status, 3, json.stderr);
  assert.deepEqual(JSON.parse(json.stdout).queueProposals, [{ number: 37, reason: "New, not yet placed" }]);
  assert.deepEqual(treeSnapshot(state), before);
  assert.equal(fs.existsSync(path.join(project, "snapshot.json")), false);
});

test("snapshot saves the prioritization strategy and reconciled Queue order", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-snapshot-queue-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const config = configFixture();
  config.asks.command = [process.execPath, path.join(TEST_ROOT, "tests/fake-asks.mjs")];
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(config, null, 2) + "\n");
  const source = path.join(temporary, "strategy.md");
  fs.writeFileSync(source, "## Goals in priority order\n1. Release path\n2. Core\n3. Quiet lane\n4. Stretch\n\n## Direction\nKeep the Trailhead map ready.\n");
  const fakeBin = fakeGhDirectory(path.join(temporary, "fake-bin"));
  const env = {
    ...process.env,
    READY_ROOM_FAKE_GH_FIXTURE: path.join(FIXTURES, "trailhead.raw.json"),
    PATH: `${fakeBin}${path.delimiter}${process.env.PATH || ""}`,
  };
  const set = runCli(["strategy", "set", "--project", "trailhead", "--file", source, "--approved-by", "Trailhead operator", "--state", state], { cwd: temporary, env });
  assert.equal(set.status, 0, set.stderr);
  const first = runCli(["snapshot", "--project", "trailhead", "--state", state, "--json"], { cwd: temporary, env });
  assert.equal(first.status, 0, first.stderr);
  const snapshot = JSON.parse(first.stdout);
  assert.deepEqual(snapshot.strategy.ranking, ["Release path", "Core", "Quiet lane", "Stretch"]);
  assert.equal(snapshot.strategy.approvedBy, "Trailhead operator");
  assert.deepEqual(snapshot.queue.todo, [{ number: 37, reason: "By goal priority: Quiet lane is ranked 3", proposed: true, moved: false }]);
  const queue = JSON.parse(fs.readFileSync(path.join(project, "queue.json"), "utf8"));
  assert.deepEqual(queue.order, [37]);
  assert.equal(queue.placements[37].proposed, true);
  const confirm = runCli(["queue", "confirm", "37", "--project", "trailhead", "--state", state]);
  assert.equal(confirm.status, 0, confirm.stderr);
  const second = runCli(["snapshot", "--project", "trailhead", "--state", state, "--json"], { cwd: temporary, env });
  assert.equal(second.status, 0, second.stderr);
  assert.equal(JSON.parse(second.stdout).queue.todo[0].proposed, false);
  assert.deepEqual(JSON.parse(second.stdout).queue.todo.map((item) => item.number), [37]);
});

test("check reports an empty roadmap with one sentence naming the milestone label", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-no-milestones-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  const empty = path.join(temporary, "empty.json");
  fs.writeFileSync(empty, JSON.stringify({ issues: [], pullRequests: [], lanesByIssue: {}, asks: [] }) + "\n");
  const env = { ...process.env, READY_ROOM_FAKE_GH_FIXTURE: empty, PATH: fakeGhDirectory(path.join(temporary, "fake-bin")) };
  const result = runCli(["check", "--project", "trailhead", "--state", state], { cwd: temporary, env });
  assert.equal(result.status, 3, result.stderr);
  assert.equal(result.stdout, "The roadmap is empty; add an issue with the ready-room:milestone label.\n");
});

test("note saves the next step and optional blocker wording", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-note-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const result = runCli(["note", "37", "--project", "trailhead", "--next", "Review the route map", "--blocked", "Waiting for the sample route", "--state", state, "--json"]);
  assert.equal(result.status, 0, result.stderr);
  const note = JSON.parse(result.stdout);
  assert.equal(note.number, 37);
  assert.equal(note.next, "Review the route map");
  assert.equal(note.blocked, "Waiting for the sample route");
  assert.equal(JSON.parse(fs.readFileSync(path.join(project, "notes.json"), "utf8"))[37].next, "Review the route map");
});

test("show queue prints milestone names beside each issue", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-show-queue-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  const result = runCli(["show", "--project", "trailhead", "queue", "--state", state]);
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /#37 Prepare the Trailhead map \(Trailhead quiet workstream\)/);
  assert.match(result.stdout, /#18 Verify the sample route \(Trailhead entry gate\)/);
  assert.match(result.stdout, /#38 Complete the sample checklist \(Trailhead quiet workstream\)/);
});

test("queue move requires a reason and stores a moved placement", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-queue-move-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const queue = { order: [37, 32], placements: {
    37: { reason: "New, not yet placed", proposed: true, moved: false },
    32: { reason: "With the rest of Trailhead finish gate", proposed: false, moved: false },
  } };
  fs.writeFileSync(path.join(project, "queue.json"), JSON.stringify(queue, null, 2) + "\n");
  const missing = runCli(["queue", "move", "37", "--project", "trailhead", "--last", "--state", state]);
  assert.notEqual(missing.status, 0);
  assert.match(missing.stderr, /--reason TEXT/);
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(project, "queue.json"), "utf8")), queue);
  const moved = runCli(["queue", "move", "37", "--project", "trailhead", "--last", "--reason", "Put this after the finish gate", "--state", state, "--json"]);
  assert.equal(moved.status, 0, moved.stderr);
  assert.deepEqual(JSON.parse(moved.stdout), {
    number: 37,
    order: [32, 37],
    placement: { reason: "Put this after the finish gate", proposed: false, moved: true },
  });
});

test("queue confirm accepts proposed item places", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-queue-confirm-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "queue.json"), JSON.stringify({
    order: [37], placements: { 37: { reason: "New, not yet placed", proposed: true, moved: false } },
  }, null, 2) + "\n");
  const result = runCli(["queue", "confirm", "37", "--project", "trailhead", "--state", state, "--json"]);
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), { confirmed: [37], order: [37] });
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(project, "queue.json"), "utf8")).placements[37], {
    reason: "New, not yet placed", proposed: false, moved: false,
  });
});

test("next with and without --lane skips blockers and approval proposals", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-next-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const snapshot = snapshotFixture();
  const sample = (number, lane, approval = "approved", blockers = []) => ({
    number, title: `Trailhead sample ${number}`, milestone: 7, assigned: true, lane, approval, blockers,
  });
  snapshot.items = snapshot.items.filter((item) => ![25, 26, 37, 18].includes(item.number));
  snapshot.items.push(
    sample(37, "Quiet lane"),
    sample(25, "Core", "proposed"),
    sample(26, "Core", "parked"),
    sample(18, "Core", "approved", [{ kind: "issue", number: 901, satisfied: false }]),
    sample(50, "Core"),
  );
  snapshot.queue.todo = [25, 26, 18, 37, 50].map((number) => ({ number, reason: "Confirmed", proposed: false, moved: false }));
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshot, null, 2) + "\n");
  const anyLane = runCli(["next", "--state", state, "--json"]);
  assert.equal(anyLane.status, 0, anyLane.stderr);
  assert.equal(JSON.parse(anyLane.stdout).item.number, 37);
  const coreLane = runCli(["next", "--project", "trailhead", "--lane", "Core", "--state", state, "--json"]);
  assert.equal(coreLane.status, 0, coreLane.stderr);
  assert.equal(JSON.parse(coreLane.stdout).item.number, 50);
});

test("strategy set keeps exactly one previous version and show prints its content", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-strategy-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const source = path.join(temporary, "strategy.md");
  const contents = (direction) => `## Goals in priority order\n1. Release path\n2. Core\n\n## Direction\n${direction}\n`;
  fs.writeFileSync(source, contents("Ship the route safely."));
  const first = runCli(["strategy", "set", "--project", "trailhead", "--file", source, "--approved-by", "Trailhead operator", "--state", state]);
  assert.equal(first.status, 0, first.stderr);
  assert.equal(fs.existsSync(path.join(project, "prioritization-strategy.prev.md")), false);
  const firstSaved = fs.readFileSync(path.join(project, "prioritization-strategy.md"), "utf8");
  fs.writeFileSync(source, contents("Keep the route easy to review."));
  const second = runCli(["strategy", "set", "--project", "trailhead", "--file", source, "--approved-by", "Trailhead operator", "--state", state]);
  assert.equal(second.status, 0, second.stderr);
  const secondSaved = fs.readFileSync(path.join(project, "prioritization-strategy.md"), "utf8");
  fs.writeFileSync(source, contents("Keep the route ready for launch."));
  const third = runCli(["strategy", "set", "--project", "trailhead", "--file", source, "--approved-by", "Trailhead operator", "--state", state]);
  assert.equal(third.status, 0, third.stderr);
  assert.equal(fs.readFileSync(path.join(project, "prioritization-strategy.prev.md"), "utf8"), secondSaved);
  assert.notEqual(secondSaved, firstSaved);
  assert.equal(fs.readdirSync(project).filter((name) => /^prioritization-strategy(?:\.prev)?\.md$/.test(name)).length, 2);
  const shown = runCli(["strategy", "show", "--project", "trailhead", "--state", state]);
  assert.equal(shown.status, 0, shown.stderr);
  assert.match(shown.stdout, /Prioritization strategy/);
  assert.match(shown.stdout, /1\. Release path\n2\. Core/);
  assert.match(shown.stdout, /Keep the route ready for launch\./);
});

test("briefing set captures the snapshot and render keeps the required section order", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-briefing-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const snapshotText = JSON.stringify(snapshotFixture(), null, 2) + "\n";
  fs.writeFileSync(path.join(project, "snapshot.json"), snapshotText);
  const set = runCli(["briefing", "set", "--project", "trailhead", "--progress", "Completed route checks.", "--focus", "Review the next sample.", "--scope", "No scope changes.", "--state", state, "--json"]);
  assert.equal(set.status, 0, set.stderr);
  assert.equal(fs.readFileSync(path.join(project, "snapshot.briefing.json"), "utf8"), snapshotText);
  const result = runCli(["briefing", "render", "--project", "trailhead", "--state", state]);
  assert.equal(result.status, 0, result.stderr);
  const markdown = result.stdout;
  const headings = ["## Progress", "## Focus", "## Needs your attention", "## Scope changes", "## Lanes"].map((heading) => markdown.indexOf(heading));
  assert(headings.every((index) => index >= 0));
  assert.deepEqual(headings, [...headings].sort((a, b) => a - b));
  assert.match(markdown, /- Release path: Active/);
});

test("doctor handles a malformed config as read-only diagnostic evidence", () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-doctor-"));
  try {
    const state = path.join(temporary, "state");
    const project = path.join(state, "trailhead");
    fs.mkdirSync(project, { recursive: true });
    fs.writeFileSync(path.join(project, "config.json"), "not json\n");
    const before = treeSnapshot(temporary);
    const result = runCli(["doctor", "--project", "trailhead", "--json", "--state", state], {
      cwd: temporary,
      env: { ...process.env, PATH: path.join(temporary, "empty-path") },
    });
    assert.equal(result.status, 4, result.stderr);
    assert.equal(JSON.parse(result.stdout).status, "unknown");
    assert.deepEqual(treeSnapshot(temporary), before);
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
});

test("doctor reports prioritization strategy and snapshot and briefing ages without writing", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-doctor-ages-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify({ takenAt: "2026-12-01T20:00:00.000Z" }) + "\n");
  fs.writeFileSync(path.join(project, "prioritization-strategy.md"), "## Goals in priority order\n1. Release path\n\n## Direction\nKeep the sample route ready.\n");
  createDecisionRequest(project, { action: "defer", issue: 37, reason: "Needs a clearer scope" }, 0);
  fs.writeFileSync(path.join(project, "briefing.json"), JSON.stringify({ updatedAt: "2026-12-01T19:00:00.000Z" }) + "\n");
  const before = treeSnapshot(temporary);
  const result = runCli(["doctor", "--project", "trailhead", "--state", state, "--json"], {
    cwd: temporary,
    env: { ...process.env, PATH: path.join(temporary, "empty-path") },
  });
  assert.equal(result.status, 4);
  const checks = new Map(JSON.parse(result.stdout).checks.map((check) => [check.name, check]));
  assert.equal(checks.get("prioritization_strategy").status, "ready");
  assert.equal(typeof checks.get("snapshot").ageHours, "number");
  assert.equal(typeof checks.get("briefing").ageHours, "number");
  assert.equal(checks.get("decision_requests").waiting, 1);
  assert.equal(typeof checks.get("decision_requests").oldestAgeHours, "number");
  assert.deepEqual(treeSnapshot(temporary), before);
});

test("doctor and show strategy handle a snapshot with no prioritization strategy", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-no-strategy-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const state = path.join(temporary, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  const snapshot = snapshotFixture();
  snapshot.strategy = null;
  fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshot, null, 2) + "\n");
  const doctor = runCli(["doctor", "--project", "trailhead", "--state", state, "--json"], {
    cwd: temporary,
    env: { ...process.env, PATH: path.join(temporary, "empty-path") },
  });
  assert.equal(doctor.status, 4);
  const strategyCheck = JSON.parse(doctor.stdout).checks.find((check) => check.name === "prioritization_strategy");
  assert.equal(strategyCheck.status, "unknown");
  assert.match(strategyCheck.detail, /No prioritization strategy is present/);
  const shown = runCli(["show", "--project", "trailhead", "strategy", "--state", state]);
  assert.notEqual(shown.status, 0);
  assert.match(shown.stderr, /no prioritization strategy/);
});
