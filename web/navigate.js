/*
 * SmartNav - Part 7: turn-by-turn navigation (phone side).
 *
 * Analogy: a friend holding the map while you walk.
 *   - They know where you are on the route (GPS) and which way you face (compass).
 *   - "In 30 metres, turn left onto Mysore Road" ... then "Turn left now".
 *   - If you wander off: "You are off the route. Finding a new route."
 *   - If you face backwards: "You are facing the wrong way. Turn around."
 *   - Nearby place with no mapped path: "Tower four entrance, 40 metres, slightly right."
 *   - Under a canopy (weak GPS) they stop giving turns rather than guess:
 *     "GPS signal is weak. Route paused. Obstacle guidance continues."
 *   - Obstacles ALWAYS win: while "Stop" / "Turn left" for an obstacle is being
 *     said, route messages wait.
 *
 * `Navigator` has no browser code, so tests/test_navigate.js can walk a whole
 * route on the laptop with Node. `Compass` (bottom) is the browser part.
 */

(function (root) {
"use strict";

const NAV_DEFAULTS = {
  prepareM: 35,          // "In 30 metres, turn left"
  nowM: 10,              // "Turn left now"
  arriveM: 12,           // closer than this to the destination = arrived
  offRouteM: 25,         // farther than this from the route line ...
  offRouteFixes: 3,      // ... for 3 GPS fixes in a row = off route
  rerouteGapS: 45,       // don't ask for a new route more often than this
  pauseAccM: 40,         // GPS worse than this -> pause turn instructions
  resumeAccM: 30,        // ... resume when better than this
  progressS: 30,         // "Continue ... 120 metres to the next turn" every 30 s if quiet
  directEveryS: 12,      // direct guidance: repeat direction this often
  wrongWayDeg: 120,      // facing more than this away from the route = wrong way
  wrongWayFixes: 3,      // ... for this many fixes when the WALKING direction (GPS) says so
  wrongWayCompassFixes: 5,   // Open Day fix: the phone compass alone is often off outdoors
                             // (vehicles, metal gates, held at an angle) -> needs more proof
  wrongWayRepeatS: 30,   // and is said at most every 30 s
  arriveRepeatS: 6,      // "You have reached your destination" is said again once, 6 s later
};

// ---------------------------------------------------------------------------
// geometry helpers (metres / degrees)
// ---------------------------------------------------------------------------
const R_EARTH = 6371000;
const rad = (d) => (d * Math.PI) / 180;
const deg = (r) => (r * 180) / Math.PI;

function distM(a, b) {
  const p1 = rad(a[0]), p2 = rad(b[0]);
  const dp = p2 - p1, dl = rad(b[1] - a[1]);
  const h = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * R_EARTH * Math.asin(Math.sqrt(h));
}

function bearingDeg(a, b) {
  const p1 = rad(a[0]), p2 = rad(b[0]), dl = rad(b[1] - a[1]);
  const y = Math.sin(dl) * Math.cos(p2);
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
  return (deg(Math.atan2(y, x)) + 360) % 360;
}

/** signed angle from a to b, -180..180 (positive = b is to the right of a) */
const angleDiff = (a, b) => ((b - a + 540) % 360) - 180;

/** Nearest point on the route polyline: {along, off, seg} (metres from start, metres from line). */
function project(coords, cum, p) {
  const lat0 = p[0], kx = 111320 * Math.cos(rad(lat0)), ky = 111320;
  const xy = (c) => [(c[1] - p[1]) * kx, (c[0] - p[0]) * ky];      // p at origin
  let best = { along: 0, off: Infinity, seg: 0 };
  for (let i = 0; i < coords.length - 1; i++) {
    const [x1, y1] = xy(coords[i]), [x2, y2] = xy(coords[i + 1]);
    const dx = x2 - x1, dy = y2 - y1, L2 = dx * dx + dy * dy || 1e-9;
    let t = -(x1 * dx + y1 * dy) / L2;
    t = Math.max(0, Math.min(1, t));
    const qx = x1 + t * dx, qy = y1 + t * dy, off = Math.hypot(qx, qy);
    if (off < best.off) best = { along: cum[i] + t * (cum[i + 1] - cum[i]), off, seg: i };
  }
  return best;
}

function sayDist(m) {
  if (m >= 1000) return (Math.round(m / 100) / 10) + " kilometres";
  const v = m >= 30 ? Math.round(m / 10) * 10 : Math.max(1, Math.round(m));
  return v + (v === 1 ? " metre" : " metres");
}

const COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"];
const compassWord = (b) => COMPASS[Math.floor(((b % 360) + 22.5) / 45) % 8];

/** relative direction words for a target `rel` degrees from where you face */
function sideWords(rel) {
  const a = Math.abs(rel), side = rel > 0 ? "right" : "left";
  if (a <= 20) return "straight ahead";
  if (a <= 55) return "slightly " + side;
  if (a <= 135) return "to your " + side;
  return "behind you. Turn around";
}

/** "Turn left onto Mysore Road" -> phrase to put after "In 30 metres, " */
function turnPhrase(step) {
  const ins = (step.instruction || "").replace(/\.$/, "");
  return ins.charAt(0).toLowerCase() + ins.slice(1);
}

/** Short "now" version: "Turn left now", "Keep right now", "Make a u-turn now" */
function nowPhrase(step) {
  const t = step.turn || "";
  if (step.type === 9) return "Make a u-turn now";
  if (step.type === 7 || step.type === 8) return "Take the roundabout now";
  if (step.type === 6) return "Continue straight";
  if (t.startsWith("keep")) return t.charAt(0).toUpperCase() + t.slice(1) + " now";
  if (t) return "Turn " + t + " now";
  return (step.instruction || "Turn now").replace(/\.$/, "");
}

// ---------------------------------------------------------------------------
class Navigator {
  constructor(say, opts = {}) {
    this.say = say;                           // say(text, urgency)
    this.opts = Object.assign({}, NAV_DEFAULTS, opts);
    this.onReroute = null;                    // called with no args when a new route is needed
    this.route = null;
  }

  setRoute(route, now = 0) {
    this.route = route;
    // the re-route pause survives a NEW route (before: it was reset, so a new route could be
    // replaced again 3 seconds later -> "New route ..." over and over)
    if (this.lastRerouteAt === undefined) this.lastRerouteAt = -1e9;
    this.state = { arrived: false, arrivedAt: 0, arriveRepeated: false, paused: false, offCount: 0, wrongCount: 0,
                   lastReroute: this.lastRerouteAt, joined: false,
                   lastSpoke: now, lastWrongWay: -1e9, prep: {}, done: {}, directSide: null,
                   directSideCount: 0, toldStartSide: false };
    if (!route) return;
    const c = route.coords;
    this.cum = [0];
    for (let i = 1; i < c.length; i++) this.cum.push(this.cum[i - 1] + distM(c[i - 1], c[i]));
    // where along the route each step (turn) happens
    this.stepAt = route.steps.map((s) => this.cum[Math.min(s.way_points[0], c.length - 1)]);
  }

  speak(text, urgency, now, opts) {
    this.state.lastSpoke = now;
    this.say(text, urgency, opts || {});
    return text;
  }

  /** "You have reached your destination" (name added when it is a real place name). */
  arrivalText() {
    const name = this.route && this.route.to && this.route.to.name;
    const real = name && !/^the point on the map$/i.test(name);
    return "You have reached your destination" + (real ? `, ${name}` : "") + ".";
  }

  /** Call on every GPS fix. pos = {lat, lon, acc}; heading = degrees from north or null; now = seconds.
   *  course = direction you are WALKING (from GPS, only when moving) or null. */
  update(pos, heading, now, course = null) {
    const r = this.route, st = this.state;
    if (r && st.arrived && !st.arriveRepeated && now - st.arrivedAt >= this.opts.arriveRepeatS) {
      st.arriveRepeated = true;                        // said once more, in case a warning talked over it
      return this.speak(this.arrivalText(), 2, now, { important: true });
    }
    if (!r || st.arrived || !pos) return null;
    const o = this.opts, me = [pos.lat, pos.lon];

    // 1) weak GPS -> pause (never give a wrong turn)
    if (pos.acc > o.pauseAccM) {
      if (!st.paused) {
        st.paused = true;
        return this.speak("GPS signal is weak. Route paused. Obstacle guidance continues.", 1, now);
      }
      return null;
    }
    if (st.paused) {
      if (pos.acc > o.resumeAccM) return null;
      st.paused = false;
      this.speak("GPS is back. Route resumed.", 1, now);
    }

    // 2) arrived?
    const dest = [r.to.lat, r.to.lon];
    const toDest = distM(me, dest);
    if (toDest <= Math.max(o.arriveM, Math.min(pos.acc, 20))) {
      st.arrived = true;
      st.arrivedAt = now;
      return this.speak(this.arrivalText(), 2, now, { important: true });
    }

    // 3) nearby place with no mapped path: steer by compass
    if (r.direct) return this.updateDirect(me, dest, toDest, heading, now);

    // 4) where are we on the route?
    const pr = project(r.coords, this.cum, me);
    const segB = bearingDeg(r.coords[pr.seg], r.coords[pr.seg + 1]);

    if (!st.toldStartSide && heading !== null && heading !== undefined) {
      st.toldStartSide = true;
      const rel = angleDiff(heading, segB);
      if (Math.abs(rel) > 30) return this.speak(`The route starts ${sideWords(rel)}.`, 1, now);
    }

    // off route? Only after you have reached the route once - if you START away from the
    // mapped path (inside a campus / building), "The route starts to your left" guides you to it.
    if (pr.off <= o.offRouteM) st.joined = true;
    if (!st.joined && st.toldStartSide && now - st.lastSpoke > o.progressS) {
      const tgt = r.coords[Math.min(pr.seg, r.coords.length - 1)];
      const b = bearingDeg(me, tgt);
      const where = heading !== null && heading !== undefined ? sideWords(angleDiff(heading, b))
        : "towards the " + compassWord(b);
      return this.speak(`The route starts ${where}, ${sayDist(pr.off)}.`, 1, now);
    }
    if (st.joined && pr.off > Math.max(o.offRouteM, pos.acc * 1.5)) {
      st.offCount += 1;
      if (st.offCount >= o.offRouteFixes && now - st.lastReroute > o.rerouteGapS) {
        st.lastReroute = now;
        this.lastRerouteAt = now;
        st.offCount = 0;
        if (this.onReroute) this.onReroute();
        return this.speak("You are off the route. Finding a new route.", 2, now);
      }
    } else {
      st.offCount = 0;
    }

    // facing the wrong way? (only when we really know the heading)
    // Open Day fix: the WALKING direction from GPS is trusted over the compass.
    // Walking the right way while the compass is confused = no false alarm.
    const useCourse = course !== null && course !== undefined && !isNaN(course);
    const dir = useCourse ? course : heading;
    if (dir !== null && dir !== undefined && pr.off < o.offRouteM) {
      if (Math.abs(angleDiff(dir, segB)) > o.wrongWayDeg) st.wrongCount += 1;
      else st.wrongCount = 0;
      const need = useCourse ? o.wrongWayFixes : o.wrongWayCompassFixes;
      if (st.wrongCount >= need && now - st.lastWrongWay > o.wrongWayRepeatS) {
        st.lastWrongWay = now;
        st.wrongCount = 0;
        return this.speak("You are facing the wrong way. Turn around.", 2, now);
      }
    }

    // 5) next turn
    let k = -1;
    for (let i = 1; i < r.steps.length; i++) {
      if (this.stepAt[i] > pr.along - 5 && !st.done[i]) { k = i; break; }
    }
    if (k < 0) return null;
    const step = r.steps[k], toTurn = this.stepAt[k] - pr.along;
    if (step.type === 10) {                                     // the "turn" is arriving
      if (now - st.lastSpoke > o.progressS) {
        return this.speak(`Continue. ${sayDist(toDest)} to ${r.to.name}.`, 1, now);
      }
      return null;
    }
    if (toTurn <= o.nowM) {
      st.done[k] = true;
      return this.speak(nowPhrase(step) + (step.name ? ` onto ${step.name}` : "") + ".", 2, now, { important: true });
    }
    if (toTurn <= o.prepareM && !st.prep[k]) {
      st.prep[k] = true;
      return this.speak(`In ${sayDist(toTurn)}, ${turnPhrase(step)}.`, 1, now);
    }
    if (now - st.lastSpoke > o.progressS && toTurn > o.prepareM + 15) {   // (the turn itself is announced soon anyway)
      return this.speak(`Continue ${compassWord(segB)}. ${sayDist(toTurn)} to the next turn.`, 1, now);
    }
    return null;
  }

  updateDirect(me, dest, toDest, heading, now) {
    const st = this.state, o = this.opts;
    const b = bearingDeg(me, dest);
    if (heading === null || heading === undefined) {
      if (now - st.lastSpoke > o.directEveryS * 1.5) {
        return this.speak(`${this.route.to.name}: ${sayDist(toDest)}, towards the ${compassWord(b)}.`, 1, now);
      }
      return null;
    }
    const side = sideWords(angleDiff(heading, b));
    // speak when the direction changes (seen twice, so a wobbly compass doesn't chatter) or now and then
    if (side !== st.directSide) {
      st.directSideCount = (st.pendingSide === side) ? st.directSideCount + 1 : 1;
      st.pendingSide = side;
      if (st.directSideCount >= 2 || st.directSide === null) {
        st.directSide = side;
        return this.speak(`${this.route.to.name}, ${sayDist(toDest)}, ${side}.`, 1, now);
      }
    } else if (now - st.lastSpoke > o.directEveryS) {
      return this.speak(`${sayDist(toDest)}, ${side}.`, 1, now);
    }
    return null;
  }
}

// ---------------------------------------------------------------------------
// Compass (browser): which way the BACK of the phone points (= where the camera looks)
// ---------------------------------------------------------------------------
/** W3C formula: compass heading of the phone's back from alpha/beta/gamma (absolute). */
function headingFromEuler(alpha, beta, gamma) {
  const x = rad(beta || 0), y = rad(gamma || 0), z = rad(alpha || 0);
  const cX = Math.cos(x), cY = Math.cos(y), cZ = Math.cos(z);
  const sX = Math.sin(x), sY = Math.sin(y), sZ = Math.sin(z);
  const Vx = -cZ * sY - sZ * sX * cY;
  const Vy = -sZ * sY + cZ * sX * cY;
  let h = Math.atan(Vx / Vy);
  if (Vy < 0) h += Math.PI;
  else if (Vx < 0) h += 2 * Math.PI;
  return deg(h);
}

class Compass {
  constructor() {
    this.heading = null;    // smoothed, degrees from north
    this.t = 0;
    this.started = false;
  }

  /** Must be called from a tap (iPhone asks permission). */
  async start() {
    if (this.started) return;
    try {
      if (typeof DeviceOrientationEvent !== "undefined" && DeviceOrientationEvent.requestPermission) {
        const r = await DeviceOrientationEvent.requestPermission();
        if (r !== "granted") return;
      }
    } catch (e) { return; }
    this.started = true;
    const onAbs = (e) => {                       // Android: absolute orientation
      if (e.alpha === null) return;
      this.push(headingFromEuler(e.alpha, e.beta, e.gamma));
    };
    const onRel = (e) => {                       // iPhone gives a ready-made compass heading
      if (typeof e.webkitCompassHeading === "number") this.push(e.webkitCompassHeading);
      else if (e.absolute && e.alpha !== null) this.push(headingFromEuler(e.alpha, e.beta, e.gamma));
    };
    window.addEventListener("deviceorientationabsolute", onAbs);
    window.addEventListener("deviceorientation", onRel);
  }

  push(h) {
    if (!isFinite(h)) return;
    if (this.heading === null || Date.now() - this.t > 3000) this.heading = h;
    else this.heading = (this.heading + 0.25 * angleDiff(this.heading, h) + 360) % 360;   // smooth
    this.t = Date.now();
  }

  /** current heading, or null if the compass has gone quiet */
  get() {
    return this.heading !== null && Date.now() - this.t < 3000 ? this.heading : null;
  }
}

const api = { Navigator, Compass, NAV_DEFAULTS, distM, bearingDeg, angleDiff, project, sideWords,
              headingFromEuler, sayDist, nowPhrase, turnPhrase };
if (typeof module !== "undefined" && module.exports) module.exports = api;
else { root.Navigator = Navigator; root.Compass = Compass; root.distM = distM; }   // only what the page needs
})(this);
