/*
 * SmartNav phone page.
 *
 * The loop is simple on purpose:
 *   grab newest camera picture -> shrink -> send to laptop -> wait for answer -> repeat
 * Only ONE picture is "in flight" at a time, so the laptop always works on the
 * freshest view of the world (no backlog of old frames = no growing delay).
 */

const $ = (id) => document.getElementById(id);
const video = $("video");
const startBtn = $("startBtn");

const state = {
  running: false,
  stream: null,
  wakeLock: null,
  canvas: document.createElement("canvas"),
  cfg: { frame_max_side: 640, jpeg_quality: 0.7 },
  lastRtt: 0,
  connected: null,        // null = unknown, true/false after first attempt
  times: [],              // recent completion times, for updates/sec
};

// ---------------------------------------------------------------------------
// Voice (browser's built-in text-to-speech: works on Android and iPhone)
// ---------------------------------------------------------------------------
function speak(text, { interrupt = true } = {}) {
  if (!("speechSynthesis" in window)) return;
  if (interrupt) window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.rate = 1.05;
  u.lang = "en-IN";
  window.speechSynthesis.speak(u);
}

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
  el.className = "pill " + (kind === "ok" ? "pill-ok" : kind === "bad" ? "pill-bad" : "pill-off");
}

function setGuidance(text) { $("guidanceText").textContent = text; }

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
  $("sRtt").textContent = Math.round(rtt) + " ms";
  $("sServer").textContent = Math.round(result.server_ms) + " ms";
  $("sSize").textContent = (bytes / 1024).toFixed(0) + " KB";
  if (result.timing) {
    $("sYolo").textContent = Math.round(result.timing.infer_ms) + " ms";
    $("sDepth").textContent = result.timing.depth_ms ? Math.round(result.timing.depth_ms) + " ms" : "off";
  }
  $("sFloor").textContent = !result.floor ? "–" : result.floor.floor_found
    ? "seen · " + result.floor.camera_pitch_deg + "°" : "not seen";
  $("sObj").textContent = (result.objects || []).length;
}

// ---------------------------------------------------------------------------
// Camera
// ---------------------------------------------------------------------------
async function openCamera() {
  const constraints = {
    audio: false,
    video: {
      facingMode: { ideal: "environment" },   // back camera
      width: { ideal: 1280 },
      height: { ideal: 720 },
    },
  };
  const stream = await navigator.mediaDevices.getUserMedia(constraints);
  video.srcObject = stream;
  await video.play();
  $("previewHint").hidden = true;
  return stream;
}

function grabFrame() {
  // Shrink so the longest side = frame_max_side, keep the shape
  const vw = video.videoWidth, vh = video.videoHeight;
  if (!vw || !vh) return Promise.resolve(null);
  const scale = Math.min(1, state.cfg.frame_max_side / Math.max(vw, vh));
  const w = Math.round(vw * scale), h = Math.round(vh * scale);
  const c = state.canvas;
  if (c.width !== w) c.width = w;
  if (c.height !== h) c.height = h;
  c.getContext("2d").drawImage(video, 0, 0, w, h);
  return new Promise((resolve) => c.toBlob(resolve, "image/jpeg", state.cfg.jpeg_quality));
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
  if (state.running && document.visibilityState === "visible") keepAwake();
});

// ---------------------------------------------------------------------------
// Main loop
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
      const resp = await fetch("/api/frame", {
        method: "POST",
        headers: { "Content-Type": "image/jpeg", "X-Round-Trip-Ms": String(Math.round(state.lastRtt)) },
        body: blob,
        cache: "no-store",
      });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const result = await resp.json();
      const rtt = performance.now() - t0;
      state.lastRtt = rtt;

      if (state.connected !== true) {
        setConn("Connected", "ok");
        if (state.connected === false) speak("Connected again");
        state.connected = true;
        setGuidance("Streaming…");
      }
      updateStats(result, rtt, blob.size);
      handleResult(result);
    } catch (err) {
      if (state.connected !== false) {
        setConn("No server", "bad");
        setGuidance("Laptop not reachable");
        speak("Connection lost");
        vibrate([300, 100, 300]);
        state.connected = false;
      }
      await sleep(1000);       // wait a bit before retrying
    }
  }
}

function handleResult(result) {
  const objects = result.objects || [];
  drawBoxes(objects);
  // Part 3: SHOW (not speak yet) what is nearest. Part 4/5 turn this into
  // spoken guidance ("Turn left", "Stop"...).
  const path = result.path;
  let headline = null;                     // the object already named in the big text
  if (path && path.nearest_m !== null && path.nearest_m < 3) {
    setGuidance(cap(path.label || "obstacle") + " " + path.nearest_m.toFixed(1) + " m ahead");
    headline = objects.find((o) => o.id === path.object_id) || null;
  } else if (objects.length) {
    headline = objects[0];
    setGuidance(describe(headline));
  } else {
    setGuidance("Path clear");
  }
  const others = objects.filter((o) => o !== headline).slice(0, 3)
    .map((o) => o.label + (o.distance_m !== null ? " " + o.distance_m.toFixed(1) + " m" : ""));
  $("guidanceSub").textContent = others.length ? "Also: " + others.join(", ") : "";
}

function whereText(direction) {
  if (direction === "ahead") return "ahead";
  if (direction === "left" || direction === "right") return "on your " + direction;
  return direction;                       // "slightly left" / "slightly right"
}

function describe(o) {
  const dist = o.distance_m !== null ? " " + o.distance_m.toFixed(1) + " m" : "";
  return cap(o.label) + dist + ", " + whereText(o.direction);
}

const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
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

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------------------------------
// Start / stop
// ---------------------------------------------------------------------------
async function start() {
  // Speaking inside the tap "unlocks" audio on iPhone
  speak("Starting");
  showWarning("");
  try {
    state.cfg = await (await fetch("/api/config", { cache: "no-store" })).json();
  } catch (e) { /* keep defaults */ }

  try {
    state.stream = await openCamera();
  } catch (err) {
    speak("Camera could not start");
    showWarning("Camera could not start: <b>" + err.name + "</b>. " +
      "Allow camera permission for this site in the browser settings, then reload.");
    return;
  }
  await keepAwake();
  state.running = true;
  state.connected = null;
  startBtn.textContent = "Stop";
  startBtn.classList.add("running");
  startBtn.setAttribute("aria-label", "Stop navigation");
  sendLoop();
}

function stop() {
  state.running = false;
  if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
  state.stream = null;
  if (state.wakeLock) { state.wakeLock.release().catch(() => {}); state.wakeLock = null; }
  video.srcObject = null;
  clearBoxes();
  $("guidanceSub").textContent = "";
  $("previewHint").hidden = false;
  startBtn.textContent = "Start";
  startBtn.classList.remove("running");
  startBtn.setAttribute("aria-label", "Start navigation");
  setConn("Stopped", "off");
  setGuidance("Tap Start");
  speak("Stopped");
}

startBtn.addEventListener("click", () => (state.running ? stop() : start()));
$("voiceTestBtn").addEventListener("click", () => {
  speak("Voice guidance is working. Turn left. Keep going. Stop.");
  vibrate(200);
});

// ---------------------------------------------------------------------------
// Checks on page load
// ---------------------------------------------------------------------------
if (!window.isSecureContext || !navigator.mediaDevices) {
  startBtn.disabled = true;
  showWarning("This page must be opened with <b>https://</b> for the camera to work. " +
    "Use the https address printed by the laptop server.");
}
