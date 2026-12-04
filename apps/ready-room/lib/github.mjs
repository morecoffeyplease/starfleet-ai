const DEFAULT_READY_ROOM_LABELS = Object.freeze({
  milestone: "ready-room:milestone",
  gate: "ready-room:gate",
  workstream: "ready-room:workstream",
  stretch: "ready-room:stretch",
  onHold: "ready-room:on-hold",
  approved: "ready-room:approved",
  investigateOnly: "ready-room:investigate-only",
  blockerFix: "ready-room:blocker-fix",
  proposed: "ready-room:proposed",
  parked: "ready-room:parked",
  declined: "ready-room:declined",
});

function readyRoomLabelNames(config) {
  const configured = config?.labelNames ?? config?.labels;
  return Object.fromEntries(Object.entries(DEFAULT_READY_ROOM_LABELS).map(([key, fallback], index) => {
    const value = Array.isArray(configured) ? configured[index] : configured?.[key];
    return [key, typeof value === "string" && value.trim() ? value.trim() : fallback];
  }));
}

export const QUERY_REPOSITORY_ISSUES = `
query ReadyRoomRepositoryIssues($owner: String!, $name: String!, $labels: [String!]!, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(first: 100, after: $after, labels: $labels, states: [OPEN, CLOSED]) {
      nodes { number }
      pageInfo { hasNextPage endCursor }
    }
  }
}`;

export const QUERY_ISSUE = `
query ReadyRoomIssue($owner: String!, $name: String!, $number: Int!, $labelsAfter: String, $subIssuesAfter: String, $blockedByAfter: String, $blockingAfter: String, $commentsAfter: String, $timelineAfter: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      number title url state closedAt updatedAt body parent { number }
      labels(first: 100, after: $labelsAfter) { nodes { name } pageInfo { hasNextPage endCursor } }
      subIssues(first: 100, after: $subIssuesAfter) { nodes { number } pageInfo { hasNextPage endCursor } }
      blockedBy(first: 100, after: $blockedByAfter) { nodes { number state title url } pageInfo { hasNextPage endCursor } }
      blocking(first: 100, after: $blockingAfter) { nodes { number state } pageInfo { hasNextPage endCursor } }
      comments(first: 100, after: $commentsAfter) { nodes { authorAssociation body createdAt } pageInfo { hasNextPage endCursor } }
      timelineItems(first: 100, after: $timelineAfter, itemTypes: [CROSS_REFERENCED_EVENT]) {
        nodes { ... on CrossReferencedEvent { source { ... on PullRequest { number } } } }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}`;

export const QUERY_PULL_REQUEST = `
query ReadyRoomPullRequest($owner: String!, $name: String!, $number: Int!, $commentsAfter: String, $timelineAfter: String, $reviewRequestsAfter: String, $reviewsAfter: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      number title url state isDraft isInMergeQueue authorAssociation baseRefName mergedAt updatedAt body
      reviews(first: 100, after: $reviewsAfter) { totalCount nodes { id } pageInfo { hasNextPage endCursor } }
      comments(first: 100, after: $commentsAfter) { nodes { authorAssociation body createdAt } pageInfo { hasNextPage endCursor } }
      reviewRequests(first: 100, after: $reviewRequestsAfter) { totalCount nodes { id } pageInfo { hasNextPage endCursor } }
      timelineItems(first: 100, after: $timelineAfter, itemTypes: [READY_FOR_REVIEW_EVENT, CONVERT_TO_DRAFT_EVENT, ADDED_TO_MERGE_QUEUE_EVENT]) {
        nodes { __typename }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}`;

export const QUERY_PROJECT_ITEMS = `
query ReadyRoomProjectItems($owner: String!, $number: Int!, $after: String) {
  repositoryOwner(login: $owner) {
    __typename
    ... on ProjectV2Owner {
      projectV2(number: $number) {
        fields(first: 100) { nodes { ... on ProjectV2Field { id name } ... on ProjectV2SingleSelectField { id name } } pageInfo { hasNextPage endCursor } }
        items(first: 100, after: $after) {
          nodes {
            id
            content { ... on Issue { number } }
            fieldValues(first: 100) {
              nodes {
                ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2SingleSelectField { id name } } }
                ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2Field { id name } } }
                ... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2Field { id name } } }
              }
              pageInfo { hasNextPage endCursor }
            }
          }
          pageInfo { hasNextPage endCursor }
        }
      }
    }
  }
}`;

