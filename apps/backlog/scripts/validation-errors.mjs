export function isMissingVariableError(message) {
  return /^Variable\s+(?:\$|["']\$?)?[_A-Za-z][_0-9A-Za-z]*["']?\s+of\s+(?:required\s+)?type\b[^\n]*\bwas\s+(?:provided\s+invalid\s+value|not\s+provided)\b/i.test(message)
    || /\bExpected value to not be null\b/i.test(message);
}
