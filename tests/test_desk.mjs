import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { formatLocalDate, handleDeskRequest } from "../tools/desk_server.mjs";

function invoke(workspace, { method = "GET", url = "/", headers = {}, chunks = null }) {
  return new Promise((resolve) => {
    const req = new EventEmitter();
    req.method = method;
    req.url = url;
    req.headers = { host: "127.0.0.1:18780", ...headers };
    req.destroyed = false;
    req.destroy = () => {
      req.destroyed = true;
    };
    const res = {
      statusCode: 0,
      headers: {},
      body: "",
      writeHead(code, hdrs = {}) {
        this.statusCode = code;
        this.headers = hdrs;
      },
      end(chunk = "") {
        this.body += chunk;
        resolve(this);
      },
    };
    handleDeskRequest(workspace, req, res);
    if (chunks !== null) {
      for (const ch of chunks) {
        if (req.destroyed) break;
        req.emit("data", ch);
      }
      if (!req.destroyed) req.emit("end");
    }
  });
}

test("Research Desk serves overview, appends UTF-8 chunks, and enforces CSRF/Host/size limits", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "desk-test-"));
  fs.writeFileSync(
    path.join(tmp, "DECISIONS.md"),
    "# DECISIONS\n\n## D-001: Split code and data\n- **Status**: Accepted\n",
    "utf8"
  );
  fs.writeFileSync(
    path.join(tmp, "EXPERIMENT_LOG.md"),
    "# LOG\n\n## 2026-12-20 Initial baseline\nDone.\n",
    "utf8"
  );

  try {
    // 1. HTML + security headers
    const htmlRes = await invoke(tmp, { method: "GET", url: "/" });
    assert.equal(htmlRes.statusCode, 200);
    assert.match(htmlRes.body, /Research Desk/);
    assert.equal(htmlRes.headers["X-Content-Type-Options"], "nosniff");

    // 2. DNS rebinding host rejection
    const badHost = await invoke(tmp, { method: "GET", url: "/api/overview", headers: { host: "evil.example.com" } });
    assert.equal(badHost.statusCode, 403);

    // 3. Overview works
    const ovRes = await invoke(tmp, { method: "GET", url: "/api/overview" });
    assert.equal(ovRes.statusCode, 200);
    const ov = JSON.parse(ovRes.body);
    assert.equal(ov.decisions.length, 1);
    assert.equal(ov.recentLogs[0], "2026-12-20 Initial baseline");

    // 4. Localhost CSRF blocked (wrong Content-Type and cross-site Origin)
    const noJson = await invoke(tmp, {
      method: "POST",
      url: "/api/log",
      headers: { "content-type": "text/plain" },
      chunks: [Buffer.from('{"title":"x","body":"y"}')],
    });
    assert.equal(noJson.statusCode, 415);

    const crossOrigin = await invoke(tmp, {
      method: "POST",
      url: "/api/log",
      headers: {
        "content-type": "application/json",
        origin: "https://attacker.example",
        "sec-fetch-site": "cross-site",
      },
      chunks: [Buffer.from('{"title":"injected","body":"malicious"}')],
    });
    assert.equal(crossOrigin.statusCode, 403);

    // 5. Payload > 64KB rejected with 413 and does NOT write to disk
    const huge = await invoke(tmp, {
      method: "POST",
      url: "/api/log",
      headers: { "content-type": "application/json", origin: "http://127.0.0.1:18780" },
      chunks: [Buffer.alloc(70000, 0x61)],
    });
    assert.equal(huge.statusCode, 413);

    // 6. Multibyte Japanese UTF-8 split mid-character across TCP chunks decodes cleanly
    const payloadBuf = Buffer.from(JSON.stringify({ title: "日本語見出し", body: "チャンク境界テスト成功" }), "utf8");
    const splitAt = payloadBuf.indexOf(Buffer.from("本")) + 1; // intentionally cut inside 3-byte UTF-8 char
    const okPost = await invoke(tmp, {
      method: "POST",
      url: "/api/log",
      headers: { "content-type": "application/json", origin: "http://127.0.0.1:18780", "sec-fetch-site": "same-origin" },
      chunks: [payloadBuf.subarray(0, splitAt), payloadBuf.subarray(splitAt)],
    });
    assert.equal(okPost.statusCode, 200);

    const updatedLog = fs.readFileSync(path.join(tmp, "EXPERIMENT_LOG.md"), "utf8");
    assert.match(updatedLog, new RegExp(`## ${formatLocalDate()} 日本語見出し`));
    assert.match(updatedLog, /チャンク境界テスト成功/);
    assert.doesNotMatch(updatedLog, /injected/);

    // 7. Invalid JSON returns 400 and unknown route returns 404
    const badJson = await invoke(tmp, {
      method: "POST",
      url: "/api/log",
      headers: { "content-type": "application/json" },
      chunks: [Buffer.from("{broken")],
    });
    assert.equal(badJson.statusCode, 400);

    const notFound = await invoke(tmp, { method: "GET", url: "/api/unknown" });
    assert.equal(notFound.statusCode, 404);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
