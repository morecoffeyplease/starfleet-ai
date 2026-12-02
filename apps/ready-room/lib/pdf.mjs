import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { acquireLock } from "./serve.mjs";
import { startServer } from "./server.mjs";
import { outsideGit, projectHome, projectId, readJson, stateRoot, validateConfig } from "./store.mjs";
import { clockDate, systemClock } from "./clock.mjs";

const executeFile = promisify(execFile);
const fallbackBrowsers = [
  ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "Google Chrome"],
  ["/Applications/Chromium.app/Contents/MacOS/Chromium", "Chromium"],
  ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "Microsoft Edge"],
  ["/Applications/Brave Browser.app/Contents/MacOS/Brave Browser", "Brave Browser"],
];

function fileExists(file) {
  try { return fs.statSync(file).isFile(); }
  catch { return false; }
}

function browserName(file) {
  const normalized = file.toLowerCase();
  for (const [, name] of fallbackBrowsers) {
    if (normalized.includes(name.toLowerCase())) return name;
  }
  return path.basename(file).replace(/\.exe$/i, "") || file;
}

export function resolveBrowser({ browser, env = process.env, config, exists = fileExists } = {}) {
  const configured = [
    browser,
    env.READY_ROOM_BROWSER,
    config?.pdf?.browser,
  ].filter((candidate) => typeof candidate === "string" && candidate.trim());
  for (const candidate of [...configured, ...fallbackBrowsers.map(([file]) => file)]) {
    const file = path.resolve(candidate.trim());
    if (exists(file)) return { path: file, name: browserName(file) };
  }
  return null;
}

function noBrowserMessage() {
  return "No browser found. Install Google Chrome, Chromium, Microsoft Edge, or Brave Browser, or set --browser PATH, READY_ROOM_BROWSER, or pdf.browser in the project config.";
}

function timestamp(date, timeZone) {
  if (!timeZone) {
    const parts = [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0"), String(date.getHours()).padStart(2, "0"), String(date.getMinutes()).padStart(2, "0")];
    return `${parts[0]}${parts[1]}${parts[2]}-${parts[3]}${parts[4]}`;
  }
  let formatter;
  try {
    formatter = new Intl.DateTimeFormat("en-US", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    });
  } catch {
    throw new Error("The configured project time zone is invalid.");
  }
  const values = Object.fromEntries(formatter.formatToParts(date).map(({ type, value }) => [type, value]));
  return `${values.year}${values.month}${values.day}-${values.hour}${values.minute}`;
}

function lastBrowserOutput(resultOrError) {
  const output = [resultOrError?.stderr, resultOrError?.stdout, resultOrError?.message]
    .filter((value) => typeof value === "string" && value)
    .join("\n");
  return output.slice(-500);
}

