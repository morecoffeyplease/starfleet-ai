#!/usr/bin/env node
import fs from "node:fs";
import { assertValidGraphQL } from "./graphql-validation.mjs";

const stateFile = process.env.BACKLOG_FAKE_STATE;
if (!stateFile) { console.error("BACKLOG_FAKE_STATE is required."); process.exit(2); }
const args = process.argv.slice(2);
if (args[0] === "--version") { process.stdout.write("gh version 2.62.0\n"); process.exit(0); }
const state = JSON.parse(fs.readFileSync(stateFile, "utf8"));
const writeState = () => fs.writeFileSync(stateFile, JSON.stringify(state, null, 2));
const input = args.includes("--input") ? JSON.parse(fs.readFileSync(0, "utf8")) : {};
const query = input.query || "";
const variables = input.variables || {};
if (args[0] === "api" && args[1] === "graphql") assertValidGraphQL(query, "fake gh", variables);
const op = (query.match(/(?:query|mutation)\s+(\w+)/) || [])[1] || "";
state.calls ||= [];
state.calls.push({ op: op || "REST", args, variables });
const page = (rows, after) => {
  if (!/\$after\s*:\s*String/.test(query)) throw new Error("Fake rejected pagination: query did not declare $after.");
  const offset = after ? Number(String(after).replace("cursor:", "")) : 0;
  const limit = state.pageSize || 100;
  const nodes = rows.slice(offset, offset + limit);
  const next = offset + nodes.length;
  return { nodes, pageInfo: { hasNextPage: next < rows.length, endCursor: next < rows.length ? `cursor:${next}` : null } };
};
const fields = () => state.project.fields.nodes;
const fieldById = (id) => fields().find((field) => field.id === id);
const itemById = (id) => state.project.items.find((item) => item.id === id);
const repoIssues = (owner, name) => state.repositories[`${owner}/${name}`] || [];
const asIssue = (issue) => ({
  ...issue,
  state: issue.state || "OPEN",
  labels: { nodes: (issue.labels || []).map((name) => ({ name })), pageInfo: { hasNextPage: Boolean(issue.labelsIncomplete), endCursor: null } },
  subIssues: { nodes: (issue.subIssues || []).map((number) => ({ number })), pageInfo: { hasNextPage: false, endCursor: null } },
  blockedBy: { nodes: issue.blockedBy || [], pageInfo: { hasNextPage: Boolean(issue.blockedByIncomplete), endCursor: null } },
});
const itemNode = (item) => ({
  id: item.id,
  content: { __typename: "Issue", ...asIssue(item.issue), repository: { nameWithOwner: item.issue.repo } },
  fieldValues: { nodes: Object.entries(item.fields || {}).flatMap(([name, value]) => {
    if (value === null || value === undefined) return [];
    const field = fields().find((row) => row.name === name);
    if (!field) return [];
    if (field.options) {
      const option = item.optionIds?.[name] ? field.options.find((row) => row.id === item.optionIds[name]) : field.options.find((row) => row.name === value);
      return option ? [{ __typename: "ProjectV2ItemFieldSingleSelectValue", field: { name, id: field.id }, optionId: option.id, name: value }] : [];
    }
    if (field.dataType === "NUMBER") return [{ __typename: "ProjectV2ItemFieldNumberValue", field: { name, id: field.id }, number: value }];
    return [{ __typename: "ProjectV2ItemFieldTextValue", field: { name, id: field.id }, text: value }];
  }) },
});
const output = (value) => process.stdout.write(JSON.stringify({ data: value }));

