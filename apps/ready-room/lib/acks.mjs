import path from "node:path";
import { atomicWrite, outsideGit, readJson } from "./store.mjs";

const dataFile = (directory) => path.join(directory, "acks.json");
const fail = (message, status = 400) => {
  throw Object.assign(new Error(message), { status });
};

export function snapshotAdditionIds(snapshot) {
  const ids = [];
  for (const milestone of snapshot?.milestones || [])
    ids.push("milestone:" + milestone.number);
  for (const item of snapshot?.items || []) {
    ids.push("item:" + item.number);
    for (const entry of item.entries || [])
      ids.push("entry:" + item.number + ":" + entry.id);
  }
  return [...new Set(ids)];
}

function additions(snapshot) {
  const result = [];
  for (const milestone of snapshot?.milestones || []) {
    result.push({
      id: "milestone:" + milestone.number,
      kind: "milestone",
      issue: milestone.number,
      entry: null,
      label: milestone.title || "Milestone #" + milestone.number,
      blockerFix: false,
    });
  }
  for (const item of snapshot?.items || []) {
    const blockerFix = item.approval === "blocker_fix";
    result.push({
      id: "item:" + item.number,
      kind: "item",
      issue: item.number,
      entry: null,
      label: item.title || "Issue #" + item.number,
      blockerFix,
    });
    for (const entry of item.entries || []) {
      result.push({
        id: "entry:" + item.number + ":" + entry.id,
        kind: "entry",
        issue: item.number,
        entry: entry.id,
        label: entry.text || "Entry " + entry.id,
        blockerFix,
      });
    }
  }
  return result;
}

function readStore(directory) {
  const data = readJson(dataFile(directory));
  if (data === null) return null;
  if (
    !data ||
    !Number.isInteger(data.revision) ||
    data.revision < 0 ||
    !Array.isArray(data.acknowledged) ||
    data.acknowledged.some((id) => typeof id !== "string")
  ) fail("acks.json has an invalid structure.");
  return data;
}

function save(directory, data) {
  outsideGit(directory);
  atomicWrite(dataFile(directory), JSON.stringify(data, null, 2) + "\n");
}

export function loadAcks(directory, snapshot) {
  let data = readStore(directory);
  if (!data) {
    data = { revision: 0, acknowledged: snapshotAdditionIds(snapshot) };
    save(directory, data);
  }
  return data;
}

export function unacknowledgedAdditions(snapshot, storedAcks) {
  const acknowledged = new Set(storedAcks?.acknowledged || []);
  const unseen = additions(snapshot).filter((addition) => !acknowledged.has(addition.id));
  return {
    blockerFix: unseen.filter((addition) => addition.blockerFix),
    other: unseen.filter((addition) => !addition.blockerFix),
  };
}

export function getUnacknowledgedAdditions(directory, snapshot) {
  return unacknowledgedAdditions(snapshot, loadAcks(directory, snapshot));
}

export function acknowledgeOne(directory, snapshot, id) {
  if (typeof id !== "string" || !snapshotAdditionIds(snapshot).includes(id))
    fail("Choose an addition in the current snapshot.");
  const data = loadAcks(directory, snapshot);
  if (data.acknowledged.includes(id)) return data;
  const next = { revision: data.revision + 1, acknowledged: [...data.acknowledged, id] };
  save(directory, next);
  return next;
}

export function acknowledgeAll(directory, snapshot) {
  const data = loadAcks(directory, snapshot);
  const acknowledged = new Set(data.acknowledged);
  const currentIds = snapshotAdditionIds(snapshot);
  if (currentIds.every((id) => acknowledged.has(id))) return data;
  for (const id of currentIds) acknowledged.add(id);
  const next = { revision: data.revision + 1, acknowledged: [...acknowledged] };
  save(directory, next);
  return next;
}
