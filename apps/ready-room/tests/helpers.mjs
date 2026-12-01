import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const TEST_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const FIXTURES = path.join(TEST_ROOT, "tests/fixtures");
export const rawFixture = () => JSON.parse(fs.readFileSync(path.join(FIXTURES, "trailhead.raw.json"), "utf8"));
export const configFixture = () => JSON.parse(fs.readFileSync(path.join(FIXTURES, "trailhead.config.json"), "utf8"));
export const snapshotFixture = () => JSON.parse(fs.readFileSync(path.join(FIXTURES, "trailhead.snapshot.json"), "utf8"));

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
    values[key] = parts.join("=");
  }
  return values;
}

export function fixtureResponse(raw, args, size = 100) {
  const queryArgument = args.find((argument) => argument.startsWith("query="));
  const operation = queryArgument?.match(/query\s+(\w+)/)?.[1];
  const vars = argsMap(args);
  const findIssue = (number) => raw.issues.find((issue) => issue.number === Number(number));
  const findPr = (number) => raw.pullRequests.find((pr) => pr.number === Number(number));
  const connection = (items, cursor) => page(items, vars[cursor] ?? null, size);
  switch (operation) {
    case "ReadyRoomRepositoryIssues":
      return { data: { repository: { issues: connection(raw.issues, "after") } } };
    case "ReadyRoomIssueDetails": {
      const issue = findIssue(vars.number);
      const data = {
        labels: (issue.labels || []).map((name) => ({ name })),
        subIssues: (issue.subIssues || []).map((number) => ({ number })),
        blockedBy: issue.blockedBy || [], blocking: issue.blocking || [],
        comments: issue.comments || [],
        timelineItems: (issue.crossReferences || []).map((number) => ({ source: { number } })),
      };
      const names = ["labels", "subIssues", "blockedBy", "blocking", "comments", "timelineItems"];
      const result = Object.fromEntries(names.map((name) => [name, connection(data[name], `${name}After`)]));
      return { data: { repository: { issue: result } } };
    }
    case "ReadyRoomRepositoryPullRequests": {
      const nodes = raw.pullRequests.map(({ comments, timelineItems, reviewRequests, ...pr }) => pr);
      return { data: { repository: { pullRequests: connection(nodes, "after") } } };
    }
    case "ReadyRoomPullRequestDetails": {
      const pr = findPr(vars.number);
      return { data: { repository: { pullRequest: {
        comments: connection(pr.comments || [], "commentsAfter"),
        reviewRequests: { ...connection(pr.reviewRequests?.nodes || [], "reviewRequestsAfter"), totalCount: pr.reviewRequests?.totalCount || 0 },
        timelineItems: connection(pr.timelineItems || [], "timelineAfter"),
      } } } };
    }
    case "ReadyRoomProjectItems": {
      const items = Object.entries(raw.lanesByIssue || {}).map(([number, lane]) => ({
        id: `project-item-${number}`,
        content: { number: Number(number) },
        fieldValues: page([{ name: lane, field: { name: "Lane" } }], null, size),
      }));
      return { data: { organization: { projectV2: { items: connection(items, "after") } } } };
    }
    case "ReadyRoomProjectItemFields": {
      const number = Number(String(vars.id).replace("project-item-", ""));
      const lane = raw.lanesByIssue?.[number];
      return { data: { node: { fieldValues: page(lane ? [{ name: lane, field: { name: "Lane" } }] : [], vars.after, size) } } };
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
