/*
 * SmartNav - Part 6: Outdoor route setup (phone side).
 *
 *   Indoor | Outdoor switch  -> tells the laptop which depth model to use
 *   GPS                      -> where you are (phone's location, accuracy in metres)
 *   "Where to?"              -> say a place  -> saved places first, then map search
 *   Save this place          -> stand somewhere, give it a name (most reliable for demos)
 *   Route                    -> OpenRouteService walking route, spoken summary + map
 *
 * Part 7 will use `outdoor.route` and `outdoor.pos` to guide you turn by turn.
 * Uses `speaker` and `system()` from app.js.
 */

const outdoor = {
  on: false,
  watchId: null,
  pos: null,            // {lat, lon, acc, heading, speed, t}
  route: null,
  status: { has_key: true, outdoor_depth: false, gps_max_accuracy_m: 40, walk_max_m: 3000 },
  map: null, meMarker: null, meCircle: null, destMarker: null, line: null,
  mapFailed: false,
};
window.outdoor = outdoor;

const $o = (id) => document.getElementById(id);

/** Speak an outdoor message AND show it on screen (errors must be visible even if the sound is off). */
function tell(text, urgency = 1) {
  speaker.say(text, urgency);
  const el = $o("outStatus");
  if (el) { el.textContent = text; el.hidden = false; }
}

// ---------------------------------------------------------------------------
// Indoor / Outdoor tabs
// ---------------------------------------------------------------------------
async function setMode(mode, { announce = true } = {}) {
  const isOut = mode === "outdoor";
  outdoor.on = isOut;
  $o("tabIndoor").classList.toggle("on", !isOut);
  $o("tabOutdoor").classList.toggle("on", isOut);
  $o("tabIndoor").setAttribute("aria-selected", !isOut);
  $o("tabOutdoor").setAttribute("aria-selected", isOut);
  $o("outdoor").hidden = !isOut;
  document.body.classList.toggle("outdoor-mode", isOut);
  try { localStorage.setItem("smartnav.mode", mode); } catch (e) { /* ignore */ }
  try {
    await fetch("/api/mode", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }) });
  } catch (e) { /* laptop not reachable - the main loop will say so */ }
  if (isOut) {
    startGps();
    loadMap();
    refreshPlaces();
    if (announce) {
      let t = "Outdoor mode. Tap Where to, and say your destination.";
      if (!outdoor.status.has_key) t = "Outdoor mode. The route key is missing on the laptop.";
      tell(t, 1);
    }
  } else {
    stopGps();
    if (announce) tell("Indoor mode", 1);
  }
}

$o("tabIndoor").addEventListener("click", () => { speaker.unlock(); setMode("indoor"); });
$o("tabOutdoor").addEventListener("click", () => { speaker.unlock(); setMode("outdoor"); });

// ---------------------------------------------------------------------------
// GPS
// ---------------------------------------------------------------------------
function startGps() {
  if (outdoor.watchId !== null) return;
  if (!("geolocation" in navigator)) {
    $o("gpsText").textContent = "GPS: not available on this phone";
    return;
  }
  $o("gpsText").textContent = "GPS: searching…";
  outdoor.watchId = navigator.geolocation.watchPosition(
    (p) => {
      const c = p.coords;
      outdoor.pos = { lat: c.latitude, lon: c.longitude, acc: c.accuracy,
                      heading: c.heading, speed: c.speed, t: Date.now() };
      const good = c.accuracy <= outdoor.status.gps_max_accuracy_m;
      $o("gpsText").textContent = `GPS: ±${Math.round(c.accuracy)} m` + (good ? "" : " (weak - go to an open area)");
      updateMe();
      document.dispatchEvent(new CustomEvent("smartnav:gps", { detail: outdoor.pos }));   // Part 7 listens
    },
    (err) => {
      const msg = err.code === 1 ? "permission denied - allow Location for this site"
        : err.code === 3 ? "no fix yet (go outside)" : "error";
      $o("gpsText").textContent = "GPS: " + msg;
      if (err.code === 1) tell("Location permission is off. Allow location for this site.", 2);
    },
    { enableHighAccuracy: true, maximumAge: 2000, timeout: 20000 });
}

function stopGps() {
  if (outdoor.watchId !== null) navigator.geolocation.clearWatch(outdoor.watchId);
  outdoor.watchId = null;
  $o("gpsText").textContent = "GPS: off";
}

/** Wait up to `ms` for a GPS fix (first fix can take a few seconds outdoors). */
async function waitForFix(ms = 8000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (outdoor.pos && Date.now() - outdoor.pos.t < 15000) return outdoor.pos;
    await new Promise((r) => setTimeout(r, 300));
  }
  return outdoor.pos;
}

