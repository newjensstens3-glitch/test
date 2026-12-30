"""Lokaler Entwicklungsserver (ohne Node/Vercel CLI).

Imitiert das Vercel-Setup:
    /                    -> public/index.html
    /<datei>             -> public/<datei>
    /api?action=...      -> api/index.py (handle_api)
    /api/webhook         -> api/webhook.py (process_update)

Start:
    python scripts/dev.py            # http://localhost:8000
"""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
sys.path.insert(0, str(ROOT))


def load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()

from api.index import handle_api  # noqa: E402
from api.webhook import process_update  # noqa: E402

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


class DevHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api" or parsed.path.startswith("/api/"):
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            action = params.get("action") or parsed.path.rstrip("/").split("/")[-1]
            if action == "webhook":
                self._send(200, {"status": "webhook ready"}, "application/json; charset=utf-8")
                return
            status, payload = handle_api(action, params)
            self._send(status, payload, "application/json; charset=utf-8")
            return
        self._static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path.rstrip("/") != "/api/webhook":
            self._send(404, {"detail": "not found"}, "application/json; charset=utf-8")
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            update = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            self._send(400, {"ok": False, "detail": "invalid json"}, "application/json; charset=utf-8")
            return
        try:
            process_update(update)
        except Exception as exc:  # z. B. BOT_TOKEN fehlt / Telegram nicht erreichbar
            self._send(500, {"ok": False, "detail": str(exc)}, "application/json; charset=utf-8")
            return
        self._send(200, {"ok": True}, "application/json; charset=utf-8")

    def _static(self, path: str) -> None:
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        file = (PUBLIC / rel).resolve()
        try:
            file.relative_to(PUBLIC.resolve())
        except ValueError:
            self._send(404, {"detail": "not found"}, "application/json; charset=utf-8")
            return
        if not file.is_file():
            self._send(404, {"detail": "not found"}, "application/json; charset=utf-8")
            return
        mime = MIME.get(file.suffix, "application/octet-stream")
        self._send(200, file.read_bytes(), mime)

    def _send(self, status: int, body, ctype: str) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args) -> None:
        print("[dev]", fmt % args)


def main() -> None:
    port = int(os.getenv("PORT", "8000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), DevHandler)
    print(f"Dev-Server läuft: http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbeendet")


if __name__ == "__main__":
    main()
