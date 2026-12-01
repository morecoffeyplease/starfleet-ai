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
  organization(login: $owner) {
    projectV2(number: $number) {
      items(first: 100, after: $after) {
        nodes {
          id
          content { ... on Issue { number } }
          fieldValues(first: 100) {
            nodes {
              ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2SingleSelectField { name } } }
              ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2Field { name } } }
            }
            pageInfo { hasNextPage endCursor }
          }
        }
        pageInfo { hasNextPage endCursor }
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
          ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2SingleSelectField { name } } }
          ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2Field { name } } }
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
    throw new Error(`${queryName} failed: ${String(detail).trim()}`);
  }
  if (result?.status !== undefined && result.status !== 0)
    throw new Error(`${queryName} failed: ${String(result.stderr || "gh exited unsuccessfully").trim()}`);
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
    for (const key of keys) variables[`${key}After`] = cursors[key];
    const data = await request(run, "QUERY_ISSUE", QUERY_ISSUE, variables, repo);
    const value = data?.repository?.issue;
    if (!value) throw new Error(`QUERY_ISSUE returned no issue #${issue.number}.`);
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

async function readProjectLanes(run, lanes) {
  if (lanes?.source === "none") return {};
  if (lanes?.source !== "project_field" || !lanes.owner || !Number.isInteger(lanes.number) || !lanes.field)
    throw new Error("Lane source needs owner, project number, and field when source is project_field.");
  // GitHub's project field value shape is still an integration assumption; failures name the query for correction.
  const items = await readTopConnection(run, "QUERY_PROJECT_ITEMS", QUERY_PROJECT_ITEMS,
    ["organization", "projectV2", "items"], { number: lanes.number }, `${lanes.owner}/project-placeholder`);
  const laneByIssue = {};
  for (const item of items) {
    if (!Number.isInteger(item.content?.number)) continue;
    const values = [...(item.fieldValues?.nodes || [])];
    let after = item.fieldValues?.pageInfo?.hasNextPage ? item.fieldValues.pageInfo.endCursor : null;
    for (let page = 0; after && page < 10000; page++) {
      const data = await request(run, "QUERY_PROJECT_ITEM_FIELDS", QUERY_PROJECT_ITEM_FIELDS, { id: item.id, after }, `${lanes.owner}/project-placeholder`);
      const connection = data?.node?.fieldValues;
      if (!connection || !connection.pageInfo) throw new Error("QUERY_PROJECT_ITEM_FIELDS returned an invalid fieldValues connection.");
      values.push(...(connection.nodes || []));
      const next = connection.pageInfo.hasNextPage ? connection.pageInfo.endCursor : null;
      if (connection.pageInfo.hasNextPage && (!next || next === after)) throw new Error("QUERY_PROJECT_ITEM_FIELDS could not advance its fieldValues cursor.");
      after = next;
    }
    const field = values.find((value) => value.field?.name === lanes.field);
    const lane = field?.name ?? field?.text;
    if (typeof lane === "string" && lane.trim()) laneByIssue[item.content.number] = lane.trim();
  }
  return laneByIssue;
}

export async function readProject(config, run) {
  if (typeof run !== "function") throw new TypeError("readProject requires an injected gh run function.");
  if (!config?.repo) throw new Error("Project configuration needs repo OWNER/REPOSITORY.");
  const labelNames = readyRoomLabelNames(config);
  const roots = await readTopConnection(run, "QUERY_REPOSITORY_ISSUES", QUERY_REPOSITORY_ISSUES,
    ["repository", "issues"], { labels: Object.values(labelNames) }, config.repo);
  const issuesByNumber = new Map();
  const visited = new Set();
  const expanded = new Set();
  const pending = roots.map((issue) => ({ number: issue.number, tree: false }));
  for (let index = 0; index < pending.length; index++) {
    const task = pending[index];
    let issue = issuesByNumber.get(task.number);
    if (!visited.has(task.number)) {
      issue = await readIssue(run, task, config.repo);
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
  const lanesByIssue = await readProjectLanes(run, config.lanes);
  return { issues: detailedIssues, pullRequests: detailedPullRequests, lanesByIssue, asks: [] };
}
