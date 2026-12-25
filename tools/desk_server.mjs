#!/usr/bin/env node
/**
 * Zero-dependency local Research Desk web dashboard (Node.js standard library only).
 *
 * Security hardening:
 * - Binds strictly to 127.0.0.1.
 * - Validates Host header (defends against DNS rebinding).
 * - Enforces Content-Type: application/json + same-origin Origin / Sec-Fetch-Site
 *   on POST /api/log (defends against localhost CSRF -> indirect prompt injection).
 * - Buffers incoming chunks safely as Buffer[] with a strict 64 KB byte cap (413).
 * - Uses local timezone YYYY-MM-DD dates and emits strict security headers.
 */

import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { fileURLToPath } from "node:url";

const MAX_BODY_BYTES = 65536;
const SECURITY_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "Cache-Control": "no-store",
  "Referrer-Policy": "no-referrer",
  "Content-Security-Policy":
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
};

export function parseArgs(argv) {
  const opts = { port: 18780, workspace: process.cwd() };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--port" && argv[i + 1]) {
      const p = Number(argv[++i]);
      if (!Number.isInteger(p) || p < 1 || p > 65535) {
        throw new Error(`Invalid port: ${p} (expected integer 1..65535)`);
      }
      opts.port = p;
    }
    if (argv[i] === "--workspace" && argv[i + 1]) {
      opts.workspace = path.resolve(argv[++i]);
    }
  }
  return opts;
}

export function formatLocalDate(d = new Date()) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function safeRead(filePath) {
  try {
    return fs.readFileSync(filePath, "utf8");
  } catch {
    return "";
  }
}

