export const QUERY_REPOSITORY_ISSUES = `
query ReadyRoomRepositoryIssues($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(first: 100, after: $after, states: [OPEN, CLOSED]) {
      nodes { number title url state closedAt updatedAt body parent { number } }
      pageInfo { hasNextPage endCursor }
    }
  }
}`;

export const QUERY_ISSUE_DETAILS = `
query ReadyRoomIssueDetails($owner: String!, $name: String!, $number: Int!, $labelsAfter: String, $subIssuesAfter: String, $blockedByAfter: String, $blockingAfter: String, $commentsAfter: String, $timelineAfter: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      labels(first: 100, after: $labelsAfter) { nodes { name } pageInfo { hasNextPage endCursor } }
      subIssues(first: 100, after: $subIssuesAfter) { nodes { number } pageInfo { hasNextPage endCursor } }
      blockedBy(first: 100, after: $blockedByAfter) { nodes { number state } pageInfo { hasNextPage endCursor } }
      blocking(first: 100, after: $blockingAfter) { nodes { number state } pageInfo { hasNextPage endCursor } }
      comments(first: 100, after: $commentsAfter) { nodes { body createdAt } pageInfo { hasNextPage endCursor } }
      timelineItems(first: 100, after: $timelineAfter, itemTypes: [CROSS_REFERENCED_EVENT]) {
        nodes { ... on CrossReferencedEvent { source { ... on PullRequest { number } } } }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}`;

export const QUERY_REPOSITORY_PULL_REQUESTS = `
query ReadyRoomRepositoryPullRequests($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 100, after: $after, states: [OPEN, CLOSED, MERGED]) {
      nodes { number title url state isDraft isInMergeQueue baseRefName mergedAt updatedAt body reviews { totalCount } }
      pageInfo { hasNextPage endCursor }
    }
  }
}`;

export const QUERY_PULL_REQUEST_DETAILS = `
query ReadyRoomPullRequestDetails($owner: String!, $name: String!, $number: Int!, $commentsAfter: String, $timelineAfter: String, $reviewRequestsAfter: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      comments(first: 100, after: $commentsAfter) { nodes { body createdAt } pageInfo { hasNextPage endCursor } }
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
  for (const [key, value] of Object.entries(values))
    if (value !== undefined && value !== null) args.push("-F", `${key}=${value}`);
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

async function readIssueDetails(run, issue, repo) {
  const keys = ["labels", "subIssues", "blockedBy", "blocking", "comments", "timelineItems"];
  const nodes = Object.fromEntries(keys.map((key) => [key, []]));
  const cursors = Object.fromEntries(keys.map((key) => [key, null]));
  const finished = new Set();
  for (let page = 0; page < 10000; page++) {
    const variables = { number: issue.number };
    for (const key of keys) variables[`${key}After`] = cursors[key];
    const data = await request(run, "QUERY_ISSUE_DETAILS", QUERY_ISSUE_DETAILS, variables, repo);
    const value = data?.repository?.issue;
    if (!value) throw new Error(`QUERY_ISSUE_DETAILS returned no issue #${issue.number}.`);
    let more = false;
    for (const key of keys) {
      if (finished.has(key)) continue;
      const connection = value[key];
      if (!connection || !Array.isArray(connection.nodes) || !connection.pageInfo)
        throw new Error(`QUERY_ISSUE_DETAILS returned an invalid ${key} connection for issue #${issue.number}.`);
      nodes[key].push(...connection.nodes);
      if (connection.pageInfo.hasNextPage) {
        const cursor = connection.pageInfo.endCursor;
        if (!cursor || cursor === cursors[key]) throw new Error(`QUERY_ISSUE_DETAILS could not advance ${key} for issue #${issue.number}.`);
        cursors[key] = cursor;
        more = true;
      } else { cursors[key] = null; finished.add(key); }
    }
    if (!more && finished.size === keys.length) return {
      labels: nodes.labels.map((item) => item.name),
      subIssues: nodes.subIssues.map((item) => item.number),
      blockedBy: nodes.blockedBy.map((item) => ({ number: item.number, state: item.state })),
      blocking: nodes.blocking.map((item) => ({ number: item.number, state: item.state })),
      comments: nodes.comments,
      crossReferences: nodes.timelineItems.map((item) => item.source?.number).filter(Number.isInteger),
    };
  }
  throw new Error(`QUERY_ISSUE_DETAILS exceeded the pagination safety limit for issue #${issue.number}.`);
}

