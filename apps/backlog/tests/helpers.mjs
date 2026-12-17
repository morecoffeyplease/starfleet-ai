import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = path.dirname(fileURLToPath(import.meta.url));
export const root = path.resolve(here, "..");
export const fakeGh = path.join(here, "fake-gh.mjs");

const baseFields = [
  { id: "f-status", name: "Status", __typename: "ProjectV2SingleSelectField", options: [
    { id: "s-ready", name: "Ready", color: "GREEN", description: "" }, { id: "s-progress", name: "In Progress", color: "BLUE", description: "" }, { id: "s-done", name: "Done", color: "GRAY", description: "" },
  ] },
  { id: "f-milestone", name: "Priority milestone", __typename: "ProjectV2SingleSelectField", options: [
    { id: "m-alpha", name: "01 Alpha", description: "Alpha done", color: "PURPLE" }, { id: "m-beta", name: "02 Beta", description: "Beta done", color: "ORANGE" },
  ] },
  { id: "f-priority", name: "Priority", __typename: "ProjectV2Field", dataType: "NUMBER" },
  { id: "f-hold", name: "Hold", __typename: "ProjectV2SingleSelectField", options: [
    { id: "h-operator", name: "Operator", color: "YELLOW", description: "" }, { id: "h-fleet", name: "Fleet", color: "RED", description: "" },
  ] },
  { id: "f-notes", name: "Notes", __typename: "ProjectV2Field", dataType: "TEXT" },
  { id: "f-blocked", name: "Blocked by", __typename: "ProjectV2Field", dataType: "TEXT" },
  { id: "f-lane", name: "Lane", __typename: "ProjectV2Field", dataType: "TEXT" },
  { id: "f-dispatch", name: "Dispatch", __typename: "ProjectV2SingleSelectField", options: [
    ...["Ready", "Owned", "Waiting", "In Progress", "Done", "To do", "Tracker"].map((name, index) => ({ id: `d-${index}`, name, color: "GRAY", description: "" })),
  ] },
  { id: "f-waiting", name: "Waiting on", __typename: "ProjectV2Field", dataType: "TEXT" },
];

export function issue(number, options = {}) {
  const repository = options.repo || "example-org/trailhead";
  const repositoryKey = repository.replaceAll("/", "-");
  const databaseOffset = repository === "example-org/trailhead" ? 10000 : 20000;
  return {
    id: `issue-node-${repositoryKey}-${number}`, databaseId: databaseOffset + number, number, title: options.title || `Issue ${number}`,
    url: `https://example.invalid/${repository}/issues/${number}`, repo: repository, state: options.state || "OPEN",
    closedAt: options.state === "CLOSED" ? "2026-12-01T00:00:00Z" : null, body: options.body || "",
    labels: options.labels || [], parent: options.parent ? {
      number: options.parent, repository: { nameWithOwner: options.parentRepo || options.repo || "example-org/trailhead" },
    } : null,
    subIssues: options.subIssues || [], blockedBy: options.blockedBy || [], blockedByIncomplete: Boolean(options.blockedByIncomplete),
  };
}

export function item(number, fields = {}, options = {}) {
  const content = issue(number, options);
  return { id: content.repo === "example-org/trailhead" ? `item-${number}` : `item-${content.repo.replaceAll("/", "-")}-${number}`, issue: content, fields: { ...fields }, optionIds: {} };
}

export function state(items = [], issues = [], extra = {}) {
  return {
    pageSize: 2,
    project: { id: "project-node-7", title: "Trailhead Roadmap", fields: { nodes: structuredClone(baseFields) }, items: structuredClone(items), views: [] },
    repositories: { "example-org/trailhead": structuredClone(issues) }, calls: [],
    ...extra,
  };
}

export function makeRunner(t) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "starfleet-backlog-test-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const stateFile = path.join(directory, "state.json");
  const configFile = path.join(directory, "backlog.config.json");
  const config = JSON.parse(fs.readFileSync(path.join(root, "config.example.json"), "utf8"));
  fs.writeFileSync(configFile, JSON.stringify(config, null, 2));
  return {
    directory, stateFile, configFile, config,
    setState(value) { fs.writeFileSync(stateFile, JSON.stringify(value, null, 2)); },
    getState() { return JSON.parse(fs.readFileSync(stateFile, "utf8")); },
    run(...args) {
      const result = spawnSync(process.execPath, [path.join(root, "bin/backlog.mjs"), "--config", configFile, ...args], {
        cwd: directory, encoding: "utf8", env: { ...process.env, GH_BIN: process.execPath, GH_BIN_SCRIPT: fakeGh, BACKLOG_FAKE_STATE: stateFile },
      });
      return { ...result, all: `${result.stdout || ""}${result.stderr || ""}` };
    },
    json(...args) {
      const result = this.run(...args);
      if (result.status !== 0) throw new Error(result.all);
      return JSON.parse(result.stdout);
    },
  };
}

export function expectSuccess(t, result) {
  assert.equal(result.status, 0, result.all || result.stderr);
}
