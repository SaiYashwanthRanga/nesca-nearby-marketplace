// Nearby marketplace front end. Vanilla JS + Leaflet, no build step.
// All third-party text (OSM names, addresses) is inserted with textContent,
// never innerHTML, because OpenStreetMap data is user-contributed.
// The only innerHTML use is for the fixed icon strings defined below.

const $ = (id) => document.getElementById(id);
const QUICK = ["pharmacy", "hospital", "grocery", "restaurant", "cafe", "atm", "fuel", "salon", "gym", "car_repair"];
// fallback until the visitor shares or types a location
const DEFAULT_CENTER = { lat: 17.385, lon: 78.4867, label: "Hyderabad" };

// Lucide-style line icons (24px grid, stroke-based).
const ICONS = {
  search: '<circle cx="11" cy="11" r="7.5"/><path d="m20.5 20.5-4.2-4.2"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  pin: '<path d="M20 10c0 5-5.5 10.2-7.4 11.8a1 1 0 0 1-1.2 0C9.5 20.2 4 15 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
  locate: '<path d="M2 12h3M19 12h3M12 2v3M12 19v3"/><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.5"/>',
  nav: '<path d="M3 11 22 2l-9 19-2-8-8-2Z"/>',
  phone: '<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.9.7 2.8a2 2 0 0 1-.4 2.1L8.1 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.9.6 2.8.7a2 2 0 0 1 1.7 2Z"/>',
  globe: '<circle cx="12" cy="12" r="9.5"/><path d="M12 2.5a14.5 14.5 0 0 0 0 19 14.5 14.5 0 0 0 0-19M2.5 12h19"/>',
  clock: '<circle cx="12" cy="12" r="9.5"/><path d="M12 7v5l3 2"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
  ruler: '<path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.4 2.4 0 0 1 0-3.4l2.6-2.6a2.4 2.4 0 0 1 3.4 0Z"/><path d="m14.5 12.5 2-2M11.5 9.5l2-2M8.5 6.5l2-2M17.5 15.5l2-2"/>',
  tag: '<path d="M12.6 2.6A2 2 0 0 0 11.2 2H4a2 2 0 0 0-2 2v7.2a2 2 0 0 0 .6 1.4l8.7 8.7a2.4 2.4 0 0 0 3.4 0l6.6-6.6a2.4 2.4 0 0 0 0-3.4Z"/><circle cx="7.5" cy="7.5" r="1.2"/>',
  alert: '<path d="m21.7 18-8-14a2 2 0 0 0-3.5 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3Z"/><path d="M12 9v4M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="9.5"/><path d="M12 16v-4M12 8h.01"/>',
  compass: '<circle cx="12" cy="12" r="9.5"/><path d="m16.2 7.8-2.1 6.3-6.3 2.1 2.1-6.3Z"/>',
  plus: '<rect x="3" y="3" width="18" height="18" rx="5"/><path d="M12 8v8M8 12h8"/>',
  pill: '<path d="m10.5 20.5 10-10a5 5 0 0 0-7-7l-10 10a5 5 0 0 0 7 7ZM8.5 8.5l7 7"/>',
  cash: '<rect x="2" y="6" width="20" height="12" rx="2.5"/><circle cx="12" cy="12" r="2.5"/><path d="M6 12h.01M18 12h.01"/>',
  wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9Z"/>',
  food: '<path d="M4 2v6a3 3 0 0 0 6 0V2M7 2v20M20 15V2c-3 1-5 4-5 8v5h5Zm0 0v7"/>',
  mobile: '<rect x="6" y="2" width="12" height="20" rx="2.5"/><path d="M11 18h2"/>',
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/>',
  heart: '<path d="M12 20.5 4.2 12.8a5 5 0 0 1 7-7.1l.8.8.8-.8a5 5 0 0 1 7 7.1Z"/>',
  share: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.6 13.5 6.8 4M15.4 6.5l-6.8 4"/>',
  wifi: '<path d="M12 20h.01M2 8.8a15 15 0 0 1 20 0M5 12.9a10 10 0 0 1 14 0M8.5 16.4a5 5 0 0 1 7 0"/>',
};
function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("class", "i");
  s.setAttribute("aria-hidden", "true");
  s.innerHTML = ICONS[name];
  return s;
}
document.querySelectorAll("[data-icon]").forEach((el) => el.appendChild(icon(el.dataset.icon)));

