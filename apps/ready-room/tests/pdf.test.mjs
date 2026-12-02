import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { main } from "../bin/ready-room.mjs";
import { pdfCommand, resolveBrowser } from "../lib/pdf.mjs";
import { validateConfig } from "../lib/store.mjs";
import { configFixture, snapshotFixture } from "./helpers.mjs";

const DEFAULT_BROWSERS = [
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Chromium.app/Contents/MacOS/Chromium",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
  "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
];

function fixtureState(t, { snapshot = true, pdfBrowser } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ready-room-pdf-test-"));
  const state = path.join(root, "state");
  const project = path.join(state, "trailhead");
  fs.mkdirSync(project, { recursive: true });
  const config = configFixture();
  if (pdfBrowser) config.pdf = { browser: pdfBrowser };
  fs.writeFileSync(path.join(project, "config.json"), JSON.stringify(config, null, 2) + "\n");
  if (snapshot) fs.writeFileSync(path.join(project, "snapshot.json"), JSON.stringify(snapshotFixture(), null, 2) + "\n");
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return { root, state, project };
}

function writePdf(file, size = 1_200, header = "%PDF-1.7", title = "/Title (Ready Room roadmap)") {
  const contents = Buffer.alloc(size, 0x20);
  contents.write(header, 0, "ascii");
  if (title) contents.write(title, 32, "latin1");
  fs.writeFileSync(file, contents);
}

function fakeRun({ output = "valid", stderr = "", error = null, title = "/Title (Ready Room roadmap)" } = {}, calls = []) {
  return async (browser, args, options) => {
    calls.push({ browser, args, options });
    const target = args.find((argument) => argument.startsWith("--print-to-pdf="))?.slice("--print-to-pdf=".length);
    if (error) throw typeof error === "function" ? error(args) : error;
    if (output === "valid") writePdf(target, 1_200, "%PDF-1.7", title);
    else if (output === "small") writePdf(target, 1_000, "%PDF-1.7", title);
    else if (output === "invalid") writePdf(target, 1_200, "not-a-pdf", title);
    return { stdout: "", stderr };
  };
}

function dependencies(overrides = {}) {
  return {
    browserExists: () => true,
    run: fakeRun(),
    ...overrides,
  };
}

async function captureMain(args, injected = {}) {
  let stdout = "";
  let stderr = "";
  const status = await main(args, {
    ...injected,
    writeStdout: (chunk) => { stdout += String(chunk); },
    writeStderr: (chunk) => { stderr += String(chunk); },
  });
  return { status, stdout, stderr };
}

function trackedServer() {
  let stopped = false;
  return {
    get stopped() { return stopped; },
    startServer: async (options) => {
      const { startServer } = await import("../lib/server.mjs");
      const app = await startServer(options);
      const close = app.close;
      app.close = async () => { stopped = true; await close(); };
      return app;
    },
  };
}

test("PDF export passes the exact browser arguments in order", async (t) => {
  const { state } = fixtureState(t);
  const calls = [];
  const result = await pdfCommand({ project: "trailhead", state, browser: "/tmp/test-chrome" }, dependencies({
    run: fakeRun({}, calls),
    now: () => new Date("2026-12-01T19:20:00.000Z"),
  }));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].browser, "/tmp/test-chrome");
  const profile = calls[0].args[3].slice("--user-data-dir=".length);
  const temporaryPdf = calls[0].args[4].slice("--print-to-pdf=".length);
  const address = calls[0].args[5];
  assert.deepEqual(calls[0].args, [
    "--headless=new",
    "--disable-gpu",
    "--no-pdf-header-footer",
    `--user-data-dir=${profile}`,
    `--print-to-pdf=${temporaryPdf}`,
    address,
  ]);
  const page = new URL(address);
  assert.equal(page.searchParams.get("print"), "1");
  assert.ok(page.searchParams.get("key"));
  assert.equal(calls[0].args.length, 6);
  assert.equal(calls[0].options.timeout, 60_000);
  assert.ok(temporaryPdf.startsWith(path.join(state, "trailhead", "exports") + path.sep));
  assert.deepEqual(result, {
    path: path.join(state, "trailhead", "exports", "ready-room-trailhead-20261201-1920.pdf"),
    bytes: 1_200,
    takenAt: snapshotFixture().takenAt,
    project: "Trailhead",
  });
});

