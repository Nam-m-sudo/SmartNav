/*
 * SmartNav - Open Day final: step counter (are you walking FAST?).
 *
 * The phone's motion sensor feels each footstep as a bump in acceleration.
 * We count bumps over the last 4 seconds -> steps per second. This number goes
 * to the laptop with every picture (X-Steps-Per-S). Only when you walk fast
 * (more than ~2.2 steps per second) and something is within 3 m does it say
 * "Walking fast. Slow down" - at a normal pace you only hear directions.
 *
 * iPhone asks permission for motion once (on the Start tap, with the compass).
 */
(function () {
  "use strict";
  const steps = [];            // times (ms) of detected steps
  let lp = null;               // slow average of the acceleration (gravity + posture)
  let last = 0, armed = true;

  function onMotion(e) {
    const a = e.accelerationIncludingGravity;
    if (!a || a.x === null) return;
    const mag = Math.sqrt(a.x * a.x + a.y * a.y + a.z * a.z);
    lp = lp === null ? mag : lp + 0.08 * (mag - lp);       // the steady part
    const bump = mag - lp;                                  // the step bump
    const now = Date.now();
    if (armed && bump > 1.6 && now - last > 280) {          // a step (max ~3.5 steps/s)
      steps.push(now);
      last = now;
      armed = false;
    } else if (bump < 0.4) {
      armed = true;                                         // wait for the bump to settle before the next step
    }
    while (steps.length && now - steps[0] > 4000) steps.shift();
  }

  async function start() {
    try {
      if (typeof DeviceMotionEvent !== "undefined" && DeviceMotionEvent.requestPermission) {
        const r = await DeviceMotionEvent.requestPermission();
        if (r !== "granted") return;
      }
      window.addEventListener("devicemotion", onMotion);
    } catch (e) { /* no motion sensor: never "walking fast" */ }
  }

  let started = false;
  const btn = document.getElementById("startBtn");
  if (btn) btn.addEventListener("click", () => { if (!started) { started = true; start(); } });

  /** steps per second over the last 4 s (0 when standing still) */
  window.smartnavCadence = function () {
    const now = Date.now();
    const recent = steps.filter((t) => now - t <= 4000);
    return recent.length >= 3 ? recent.length / 4 : 0;
  };
})();
