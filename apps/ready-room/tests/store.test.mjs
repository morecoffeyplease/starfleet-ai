import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { atomicWrite, outsideGit, projectHome, saveSnapshot, starterConfig, validateConfig } from "../lib/store.mjs";

test("project config validation and state helpers use portable project names", () => {
  const config = starterConfig("Trailhead", "example-org/trailhead");
  assert.equal(validateConfig(config).valid, true);
  assert.equal(config.readOnly, false);
  assert.equal(validateConfig({ ...config, readOnly: true }).valid, true);
  assert.equal(validateConfig({ ...config, readOnly: "true" }).valid, false);
  assert.equal(projectHome("/tmp/ready-room", "Trailhead"), "/tmp/ready-room/trailhead");
  assert.throws(() => projectHome("/tmp/ready-room", "../trailhead"), /Project name/);
  assert.equal(validateConfig({}).valid, false);
});

test("state refuses Git repositories and snapshot replacement preserves one previous file", (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-store-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const repository = path.join(root, "repo");
  fs.mkdirSync(repository);
  execFileSync("git", ["init", "-q", repository]);
  assert.throws(() => outsideGit(path.join(repository, "state")), /outside a Git repository/);
  const state = path.join(root, "state");
  saveSnapshot(state, { version: 1, pass: 1 });
  saveSnapshot(state, { version: 1, pass: 2 });
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(state, "snapshot.json"), "utf8")), { version: 1, pass: 2 });
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(state, "snapshot.prev.json"), "utf8")), { version: 1, pass: 1 });
  assert.deepEqual(fs.readdirSync(state).sort(), ["snapshot.json", "snapshot.prev.json"]);
});

test("atomicWrite replaces file contents without leaving temporary state", (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-atomic-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const file = path.join(root, "nested", "config.json");
  atomicWrite(file, "first");
  atomicWrite(file, "second");
  assert.equal(fs.readFileSync(file, "utf8"), "second");
  assert.deepEqual(fs.readdirSync(path.dirname(file)), ["config.json"]);
});
