/*
 * SmartNav phone page.
 *
 * Two ways to run (the laptop decides, see server/config.py CAMERA_SOURCE):
 *
 *  PHONE CAMERA mode (default)
 *    grab newest camera picture -> shrink -> send to laptop -> wait for answer
 *    -> speak if needed -> repeat.  Only ONE picture is "in flight" at a time,
 *    so the laptop always works on the freshest view (no growing delay).
 *
 *  GLASSES mode (listen only)
 *    another camera (WiFi glasses, IP Webcam app, webcam) feeds the laptop.
 *    The phone just asks "anything new?" and speaks - it is the earphone.
 *
 * Voice rules (when to talk, repeats, priorities) are in voice.js.
 */

const $ = (id) => document.getElementById(id);
const video = $("video");
const startBtn = $("startBtn");

const state = {
  running: false,
  glasses: false,          // true = listen-only mode
  lens: "normal",          // lens actually in use: "wide" (0.5x) or "normal" (1x)
  stream: null,
  wakeLock: null,
  canvas: document.createElement("canvas"),
  cfg: { frame_max_side: 640, jpeg_quality: 0.7 },
  lastRtt: 0,
  connected: null,         // null = unknown, true/false after first attempt
  cameraOk: null,          // glasses mode: is the laptop getting pictures?
  times: [],               // recent completion times, for updates/sec
  lastResult: null,
};

// ---------------------------------------------------------------------------
// Settings (remembered on this phone)
// ---------------------------------------------------------------------------
const SETTINGS_KEY = "smartnav.voice";
const settings = Object.assign(
  { enabled: true, rate: 1.15, detail: "full", reassureS: 15, beeps: true, lens: "wide" },
  loadSettings());
if (settings.rate === 1.05) settings.rate = 1.15;    // Open Day final: "Normal" voice is a bit faster now

function loadSettings() {
  try { return JSON.parse(localStorage.getItem(SETTINGS_KEY)) || {}; } catch (e) { return {}; }
}
function saveSettings() {
  try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings)); } catch (e) { /* private mode */ }
}

// ---------------------------------------------------------------------------
// Voice
// ---------------------------------------------------------------------------
const speaker = new Speaker();
const announcer = new Announcer((text, urgency) => speaker.say(text, urgency), settings);
speaker.onIdle = () => announcer.speechEnded(performance.now() / 1000);

function applySettings() {
  announcer.setOptions(settings);
  speaker.rate = settings.rate;
  speaker.beeps = settings.beeps;
  document.querySelectorAll(".seg").forEach((seg) => {
    seg.querySelectorAll("button").forEach((b) => {
      b.classList.toggle("on", String(settings[seg.dataset.key]) === b.dataset.v);
      b.setAttribute("aria-pressed", b.classList.contains("on"));
    });
  });
}

document.querySelectorAll(".seg").forEach((seg) => {
  seg.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const v = b.dataset.v;
    settings[seg.dataset.key] = v === "true" ? true : v === "false" ? false : isNaN(+v) ? v : +v;
    saveSettings();
    applySettings();
    speaker.unlock();
    speaker.say(b.textContent, 1);           // spoken confirmation of the choice
    if (seg.dataset.key === "lens" && state.running && !state.glasses) switchLens();
  });
});

/** System messages (connection etc.) - always spoken, even if guidance voice is off. */
function system(text, urgency = 1) { speaker.say(text, urgency); }

// ---------------------------------------------------------------------------
// Open Day fix 2: route messages ("In 30 metres, turn left") and one-off notices
// ("Busy road ...") NEVER talk over the obstacle voice. They wait in this queue
// until the obstacle sentence has finished and the voice has been quiet for a
// moment, then they are said - obstacle first, navigation after.
// ---------------------------------------------------------------------------
const quietQueue = [];
const QUIET_GAP_MS = 700;                 // pause after the obstacle sentence before the route speaks

