"""Vercel-Function: /api  (Marktliste, Signal, Health)

Self-contained (nur httpx als Abhängigkeit), damit die Function ohne
zusätzliche Bundles oder Import-Pfade auf Vercel läuft.

Endpunkte:
    GET /api?action=markets
    GET /api?action=signal&symbol=BTCUSDT&tf=5m
    GET /api?action=health
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from typing import Sequence
from urllib.parse import parse_qs, urlparse

import httpx

# --------------------------------------------------------------------------
# Konfiguration
# --------------------------------------------------------------------------

BINANCE_URL = "https://data-api.binance.vision/api/v3/klines"
TWELVE_URL = "https://api.twelvedata.com/time_series"

CRYPTO_MARKETS = {
    "BTCUSDT": "Bitcoin / USDT",
    "ETHUSDT": "Ethereum / USDT",
    "SOLUSDT": "Solana / USDT",
    "BNBUSDT": "BNB / USDT",
    "XRPUSDT": "XRP / USDT",
}

FOREX_MARKETS = {
    "EUR/USD": "Euro / US-Dollar",
    "GBP/USD": "Pfund / US-Dollar",
    "USD/JPY": "US-Dollar / Yen",
    "XAU/USD": "Gold / US-Dollar",
}

TIMEFRAMES = ("1m", "5m", "10m", "15m")
BINANCE_TF = {"1m": "1m", "5m": "5m", "15m": "15m"}
TWELVE_TF = {"1m": "1min", "5m": "5min", "10m": "1min", "15m": "15min"}

HORIZON_SECONDS = 30
THRESHOLD = 0.20
CACHE_TTL = 5.0


# --------------------------------------------------------------------------
# Indikatoren
# --------------------------------------------------------------------------

def ema(values: Sequence[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(float(v) * k + out[-1] * (1.0 - k))
    return out


def rsi(closes: Sequence[float], period: int = 14) -> list[float]:
    n = len(closes)
    out = [50.0] * n
    if n <= period:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, n)]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, n)]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period

    def _rsi(g: float, l: float) -> float:
        if l == 0.0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + g / l)

    out[period] = _rsi(avg_g, avg_l)
    for i in range(period, n - 1):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        out[i + 1] = _rsi(avg_g, avg_l)
    return out


def macd_hist(closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9) -> list[float]:
    ef = ema(closes, fast)
    es = ema(closes, slow)
    line = [a - b for a, b in zip(ef, es)]
    sig = ema(line, signal)
    return [a - b for a, b in zip(line, sig)]


def atr(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], period: int = 14) -> list[float]:
    n = len(closes)
    if n == 0:
        return []
    trs = []
    for i in range(n):
        if i == 0:
            trs.append(highs[i] - lows[i])
        else:
            trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    if n < period:
        mean = sum(trs) / n
        return [mean] * n
    first = sum(trs[:period]) / period
    out = [first] * n
    for i in range(period, n):
        out[i] = (out[i - 1] * (period - 1) + trs[i]) / period
    return out


def linreg_slope(values: Sequence[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n
    num = sum((i - x_mean) * (v - y_mean) for i, v in enumerate(values))
    den = sum((i - x_mean) ** 2 for i in range(n))
    return num / den if den else 0.0


def clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def stdev(values: Sequence[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    m = sum(values) / n
    return math.sqrt(sum((v - m) ** 2 for v in values) / n)


# --------------------------------------------------------------------------
# Marktdaten (mit kleinem In-Memory-Cache pro warmer Function-Instanz)
# --------------------------------------------------------------------------

_cache: dict[tuple, tuple[float, list[dict]]] = {}


def _cached(key: tuple) -> list[dict] | None:
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    return None


def _store(key: tuple, value: list[dict]) -> list[dict]:
    _cache[key] = (time.time(), value)
    return value


def is_crypto(symbol: str) -> bool:
    return symbol.upper() in CRYPTO_MARKETS


def _k(t, o, h, l, c, v) -> dict:
    return {"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v)}


async def binance_klines(symbol: str, interval: str, limit: int) -> list[dict]:
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(
            BINANCE_URL,
            params={"symbol": symbol.upper(), "interval": interval, "limit": limit},
        )
        r.raise_for_status()
        rows = r.json()
    return [_k(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows]


async def twelve_klines(symbol: str, interval: str, outputsize: int) -> list[dict]:
    key = os.getenv("TWELVE_DATA_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "TWELVE_DATA_API_KEY fehlt – Forex-Märkte brauchen einen kostenlosen Key von twelvedata.com"
        )
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(
            TWELVE_URL,
            params={
                "symbol": symbol,
                "interval": interval,
                "outputsize": outputsize,
                "apikey": key,
                "format": "JSON",
            },
        )
        r.raise_for_status()
        data = r.json()
    if data.get("status") == "error":
        raise RuntimeError(data.get("message", "Twelve-Data-Fehler"))
    rows = list(reversed(data["values"]))
    out = []
    for row in rows:
        dt = datetime.fromisoformat(row["datetime"]).replace(tzinfo=timezone.utc)
        out.append(
            _k(dt.timestamp() * 1000, row["open"], row["high"], row["low"], row["close"], row.get("volume") or 0)
        )
    return out


def resample(candles: list[dict], minutes: int) -> list[dict]:
    """Aggregiert Kerzen, z. B. 1m -> 10m."""
    if minutes <= 1:
        return candles
    width = minutes * 60_000
    buckets: dict[int, dict] = {}
    for c in candles:
        key = (c["t"] // width) * width
        b = buckets.get(key)
        if b is None:
            buckets[key] = dict(c, t=key)
        else:
            b["h"] = max(b["h"], c["h"])
            b["l"] = min(b["l"], c["l"])
            b["c"] = c["c"]
            b["v"] += c["v"]
    return [buckets[k] for k in sorted(buckets)]


async def fetch_candles(symbol: str, timeframe: str) -> list[dict]:
    key = ("candles", symbol, timeframe)
    if (hit := _cached(key)) is not None:
        return hit
    if is_crypto(symbol):
        if timeframe == "10m":
            candles = resample(await binance_klines(symbol, "1m", 1000), 10)
        else:
            candles = await binance_klines(symbol, BINANCE_TF[timeframe], 200)
    else:
        if timeframe == "10m":
            candles = resample(await twelve_klines(symbol, "1min", 1000), 10)
        else:
            candles = await twelve_klines(symbol, TWELVE_TF[timeframe], 200)
    return _store(key, candles)


async def fetch_micro(symbol: str) -> list[dict]:
    """Kürzeste verfügbare Kerzen für das 30-Sekunden-Momentum."""
    key = ("micro", symbol)
    if (hit := _cached(key)) is not None:
        return hit
    if is_crypto(symbol):
        micro = await binance_klines(symbol, "1s", 90)
    else:
        micro = await twelve_klines(symbol, "1min", 5)
    return _store(key, micro)


# --------------------------------------------------------------------------
# Signal
# --------------------------------------------------------------------------

async def analyze(symbol: str, timeframe: str) -> dict:
    candles = await fetch_candles(symbol, timeframe)
    if len(candles) < 30:
        raise RuntimeError("Zu wenig Kerzendaten für eine Analyse")

    closes = [c["c"] for c in candles]
    highs = [c["h"] for c in candles]
    lows = [c["l"] for c in candles]
    price = closes[-1]

    e9 = ema(closes, 9)[-1]
    e21 = ema(closes, 21)[-1]
    e50 = ema(closes, 50)[-1] if len(closes) >= 50 else e21
    r = rsi(closes, 14)[-1]
    hist = macd_hist(closes)
    mh = hist[-1]
    mh_prev = hist[-2] if len(hist) > 1 else 0.0
    a = atr(highs, lows, closes, 14)[-1]
    a_safe = a if a > 0 else price * 1e-5
    slope = linreg_slope(closes[-10:])

    # Trendkontext (0.85)
    s_ema = clamp((e9 - e21) / a_safe) * 0.30
    s_price = clamp((price - e21) / a_safe) * 0.15
    s_slope = clamp(slope / a_safe * 5.0) * 0.15
    s_macd = clamp((mh - mh_prev) / a_safe) * 0.15
    s_rsi = clamp((r - 50.0) / 25.0) * 0.10

    # Mikro-Momentum für den 30-Sekunden-Horizont (0.25)
    micro = await fetch_micro(symbol)
    micro_closes = [c["c"] for c in micro]
    micro_return = 0.0
    micro_z = 0.0
    if len(micro_closes) >= 3:
        window = micro_closes[-31:] if len(micro_closes) > 31 else micro_closes
        micro_return = window[-1] / window[0] - 1.0
        rets = [window[i] / window[i - 1] - 1.0 for i in range(1, len(window))]
        vol = stdev(rets)
        if vol > 1e-12:
            micro_z = micro_return / (vol * math.sqrt(len(rets)))
    s_micro = math.tanh(micro_z / 2.0) * 0.25

    score = clamp(s_ema + s_price + s_slope + s_macd + s_rsi + s_micro)
    if score >= THRESHOLD:
        direction = "LONG"
    elif score <= -THRESHOLD:
        direction = "SHORT"
    else:
        direction = "WAIT"
    confidence = round(min(100.0, abs(score) * 100.0), 1)

    reasons = [
        f"EMA9 {e9:.6g} {'über' if e9 > e21 else 'unter'} EMA21 {e21:.6g} (Trend {'aufwärts' if e9 > e21 else 'abwärts'})",
        f"Kurs {price:.6g} {'über' if price > e21 else 'unter'} EMA21",
        f"RSI(14) {r:.1f} – {'überkauft' if r > 70 else 'überverkauft' if r < 30 else 'neutral bis Momentum'}",
        f"MACD-Histogramm {'steigend' if mh > mh_prev else 'fallend'} ({mh:+.6g})",
        f"Mikro-Momentum letzte ~30s: {micro_return * 100:+.3f}% (z={micro_z:+.2f})",
        f"ATR(14) {a:.6g} – erwartete Bewegung im Rauschen",
    ]

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "horizon_seconds": HORIZON_SECONDS,
        "direction": direction,
        "score": round(score, 4),
        "confidence": confidence,
        "price": price,
        "indicators": {
            "ema9": round(e9, 8),
            "ema21": round(e21, 8),
            "ema50": round(e50, 8),
            "rsi14": round(r, 2),
            "macd_hist": round(mh, 8),
            "atr14": round(a, 8),
            "slope": round(slope, 8),
            "micro_return_pct": round(micro_return * 100, 4),
            "micro_z": round(micro_z, 3),
            "score_components": {
                "ema": round(s_ema, 3),
                "price": round(s_price, 3),
                "slope": round(s_slope, 3),
                "macd": round(s_macd, 3),
                "rsi": round(s_rsi, 3),
                "micro": round(s_micro, 3),
            },
        },
        "reasons": reasons,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def list_markets() -> dict:
    return {
        "timeframes": list(TIMEFRAMES),
        "horizon_seconds": HORIZON_SECONDS,
        "groups": [
            {
                "label": "Krypto (Binance Spot)",
                "markets": [{"symbol": s, "label": label} for s, label in CRYPTO_MARKETS.items()],
            },
            {
                "label": "Forex / Gold",
                "markets": [{"symbol": s, "label": label} for s, label in FOREX_MARKETS.items()],
            },
        ],
    }


# --------------------------------------------------------------------------
# Routing
# --------------------------------------------------------------------------

def handle_api(action: str, params: dict[str, str]) -> tuple[int, dict]:
    action = (action or "").strip().lower()
    try:
        if action == "markets":
            return 200, list_markets()
        if action == "health":
            return 200, {"status": "ok"}
        if action == "signal":
            symbol = (params.get("symbol") or "").strip().upper().replace("-", "/")
            tf = (params.get("tf") or "5m").strip()
            if tf not in TIMEFRAMES:
                return 400, {"detail": "tf muss 1m, 5m, 10m oder 15m sein"}
            if not symbol:
                return 400, {"detail": "symbol fehlt"}
            return 200, asyncio.run(analyze(symbol, tf))
        return 400, {"detail": f"Unbekannte action '{action}'. Erlaubt: markets, signal, health"}
    except Exception as exc:  # Datenquelle nicht erreichbar, Key fehlt usw.
        return 502, {"detail": str(exc)}


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (Vercel/BaseHTTPRequestHandler-Konvention)
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        params = {k: v[0] for k, v in qs.items()}
        action = params.get("action", "")
        if not action:
            # Toleranz, falls der Pfad doch als /api/signal usw. ankommt
            tail = parsed.path.rstrip("/").split("/")[-1]
            if tail in ("signal", "markets", "health"):
                action = tail
        status, payload = handle_api(action, params)
        self._send(status, payload)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        print("[api] " + (fmt % args))
