import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { makeRunner, state, item, issue, expectSuccess } from "./helpers.mjs";

function migrationState() {
  const milestone = issue(100, { title: "Trailhead Gate", labels: ["ready-room:milestone"], body: "## Done means\nThe sample route ships.\n\n## Belongs here\nRoute work.\n\n## Does not belong\nOther work.\n\n## Lane\nCore", subIssues: [2, 3, 4, 5, 6, 7, 8] });
  const issues = [
    milestone,
    issue(2, { title: "Open todo", parent: 100, labels: ["ready-room:approved"] }),
    issue(3, { title: "Tracker", parent: 100 }),
    issue(4, { title: "Closed item", parent: 100, state: "CLOSED" }),
    issue(5, { title: "Open done", parent: 100, labels: ["ready-room:approved"] }),
    issue(6, { title: "Waiting without a lane", parent: 100, labels: ["ready-room:approved"] }),
    issue(7, { title: "In progress without a lane", parent: 100, labels: ["ready-room:approved"] }),
    issue(8, { title: "Ready item", parent: 100, labels: ["ready-room:approved"] }),
    issue(9, { title: "Tracker with Todo dispatch", labels: ["tracker"] }),
    issue(10, { title: "Approved item to add", parent: 100, labels: ["ready-room:approved"] }),
    issue(11, { title: "Investigation item to add", parent: 100, labels: ["ready-room:investigate-only"] }),
    issue(12, { title: "Proposed item", parent: 100, labels: ["ready-room:proposed"] }),
    issue(13, { title: "Parked item", parent: 100, labels: ["ready-room:parked"] }),
    issue(14, { title: "Declined item", parent: 100, labels: ["ready-room:declined"] }),
    issue(15, { title: "Another approved item", parent: 100, labels: ["ready-room:approved"] }),
    issue(16, { title: "Approved blocker fix", parent: 100, labels: ["ready-room:blocker-fix"] }),
  ];
  const rows = [
    item(2, { Dispatch: "To do", "Waiting on": "Keep this verbatim", Priority: 600 }),
    item(3, { Dispatch: "Tracker", "Waiting on": "Tracker note" }),
    item(4, { Dispatch: "To do" }, { state: "CLOSED" }),
    item(5, { Dispatch: "Done", Priority: 200 }),
    item(6, { Dispatch: "Waiting", "Waiting on": "Waiting for operator" }),
    item(7, { Dispatch: "In Progress", Priority: 100 }),
    item(8, { Dispatch: "Ready", Lane: "Core", Priority: 100 }),
    item(9, { Dispatch: "To do", Priority: 900 }),
  ];
  const result = state(rows, issues);
  result.project.fields.nodes.find((field) => field.name === "Priority milestone").options.push({ id: "m-legacy", name: "Legacy Gate", description: "Old milestone.", color: "GRAY" });
  result.project.items.find((row) => row.issue.number === 8).fields["Priority milestone"] = "Legacy Gate";
  return result;
}

