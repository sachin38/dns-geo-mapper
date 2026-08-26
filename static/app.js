"use strict";

/* ---------------- boot sequence ---------------- */
const BOOT_LINES = [
  ["DNS-GEO INTELLIGENCE TERMINAL v1.1", "dim"],
  ["> ESTABLISHING SECURE CONNECTION", "t"],
  ["> AUTHENTICATING WITH PI-HOLE CORE ....... OK", "w"],
  ["> LINKING RECURSIVE RESOLVER ............. OK", "w"],
  ["> LOADING GEOSPATIAL DATABASE ............ OK", "w"],
  ["> CALIBRATING SURVEILLANCE GRID .......... OK", "w"],
  ["> INTERCEPTING DNS TELEMETRY ............. LIVE", "t"],
  ["SYSTEM READY — MONITORING COMMENCED", "t"],
];
(function boot() {
  const el = document.getElementById("bootlog");
  let i = 0;
  const t = setInterval(() => {
    if (i >= BOOT_LINES.length) {
      clearInterval(t);
      setTimeout(() => document.getElementById("boot").classList.add("gone"), 650);
      return;
    }
    const [txt, cls] = BOOT_LINES[i++];
    const div = document.createElement("div");
    if (cls) div.className = cls;
    div.textContent = txt;
    el.appendChild(div);
  }, 170);
})();

/* ---------------- state ---------------- */
let range = "24h", clientFilter = "", paused = false;

/* ---------------- map ---------------- */
const map = L.map("map", { worldCopyJump: true }).setView([25, 10], 2);
L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
  attribution: "OSM/CARTO", subdomains: "abcd", maxZoom: 19,
}).addTo(map);
const HOME = { center: [25, 10], zoom: 2 };
const layer = L.layerGroup().addTo(map);
const homeLayer = L.layerGroup().addTo(map);
let HOME_POS = null, lastPoints = [];
jget("/api/config").then(c => {
  HOME_POS = [c.home.lat, c.home.lon];
  drawHomeMarker();
}).catch(() => {});

