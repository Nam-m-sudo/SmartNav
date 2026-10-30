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
// Open Day fix 2: route messages go through sayWhenQuiet (app.js): they wait until
// the obstacle voice has FINISHED, then speak - obstacle first, navigation after.
// Important ones ("Turn left now", "You have reached your destination") go first
// in that queue and are kept up to 30 s; ordinary ones 15 s.
function navSay(text, urgency, opts = {}) {
  const el = document.getElementById("outStatus");
  if (el) { el.textContent = text; el.hidden = false; }
  sayWhenQuiet(text, urgency, { important: !!opts.important, key: opts.important ? null : "route" });
}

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
  // while navigating, the route gives the "keep going" updates - switch the obstacle reminder off
  if (route && savedReassure === null) {
    savedReassure = settings.reassureS;
    announcer.setOptions({ reassureS: 0 });
  } else if (!route && savedReassure !== null) {
    announcer.setOptions({ reassureS: savedReassure });
    savedReassure = null;
  }
});

/** Direction you are WALKING, from GPS (only when really moving), or null. */
function walkingCourse() {
  const p = outdoor.pos;
  if (p && p.heading !== null && p.heading !== undefined && !isNaN(p.heading) && (p.speed || 0) > 0.7) return p.heading;
  return null;
}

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
  navigator_.update(pos, currentHeading(), nowS(), walkingCourse());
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
// Record a path (Part 8 step 2: start + end names, GPS quality meter)
//
//   tap Record   -> "Where are you now?"  (start name, e.g. "Tower 4 entrance")
//   walk         -> GPS points are kept every 2 m; fuzzy ones (worse than
//                   path_max_acc_m) are skipped; the GPS quality is shown live
//                   and "GPS weak here" is spoken if it stays bad
//   tap Stop     -> "Where are you now?"  (end name, e.g. "Main gate")
//   saved        -> BOTH names become places. Say either one in "Where to"
//                   and you are guided along the path in that direction.
// ---------------------------------------------------------------------------
const recording = { on: false, points: [], skipped: 0, accs: [], start: "", weakRun: 0,
                    lastWeakSaid: -1e9, lastAcc: null, t0: 0 };

const recCfg = () => ({
  max: (outdoor.status && outdoor.status.path_max_acc_m) || 25,
  good: (outdoor.status && outdoor.status.path_good_acc_m) || 10,
  ok: (outdoor.status && outdoor.status.path_ok_acc_m) || 20,
});

function gpsGrade(acc) {
  const c = recCfg();
  return acc <= c.good ? "good" : acc <= c.ok ? "ok" : acc <= c.max ? "weak" : "too weak";
}

function recordPoint(pos) {
  const c = recCfg();
  recording.lastAcc = pos.acc;
  if (pos.acc > c.max) {                                     // too fuzzy to keep
    recording.skipped++;
    recording.weakRun++;
    // say it if the GPS stays bad for ~3 fixes (not for one bad reading), max every 20 s
    if (recording.weakRun >= 3 && nowS() - recording.lastWeakSaid > 20) {
      recording.lastWeakSaid = nowS();
      tell("GPS weak here. Keep walking slowly, or move away from tall walls.", 2);
    }
    showRecordInfo();
    return;
  }
  recording.weakRun = 0;
  recording.accs.push(pos.acc);
  const pts = recording.points, p = [pos.lat, pos.lon];
  if (!pts.length || distM(pts[pts.length - 1], p) >= 2) pts.push(p);
  showRecordInfo();
}

function recordedLength() {
  let m = 0;
  for (let i = 1; i < recording.points.length; i++) m += distM(recording.points[i - 1], recording.points[i]);
  return m;
}

function median(a) {
  if (!a.length) return null;
  const s = [...a].sort((x, y) => x - y), k = Math.floor(s.length / 2);
  return s.length % 2 ? s[k] : (s[k - 1] + s[k]) / 2;
}

function showRecordInfo() {
  const el = document.getElementById("recordInfo");
  el.hidden = !recording.on;
  if (!recording.on) return;
  const acc = recording.lastAcc, grade = acc === null ? "searching" : gpsGrade(acc);
  el.className = "hint record-info gps-" + grade.replace(" ", "-");
  el.innerHTML =
    `<b>Recording${recording.start ? " from " + escapeHtml(recording.start) : ""}</b><br>` +
    `${recording.points.length} points · about ${Math.round(recordedLength())} m<br>` +
    `GPS now: ${acc === null ? "searching…" : "±" + Math.round(acc) + " m (" + grade + ")"}` +
    (recording.skipped ? ` · ${recording.skipped} fuzzy point${recording.skipped > 1 ? "s" : ""} skipped` : "");
}

