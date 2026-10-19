/*
 * SmartNav - Part 7 glue: connects the Navigator (navigate.js) to the phone page.
 *
 *   - compass (asks permission on the first tap on iPhone)
 *   - every GPS fix -> navigator.update() -> spoken turn instructions
 *   - route instructions WAIT while an obstacle warning is active (obstacles win)
 *   - off route -> automatic new route to the same destination
 *   - "Record a path": walk it once, then it is a saved place you can be guided along
 *   - tap the map: save that point as a place, or go there
 *
 * Uses speaker, announcer, settings (app.js) and outdoor, planRoute, refreshPlaces,
 * askByVoice, waitForFix (outdoor.js).
 */

const compass = new Compass();
const nowS = () => performance.now() / 1000;

// ---------------------------------------------------------------------------
// Route messages politely wait for obstacle warnings
// ---------------------------------------------------------------------------
let navPending = null;

function obstacleBusy() {
  const o = window.smartnavObstacle;
  return o && o.urgency >= 2 && performance.now() - o.t < 2500;
}

function navSay(text, urgency) {
  const el = document.getElementById("outStatus");
  if (el) { el.textContent = text; el.hidden = false; }
  if (obstacleBusy()) { navPending = { text, urgency, t: nowS() }; return; }
  tell(text, urgency);
}

setInterval(() => {                       // deliver a waiting route message once the way is clear
  if (navPending && !obstacleBusy()) {
    if (nowS() - navPending.t < 12) speaker.say(navPending.text, navPending.urgency);
    navPending = null;
  }
}, 500);

const navigator_ = new Navigator(navSay);
navigator_.onReroute = () => {
  if (outdoor.dest) planRoute(outdoor.dest, { reroute: true });
};

// ---------------------------------------------------------------------------
// Route set / cleared -> navigator on / off
// ---------------------------------------------------------------------------
let savedReassure = null;
document.addEventListener("smartnav:route", (e) => {
  const route = e.detail;
  navigator_.setRoute(route, nowS());
  navPending = null;
  // while navigating, the route gives the "keep going" updates - switch the obstacle reminder off
  if (route && savedReassure === null) {
    savedReassure = settings.reassureS;
    announcer.setOptions({ reassureS: 0 });
  } else if (!route && savedReassure !== null) {
    announcer.setOptions({ reassureS: savedReassure });
    savedReassure = null;
  }
});

function currentHeading() {
  const h = compass.get();
  if (h !== null) return h;
  const p = outdoor.pos;                                  // fallback: direction of walking from GPS
  if (p && p.heading !== null && p.heading !== undefined && !isNaN(p.heading) && (p.speed || 0) > 0.7) return p.heading;
  return null;
}

document.addEventListener("smartnav:gps", (e) => {
  const pos = e.detail;
  if (recording.on) recordPoint(pos);
  if (!outdoor.route) return;
  navigator_.update(pos, currentHeading(), nowS());
  highlightStep();
});

function highlightStep() {
  const st = navigator_.state, items = document.querySelectorAll("#stepsList li");
  if (!st) return;
  let k = 0;
  while (k < items.length && st.done[k]) k++;
  items.forEach((li, i) => li.classList.toggle("now", i === Math.max(1, k) || (k === 0 && i === 0)));
}

// compass needs a tap on iPhone - start it on the first useful tap
["tabOutdoor", "startBtn", "whereBtn", "searchBtn"].forEach((id) => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("click", () => compass.start());
});

// show compass direction next to the GPS accuracy (handy when testing)
setInterval(() => {
  const h = compass.get(), el = document.getElementById("gpsText");
  if (!el || !outdoor.on) return;
  el.textContent = el.textContent.replace(/ · facing.*$/, "") +
    (h !== null ? ` · facing ${["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.floor(((h % 360) + 22.5) / 45) % 8]}` : "");
}, 1000);

// ---------------------------------------------------------------------------
// Record a path
// ---------------------------------------------------------------------------
const recording = { on: false, points: [], skipped: 0 };

