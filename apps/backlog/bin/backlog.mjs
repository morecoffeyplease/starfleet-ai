#!/usr/bin/env node
import { run } from "../lib/commands.mjs";

try {
  await run(process.argv.slice(2));
} catch (error) {
  console.error(error.message || String(error));
  process.exitCode = 1;
}
