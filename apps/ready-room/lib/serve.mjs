import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { outsideGit, projectHome, readJson, stateRoot, validateConfig } from "./store.mjs";
import { startServer } from "./server.mjs";
import { systemClock } from "./clock.mjs";

export function acquireLock(stateDirectory, pid = process.pid) {
  fs.mkdirSync(stateDirectory, { recursive: true, mode: 0o700 });
  const file = path.join(stateDirectory, "server.lock");
  const owner = `${pid}-${crypto.randomBytes(16).toString("hex")}`;
  let descriptor;
  try {
    descriptor = fs.openSync(file, "wx", 0o600);
    fs.writeFileSync(descriptor, JSON.stringify({ pid, owner }) + "\n");
    fs.fsyncSync(descriptor);
  } catch (error) {
    if (descriptor !== undefined) {
      fs.closeSync(descriptor);
      try { fs.unlinkSync(file); } catch {}
    }
    if (error.code === "EEXIST") {
      throw new Error("A Ready Room server lock already exists. Confirm no server owns this project before removing server.lock.");
    }
    throw error;
  }
  fs.closeSync(descriptor);
  let released = false;
  return {
    file,
    release() {
      if (released) return;
      released = true;
      try {
        const current = JSON.parse(fs.readFileSync(file, "utf8"));
        if (current.owner === owner) fs.unlinkSync(file);
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
      }
    },
  };
}

export async function serveCommand(flags = {}, makeSnapshot, run = async () => { throw new Error("No command runner is configured."); }, now = systemClock) {
  if (!flags.project) throw new Error("Use serve --project NAME [--port N].");
  if (typeof makeSnapshot !== "function") throw new Error("The snapshot refresh function was not provided.");
  const port = Number(flags.port || 0);
  if (!Number.isInteger(port) || port < 0 || port >= 65_536) throw new Error("Invalid port.");
  const stateDirectory = projectHome(stateRoot(flags), flags.project);
  outsideGit(stateDirectory);
  const config = readJson(path.join(stateDirectory, "config.json"));
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const validation = validateConfig(config);
  if (!validation.valid) throw new Error(validation.message);

  const lock = acquireLock(stateDirectory);
  let app;
  try {
    app = await startServer({ stateDirectory, port, projectName: flags.project, run, now, refreshSnapshot: () => makeSnapshot(config, stateDirectory) });
  } catch (error) {
    lock.release();
    throw error;
  }
  process.stdout.write(`Ready Room is running at ${app.url}\n`);

  await new Promise((resolve) => {
    const stop = () => resolve();
    process.once("SIGINT", stop);
    process.once("SIGTERM", stop);
    app.server.once("close", stop);
    app.stopListeners = () => {
      process.removeListener("SIGINT", stop);
      process.removeListener("SIGTERM", stop);
    };
  });
  try {
    await app.close();
  } finally {
    app.stopListeners?.();
    lock.release();
  }
}

export async function servePlanPageCommand(flags = {}, preview = {}, dependencies = {}) {
  if (!flags.project) throw new Error("Use plan page --project NAME --file FILE [--port N] [--json].");
  const port = Number(flags.port || 0);
  if (!Number.isInteger(port) || port < 0 || port >= 65_536) throw new Error("Invalid port.");
  const stateDirectory = preview.stateDirectory;
  if (!stateDirectory || !preview.snapshot || !preview.planPreview)
    throw new Error("A simulated plan snapshot was not provided.");
  outsideGit(stateDirectory);
  const config = readJson(path.join(stateDirectory, "config.json"));
  if (!config) throw new Error(`No local config for project ${flags.project}. Run ready-room init --project ${flags.project} --repo OWNER/REPOSITORY.`);
  const validation = validateConfig(config);
  if (!validation.valid) throw new Error(validation.message);

  const temporaryLockDirectory = fs.mkdtempSync(path.join(dependencies.tempRoot || os.tmpdir(), "ready-room-plan-page-"));
  let lock;
  let app;
  let failure;
  try {
    lock = acquireLock(temporaryLockDirectory);
    app = await startServer({
      stateDirectory,
      port,
      projectName: flags.project,
      run: dependencies.run,
      now: dependencies.now || systemClock,
      snapshot: preview.snapshot,
      planPreview: preview.planPreview,
    });
    const result = {
      url: app.url,
      project: preview.snapshot.project || config.name || flags.project,
      planFile: preview.planPreview.fileName,
      counts: preview.planPreview.counts,
    };
    const writeStdout = dependencies.writeStdout || process.stdout.write.bind(process.stdout);
    writeStdout(flags.json ? `${JSON.stringify(result)}\n` : `Ready Room plan preview is running at ${app.url}\n`);
    await new Promise((resolve) => {
      const stop = () => resolve();
      process.once("SIGINT", stop);
      process.once("SIGTERM", stop);
      app.server.once("close", stop);
      app.stopListeners = () => {
        process.removeListener("SIGINT", stop);
        process.removeListener("SIGTERM", stop);
      };
    });
  } catch (error) {
    failure = error;
  } finally {
    if (app) {
      try { await app.close(); }
      catch (error) { failure ||= error; }
      app.stopListeners?.();
    }
    if (lock) {
      try { lock.release(); }
      catch (error) { failure ||= error; }
    }
    try { fs.rmSync(temporaryLockDirectory, { recursive: true, force: true }); }
    catch (error) { failure ||= error; }
  }
  if (failure) throw failure;
}