async function readPullRequestDetails(run, pullRequest, repo) {
  const comments = [], timelineItems = [], reviewRequests = [];
  let commentsAfter = null, timelineAfter = null, reviewRequestsAfter = null;
  let reviewRequestCount = 0;
  const keys = ["comments", "timelineItems", "reviewRequests"];
  const cursors = { comments: null, timelineItems: null, reviewRequests: null };
  const finished = new Set();
  for (let page = 0; page < 10000; page++) {
    const data = await request(run, "QUERY_PULL_REQUEST_DETAILS", QUERY_PULL_REQUEST_DETAILS,
      { number: pullRequest.number, commentsAfter, timelineAfter, reviewRequestsAfter }, repo);
    const value = data?.repository?.pullRequest;
    if (!value) throw new Error(`QUERY_PULL_REQUEST_DETAILS returned no PR #${pullRequest.number}.`);
    for (const key of keys) {
      if (finished.has(key)) continue;
      const connection = value[key];
      if (!connection || !Array.isArray(connection.nodes) || !connection.pageInfo)
        throw new Error(`QUERY_PULL_REQUEST_DETAILS returned an invalid ${key} connection for PR #${pullRequest.number}.`);
      if (key === "comments") comments.push(...connection.nodes);
      else if (key === "timelineItems") timelineItems.push(...connection.nodes);
      else { reviewRequests.push(...connection.nodes); reviewRequestCount = connection.totalCount || reviewRequestCount; }
      const next = connection.pageInfo.hasNextPage ? connection.pageInfo.endCursor : null;
      if (connection.pageInfo.hasNextPage && (!next || next === cursors[key]))
        throw new Error(`QUERY_PULL_REQUEST_DETAILS could not advance ${key} for PR #${pullRequest.number}.`);
      cursors[key] = next;
      if (key === "comments") commentsAfter = next;
      else if (key === "timelineItems") timelineAfter = next;
      else reviewRequestsAfter = next;
      if (!connection.pageInfo.hasNextPage) finished.add(key);
    }
    if (finished.size === keys.length) return { comments, timelineItems, reviewRequests: { totalCount: reviewRequestCount, nodes: reviewRequests } };
  }
  throw new Error(`QUERY_PULL_REQUEST_DETAILS exceeded the pagination safety limit for PR #${pullRequest.number}.`);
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
  const issues = await readTopConnection(run, "QUERY_REPOSITORY_ISSUES", QUERY_REPOSITORY_ISSUES,
    ["repository", "issues"], {}, config.repo);
  const detailedIssues = [];
  for (const issue of issues)
    detailedIssues.push({ ...issue, ...(await readIssueDetails(run, issue, config.repo)) });
  const pullRequests = await readTopConnection(run, "QUERY_REPOSITORY_PULL_REQUESTS", QUERY_REPOSITORY_PULL_REQUESTS,
    ["repository", "pullRequests"], {}, config.repo);
  const detailedPullRequests = [];
  for (const pullRequest of pullRequests)
    detailedPullRequests.push({ ...pullRequest, ...(await readPullRequestDetails(run, pullRequest, config.repo)) });
  const lanesByIssue = await readProjectLanes(run, config.lanes);
  return { issues: detailedIssues, pullRequests: detailedPullRequests, lanesByIssue, asks: [] };
}
