# Marktanalyse-Bot für Vercel (Telegram Mini App)

Telegram-Bot, der per `/start` eine Mini App öffnet. In der Mini App wählst du **Markt** (Krypto oder Forex/Gold) und **Zeitrahmen** (1m / 5m / 10m / 15m) und bekommst ein Signal für die nächsten **~30 Sekunden**: `LONG`, `SHORT` oder `WAIT` – mit Konfidenz, Preis und den Indikatoren, die dazu geführt haben. Gehandelt wird manuell in einer separaten App (z. B. Fomo).

Alles läuft serverless auf Vercel: statisches Frontend aus `public/`, zwei Python-Functions (`api/index.py`, `api/webhook.py`). Kein Dauerprozess, kein Polling – der Bot arbeitet per **Telegram-Webhook**.

## Aufbau

```
forex-crypto-bot/
├── api/
│   ├── index.py            # GET /api?action=markets|signal|health   (Analyse, Binance/Twelve Data)
│   └── webhook.py          # POST /api/webhook                      (Telegram → /start → Mini-App-Button)
├── public/
│   ├── index.html          # Mini App
│   ├── app.js
│   └── style.css
├── scripts/
│   ├── dev.py              # lokaler Server, imitiert das Vercel-Routing
│   └── set_webhook.py      # registriert Webhook + Menü-Button bei Telegram
├── vercel.json
├── requirements.txt        # einzige Abhängigkeit: httpx
└── .env.example
```

## Deployment auf Vercel

### 1. Projekt deployen

**Variante A – Vercel CLI** (im Ordner `forex-crypto-bot`):
```powershell
npm i -g vercel
vercel            # Preview
vercel --prod     # Produktion → https://<projekt>.vercel.app
```

