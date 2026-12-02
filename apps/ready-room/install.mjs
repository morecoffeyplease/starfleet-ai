#!/usr/bin/env node
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

const { values } = parseArgs({ options: {
  prefix: { type: "string" }, bin: { type: "string" }, uninstall: { type: "boolean" },
} });
const source = path.dirname(fileURLToPath(import.meta.url));
const prefix = path.resolve(values.prefix || path.join(os.homedir(), ".local/share/starfleet-ai/ready-room-runtime"));
const bin = path.resolve(values.bin || path.join(os.homedir(), ".local/bin"));
const launcher = path.join(bin, "ready-room");
const marker = "# ready-room-owned-launcher:v1";
const quote = (value) => "'" + value.replaceAll("'", "'\\''") + "'";

try {
  if (values.uninstall) {
    if (fs.existsSync(launcher)) {
      if (!fs.readFileSync(launcher, "utf8").includes(marker)) throw new Error("Refusing to remove an unrecognized launcher.");
      fs.unlinkSync(launcher);
    }
    console.log("Removed the owned launcher. Project state and runtime releases are preserved.");
  } else {
    if (fs.existsSync(launcher) && !fs.readFileSync(launcher, "utf8").includes(marker))
      throw new Error("Refusing to overwrite an existing unrecognized command.");
    fs.mkdirSync(prefix, { recursive: true, mode: 0o700 });
    fs.mkdirSync(bin, { recursive: true });
    const release = path.join(prefix, "releases", `${Date.now()}-${crypto.randomBytes(4).toString("hex")}`);
    fs.mkdirSync(release, { recursive: true, mode: 0o700 });
    for (const name of ["package.json", "README.md", "guide.md", "bin", "lib", "docs", "web"])
      if (fs.existsSync(path.join(source, name))) fs.cpSync(path.join(source, name), path.join(release, name), { recursive: true });
    const check = spawnSync(process.execPath, [path.join(release, "bin/ready-room.mjs"), "--help"], { encoding: "utf8" });
    if (check.status !== 0) throw new Error("Installed runtime check failed; the previous runtime was left active.");
    const next = path.join(prefix, `.next-${crypto.randomBytes(4).toString("hex")}`);
    fs.symlinkSync(release, next);
    fs.renameSync(next, path.join(prefix, "current"));
    const contents = `#!/bin/sh\n${marker}\nexec ${quote(process.execPath)} ${quote(path.join(prefix, "current/bin/ready-room.mjs"))} "$@"\n`;
    const temporary = `${launcher}.${crypto.randomBytes(4).toString("hex")}`;
    fs.writeFileSync(temporary, contents, { mode: 0o755 });
    fs.renameSync(temporary, launcher);
    console.log(JSON.stringify({ command: launcher, runtime: path.join(prefix, "current"), note: "No service or GitHub write access was enabled." }, null, 2));
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
