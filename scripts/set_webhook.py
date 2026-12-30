"""Registriert den Telegram-Webhook und setzt optional den Menü-Button.

Nutzung:
    python scripts/set_webhook.py https://dein-projekt.vercel.app

Liest BOT_TOKEN, WEBAPP_URL (optional) und TELEGRAM_WEBHOOK_SECRET (optional)
aus .env oder der Umgebung.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
TELEGRAM_API = "https://api.telegram.org"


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


def main() -> None:
    load_env()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN fehlt (.env oder Umgebung)")

    base = (sys.argv[1] if len(sys.argv) > 1 else os.getenv("WEBAPP_URL", "")).strip().rstrip("/")
    if not base.startswith("https://"):
        raise SystemExit("Nutzung: python scripts/set_webhook.py https://dein-projekt.vercel.app")

    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    payload: dict = {
        "url": f"{base}/api/webhook",
        "allowed_updates": ["message", "edited_message"],
        "drop_pending_updates": True,
    }
    if secret:
        payload["secret_token"] = secret

    with httpx.Client(timeout=20) as client:
        r = client.post(f"{TELEGRAM_API}/bot{token}/setWebhook", json=payload)
        print("setWebhook:", r.status_code, r.text)

        r = client.post(
            f"{TELEGRAM_API}/bot{token}/setChatMenuButton",
            json={"menu_button": {"type": "web_app", "text": "Analyse", "web_app": {"url": base}}},
        )
        print("setChatMenuButton:", r.status_code, r.text)

        r = client.get(f"{TELEGRAM_API}/bot{token}/getWebhookInfo")
        print("getWebhookInfo:", r.text)


if __name__ == "__main__":
    main()