function recordPoint(pos) {
  if (pos.acc > 25) { recording.skipped++; showRecordInfo(); return; }        // too fuzzy to keep
  const pts = recording.points, p = [pos.lat, pos.lon];
  if (!pts.length || distM(pts[pts.length - 1], p) >= 2) pts.push(p);
  showRecordInfo();
}

function recordedLength() {
  let m = 0;
  for (let i = 1; i < recording.points.length; i++) m += distM(recording.points[i - 1], recording.points[i]);
  return m;
}

function showRecordInfo() {
  const el = document.getElementById("recordInfo");
  el.hidden = !recording.on;
  el.textContent = `Recording: ${recording.points.length} points, about ${Math.round(recordedLength())} m` +
    (recording.skipped ? ` (${recording.skipped} weak-GPS points skipped)` : "");
}

document.getElementById("recordBtn").addEventListener("click", async () => {
  speaker.unlock();
  const btn = document.getElementById("recordBtn");
  if (!recording.on) {
    const pos = await waitForFix(6000);
    if (!pos) { tell("No GPS position yet. Go to an open area first.", 2); return; }
    recording.on = true;
    recording.points = [];
    recording.skipped = 0;
    recordPoint(pos);
    btn.textContent = "■ Stop and save path";
    btn.classList.add("recording");
    tell("Recording the path. Walk to the destination, then tap Stop and save.", 1);
    showRecordInfo();
    return;
  }
  // stop
  recording.on = false;
  btn.textContent = "⏺ Record a path";
  btn.classList.remove("recording");
  showRecordInfo();
  if (outdoor.pos) recordPoint(outdoor.pos);
  let name = document.getElementById("destInput").value.trim();
  if (!name) name = await askByVoice("Say a name for this path…");
  if (!name) name = prompt("Name for this path (e.g. Library):") || "";
  if (!name) { tell("Path not saved, no name given.", 2); return; }
  const resp = await fetch("/api/paths", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, points: recording.points }) });
  const data = await resp.json();
  if (!data.ok) { tell(data.error || "Could not save the path", 2); return; }
  tell(`Saved the path to ${data.name}, ${sayDist(data.length_m)}. Say its name in Where to, to be guided along it.`, 1);
  document.getElementById("destInput").value = "";
  document.getElementById("placesPanel").open = true;
  refreshPlaces();
});

// ---------------------------------------------------------------------------
// Tap the map -> save that point as a place, or go there
// ---------------------------------------------------------------------------
let picked = null, pickMarker = null;

function hookMap() {
  if (!outdoor.map) { setTimeout(hookMap, 1000); return; }
  outdoor.map.on("click", (e) => {
    picked = { lat: e.latlng.lat, lon: e.latlng.lng };
    if (pickMarker) pickMarker.setLatLng(e.latlng);
    else pickMarker = L.circleMarker(e.latlng, { radius: 9, color: "#2b1d14", weight: 3, fillColor: "#e5735f", fillOpacity: 1 }).addTo(outdoor.map);
    document.getElementById("mapPick").hidden = false;
  });
}
hookMap();

document.getElementById("pickSaveBtn").addEventListener("click", async () => {
  if (!picked) return;
  speaker.unlock();
  let name = document.getElementById("destInput").value.trim() || prompt("Name for this place (e.g. Metro station):") || "";
  if (!name) return;
  const resp = await fetch("/api/places", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, lat: picked.lat, lon: picked.lon }) });
  const data = await resp.json();
  if (!data.ok) { tell(data.error || "Could not save", 2); return; }
  tell("Saved " + data.name, 1);
  document.getElementById("destInput").value = "";
  document.getElementById("mapPick").hidden = true;
  document.getElementById("placesPanel").open = true;
  refreshPlaces();
});

document.getElementById("pickGoBtn").addEventListener("click", () => {
  if (!picked) return;
  speaker.unlock();
  document.getElementById("mapPick").hidden = true;
  planRoute({ lat: picked.lat, lon: picked.lon, name: "the point on the map" });
});