test("default PDF names use the configured time zone or local time when none is set", async (t) => {
  const date = new Date("2026-12-01T19:20:00.000Z");
  const configured = fixtureState(t);
  const configuredFile = path.join(configured.project, "config.json");
  const configuredConfig = JSON.parse(fs.readFileSync(configuredFile, "utf8"));
  configuredConfig.timeZone = "America/Los_Angeles";
  fs.writeFileSync(configuredFile, JSON.stringify(configuredConfig, null, 2) + "\n");
  const zoned = await pdfCommand({ project: "trailhead", state: configured.state }, dependencies({ now: () => date }));
  assert.match(zoned.path, /ready-room-trailhead-20261201-1120\.pdf$/);

  const local = fixtureState(t);
  const localFile = path.join(local.project, "config.json");
  const localConfig = JSON.parse(fs.readFileSync(localFile, "utf8"));
  delete localConfig.timeZone;
  fs.writeFileSync(localFile, JSON.stringify(localConfig, null, 2) + "\n");
  const pad = (value) => String(value).padStart(2, "0");
  const localName = `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}`;
  const localResult = await pdfCommand({ project: "trailhead", state: local.state }, dependencies({ now: () => date }));
  assert.match(localResult.path, new RegExp(`ready-room-trailhead-${localName}\\.pdf$`));
});

test("PDF export accepts literal and UTF-16 hex titles and rejects wrong or missing titles", async (t) => {
  const { state } = fixtureState(t);
  const validTitles = ["/Title (Ready Room roadmap)", "/Title <FEFF0052006500610064007900200052006F006F006D00200072006F00610064006D00610070>"];
  for (const title of validTitles) {
    const result = await pdfCommand({ project: "trailhead", state, out: path.join(state, `${validTitles.indexOf(title)}.pdf`) }, dependencies({ run: fakeRun({ title }) }));
    assert.equal(fs.existsSync(result.path), true);
  }
  for (const title of ["/Title (Wrong title)", null]) {
    await assert.rejects(
      pdfCommand({ project: "trailhead", state, out: path.join(state, "not-drawn.pdf") }, dependencies({ run: fakeRun({ title: title || "" }) })),
      (error) => error.message === "The page did not finish drawing, so nothing was exported.",
    );
    assert.equal(fs.existsSync(path.join(state, "not-drawn.pdf")), false);
  }
});