// ---------------------------------------------------------------------------
// Map (Leaflet + OpenStreetMap - for sighted helpers / the demo audience)
// ---------------------------------------------------------------------------
function loadScript(src) {
  return new Promise((res, rej) => {
    const s = document.createElement("script");
    s.src = src; s.onload = res; s.onerror = rej;
    document.head.appendChild(s);
  });
}

async function loadMap() {
  if (outdoor.map || outdoor.mapFailed) return;
  try {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
    document.head.appendChild(css);
    await loadScript("https://unpkg.com/leaflet@1.9.4/dist/leaflet.js");
    $o("map").hidden = false;
    outdoor.map = L.map("map", { zoomControl: true, attributionControl: true }).setView([12.9716, 77.5946], 16);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "© OpenStreetMap contributors" }).addTo(outdoor.map);
    updateMe(true);
    if (outdoor.route) drawRoute(outdoor.route);
  } catch (e) {
    outdoor.mapFailed = true;            // no internet on the phone - map is optional
    $o("map").hidden = true;
  }
}

function updateMe(center = false) {
  if (!outdoor.map || !outdoor.pos) return;
  const ll = [outdoor.pos.lat, outdoor.pos.lon];
  if (!outdoor.meMarker) {
    outdoor.meCircle = L.circle(ll, { radius: outdoor.pos.acc, color: "#d4af37", weight: 1, fillOpacity: 0.15 }).addTo(outdoor.map);
    outdoor.meMarker = L.circleMarker(ll, { radius: 8, color: "#2b1d14", weight: 3, fillColor: "#d4af37", fillOpacity: 1 }).addTo(outdoor.map);
    center = true;
  } else {
    outdoor.meMarker.setLatLng(ll);
    outdoor.meCircle.setLatLng(ll).setRadius(outdoor.pos.acc);
  }
  if (center && !outdoor.route) outdoor.map.setView(ll, 17);
}

function drawRoute(route) {
  if (!outdoor.map) return;
  if (outdoor.line) outdoor.line.remove();
  if (outdoor.destMarker) outdoor.destMarker.remove();
  if (!route) return;
  outdoor.line = L.polyline(route.coords, { color: "#e5735f", weight: 6, opacity: 0.9,
    dashArray: route.direct ? "8 10" : null }).addTo(outdoor.map);
  outdoor.destMarker = L.marker([route.to.lat, route.to.lon]).addTo(outdoor.map).bindPopup(route.to.name);
  outdoor.map.fitBounds(outdoor.line.getBounds(), { padding: [30, 30] });
}

// ---------------------------------------------------------------------------
// Voice input ("Where to?")
// ---------------------------------------------------------------------------
function listenOnce() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return Promise.reject(new Error("unsupported"));
  return new Promise((resolve) => {
    const rec = new SR();
    rec.lang = "en-IN";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    let done = false;
    const finish = (text) => { if (!done) { done = true; resolve(text); } };
    rec.onresult = (e) => finish(e.results[0][0].transcript);
    rec.onerror = () => finish(null);
    rec.onend = () => finish(null);
    rec.start();                       // must start inside the tap (iPhone rule)
    setTimeout(() => { try { rec.stop(); } catch (e) { /* */ } }, 8000);
  });
}

async function askByVoice(prompt) {
  speaker.unlock();
  speaker.stopAll();
  const btn = $o("whereBtn");
  const old = btn.textContent;
  btn.textContent = "🎤 Listening…";
  setGuidanceText(prompt);
  try {
    const text = await listenOnce();
    speaker.resetAudio();              // iPhone: speech goes quiet after the microphone was used
    return text;
  } catch (e) {
    tell("Voice search doesn't work in this browser. Please type the place.", 2);
    $o("destInput").focus();
    return null;
  } finally {
    btn.textContent = old;
  }
}

function setGuidanceText(t) {
  const el = document.getElementById("guidanceText");
  if (el && !state.running) el.textContent = t;
}

$o("whereBtn").addEventListener("click", async () => {
  const text = await askByVoice("Say where you want to go…");
  if (!text) { tell("I didn't hear a place. Tap Where to and try again.", 2); return; }
  $o("destInput").value = text;
  findAndRoute(text);
});

$o("searchBtn").addEventListener("click", () => {
  speaker.unlock();
  const t = $o("destInput").value.trim();
  if (t) findAndRoute(t);
});
$o("destInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { speaker.unlock(); $o("searchBtn").click(); }
});