const state = { lat: null, lon: null, label: "", q: "", category: null };
let inflight = null;          // AbortController of the running search
let requestSeq = 0;           // ignore responses that arrive out of order
let suggestTimer = null;
let current = null;           // last search response; filters re-render it without asking the server again
const filters = { open: false, phone: false, nearest: false };
let showingSaved = false;
const markers = new Map();    // place id -> Leaflet marker
let youMarker = null;
let programmaticMove = false;
const store = {               // private browsing can refuse storage: the app must still work
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* not saved */ } },
};
let saved = store.get("nearby.saved", []);
if (!Array.isArray(saved)) saved = [];

// ---------- map ----------
const map = L.map("map", { zoomControl: false }).setView([DEFAULT_CENTER.lat, DEFAULT_CENTER.lon], 13);
L.control.zoom({ position: "bottomright" }).addTo(map);
// Standard OSM tiles, toned down in CSS (.leaflet-tile-pane filter) so the result pins carry the colour.
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);
const resultLayer = L.layerGroup().addTo(map);
const pinIcon = (active, drop = false, i = 0) => L.divIcon({
  className: "",
  html: `<div class="pin${active ? " active" : ""}${drop ? " drop" : ""}" style="animation-delay:${Math.min(i, 20) * 35}ms"></div>`,
  iconSize: [30, 30], iconAnchor: [15, 30], popupAnchor: [0, -28],
});
const youIcon = L.divIcon({ className: "", html: '<div class="you"></div>', iconSize: [18, 18], iconAnchor: [9, 9] });

const areaBtn = document.createElement("button");
areaBtn.className = "map-cta";
areaBtn.type = "button";
areaBtn.append(icon("search"), "Search this area");
areaBtn.hidden = true;
$("map").appendChild(areaBtn);
areaBtn.addEventListener("click", () => {
  const c = map.getCenter();
  setLocation(c.lat, c.lng, "Map area", { reverse: true });
  areaBtn.hidden = true;
});
map.on("moveend", () => {
  if (programmaticMove) { programmaticMove = false; return; }
  if (state.lat !== null && state.q) areaBtn.hidden = false;
});
function moveMap(fn) { programmaticMove = true; fn(); }

// ---------- status ----------
function setStatus(parts) { $("status").replaceChildren(...parts.filter(Boolean)); }
function note(text, cls, iconName) {
  const d = document.createElement("div");
  d.className = `note ${cls}`;
  if (iconName) d.appendChild(icon(iconName));
  const t = document.createElement("span");
  t.textContent = text;
  d.appendChild(t);
  return d;
}
function errorNote(text) {
  const d = note(text, "err", "wifi");
  const b = document.createElement("button");
  b.className = "retry";
  b.type = "button";
  b.textContent = "Try again";
  b.onclick = () => runSearch();
  d.appendChild(b);
  return d;
}
function showSkeleton() {
  $("results").replaceChildren(...Array.from({ length: 4 }, () => el("li", "skeleton")));
}

// ---------- location ----------
function setLocation(lat, lon, label, { reverse = false } = {}) {
  state.lat = lat; state.lon = lon; state.label = label;
  $("locInput").value = label;
  drawYou();
  if (reverse) {
    fetch(`/api/reverse?lat=${lat}&lon=${lon}`).then((r) => r.json())
      .then(async (d) => (/^-?\d+\.\d+, -?\d+\.\d+$/.test(d.label) ? (await browserReverse(lat, lon)) || d.label : d.label))
      .then((label) => {
        if (state.lat === lat && state.lon === lon && label) { state.label = label; $("locInput").value = label; syncUrl(); }
      }).catch(() => {});
  }
  runSearch();
}

function drawYou() {
  if (state.lat === null) return;
  if (youMarker) youMarker.setLatLng([state.lat, state.lon]);
  else youMarker = L.marker([state.lat, state.lon], { icon: youIcon, zIndexOffset: 1000, interactive: false }).addTo(map);
}

