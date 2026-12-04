import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const TEST_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const FIXTURES = path.join(TEST_ROOT, "tests/fixtures");
export const rawFixture = () => JSON.parse(fs.readFileSync(path.join(FIXTURES, "trailhead.raw.json"), "utf8"));
export const configFixture = () => JSON.parse(fs.readFileSync(path.join(FIXTURES, "trailhead.config.json"), "utf8"));
export const snapshotFixture = () => JSON.parse(fs.readFileSync(path.join(FIXTURES, "trailhead.snapshot.json"), "utf8"));

export function blockedWorkstreamRoadmap() {
  const raw = rawFixture();
  const milestoneItems = new Map([[1, 18], [2, 19], [3, 21], [4, 24], [6, 39]]);
  const keep = new Set([...milestoneItems.keys(), ...milestoneItems.values()]);
  raw.issues = raw.issues.filter((issue) => keep.has(issue.number));
  raw.pullRequests = [];
  raw.asks = [];
  raw.lanesByIssue = {};
  const byNumber = new Map(raw.issues.map((issue) => [issue.number, issue]));
  for (const [number, item] of milestoneItems) {
    const milestone = byNumber.get(number);
    const name = number === 6 ? "Trailhead workstream W" : `Trailhead gate ${String.fromCharCode(64 + number)}`;
    milestone.title = name;
    milestone.body = [
      "## Done means",
      "The Trailhead sample is ready.",
      "",
      "## Belongs here",
      "Work needed for the Trailhead sample.",
      "",
      "## Does not belong",
      "Work outside the Trailhead sample.",
      "",
      "## Lane",
      "Release path",
    ].join("\n");
    milestone.subIssues = [item];
    milestone.blockedBy = number === 1 ? [] : [{ number: number === 6 ? 4 : number - 1, state: "OPEN" }];
    byNumber.get(item).parent = { number };
  }
  return raw;
}

function page(items, after, size) {
  const start = after === null || after === undefined ? 0 : Number(after);
  const nodes = items.slice(start, start + size);
  const end = start + nodes.length;
  return { nodes, pageInfo: { hasNextPage: end < items.length, endCursor: end < items.length ? String(end) : null } };
}

function argsMap(args) {
  const values = {};
  for (let i = 0; i < args.length; i++) if (args[i] === "-F") {
    const [key, ...parts] = args[++i].split("=");
    const value = parts.join("=");
    if (key.endsWith("[]")) {
      const name = key.slice(0, -2);
      values[name] ||= [];
      values[name].push(value);
    } else values[key] = value;
  }
  return values;
}

function declaredVariables(query) {
  const declaration = query.match(/\bquery\s+\w+\s*\(([^)]*)\)/s)?.[1] || "";
  return new Set([...declaration.matchAll(/\$(\w+)\s*:/g)].map((match) => match[1]));
}

function paginationVariable(query, field) {
  const argumentsText = query.match(new RegExp(`\\b${field}\\s*\\(([^)]*)\\)`, "s"))?.[1] || "";
  return argumentsText.match(/\bafter\s*:\s*\$(\w+)/)?.[1] || null;
}

function assertRoadmapQueryScope(query) {
  if (/\bpullRequests\s*\(/.test(query))
    throw new Error("Fake GitHub rejects repository.pullRequests queries.");
  const issues = query.match(/\bissues\s*\(([^)]*)\)/s);
  if (issues && !/\blabels\s*:/.test(issues[1]))
    throw new Error("Fake GitHub requires a labels filter on repository.issues queries.");
}