async function jget(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} -> ${r.status}`);
  return r.json();
}
function esc(s) { const d = document.createElement("div"); d.textContent = s ?? ""; return d.innerHTML; }

const PALETTE = ["#27d3f5", "#fb4d61", "#fbbf24", "#34d399", "#b480ff", "#ff9d00"];
function colorFor(c) {
  let h = 0;
  for (const ch of c) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

/* ---------------- HUD ---------------- */
const readoutEl = document.querySelector("#readout");
map.on("mousemove", (e) => {
  readoutEl.innerHTML =
    `CURSOR <span class="v">${e.latlng.lat.toFixed(4)} / ${e.latlng.lng.toFixed(4)}</span>`;
});
function tickClock() {
  document.getElementById("clock").textContent =
    new Date().toISOString().slice(11, 19) + "Z";
}
tickClock(); setInterval(tickClock, 1000);

document.addEventListener("keydown", (e) => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") {
    if (e.key === "Escape") e.target.blur();
    return;
  }
  const k = e.key.toLowerCase();
  if (k === "f") {
    const vp = document.getElementById("viewport");
    document.fullscreenElement ? document.exitFullscreen() : vp.requestFullscreen?.();
  } else if (k === "r") map.flyTo(HOME.center, HOME.zoom, { duration: .8 });
  else if (k === "/") { e.preventDefault(); switchTab("log"); document.getElementById("logsearch").focus(); }
});

/* ---------------- tabs ---------------- */
function switchTab(name) {
  document.querySelectorAll(".tab").forEach(t =>
    t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".panel").forEach(p =>
    p.classList.toggle("active", p.id === `panel-${name}`));
}
document.querySelectorAll(".tab").forEach(t =>
  t.addEventListener("click", () => switchTab(t.dataset.tab)));

/* ---------------- target log ---------------- */
let logRows = [];
function renderLog() {
  const q = document.getElementById("logsearch").value.trim().toLowerCase();
  const rows = q ? logRows.filter(r => r.domain.includes(q)) : logRows;
  document.getElementById("toplist").innerHTML = rows.length ?
    `<table><tbody>` + rows.map(t =>
      `<tr class="logrow${t.resolved && markersByIp[t.ip] ? " linked" : ""}" data-ip="${esc(t.ip)}" title="${esc(t.ip)} ${esc(t.asn)}">` +
      `<td class="cnt">${String(t.count).padStart(5)}</td>` +
      `<td class="dom">${esc(t.domain)}<br>` +
      `<span class="loc">${t.resolved
        ? `${esc(t.flag)} ${esc([t.city, t.country].filter(Boolean).join(", "))}`
        : '<span class="unres">GEO PENDING…</span>'}</span></td></tr>`
    ).join("") + `</tbody></table>`
    : `<div class="empty">no matches in current window</div>`;
  document.querySelectorAll("#toplist tr.logrow.linked").forEach(tr =>
    tr.addEventListener("click", () => focusTarget(tr.dataset.ip)));
}

function focusTarget(ip) {
  const ms = markersByIp[ip];
  if (!ms || !ms.length) return;
  const m = ms[0];
  const mobile = window.matchMedia("(max-width:720px)").matches;
  if (mobile && document.body.classList.contains("sheet-open")) setSheet(false);
  const zoom = Math.max(map.getZoom(), mobile ? 5 : 6);
  let ll = m.getLatLng();
  if (mobile) {
    /* place target ~28% from top so it clears overlays */
    const off = map.project(ll, zoom).subtract([0, map.getSize().y * 0.22]);
    ll = map.unproject(off, zoom);
  }
  map.flyTo(ll, zoom, { duration: .8 });
  setTimeout(() => { m.openPopup(); }, 850);
  m.fire("click");
  m.setStyle({ weight: 3, fillOpacity: .7 });
  setTimeout(() => m.setStyle({ weight: 1.2, fillOpacity: .35 }), 1600);
}
document.getElementById("logsearch").addEventListener("input", renderLog);

async function loadTop() {
  const p = new URLSearchParams({ range, limit: "200" });
  if (clientFilter) p.set("client", clientFilter);
  const data = await jget(`/api/top?${p}`);
  logRows = data.top;
  renderLog();
}

/* ---------------- analytics ---------------- */
function drawChart(series, bucket) {
  const cv = document.getElementById("chart");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr;
  const g = cv.getContext("2d");
  g.scale(dpr, dpr);
  g.clearRect(0, 0, W, H);

  const padB = 14, padT = 6;
  const maxN = Math.max(1, ...series.map(s => s.n));
  const t0 = series.length ? series[0].t : Date.now() / 1000;
  const t1 = series.length ? series[series.length - 1].t + bucket : Date.now() / 1000;
  const span = Math.max(1, t1 - t0);

  /* grid */
  g.strokeStyle = "#10161f"; g.lineWidth = 1;
  for (let i = 1; i <= 3; i++) {
    const y = padT + (H - padT - padB) * i / 4;
    g.beginPath(); g.moveTo(0, y); g.lineTo(W, y); g.stroke();
  }

  /* area + line */
  const x = t => ((t - t0) / span) * W;
  const y = n => padT + (H - padT - padB) * (1 - n / maxN);
  if (series.length) {
    g.beginPath();
    g.moveTo(x(series[0].t), y(0));
    for (const s of series) g.lineTo(x(s.t), y(s.n));
    g.lineTo(x(series[series.length - 1].t + bucket), y(0));
    g.closePath();
    g.fillStyle = "rgba(39,211,245,.12)";
    g.fill();

    g.beginPath();
    series.forEach((s, i) => i
      ? g.lineTo(x(s.t), y(s.n))
      : g.moveTo(x(s.t), y(s.n)));
    g.strokeStyle = "#27d3f5"; g.lineWidth = 1.5;
    g.shadowColor = "rgba(39,211,245,.8)"; g.shadowBlur = 6;
    g.stroke(); g.shadowBlur = 0;

    const fmt = ts => new Date(ts * 1000).toISOString().slice(11, 16);
    document.getElementById("ch-from").textContent = fmt(t0);
    document.getElementById("ch-to").textContent = fmt(t1 - bucket);
  }
}

function bars(elId, items, maxN, labelFn) {
  const el = document.getElementById(elId);
  if (!items.length) { el.innerHTML = `<div class="empty">no data yet</div>`; return; }
  el.innerHTML = items.map(it => {
    const w = Math.max(2, 100 * it.n / maxN);
    return `<div class="barrow"><div class="barrow-inner">
      <div class="bartrack" style="width:${w}%"></div>
      <span>${labelFn(it)}</span><span style="flex:1"></span>
      </div><span class="bn">${it.n.toLocaleString()}</span></div>`;
  }).join("");
}

async function loadStats() {
  const p = new URLSearchParams({ range });
  if (clientFilter) p.set("client", clientFilter);
  const [ts, st] = await Promise.all([
    jget(`/api/timeseries?${p}`).catch(() => null),
    jget(`/api/stats?${p}`).catch(() => null),
  ]);
  if (!ts && !st) return;
  if (ts) drawChart(ts.series, ts.bucket);
  if (st) {
    bars("asnlist", st.asns.slice(0, 7),
      Math.max(1, ...st.asns.map(a => a.n)),
      a => esc(a.key.length > 42 ? a.key.slice(0, 40) + "…" : a.key));
    bars("countrylist", st.countries.slice(0, 8),
      Math.max(1, ...st.countries.map(c => c.n)),
      c => `${esc(c.flag)} ${esc(c.key)}`);
  }
}

/* ---------------- devices ---------------- */
async function loadDevices() {
  const p = new URLSearchParams({ range });
  if (clientFilter) p.set("client", clientFilter);
  const st = await jget(`/api/stats?${p}`);
  const el = document.getElementById("devlist");
  if (!st.clients.length) { el.innerHTML = `<div class="empty">no devices yet</div>`; return; }
  const maxN = Math.max(...st.clients.map(c => c.n));
  el.innerHTML = st.clients.map(c => `
    <div class="devrow ${c.ip === clientFilter ? "sel" : ""}" data-ip="${esc(c.ip)}">
      <span class="chip" style="background:${colorFor(c.ip)};box-shadow:0 0 8px ${colorFor(c.ip)}"></span>
      <span class="devname">${esc(c.name || "UNKNOWN DEVICE")}
        <span class="devsub">${esc(c.ip)}</span></span>
      <span class="devshare">${c.share.toFixed(1)}%<br><span class="loc">${c.n.toLocaleString()} q</span></span>
    </div>`).join("");
  el.querySelectorAll(".devrow").forEach(row =>
    row.addEventListener("click", () => {
      setClient(row.dataset.ip === clientFilter ? "" : row.dataset.ip);
    }));
}


/* ---------------- ticker ---------------- */
async function loadTicker() {
  try {
    const data = await jget("/api/recent?limit=14");
    const track = document.getElementById("ticktrack");
    const items = data.recent.map(r => {
      const src = r.name || r.client;
      const geo = r.resolved
        ? `<span>${esc(r.country || "")}</span>`
        : `<span class="tk-unres">…</span>`;
      return `<span><span class="tk-dom">${esc(r.domain)}</span> ` +
             `<span class="tk-src">[${esc(src)}]</span> ${geo}</span>`;
    });
    if (items.length) track.innerHTML = items.join("") + items.join(""); // loop copy
  } catch { /* transient */ }
}

/* ---------------- status pill/counters ---------------- */
async function refreshStatus() {
  try {
    const s = await jget("/api/status");
    document.getElementById("st-lock").textContent = `${s.domains_resolved}/${s.domains_seen}`;
    const pill = document.getElementById("status-txt");
    if (paused) { pill.textContent = "PAUSED"; pill.style.color = "var(--warn)"; }
    else if (s.geo_db_loaded && s.queries_total > 0) {
      pill.textContent = "ONLINE"; pill.style.color = "";
    } else if (!s.geo_db_loaded) {
      pill.textContent = "NO GEO DB"; pill.style.color = "var(--crit)";
    } else { pill.textContent = "ACQUIRING"; pill.style.color = "var(--warn)"; }
  } catch {
    document.getElementById("status-txt").textContent = "LINK DOWN";
  }
}

/* ---------------- map rendering ---------------- */
function radius(n, maxN) { return 3 + 20 * Math.sqrt(maxN ? n / maxN : 0); }

const markersByIp = {};

async function loadMap() {
  const p = new URLSearchParams({ range });
  if (clientFilter) p.set("client", clientFilter);
  const data = await jget(`/api/map?${p}`);
  layer.clearLayers();
  for (const k in markersByIp) delete markersByIp[k];
  lastPoints = data.points;
  const maxN = Math.max(1, ...data.points.map(x => x.count));
  document.getElementById("st-points").textContent = data.points.length;
  for (const pt of data.points) {
    const col = pt.clients.length ? colorFor(pt.clients[0]) : "#27d3f5";
    const m = L.circleMarker([pt.lat, pt.lon], {
      radius: radius(pt.count, maxN),
      fillColor: col, fillOpacity: .35, color: col, weight: 1.2, opacity: .95,
      className: "marker-ring",
    }).addTo(layer);
    if (!markersByIp[pt.ip]) markersByIp[pt.ip] = [];
    markersByIp[pt.ip].push(m);
    m.bindPopup(`<span class="popup-k">LOADING DOSSIER…</span>`, { maxWidth: 420 });
    m.on("click", async () => {
      try {
        const d = await jget(`/api/ipinfo?ip=${encodeURIComponent(pt.ip)}&range=${range}`);
        m.setPopupContent(ipinfoHTML(d));
      } catch {
        m.setPopupContent(`<span class="popup-k">DOSSIER UNAVAILABLE</span><br>${esc(pt.ip)}`);
      }
    });
  }
}

/* ---------------- home marker ---------------- */
function drawHomeMarker() {
  if (!HOME_POS) return;
  homeLayer.clearLayers();
  L.circleMarker(HOME_POS, {
    radius: 7, color: "#34d399", weight: 2, fillColor: "#34d399",
    fillOpacity: .5, className: "home-ring",
  }).addTo(homeLayer).bindTooltip("HOME", {
    direction: "top", className: "home-tip", permanent: false,
  });
}

const fmtT = ts => ts ? new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 16) + "Z" : "—";

function ipinfoHTML(d) {
  const domRows = d.domains.slice(0, 15).map(x =>
    `<tr><td style="text-transform:lowercase">${esc(x.domain)}</td>` +
    `<td style="text-align:right;color:var(--accent)">${x.n}</td></tr>`).join("");
  const cliRows = d.clients.map(c =>
    `<li>${esc(c.name || c.ip)} <span class="popup-k">(${c.n})</span></li>`).join("");
  return `
  <div style="min-width:300px">
    <div style="font-size:13px;margin-bottom:6px">
      ${esc(d.flag)} <b>${esc(d.city || "UNKNOWN")}, ${esc(d.country || "?")}</b>
    </div>
    <table style="width:100%;border-collapse:collapse">
      <tr><td class="popup-k">NODE</td><td>${esc(d.ip)}</td></tr>
      ${d.rdns ? `<tr><td class="popup-k">RDNS</td><td style="text-transform:lowercase">${esc(d.rdns)}</td></tr>` : ""}
      ${d.asn ? `<tr><td class="popup-k">NETWORK</td><td>${esc(d.asn)}</td></tr>` : ""}
      <tr><td class="popup-k">HITS</td><td><b>${d.total}</b> in window</td></tr>
      <tr><td class="popup-k">FIRST SEEN</td><td>${fmtT(d.first_seen)}</td></tr>
      <tr><td class="popup-k">LAST SEEN</td><td>${fmtT(d.last_seen)}</td></tr>
    </table>
    ${cliRows ? `<div class="popup-k" style="margin-top:8px">ORIGINATORS</div><ul style="margin:2px 0 0 14px;padding:0;list-style:disc">${cliRows}</ul>` : ""}
    ${domRows ? `<div class="popup-k" style="margin-top:8px">QUERIES (TOP ${d.domains.length})</div>
      <table style="width:100%;border-collapse:collapse;margin-top:2px">${domRows}</table>` : ""}
  </div>`;
}

/* ---------------- clients dropdown ---------------- */
async function loadClients() {
  const sel = document.getElementById("client");
  const cur = sel.value;
  const data = await jget("/api/clients");
  sel.innerHTML = `<option value="">ALL DEVICES</option>` + data.clients.map(c =>
    `<option value="${esc(c.ip)}">${esc(c.name ? `${c.name} [${c.ip}]` : c.ip)}</option>`
  ).join("");
  sel.value = cur;
}

/* ---------------- controls ---------------- */
document.querySelectorAll("[data-r]").forEach(b => b.addEventListener("click", () => {
  range = b.dataset.r;
  document.querySelectorAll("[data-r]").forEach(x => x.classList.toggle("active", x === b));
  refresh();
}));
document.getElementById("client").addEventListener("change", e => {
  clientFilter = e.target.value; refresh(); loadDevices();
});
document.getElementById("pause").addEventListener("click", () => {
  paused = !paused;
  document.getElementById("pause").textContent = paused ? "▶" : "❚❚";
  document.getElementById("pause").classList.toggle("active", paused);
  refreshStatus();
});

/* ---------------- sidebar collapse ---------------- */
const sideBtn = document.getElementById("sidehide");
const sideShow = document.getElementById("sideshow");
function toggleSide() { document.body.classList.toggle("side-hidden"); }
if (sideBtn) sideBtn.addEventListener("click", toggleSide);
if (sideShow) sideShow.addEventListener("click", toggleSide);

function refresh() { loadMap().catch(console.error); loadTop().catch(console.error); loadStats().catch(console.error); }

/* ---------------- mobile sheet + PWA ---------------- */
const sheetBtn = document.getElementById("sheettoggle");
function setSheet(open) {
  document.body.classList.toggle("sheet-open", open);
  sheetBtn.textContent = open ? "▼ MAP" : "▲ LOG";
}
sheetBtn.addEventListener("click", () =>
  setSheet(!document.body.classList.contains("sheet-open")));
if (window.matchMedia("(max-width:720px)").matches) setSheet(false);

if ("serviceWorker" in navigator && location.protocol === "https:") {
  addEventListener("load", () =>
    navigator.serviceWorker.register("/sw.js").catch(() => {}));
}

/* ---------------- start ---------------- */
loadClients();
refresh();
loadDevices();
loadTicker();
refreshStatus();
setInterval(refreshStatus, 5000);
setInterval(loadTicker, 15000);
setInterval(() => { if (!paused) { loadMap().catch(()=>{}); loadStats().catch(()=>{}); } }, 30000);
setInterval(() => { if (!paused) loadTop().catch(()=>{}); }, 60000);
setInterval(() => loadClients().catch(() => {}), 60000);