$("gpsBtn").addEventListener("click", useGps);
function gpsBusy(busy) {
  const btn = $("gpsBtn");
  btn.disabled = busy;
  btn.setAttribute("aria-busy", String(busy));
  btn.querySelector(".lbl").textContent = busy ? "Locating…" : "Use my location";
}
function useGps() {
  if (!("geolocation" in navigator)) {
    setStatus([note("This browser can't share your location. Type an area instead.", "warn", "info")]);
    return;
  }
  gpsBusy(true);
  navigator.geolocation.getCurrentPosition(
    (pos) => { gpsBusy(false); setLocation(pos.coords.latitude, pos.coords.longitude, "My location", { reverse: true }); },
    (err) => {
      gpsBusy(false);
      const why = err.code === 1 ? "Location access is blocked." : "Couldn't get your location.";
      setStatus([note(`${why} Type an area in the location box instead.`, "warn", "info")]);
      $("locInput").focus();
    },
    { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
  );
}

$("locForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = $("locInput").value.trim();
  if (text.length < 2) return;
  setStatus([note(`Finding “${text}”…`, "info", "compass")]);
  const bias = state.lat !== null ? `&lat=${state.lat}&lon=${state.lon}` : "";
  try {
    const r = await fetch(`/api/geocode?q=${encodeURIComponent(text)}${bias}`);
    let d = await r.json();
    if (r.status === 503 && d.client_fallback) d = await browserGeocode(text, new AbortController().signal);
    else if (!r.ok) throw new Error(d.error || "Couldn't find that place.");
    moveMap(() => map.setView([d.lat, d.lon], 14));
    setLocation(d.lat, d.lon, shorten(d.label));
  } catch (err) {
    setStatus([note(err.message, "err", "alert")]);
  }
});

// ---------- search ----------
// Typing only asks for free suggestions. A search runs on Enter, a tap or speech, so half-typed
// words never trigger a search (or a paid AI call).
$("searchForm").addEventListener("submit", (e) => { e.preventDefault(); onQuery(); });
$("searchInput").addEventListener("input", () => { clearTimeout(suggestTimer); suggestTimer = setTimeout(loadSuggestions, 140); });
$("searchInput").addEventListener("keydown", (e) => {
  const items = [...$("suggest").children];
  if (e.key === "Escape") return hideSuggestions();
  if (!items.length || $("suggest").hidden || !["ArrowDown", "ArrowUp", "Enter"].includes(e.key)) return;
  const at = items.findIndex((x) => x.getAttribute("aria-selected") === "true");
  if (e.key === "Enter") { if (at >= 0) { e.preventDefault(); items[at].click(); } return; }
  e.preventDefault();
  const next = (at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
  items.forEach((x, i) => x.setAttribute("aria-selected", String(i === next)));
  $("searchInput").setAttribute("aria-activedescendant", items[next].id);
});
document.addEventListener("click", (e) => { if (!e.target.closest("#searchForm")) hideSuggestions(); });
$("clearBtn").addEventListener("click", () => {
  $("searchInput").value = ""; state.q = ""; state.category = null;
  hideSuggestions(); renderChips(); clearResults(); $("searchInput").focus(); syncUrl();
});

function hideSuggestions() {
  clearTimeout(suggestTimer);
  $("suggest").hidden = true;
  $("searchInput").setAttribute("aria-expanded", "false");
  $("searchInput").removeAttribute("aria-activedescendant");
}
async function loadSuggestions() {
  const q = $("searchInput").value.trim();
  if (q.length < 2) return hideSuggestions();
  const p = new URLSearchParams({ q: q.slice(0, 60) });
  if (state.lat !== null) { p.set("lat", state.lat); p.set("lon", state.lon); }
  let d;
  try { d = await (await fetch(`/api/suggest?${p}`)).json(); } catch { return; }
  if ($("searchInput").value.trim() !== q || document.activeElement !== $("searchInput")) return;
  const rows = [
    ...(d.categories || []).map((c) => suggestion(c.label, "All nearby", "tag", () => pickCategory(c))),
    ...(d.places || []).map((x) => suggestion(x.name, `${x.kind} · ${fmtDist(x.distance_m)}`, "pin", () => ask(x.name))),
  ];
  rows.forEach((r, i) => { r.id = `sg${i}`; });
  $("suggest").replaceChildren(...rows);
  $("suggest").hidden = !rows.length;
  $("searchInput").setAttribute("aria-expanded", String(!!rows.length));
}
function suggestion(title, sub, iconName, onPick) {
  const li = el("li");
  li.setAttribute("role", "option");
  li.setAttribute("aria-selected", "false");
  li.append(icon(iconName), el("span", "t", title), el("span", "s", sub));
  li.onclick = onPick;
  return li;
}
function pickCategory(c) {
  state.category = c.key;
  state.q = c.label.toLowerCase();
  $("searchInput").value = c.label;
  hideSuggestions(); renderChips(); runSearch();
}
function ask(text) { $("searchInput").value = text; onQuery(); }

function onQuery() {
  const q = $("searchInput").value.trim();
  hideSuggestions();
  state.q = q;
  state.category = null;     // typed text wins over a previously tapped chip
  renderChips();
  if (q.length >= 2) runSearch(); else clearResults();
}

// ---------- voice (the browser's own speech recognition: no cost to us) ----------
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Speech) {
  $("micBtn").hidden = false;
  $("lang").value = store.get("nearby.lang", "en-IN");
  if (!$("lang").value) $("lang").value = "en-IN";
  $("lang").onchange = () => store.set("nearby.lang", $("lang").value);
  let rec = null;
  $("micBtn").onclick = () => {
    if (rec) { rec.stop(); return; }
    $("langRow").hidden = false;
    rec = new Speech();
    rec.lang = $("lang").value;
    rec.interimResults = true;
    let heard = "";
    rec.onresult = (e) => { heard = [...e.results].map((r) => r[0].transcript).join(""); $("searchInput").value = heard; };
    rec.onerror = (e) => {
      if (e.error === "aborted") return;
      setStatus([note(e.error === "not-allowed" ? "Microphone access is blocked. Allow it in your browser, or type instead."
        : "I didn't catch that. Tap the microphone and try again.", "warn", "mic")]);
    };
    rec.onend = () => { rec = null; $("micBtn").classList.remove("on"); if (heard.trim()) onQuery(); };
    $("micBtn").classList.add("on");
    rec.start();
  };
}

