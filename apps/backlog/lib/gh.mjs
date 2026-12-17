import { spawnSync } from "node:child_process";

export class GitHub {
  constructor(config) {
    this.config = config;
    this.gh = process.env.GH_BIN || "gh";
  }

  call(args, input) {
    const command = process.env.GH_BIN_SCRIPT ? [process.env.GH_BIN_SCRIPT, ...args] : args;
    const result = spawnSync(this.gh, command, {
      input,
      encoding: "utf8",
      maxBuffer: 16 * 1024 * 1024,
      env: process.env,
    });
    if (result.error) throw new Error(`Could not run gh: ${result.error.message}`);
    if (result.status !== 0) {
      let message = (result.stderr || result.stdout || "GitHub request failed.").trim();
      message = message.replace(/(?:gh[op]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)/g, "[redacted token]");
      for (const [key, value] of Object.entries(process.env)) {
        if (value && /(?:TOKEN|SECRET|PASSWORD)/i.test(key)) message = message.replaceAll(value, "[redacted token]");
      }
      throw new Error(message);
    }
    const output = result.stdout.trim();
    if (!output) return null;
    try { return JSON.parse(output); }
    catch { return output; }
  }

  graphql(query, variables = {}) {
    const result = this.call(["api", "graphql", "--input", "-"], JSON.stringify({ query, variables }));
    if (result?.errors?.length) throw new Error(result.errors.map((error) => error.message).join("; "));
    return result?.data ?? result;
  }

  rest(path, { method = "GET", body } = {}) {
    const args = ["api", path];
    if (method !== "GET") args.push("-X", method);
    if (body !== undefined) args.push("--input", "-");
    return this.call(args, body === undefined ? undefined : JSON.stringify(body));
  }

  async project() {
    const { owner, number } = this.config.project;
    const data = this.graphql(`query BacklogProject($owner: String!, $number: Int!) {
      owner: repositoryOwner(login: $owner) {
        ... on Organization { projectV2(number: $number) { id title fields(first: 100) { nodes
          { __typename ... on ProjectV2Field { id name } ... on ProjectV2SingleSelectField { id name options { id name description color } } } }
          views(first: 100) { nodes { id name layout filter } }
        } }
        ... on User { projectV2(number: $number) { id title fields(first: 100) { nodes
          { __typename ... on ProjectV2Field { id name } ... on ProjectV2SingleSelectField { id name options { id name description color } } } }
          views(first: 100) { nodes { id name layout filter } }
        } }
      }
    }`, { owner, number });
    const project = data?.owner?.projectV2;
    if (!project) throw new Error(`Project ${owner}/${number} was not found.`);
    return project;
  }

  async projectItems() {
    const { owner, number } = this.config.project;
    let after;
    const nodes = [];
    do {
      const data = this.graphql(`query BacklogItems($owner: String!, $number: Int!, $after: String) {
        owner: repositoryOwner(login: $owner) { ... on Organization { projectV2(number: $number) { items(first: 100, after: $after) {
          nodes { id content { __typename ... on Issue { id number title url state closedAt body repository { nameWithOwner }
            parent { number repository { nameWithOwner } }
            labels(first: 100) { nodes { name } pageInfo { hasNextPage endCursor } }
            blockedBy(first: 100) { nodes { number title state url } pageInfo { hasNextPage endCursor } }
          } }
          fieldValues(first: 100) { nodes { __typename ... on ProjectV2ItemFieldSingleSelectValue { field { ... on ProjectV2FieldCommon { id name } } optionId name }
            ... on ProjectV2ItemFieldNumberValue { field { ... on ProjectV2FieldCommon { id name } } number }
            ... on ProjectV2ItemFieldTextValue { field { ... on ProjectV2FieldCommon { id name } } text }
          } }
        } pageInfo { hasNextPage endCursor } } } }
        ... on User { projectV2(number: $number) { items(first: 100, after: $after) {
          nodes { id content { __typename ... on Issue { id number title url state closedAt body repository { nameWithOwner }
            parent { number repository { nameWithOwner } }
            labels(first: 100) { nodes { name } pageInfo { hasNextPage endCursor } }
            blockedBy(first: 100) { nodes { number title state url } pageInfo { hasNextPage endCursor } }
          } }
          fieldValues(first: 100) { nodes { __typename ... on ProjectV2ItemFieldSingleSelectValue { field { ... on ProjectV2FieldCommon { id name } } optionId name }
            ... on ProjectV2ItemFieldNumberValue { field { ... on ProjectV2FieldCommon { id name } } number }
            ... on ProjectV2ItemFieldTextValue { field { ... on ProjectV2FieldCommon { id name } } text }
          } }
        } pageInfo { hasNextPage endCursor } } } }
      } }`, { owner, number, after });
      const project = data?.owner?.projectV2;
      if (!project) throw new Error(`Project ${owner}/${number} was not found.`);
      const connection = project.items;
      nodes.push(...connection.nodes);
      after = connection.pageInfo.hasNextPage ? connection.pageInfo.endCursor : null;
    } while (after);
    return nodes.map(normalizeItem).filter((item) => item.issue);
  }

