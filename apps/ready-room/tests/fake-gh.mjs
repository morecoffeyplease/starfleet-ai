#!/usr/bin/env node
import fs from "node:fs";
import { fixtureResponse } from "./helpers.mjs";

if (process.argv.includes("auth") && process.argv.includes("status")) process.exit(0);
const fixture = process.env.READY_ROOM_FAKE_GH_FIXTURE;
if (!fixture) {
  console.error("No synthetic GitHub fixture was selected.");
  process.exit(2);
}
try {
  const raw = JSON.parse(fs.readFileSync(fixture, "utf8"));
  process.stdout.write(JSON.stringify(fixtureResponse(raw, process.argv.slice(2), 100)));
} catch (error) {
  console.error(error.message);
  process.exit(1);
}