async function runSearch() {
  syncUrl();
  showSaved(false);
  if (!state.q) { showWelcome(); return; }
  if (state.lat === null) {
    setStatus([note("Set a location first: tap “Use my location” or type an area.", "warn", "pin")]);
    return;
  }
  inflight?.abort();                 // a newer request supersedes the old one
  inflight = new AbortController();
  const seq = ++requestSeq;
  showSkeleton();
  setStatus([note(`Looking around ${state.label || "you"}…`, "info", "search")]);

  const params = new URLSearchParams({ q: state.q, lat: state.lat, lon: state.lon });
  if (state.category) params.set("category", state.category);
  const signal = inflight.signal;
  try {
    let r = await fetch(`/api/search?${params}`, { signal });
    let d = await r.json();
    if (seq !== requestSeq) return;

    // "...in Banjara Hills" but the server can't reach the geocoder: resolve it here and ask again.
    if (r.status === 503 && d.client_fallback?.geocode) {
      const place = await browserGeocode(d.client_fallback.geocode, signal);
      params.set("lat", place.lat); params.set("lon", place.lon); params.set("resolved_place", place.label);
      r = await fetch(`/api/search?${params}`, { signal });
      d = await r.json();
      if (seq !== requestSeq) return;
    }
    // The server's IP is rate-limited by the free map servers: fetch the data from this browser instead.
    if (r.status === 503 && d.client_fallback?.steps) {
      setStatus([note("This area isn't in our own index, so we're fetching live map data…", "info", "wifi")]);
      d = await browserSearch(d, signal);
      if (seq !== requestSeq) return;
      render(d);
      return;
    }
    if (r.status === 422) { clearPins(); $("results").replaceChildren(...situations()); setStatus([note(d.error, "info", "info")]); return; }
    if (!r.ok) throw new Error(d.error || `Search failed (HTTP ${r.status}).`);
    render(d);
  } catch (err) {
    if (err.name === "AbortError" || seq !== requestSeq) return;
    $("results").replaceChildren();
    setStatus([errorNote(err instanceof TypeError ? "You seem to be offline. Check your connection." : err.message)]);
  }
}

// ---------- browser fallback ----------
// Free OSM servers often refuse shared cloud IPs (our host) but happily serve a normal visitor.
// The server still owns the logic: it supplies the exact queries and post-processes what we fetch.
async function browserSearch(plan, signal) {
  const { steps, mirrors } = plan.client_fallback;
  const order = [...mirrors].sort((a, b) => (a.includes("kumi") ? -1 : b.includes("kumi") ? 1 : 0));
  let last = null;
  for (const step of steps) {
    const { elements, source } = await browserOverpass(step.query, order, signal);
    const r = await fetch("/api/search/process", {
      method: "POST", signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        q: state.q, category: state.category, lat: plan.center.lat, lon: plan.center.lon,
        center_label: plan.center.label, radius: step.radius, source, elements: elements.slice(0, 3000),
      }),
    });
    last = await r.json();
    if (!r.ok) throw new Error(last.error || "Couldn't process the map data.");
    if (last.enough) break;
  }
  return last;
}

async function browserOverpass(query, mirrors, signal) {
  for (const url of mirrors) {
    try {
      const r = await fetch(url, { method: "POST", body: new URLSearchParams({ data: query }), signal: anySignal(signal, 25000) });
      if (!r.ok) continue;
      const data = await r.json();
      if (data.remark?.includes("runtime error") && !data.elements?.length) continue;
      return { elements: data.elements || [], source: url };
    } catch (err) {
      if (signal.aborted) throw err;
    }
  }
  throw new Error("The free map servers are busy right now. Please try again in a minute.");
}

