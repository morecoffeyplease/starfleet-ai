import test from "node:test";
import assert from "node:assert/strict";
import { isMissingVariableError } from "../scripts/validation-errors.mjs";

test("live-schema classifier ignores required variables omitted from the empty variables object", () => {
  const missingVariableMessages = [
    "Variable $item of type ID! was provided invalid value",
    'Variable "$item" of required type "ID!" was not provided.',
    "Expected value to not be null",
  ];

  for (const message of missingVariableMessages) {
    assert.equal(isMissingVariableError(message), true, message);
  }
});

test("live-schema classifier keeps schema validation errors", () => {
  const schemaMessages = [
    "Selections can't be made directly on unions",
    "Field 'projectId' doesn't accept argument 'x'",
    "Field 'x' doesn't exist on type 'Y'",
    "Variable $item of type ID! has an invalid format",
  ];

  for (const message of schemaMessages) {
    assert.equal(isMissingVariableError(message), false, message);
  }
});