export function fixtureResponse(raw, args, size = 100) {
  const queryArgument = args.find((argument) => argument.startsWith("query="));
  const query = queryArgument?.slice("query=".length) || "";
  assertRoadmapQueryScope(query);
  const operation = queryArgument?.match(/query\s+(\w+)/)?.[1];
  const declared = declaredVariables(query);
  const provided = argsMap(args);
  const vars = Object.fromEntries(Object.entries(provided).filter(([name]) => declared.has(name)));
  for (const match of query.matchAll(/\bafter\s*:\s*\$(\w+)/g)) {
    if (!declared.has(match[1])) throw new Error(`Fake GitHub query uses undeclared pagination variable ${match[1]}.`);
  }
  const findIssue = (number) => raw.issues.find((issue) => issue.number === Number(number));
  const findPr = (number) => raw.pullRequests.find((pr) => pr.number === Number(number));
  const connection = (items, cursor) => page(items, cursor ? vars[cursor] ?? null : null, size);
  const hasBoardMap = raw.projectBoards && typeof raw.projectBoards === "object";
  const ownerBoards = Object.entries(raw.projectBoards || {}).filter(([key]) => key.startsWith(`${vars.owner}:`));
  const board = raw.projectBoards?.[`${vars.owner}:${vars.number}`] || (hasBoardMap ? null : raw.projectBoard) || (!hasBoardMap ? {
    ownerType: "organization",
    fields: Object.keys(raw.lanesByIssue || {}).length ? [{ id: "project-field-lane", name: "Lane", type: "text" }] : [],
    items: Object.entries(raw.lanesByIssue || {}).map(([number, lane]) => ({ number: Number(number), values: { Lane: lane } })),
  } : null);
  const ownerExists = hasBoardMap ? ownerBoards.length > 0 || Object.hasOwn(raw.projectOwners || {}, vars.owner) : true;
  const ownerType = raw.projectOwners?.[vars.owner] || ownerBoards[0]?.[1]?.ownerType || board?.ownerType || raw.projectBoard?.ownerType || "organization";
  const boardFields = (board?.fields || []).map((field, index) => ({ id: field.id || `project-field-${index}`, name: field.name }));
  const boardItems = (board?.items || []).map((entry) => {
    const number = Number(entry.number ?? entry.issueNumber);
    const itemValues = Object.entries(entry.values || {}).flatMap(([name, value]) => {
      const field = boardFields.find((candidate) => candidate.name === name);
      if (!field || value === null || value === undefined || value === "") return [];
      const definition = (board.fields || []).find((candidate) => candidate.name === name) || {};
      const base = { field: { id: field.id, name: field.name } };
      if (definition.type === "number" || typeof value === "number") return [{ ...base, number: Number(value) }];
      if (definition.type === "single_select") return [{ ...base, name: String(value) }];
      return [{ ...base, text: String(value) }];
    });
    return { id: `project-item-${number}`, content: { number }, fieldValues: connection(itemValues, paginationVariable(query, "fieldValues")) };
  });
  const boardProject = {
    fields: connection(boardFields, paginationVariable(query, "fields")),
    items: connection(boardItems, paginationVariable(query, "items")),
  };
  const legacyOrganizationLookup = /\borganization\s*\(\s*login\s*:\s*\$owner\s*\)/.test(query);
  const legacyUserLookup = /\buser\s*\(\s*login\s*:\s*\$owner\s*\)/.test(query);
  if (legacyOrganizationLookup && ownerType !== "organization")
    throw new Error(`Could not resolve to an Organization with the login of '${vars.owner}'.`);
  if (legacyUserLookup && ownerType !== "user")
    throw new Error(`Could not resolve to a User with the login of '${vars.owner}'.`);
  if ((operation === "ReadyRoomProjectItems" || operation === "ReadyRoomProjectFields") && (legacyOrganizationLookup || legacyUserLookup))
    throw new Error("Fake GitHub requires Project V2 boards to be queried through repositoryOwner.");
  const boardRoot = {
    repositoryOwner: ownerExists
      ? { __typename: ownerType === "user" ? "User" : "Organization", projectV2: board ? boardProject : null }
      : null,
  };
  switch (operation) {
    case "ReadyRoomRepositoryIssues":
      return { data: { repository: { issues: connection(raw.issues
        .filter((issue) => (issue.labels || []).some((name) => vars.labels.includes(typeof name === "string" ? name : name.name)))
        .map((issue) => ({ number: issue.number })), paginationVariable(query, "issues")) } } };
    case "ReadyRoomIssue": {
      const issue = findIssue(vars.number);
      if (!issue) throw new Error(`Could not resolve to an Issue with the number of ${vars.number}.`);
      const data = {
        labels: (issue.labels || []).map((name) => ({ name })),
        subIssues: (issue.subIssues || []).map((number) => ({ number })),
        blockedBy: (issue.blockedBy || []).map((blocker) => {
          const target = findIssue(blocker.number);
          return { ...blocker, title: blocker.title || target?.title || `Issue #${blocker.number}`, url: blocker.url || target?.url || `https://github.com/example-org/trailhead/issues/${blocker.number}` };
        }),
        blocking: issue.blocking || [],
        comments: issue.comments || [],
        timelineItems: (issue.crossReferences || []).map((number) => ({ source: { number } })),
      };
      const names = ["labels", "subIssues", "blockedBy", "blocking", "comments", "timelineItems"];
      const result = Object.fromEntries(names.map((name) => [name, connection(data[name], paginationVariable(query, name))]));
      return { data: { repository: { issue: { ...issue, ...result } } } };
    }
    case "ReadyRoomPullRequest": {
      const pr = findPr(vars.number);
      if (!pr) return { data: { repository: { pullRequest: null } } };
      const reviewCount = pr.reviews?.totalCount || 0;
      const reviewNodes = pr.reviews?.nodes || Array.from({ length: reviewCount }, (_, index) => ({ id: `review-${pr.number}-${index}` }));
      return { data: { repository: { pullRequest: {
        ...Object.fromEntries(Object.entries(pr).filter(([key]) => !["comments", "timelineItems", "reviewRequests"].includes(key))),
        reviews: { ...connection(reviewNodes, paginationVariable(query, "reviews")), totalCount: reviewCount },
        comments: connection(pr.comments || [], paginationVariable(query, "comments")),
        reviewRequests: { ...connection(pr.reviewRequests?.nodes || [], paginationVariable(query, "reviewRequests")), totalCount: pr.reviewRequests?.totalCount || 0 },
        timelineItems: connection(pr.timelineItems || [], paginationVariable(query, "timelineItems")),
      } } } };
    }
    case "ReadyRoomProjectItems": {
      return { data: boardRoot };
    }
    case "ReadyRoomProjectFields": {
      return { data: boardRoot };
    }
    case "ReadyRoomProjectItemFields": {
      const number = Number(String(vars.id).replace("project-item-", ""));
      const entry = (board?.items || []).find((candidate) => Number(candidate.number ?? candidate.issueNumber) === number);
      const values = Object.entries(entry?.values || {}).flatMap(([name, value]) => {
        const field = boardFields.find((candidate) => candidate.name === name);
        if (!field || value === null || value === undefined || value === "") return [];
        const definition = (board.fields || []).find((candidate) => candidate.name === name) || {};
        const base = { field: { id: field.id, name: field.name } };
        if (definition.type === "number" || typeof value === "number") return [{ ...base, number: Number(value) }];
        if (definition.type === "single_select") return [{ ...base, name: String(value) }];
        return [{ ...base, text: String(value) }];
      });
      return { data: { node: { fieldValues: connection(values, paginationVariable(query, "fieldValues")) } } };
    }
    default:
      throw new Error(`Fake GitHub does not recognize operation ${operation || "<missing>"}.`);
  }
}

export function fakeGhRun(raw, size = 100, calls = []) {
  return async (command, args) => {
    if (command !== "gh") throw new Error(`Unexpected external command ${command}.`);
    calls.push({ command, args });
    return JSON.stringify(fixtureResponse(raw, args, size));
  };
}