async function browserGeocode(text, signal) {
  const p = new URLSearchParams({ q: text, format: "jsonv2", limit: "1" });
  if (state.lat !== null) p.set("viewbox", `${state.lon - 0.5},${state.lat + 0.5},${state.lon + 0.5},${state.lat - 0.5}`);
  const r = await fetch(`https://nominatim.openstreetmap.org/search?${p}`, { signal });
  const rows = r.ok ? await r.json() : [];
  if (!rows.length) throw new Error(`Couldn't find a place called “${text}”. Try adding the city name.`);
  return { lat: +rows[0].lat, lon: +rows[0].lon, label: shorten(rows[0].display_name) };
}

async function browserReverse(lat, lon) {
  const r = await fetch(`https://nominatim.openstreetmap.org/reverse?lat=${lat}&lon=${lon}&format=jsonv2&zoom=16`);
  const a = (await r.json()).address || {};
  return [a.suburb || a.neighbourhood, a.city || a.town || a.village].filter(Boolean).join(", ");
}

function anySignal(signal, ms) {
  const c = new AbortController();
  const t = setTimeout(() => c.abort(), ms);
  signal.addEventListener("abort", () => c.abort(), { once: true });
  c.signal.addEventListener("abort", () => clearTimeout(t), { once: true });
  return c.signal;
}

// "Understood as" row: makes the parsing visible, so users can trust (and correct) it.
function understood(intent, radius) {
  const row = el("div", "understood");
  row.append(el("span", "lead", "Understood as"));
  row.append(token(intent.label, "primary", "tag"));
  if (intent.keywords.length && intent.category) row.append(token(`“${intent.keywords.join(" ")}”`, "", "search"));
  row.append(token(`${radius / 1000} km`, "", "ruler"));
  if (intent.place) row.append(token(intent.place, "", "pin"));
  if (intent.only_24_7) row.append(token("Open 24/7", "", "clock"));
  if (intent.open_now) row.append(token("Open now", "", "clock"));
  if (intent.parser !== "rules") row.append(token("Understood with AI", "ai", "spark"));
  return row;
}
function token(text, cls, iconName) {
  const t = el("span", `token ${cls}`);
  t.append(icon(iconName), text);
  return t;
}

function render(d) {
  current = d;
  Object.assign(filters, { open: false, phone: false, nearest: false });
  renderHead();
  renderList();
  loadCost();
}

const HELP = {
  medical: { title: "If this is an emergency, call now", lines: [["112", "Emergency"], ["108", "Ambulance"]] },
  fire: { title: "Get out first, then call", lines: [["101", "Fire"], ["112", "Emergency"]] },
  police: { title: "If you are in danger, call now", lines: [["112", "Emergency"], ["100", "Police"], ["181", "Women's helpline"]] },
};
function emergencyBox(kind) {
  const h = HELP[kind];
  const box = el("div", "sos");
  box.setAttribute("role", "alert");
  box.append(el("strong", "", h.title));
  const row = el("div", "sosrow");
  h.lines.forEach(([num, what]) => { const a = el("a", "", `${what} ${num}`); a.href = `tel:${num}`; a.prepend(icon("phone")); row.append(a); });
  box.append(row);
  return box;
}

function renderHead() {
  const { intent, notices, radius_m: radius } = current;
  const parts = [];
  if (HELP[intent.emergency]) parts.push(emergencyBox(intent.emergency));
  parts.push(understood(intent, radius));
  if (intent.also?.length) {
    const row = el("div", "also");
    row.append(el("span", "", "You also need"));
    intent.also.forEach((c) => { const b = button("linkbtn", c.label, null, () => pickCategory(c)); row.append(b); });
    parts.push(row);
  }
  parts.push(...notices.map((n) => note(n, "warn", "info")));
  if (current.places.length > 1) {
    const bar = el("div", "filters");
    if (current.places.some((p) => p.open_status)) bar.append(toggle("open", "Open now"));
    bar.append(toggle("phone", "Has phone"), toggle("nearest", "Nearest first"));
    if (current.can_pick && !intent.emergency) bar.append(button("aibtn", "Help me choose", "spark", loadPicks));
    parts.push(bar);
  }
  const picks = el("div");
  picks.id = "picks";
  const count = el("div", "countline");
  count.id = "count";
  parts.push(picks, count);
  setStatus(parts);
}
function button(cls, text, iconName, onClick) {
  const b = el("button", cls);
  b.type = "button";
  if (iconName) b.append(icon(iconName));
  b.append(text);
  b.onclick = onClick;
  return b;
}
function toggle(key, text) {
  const b = button("filter", text, null, () => {
    filters[key] = !filters[key];
    b.setAttribute("aria-pressed", String(filters[key]));
    renderList();
  });
  b.setAttribute("aria-pressed", String(filters[key]));
  return b;
}

