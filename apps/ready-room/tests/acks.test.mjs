import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  acknowledgeAll,
  acknowledgeOne,
  getUnacknowledgedAdditions,
  loadAcks,
  unacknowledgedAdditions,
} from "../lib/acks.mjs";

function temporaryState(t) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-acks-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function snapshot() {
  return {
    milestones: [{ number: 1, title: "Trailhead gate" }],
    items: [
      { number: 10, title: "Prepare the map", approval: "approved", entries: [{ id: 2, text: "Draw the route" }] },
      { number: 11, title: "Repair the blocker", approval: "blocker_fix", entries: [{ id: 4, text: "Restore access" }] },
    ],
  };
}

test("first run acknowledges the current snapshot and detects only later additions", (t) => {
  const directory = temporaryState(t);
  const initial = snapshot();
  const stored = loadAcks(directory, initial);
  assert.deepEqual(getUnacknowledgedAdditions(directory, initial), { blockerFix: [], other: [] });
  assert(fs.existsSync(path.join(directory, "acks.json")));
  const later = structuredClone(initial);
  later.items.push({ number: 12, title: "Add the guide", approval: "approved", entries: [{ id: 1, text: "Write setup notes" }] });
  assert.deepEqual(
    getUnacknowledgedAdditions(directory, later).other.map((item) => item.id),
    ["item:12", "entry:12:1"],
  );
  assert.deepEqual(stored.acknowledged, ["milestone:1", "item:10", "entry:10:2", "item:11", "entry:11:4"]);
});

test("unacknowledged additions split blocker fixes from other additions", () => {
  const result = unacknowledgedAdditions(snapshot(), { acknowledged: [] });
  assert.deepEqual(result.blockerFix.map((item) => item.id), ["item:11", "entry:11:4"]);
  assert.deepEqual(result.other.map((item) => item.id), ["milestone:1", "item:10", "entry:10:2"]);
});

test("acknowledge one and acknowledge all update the stored ids", (t) => {
  const directory = temporaryState(t);
  const empty = { milestones: [], items: [] };
  loadAcks(directory, empty);
  const current = snapshot();
  const one = acknowledgeOne(directory, current, "item:11");
  assert(one.acknowledged.includes("item:11"));
  assert(!one.acknowledged.includes("entry:11:4"));
  assert.deepEqual(getUnacknowledgedAdditions(directory, current).blockerFix.map((item) => item.id), ["entry:11:4"]);
  const all = acknowledgeAll(directory, current);
  assert.deepEqual(getUnacknowledgedAdditions(directory, current), { blockerFix: [], other: [] });
  assert.equal(all.revision, 2);
});

test("acknowledge one rejects ids absent from the current snapshot", (t) => {
  const directory = temporaryState(t);
  const current = snapshot();
  loadAcks(directory, current);
  assert.throws(() => acknowledgeOne(directory, current, "item:999"), /Choose an addition in the current snapshot/);
});
