#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { isMissingVariableError } from "./validation-errors.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const lib = path.join(root, "lib");

function sourceFiles(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(directory, entry.name);
    return entry.isDirectory() ? sourceFiles(file) : entry.name.endsWith(".mjs") ? [file] : [];
  });
}

function redact(message) {
  return message.replace(/(?:gh[op]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)/g, "[redacted token]");
}

const operations = [];
for (const file of sourceFiles(lib)) {
  const source = fs.readFileSync(file, "utf8");
  for (const match of source.matchAll(/`((?:query|mutation)\b[\s\S]*?)`/g)) {
    const query = match[1];
    const name = query.match(/^(?:query|mutation)\s+([_A-Za-z][_0-9A-Za-z]*)/)?.[1] || "unnamed";
    operations.push({ file: path.relative(root, file), name, query });
  }
}

if (!operations.length) {
  console.error("No GraphQL operations found under lib/.");
  process.exit(1);
}

const failures = [];
for (const operation of operations) {
  const result = spawnSync(process.env.GH_BIN || "gh", ["api", "graphql", "--input", "-"], {
    input: JSON.stringify({ query: operation.query, variables: {} }),
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
  });
  if (result.error) {
    failures.push(`${operation.file}:${operation.name}: could not run gh: ${redact(result.error.message)}`);
    continue;
  }
  let response;
  try { response = JSON.parse(result.stdout || "{}"); }
  catch {
    const message = (result.stderr || result.stdout || `gh exited with status ${result.status}`).trim();
    failures.push(`${operation.file}:${operation.name}: ${redact(message)}`);
    continue;
  }
  const errors = Array.isArray(response.errors) ? response.errors.map((error) => String(error.message || JSON.stringify(error))) : [];
  const schemaErrors = errors.filter((message) => !isMissingVariableError(message));
  for (const message of schemaErrors) failures.push(`${operation.file}:${operation.name}: ${redact(message)}`);
  if (result.status !== 0 && !errors.length) {
    failures.push(`${operation.file}:${operation.name}: ${redact((result.stderr || `gh exited with status ${result.status}`).trim())}`);
  }
}

if (failures.length) {
  for (const failure of failures) console.error(`ERROR ${failure}`);
  console.error(`Checked ${operations.length} operation(s); ${failures.length} error(s) other than missing-variable validation errors.`);
  process.exit(1);
}
console.log(`GitHub accepted the schema for all ${operations.length} operations. Missing-variable errors were ignored.`);