function renderList() {
  const { center, source } = current;
  let places = current.places.filter((p) => (!filters.open || p.open_status?.open) && (!filters.phone || p.phone));
  if (filters.nearest) places = [...places].sort((x, y) => x.distance_m - y.distance_m);
  const left = el("span");
  left.append(bold(String(places.length)), ` place${places.length === 1 ? "" : "s"}${filters.nearest ? ", nearest first" : ", best match first"}`);
  $("count").replaceChildren(left, el("span", "", source.includes("Overpass") || source.includes("Photon") ? "Live map data" : ""));
  draw(places, center, current.places.length ? ["Nothing matches these filters", "Turn one off to see more places."]
    : ["Nothing nearby yet", "Try a broader word (“clinic” instead of a brand) or search another area."]);
}

function clearPins() { resultLayer.clearLayers(); markers.clear(); }
function draw(places, center, empty) {
  clearPins();
  areaBtn.hidden = true;
  if (!places.length) {
    $("results").replaceChildren(emptyState(...empty));
    if (center) moveMap(() => map.setView([center.lat, center.lon], 14));
    return;
  }
  $("results").replaceChildren(...places.map((p, i) => card(p, i)));
  places.forEach((p, i) => {
    const m = L.marker([p.lat, p.lon], { icon: pinIcon(false, true, i), title: p.name, riseOnHover: true }).addTo(resultLayer);
    m.bindPopup(() => popup(p), { closeButton: false });
    m.on("click", () => highlight(p.id, false));
    markers.set(p.id, m);
  });
  const bounds = L.latLngBounds(places.map((p) => [p.lat, p.lon]));
  if (center) bounds.extend([center.lat, center.lon]);
  moveMap(() => map.fitBounds(bounds, { padding: [56, 56], maxZoom: 16, animate: !document.hidden }));
}