test("optional pdf.browser configuration accepts a non-empty executable path", () => {
  const config = configFixture();
  assert.equal(validateConfig({ ...config, pdf: { browser: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" } }).valid, true);
  assert.equal(validateConfig({ ...config, pdf: { browser: " " } }).valid, false);
  assert.equal(validateConfig({ ...config, pdf: [] }).valid, false);
});

test("browser resolution follows CLI, environment, project config, and default order", () => {
  const cli = "/tmp/cli-browser";
  const envBrowser = "/tmp/env-browser";
  const configBrowser = "/tmp/config-browser";
  const candidates = new Set([cli, envBrowser, configBrowser, ...DEFAULT_BROWSERS]);
  const exists = (file) => candidates.has(file);
  assert.equal(resolveBrowser({ browser: cli, env: { READY_ROOM_BROWSER: envBrowser }, config: { pdf: { browser: configBrowser } }, exists }).path, cli);
  assert.equal(resolveBrowser({ env: { READY_ROOM_BROWSER: envBrowser }, config: { pdf: { browser: configBrowser } }, exists }).path, envBrowser);
  assert.equal(resolveBrowser({ config: { pdf: { browser: configBrowser } }, exists }).path, configBrowser);
  assert.equal(resolveBrowser({ exists }).path, DEFAULT_BROWSERS[0]);
  for (const fallback of DEFAULT_BROWSERS) {
    assert.equal(resolveBrowser({ exists: (file) => file === fallback }).path, fallback);
  }
});

test("no browser failure names the four supported choices and the browser flag", async (t) => {
  const { state } = fixtureState(t);
  await assert.rejects(
    pdfCommand({ project: "trailhead", state }, dependencies({ browserExists: () => false, env: {} })),
    (error) => {
      assert.match(error.message, /Google Chrome, Chromium, Microsoft Edge, or Brave Browser/);
      assert.match(error.message, /--browser PATH/);
      return true;
    },
  );
});

test("missing snapshot names the snapshot command and starts no server", async (t) => {
  const { state } = fixtureState(t, { snapshot: false });
  let starts = 0;
  await assert.rejects(
    pdfCommand({ project: "trailhead", state }, dependencies({ startServer: async () => { starts += 1; } })),
    /ready-room snapshot --project trailhead/,
  );
  assert.equal(starts, 0);
});

test("the credential never appears in stdout, error text, or JSON output", async (t) => {
  const { state } = fixtureState(t);
  const successCalls = [];
  const success = await captureMain(["pdf", "--project", "trailhead", "--state", state, "--json"], {
    pdf: dependencies({ run: fakeRun({}, successCalls) }),
  });
  assert.equal(success.status, 0, success.stderr);
  const successUrl = new URL(successCalls[0].args.at(-1));
  const credential = successUrl.searchParams.get("key");
  assert.ok(credential);
  assert.doesNotMatch(success.stdout, new RegExp(credential));
  assert.doesNotMatch(success.stderr, new RegExp(credential));
  const payload = JSON.parse(success.stdout);
  assert.equal(payload.takenAt, snapshotFixture().takenAt);
  assert.equal(payload.project, "Trailhead");
  assert.equal(Object.hasOwn(payload, "credential"), false);

  const failure = await captureMain(["pdf", "--project", "trailhead", "--state", state], {
    pdf: dependencies({
      run: fakeRun({ error: (args) => {
        const error = new Error(`Browser failed at ${args.at(-1)}`);
        error.stderr = `Browser log: ${args.at(-1)}`;
        return error;
      } }),
    }),
  });
  assert.equal(failure.status, 1);
  assert.doesNotMatch(failure.stdout, new RegExp(credential));
  assert.doesNotMatch(failure.stderr, new RegExp(credential));
});

test("missing, undersized, and non-PDF browser output is removed and rejected", async (t) => {
  const { state } = fixtureState(t);
  for (const output of ["missing", "small", "invalid"]) {
    const calls = [];
    const run = async (_browser, args, options) => {
      calls.push({ args, options });
      const target = args.find((argument) => argument.startsWith("--print-to-pdf=")).slice("--print-to-pdf=".length);
      if (output === "small") writePdf(target, 1_000);
      if (output === "invalid") writePdf(target, 1_200, "not-a-pdf");
      return { stdout: "", stderr: `${"x".repeat(510)}TAIL` };
    };
    await assert.rejects(
      pdfCommand({ project: "trailhead", state, out: path.join(state, `${output}.pdf`) }, dependencies({ run })),
      (error) => {
        assert.match(error.message, /valid PDF/);
        assert.ok(error.message.endsWith(`${"x".repeat(496)}TAIL`));
        return true;
      },
    );
    const target = calls[0].args.find((argument) => argument.startsWith("--print-to-pdf=")).slice("--print-to-pdf=".length);
    assert.equal(fs.existsSync(target), false, `${output} temporary PDF should be removed`);
  }
});

test("timeout stops the server, removes the temporary profile, and fails", async (t) => {
  const { state, project } = fixtureState(t);
  const server = trackedServer();
  let profile;
  const run = async (_browser, args, options) => {
    profile = args.find((argument) => argument.startsWith("--user-data-dir=")).slice("--user-data-dir=".length);
    assert.equal(options.timeout, 60_000);
    const error = new Error("Timed out");
    error.code = "ETIMEDOUT";
    error.killed = "SIGTERM";
    throw error;
  };
  await assert.rejects(pdfCommand({ project: "trailhead", state }, dependencies({ run, startServer: server.startServer })), /60 second timeout/);
  assert.equal(server.stopped, true);
  assert.equal(fs.existsSync(profile), false);
  assert.equal(fs.existsSync(path.join(project, "server.lock")), false);
});

test("successful export stops the server and removes the temporary profile", async (t) => {
  const { state, project } = fixtureState(t);
  const server = trackedServer();
  const calls = [];
  await pdfCommand({ project: "trailhead", state }, dependencies({ run: fakeRun({}, calls), startServer: server.startServer }));
  const profile = calls[0].args[3].slice("--user-data-dir=".length);
  assert.equal(server.stopped, true);
  assert.equal(fs.existsSync(profile), false);
  assert.equal(fs.existsSync(path.join(project, "server.lock")), false);
});

test("default export pruning keeps the three newest matching files only", async (t) => {
  const { state } = fixtureState(t);
  const exports = path.join(state, "trailhead", "exports");
  fs.mkdirSync(exports);
  for (const stamp of ["20260101-0000", "20260102-0000", "20260103-0000", "20260104-0000"])
    fs.writeFileSync(path.join(exports, `ready-room-trailhead-${stamp}.pdf`), "old");
  fs.writeFileSync(path.join(exports, "keep-me.pdf"), "other");
  fs.writeFileSync(path.join(exports, "ready-room-other-20260105-0000.pdf"), "other project");
  const result = await pdfCommand({ project: "trailhead", state }, dependencies({
    run: fakeRun(),
    now: () => new Date("2026-12-01T19:20:00.000Z"),
  }));
  const names = fs.readdirSync(exports).sort();
  const matching = names.filter((name) => /^ready-room-trailhead-\d{8}-\d{4}\.pdf$/.test(name));
  assert.equal(matching.length, 3);
  assert.deepEqual(matching, [
    "ready-room-trailhead-20260103-0000.pdf",
    "ready-room-trailhead-20260104-0000.pdf",
    "ready-room-trailhead-20261201-1920.pdf",
  ].sort());
  assert.ok(names.includes(path.basename(result.path)));
  assert.ok(names.includes("keep-me.pdf"));
  assert.ok(names.includes("ready-room-other-20260105-0000.pdf"));
});

test("--out writes to its path and prunes no default exports", async (t) => {
  const { state, root } = fixtureState(t);
  const exports = path.join(state, "trailhead", "exports");
  fs.mkdirSync(exports);
  for (const stamp of ["20260101-0000", "20260102-0000", "20260103-0000", "20260104-0000"])
    fs.writeFileSync(path.join(exports, `ready-room-trailhead-${stamp}.pdf`), "old");
  const output = path.join(root, "chosen.pdf");
  const result = await pdfCommand({ project: "trailhead", state, out: output }, dependencies());
  assert.equal(result.path, output);
  assert.equal(fs.existsSync(output), true);
  assert.equal(fs.readdirSync(exports).length, 4);
});

test("plain output prints only the absolute PDF path as its final line", async (t) => {
  const { state, root } = fixtureState(t);
  const outputPath = path.join(root, "handoff.pdf");
  const output = await captureMain(["pdf", "--project", "trailhead", "--state", state, "--out", outputPath], {
    pdf: dependencies(),
  });
  assert.equal(output.status, 0, output.stderr);
  assert.equal(output.stdout, `${outputPath}\n`);
  assert.equal(output.stdout.trim().split(/\r?\n/).at(-1), outputPath);
});

test("doctor reports a configured browser and an actionable unconfigured state", async (t) => {
  const browser = path.join(os.tmpdir(), `ready-room-test-browser-${process.pid}`);
  fs.writeFileSync(browser, "browser placeholder");
  t.after(() => fs.rmSync(browser, { force: true }));
  const configured = fixtureState(t, { pdfBrowser: browser });
  const ready = await captureMain(["doctor", "--project", "trailhead", "--state", configured.state, "--json"], {
    env: { PATH: "" },
    browserExists: (file) => fs.existsSync(file),
  });
  const readyCheck = JSON.parse(ready.stdout).checks.find((check) => check.name === "pdf_browser");
  assert.equal(readyCheck.status, "ready");
  assert.equal(readyCheck.detail, path.basename(browser));
  assert.equal(readyCheck.next, "none");

  const unconfigured = fixtureState(t);
  const missing = await captureMain(["doctor", "--project", "trailhead", "--state", unconfigured.state, "--json"], {
    env: { PATH: "" },
    browserExists: () => false,
  });
  const missingCheck = JSON.parse(missing.stdout).checks.find((check) => check.name === "pdf_browser");
  assert.equal(missingCheck.status, "not_configured");
  assert.match(missingCheck.next, /--browser PATH/);
});
