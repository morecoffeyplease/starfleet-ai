const GH_SHAPE_CREATE_LABEL = Object.freeze({ method: "POST", path: "/repos/{owner}/{repo}/labels", body: { name: "{name}", color: "ededed" } });
const GH_SHAPE_ADD_LABEL = Object.freeze({ method: "POST", path: "/repos/{owner}/{repo}/issues/{number}/labels", body: { labels: ["{name}"] } });
const GH_SHAPE_REMOVE_LABEL = Object.freeze({ method: "DELETE", path: "/repos/{owner}/{repo}/issues/{number}/labels/{name}" });
const GH_SHAPE_ADD_COMMENT = Object.freeze({ method: "POST", path: "/repos/{owner}/{repo}/issues/{number}/comments", body: { body: "{body}" } });
const GH_SHAPE_GET_ISSUE_ID = Object.freeze({ method: "GET", path: "/repos/{owner}/{repo}/issues/{number}" });
const GH_SHAPE_ATTACH_SUB_ISSUE = Object.freeze({ method: "POST", path: "/repos/{owner}/{repo}/issues/{parent}/sub_issues", body: { sub_issue_id: "{database id}", replace_parent: false } });
const GH_SHAPE_REMOVE_SUB_ISSUE = Object.freeze({ method: "DELETE", path: "/repos/{owner}/{repo}/issues/{parent}/sub_issue", body: { sub_issue_id: "{database id}" } });

export const GITHUB_WRITE_SHAPES = Object.freeze({
  createLabel: GH_SHAPE_CREATE_LABEL,
  addLabel: GH_SHAPE_ADD_LABEL,
  removeLabel: GH_SHAPE_REMOVE_LABEL,
  addComment: GH_SHAPE_ADD_COMMENT,
  getIssueId: GH_SHAPE_GET_ISSUE_ID,
  attachSubIssue: GH_SHAPE_ATTACH_SUB_ISSUE,
  removeSubIssue: GH_SHAPE_REMOVE_SUB_ISSUE,
});

function repositoryParts(repo) {
  if (typeof repo !== "string" || !/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo))
    throw new Error("GitHub write requires a configured repository in OWNER/REPOSITORY form.");
  return repo.split("/");
}

function repoPath(repo) {
  const [owner, name] = repositoryParts(repo);
  return `/repos/${owner}/${name}`;
}

function issueNumber(number) {
  const value = Number(number);
  if (!Number.isSafeInteger(value) || value < 1) throw new Error("GitHub issue numbers must be positive integers.");
  return value;
}

function call(method, path, body) {
  return { method, path, body };
}

export function ensureLabel(repo, name) {
  if (typeof name !== "string" || !name.trim()) throw new Error("Label name must not be empty.");
  return call(GH_SHAPE_CREATE_LABEL.method, `${repoPath(repo)}/labels`, { name: name.trim(), color: "ededed" });
}

export function addLabel(repo, number, name) {
  if (typeof name !== "string" || !name.trim()) throw new Error("Label name must not be empty.");
  return call(GH_SHAPE_ADD_LABEL.method, `${repoPath(repo)}/issues/${issueNumber(number)}/labels`, { labels: [name.trim()] });
}

export function removeLabel(repo, number, name) {
  if (typeof name !== "string" || !name.trim()) throw new Error("Label name must not be empty.");
  return call(GH_SHAPE_REMOVE_LABEL.method, `${repoPath(repo)}/issues/${issueNumber(number)}/labels/${encodeURIComponent(name.trim())}`);
}

export function addComment(repo, number, body) {
  if (typeof body !== "string") throw new Error("Issue comment body must be text.");
  return call(GH_SHAPE_ADD_COMMENT.method, `${repoPath(repo)}/issues/${issueNumber(number)}/comments`, { body });
}

export function readIssueId(repo, number) {
  return call(GH_SHAPE_GET_ISSUE_ID.method, `${repoPath(repo)}/issues/${issueNumber(number)}`);
}

export function issueIdReference(number) {
  return Object.freeze({ issueNumber: issueNumber(number) });
}

