/*
 * Walks simulated routes through the real navigator (web/navigate.js).
 *   node tests\test_navigate.js
 */
const { Navigator, headingFromEuler, distM } = require("../web/navigate.js");
let fails = 0;
const check = (ok, msg) => { console.log((ok ? "PASS " : "FAIL ") + msg); if (!ok) fails++; };
const off = (p, dn, de) => [p[0] + dn / 111320, p[1] + de / (111320 * Math.cos(p[0] * Math.PI / 180))];
let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) - 0.5;   // repeatable noise

const A = [12.9400, 77.5200], B = off(A, 200, 0), C = off(B, 0, 150);
const route = {
  to: { name: "Metro station", lat: C[0], lon: C[1] },
  coords: [A, off(A, 100, 0), B, off(B, 0, 75), C],
  steps: [
    { instruction: "Head north on Sattva Road", type: 11, turn: "depart", name: "Sattva Road", way_points: [0, 2] },
    { instruction: "Turn right onto Mysore Road", type: 1, turn: "right", name: "Mysore Road", way_points: [2, 4] },
    { instruction: "Arrive at Metro station", type: 10, turn: "arrive", name: "", way_points: [4, 4] },
  ],
};

function walk(nav, path, opts = {}) {
  const said = [];
  nav.say = (t, u) => said.push({ t: opts.t, text: t, u });
  let t = 0;
  for (const leg of path) {
    const n = Math.round(leg.metres / 1.3);
    for (let i = 1; i <= n; i++) {
      leg.pos = off(leg.from, leg.dn * i / n + rnd() * 6, leg.de * i / n + rnd() * 6);
      opts.t = t;
      const acc = leg.acc || 8;
      const heading = leg.heading === null ? null : ((leg.heading + rnd() * 20) + 360) % 360;
      nav.update({ lat: leg.pos[0], lon: leg.pos[1], acc }, heading, t);
      t += 1;
    }
  }
  return said;
}

// 1) normal walk with GPS noise +-3 m
let nav = new Navigator(() => {}); nav.setRoute(route, 0);
let said = walk(nav, [{ from: A, dn: 200, de: 0, metres: 200, heading: 0 }, { from: B, dn: 0, de: 150, metres: 150, heading: 90 }]);
said.forEach((s) => console.log(`  ${String(s.t).padStart(4)} s  [${s.u}] ${s.text}`));
const texts = said.map((s) => s.text);
check(texts.some((x) => /^In 30 metres, turn right onto Mysore Road/.test(x)), "prepares: 'In 30 metres, turn right onto Mysore Road'");
check(texts.some((x) => /^Turn right now onto Mysore Road/.test(x)), "'Turn right now onto Mysore Road'");
const iNow = texts.findIndex((x) => /Turn right now/.test(x)), tNow = said[iNow].t;
check(Math.abs(tNow * 1.3 - 200) < 25, `'now' said about at the corner (${Math.round(tNow * 1.3)} m walked, corner at 200 m)`);
check(texts[texts.length - 1] === "You have arrived at Metro station.", "announces arrival");
check(!texts.some((x) => /off the route|wrong way/.test(x)), "no false off-route / wrong-way alarms with GPS noise");
check(texts.filter((x) => /^Continue/.test(x)).length >= 2, "progress updates on long straight parts");

// 2) wander off the route -> reroute
nav = new Navigator(() => {}); nav.setRoute(route, 0); let rerouted = 0; nav.onReroute = () => rerouted++;
said = walk(nav, [{ from: A, dn: 60, de: 0, metres: 60, heading: 0 }, { from: off(A, 60, 0), dn: 0, de: -60, metres: 60, heading: 270 }]);
check(rerouted === 1 && said.some((s) => /off the route/.test(s.text)), "walking 60 m sideways -> 'off the route', one new route requested");

// 3) GPS becomes weak in the middle -> pause, then resume
nav = new Navigator(() => {}); nav.setRoute(route, 0);
said = walk(nav, [{ from: A, dn: 80, de: 0, metres: 80, heading: 0 }, { from: off(A, 80, 0), dn: 30, de: 0, metres: 30, heading: 0, acc: 60 },
                  { from: off(A, 110, 0), dn: 90, de: 0, metres: 90, heading: 0 }, { from: B, dn: 0, de: 150, metres: 150, heading: 90 }]);
const tx = said.map((s) => s.text);
check(tx.filter((x) => /GPS signal is weak/.test(x)).length === 1 && tx.some((x) => /GPS is back/.test(x)), "weak GPS: paused once, then resumed");
check(tx.some((x) => /Turn right now/.test(x)) && /arrived/.test(tx[tx.length - 1]), "still turns and arrives after the pause");

// 4) facing the wrong way
nav = new Navigator(() => {}); nav.setRoute(route, 0);
said = walk(nav, [{ from: A, dn: 20, de: 0, metres: 20, heading: 0 }, { from: off(A, 20, 0), dn: 1, de: 0, metres: 10, heading: 180 }]);
check(said.some((s) => /wrong way/.test(s.text)), "standing on the route facing backwards -> 'facing the wrong way'");

// 5) direct guidance (no mapped path), compass
const D = off(A, 35, 35);   // ~50 m north-east
nav = new Navigator(() => {}); nav.setRoute({ direct: true, to: { name: "Tower four entrance", lat: D[0], lon: D[1] },
  coords: [A, D], steps: [{ instruction: "Walk towards", type: 11, way_points: [0, 1] }, { instruction: "Arrive", type: 10, way_points: [1, 1] }] }, 0);
said = walk(nav, [{ from: A, dn: 0, de: 0.1, metres: 4, heading: 0 }, { from: A, dn: 35, de: 35, metres: 50, heading: 45 }]);
said.forEach((s) => console.log(`  ${String(s.t).padStart(4)} s  [${s.u}] ${s.text}`));
check(/slightly right|to your right/.test(said[0].text), "facing north, target north-east -> 'slightly right'");
check(said.some((s) => /straight ahead/.test(s.text)), "after turning towards it -> 'straight ahead'");
check(/arrived at Tower four entrance/.test(said[said.length - 1].text), "arrives");

// 6) compass formula
check(Math.round(headingFromEuler(0, 90, 0)) === 0, "phone upright, back facing north -> 0 deg");
check(Math.round(headingFromEuler(90, 90, 0)) === 270, "turned 90 deg (alpha 90) -> 270 deg (west)");

console.log(fails ? `\n${fails} FAILED` : "\nALL PASSED");
process.exit(fails ? 1 : 0);