function sayWhenQuiet(text, urgency = 1, opts = {}) {
  const item = { text, urgency, t: Date.now(), important: !!opts.important,
                 maxWaitMs: (opts.maxWaitS || (opts.important ? 30 : 15)) * 1000, key: opts.key || null };
  if (item.key) {                          // a newer message of the same kind replaces the old one
    const i = quietQueue.findIndex((q) => q.key === item.key);
    if (i >= 0) quietQueue.splice(i, 1);
  }
  quietQueue.push(item);
}

setInterval(() => {
  const now = Date.now();
  for (let i = quietQueue.length - 1; i >= 0; i--) {
    if (now - quietQueue[i].t > quietQueue[i].maxWaitMs) quietQueue.splice(i, 1);   // too old: useless now
  }
  if (!quietQueue.length || !speaker.quietFor(QUIET_GAP_MS)) return;
  const o = window.smartnavObstacle;
  if (o && o.urgency >= 3 && now - o.t < 2500) return;     // a Stop is going on: wait
  let k = quietQueue.findIndex((q) => q.important);           // important first ("You have reached ...")
  if (k < 0) k = 0;
  const item = quietQueue.splice(k, 1)[0];
  speaker.say(item.text, item.urgency);
}, 250);

function vibrate(pattern) {
  // Android only - iPhone browsers ignore this silently
  if (navigator.vibrate) navigator.vibrate(pattern);
}

// ---------------------------------------------------------------------------
// UI helpers
// ---------------------------------------------------------------------------
function setConn(text, kind) {
  const el = $("conn");
  el.textContent = text;
  el.className = "pill " + (kind === "ok" ? "pill-ok" : kind === "bad" ? "pill-bad"
    : kind === "weak" ? "pill-weak" : "pill-off");
}

function setGuidance(text, urgency) {
  $("guidanceText").textContent = text;
  $("guidanceBox").dataset.urgency = urgency === undefined ? "" : String(urgency);
}

function showWarning(html) {
  const w = $("warning");
  w.innerHTML = html;
  w.hidden = !html;
}

function updateStats(result, rtt, bytes) {
  const now = performance.now();
  state.times.push(now);
  while (state.times.length > 20) state.times.shift();
  if (state.times.length >= 2) {
    const span = (state.times[state.times.length - 1] - state.times[0]) / 1000;
    $("sFps").textContent = ((state.times.length - 1) / span).toFixed(1);
  }
  $("sRtt").textContent = rtt ? Math.round(rtt) + " ms" : "–";
  $("sServer").textContent = Math.round(result.server_ms) + " ms";
  $("sSize").textContent = bytes ? (bytes / 1024).toFixed(0) + " KB" : "–";
  if (result.timing) {
    $("sYolo").textContent = Math.round(result.timing.infer_ms) + " ms";
    $("sDepth").textContent = result.timing.depth_ms ? Math.round(result.timing.depth_ms) + " ms" : "off";
  }
  $("sFloor").textContent = !result.floor ? "–" : result.floor.floor_found
    ? "seen · " + result.floor.camera_pitch_deg + "°" : "not seen";
  $("sObj").textContent = (result.objects || []).length;
}

// ---------------------------------------------------------------------------
// Camera (phone mode)
// ---------------------------------------------------------------------------
const CAM_SIZE = { width: { ideal: 1280 }, height: { ideal: 720 } };

/** Back camera. With the "Wide" setting, use the 0.5x ultra-wide lens if the
 *  phone has one: it sees about 1.5x more to the sides (walls, gaps, people
 *  coming from the side) - the narrow 1x view was cutting most things off. */