export const QUERY_PROJECT_FIELDS = `
query ReadyRoomProjectFields($owner: String!, $number: Int!, $after: String) {
  repositoryOwner(login: $owner) {
    __typename
    ... on ProjectV2Owner {
      projectV2(number: $number) {
        fields(first: 100, after: $after) { nodes { ... on ProjectV2Field { id name } ... on ProjectV2SingleSelectField { id name } } pageInfo { hasNextPage endCursor } }
      }
    }
  }
}`;

export const QUERY_PROJECT_ITEM_FIELDS = `
query ReadyRoomProjectItemFields($id: ID!, $after: String) {
  node(id: $id) {
    ... on ProjectV2Item {
      fieldValues(first: 100, after: $after) {
        nodes {
          ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2SingleSelectField { id name } } }
          ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2Field { id name } } }
          ... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2Field { id name } } }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}`;

function outputText(result) {
  if (typeof result === "string") return result;
  if (Buffer.isBuffer(result)) return result.toString("utf8");
  if (result && typeof result.stdout === "string") return result.stdout;
  return JSON.stringify(result);
}

function graphErrors(value) {
  return Array.isArray(value?.errors) && value.errors.length
    ? value.errors.map((error) => error.message || JSON.stringify(error)).join("; ")
    : null;
}

async function request(run, queryName, query, variables, repo) {
  const [owner, name] = repo.split("/");
  const values = { owner, ...(/\$name\s*:/.test(query) ? { name } : {}), ...variables };
  const args = ["api", "graphql", "-f", `query=${query}`];
  for (const [key, value] of Object.entries(values)) {
    if (Array.isArray(value)) {
      for (const item of value) args.push("-F", `${key}[]=${item}`);
    } else if (value !== undefined && value !== null) args.push("-F", `${key}=${value}`);
  }
  let result;
  try {
    result = await run("gh", args, { encoding: "utf8", timeout: 30000, maxBuffer: 8 * 1024 * 1024 });
  } catch (error) {
    const detail = error.stderr || error.message || "gh exited unsuccessfully";
    const failure = new Error(`${queryName} failed: ${String(detail).trim()}`);
    const missingIssue = queryName === "QUERY_ISSUE" && String(detail).match(/Could not resolve to an Issue with the number of (\d+)\.?/i);
    if (missingIssue && Number(missingIssue[1]) === Number(variables.number)) failure.code = "GITHUB_ISSUE_NOT_FOUND";
    throw failure;
  }
  if (result?.status !== undefined && result.status !== 0) {
    const detail = String(result.stderr || "gh exited unsuccessfully");
    const failure = new Error(`${queryName} failed: ${detail.trim()}`);
    const missingIssue = queryName === "QUERY_ISSUE" && detail.match(/Could not resolve to an Issue with the number of (\d+)\.?/i);
    if (missingIssue && Number(missingIssue[1]) === Number(variables.number)) failure.code = "GITHUB_ISSUE_NOT_FOUND";
    throw failure;
  }
  let value;
  try { value = JSON.parse(outputText(result)); }
  catch (error) { throw new Error(`${queryName} returned invalid JSON: ${error.message}`); }
  const errors = graphErrors(value);
  if (errors) throw new Error(`${queryName} failed: ${errors}`);
  if (!value?.data) throw new Error(`${queryName} returned no data.`);
  return value.data;
}

async function readTopConnection(run, name, query, dataPath, variables, repo) {
  const nodes = [];
  let after = null;
  for (let page = 0; page < 10000; page++) {
    const data = await request(run, name, query, { ...variables, after }, repo);
    const connection = dataPath.reduce((value, key) => value?.[key], data);
    if (!connection || !Array.isArray(connection.nodes) || !connection.pageInfo)
      throw new Error(`${name} returned an invalid paginated connection.`);
    nodes.push(...connection.nodes);
    if (!connection.pageInfo.hasNextPage) return nodes;
    if (!connection.pageInfo.endCursor || connection.pageInfo.endCursor === after)
      throw new Error(`${name} said another page exists without advancing its cursor.`);
    after = connection.pageInfo.endCursor;
  }
  throw new Error(`${name} exceeded the pagination safety limit.`);
}

