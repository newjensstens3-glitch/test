const tg = window.Telegram && window.Telegram.WebApp;
if (tg) {
  tg.ready();
  tg.expand();
  if (tg.setHeaderColor) {
    try { tg.setHeaderColor(tg.themeParams.bg_color || "#0d1117"); } catch (_) {}
  }
}

const $ = (id) => document.getElementById(id);
const state = { tf: "5m", busy: false };

async function api(params) {
  const url = "/api?" + new URLSearchParams(params).toString();
  const res = await fetch(url);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Fehler ${res.status}`);
  }
  return data;
}

function showError(msg) {
  const el = $("error");
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = msg;
  el.classList.remove("hidden");
}

async function loadMarkets() {
  try {
    const data = await api({ action: "markets" });
    const sel = $("market");
    sel.innerHTML = "";
    for (const group of data.groups) {
      const og = document.createElement("optgroup");
      og.label = group.label;
      for (const m of group.markets) {
        const o = document.createElement("option");
        o.value = m.symbol;
        o.textContent = m.label;
        og.appendChild(o);
      }
      sel.appendChild(og);
    }
    if (data.horizon_seconds) $("horizon").textContent = `${data.horizon_seconds} s`;
  } catch (err) {
    showError("Märkte konnten nicht geladen werden: " + err.message);
  }
}

function fmt(v, digits = 6) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "–";
  return Number(v).toLocaleString("de-DE", { maximumFractionDigits: digits });
}

function render(d) {
  const dirEl = $("dir");
  dirEl.textContent = d.direction === "WAIT" ? "WAIT" : d.direction;
  dirEl.className = "direction " + d.direction.toLowerCase();

  $("pair").textContent = `${d.symbol} · ${d.timeframe}`;
  $("price").textContent = fmt(d.price, 6);
  $("conf-text").textContent = `${d.confidence} %`;
  $("conf-bar").style.width = `${Math.min(100, d.confidence)}%`;
  $("horizon").textContent = `${d.horizon_seconds} s`;

  const dt = new Date(d.generated_at);
  $("time").textContent = dt.toLocaleTimeString("de-DE");

  const ul = $("reasons");
  ul.innerHTML = "";
  for (const r of d.reasons || []) {
    const li = document.createElement("li");
    li.textContent = r;
    ul.appendChild(li);
  }

  const table = $("ind");
  table.innerHTML = "";
  const ind = d.indicators || {};
  const rows = [
    ["EMA 9", fmt(ind.ema9)],
    ["EMA 21", fmt(ind.ema21)],
    ["EMA 50", fmt(ind.ema50)],
    ["RSI (14)", fmt(ind.rsi14, 2)],
    ["MACD-Histogramm", fmt(ind.macd_hist, 8)],
    ["ATR (14)", fmt(ind.atr14, 8)],
    ["Mikro-Return %", fmt(ind.micro_return_pct, 4)],
    ["Score", fmt(d.score, 4)],
  ];
  for (const [k, v] of rows) {
    const tr = document.createElement("tr");
    const td1 = document.createElement("td");
    td1.textContent = k;
    const td2 = document.createElement("td");
    td2.textContent = v;
    tr.append(td1, td2);
    table.appendChild(tr);
  }

  $("result").classList.remove("hidden");
}

async function analyze() {
  if (state.busy) return;
  state.busy = true;
  const btn = $("analyze");
  btn.disabled = true;
  btn.textContent = "Analysiere …";
  showError(null);
  try {
    const symbol = $("market").value;
    const d = await api({ action: "signal", symbol, tf: state.tf });
    render(d);
  } catch (err) {
    showError(err.message);
  } finally {
    state.busy = false;
    btn.disabled = false;
    btn.textContent = "Analysieren";
  }
}

for (const b of document.querySelectorAll("#tf button")) {
  b.addEventListener("click", () => {
    state.tf = b.dataset.tf;
    for (const x of document.querySelectorAll("#tf button")) x.classList.remove("active");
    b.classList.add("active");
  });
}

$("analyze").addEventListener("click", analyze);

loadMarkets();