async function openCamera() {
  let stream = await navigator.mediaDevices.getUserMedia({
    audio: false, video: Object.assign({ facingMode: { ideal: "environment" } }, CAM_SIZE) });
  state.lens = "normal";
  if (settings.lens === "wide") {
    try {
      // iPhone: the ultra-wide lens is its own camera ("Back Ultra Wide Camera").
      // (labels are only readable after camera permission - that is why we opened one first)
      const cams = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
      const uw = cams.find((d) => /ultra\s*-?\s*wide/i.test(d.label) && !/front/i.test(d.label));
      if (uw) {
        const wide = await navigator.mediaDevices.getUserMedia({
          audio: false, video: Object.assign({ deviceId: { exact: uw.deviceId } }, CAM_SIZE) });
        stream.getTracks().forEach((t) => t.stop());
        stream = wide;
        state.lens = "wide";
      } else {
        // Android Chrome: some phones offer zoom below 1x on the normal camera
        const track = stream.getVideoTracks()[0];
        const caps = track.getCapabilities ? track.getCapabilities() : {};
        if (caps.zoom && caps.zoom.min < 0.9) {
          await track.applyConstraints({ advanced: [{ zoom: Math.max(caps.zoom.min, 0.5) }] });
          state.lens = "wide";
        }
      }
    } catch (e) { console.warn("wide lens:", e); }
    if (state.lens !== "wide") showWarning("This phone's browser does not offer the 0.5x wide lens - using the normal camera.");
  }
  video.srcObject = stream;
  await video.play();
  $("previewHint").hidden = true;
  showLens();
  return stream;
}

// ---------------------------------------------------------------------------
// Torch (phone flashlight) - Part 8 step 3. Lights the ground 2-4 m ahead at
// night so the camera can see steps and obstacles. Works on Android Chrome and
// on iPhone Safari (iOS 17.5+); not every lens has a torch (the 0.5x lens may
// not - then switch to Normal 1x in Settings).
// ---------------------------------------------------------------------------
state.torch = false;

async function applyTorch(on, { speak = true } = {}) {
  const track = state.stream && state.stream.getVideoTracks()[0];
  if (!track) {
    if (speak) speaker.say("Tap Start first, then switch the torch on", 2);
    return false;
  }
  try {
    await track.applyConstraints({ advanced: [{ torch: on }] });
    const s = track.getSettings ? track.getSettings() : {};
    if (on && s.torch === false) throw new Error("torch ignored");
    state.torch = on;
    showTorch();
    if (speak) speaker.say(on ? "Torch on" : "Torch off", 1);
    return true;
  } catch (e) {
    state.torch = false;
    showTorch();
    if (speak && on) {
      speaker.say(state.lens === "wide"
        ? "The torch does not work with the wide lens on this phone. Choose Normal lens in Settings, then try again."
        : "The torch is not available in this browser.", 2);
    }
    return false;
  }
}

function showTorch() {
  const b = $("torchBtn");
  if (!b) return;
  b.textContent = state.torch ? "🔦 Torch: ON" : "🔦 Torch: off";
  b.classList.toggle("on", state.torch);
  b.setAttribute("aria-pressed", state.torch);
}

$("torchBtn").addEventListener("click", () => { speaker.unlock(); applyTorch(!state.torch); });

function showLens() {
  const chip = $("camChip");
  if (chip && !state.glasses) chip.textContent = state.lens === "wide" ? "Phone camera · 0.5x" : "Phone camera · 1x";
}

async function switchLens() {
  try {
    if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
    const wantTorch = state.torch;
    state.stream = await openCamera();
    speaker.say(state.lens === "wide" ? "Wide lens on" : "Normal lens on", 1);
    if (wantTorch) applyTorch(true, { speak: false });
  } catch (e) {
    showWarning("Camera could not restart: <b>" + e.name + "</b>. Tap Stop, then Start.");
  }
}

function grabFrame() {
  // Shrink so the longest side = frame_max_side, keep the shape
  const vw = video.videoWidth, vh = video.videoHeight;
  if (!vw || !vh) return Promise.resolve(null);
  const c0 = netCfg();
  const maxSide = net.low ? c0.low_frame_max_side : state.cfg.frame_max_side;   // smaller on a slow link
  const quality = net.low ? c0.low_jpeg_quality : state.cfg.jpeg_quality;
  const scale = Math.min(1, maxSide / Math.max(vw, vh));
  const w = Math.round(vw * scale), h = Math.round(vh * scale);
  const c = state.canvas;
  if (c.width !== w) c.width = w;
  if (c.height !== h) c.height = h;
  c.getContext("2d").drawImage(video, 0, 0, w, h);
  return new Promise((resolve) => c.toBlob(resolve, "image/jpeg", quality));
}