async function readIssue(run, issue, repo) {
  const keys = ["labels", "subIssues", "blockedBy", "blocking", "comments", "timelineItems"];
  const nodes = Object.fromEntries(keys.map((key) => [key, []]));
  const cursors = Object.fromEntries(keys.map((key) => [key, null]));
  const finished = new Set();
  let base;
  for (let page = 0; page < 10000; page++) {
    const variables = { number: issue.number };
    for (const key of keys) variables[key === "timelineItems" ? "timelineAfter" : `${key}After`] = cursors[key];
    const data = await request(run, "QUERY_ISSUE", QUERY_ISSUE, variables, repo);
    const value = data?.repository?.issue;
    if (!value) {
      const error = new Error(`QUERY_ISSUE returned no issue #${issue.number}.`);
      error.code = "GITHUB_ISSUE_NOT_FOUND";
      throw error;
    }
    if (!base) base = value;
    let more = false;
    for (const key of keys) {
      if (finished.has(key)) continue;
      const connection = value[key];
      if (!connection || !Array.isArray(connection.nodes) || !connection.pageInfo)
        throw new Error(`QUERY_ISSUE returned an invalid ${key} connection for issue #${issue.number}.`);
      nodes[key].push(...connection.nodes);
      if (connection.pageInfo.hasNextPage) {
        const cursor = connection.pageInfo.endCursor;
        if (!cursor || cursor === cursors[key]) throw new Error(`QUERY_ISSUE could not advance ${key} for issue #${issue.number}.`);
        cursors[key] = cursor;
        more = true;
      } else { cursors[key] = null; finished.add(key); }
    }
    if (!more && finished.size === keys.length) return {
      number: base.number,
      title: base.title,
      url: base.url,
      state: base.state,
      closedAt: base.closedAt,
      updatedAt: base.updatedAt,
      body: base.body,
      parent: base.parent,
      labels: nodes.labels.map((item) => item.name),
      subIssues: nodes.subIssues.map((item) => item.number),
      blockedBy: nodes.blockedBy.map((item) => ({ number: item.number, state: item.state })),
      blocking: nodes.blocking.map((item) => ({ number: item.number, state: item.state })),
      comments: nodes.comments,
      crossReferences: nodes.timelineItems.map((item) => item.source?.number).filter(Number.isInteger),
    };
  }
  throw new Error(`QUERY_ISSUE exceeded the pagination safety limit for issue #${issue.number}.`);
}

export async function readIssueRecord(run, number, repo) {
  const value = Number(number);
  if (!Number.isSafeInteger(value) || value < 1) throw new Error("Issue number must be a positive integer.");
  return readIssue(run, { number: value }, repo);
}

async function readPullRequest(run, pullRequest, repo) {
  const comments = [], timelineItems = [], reviewRequests = [], reviews = [];
  let reviewRequestCount = 0, reviewCount = 0;
  const keys = ["comments", "timelineItems", "reviewRequests", "reviews"];
  const cursors = Object.fromEntries(keys.map((key) => [key, null]));
  const finished = new Set();
  for (let page = 0; page < 10000; page++) {
    const data = await request(run, "QUERY_PULL_REQUEST", QUERY_PULL_REQUEST,
      { number: pullRequest.number, commentsAfter: cursors.comments, timelineAfter: cursors.timelineItems, reviewRequestsAfter: cursors.reviewRequests, reviewsAfter: cursors.reviews }, repo);
    const value = data?.repository?.pullRequest;
    if (!value) throw new Error(`QUERY_PULL_REQUEST returned no PR #${pullRequest.number}.`);
    for (const key of keys) {
      if (finished.has(key)) continue;
      const connection = value[key];
      if (!connection || !Array.isArray(connection.nodes) || !connection.pageInfo)
        throw new Error(`QUERY_PULL_REQUEST returned an invalid ${key} connection for PR #${pullRequest.number}.`);
      if (key === "comments") comments.push(...connection.nodes);
      else if (key === "timelineItems") timelineItems.push(...connection.nodes);
      else if (key === "reviewRequests") { reviewRequests.push(...connection.nodes); reviewRequestCount = connection.totalCount || reviewRequestCount; }
      else { reviews.push(...connection.nodes); reviewCount = connection.totalCount || reviewCount; }
      const next = connection.pageInfo.hasNextPage ? connection.pageInfo.endCursor : null;
      if (connection.pageInfo.hasNextPage && (!next || next === cursors[key]))
        throw new Error(`QUERY_PULL_REQUEST could not advance ${key} for PR #${pullRequest.number}.`);
      cursors[key] = next;
      if (!connection.pageInfo.hasNextPage) finished.add(key);
    }
    if (finished.size === keys.length) return {
      number: value.number,
      title: value.title,
      url: value.url,
      state: value.state,
      isDraft: value.isDraft,
      isInMergeQueue: value.isInMergeQueue,
      authorAssociation: value.authorAssociation,
      baseRefName: value.baseRefName,
      mergedAt: value.mergedAt,
      updatedAt: value.updatedAt,
      body: value.body,
      reviews: { totalCount: reviewCount },
      comments,
      timelineItems,
      reviewRequests: { totalCount: reviewRequestCount, nodes: reviewRequests },
    };
  }
  throw new Error(`QUERY_PULL_REQUEST exceeded the pagination safety limit for PR #${pullRequest.number}.`);
}