**Variante B – GitHub:** Repo pushen und auf [vercel.com/new](https://vercel.com/new) importieren. Framework Preset: **Other**, Build Command leer, Output Directory leer lassen. `public/` wird automatisch als Static ausgeliefert, `api/*.py` werden Functions.

### 2. Environment Variables setzen (Vercel → Project → Settings → Environment Variables)

| Variable | Pflicht | Zweck |
|---|---|---|
| `BOT_TOKEN` | ja | Token von [@BotFather](https://t.me/BotFather) |
| `WEBAPP_URL` | nein | eigene Domain für die Mini App; leer = `https://<projekt>.vercel.app` (aus `VERCEL_PROJECT_PRODUCTION_URL`) |
| `TWELVE_DATA_API_KEY` | nur für Forex/Gold | kostenloser Key von twelvedata.com |
| `TELEGRAM_WEBHOOK_SECRET` | nein | Secret, das Telegram im Header `X-Telegram-Bot-Api-Secret-Token` mitschickt |

Nach dem Setzen der Variablen **neu deployen** (`vercel --prod` oder Redeploy im Dashboard).

### 3. Webhook registrieren

Einmalig lokal (du brauchst `BOT_TOKEN` in `.env` oder der Umgebung – `WEBAPP_URL` optional):
```powershell
pip install httpx
python scripts/set_webhook.py https://dein-projekt.vercel.app
```
Das setzt `setWebhook` auf `https://dein-projekt.vercel.app/api/webhook`, setzt den Menü-Button „Analyse“ und gibt `getWebhookInfo` aus (dort sollte die URL stehen, `pending_update_count: 0`).

Falls du vorher Polling genutzt hast: Der `setWebhook`-Aufruf löst das ab (ein aktiver Webhook deaktiviert Polling).

### 4. Testen

- `https://dein-projekt.vercel.app/` → Mini App öffnet sich (im Browser ohne Telegram-Kontext nutzbar).
- `https://dein-projekt.vercel.app/api?action=health` → `{"status":"ok"}`.
- In Telegram `/start` → Button „Analyse öffnen“ → Mini App.

> Mini Apps in Telegram müssen per **https** geladen werden; Vercel liefert das automatisch. Der Button in der Bot-Nachricht ist eine `web_app`-URL und funktioniert in Privatchats.

## Lokale Entwicklung

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/dev.py            # http://localhost:8000
```

`scripts/dev.py` bildet dasselbe Routing wie Vercel nach (`/` → `public/index.html`, `/api?action=...` → `handle_api`, `/api/webhook` → `process_update`) und lädt `.env`. Alternativ `vercel dev`.

## API

| Route | Zweck |
|---|---|
| `GET /api?action=markets` | Märkte, Zeitrahmen, Horizont |
| `GET /api?action=signal&symbol=BTCUSDT&tf=5m` | Analyse-JSON |
| `GET /api?action=health` | Healthcheck |
| `POST /api/webhook` | Telegram-Webhook (nur von Telegram aufgerufen) |
| `GET /` + `/app.js`, `/style.css` | Mini App aus `public/` |

`symbol`: `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `BNBUSDT`, `XRPUSDT` oder `EUR/USD`, `GBP/USD`, `USD/JPY`, `XAU/USD`.
`tf`: `1m`, `5m`, `10m`, `15m`.

## Datenquellen

| Markt | Quelle | Key nötig? |
|---|---|---|
| Krypto (USDT-Paare) | Binance Public API (`data-api.binance.vision`), 1s/1m/5m/15m-Kerzen | nein |
| EUR/USD, GBP/USD, USD/JPY, XAU/USD | Twelve Data (`time_series`) | ja, kostenlos auf twelvedata.com |

`10m` ist bei Binance kein natives Intervall und bei Twelve Data nicht im Free-Tier – der Server aggregiert 1m-Kerzen zu 10m-Kerzen. Twelve Data Free-Tier: 8 Requests/Minute, 800/Tag – bei Forex entsprechend sparsam klicken.

## Signal-Logik (`api/index.py`)

Score in `[-1, +1]`, Schwellen bei ±0.20:

| Komponente | Gewicht | Bedeutung |
|---|---|---|
| EMA9 vs. EMA21, normiert auf ATR | 0.30 | Trendrichtung |
| Kurs vs. EMA21, normiert auf ATR | 0.15 | Position zum Trend |
| Regressionssteigung der letzten 10 Kerzen | 0.15 | Trendstärke |
| Veränderung des MACD-Histogramms | 0.15 | Momentum-Beschleunigung |
| RSI(14) um 50 | 0.10 | Momentum-Neigung |
| Mikro-Momentum (1s-Kerzen, letzte ~30 s, z-score) | 0.25 | kurzfristiger Impuls für den 30s-Horizont |

- `score >= +0.20` → **LONG**, `score <= -0.20` → **SHORT**, sonst **WAIT**
- Konfidenz = `|score| * 100`

Die Mikro-Komponente ist der eigentliche 30-Sekunden-Teil, der Rest ist Kontext. Für Forex gibt es nur 1m-Kerzen, dort ist das Mikro-Fenster gröber.

**Wichtig:** 30 Sekunden in die Zukunft ist bei liquiden Märkten größtenteils Rauschen. Das Modell ist eine Momentum-Heuristik, kein Hellseher – die Konfidenz ist ein Score, keine Trefferwahrscheinlichkeit. Vor echtem Geld: mit historischen 1s-Daten backtesten.

## Anpassen

- Märkte: `CRYPTO_MARKETS` / `FOREX_MARKETS` oben in `api/index.py`
- Gewichte / Schwelle: `analyze()` bzw. `THRESHOLD` in `api/index.py`
- Horizon: `HORIZON_SECONDS` in `api/index.py` und `fetch_micro` (Fenster) anpassen
- Auto-Refresh in der Mini App: in `public/app.js` per `setInterval` `analyze()` ergänzen
- Hinweis: Der In-Memory-Cache (`_cache`) lebt nur pro warmer Function-Instanz – das ist gewollt und unabhängig von Kaltstarts.