// ---------------------------------------------------------------------------
// Find a destination, then plan the route
// ---------------------------------------------------------------------------
const fmtDist = (m) => (m >= 1000 ? (m / 1000).toFixed(1) + " km" : Math.round(m) + " m");
const sayDist = (m) => (m >= 1000 ? (Math.round(m / 100) / 10) + " kilometres"
  : (m >= 30 ? Math.round(m / 10) * 10 : Math.round(m)) + " metres");

async function findAndRoute(text) {
  tell("Searching for " + text, 1);
  const pos = await waitForFix(4000);
  const q = new URLSearchParams({ q: text });
  if (pos) { q.set("lat", pos.lat); q.set("lon", pos.lon); }
  let data;
  try {
    data = await (await fetch("/api/find?" + q, { cache: "no-store" })).json();
  } catch (e) {
    tell("Laptop not reachable", 3);
    return;
  }
  if (!data.ok) { tell(data.error || "Search failed", 2); showResults([]); return; }
  showResults(data.results);
  if (!data.results.length) {
    tell(`I couldn't find ${data.query}. Try another name, or save the place first.`, 2);
    return;
  }
  const best = data.results[0];
  if (best.source !== "saved" && best.distance_m !== undefined && best.distance_m > outdoor.status.walk_max_m) {
    // e.g. "Global Mall" not on the map, but a PVR 9 km away is - never walk someone there by accident
    tell(`The nearest match is ${best.label.split(",")[0]}, ${sayDist(best.distance_m)} away. ` +
      "That is too far to walk. Try another name, or save the place when you are there.", 2);
    return;
  }
  const where = best.distance_m !== undefined ? `, ${sayDist(best.distance_m)} away` : "";
  // recorded paths announce "Getting route to ..." themselves - don't say it twice
  tell(`Found ${best.source === "saved" ? "saved place " : ""}${best.label}${where}.` +
       (best.path || best.paths ? "" : " Getting the route."), 2);
  planRoute(best);
}

function showResults(list) {
  const box = $o("results");
  box.innerHTML = "";
  for (const r of list.slice(0, 5)) {
    const b = document.createElement("button");
    b.className = "result" + (r.source === "saved" ? " saved" : "");
    b.innerHTML = `<span>${r.source === "saved" ? (r.path ? "🛤️ " : "⭐ ") : ""}${escapeHtml(r.label)}</span>` +
      (r.distance_m !== undefined ? `<span class="dist">${fmtDist(r.distance_m)}</span>` : "");
    b.addEventListener("click", () => { speaker.unlock(); tell("Route to " + r.name, 1); planRoute(r); });
    box.appendChild(b);
  }
}

const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function planRoute(dest, { reroute = false } = {}) {
  outdoor.dest = dest;                     // remembered for re-routing (Part 7)
  const pos = await waitForFix(8000);
  if (!pos) { tell("No GPS position yet. Go to an open area and try again.", 3); return; }
  if (pos.acc > 100) { tell(`GPS is too weak, plus or minus ${Math.round(pos.acc)} metres. Move to an open area.`, 3); return; }
  if (pos.acc > outdoor.status.gps_max_accuracy_m) tell("GPS is weak, the route may be a little off.", 1);
  const st = document.getElementById("outStatus");
  if (st && !reroute) { st.textContent = "Finding the route…"; st.hidden = false; }
  const body = JSON.stringify({ from: { lat: pos.lat, lon: pos.lon },
                                to: { lat: dest.lat, lon: dest.lon, name: dest.name || dest.label,
                                      path: dest.path || null, paths: dest.paths || null } });
  let data = null;
  for (let attempt = 0; attempt < 2 && !data; attempt++) {     // a weak mobile signal can drop one request
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 35000);
      const resp = await fetch("/api/route", { method: "POST", headers: { "Content-Type": "application/json" },
                                              body, signal: ctrl.signal });
      clearTimeout(timer);
      data = await resp.json();
    } catch (e) {
      if (attempt === 0) await new Promise((r) => setTimeout(r, 1500));
    }
  }
  if (!data) {
    tell("Could not reach the laptop for the route. Check the phone's internet and try again.", 3);
    return;
  }
  if (!data.ok) { tell(data.error || "Could not get a route", 2); return; }
  setRoute(data.route);
  // Open Day fix: a new route after going off the route is announced SHORT (the full summary
  // repeated again and again was the "New route ... 180 metres ..." loop)
  if (reroute) sayWhenQuiet("New route found.", 1, { key: "route" });
  else tell(data.route.summary, 2);
}