function projectFromData(data, board, queryName) {
  const owner = data?.repositoryOwner;
  if (!owner) throw new Error(`${queryName} could not find GitHub owner "${board.owner}".`);
  if (!owner.projectV2) throw new Error(`${queryName} could not find project board #${board.number} under owner "${board.owner}".`);
  return owner.projectV2;
}

function boardIdentity(board) {
  return `${board.owner}:${board.number}`;
}

function fieldValue(value) {
  if (Object.hasOwn(value || {}, "number")) return typeof value.number === "number" ? value.number : null;
  if (Object.hasOwn(value || {}, "text")) return typeof value.text === "string" ? value.text : null;
  if (Object.hasOwn(value || {}, "name")) return typeof value.name === "string" ? value.name : null;
  return null;
}

async function readBoard(run, board, rememberedFieldIds = {}) {
  if (!board?.owner || !Number.isInteger(board.number) || !board.fields)
    throw new Error("Project board needs an owner, project number, and fields configuration.");
  const repo = `${board.owner}/project-placeholder`;
  const identity = boardIdentity(board);
  const values = [];
  const fields = [];
  let after = null;
  let project = null;
  for (let page = 0; page < 10000; page++) {
    const data = await request(run, "QUERY_PROJECT_ITEMS", QUERY_PROJECT_ITEMS, { number: board.number, after }, repo);
    project = projectFromData(data, board, "QUERY_PROJECT_ITEMS");
    if (!Array.isArray(project.items?.nodes) || !project.items?.pageInfo)
      throw new Error("QUERY_PROJECT_ITEMS returned an invalid items connection.");
    values.push(...project.items.nodes);
    if (fields.length === 0) fields.push(...(project.fields?.nodes || []));
    if (project.items.pageInfo.hasNextPage) {
      const next = project.items.pageInfo.endCursor;
      if (!next || next === after) throw new Error("QUERY_PROJECT_ITEMS could not advance its items cursor.");
      after = next;
    } else break;
    if (page === 9999) throw new Error("QUERY_PROJECT_ITEMS exceeded the pagination safety limit.");
  }
  let fieldsAfter = project?.fields?.pageInfo?.hasNextPage ? project.fields.pageInfo.endCursor : null;
  for (let page = 0; fieldsAfter && page < 10000; page++) {
    const data = await request(run, "QUERY_PROJECT_FIELDS", QUERY_PROJECT_FIELDS, { number: board.number, after: fieldsAfter }, repo);
    const connection = projectFromData(data, board, "QUERY_PROJECT_FIELDS").fields;
    if (!connection || !connection.pageInfo) throw new Error("QUERY_PROJECT_FIELDS returned an invalid fields connection.");
    fields.push(...(connection.nodes || []));
    const next = connection.pageInfo.hasNextPage ? connection.pageInfo.endCursor : null;
    if (connection.pageInfo.hasNextPage && (!next || next === fieldsAfter)) throw new Error("QUERY_PROJECT_FIELDS could not advance its fields cursor.");
    fieldsAfter = next;
  }
  const definitions = fields.filter((field) => field?.id && field?.name);
  const fieldById = new Map(definitions.map((field) => [field.id, field]));
  const configured = Object.entries(board.fields).flatMap(([role, nameOrNames]) =>
    role === "extra" ? (nameOrNames || []).map((name) => [`extra:${name}`, name]) : nameOrNames ? [[role, nameOrNames]] : []);
  const resolved = {};
  const rememberedIds = {};
  const fieldProblems = [];
  for (const [role, name] of configured) {
    const remembered = rememberedFieldIds?.[role];
    const rememberedField = remembered ? fieldById.get(remembered) : null;
    if (rememberedField && rememberedField.name !== name) {
      rememberedIds[role] = remembered;
      fieldProblems.push({ code: "BOARD_FIELD_RENAMED", role, board: identity, ref: `board field ${name}`, message: `The configured board field ${name} was renamed to ${rememberedField.name}.` });
      continue;
    }
    const field = rememberedField || definitions.find((candidate) => candidate.name === name);
    if (!field) {
      fieldProblems.push({ code: "BOARD_FIELD_MISSING", role, board: identity, ref: `board field ${name}`, message: `The configured board field ${name} does not exist.` });
      continue;
    }
    resolved[role] = field.id;
  }
  const fieldIds = { ...resolved, ...rememberedIds };
  const boardByIssue = {};
  for (const item of values) {
    if (!Number.isInteger(item.content?.number)) continue;
    const itemValues = [...(item.fieldValues?.nodes || [])];
    let itemAfter = item.fieldValues?.pageInfo?.hasNextPage ? item.fieldValues.pageInfo.endCursor : null;
    for (let page = 0; itemAfter && page < 10000; page++) {
      const data = await request(run, "QUERY_PROJECT_ITEM_FIELDS", QUERY_PROJECT_ITEM_FIELDS, { id: item.id, after: itemAfter }, repo);
      const connection = data?.node?.fieldValues;
      if (!connection || !connection.pageInfo) throw new Error("QUERY_PROJECT_ITEM_FIELDS returned an invalid fieldValues connection.");
      itemValues.push(...(connection.nodes || []));
      const next = connection.pageInfo.hasNextPage ? connection.pageInfo.endCursor : null;
      if (connection.pageInfo.hasNextPage && (!next || next === itemAfter)) throw new Error("QUERY_PROJECT_ITEM_FIELDS could not advance its fieldValues cursor.");
      itemAfter = next;
    }
    const byFieldId = new Map(itemValues.filter((value) => value.field?.id).map((value) => [value.field.id, value]));
    const result = {};
    for (const role of ["lane", "dispatch", "waitingOn", "priority"]) {
      const id = resolved[role];
      if (id && byFieldId.has(id)) result[role] = fieldValue(byFieldId.get(id));
    }
    const extra = [];
    for (const name of board.fields.extra || []) {
      const id = resolved[`extra:${name}`];
      if (!id || !byFieldId.has(id)) continue;
      const value = fieldValue(byFieldId.get(id));
      if (value !== null && value !== "") extra.push({ name, value });
    }
    result.boardFields = extra;
    boardByIssue[item.content.number] = result;
  }
  return { fieldIds, fieldProblems, boardByIssue, identity };
}