// ---------- AI shortlist: only on request, only from the places already found ----------
async function loadPicks(e) {
  const btn = e.currentTarget;
  const seq = requestSeq;
  btn.disabled = true;
  $("picks").replaceChildren(note("Comparing the closest matches…", "info", "spark"));
  const p = new URLSearchParams({ q: state.q, lat: current.center.lat, lon: current.center.lon });
  if (state.category) p.set("category", state.category);
  if (current.intent.place && current.center.label) p.set("resolved_place", current.center.label);
  try {
    const r = await fetch(`/api/picks?${p}`);
    const d = await r.json();
    if (seq !== requestSeq || showingSaved) return;
    if (!r.ok) throw new Error(d.error || "AI suggestions are not available right now.");
    const box = el("div", "picks");
    box.append(el("strong", "", "Suggested for you"));
    const list = el("ol");
    d.picks.forEach((x) => {
      const li = el("li");
      li.append(button("pick", x.name, null, () => { Object.assign(filters, { open: false, phone: false }); renderHeadFilters(); renderList(); highlight(x.id, true); scrollToCard(x.id); }), el("p", "", x.why));
      list.append(li);
    });
    box.append(list);
    if (d.tip) box.append(el("p", "tip", d.tip));
    box.append(el("p", "fine", `AI compared the top ${d.considered} results using only the details listed here. It has no ratings or reviews.`));
    $("picks").replaceChildren(box);
    loadCost();
  } catch (err) {
    if (seq !== requestSeq || showingSaved) return;
    btn.disabled = false;
    $("picks").replaceChildren(note(err instanceof TypeError ? "You seem to be offline." : err.message, "warn", "info"));
  }
}
function renderHeadFilters() {
  document.querySelectorAll(".filter").forEach((b) => b.setAttribute("aria-pressed", String(b.textContent === "Nearest first" && filters.nearest)));
}
function scrollToCard(id) { document.querySelector(`.card[data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ behavior: "smooth", block: "center" }); }

// ---------- saved places (kept on this device only) ----------
function isSaved(p) { return saved.some((s) => s.id === p.id && s.name === p.name); }
function toggleSave(p, btn) {
  saved = isSaved(p) ? saved.filter((s) => !(s.id === p.id && s.name === p.name)) : [{ ...p, open_status: null }, ...saved].slice(0, 100);
  store.set("nearby.saved", saved);
  btn.setAttribute("aria-pressed", String(isSaved(p)));
  savedCount();
  if (showingSaved) showSaved(true);
}
function savedCount() { $("savedCount").textContent = saved.length; $("savedCount").hidden = !saved.length; }
function showSaved(on) {
  showingSaved = on;
  $("savedBtn").setAttribute("aria-pressed", String(on));
  if (!on) return;
  inflight?.abort();
  requestSeq++;
  setStatus([el("div", "countline", "Saved on this device")]);
  draw(state.lat === null ? saved : saved.map((p) => ({ ...p, distance_m: Math.round(map.distance([state.lat, state.lon], [p.lat, p.lon])) })),
    null, ["No saved places yet", "Tap the heart on any place to keep it here."]);
}
$("savedBtn").onclick = () => {
  if (!showingSaved) return showSaved(true);
  showSaved(false);
  if (current && state.q) { renderHead(); renderList(); } else clearResults();
};

async function share(p) {
  const text = `${p.name}${p.address ? `, ${p.address}` : ""}${p.phone ? `\nPhone: ${p.phone}` : ""}`;
  const url = `https://www.google.com/maps/search/?api=1&query=${p.lat},${p.lon}`;
  if (navigator.share) { try { await navigator.share({ title: p.name, text, url }); } catch { /* closed */ } return; }
  window.open(`https://wa.me/?text=${encodeURIComponent(`${text}\n${url}`)}`, "_blank", "noopener");
}

async function loadCost() {
  try {
    const u = await (await fetch("/api/usage")).json();
    $("cost").textContent = u.llm_calls_today ? `· AI cost today: $${u.today_usd.toFixed(4)}` : "";
  } catch { /* not important */ }
}

function card(p, i) {
  const li = el("li", "card reveal");
  li.style.setProperty("--i", Math.min(i, 12));
  li.dataset.id = p.id;
  li.tabIndex = 0;

  const row1 = el("div", "row1");
  const h = el("h3", "", p.name);
  const dist = el("span", "dist", fmtDist(p.distance_m));
  row1.append(h, dist);
  li.append(row1);

  const kind = el("div", "kind");
  kind.append(p.kind);
  if (p.cuisine) { kind.append(el("span", "dotsep"), p.cuisine.split(";").slice(0, 3).join(", ").replaceAll("_", " ")); }
  if (p.open_status) kind.append(el("span", `badge${p.open_status.open ? "" : " shut"}`, p.open_status.text));
  li.append(kind);
  if (p.address) li.append(el("div", "addr", p.address));
  if (p.opening_hours && !p.open_status) {
    const h2 = el("div", "hours");
    h2.append(icon("clock"), p.opening_hours);
    li.append(h2);
  }

  if (p.confidence && p.confidence < 60) li.append(el("div", "hours", "Not well verified. Check before you go."));

  const actions = el("div", "actions");
  actions.append(action("Directions", p.directions_url, "nav", "primary"));
  if (p.phone) {
    const num = p.phone.split(";")[0].trim();
    actions.append(action("Call", `tel:${num.replace(/\s/g, "")}`, "phone"));
  }
  if (p.website) actions.append(action("Website", safeUrl(p.website), "globe"));
  if (p.more_url) actions.append(action(p.more_url.includes("google.") ? "Reviews" : "Source", p.more_url, "ext"));
  const heart = button("act iconly", "", "heart", () => toggleSave(p, heart));
  heart.setAttribute("aria-label", `Save ${p.name}`);
  heart.setAttribute("aria-pressed", String(isSaved(p)));
  const send = button("act iconly", "", "share", () => share(p));
  send.setAttribute("aria-label", `Share ${p.name}`);
  actions.append(heart, send);
  li.append(actions);

  li.addEventListener("click", (e) => { if (!e.target.closest("a, button")) highlight(p.id, true); });
  li.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === li) highlight(p.id, true); });
  li.addEventListener("mouseenter", () => markers.get(p.id)?.setZIndexOffset(900));
  li.addEventListener("mouseleave", () => markers.get(p.id)?.setZIndexOffset(0));
  return li;
}

function action(text, href, iconName, cls = "") {
  const a = document.createElement("a");
  a.className = `act ${cls}`;
  a.href = href;
  a.append(icon(iconName), text);
  if (!href.startsWith("tel:")) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
  return a;
}

function popup(p) {
  const d = el("div");
  d.append(el("strong", "", p.name), document.createElement("br"), `${fmtDist(p.distance_m)} away · ${p.kind}`);
  return d;
}

