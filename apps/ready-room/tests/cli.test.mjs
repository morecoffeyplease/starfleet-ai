import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { COMMAND_TABLE, main } from "../bin/ready-room.mjs";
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
  if (typeof value === "string") return value.replace(/on: \d{4}-\d{2}-\d{2}/g, "on: <date>");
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

test("every documented JSON example is produced by its command against the Trailhead snapshot", async (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-example-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const directory = path.join(temporary, "trailhead");
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(configFixture(), null, 2) + "\n");
  fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  const markdown = fs.readFileSync(path.join(TEST_ROOT, "docs/cli.md"), "utf8");
  const examples = [...markdown.matchAll(/<!-- example: (ready-room [^\n]+) -->\n```json\n([\s\S]*?)\n```/g)];
  assert.equal(examples.length, 9, "Expected the snapshot, conversation, write command, and PDF JSON examples.");
  for (const [, commandLine, expectedText] of examples) {
    const args = shellWords(commandLine.trim()).slice(1);
    if (args[0] === "pdf") {
      let stdout = "";
      const status = await main([...args, "--state", temporary], {
        writeStdout: (chunk) => { stdout += String(chunk); },
        pdf: {
          browserExists: () => true,
          run: async (_browser, browserArgs) => {
            const target = browserArgs.find((argument) => argument.startsWith("--print-to-pdf=")).slice("--print-to-pdf=".length);
            const pdf = Buffer.alloc(1200, 0x20);
            pdf.write("%PDF-1.7", 0, "ascii");
            pdf.write("/Title (Ready Room roadmap)", 32, "latin1");
            fs.writeFileSync(target, pdf);
            return { stdout: "", stderr: "" };
          },
        },
      });
      assert.equal(status, 0);
      const actual = JSON.parse(stdout);
      actual.path = "<absolute path to PDF>";
      assert.deepEqual(actual, JSON.parse(expectedText));
      continue;
    }
    let input;
    if (/\b(inbox|threads|reply)\b/.test(commandLine)) {
      seedConversation(temporary, commandLine.includes("threads") ? "seen" : "sent");
      if (commandLine.includes("reply")) input = "The map follows the marked river route.\n";
    }
    const result = runCli(args, {
      cwd: temporary,
      env: { ...process.env, READY_ROOM_HOME: temporary },
      ...(input === undefined ? {} : { input }),
    });
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(normalizeDynamicDates(JSON.parse(result.stdout)), normalizeDynamicDates(JSON.parse(expectedText)));
  }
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

test("write commands dry-run from fixture state and enforce configured repository and readOnly guards", (t) => {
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
  assert.match(runCli(["add", "18", "--milestone", "1", "--scope", "fix", "--ref", "Ready Room", "--project", "trailhead", "--dry-run", "--state", temporary], { cwd: temporary, env }).stderr, /already approved under milestone #1/);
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