function setRoute(route) {
  outdoor.route = route;
  document.dispatchEvent(new CustomEvent("smartnav:route", { detail: route }));   // Part 7 listens
  if (!route) {
    $o("routeText").textContent = "";
    $o("stepsPanel").hidden = true;
    drawRoute(null);
    return;
  }
  $o("routeText").textContent = `→ ${route.to.name} · ${fmtDist(route.distance_m)}` +
    (route.direct ? " · straight (no mapped path)"
      : route.recorded ? " · recorded path"
      : ` · ${Math.max(1, Math.round(route.duration_s / 60))} min`);
  const ol = $o("stepsList");
  ol.innerHTML = "";
  for (const s of route.steps) {
    const li = document.createElement("li");
    li.textContent = s.instruction + (s.distance_m >= 5 ? ` (${fmtDist(s.distance_m)})` : "");
    ol.appendChild(li);
  }
  $o("stepsPanel").hidden = false;
  drawRoute(route);
}

$o("clearRouteBtn").addEventListener("click", async () => {
  speaker.unlock();
  try { await fetch("/api/route", { method: "DELETE" }); } catch (e) { /* */ }
  setRoute(null);
  showResults([]);
  tell("Route cleared", 1);
});

// ---------------------------------------------------------------------------
// Saved places
// ---------------------------------------------------------------------------
async function refreshPlaces() {
  const q = new URLSearchParams();
  if (outdoor.pos) { q.set("lat", outdoor.pos.lat); q.set("lon", outdoor.pos.lon); }
  let data;
  try { data = await (await fetch("/api/places?" + q, { cache: "no-store" })).json(); } catch (e) { return; }
  const box = $o("placesList");
  box.innerHTML = "";
  if (!data.places.length) { box.textContent = "No saved places yet. Stand somewhere and tap Save this place."; return; }
  for (const p of data.places) {
    const row = document.createElement("div");
    row.className = "result-row";
    const b = document.createElement("button");
    b.className = "result saved";
    b.innerHTML = `<span>${p.path ? "🛤️" : "⭐"} ${escapeHtml(p.name)}</span>` +
      (p.distance_m !== undefined ? `<span class="dist">${fmtDist(p.distance_m)}</span>` : "");
    b.addEventListener("click", () => { speaker.unlock(); tell("Route to " + p.name, 1); planRoute(p); });
    const del = document.createElement("button");
    del.className = "del-btn";
    del.textContent = "✕";
    del.setAttribute("aria-label", "Delete " + p.name);
    del.addEventListener("click", async () => {
      const keys = p.paths ? p.paths.map((l) => l[0]) : (p.path ? [p.path] : []);
      if (!confirm(`Delete saved place "${p.name}"` +
                   (keys.length ? ` and its recorded path${keys.length > 1 ? "s" : ""} (${keys.join(", ")})?` : "?"))) return;
      if (keys.length) {
        for (const k of keys) await fetch("/api/paths/" + encodeURIComponent(k), { method: "DELETE" });
      } else {
        await fetch("/api/places/" + encodeURIComponent(p.name), { method: "DELETE" });
      }
      refreshPlaces();
    });
    row.append(b, del);
    box.appendChild(row);
  }
}

$o("savePlaceBtn").addEventListener("click", async () => {
  speaker.unlock();
  let name = $o("destInput").value.trim();
  if (!name) {
    name = await askByVoice("Say a name for this place…");
    if (!name) { tell("No name heard. Type a name in the box, then tap Save this place.", 2); return; }
  }
  const pos = await waitForFix(8000);
  if (!pos) { tell("No GPS position yet. Go to an open area and try again.", 3); return; }
  if (pos.acc > 50) tell(`GPS is weak, plus or minus ${Math.round(pos.acc)} metres. Saving anyway.`, 1);
  const resp = await fetch("/api/places", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, lat: pos.lat, lon: pos.lon, accuracy: pos.acc }) });
  const data = await resp.json();
  if (!data.ok) { tell(data.error || "Could not save", 2); return; }
  tell("Saved " + data.name, 1);
  $o("destInput").value = "";
  $o("placesPanel").open = true;
  refreshPlaces();
});

// ---------------------------------------------------------------------------
// On page load
// ---------------------------------------------------------------------------
(async function initOutdoor() {
  try {
    const s = await (await fetch("/api/outdoor/status", { cache: "no-store" })).json();
    outdoor.status = s;
    if (s.route) setRoute(s.route);
  } catch (e) { /* laptop not reachable yet */ }
  let saved = "indoor";
  try { saved = localStorage.getItem("smartnav.mode") || "indoor"; } catch (e) { /* */ }
  setMode(saved, { announce: false });
})();