async function readProjectBoards(run, config, rememberedFieldIds = {}) {
  const laneConfig = config.lanes?.source === "project_field"
    ? { owner: config.lanes.owner, number: config.lanes.number, fields: { lane: config.lanes.field } }
    : null;
  const configuredBoard = config.projectBoard || null;
  const boards = [];
  if (configuredBoard) {
    const fields = { ...(configuredBoard.fields || {}) };
    if (!fields.lane && laneConfig && laneConfig.owner === configuredBoard.owner && laneConfig.number === configuredBoard.number)
      fields.lane = laneConfig.fields.lane;
    boards.push({ ...configuredBoard, fields });
    if (laneConfig && (laneConfig.owner !== configuredBoard.owner || laneConfig.number !== configuredBoard.number)) boards.push(laneConfig);
  } else if (laneConfig) boards.push(laneConfig);
  const boardByIssue = {};
  const boardFieldIds = {};
  const boardFieldProblems = [];
  const lanesByIssue = {};
  let primaryBoard = null;
  for (const [index, board] of boards.entries()) {
    const identity = boardIdentity(board);
    const result = await readBoard(run, board, rememberedFieldIds?.[identity] || (index === 0 ? rememberedFieldIds : {}));
    boardFieldIds[identity] = result.fieldIds;
    boardFieldProblems.push(...result.fieldProblems);
    for (const [number, record] of Object.entries(result.boardByIssue)) {
      boardByIssue[number] = { ...(boardByIssue[number] || {}), ...record, boardFields: [...(boardByIssue[number]?.boardFields || []), ...(record.boardFields || [])] };
      if (typeof record.lane === "string" && record.lane.trim()) lanesByIssue[number] = record.lane.trim();
    }
    if (index === 0) primaryBoard = { owner: board.owner, number: board.number, fieldIds: result.fieldIds };
  }
  return { boardByIssue, boardFieldIds, boardFieldProblems, lanesByIssue, primaryBoard };
}

