#!/usr/bin/env node
import fs from "node:fs";
const raw = JSON.parse(fs.readFileSync(process.env.READY_ROOM_FAKE_GH_FIXTURE, "utf8"));
process.stdout.write(JSON.stringify(raw.asks));