// ---------------------------------------------------------------------------
// Keep the screen on while navigating
// ---------------------------------------------------------------------------
async function keepAwake() {
  try {
    if ("wakeLock" in navigator) state.wakeLock = await navigator.wakeLock.request("screen");
  } catch (e) { /* not fatal */ }
}

document.addEventListener("visibilitychange", () => {
  if (state.running && document.visibilityState === "visible") {
    keepAwake();
    net.lastOk = performance.now();       // paused while hidden - don't count that as silence
  }
});

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------------------------------
// Connection health (Part 8 step 1)
//
// Analogy: a phone call on a bad line. One crackle doesn't mean the call
// dropped - you wait a moment. Only when you hear nothing for several seconds
// do you say "the call dropped". Before: ONE slow picture = "Laptop not
// reachable". Now:
//   - each picture has a time limit (net.timeout_ms); a late one is dropped
//     and a FRESH picture is sent (an old answer would describe the past)
//   - 1-2 failures       -> pill "Weak signal", keep trying quickly
//   - slow answers       -> pill "Weak signal", "Signal weak" spoken once,
//                           smaller pictures are sent until the link recovers
//   - N failures in a row or nothing for net.lost_after_s
//                        -> "Connection lost. Stop walking" (spoken, vibrates)
//   - first good answer  -> "Connected again", guidance starts fresh
// ---------------------------------------------------------------------------
const NET_DEFAULTS = { timeout_ms: 4000, lost_after_fails: 3, lost_after_s: 6, weak_rtt_ms: 1500,
                       good_rtt_ms: 1000, low_frame_max_side: 480, low_jpeg_quality: 0.55 };
const net = {
  fails: 0,              // failures in a row
  lastOk: 0,             // performance.now() of the last good answer
  rttAvg: 0,             // smoothed round-trip time (ms)
  low: false,            // sending smaller pictures because the link is slow
  weak: false,           // "Signal weak" state (spoken once per episode)
  lastWeakSpoken: -1e9,
  dropped: 0,            // pictures that got no answer (shown in Performance)
};
const netCfg = () => Object.assign({}, NET_DEFAULTS, state.cfg.net || {});

function netReset() {
  Object.assign(net, { fails: 0, lastOk: performance.now(), rttAvg: 0, low: false, weak: false, dropped: 0 });
}

/** fetch() with a time limit: a request that hangs is cancelled. */
async function fetchTimed(url, options, ms) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    return await fetch(url, Object.assign({}, options, { signal: ctrl.signal }));
  } finally {
    clearTimeout(timer);
  }
}

function setWeak(on) {
  if (on === net.weak) return;
  net.weak = on;
  if (state.connected === false) return;          // "lost" message already covers it
  if (on) {
    setConn("Weak signal", "weak");
    const now = performance.now();
    if (now - net.lastWeakSpoken > 30000) {       // say it at most every 30 s
      net.lastWeakSpoken = now;
      system("Signal weak. Walk slowly", 2);
    }
  } else {
    setConn("Connected", "ok");
  }
}

/** One answer came back in rtt ms. */
function netOk(rtt) {
  const c = netCfg();
  net.fails = 0;
  net.lastOk = performance.now();
  net.rttAvg = net.rttAvg ? 0.7 * net.rttAvg + 0.3 * rtt : rtt;
  // slow link -> smaller pictures; recovered -> normal pictures again
  if (!net.low && net.rttAvg > c.weak_rtt_ms) net.low = true;
  else if (net.low && net.rttAvg < c.good_rtt_ms) net.low = false;
  foundServer();
  setWeak(net.rttAvg > c.weak_rtt_ms);
}

