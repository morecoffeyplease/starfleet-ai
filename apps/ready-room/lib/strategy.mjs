import fs from "node:fs";

const METADATA_PREFIX = "<!-- ready-room-strategy-metadata: ";

function stripMetadata(text) {
  const lines = text.split(/\r?\n/);
  const metadataLine = lines.find((line) => line.startsWith(METADATA_PREFIX) && line.endsWith(" -->"));
  let metadata = {};
  if (metadataLine) {
    const encoded = metadataLine.slice(METADATA_PREFIX.length, -4);
    try { metadata = JSON.parse(encoded); }
    catch { throw new Error("The prioritization strategy metadata is invalid."); }
  }
  return { body: lines.filter((line) => line !== metadataLine).join("\n").trim(), metadata };
}

export function parseStrategyText(text) {
  const { body, metadata } = stripMetadata(String(text || ""));
  const lines = body.split(/\r?\n/);
  const headings = lines.map((line, index) => /^##\s+/.test(line) ? { line: line.trim(), index } : null).filter(Boolean);
  if (headings.length !== 2 || headings[0].line !== "## Goals in priority order" || headings[1].line !== "## Direction")
    throw new Error("Use exactly the headings ## Goals in priority order and ## Direction.");
  const goals = lines.slice(headings[0].index + 1, headings[1].index).map((line) => line.trim()).filter(Boolean);
  const ranking = goals.map((line, index) => {
    const match = line.match(/^(\d+)[.)]\s+(.+)$/);
    if (!match || Number(match[1]) !== index + 1) throw new Error("Prioritization strategy goals must be numbered in order, starting at 1.");
    return match[2].trim();
  });
  if (!ranking.length || ranking.some((lane) => !lane)) throw new Error("Add at least one lane under ## Goals in priority order.");
  if (new Set(ranking).size !== ranking.length) throw new Error("Each prioritization strategy lane must appear once.");
  const direction = lines.slice(headings[1].index + 1).join("\n").trim();
  if (!direction || /^##\s+/m.test(direction)) throw new Error("Add one direction paragraph under ## Direction.");
  return { ranking, direction, metadata };
}

export function readStrategy(file) {
  let text;
  try { text = fs.readFileSync(file, "utf8"); }
  catch (error) {
    if (error.code === "ENOENT") return null;
    throw new Error(`Could not read prioritization strategy: ${error.message}`);
  }
  const parsed = parseStrategyText(text);
  return {
    path: file,
    ranking: parsed.ranking,
    direction: parsed.direction,
    updatedAt: parsed.metadata.updatedAt || "",
    approvedBy: parsed.metadata.approvedBy || "",
  };
}

export function strategyFileContents(text, approvedBy, updatedAt) {
  const parsed = parseStrategyText(text);
  const metadata = { updatedAt, approvedBy };
  const body = [
    "## Goals in priority order",
    ...parsed.ranking.map((lane, index) => `${index + 1}. ${lane}`),
    "",
    "## Direction",
    parsed.direction,
  ].join("\n");
  return `${METADATA_PREFIX}${JSON.stringify(metadata)} -->\n\n${body}\n`;
}