test("migration preview maps trackers first and closed wins, and lists every discrepancy", (t) => {
  const runner = makeRunner(t);
  runner.setState(migrationState());
  const file = path.join(runner.directory, "preview.json");
  const result = runner.run("migrate", "preview", "--out", file);
  expectSuccess(t, result);
  assert.ok(fs.existsSync(`${file}.undo.json`), "preview saves the field and order undo manifest");
  const preview = JSON.parse(fs.readFileSync(file, "utf8"));
  const byNumber = new Map(preview.rows.map((row) => [row.number, row]));
  assert.equal(byNumber.get(3).next.tracker, true, "Dispatch Tracker is labelled before icebox mapping");
  assert.equal(byNumber.get(3).action, "stay");
  assert.equal(byNumber.get(9).action, "stay", "tracker label is applied before an open Todo icebox proposal");
  assert.equal(byNumber.get(9).next.status, "Ready");
  assert.equal(byNumber.get(10).membershipAction, "add");
  assert.equal(byNumber.get(8).membershipAction, "move");
  assert.equal(byNumber.get(8).old.milestone, "Legacy Gate");
  assert.equal(byNumber.get(8).next.milestone, "01 Trailhead Gate");
  assert.equal(byNumber.get(7).next.priority, 100, "lower old Priority precedes a higher value");
  assert.equal(byNumber.get(8).next.priority, 200, "equal old Priority uses ascending issue number");
  assert.equal(byNumber.get(5).next.priority, 300, "higher old Priority follows lower old Priority");
  assert.equal(byNumber.get(4).next.priority, 400, "missing old Priority follows numeric values");
  assert.equal(byNumber.get(10).membershipAction, "add");
  assert.equal(byNumber.get(10).next.status, "Ready");
  assert.equal(byNumber.get(10).readyRoomApprovalLabel, "ready-room:approved");
  assert.match(byNumber.get(10).reason, /ready-room:approved/);
  assert.equal(byNumber.get(11).membershipAction, "add");
  assert.equal(byNumber.get(11).next.status, "Ready");
  assert.equal(byNumber.get(11).readyRoomApprovalLabel, "ready-room:investigate-only");
  assert.match(byNumber.get(11).next.notes, /Approved for investigation only/);
  assert.equal(byNumber.get(11).disposition, "approved-investigation-only");
  for (const [number, label] of [[12, "ready-room:proposed"], [13, "ready-room:parked"], [14, "ready-room:declined"]]) {
    assert.equal(byNumber.get(number).action, "not-approved");
    assert.equal(byNumber.get(number).membershipAction, "not-approved");
    assert.ok(byNumber.get(number).readyRoomLabels.includes(label));
    assert.equal(byNumber.get(number).next.priority, null);
    assert.match(byNumber.get(number).reason, new RegExp(label));
  }
  assert.equal(byNumber.get(10).next.priority, 600, "unranked approved issue ties use ascending issue number");
  assert.equal(byNumber.get(11).next.priority, 700);
  assert.equal(byNumber.get(15).next.priority, 800);
  assert.equal(byNumber.get(16).next.status, "Ready");
  assert.equal(byNumber.get(16).readyRoomApprovalLabel, "ready-room:blocker-fix");
  assert.equal(byNumber.get(16).next.priority, 900);
  assert.match(preview.priorityRule, /lower old Priority comes first/);
  assert.match(preview.manualStep, /Turn off Show hierarchy in "Backlog" and sort by "Priority milestone" then "Priority"/);
  assert.match(preview.manualStep, /Keep "Status" visible and hide the legacy "Blocked by" text field/);
  assert.equal(byNumber.get(4).next.status, "Done", "closed wins over old To do");
  assert.equal(byNumber.get(5).action, "review", "open Done is not carried silently");
  assert.equal(byNumber.get(6).action, "stay");
  assert.match(byNumber.get(6).reason, /without a Lane/);
  assert.match(byNumber.get(7).reason, /In Progress without a Lane/);
  assert.equal(byNumber.get(2).action, "icebox");
  assert.equal(byNumber.get(2).approvedAction, undefined, "preview does not decide inferred removal");
  assert.equal(byNumber.get(2).next.notes, "Keep this verbatim");
  assert.equal(preview.discrepancies.length, 7);
  const markdown = path.join(runner.directory, "preview.md");
  expectSuccess(t, runner.run("migrate", "preview", "--out", markdown));
  const readable = fs.readFileSync(markdown, "utf8");
  assert.match(readable, /## Per-issue preview/);
  assert.match(readable, /Priority order: Within each milestone, lower old Priority comes first/);
  assert.match(readable, /Ready Room labels/);
  assert.match(readable, /ready-room:investigate-only/);
  assert.match(readable, /```backlog-json/);
});

test("apply requires approval, an undo manifest, and explicit icebox confirmation", (t) => {
  const runner = makeRunner(t);
  runner.setState(migrationState());
  const file = path.join(runner.directory, "preview.json");
  expectSuccess(t, runner.run("migrate", "preview", "--out", file));
  const data = JSON.parse(fs.readFileSync(file, "utf8"));
  let result = runner.run("migrate", "apply", "--file", file);
  assert.notEqual(result.status, 0);
  assert.match(result.all, /not approved/);
  data.approved = true;
  fs.writeFileSync(file, JSON.stringify(data, null, 2));
  fs.unlinkSync(`${file}.undo.json`);
  result = runner.run("migrate", "apply", "--file", file);
  assert.notEqual(result.status, 0);
  assert.match(result.all, /Undo manifest is required/);
  const secondFile = path.join(runner.directory, "second-preview.json");
  expectSuccess(t, runner.run("migrate", "preview", "--out", secondFile));
  const fresh = JSON.parse(fs.readFileSync(secondFile, "utf8"));
  fresh.approved = true;
  const freshByNumber = new Map(fresh.rows.map((row) => [row.number, row]));
  freshByNumber.get(2).approvedAction = "icebox";
  freshByNumber.get(5).next.status = "Ready";
  freshByNumber.get(6).next.status = "Ready";
  freshByNumber.get(6).next.hold = "Operator";
  freshByNumber.get(6).next.notes = "Hold by Operator: Waiting for a decision.";
  freshByNumber.get(7).next.status = "In Progress";
  fs.writeFileSync(secondFile, JSON.stringify(fresh, null, 2));
  result = runner.run("migrate", "apply", "--file", secondFile);
  assert.notEqual(result.status, 0);
  assert.match(result.all, /#7/);
  assert.match(result.all, /unresolved operator decision/);
  assert.equal(runner.getState().project.items.length, 8, "no board writes happened before confirmation");
});

test("apply writes fields and views, a second apply sends nothing, and undo restores board state", (t) => {
  const runner = makeRunner(t);
  runner.setState(migrationState());
  const file = path.join(runner.directory, "preview.json");
  expectSuccess(t, runner.run("migrate", "preview", "--out", file));
  const previewUndoFile = `${file}.undo.json`;
  const previewUndoContents = fs.readFileSync(previewUndoFile, "utf8");
  const data = JSON.parse(fs.readFileSync(file, "utf8"));
  data.approved = true;
  const byNumber = new Map(data.rows.map((row) => [row.number, row]));
  byNumber.get(2).approvedAction = "icebox";
  byNumber.get(5).next.status = "Ready";
  byNumber.get(6).next.hold = "Operator";
  byNumber.get(6).next.notes = "Operator hold: Waiting for operator to release.";
  byNumber.get(7).next.status = "In Progress";
  byNumber.get(7).next.lane = "Core";
  byNumber.get(10).next.status = "Ready";
  fs.writeFileSync(file, JSON.stringify(data, null, 2));
  const original = runner.getState();
  const dry = runner.run("migrate", "apply", "--file", file, "--dry-run");
  assert.match(dry.all, /Turn off Show hierarchy in "Backlog"/);
  expectSuccess(t, dry);
  const dryCalls = runner.getState().calls.slice(original.calls.length);
  assert.ok(dryCalls.every((call) => ["BacklogProject", "BacklogItems"].includes(call.op)), "migration dry-run sends no GitHub writes");
  const applied = runner.run("migrate", "apply", "--file", file);
  expectSuccess(t, applied);
  assert.equal(fs.readFileSync(previewUndoFile, "utf8"), previewUndoContents, "apply leaves the preview's original undo manifest untouched");
  const appliedPreview = JSON.parse(fs.readFileSync(file, "utf8"));
  assert.match(appliedPreview.undoManifest, /^preview\.json\.apply-\d{8}T\d{6}-\d{3}Z(?:-\d+)?\.undo\.json$/);
  const undoFile = path.join(runner.directory, appliedPreview.undoManifest);
  assert.ok(fs.existsSync(undoFile), "apply writes its refreshed undo manifest to a timestamped file");
  let current = runner.getState();
  assert.equal(current.project.items.find((row) => row.id === "item-2"), undefined, "confirmed icebox item is removed");
  assert.equal(current.repositories["example-org/trailhead"].find((row) => row.number === 3).labels.includes("tracker"), true);
  assert.equal(current.project.items.find((row) => row.id === "item-4").fields.Status, "Done");
  assert.equal(current.project.items.find((row) => row.id === "item-10").fields.Status, "Ready", "approved unboarded item was added");
  assert.equal(current.project.items.find((row) => row.id === "item-11").fields.Notes, "Approved for investigation only.");
  assert.equal(current.project.items.find((row) => row.id === "item-15").fields.Status, "Ready");
  assert.equal(current.project.items.find((row) => row.id === "item-16").fields.Status, "Ready");
  for (const number of [12, 13, 14]) assert.ok(!current.project.items.some((row) => row.issue.number === number), `unapproved Ready Room issue #${number} remains in the icebox`);
  assert.equal(current.project.items.find((row) => row.id === "item-3").fields.Status, "Ready");
  assert.equal(current.project.fields.nodes.find((field) => field.name === "Priority milestone").options.find((option) => option.name === "01 Trailhead Gate").color, "GRAY");
  assert.equal(current.project.views.length, 2);
  assert.match(current.project.views[0].filter, /-label:tracker/);
  assert.match(applied.stdout, /Manual step required/);
  const callsBeforeRetry = current.calls.length;
  expectSuccess(t, runner.run("migrate", "apply", "--file", file));
  current = runner.getState();
  assert.equal(current.calls.length, callsBeforeRetry, "second apply made no GitHub requests");
  current.project.items.push(item(77, { Status: "Ready", "Priority milestone": "01 Trailhead Gate", Priority: 100 }));
  runner.setState(current);

  const undoDry = runner.run("migrate", "undo", "--file", undoFile, "--dry-run");
  expectSuccess(t, undoDry);
  assert.equal(runner.getState().project.views.length, 2, "undo dry-run leaves views in place");
  const undo = runner.run("migrate", "undo", "--file", undoFile);
  expectSuccess(t, undo);
  current = runner.getState();
  assert.equal(current.project.items.length, original.project.items.length + 1, "undo leaves board items added independently after migration");
  assert.ok(current.project.items.some((row) => row.issue.number === 77));
  assert.ok(!current.project.items.some((row) => row.issue.number === 10), "undo removes the item added by this migration");
  assert.ok(!current.project.items.some((row) => [11, 15].includes(row.issue.number)), "undo removes the other items added by this migration");
  assert.equal(current.project.items.find((row) => row.id === "item-2").fields.Dispatch, "To do");
  assert.equal(current.project.items.find((row) => row.id === "item-4").fields.Status, undefined);
  assert.equal(current.project.views.length, 0);
  assert.deepEqual(
    current.project.fields.nodes.find((field) => field.name === "Priority milestone").options.map(({ id, name, color }) => [id, name, color]),
    original.project.fields.nodes.find((field) => field.name === "Priority milestone").options.map(({ id, name, color }) => [id, name, color]),
    "undo restores every option color with its id and name",
  );
  assert.equal(current.repositories["example-org/trailhead"].find((row) => row.number === 3).labels.includes("tracker"), false);
  assert.match(undo.stdout, /audit timestamps cannot be reversed/);
});