/** One picture failed (timeout, network error, server error). */
function netFail() {
  const c = netCfg();
  net.fails += 1;
  net.dropped += 1;
  $("sDrop").textContent = String(net.dropped);
  const silentS = (performance.now() - net.lastOk) / 1000;
  if (net.fails >= c.lost_after_fails || silentS >= c.lost_after_s) {
    lostServer();
  } else {
    net.low = true;                               // try a smaller picture next
    setWeak(true);
  }
}

function lostServer() {
  if (state.connected !== false) {
    setConn("No connection", "bad");
    setGuidance("Laptop not reachable - stop walking", 3);
    system("Connection lost. Stop walking", 3);
    vibrate([300, 100, 300]);
    state.connected = false;
    net.weak = false;
    drawBoxes([]);                                // old boxes would be misleading
  }
}

function foundServer() {
  if (state.connected !== true) {
    const wasLost = state.connected === false;
    state.connected = true;
    setConn("Connected", "ok");
    if (wasLost) {
      announcer.reset();                          // speak the current guidance again, fresh
      system("Connected again");
    }
  }
}

/** Watchdog: a picture that HANGS (no answer, no error) must not keep the user
 *  waiting in silence. Checked twice a second, independent of the requests. */
setInterval(() => {
  if (!state.running || state.glasses || state.connected === false || document.visibilityState !== "visible") return;
  const silentS = (performance.now() - net.lastOk) / 1000;
  const c = netCfg();
  if (silentS >= c.lost_after_s) lostServer();
  else if (silentS >= c.weak_rtt_ms / 1000 * 2) setWeak(true);   // ~3 s of silence
}, 500);

/** Wait before retrying: quick at first (a single hiccup), slower once lost. */
function retryDelay() {
  return state.connected === false ? 1000 : 250;
}

// ---------------------------------------------------------------------------
// Loop 1: phone camera -> laptop -> voice
// ---------------------------------------------------------------------------
async function sendLoop() {
  while (state.running) {
    if (document.visibilityState !== "visible") {   // browser in background: pause
      await sleep(300);
      continue;
    }
    const blob = await grabFrame();
    if (!blob) { await sleep(100); continue; }

    const t0 = performance.now();
    try {
      const resp = await fetchTimed("/api/frame", {
        method: "POST",
        headers: { "Content-Type": "image/jpeg", "X-Round-Trip-Ms": String(Math.round(state.lastRtt)),
                   "X-Lens": state.lens,
                   "X-Steps-Per-S": String(window.smartnavCadence ? window.smartnavCadence().toFixed(2) : 0) },
        body: blob,
        cache: "no-store",
      }, netCfg().timeout_ms);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const result = await resp.json();
      const rtt = performance.now() - t0;
      state.lastRtt = rtt;
      if (!state.running) break;
      netOk(rtt);
      updateStats(result, rtt, blob.size);
      handleResult(result);
    } catch (err) {
      if (!state.running) break;
      console.warn("frame failed:", err.name || err);
      netFail();
      await sleep(retryDelay());
    }
  }
}

// ---------------------------------------------------------------------------
// Loop 2: glasses mode - just listen for the laptop's newest result
// ---------------------------------------------------------------------------
async function listenLoop() {
  let seq = 0, lastNew = performance.now();
  while (state.running) {
    try {
      const t0 = performance.now();
      // the laptop itself waits up to ~2.5 s for a new result, so allow that extra
      const resp = await fetchTimed("/api/latest?after=" + seq, { cache: "no-store" }, netCfg().timeout_ms + 3000);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      if (!state.running) break;
      net.fails = 0;
      net.lastOk = performance.now();
      foundServer();
      if (data.result && performance.now() - t0 < netCfg().weak_rtt_ms) setWeak(false);
      if (data.seq < seq) seq = 0;              // server was restarted
      if (data.result) {
        seq = data.seq;
        lastNew = performance.now();
        updateStats(data.result, 0, 0);
        handleResult(data.result);
      }
      const silentS = (performance.now() - lastNew) / 1000;
      const ok = data.camera_connected && silentS < 4;
      if (ok !== state.cameraOk) {
        if (!ok) {
          setGuidance("Glasses camera not sending pictures", 3);
          system("Camera lost", 3);
          vibrate([300, 100, 300]);
        } else if (state.cameraOk === false) {
          system("Camera back");
        }
        state.cameraOk = ok;
      }
    } catch (err) {
      if (!state.running) break;
      netFail();
      await sleep(retryDelay());
    }
  }
}