export async function readProject(config, run, options = {}) {
  if (typeof run !== "function") throw new TypeError("readProject requires an injected gh run function.");
  if (!config?.repo) throw new Error("Project configuration needs repo OWNER/REPOSITORY.");
  const labelNames = readyRoomLabelNames(config);
  const roots = await readTopConnection(run, "QUERY_REPOSITORY_ISSUES", QUERY_REPOSITORY_ISSUES,
    ["repository", "issues"], { labels: Object.values(labelNames) }, config.repo);
  const issuesByNumber = new Map();
  const visited = new Set();
  const expanded = new Set();
  const pending = [
    ...roots.map((issue) => ({ number: issue.number, tree: false })),
    ...(options.includeTreeRoots || []).map((number) => ({ number, tree: true, optionalRoot: true })),
  ];
  const missingIssues = [];
  for (let index = 0; index < pending.length; index++) {
    const task = pending[index];
    let issue = issuesByNumber.get(task.number);
    if (!visited.has(task.number)) {
      try { issue = await readIssue(run, task, config.repo); }
      catch (error) {
        if (task.optionalRoot && error.code === "GITHUB_ISSUE_NOT_FOUND") {
          missingIssues.push(Number(task.number));
          continue;
        }
        throw error;
      }
      visited.add(task.number);
      issuesByNumber.set(task.number, issue);
    }
    if ((task.tree || issue.labels.includes(labelNames.milestone)) && !expanded.has(task.number)) {
      expanded.add(task.number);
      for (const number of issue.subIssues) pending.push({ number, tree: true });
    }
  }
  const detailedIssues = [...issuesByNumber.values()];
  const pullRequestNumbers = new Set();
  for (const issue of detailedIssues) {
    for (const number of issue.crossReferences) pullRequestNumbers.add(number);
    for (const match of String(issue.body || "").matchAll(/\(blocked by PR #(\d+) on [^)]+\)/g))
      pullRequestNumbers.add(Number(match[1]));
  }
  const detailedPullRequests = [];
  for (const number of pullRequestNumbers)
    detailedPullRequests.push(await readPullRequest(run, { number }, config.repo));
  const board = await readProjectBoards(run, config, options.boardFieldIds || {});
  const requested = new Set((options.includeIssueNumbers || []).map(Number).filter((number) => Number.isSafeInteger(number) && number > 0));
  if (options.includeBoardIssues) for (const number of Object.keys(board.boardByIssue)) requested.add(Number(number));
  for (const number of requested) {
    if (issuesByNumber.has(number) || missingIssues.includes(number)) continue;
    try {
      const issue = await readIssueRecord(run, number, config.repo);
      issuesByNumber.set(number, issue);
      detailedIssues.push(issue);
    } catch (error) {
      if (error.code === "GITHUB_ISSUE_NOT_FOUND") missingIssues.push(number);
      else throw error;
    }
  }
  return { issues: detailedIssues, pullRequests: detailedPullRequests, missingIssues, ...board, asks: [] };
}

export function readFailureDetails(error) {
  const message = String(error?.message || error || "GitHub read failed.");
  const query = message.match(/\b(QUERY_[A-Z_]+)\b/)?.[1] || "UNKNOWN_READ";
  let source = "local read";
  if (["QUERY_REPOSITORY_ISSUES", "QUERY_ISSUE"].includes(query)) source = "issues";
  else if (query === "QUERY_PULL_REQUEST") source = "pull requests";
  else if (query.startsWith("QUERY_PROJECT_")) source = "board";
  return { source, query, message };
}
