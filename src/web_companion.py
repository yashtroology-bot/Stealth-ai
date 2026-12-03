from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MOBILE_HUD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>DSA & Meeting Copilot — Companion View</title>
<style>
  :root { color-scheme: dark; }
  body {
    margin: 0; padding: 14px;
    background: #080c16; color: #e2e8f0;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  }
  .bar {
    display: flex; justify-content: space-between; align-items: center;
    font-size: 12px; color: #94a3b8; margin-bottom: 10px;
    padding-bottom: 8px; border-bottom: 1px solid #1e293b;
  }
  .badge {
    background: #064e3b; color: #6ee7b7; padding: 3px 9px;
    border-radius: 999px; font-weight: 700; font-size: 11px;
  }
  .q-box {
    background: #0f172a; border-left: 3px solid #38bdf8;
    padding: 8px 12px; border-radius: 6px; font-size: 13px;
    color: #bae6fd; margin-bottom: 12px; max-height: 80px; overflow-y: auto;
  }
  .ans-box {
    background: #0b1120; border: 1px solid #1e293b;
    padding: 14px; border-radius: 10px; font-size: 15px;
    line-height: 1.55;
  }
  h2 {
    margin: 12px 0 6px 0; padding: 5px 10px; font-size: 15px;
    background: rgba(14, 116, 144, 0.25); border-left: 4px solid #38bdf8;
    border-radius: 5px; color: #f8fafc;
  }
  pre {
    background: #020617; border: 1px solid #334155; border-radius: 8px;
    padding: 10px 12px; overflow-x: auto; font-size: 13px; line-height: 1.45;
    color: #a5f3fc; font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  }
  code {
    background: #1e293b; color: #7dd3fc; padding: 1px 5px; border-radius: 4px;
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.92em;
  }
  pre code { background: transparent; padding: 0; color: inherit; }
  strong { color: #fde047; }
</style>
</head>
<body>
  <div class="bar">
    <span id="status">Connecting...</span>
    <span class="badge" id="meta">READY</span>
  </div>
  <div class="q-box" id="question">Waiting for DSA problem or interviewer question...</div>
  <div class="ans-box" id="answer">Step-by-Step explanation, Optimal Code, Dry Run & Complexity will stream here.</div>
<script>
  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }
  function renderMd(t) {
    const blocks = [];
    let w = t.replace(/```([a-zA-Z0-9_+#\\-]*)\\n?([\\s\\S]*?)```/g, (_, lang, code) => {
      const idx = blocks.length;
      blocks.push("<pre><code>" + esc(code.trim()) + "</code></pre>");
      return "@@CB_" + idx + "@@";
    });
    w = esc(w)
      .replace(/^##+\\s+(.+)$/gm, "<h2>$1</h2>")
      .replace(/\\*\\*(.+?)\\*\\*/g, "<strong>$1</strong>")
      .replace(/`([^`\\n]+)`/g, "<code>$1</code>")
      .replace(/\\n/g, "<br/>");
    blocks.forEach((b, idx) => { w = w.replace("@@CB_" + idx + "@@", b); });
    return w;
  }
  async function poll() {
    try {
      const r = await fetch('/state', { cache: 'no-store' });
      const d = await r.json();
      document.getElementById('status').textContent = d.status || 'Ready';
      document.getElementById('meta').textContent = d.badge || 'LIVE';
      document.getElementById('question').textContent = d.question || 'Waiting...';
      document.getElementById('answer').innerHTML = renderMd(d.answer || 'Ready.');
    } catch (e) {}
  }
  setInterval(poll, 350);
  poll();
</script>
</body>
</html>
"""


class CompanionWebServer:
    """
    Optional zero-PC-footprint companion web view (`http://<LAN-IP>:8765`)
    so you can also view DSA solutions, code, dry runs & spoken bullets on your phone.
    """

    def __init__(self, port: int = 8765) -> None:
        self.port = port
        self._lock = threading.Lock()
        self._state = {
            "status": "Starting...",
            "badge": "STEALTH",
            "question": "Waiting for DSA problem or spoken question...",
            "answer": "Ready — Copy any LeetCode problem (Ctrl+Shift+V) or start listening.",
        }
        self._server: ThreadingHTTPServer | None = None

    def update(
        self,
        *,
        status: str | None = None,
        badge: str | None = None,
        question: str | None = None,
        answer: str | None = None,
    ) -> None:
        with self._lock:
            if status is not None:
                self._state["status"] = status
            if badge is not None:
                self._state["badge"] = badge
            if question is not None:
                self._state["question"] = question
            if answer is not None:
                self._state["answer"] = answer

    def get_snapshot(self) -> dict[str, str]:
        with self._lock:
            return dict(self._state)

    @staticmethod
    def get_lan_ip() -> str:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                return s.getsockname()[0]
        except Exception:
            return "127.0.0.1"

    def start(self) -> str | None:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                if self.path.startswith("/state"):
                    body = json.dumps(parent.get_snapshot()).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    body = MOBILE_HUD_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(body)

        try:
            ThreadingHTTPServer.allow_reuse_address = True
            self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
            t = threading.Thread(
                target=self._server.serve_forever, name="CompanionWebThread", daemon=True
            )
            t.start()
            return f"http://{self.get_lan_ip()}:{self.port}"
        except Exception:
            return None

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