// ---------------------------------------------------------------------------
// Every new result
// ---------------------------------------------------------------------------
function handleResult(result) {
  state.lastResult = result;
  const objects = result.objects || [];
  // Part 8 step 5: the stairs box is drawn too (purple-ish gold), so the audience sees it
  const st = result.stairs;
  const extra = st && st.seen && st.box
    ? [{ label: "stairs" + (st.dir ? " " + st.dir : ""), box: st.box, priority: 2, visible: true,
         distance_m: st.dist_m === undefined ? null : st.dist_m }] : [];
  if (!state.glasses) drawBoxes(objects.concat(extra));     // glasses mode shows the laptop's own drawing
  if (window.handleAwareness) window.handleAwareness(result);   // aware.js: one-off notices, stairs question
  const g = result.guidance;
  // remembered so route instructions can wait while an obstacle is being announced
  window.smartnavObstacle = { urgency: g ? g.urgency : 0, t: performance.now() };
  if (g) {
    setGuidance(g.say, g.urgency);
    announcer.onGuidance(g, performance.now() / 1000);
    if (g.changed && g.urgency >= 3) vibrate([250, 80, 250]);
  } else {
    // no depth model running -> only describe what YOLO sees
    setGuidance(objects.length ? describeScene({ objects: objects.slice(0, 1) }) : "Path clear", objects.length ? 1 : 0);
  }
  // Open Day fix: outdoors, parked cars 12-15 m away cluttered the "Seen" line -> only things within 10 m
  const near = result.mode === "outdoor"
    ? objects.filter((o) => o.distance_m === null || o.distance_m === undefined || o.distance_m <= 10)
    : objects;
  const seen = near.slice(0, 3)
    .map((o) => o.label + (o.distance_m !== null ? " " + o.distance_m.toFixed(1) + " m" : ""));
  $("guidanceSub").textContent = seen.length ? "Seen: " + seen.join(", ") : "";
}

const BOX_COLORS = { 3: "#e5735f", 2: "#e6af28", 1: "#ebdcc8" };

function drawBoxes(objects) {
  // The preview uses object-fit: contain (whole video visible, black bars
  // around it), so work out where the picture sits to place boxes correctly.
  const cv = $("overlay");
  const rect = cv.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(rect.width * dpr)) cv.width = Math.round(rect.width * dpr);
  if (cv.height !== Math.round(rect.height * dpr)) cv.height = Math.round(rect.height * dpr);
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, rect.width, rect.height);
  const vw = video.videoWidth, vh = video.videoHeight;
  if (!vw || !vh) return;
  const scale = Math.min(rect.width / vw, rect.height / vh);
  const dw = vw * scale, dh = vh * scale;
  const ox = (rect.width - dw) / 2, oy = (rect.height - dh) / 2;
  ctx.font = "600 13px system-ui, sans-serif";
  ctx.textBaseline = "top";
  for (const o of objects) {
    const [x1, y1, x2, y2] = o.box;
    const x = ox + x1 * dw, y = oy + y1 * dh, w = (x2 - x1) * dw, h = (y2 - y1) * dh;
    const color = BOX_COLORS[o.priority] || "#fff";
    ctx.lineWidth = o.visible ? 3 : 1.5;
    ctx.strokeStyle = color;
    ctx.strokeRect(x, y, w, h);
    const label = o.label + (o.distance_m !== null ? " " + o.distance_m.toFixed(1) + " m" : "");
    const tw = ctx.measureText(label).width + 8;
    const ly = Math.max(0, y - 18);
    ctx.fillStyle = color;
    ctx.fillRect(x, ly, tw, 18);
    ctx.fillStyle = "#1c120c";
    ctx.fillText(label, x + 4, ly + 2);
  }
}

