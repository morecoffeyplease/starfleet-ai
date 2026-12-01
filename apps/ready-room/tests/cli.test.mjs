import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { COMMAND_TABLE } from "../bin/ready-room.mjs";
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

test("every documented JSON example is produced by its command against the Trailhead snapshot", (t) => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-example-"));
  t.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
  const directory = path.join(temporary, "trailhead");
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(path.join(directory, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  const markdown = fs.readFileSync(path.join(TEST_ROOT, "docs/cli.md"), "utf8");
  const examples = [...markdown.matchAll(/<!-- example: (ready-room [^\n]+) -->\n```json\n([\s\S]*?)\n```/g)];
  assert.equal(examples.length, 1, "Expected one fixture-backed --json example.");
  for (const [, commandLine, expectedText] of examples) {
    const args = commandLine.trim().split(/\s+/).slice(1);
    const result = runCli([...args, "--state", temporary], { cwd: temporary, env: { ...process.env, READY_ROOM_HOME: temporary } });
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), JSON.parse(expectedText));
  }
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
  assert.deepEqual(treeSnapshot(state), before);
  assert.equal(fs.existsSync(path.join(project, "snapshot.json")), false);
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