function redact(text, credential) {
  let safe = String(text ?? "");
  if (credential) safe = safe.replaceAll(credential, "[hidden]");
  return safe.replace(/([?&]key=)[^&\s"'<>]+/g, "$1[hidden]");
}

function removeFile(file) {
  if (!file) return;
  try { fs.rmSync(file, { force: true }); }
  catch {}
}

function pruneExports(directory, project) {
  const escapedProject = project.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const matching = fs.readdirSync(directory, { withFileTypes: true })
    .filter((entry) => entry.isFile() && new RegExp(`^ready-room-${escapedProject}-\\d{8}-\\d{4}\\.pdf$`).test(entry.name))
    .map((entry) => entry.name)
    .sort((left, right) => right.localeCompare(left));
  for (const oldFile of matching.slice(3)) fs.rmSync(path.join(directory, oldFile));
}

export function pdfTitleFromContents(contents) {
  const source = String(contents);
  const titleIndex = source.indexOf("/Title");
  if (titleIndex < 0) return null;
  let index = titleIndex + "/Title".length;
  while (/\s/.test(source[index] || "")) index += 1;
  if (source[index] === "(") {
    index += 1;
    let depth = 1;
    let value = "";
    while (index < source.length && depth > 0) {
      const character = source[index++];
      if (character === "\\") {
        if (index >= source.length) break;
        const escaped = source[index++];
        if (escaped === "\r" || escaped === "\n") {
          if (escaped === "\r" && source[index] === "\n") index += 1;
          continue;
        }
        if (/[0-7]/.test(escaped)) {
          let octal = escaped;
          for (let count = 0; count < 2 && /[0-7]/.test(source[index] || ""); count += 1) octal += source[index++];
          value += String.fromCharCode(Number.parseInt(octal, 8));
        } else {
          value += ({ n: "\n", r: "\r", t: "\t", b: "\b", f: "\f" })[escaped] ?? escaped;
        }
      } else if (character === "(") {
        depth += 1;
        value += character;
      } else if (character === ")") {
        depth -= 1;
        if (depth > 0) value += character;
      } else value += character;
    }
    return depth === 0 ? value : null;
  }
  if (source[index] === "<") {
    const end = source.indexOf(">", index + 1);
    if (end < 0) return null;
    const hex = source.slice(index + 1, end).replace(/\s/g, "");
    if (!/^FEFF[0-9A-Fa-f]*$/i.test(hex) || hex.length % 4 !== 0) return null;
    const bytes = Buffer.from(hex.slice(4).match(/.{4}/g)?.map((unit) => unit.slice(2) + unit.slice(0, 2)).join("") || "", "hex");
    return bytes.toString("utf16le");
  }
  return null;
}

export function readPdfTitle(file) {
  try { return pdfTitleFromContents(fs.readFileSync(file, "latin1")); }
  catch { return null; }
}

async function runBrowser(file, args, options) {
  return executeFile(file, args, { ...options, shell: false });
}

export async function pdfCommand(flags = {}, dependencies = {}) {
  if (!flags.project) throw new Error("Use pdf --project NAME [--out FILE] [--browser PATH] [--json].");
  const root = stateRoot(flags, dependencies.env || process.env);
  const stateDirectory = projectHome(root, flags.project);
  outsideGit(stateDirectory);
  const config = readJson(path.join(stateDirectory, "config.json"));
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const validation = validateConfig(config);
  if (!validation.valid) throw new Error(validation.message);
  const snapshotFile = path.join(stateDirectory, "snapshot.json");
  const snapshot = readJson(snapshotFile);
  if (!snapshot) throw new Error(`No saved snapshot for project ${flags.project}. Run ready-room snapshot --project ${flags.project}.`);

  const browser = resolveBrowser({
    browser: flags.browser,
    env: dependencies.env || process.env,
    config,
    exists: dependencies.browserExists || fileExists,
  });
  if (!browser) throw new Error(noBrowserMessage());

  const project = projectId(flags.project);
  const isDefault = !flags.out;
  const outputDirectory = isDefault ? path.join(stateDirectory, "exports") : path.dirname(path.resolve(flags.out));
  const outputPath = isDefault
    ? path.join(outputDirectory, `ready-room-${project}-${timestamp(clockDate(dependencies.now || systemClock), config.timeZone)}.pdf`)
    : path.resolve(flags.out);
  fs.mkdirSync(outputDirectory, { recursive: true, mode: 0o700 });
  const temporaryPdf = path.join(outputDirectory, `.${path.basename(outputPath)}.${crypto.randomBytes(10).toString("hex")}.tmp.pdf`);
  const run = dependencies.run || runBrowser;
  const start = dependencies.startServer || startServer;
  const takeLock = dependencies.acquireLock || acquireLock;
  let lock;
  let app;
  let profile;
  let failure;
  let result;

  try {
    lock = takeLock(stateDirectory);
    app = await start({ stateDirectory, port: 0 });
    profile = fs.mkdtempSync(path.join(dependencies.tempRoot || os.tmpdir(), "ready-room-pdf-profile-"));
    const page = new URL(app.url);
    page.searchParams.set("print", "1");
    const args = [
      "--headless=new",
      "--disable-gpu",
      "--no-pdf-header-footer",
      `--user-data-dir=${profile}`,
      `--print-to-pdf=${temporaryPdf}`,
      page.toString(),
    ];
    let browserResult;
    try {
      browserResult = await run(browser.path, args, { timeout: 60_000, encoding: "utf8", maxBuffer: 8 * 1024 * 1024 });
    } catch (error) {
      const output = redact(lastBrowserOutput(error), app.credential);
      const detail = output ? `: ${output}` : ".";
      throw new Error(`Browser PDF export failed${error?.killed || error?.code === "ETIMEDOUT" ? " after the 60 second timeout" : ""}${detail}`);
    }

    const browserOutput = redact(lastBrowserOutput(browserResult), app.credential);
    let bytes = 0;
    let validPdf = false;
    try {
      const stats = fs.statSync(temporaryPdf);
      bytes = stats.size;
      if (stats.isFile() && bytes > 1_000) {
        const descriptor = fs.openSync(temporaryPdf, "r");
        try {
          const header = Buffer.alloc(5);
          validPdf = fs.readSync(descriptor, header, 0, header.length, 0) === header.length && header.toString("ascii") === "%PDF-";
        } finally {
          fs.closeSync(descriptor);
        }
      }
    } catch {}
    if (!validPdf) {
      const detail = browserOutput || "No browser error output was provided.";
      throw new Error(`Browser did not create a valid PDF: ${detail}`);
    }
    if (readPdfTitle(temporaryPdf) !== "Ready Room roadmap")
      throw new Error("The page did not finish drawing, so nothing was exported.");

    fs.renameSync(temporaryPdf, outputPath);
    if (isDefault) pruneExports(outputDirectory, project);
    result = { path: path.resolve(outputPath), bytes, takenAt: snapshot.takenAt ?? null, project: snapshot.project || config.name || flags.project };
  } catch (error) {
    failure = new Error(redact(error?.message || error, app?.credential));
  } finally {
    if (app) {
      try { await app.close(); }
      catch (error) { if (!failure) failure = new Error(redact(error?.message || error, app.credential)); }
    }
    if (lock) {
      try { lock.release(); }
      catch (error) { if (!failure) failure = new Error(redact(error?.message || error, app?.credential)); }
    }
    if (profile) {
      try { fs.rmSync(profile, { recursive: true, force: true }); }
      catch (error) { if (!failure) failure = new Error(redact(error?.message || error, app?.credential)); }
    }
    removeFile(temporaryPdf);
  }
  if (failure) throw failure;
  return result;
}
