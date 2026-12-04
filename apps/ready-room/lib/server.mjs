import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { clearSnapshotFailure, saveSnapshot, saveSnapshotFailure } from "./store.mjs";
import { readFailureDetails } from "./github.mjs";
import { getUnacknowledgedAdditions, snapshotAdditionIds, unacknowledgedAdditions } from "./acks.mjs";
import { handlePageAction } from "./page-actions.mjs";
import { clockDate, systemClock } from "./clock.mjs";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../web");
const mime = { ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8" };
const MAX_ACTION_BODY_BYTES = 64 * 1024;
const stateFiles = {
  briefing: ["briefing.json", { progress: "", focus: "", scope: "", updatedAt: null }],
  notes: ["notes.json", {}],
  queue: ["queue.json", { order: [], placements: {} }],
  acks: ["acks.json", { revision: 0, acknowledged: [] }],
  threads: ["threads.json", { revision: 0, threads: [] }],
  decisions: ["decisions.json", { revision: 0, decisions: [] }],
};

function json(value, status = 200) {
  return { status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }, body: JSON.stringify(value) };
}

function escapeInlineJson(value) {
  return JSON.stringify(value).replace(/[<>&\u2028\u2029]/g, (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

function pageHtml({ print = false, stateDirectory, snapshot, planPreview } = {}) {
  let html = fs.readFileSync(path.join(webRoot, "index.html"), "utf8");
  if (!print) return html;
  const state = assembleState(stateDirectory, { snapshot, planPreview });
  html = html.replace("<title>Ready Room</title>", "<title>Ready Room (not drawn)</title>");
  const initialState = `<script type="application/json" id="initial-state">${escapeInlineJson(state)}</script>`;
  return html.replace('<script type="module" src="/app.js"></script>', `${initialState}\n    <script type="module" src="/app.js"></script>`);
}

function readJson(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return fallback;
    throw new Error(`Could not read ${path.basename(file)}: ${error.message}`);
  }
}

export function assembleState(stateDirectory, overrides = {}) {
  const snapshot = overrides.snapshot || readJson(path.join(stateDirectory, "snapshot.json"), null);
  if (!snapshot) throw Object.assign(new Error("No saved snapshot is available."), { status: 404 });
  const config = readJson(path.join(stateDirectory, "config.json"), {});
  const state = { snapshot, config, snapshotFailure: readJson(path.join(stateDirectory, "snapshot.failure.json"), null) };
  for (const [key, [file, fallback]] of Object.entries(stateFiles)) {
    state[key] = readJson(path.join(stateDirectory, file), fallback);
  }
  if (overrides.planPreview) {
    state.planPreview = overrides.planPreview;
    const acknowledgements = readJson(path.join(stateDirectory, "acks.json"), null) || {
      revision: 0,
      acknowledged: snapshotAdditionIds(snapshot),
    };
    state.unacknowledged = unacknowledgedAdditions(snapshot, acknowledgements);
  } else state.unacknowledged = getUnacknowledgedAdditions(stateDirectory, snapshot);
  return state;
}

function authorized(headers, credential) {
  if (headers.authorization === `Bearer ${credential}`) return true;
  return (headers.cookie || "").split(";").some((part) => part.trim() === `readyroom=${credential}`);
}

function isJsonContentType(value) {
  return typeof value === "string" && /^application\/json(?:\s*;|\s*$)/i.test(value.trim());
}

function isPlanConversationRoute(route) {
  return route === "/api/threads" || route === "/api/threads/close-all" ||
    /^\/api\/threads\/[^/]+\/(?:messages|close|retry)$/.test(route);
}

function requestBytes(body) {
  if (body === undefined) return 0;
  try { return Buffer.byteLength(JSON.stringify(body)); }
  catch { return MAX_ACTION_BODY_BYTES + 1; }
}

export function createRouteHandler({ stateDirectory, credential = crypto.randomBytes(32).toString("base64url"), refreshSnapshot, run = async () => { throw new Error("No command runner is configured."); }, projectName, now = systemClock, snapshot, planPreview }) {
  let lastRefreshAt = null;
  const subscribers = new Set();
  let ownOrigin = "http://127.0.0.1";

  function announce(snapshot) {
    const payload = JSON.stringify({ takenAt: snapshot.takenAt || null });
    for (const send of subscribers) {
      try { send(`event: state\ndata: ${payload}\n\n`); }
      catch { subscribers.delete(send); }
    }
  }

  async function dispatch({ method = "GET", url = "/", headers = {}, body, bodyBytes, parseError }) {
    const requestUrl = new URL(url, "http://127.0.0.1");
    const route = requestUrl.pathname;
    const authenticated = authorized(headers, credential);
    if (method === "GET" && route === "/" && requestUrl.searchParams.get("key") === credential) {
      requestUrl.searchParams.delete("key");
      const location = `${requestUrl.pathname}${requestUrl.search}`;
      return {
        status: 303,
        headers: {
          "Cache-Control": "no-store",
          "Set-Cookie": `readyroom=${credential}; HttpOnly; SameSite=Strict; Path=/`,
          Location: location,
        },
        body: "",
      };
    }
    if (!authenticated) return json({ error: "Open the Ready Room URL printed by the serve command." }, 401);

    if (planPreview && method === "POST" && route.startsWith("/api/") && !isPlanConversationRoute(route))
      return json({ error: "This plan preview accepts conversation actions only." }, 403);

    if (method === "POST" && route.startsWith("/api/") && route !== "/api/refresh") {
      if (headers.origin !== undefined && headers.origin !== ownOrigin)
        return json({ error: "This request came from another website." }, 403);
      if (!isJsonContentType(headers["content-type"]))
        return json({ error: "Page actions require Content-Type application/json." }, 415);
      const size = Number.isInteger(bodyBytes) ? bodyBytes : requestBytes(body);
      if (size > MAX_ACTION_BODY_BYTES)
        return json({ error: "Page action bodies must be 64 KB or smaller." }, 413);
      if (parseError) return json({ error: "Page action body must be valid JSON." }, 400);
      try {
        const current = assembleState(stateDirectory, { snapshot, planPreview });
        const result = await handlePageAction({ method, route, body }, {
          stateDirectory,
          projectName: projectName || current.config?.name || current.snapshot.project,
          config: current.config,
          snapshot: current.snapshot,
          run,
          now: () => clockDate(now),
          planPreview,
        });
        if (result.status < 300) announce(current.snapshot);
        return json(result.body, result.status);
      } catch (error) {
        return json({ error: error.message || "Page action failed." }, error.status || 500);
      }
    }

    if (method === "GET" && route === "/") {
      return {
        status: 200,
        headers: {
          "Content-Type": mime[".html"],
          "Cache-Control": "no-store",
          "Content-Security-Policy": "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        },
        body: pageHtml({ print: requestUrl.searchParams.get("print") === "1", stateDirectory, snapshot, planPreview }),
      };
    }
    if (method === "GET" && ["/app.js", "/app.css"].includes(route)) {
      const file = path.join(webRoot, route.slice(1));
      return { status: 200, headers: { "Content-Type": mime[path.extname(file)], "Cache-Control": "no-store" }, body: fs.readFileSync(file, "utf8") };
    }
    if (method === "GET" && route === "/api/state") {
      try {
        return json(assembleState(stateDirectory, { snapshot, planPreview }));
      } catch (error) {
        return json({ error: error.message }, error.status || 500);
      }
    }
    if (method === "GET" && route === "/api/events") {
      return {
        status: 200,
        headers: { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-store", Connection: "keep-alive" },
        eventStream: true,
      };
    }
    if (method === "POST" && route === "/api/refresh") {
      const timestamp = clockDate(now).getTime();
      if (lastRefreshAt !== null && timestamp - lastRefreshAt < 60_000) {
        return json({ error: "Refresh is available once every 60 seconds." }, 429);
      }
      if (typeof refreshSnapshot !== "function") return json({ error: "Refresh is not configured." }, 501);
      lastRefreshAt = timestamp;
      try {
        const snapshot = await refreshSnapshot();
        if (!snapshot || !Array.isArray(snapshot.milestones) || !Array.isArray(snapshot.items)) {
          throw new Error("Refresh did not return a valid roadmap snapshot.");
        }
        saveSnapshot(stateDirectory, snapshot);
        clearSnapshotFailure(stateDirectory);
        announce(snapshot);
        return json({ ok: true, takenAt: snapshot.takenAt || null });
      } catch (error) {
        const failure = readFailureDetails(error);
        saveSnapshotFailure(stateDirectory, failure, clockDate(now).toISOString());
        return json({ error: error.message, snapshotFailure: { attemptedAt: clockDate(now).toISOString(), ...failure } }, 500);
      }
    }
    return json({ error: "Not found." }, 404);
  }

  function subscribe(send) {
    subscribers.add(send);
    return () => subscribers.delete(send);
  }

  return {
    dispatch,
    subscribe,
    credential,
    authorized: (headers) => authorized(headers, credential),
    setOrigin: (value) => { ownOrigin = value; },
  };
}

async function readJsonBody(req) {
  const declared = Number(req.headers["content-length"]);
  if (Number.isFinite(declared) && declared > MAX_ACTION_BODY_BYTES) {
    req.resume();
    throw Object.assign(new Error("Page action bodies must be 64 KB or smaller."), { status: 413 });
  }
  const chunks = [];
  let bytes = 0;
  for await (const chunk of req) {
    bytes += chunk.length;
    if (bytes > MAX_ACTION_BODY_BYTES) {
      req.resume();
      throw Object.assign(new Error("Page action bodies must be 64 KB or smaller."), { status: 413 });
    }
    chunks.push(chunk);
  }
  if (!bytes) return { body: undefined, bodyBytes: 0 };
  try {
    return { body: JSON.parse(Buffer.concat(chunks).toString("utf8")), bodyBytes: bytes };
  } catch {
    return { body: undefined, bodyBytes: bytes, parseError: true };
  }
}

export async function startServer({ stateDirectory, port = 0, credential, refreshSnapshot, run, projectName, now = systemClock, snapshot, planPreview }) {
  const routes = createRouteHandler({ stateDirectory, credential, refreshSnapshot, run, projectName, now, snapshot, planPreview });
  let origin;
  const server = http.createServer(async (req, res) => {
    try {
      const host = req.headers.host;
      if (origin && host !== new URL(origin).host) {
        req.resume();
        res.writeHead(403, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify({ error: "Invalid host." }));
      }
      res.setHeader("X-Content-Type-Options", "nosniff");
      res.setHeader("Referrer-Policy", "no-referrer");
      let parsed = {};
      const route = new URL(req.url, "http://127.0.0.1").pathname;
      if (req.method === "POST" && route.startsWith("/api/") && route !== "/api/refresh") {
        if (!routes.authorized(req.headers)) {
          req.resume();
          const denied = json({ error: "Open the Ready Room URL printed by the serve command." }, 401);
          res.writeHead(denied.status, denied.headers);
          return res.end(denied.body);
        }
        if (req.headers.origin !== undefined && req.headers.origin !== origin) {
          req.resume();
          const denied = json({ error: "This request came from another website." }, 403);
          res.writeHead(denied.status, denied.headers);
          return res.end(denied.body);
        }
        if (!isJsonContentType(req.headers["content-type"])) {
          req.resume();
          const denied = json({ error: "Page actions require Content-Type application/json." }, 415);
          res.writeHead(denied.status, denied.headers);
          return res.end(denied.body);
        }
        try { parsed = await readJsonBody(req); }
        catch (error) {
          const denied = json({ error: error.message }, error.status || 400);
          res.writeHead(denied.status, denied.headers);
          return res.end(denied.body);
        }
      } else if (req.method !== "GET" && req.method !== "HEAD") req.resume();
      const result = await routes.dispatch({ method: req.method, url: req.url, headers: req.headers, ...parsed });
      res.writeHead(result.status, result.headers);
      if (result.eventStream) {
        res.write(": connected\n\n");
        const unsubscribe = routes.subscribe((event) => res.write(event));
        res.on("close", unsubscribe);
        return;
      }
      res.end(result.body);
    } catch (error) {
      if (!res.headersSent) {
        res.writeHead(error.status || 500, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ error: error.message }));
      } else res.end();
    }
  });
  server.requestTimeout = 0;
  server.headersTimeout = 10_000;
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", resolve);
  });
  origin = `http://127.0.0.1:${server.address().port}`;
  routes.setOrigin(origin);
  return {
    server,
    routes,
    origin,
    credential: routes.credential,
    url: `${origin}/?key=${routes.credential}`,
    close: async () => {
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
    },
  };
}