function parseDecisions(md) {
  const items = [];
  const blocks = md.split(/^##\s+/m).slice(1);
  for (const block of blocks) {
    const firstLine = block.split("\n")[0].trim();
    const statusMatch = block.match(/\*\*Status\*\*:\s*([^\n]+)/i);
    items.push({
      title: firstLine,
      status: statusMatch ? statusMatch[1].trim() : "Unknown",
    });
  }
  return items;
}

function parseLogHeadings(md) {
  return md
    .split("\n")
    .filter((l) => /^##\s+\d{4}-\d{2}-\d{2}/.test(l.trim()))
    .map((l) => l.replace(/^##\s+/, "").trim())
    .reverse()
    .slice(0, 12);
}

export function loadOverview(workspace) {
  const rootLog = path.join(workspace, "EXPERIMENT_LOG.md");
  const hasRootLog = fs.existsSync(rootLog);
  const expPath = hasRootLog ? rootLog : path.join(workspace, "templates", "EXPERIMENT_LOG.md");

  const rootDec = path.join(workspace, "DECISIONS.md");
  const decPath = fs.existsSync(rootDec) ? rootDec : path.join(workspace, "templates", "DECISIONS.md");
  const reviewPath = path.join(workspace, ".review-state.json");

  let tickets = [];
  if (fs.existsSync(reviewPath)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(reviewPath, "utf8"));
      tickets = Object.values(parsed.tickets || {});
    } catch {
      tickets = [];
    }
  }

  const totalMemGb = (os.totalmem() / 1024 ** 3).toFixed(1);
  const freeMemGb = (os.freemem() / 1024 ** 3).toFixed(1);

  return {
    workspaceName: path.basename(workspace),
    nodeVersion: process.version,
    memory: { totalGb: Number(totalMemGb), freeGb: Number(freeMemGb) },
    decisions: parseDecisions(safeRead(decPath)),
    recentLogs: parseLogHeadings(safeRead(expPath)),
    tickets,
    usingTemplateFallback: !hasRootLog,
    logFileRelative: path.relative(workspace, expPath),
  };
}

export function appendLogEntry(workspace, title, body, dateStr = formatLocalDate()) {
  const cleanTitle = String(title || "").trim().replace(/\r?\n/g, " ");
  const cleanBody = String(body || "").trim();
  if (!cleanTitle || !cleanBody) {
    throw new Error("title and body are required");
  }
  const root = path.resolve(workspace);
  const logPath = path.join(root, "EXPERIMENT_LOG.md");
  if (!fs.existsSync(logPath)) {
    fs.writeFileSync(logPath, "# EXPERIMENT_LOG.md\n", "utf8");
  }
  const entry = `\n## ${dateStr} ${cleanTitle}\n\n${cleanBody}\n`;
  fs.appendFileSync(logPath, entry, "utf8");
  return logPath;
}

function isAllowedHost(hostHeader) {
  if (!hostHeader) return true; // internal mock/unit calls without Host
  return /^(127\.0\.0\.1|localhost)(:\d{1,5})?$/i.test(String(hostHeader).trim());
}

function isAllowedOrigin(originHeader) {
  if (!originHeader) return true;
  return /^http:\/\/(127\.0\.0\.1|localhost)(:\d{1,5})?$/i.test(String(originHeader).trim());
}

function sendJson(res, statusCode, payload) {
  res.writeHead(statusCode, {
    ...SECURITY_HEADERS,
    "Content-Type": "application/json; charset=utf-8",
  });
  res.end(JSON.stringify(payload));
}

function renderHtml() {
  return `<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Research Desk — Local Hub</title>
  <style>
    :root {
      --bg: #0f131a; --card: rgba(255,255,255,0.06); --border: rgba(255,255,255,0.12);
      --text: #edf2f7; --muted: #9aa7b8; --accent: #5eead4; --warn: #fbbf24;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", sans-serif;
      background: radial-gradient(circle at top right, #1b2538, var(--bg) 55%);
      color: var(--text); min-height: 100vh; padding: 24px;
    }
    header { max-width: 1040px; margin: 0 auto 20px; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
    h1 { font-size: 1.35rem; margin: 0; letter-spacing: 0.02em; }
    .pill {
      background: var(--card); border: 1px solid var(--border); border-radius: 999px;
      padding: 6px 14px; font-size: 0.85rem; color: var(--muted); backdrop-filter: blur(12px);
    }
    main { max-width: 1040px; margin: 0 auto; display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px; }
    section {
      background: var(--card); border: 1px solid var(--border); border-radius: 18px;
      padding: 18px; backdrop-filter: blur(16px);
    }
    h2 { font-size: 1rem; margin: 0 0 12px; color: var(--accent); }
    .note { font-size: 0.78rem; color: var(--muted); margin: 0 0 10px; }
    ul { list-style: none; padding: 0; margin: 0; display: grid; gap: 8px; }
    li { padding: 10px 12px; border-radius: 10px; background: rgba(255,255,255,0.04); font-size: 0.9rem; line-height: 1.45; }
    .tag { display: inline-block; font-size: 0.72rem; padding: 2px 8px; border-radius: 999px; background: rgba(94,234,212,0.15); color: var(--accent); margin-left: 6px; }
    .tag.revision { background: rgba(251,191,36,0.18); color: var(--warn); }
    form { display: grid; gap: 8px; }
    input, textarea, button {
      font: inherit; border-radius: 10px; border: 1px solid var(--border);
      background: rgba(15,19,26,0.65); color: var(--text); padding: 10px 12px;
    }
    button { background: var(--accent); color: #091318; font-weight: 600; cursor: pointer; border: none; }
    button:hover { opacity: 0.92; }
    .msg { font-size: 0.82rem; color: var(--accent); min-height: 1.2em; }
  </style>
</head>
<body>
  <header>
    <h1>Research Desk <span id="ws" class="pill">loading...</span></h1>
    <div id="sys" class="pill">checking...</div>
  </header>
  <main>
    <section>
      <h2>直近の実験・作業ログ</h2>
      <p id="logHint" class="note"></p>
      <ul id="logs"></ul>
    </section>
    <section>
      <h2>意思決定ログ (DECISIONS)</h2>
      <ul id="decisions"></ul>
    </section>
    <section>
      <h2>独立レビュー・チケット</h2>
      <ul id="tickets"></ul>
    </section>
    <section>
      <h2>ログ追記（追記専用）</h2>
      <form id="logForm">
        <input id="title" required placeholder="見出し（例: ベースライン特徴量の再検証）" />
        <textarea id="body" rows="3" required placeholder="実行コマンド・結果・判断理由を簡潔に記入"></textarea>
        <button type="submit">EXPERIMENT_LOG.md に追記</button>
        <div id="msg" class="msg"></div>
      </form>
    </section>
  </main>
  <script>
    function esc(s) {
      return String(s).replace(/[&<>"']/g, (c) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[c]));
    }
    async function refresh() {
      const res = await fetch("/api/overview");
      const data = await res.json();
      document.getElementById("ws").textContent = data.workspaceName;
      document.getElementById("sys").textContent = "Node " + data.nodeVersion + " · RAM 空き " + data.memory.freeGb + " / " + data.memory.totalGb + " GB";
      document.getElementById("logHint").textContent = data.usingTemplateFallback
        ? "※サンプル雛形を表示中（初回追記時にルート直下へ EXPERIMENT_LOG.md を新規作成します）"
        : "参照中: " + data.logFileRelative;
      const renderList = (id, items, empty) => {
        const el = document.getElementById(id);
        el.innerHTML = items.length ? items.join("") : "<li>" + esc(empty) + "</li>";
      };
      renderList("logs", data.recentLogs.map((x) => "<li>" + esc(x) + "</li>"), "ログ見出しがありません");
      renderList("decisions", data.decisions.map((d) => "<li>" + esc(d.title) + '<span class="tag">' + esc(d.status) + "</span></li>"), "決定記録がありません");
      renderList("tickets", data.tickets.map((t) => "<li>" + esc(t.id + ": " + t.title) + '<span class="tag ' + esc(t.status) + '">' + esc(t.status) + "</span></li>"), "レビューチケットはありません");
    }
    document.getElementById("logForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = document.getElementById("title").value.trim();
      const body = document.getElementById("body").value.trim();
      const res = await fetch("/api/log", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title, body }),
      });
      const msg = document.getElementById("msg");
      if (res.ok) {
        document.getElementById("title").value = "";
        document.getElementById("body").value = "";
        msg.textContent = "EXPERIMENT_LOG.md に追記しました";
        refresh();
      } else {
        msg.textContent = "追記に失敗しました (" + res.status + ")";
      }
    });
    refresh();
  </script>
</body>
</html>`;
}

export function handleDeskRequest(workspace, req, res) {
  const headers = req.headers || {};
  if (!isAllowedHost(headers.host)) {
    sendJson(res, 403, { error: "forbidden host" });
    return;
  }

  const root = path.resolve(workspace);
  const url = new URL(req.url || "/", "http://127.0.0.1");

  if (req.method === "GET" && url.pathname === "/") {
    res.writeHead(200, { ...SECURITY_HEADERS, "Content-Type": "text/html; charset=utf-8" });
    res.end(renderHtml());
    return;
  }

  if (req.method === "GET" && url.pathname === "/api/overview") {
    sendJson(res, 200, loadOverview(root));
    return;
  }

  if (req.method === "POST" && url.pathname === "/api/log") {
    const contentType = String(headers["content-type"] || "").toLowerCase();
    const fetchSite = String(headers["sec-fetch-site"] || "").toLowerCase();
    const origin = headers.origin;

    if (!contentType.startsWith("application/json")) {
      sendJson(res, 415, { error: "Content-Type must be application/json" });
      return;
    }
    if (!isAllowedOrigin(origin) || (fetchSite && fetchSite !== "same-origin" && fetchSite !== "none")) {
      sendJson(res, 403, { error: "cross-origin write rejected" });
      return;
    }

    const chunks = [];
    let totalBytes = 0;
    let aborted = false;

    req.on("error", () => {
      aborted = true;
    });

    req.on("data", (chunk) => {
      if (aborted) return;
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk), "utf8");
      totalBytes += buf.length;
      if (totalBytes > MAX_BODY_BYTES) {
        aborted = true;
        sendJson(res, 413, { error: "payload too large" });
        if (typeof req.destroy === "function") req.destroy();
        return;
      }
      chunks.push(buf);
    });

    req.on("end", () => {
      if (aborted) return;
      try {
        const raw = Buffer.concat(chunks).toString("utf8");
        const { title, body } = JSON.parse(raw || "{}");
        appendLogEntry(root, title, body);
        sendJson(res, 200, { ok: true });
      } catch (err) {
        sendJson(res, 400, { error: err.message || "invalid request" });
      }
    });
    return;
  }

  sendJson(res, 404, { error: "not found" });
}

export function createDeskServer(workspace) {
  const root = path.resolve(workspace);
  return http.createServer((req, res) => handleDeskRequest(root, req, res));
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const opts = parseArgs(process.argv.slice(2));
  const server = createDeskServer(opts.workspace);
  server.listen(opts.port, "127.0.0.1", () => {
    console.log(`Research Desk listening at http://127.0.0.1:${opts.port}/ (workspace: ${opts.workspace})`);
  });
}