function highlight(id, fromList) {
  document.querySelectorAll(".card.active").forEach((c) => c.classList.remove("active"));
  markers.forEach((m) => m.setIcon(pinIcon(false)));
  const c = document.querySelector(`.card[data-id="${CSS.escape(id)}"]`);
  const m = markers.get(id);
  c?.classList.add("active");
  if (!fromList) c?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  if (m) {
    m.setIcon(pinIcon(true));
    m.setZIndexOffset(1000);
    if (fromList) { moveMap(() => map.panTo(m.getLatLng(), { animate: true })); m.openPopup(); }
  }
}

function clearResults() {
  inflight?.abort();
  requestSeq++;
  current = null;
  clearPins();
  showWelcome();
}
// Everyday situations, worded so the free parser understands all of them.
const SITUATIONS = [
  ["Someone is unwell", "Hospitals and clinics", "hospital", "plus"],
  ["I need medicine", "Pharmacies", "pharmacy", "pill"],
  ["I need cash", "ATMs", "atm", "cash"],
  ["My vehicle broke down", "Mechanics and puncture repair", "mechanic", "wrench"],
  ["I'm hungry", "Restaurants", "restaurant", "food"],
  ["My phone is broken", "Mobile and electronics", "phone repair", "mobile"],
];
function situations() {
  return SITUATIONS.map(([title, sub, q, ic]) => {
    const li = el("li", "situation");
    const b = button("", "", ic, () => ask(q));
    const t = el("span");
    t.append(el("b", "", title), el("small", "", sub));
    b.append(t);
    li.append(b);
    return li;
  });
}
function showWelcome() {
  setStatus([el("div", "hello", "What's going on?")]);
  const hint = el("li", "hint");
  hint.append("Or say it your way: ");
  ["my tooth is paining", "pharmacy and atm", "दवाई की दुकान"].forEach((q) => hint.append(button("linkbtn", q, null, () => ask(q)), " "));
  $("results").replaceChildren(...situations(), hint);
}
function emptyState(title, body) {
  const li = el("li", "empty");
  const art = el("div", "art");
  art.append(icon("compass"));
  li.append(art, el("strong", "", title), body);
  return li;
}

// ---------- chips ----------
let categories = [];
async function loadChips() {
  try {
    const all = await (await fetch("/api/categories")).json();
    categories = QUICK.map((k) => all.find((c) => c.key === k)).filter(Boolean);
  } catch { categories = []; }
  renderChips();
}
function renderChips() {
  $("chips").replaceChildren(...categories.map((c) => {
    const b = el("button", `chip${state.category === c.key ? " active" : ""}`, c.label);
    b.type = "button";
    b.setAttribute("aria-pressed", String(state.category === c.key));
    b.onclick = () => pickCategory(c);
    return b;
  }));
}

// ---------- helpers ----------
function el(tag, cls = "", text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function bold(t) { return el("b", "", t); }
function safeUrl(u) {
  const url = u.split(";")[0].trim();
  return /^https?:\/\//i.test(url) ? url : `https://${url}`;   // never allow javascript: etc.
}
function fmtDist(m) { return m < 1000 ? `${m} m` : `${(m / 1000).toFixed(m < 10000 ? 1 : 0)} km`; }
function shorten(label) { return label.split(",").slice(0, 3).join(",").trim(); }

function syncUrl() {
  const p = new URLSearchParams();
  if (state.q) p.set("q", state.q);
  if (state.lat !== null) { p.set("lat", state.lat.toFixed(5)); p.set("lon", state.lon.toFixed(5)); }
  if (state.label) p.set("at", state.label);
  history.replaceState(null, "", `${location.pathname}?${p}`);
}

// ---------- boot ----------
(async function boot() {
  await loadChips();
  const p = new URLSearchParams(location.search);
  state.q = (p.get("q") || "").slice(0, 160);
  savedCount();
  fetch("/api/cities").then((r) => r.json()).then((list) => $("cities").replaceChildren(...list.map((c) => {
    const o = el("option"); o.value = c.name; return o;
  }))).catch(() => {});
  $("searchInput").value = state.q;
  if (p.get("lat") && p.get("lon")) {
    moveMap(() => map.setView([+p.get("lat"), +p.get("lon")], 14));
    return setLocation(+p.get("lat"), +p.get("lon"), p.get("at") || "Shared location");
  }
  // If location was granted before, use it straight away; otherwise start from a
  // default city and let the user opt in (no surprise permission prompt).
  try {
    const perm = await navigator.permissions?.query({ name: "geolocation" });
    if (perm?.state === "granted") return useGps();
  } catch { /* permissions API not supported */ }
  setLocation(DEFAULT_CENTER.lat, DEFAULT_CENTER.lon, DEFAULT_CENTER.label);
})();
