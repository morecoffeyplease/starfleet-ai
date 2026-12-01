import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { saveSnapshot } from "./store.mjs";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../web");
const mime = { ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8" };
const stateFiles = {
  briefing: ["briefing.json", { progress: "", focus: "", scope: "", updatedAt: null }],
  notes: ["notes.json", {}],
  queue: ["queue.json", { order: [], placements: {} }],
  acks: ["acks.json", { revision: 0, acknowledged: [] }],
  threads: ["threads.json", { revision: 0, threads: [] }],
};

function json(value, status = 200) {
  return { status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }, body: JSON.stringify(value) };
}

function escapeInlineJson(value) {
  return JSON.stringify(value).replace(/[<>&\u2028\u2029]/g, (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

function pageHtml({ print = false, stateDirectory } = {}) {
  let html = fs.readFileSync(path.join(webRoot, "index.html"), "utf8");
  if (!print) return html;
  const state = assembleState(stateDirectory);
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

export function assembleState(stateDirectory) {
  const snapshot = readJson(path.join(stateDirectory, "snapshot.json"), null);
  if (!snapshot) throw Object.assign(new Error("No saved snapshot is available."), { status: 404 });
  const config = readJson(path.join(stateDirectory, "config.json"), {});
  const state = { snapshot, config };
  for (const [key, [file, fallback]] of Object.entries(stateFiles)) {
    state[key] = readJson(path.join(stateDirectory, file), fallback);
  }
  return state;
}

function authorized(headers, credential) {
  if (headers.authorization === `Bearer ${credential}`) return true;
  return (headers.cookie || "").split(";").some((part) => part.trim() === `readyroom=${credential}`);
}

export function createRouteHandler({ stateDirectory, credential = crypto.randomBytes(32).toString("base64url"), refreshSnapshot, now = Date.now }) {
  let lastRefreshAt = null;
  const subscribers = new Set();

  function announce(snapshot) {
    const payload = JSON.stringify({ takenAt: snapshot.takenAt || null });
    for (const send of subscribers) send(`event: state\ndata: ${payload}\n\n`);
  }

  async function dispatch({ method = "GET", url = "/", headers = {} }) {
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

    if (method === "GET" && route === "/") {
      return {
        status: 200,
        headers: {
          "Content-Type": mime[".html"],
          "Cache-Control": "no-store",
          "Content-Security-Policy": "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        },
        body: pageHtml({ print: requestUrl.searchParams.get("print") === "1", stateDirectory }),
      };
    }
    if (method === "GET" && ["/app.js", "/app.css"].includes(route)) {
      const file = path.join(webRoot, route.slice(1));
      return { status: 200, headers: { "Content-Type": mime[path.extname(file)], "Cache-Control": "no-store" }, body: fs.readFileSync(file, "utf8") };
    }
    if (method === "GET" && route === "/api/state") {
      try {
        return json(assembleState(stateDirectory));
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
      const timestamp = now();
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
        announce(snapshot);
        return json({ ok: true, takenAt: snapshot.takenAt || null });
      } catch (error) {
        return json({ error: error.message }, 500);
      }
    }
    return json({ error: "Not found." }, 404);
  }

  function subscribe(send) {
    subscribers.add(send);
    return () => subscribers.delete(send);
  }

  return { dispatch, subscribe, credential };
}

export async function startServer({ stateDirectory, port = 0, credential, refreshSnapshot }) {
  const routes = createRouteHandler({ stateDirectory, credential, refreshSnapshot });
  let origin;
  const server = http.createServer(async (req, res) => {
    try {
      if (req.method !== "GET" && req.method !== "HEAD") req.resume();
      const host = req.headers.host;
      if (origin && host !== new URL(origin).host) {
        res.writeHead(403, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify({ error: "Invalid host." }));
      }
      res.setHeader("X-Content-Type-Options", "nosniff");
      res.setHeader("Referrer-Policy", "no-referrer");
      const result = await routes.dispatch({ method: req.method, url: req.url, headers: req.headers });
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