function clearBoxes() {
  const cv = $("overlay");
  cv.getContext("2d").clearRect(0, 0, cv.width, cv.height);
}

// ---------------------------------------------------------------------------
// Start / stop
// ---------------------------------------------------------------------------
async function start() {
  // Sound must start inside the tap on iPhone - do it before anything else
  speaker.unlock();
  speaker.stopAll();
  system(state.glasses ? "Starting. Listening to glasses camera" : "Starting");
  announcer.reset();
  showWarning("");

  if (state.glasses) {
    const feed = $("glassesFeed");
    feed.src = "/stream.mjpg?t=" + Date.now();
    feed.hidden = false;
    $("previewHint").hidden = true;
  } else {
    try {
      state.stream = await openCamera();
    } catch (err) {
      system("Camera could not start", 3);
      showWarning("Camera could not start: <b>" + err.name + "</b>. " +
        "Allow camera permission for this site in the browser settings, then reload.");
      return;
    }
  }
  await keepAwake();
  state.running = true;
  state.connected = null;
  netReset();
  $("sDrop").textContent = "0";
  state.cameraOk = null;
  setGuidance("Starting…");
  startBtn.textContent = "Stop";
  startBtn.classList.add("running");
  startBtn.setAttribute("aria-label", "Stop navigation");
  if (state.glasses) listenLoop(); else sendLoop();
}

function stop() {
  state.running = false;
  state.torch = false;            // stopping the camera switches the light off
  showTorch();
  if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
  state.stream = null;
  if (state.wakeLock) { state.wakeLock.release().catch(() => {}); state.wakeLock = null; }
  video.srcObject = null;
  const feed = $("glassesFeed");
  feed.removeAttribute("src");            // closes the video stream to the laptop
  feed.hidden = true;
  clearBoxes();
  $("guidanceSub").textContent = "";
  $("previewHint").hidden = false;
  startBtn.textContent = "Start";
  startBtn.classList.remove("running");
  startBtn.setAttribute("aria-label", "Start navigation");
  setConn("Stopped", "off");
  setGuidance("Tap Start");
  speaker.stopAll();
  system("Stopped");
}

startBtn.addEventListener("click", () => (state.running ? stop() : start()));

function repeat() {
  speaker.unlock();
  const text = announcer.lastText || (state.running ? $("guidanceText").textContent : "Tap Start to begin");
  speaker.say(text, 3);
}
$("repeatBtn").addEventListener("click", repeat);
$("guidanceBox").addEventListener("click", repeat);

$("aroundBtn").addEventListener("click", () => {
  speaker.unlock();
  speaker.say(state.running ? describeScene(state.lastResult) : "Tap Start first", 3);
});

$("voiceTestBtn").addEventListener("click", () => {
  speaker.unlock();
  speaker.say("Voice guidance is working. Chair ahead. Move to your left.", 2);
  vibrate(200);
});

// ---------------------------------------------------------------------------
// On page load
// ---------------------------------------------------------------------------
applySettings();

(async function init() {
  try {
    state.cfg = await (await fetch("/api/config", { cache: "no-store" })).json();
  } catch (e) { /* keep defaults */ }
  const forced = new URLSearchParams(location.search).get("listen");
  state.glasses = forced !== null ? forced !== "0" : state.cfg.camera_source === "opencv";
  $("camChip").textContent = state.glasses ? "Glasses camera" : "Phone camera";
  $("previewHint").textContent = state.glasses
    ? "Glasses mode: the laptop's camera view appears here"
    : "Camera preview appears here";
  if (!state.glasses && (!window.isSecureContext || !navigator.mediaDevices)) {
    startBtn.disabled = true;
    showWarning("This page must be opened with <b>https://</b> for the camera to work. " +
      "Use the https address printed by the laptop server.");
  }
})();
