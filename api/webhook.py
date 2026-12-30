"""Vercel-Function: POST /api/webhook  (Telegram-Webhook)

Self-contained (nur httpx). Telegram schickt Updates per POST; wir antworten
auf /start & Co. mit einem Inline-Button, der die Mini App öffnet.

Der Webhook wird per scripts/set_webhook.py registriert.
"""
from __future__ import annotations

import json
import os
import traceback
from http.server import BaseHTTPRequestHandler

import httpx

TELEGRAM_API = "https://api.telegram.org"

START_TEXT = (
    "Marktanalyse für Krypto & Forex.\n"
    "Markt und Zeitrahmen wählen – Signal für die nächsten ~30 Sekunden "
    "(LONG / SHORT / WAIT)."
)


def _base_url() -> str:
    """Öffentliche URL der Mini App.

    Reihenfolge: WEBAPP_URL (eigene Domain) -> Vercel-Produktionsdomain.
    """
    url = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
    if url:
        return url
    host = (
        os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
        or os.getenv("VERCEL_URL", "").strip()
    )
    return f"https://{host}" if host else ""


def send_start_button(chat_id: int, token: str) -> None:
    base = _base_url()
    if not base.startswith("https://"):
        raise RuntimeError("Keine öffentliche https-URL bekannt (WEBAPP_URL setzen)")
    payload = {
        "chat_id": chat_id,
        "text": START_TEXT,
        "reply_markup": {
            "inline_keyboard": [[{"text": "📈 Analyse öffnen", "web_app": {"url": base}}]]
        },
    }
    with httpx.Client(timeout=10) as client:
        r = client.post(f"{TELEGRAM_API}/bot{token}/sendMessage", json=payload)
        r.raise_for_status()


def process_update(update: dict) -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        return
    message = update.get("message") or update.get("edited_message") or {}
    text = (message.get("text") or "").strip()
    chat_id = (message.get("chat") or {}).get("id")
    if not chat_id or not text.startswith("/"):
        return
    command = text.split()[0].split("@")[0].lower()
    if command in ("/start", "/help", "/app"):
        send_start_button(int(chat_id), token)


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 – schneller Erreichbarkeitscheck
        self._json(200, {"status": "webhook ready", "url": _base_url() or None})

    def do_POST(self) -> None:  # noqa: N802
        secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
        if secret and self.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
            self._json(401, {"ok": False, "detail": "unauthorized"})
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            update = json.loads(raw or b"{}")
        except Exception:
            self._json(400, {"ok": False, "detail": "invalid json"})
            return

        try:
            process_update(update)
        except Exception as exc:
            traceback.print_exc()
            self._json(500, {"ok": False, "detail": str(exc)})
            return
        self._json(200, {"ok": True})

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        print("[webhook] " + (fmt % args))