export function attachSubIssue(repo, parentNumber, childDatabaseId, replaceParent = false) {
  if (typeof replaceParent !== "boolean") throw new Error("replaceParent must be a boolean.");
  const databaseId = typeof childDatabaseId === "number"
    ? issueNumber(childDatabaseId)
    : childDatabaseId;
  if (typeof databaseId !== "number" && !(databaseId && Number.isSafeInteger(databaseId.issueNumber)))
    throw new Error("Sub-issue attachment needs the child's numeric database id or an issue-id reference.");
  return call(GH_SHAPE_ATTACH_SUB_ISSUE.method, `${repoPath(repo)}/issues/${issueNumber(parentNumber)}/sub_issues`, {
    sub_issue_id: databaseId,
    replace_parent: replaceParent,
  });
}

export function removeSubIssue(repo, parentNumber, childDatabaseId) {
  const databaseId = typeof childDatabaseId === "number"
    ? issueNumber(childDatabaseId)
    : childDatabaseId;
  if (typeof databaseId !== "number" && !(databaseId && Number.isSafeInteger(databaseId.issueNumber)))
    throw new Error("Sub-issue removal needs the child's numeric database id or an issue-id reference.");
  return call(GH_SHAPE_REMOVE_SUB_ISSUE.method, `${repoPath(repo)}/issues/${issueNumber(parentNumber)}/sub_issue`, {
    sub_issue_id: databaseId,
  });
}

export function assertWritable(config) {
  if (config?.readOnly === true) throw new Error("This Ready Room project is read-only; GitHub writes are disabled.");
}