/** Ask for a place name: typed text first, else voice, else a typing box. */
async function askPlaceName(question) {
  const typed = document.getElementById("destInput").value.trim();
  if (typed) { document.getElementById("destInput").value = ""; return typed; }
  tell(question, 1);
  await new Promise((r) => setTimeout(r, 1800));             // let the question finish before the mic opens
  let name = await askByVoice(question);
  if (!name) name = prompt(question) || "";
  return name.trim();
}

function setRecordButton(on) {
  const btn = document.getElementById("recordBtn");
  btn.textContent = on ? "■ Stop and save path" : "⏺ Record a path";
  btn.classList.toggle("recording", on);
}

document.getElementById("recordBtn").addEventListener("click", async () => {
  speaker.unlock();
  if (!recording.on) {
    const pos = await waitForFix(6000);
    if (!pos) { tell("No GPS position yet. Go to an open area first.", 2); return; }
    const start = await askPlaceName("Where are you now? Say the name of this place.");
    // a start name is optional - without it the path only works towards its end
    Object.assign(recording, { on: true, points: [], skipped: 0, accs: [], start, weakRun: 0,
                               lastAcc: null, t0: nowS() });
    recordPoint(pos);
    setRecordButton(true);
    const g = gpsGrade(pos.acc);
    tell((start ? `Recording from ${start}. ` : "Recording. ") +
         (g === "good" || g === "ok" ? "GPS is good. " : `GPS is ${g} here, plus or minus ${Math.round(pos.acc)} metres. `) +
         "Walk to the destination, then tap Stop and save.", 1);
    showRecordInfo();
    return;
  }
  // stop
  if (outdoor.pos) recordPoint(outdoor.pos);
  recording.on = false;
  setRecordButton(false);
  showRecordInfo();
  const end = await askPlaceName("Where are you now? Say the name of this place.");
  if (!end) { tell("Path not saved, no name given.", 2); return; }
  const quality = { median_acc_m: median(recording.accs) !== null ? Math.round(median(recording.accs)) : null,
                    max_acc_m: recording.accs.length ? Math.round(Math.max(...recording.accs)) : null,
                    kept: recording.accs.length, skipped: recording.skipped,
                    duration_s: Math.round(nowS() - recording.t0) };
  const body = { name: end, start: recording.start, points: recording.points, quality };
  const data = await savePath(body);
  if (!data) {
    // laptop not reachable right now: keep the path ON THE PHONE and save it later
    pendingPaths.push(body);
    storePending();
    tell("The laptop is not reachable. The path is kept on the phone and will be saved when the connection is back.", 2);
    return;
  }
  if (!data.ok) { tell(data.error || "Could not save the path", 2); return; }
  announceSaved(data);
});


// ---------------------------------------------------------------------------
// Never lose a recorded path (Part 8 step 3): if the laptop can't be reached
// when you tap Stop and save, the path waits on the phone and is saved
// automatically as soon as the connection is back.
// ---------------------------------------------------------------------------
const PENDING_KEY = "smartnav.pendingPaths";
let pendingPaths = [];
try { pendingPaths = JSON.parse(localStorage.getItem(PENDING_KEY)) || []; } catch (e) { pendingPaths = []; }
function storePending() {
  try { localStorage.setItem(PENDING_KEY, JSON.stringify(pendingPaths)); } catch (e) { /* private mode: memory only */ }
}

/** POST a path. Returns the server's answer, or null if the laptop was not reachable. */
async function savePath(body) {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 8000);
    const resp = await fetch("/api/paths", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), signal: ctrl.signal });
    clearTimeout(timer);
    return await resp.json();
  } catch (e) {
    return null;
  }
}

function announceSaved(data, late = false) {
  let msg = (late ? "Path saved now. " : "") + (data.start
    ? `Saved the path from ${data.start} to ${data.end}, ${sayDist(data.length_m)}. Say either name in Where to.`
    : `Saved the path to ${data.end}, ${sayDist(data.length_m)}. Say its name in Where to.`);
  if (data.quality === "weak") {
    msg += " Warning: the GPS was weak on this path. Record it again in daylight or a more open area if you can.";
  } else if (data.quality === "ok") {
    msg += " GPS was okay.";
  } else if (data.quality === "good") {
    msg += " GPS was good.";
  }
  tell(msg, data.quality === "weak" ? 2 : 1);
  document.getElementById("placesPanel").open = true;
  refreshPlaces();
}

let retrying = false;
setInterval(async () => {
  if (!pendingPaths.length || retrying) return;
  retrying = true;
  try {
    const body = pendingPaths[0];
    const data = await savePath(body);
    if (data) {                                   // laptop answered (saved, or refused with a reason)
      pendingPaths.shift();
      storePending();
      if (data.ok) announceSaved(data, true);
      else tell("A kept path could not be saved: " + (data.error || "error"), 2);
    }
  } finally {
    retrying = false;
  }
}, 5000);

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