if (args[0] === "api" && args[1] === "graphql") {
  let data;
  switch (op) {
    case "BacklogProject":
      data = { owner: { projectV2: { ...state.project, fields: { nodes: fields() }, views: { nodes: state.project.views || [] } } } };
      break;
    case "BacklogItems":
      data = { owner: { projectV2: { items: page(state.project.items.map(itemNode), variables.after) } } };
      break;
    case "BacklogIssue": {
      const issue = repoIssues(variables.owner, variables.name).find((row) => row.number === Number(variables.number));
      data = { repository: { issue: issue ? asIssue(issue) : null } };
      break;
    }
    case "BacklogRepositoryIssues":
      data = { repository: { issues: page(repoIssues(variables.owner, variables.name).map(asIssue), variables.after) } };
      break;
    case "BacklogSetSelect":
    case "BacklogUndoSetSelect": {
      const field = fieldById(variables.field); const item = itemById(variables.item);
      const option = field.options.find((row) => row.id === variables.option);
      if (!option) throw new Error("Unknown option id.");
      item.fields[field.name] = option.name; item.optionIds ||= {}; item.optionIds[field.name] = option.id;
      data = { updateProjectV2ItemFieldValue: { projectV2Item: { id: item.id } } }; break;
    }
    case "BacklogSetNumber":
    case "BacklogUndoSetNumber": {
      const field = fieldById(variables.field); const item = itemById(variables.item); item.fields[field.name] = Number(variables.value);
      data = { updateProjectV2ItemFieldValue: { projectV2Item: { id: item.id } } }; break;
    }
    case "BacklogSetText":
    case "BacklogUndoSetText": {
      const field = fieldById(variables.field); const item = itemById(variables.item); item.fields[field.name] = variables.value;
      data = { updateProjectV2ItemFieldValue: { projectV2Item: { id: item.id } } }; break;
    }
    case "BacklogClearField":
    case "BacklogUndoClear": {
      const field = fieldById(variables.field); const item = itemById(variables.item); delete item.fields[field.name]; if (item.optionIds) delete item.optionIds[field.name];
      data = { clearProjectV2ItemFieldValue: { projectV2Item: { id: item.id } } }; break;
    }
    case "AddBacklogItem":
    case "BacklogMigrationAdd":
    case "BacklogUndoRestore": {
      const issue = state.repositories["example-org/trailhead"].find((row) => row.id === variables.content)
        || Object.values(state.repositories).flat().find((row) => row.id === variables.content);
      if (!issue) throw new Error("Content issue not found.");
      const item = { id: issue.repo === "example-org/trailhead" ? `item-${issue.number}` : `item-${issue.repo.replaceAll("/", "-")}-${issue.number}`, issue, fields: {} };
      state.project.items.push(item); data = op === "AddBacklogItem" ? { addProjectV2ItemById: { item: { id: item.id } } } : { addProjectV2ItemById: { item: { id: item.id } } };
      break;
    }
    case "RemoveBacklogItem":
    case "BacklogDeleteForIcebox":
    case "BacklogUndoRemove": {
      state.project.items = state.project.items.filter((item) => item.id !== variables.item);
      data = { deleteProjectV2Item: { deletedItemId: variables.item } }; break;
    }
    case "UpdateMilestoneOptions":
    case "BacklogEnsureFieldOptions":
    case "BacklogUndoOptions": {
      const field = fieldById(variables.field);
      const incoming = Array.isArray(variables.options) ? variables.options : JSON.parse(variables.options);
      const normalized = incoming.map((option) => ({ id: option.id || `opt-${Math.random().toString(36).slice(2, 10)}`, name: option.name, color: option.color, description: option.description }));
      const kept = new Set(normalized.map((option) => option.id));
      for (const item of state.project.items) {
        const selectedId = item.optionIds?.[field.name] || field.options.find((option) => option.name === item.fields[field.name])?.id;
        if (selectedId && !kept.has(selectedId)) { delete item.fields[field.name]; if (item.optionIds) delete item.optionIds[field.name]; }
        else if (selectedId) {
          const renamed = normalized.find((option) => option.id === selectedId);
          if (renamed) { item.fields[field.name] = renamed.name; item.optionIds ||= {}; item.optionIds[field.name] = selectedId; }
        }
      }
      field.options = normalized;
      data = { updateProjectV2Field: { projectV2Field: { id: field.id } } }; break;
    }
    case "BacklogCreateField": {
      const inputValue = variables.input;
      const field = { id: `field-${state.project.fields.nodes.length + 1}`, name: inputValue.name, __typename: inputValue.dataType === "SINGLE_SELECT" ? "ProjectV2SingleSelectField" : "ProjectV2Field", dataType: inputValue.dataType };
      if (inputValue.singleSelectOptions) field.options = inputValue.singleSelectOptions.map((option, index) => ({ id: `new-opt-${field.id}-${index + 1}`, ...option }));
      fields().push(field); data = { createProjectV2Field: { projectV2Field: { id: field.id, name: field.name } } }; break;
    }
    case "BacklogCreateView": {
      const view = { id: `view-${state.project.views.length + 1}`, name: variables.name, layout: "TABLE_LAYOUT", filter: "" };
      state.project.views.push(view); data = { createProjectV2View: { projectV2View: view } }; break;
    }
    case "BacklogUpdateViewFilter":
    case "BacklogUndoView": {
      const view = state.project.views.find((row) => row.id === variables.view); view.filter = variables.filter;
      data = { updateProjectV2View: { projectV2View: { id: view.id } } }; break;
    }
    case "BacklogUndoDeleteField": {
      const deleted = fieldById(variables.field);
      state.project.fields.nodes = fields().filter((field) => field.id !== variables.field);
      data = { deleteProjectV2Field: { projectV2Field: deleted ? { id: deleted.id, name: deleted.name } : null } }; break;
    }
    case "BacklogUndoDeleteView": {
      const deleted = state.project.views.find((view) => view.id === variables.view);
      state.project.views = state.project.views.filter((view) => view.id !== variables.view);
      data = { deleteProjectV2View: { projectV2View: deleted || null } }; break;
    }
    default: throw new Error(`Fake gh does not implement GraphQL operation ${op}.`);
  }
  writeState(); output(data); process.exit(0);
}