  async issue(owner, repo, number) {
    const data = this.graphql(`query BacklogIssue($owner: String!, $name: String!, $number: Int!) {
      repository(owner: $owner, name: $name) { issue(number: $number) {
        id databaseId number title url state closedAt body parent { number repository { nameWithOwner } }
        labels(first: 100) { nodes { name } pageInfo { hasNextPage endCursor } }
        subIssues(first: 100) { nodes { number } pageInfo { hasNextPage endCursor } }
        blockedBy(first: 100) { nodes { number state title url } pageInfo { hasNextPage endCursor } }
      } }
    }`, { owner, name: repo, number });
    return normalizeIssue(data?.repository?.issue);
  }

  async repositoryIssues(owner, repo) {
    let after;
    const all = [];
    do {
      const data = this.graphql(`query BacklogRepositoryIssues($owner: String!, $name: String!, $after: String) {
        repository(owner: $owner, name: $name) { issues(first: 100, after: $after, states: [OPEN, CLOSED]) {
          nodes { id databaseId number title url state closedAt body parent { number }
            labels(first: 100) { nodes { name } pageInfo { hasNextPage endCursor } }
            subIssues(first: 100) { nodes { number } pageInfo { hasNextPage endCursor } }
            blockedBy(first: 100) { nodes { number state title url } pageInfo { hasNextPage endCursor } }
          } pageInfo { hasNextPage endCursor }
        } }
      }`, { owner, name: repo, after });
      const connection = data?.repository?.issues;
      if (!connection) throw new Error(`Could not read issues from ${owner}/${repo}.`);
      all.push(...connection.nodes.map(normalizeIssue));
      after = connection.pageInfo.hasNextPage ? connection.pageInfo.endCursor : null;
    } while (after);
    return all;
  }

}

export function normalizeIssue(issue) {
  if (!issue) return null;
  return {
    ...issue,
    number: Number(issue.number),
    state: String(issue.state || "OPEN").toUpperCase(),
    labels: issue.labels?.nodes?.map((label) => label.name) || issue.labels || [],
    subIssues: issue.subIssues?.nodes?.map((row) => Number(row.number)) || issue.subIssues || [],
    blockedBy: issue.blockedBy?.nodes || issue.blockedBy || [],
    blockedByComplete: !(issue.blockedBy?.pageInfo?.hasNextPage),
    labelsComplete: !(issue.labels?.pageInfo?.hasNextPage),
    subIssuesComplete: !(issue.subIssues?.pageInfo?.hasNextPage),
  };
}

export function normalizeItem(node) {
  const issue = normalizeIssue(node.content);
  if (!issue) return { id: node.id, issue: null };
  const fields = {};
  for (const value of node.fieldValues?.nodes || []) {
    const name = value.field?.name;
    if (!name) continue;
    fields[name] = value.__typename === "ProjectV2ItemFieldSingleSelectValue" ? value.name
      : value.__typename === "ProjectV2ItemFieldNumberValue" ? value.number
        : value.text;
  }
  return { id: node.id, issue, fields, blockedByComplete: issue.blockedByComplete };
}
