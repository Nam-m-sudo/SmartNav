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
check(texts[texts.length - 1] === "You have reached your destination, Metro station.", "announces arrival");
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
check(tx.some((x) => /Turn right now/.test(x)) && /reached your destination/.test(tx[tx.length - 1]), "still turns and arrives after the pause");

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
check(/reached your destination, Tower four entrance/.test(said[said.length - 1].text), "arrives");

// 5b) Open Day fixes
// compass confused (says backwards) but the GPS shows you WALKING the right way -> no "wrong way"
{
  const n2 = new Navigator(() => {}); n2.setRoute(route, 0);
  const out = []; n2.say = (t) => out.push(t);
  for (let i = 1; i <= 60; i++) n2.update({ lat: off(A, i * 1.3, 0)[0], lon: off(A, i * 1.3, 0)[1], acc: 8 }, 180, i, 0);
  check(!out.some((x) => /wrong way/.test(x)), "compass says backwards, GPS walking direction is right -> no false 'wrong way'");
}
// arrival: said with priority, and once more a few seconds later
{
  const n3 = new Navigator(() => {}); n3.setRoute(route, 0);
  const out = []; n3.say = (t, u, o) => out.push({ t, o });
  const C = route.coords[route.coords.length - 1];
  for (let i = 0; i < 10; i++) n3.update({ lat: C[0], lon: C[1], acc: 8 }, 90, 100 + i);
  const arr = out.filter((x) => /reached your destination/.test(x.t));
  check(arr.length === 2 && arr.every((x) => x.o && x.o.important), "arrival is said twice, as an important message");
}

// 5c) Open Day fix: starting 40 m away from the mapped route -> no "off the route" loop
{
  const n4 = new Navigator(() => {}); n4.setRoute(route, 0);
  let rer = 0; n4.onReroute = () => { rer++; n4.setRoute(route, 0); };
  const out = []; n4.say = (t) => out.push(t);
  const S = off(A, 0, -40);                                         // 40 m west of the route start
  for (let i = 0; i < 40; i++) n4.update({ lat: off(S, 0, i * 0.5)[0], lon: off(S, 0, i * 0.5)[1], acc: 8 }, 90, i);
  check(rer === 0 && !out.some((x) => /off the route/.test(x)), "start 40 m from the route -> no re-route loop");
  // really off the route twice in a row: the second new route waits 45 s
  const n5 = new Navigator(() => {}); n5.setRoute(route, 0); let rr = 0;
  n5.onReroute = () => { rr++; n5.setRoute(route, 0); };
  for (let i = 0; i < 20; i++) n5.update({ lat: off(A, i * 1.3, 0)[0], lon: off(A, i * 1.3, 0)[1], acc: 8 }, 0, i);
  for (let i = 0; i < 30; i++) n5.update({ lat: off(A, 26, -60)[0], lon: off(A, 26, -60)[1], acc: 8 }, 0, 20 + i);
  check(rr === 1, `wandering off -> only ONE new route within 45 s (got ${rr})`);
}

// 6) compass formula
check(Math.round(headingFromEuler(0, 90, 0)) === 0, "phone upright, back facing north -> 0 deg");
check(Math.round(headingFromEuler(90, 90, 0)) === 270, "turned 90 deg (alpha 90) -> 270 deg (west)");

console.log(fails ? `\n${fails} FAILED` : "\nALL PASSED");
process.exit(fails ? 1 : 0);