function shapeName(callDescription) {
  if (callDescription.method === GH_SHAPE_GET_ISSUE_ID.method && /\/issues\/\d+$/.test(callDescription.path)) return "GH_SHAPE_GET_ISSUE_ID";
  if (callDescription.method === GH_SHAPE_CREATE_LABEL.method && /\/repos\/[^/]+\/[^/]+\/labels$/.test(callDescription.path)) return "GH_SHAPE_CREATE_LABEL";
  if (callDescription.method === GH_SHAPE_ADD_LABEL.method && /\/issues\/\d+\/labels$/.test(callDescription.path)) return "GH_SHAPE_ADD_LABEL";
  if (callDescription.method === GH_SHAPE_REMOVE_LABEL.method && /\/issues\/\d+\/labels\//.test(callDescription.path)) return "GH_SHAPE_REMOVE_LABEL";
  if (callDescription.method === GH_SHAPE_ADD_COMMENT.method && /\/issues\/\d+\/comments$/.test(callDescription.path)) return "GH_SHAPE_ADD_COMMENT";
  if (callDescription.method === GH_SHAPE_ATTACH_SUB_ISSUE.method && /\/issues\/\d+\/sub_issues$/.test(callDescription.path)) return "GH_SHAPE_ATTACH_SUB_ISSUE";
  if (callDescription.method === GH_SHAPE_REMOVE_SUB_ISSUE.method && /\/issues\/\d+\/sub_issue$/.test(callDescription.path)) return "GH_SHAPE_REMOVE_SUB_ISSUE";
  return "UNKNOWN_GITHUB_WRITE_SHAPE";
}

function outputText(value) {
  if (typeof value === "string") return value;
  if (Buffer.isBuffer(value)) return value.toString("utf8");
  if (value && typeof value.stdout === "string") return value.stdout;
  return JSON.stringify(value);
}

function errorDetail(error) {
  return String(error?.stderr || error?.message || "gh exited unsuccessfully").trim();
}

function isStatus(error, status) {
  return error?.status === status || new RegExp(`(?:HTTP\\s*)?${status}(?:\\b|:)`).test(errorDetail(error));
}

function isTolerated(callDescription, error) {
  const shape = shapeName(callDescription);
  if (shape === "GH_SHAPE_REMOVE_LABEL" && isStatus(error, 404)) return "already removed (404)";
  if (shape === "GH_SHAPE_CREATE_LABEL" && isStatus(error, 422) && /already[\s_-]+exists/i.test(errorDetail(error))) return "already exists (422)";
  return null;
}

export async function readIssueForWrite(repo, number, run) {
  if (typeof run !== "function") throw new TypeError("readIssueForWrite needs an injected gh run function.");
  const path = `${repoPath(repo)}/issues/${issueNumber(number)}`;
  let result;
  try {
    result = await run("gh", ["api", path, "--method", "GET"], { encoding: "utf8", timeout: 30000, maxBuffer: 8 * 1024 * 1024 });
  } catch (error) {
    throw new Error(`GH_SHAPE_GET_ISSUE_ID failed: ${errorDetail(error)}`);
  }
  if (result?.status !== undefined && result.status !== 0)
    throw new Error(`GH_SHAPE_GET_ISSUE_ID failed: ${errorDetail(result)}`);
  let issue;
  try { issue = JSON.parse(outputText(result)); }
  catch (error) { throw new Error(`GH_SHAPE_GET_ISSUE_ID returned invalid JSON: ${error.message}`); }
  if (!Number.isSafeInteger(issue?.id) || Number(issue.number) !== Number(number))
    throw new Error("GH_SHAPE_GET_ISSUE_ID returned no matching issue with a numeric database id.");
  return issue;
}

function resolveBody(body, issueIds) {
  if (Array.isArray(body)) return body.map((value) => resolveBody(value, issueIds));
  if (!body || typeof body !== "object") return body;
  if (Object.keys(body).length === 1 && Number.isSafeInteger(body.issueNumber)) {
    const id = issueIds.get(body.issueNumber);
    if (!Number.isSafeInteger(id)) throw new Error(`GH_SHAPE_GET_ISSUE_ID did not provide a numeric database id for issue #${body.issueNumber}.`);
    return id;
  }
  return Object.fromEntries(Object.entries(body).map(([key, value]) => [key, resolveBody(value, issueIds)]));
}

async function invoke(callDescription, run, issueIds) {
  const name = shapeName(callDescription);
  let args = ["api", callDescription.path, "--method", callDescription.method];
  let options = { encoding: "utf8", timeout: 30000, maxBuffer: 8 * 1024 * 1024 };
  if (callDescription.body !== undefined) {
    const body = resolveBody(callDescription.body, issueIds);
    args = ["api", callDescription.path, "--method", callDescription.method, "--input", "-"];
    options = { ...options, input: JSON.stringify(body) };
  }
  let result;
  try {
    result = await run("gh", args, options);
  } catch (error) {
    const tolerated = isTolerated(callDescription, error);
    if (tolerated) return { tolerated };
    throw new Error(`${name} failed: ${errorDetail(error)}`);
  }
  if (result?.status !== undefined && result.status !== 0) {
    const error = { ...result, stderr: result.stderr || "gh exited unsuccessfully" };
    const tolerated = isTolerated(callDescription, error);
    if (tolerated) return { tolerated };
    throw new Error(`${name} failed: ${errorDetail(error)}`);
  }
  if (name === "GH_SHAPE_GET_ISSUE_ID") {
    let value;
    try { value = JSON.parse(outputText(result)); }
    catch (error) { throw new Error(`${name} returned invalid JSON: ${error.message}`); }
    const number = Number(callDescription.path.match(/\/issues\/(\d+)$/)?.[1]);
    if (!Number.isSafeInteger(value?.id) || !Number.isSafeInteger(number))
      throw new Error(`${name} returned no numeric database id.`);
    issueIds.set(number, value.id);
    return { value };
  }
  return { value: outputText(result) };
}

export async function executeWrites(calls, run, dryRun = false, options = {}) {
  if (!Array.isArray(calls)) throw new TypeError("executeWrites needs a list of call descriptions.");
  if (typeof run !== "function") throw new TypeError("executeWrites needs an injected gh run function.");
  for (const current of calls) {
    if (shapeName(current) === "UNKNOWN_GITHUB_WRITE_SHAPE")
      throw new Error(`Refusing unsupported GitHub call ${current?.method || "<missing method>"} ${current?.path || "<missing path>"}: UNKNOWN_GITHUB_WRITE_SHAPE.`);
  }
  if (calls.length) assertWritable(options.config);
  if (dryRun) return calls;
  const succeeded = [];
  const issueIds = new Map();
  for (let index = 0; index < calls.length; index++) {
    const current = calls[index];
    try {
      const result = await invoke(current, run, issueIds);
      succeeded.push({ call: current, ...(result.tolerated ? { tolerated: result.tolerated } : {}) });
      options.onSuccess?.(current, result);
    } catch (error) {
      return {
        succeeded,
        failed: { call: current, shape: shapeName(current), error: error.message },
        remaining: calls.slice(index + 1),
      };
    }
  }
  return { succeeded, failed: null, remaining: [] };
}