if (args[0] === "api") {
  const methodIndex = args.indexOf("-X");
  const method = methodIndex >= 0 ? args[methodIndex + 1] : "GET";
  const endpoint = args.find((arg) => /^repos\//.test(arg));
  if (!endpoint) throw new Error(`Fake gh does not implement REST endpoint: ${args.join(" ")}`);
  const body = input;
  const labelMatch = endpoint.match(/^repos\/([^/]+)\/([^/]+)\/issues\/(\d+)\/labels(?:\/(.+))?$/);
  const dependencyMatch = endpoint.match(/^repos\/([^/]+)\/([^/]+)\/issues\/(\d+)\/dependencies\/blocked_by(?:\/(\d+))?$/);
  if (labelMatch) {
    const [, owner, repo, number, labelEncoded] = labelMatch;
    const issue = repoIssues(owner, repo).find((row) => row.number === Number(number));
    if (!issue) throw new Error("404 issue not found");
    if (method === "POST") issue.labels = [...new Set([...(issue.labels || []), ...(body.labels || [])])];
    if (method === "DELETE") issue.labels = (issue.labels || []).filter((value) => value !== decodeURIComponent(labelEncoded));
    for (const item of state.project.items) if (item.issue.number === issue.number && item.issue.repo === `${owner}/${repo}`) item.issue.labels = issue.labels;
    writeState(); process.stdout.write(JSON.stringify(issue.labels)); process.exit(0);
  }
  if (dependencyMatch) {
    const [, owner, repo, number, blockerId] = dependencyMatch;
    const repoRows = repoIssues(owner, repo);
    const issue = repoRows.find((row) => row.number === Number(number));
    if (method === "DELETE" && !blockerId) throw new Error("DELETE blocked_by dependencies require the blocker id in the path.");
    if (method === "POST" && blockerId) throw new Error("POST blocked_by dependencies use the collection path.");
    if (method === "DELETE" && Object.keys(body).length) throw new Error("DELETE blocked_by dependencies do not accept a request body.");
    if (method === "POST" && body.issue_id === undefined) throw new Error("POST blocked_by dependencies require issue_id in the request body.");
    const blocker = repoRows.find((row) => row.databaseId === Number(method === "DELETE" ? blockerId : body.issue_id));
    if (!issue || !blocker) throw new Error("404 dependency issue not found");
    issue.blockedBy ||= [];
    if (method === "POST" && !issue.blockedBy.some((row) => Number(row.number) === blocker.number)) issue.blockedBy.push({ number: blocker.number, title: blocker.title, state: blocker.state });
    if (method === "DELETE") issue.blockedBy = issue.blockedBy.filter((row) => Number(row.number) !== blocker.number);
    for (const item of state.project.items) if (item.issue.number === issue.number && item.issue.repo === `${owner}/${repo}`) item.issue.blockedBy = issue.blockedBy;
    writeState(); process.stdout.write("{}"); process.exit(0);
  }
  throw new Error(`Fake gh does not implement REST endpoint: ${endpoint}`);
}
throw new Error(`Fake gh does not implement: ${args.join(" ")}`);
