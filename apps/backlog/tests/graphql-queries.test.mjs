import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { assertValidGraphQL } from "./graphql-validation.mjs";
import { fakeGh, makeRunner, state } from "./helpers.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const lib = path.resolve(here, "../lib");

function sourceFiles(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const fullPath = path.join(directory, entry.name);
    return entry.isDirectory() ? sourceFiles(fullPath) : entry.name.endsWith(".mjs") ? [fullPath] : [];
  });
}

test("all GraphQL query and mutation strings in lib match the described GitHub schema", () => {
  const operations = [];
  for (const file of sourceFiles(lib)) {
    const source = fs.readFileSync(file, "utf8");
    for (const match of source.matchAll(/`((?:query|mutation)\b[\s\S]*?)`/g)) {
      const query = match[1];
      const name = query.match(/^(?:query|mutation)\s+([_A-Za-z][_0-9A-Za-z]*)/)?.[1] || "unnamed";
      operations.push(`${path.relative(lib, file)}:${name}`);
      assert.doesNotThrow(() => assertValidGraphQL(query, `${path.relative(lib, file)}:${name}`));
    }
  }
  assert.ok(operations.length > 0, "source scan found GraphQL operations in lib");
});

test("GraphQL validation rejects unbalanced delimiters and invalid variable declarations", () => {
  assert.throws(() => assertValidGraphQL("query Broken { project { id }", "unbalanced braces"), /unbalanced/);
  assert.throws(() => assertValidGraphQL("query Broken($id: ID! { project(id: $id) { id } }", "unbalanced parentheses"), /unbalanced/);
  assert.throws(() => assertValidGraphQL("query Broken { project(id: $missing) { id } }", "undeclared variable"), /used but not declared/);
  assert.throws(() => assertValidGraphQL("query Broken($unused: ID!) { project { id } }", "unused variable"), /declared but not used/);
});

test("fake gh rejects malformed GraphQL before recording or handling a request", (t) => {
  const runner = makeRunner(t);
  runner.setState(state());
  const result = spawnSync(process.execPath, [fakeGh, "api", "graphql", "--input", "-"], {
    input: JSON.stringify({ query: "query Broken { project { id }", variables: {} }),
    encoding: "utf8",
    env: { ...process.env, BACKLOG_FAKE_STATE: runner.stateFile },
  });
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /unbalanced/);
  assert.equal(runner.getState().calls.length, 0);
});

test("fake gh rejects invalid union selections, input fields, payload fields, and option colors", (t) => {
  const runner = makeRunner(t);
  runner.setState(state());
  const cases = [
    {
      query: "mutation BadUnion($input: CreateProjectV2FieldInput!) { createProjectV2Field(input: $input) { projectV2Field { id } } }",
      variables: {}, error: /directly on union ProjectV2FieldConfiguration/,
    },
    {
      query: "mutation BadInput($project: ID!, $field: ID!) { updateProjectV2Field(input: { projectId: $project, fieldId: $field }) { projectV2Field { ... on ProjectV2Field { id } } } }",
      variables: {}, error: /UpdateProjectV2FieldInput does not accept field \"projectId\"/,
    },
    {
      query: "mutation BadPayload($field: ID!) { deleteProjectV2Field(input: { fieldId: $field }) { deletedFieldId } }",
      variables: {}, error: /field \"deletedFieldId\" does not exist on DeleteProjectV2FieldPayload/,
    },
    {
      query: "mutation MissingColor($field: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]!) { updateProjectV2Field(input: { fieldId: $field, singleSelectOptions: $options }) { projectV2Field { ... on ProjectV2SingleSelectField { id } } } }",
      variables: { field: "f-milestone", options: [{ id: "m-alpha", name: "01 Alpha", description: "Alpha done" }] },
      error: /ProjectV2SingleSelectFieldOptionInput is missing required field \"color\"/,
    },
  ];
  for (const { query, variables, error } of cases) {
    const result = spawnSync(process.execPath, [fakeGh, "api", "graphql", "--input", "-"], {
      input: JSON.stringify({ query, variables }),
      encoding: "utf8",
      env: { ...process.env, BACKLOG_FAKE_STATE: runner.stateFile },
    });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, error);
  }
  assert.deepEqual(runner.getState().calls, [], "invalid schema operations are rejected before fake state records a call");
});
