/*
 * Checks the voice rules in web/voice.js without a phone.
 *   node tests\test_voice.js
 * Simulates a walk: clear -> chair ahead (move left) -> getting closer -> STOP -> clear.
 * Updates arrive ~1.5 times per second, like on the real phone.
 */
const { Announcer, describeScene } = require("../web/voice.js");

const said = [];
let now = 0, speechEnd = null;     // the phone reports when speaking finishes; model ~0.075 s/char
const a = new Announcer((text, urg) => { said.push({ t: now, text, urg }); speechEnd = now + 0.4 + text.length * 0.075; });
const G = (command, say, urgency, ahead_m) => ({ command, say, urgency, ahead_m });

const walk = [];
for (let i = 0; i < 20; i++) walk.push(G("keep_going", "Keep going", 0, 4));            // 13 s clear
for (let i = 0; i < 6; i++) walk.push(G("turn_left", "Chair ahead. Move to your left", 2, 2.2 - i * 0.1)); // 4 s
for (let i = 0; i < 4; i++) walk.push(G("turn_left", "Chair ahead. Move to your left", 2, 1.5 - i * 0.12));
for (let i = 0; i < 12; i++) walk.push(G("stop_turn_left", "Stop. Chair ahead. Move to your left", 3, 0.8));
for (let i = 0; i < 30; i++) walk.push(G("keep_going", "Keep going", 0, 4));

for (const g of walk) {
  if (speechEnd !== null && now >= speechEnd) { a.speechEnded(speechEnd); speechEnd = null; }
  a.onGuidance(g, now); now += 0.66;
}
for (const s of said) console.log(`${s.t.toFixed(1).padStart(5)} s  [${s.urg}]  ${s.text}`);

let fails = 0;
const check = (ok, msg) => { console.log((ok ? "PASS " : "FAIL ") + msg); if (!ok) fails++; };
const texts = said.map((s) => s.text);
check(texts[0] === "Keep going", "says Keep going at the start");
check(texts.filter((t) => t === "Keep going").length <= 5, "clear path is not repeated too often");
check(texts.includes("Chair ahead. Move to your left"), "announces the turn");
check(texts.filter((t) => /Move to your left$/.test(t) && !t.startsWith("Stop")).length >= 2, "repeats the turn as the chair gets closer");
check(texts.filter((t) => t.startsWith("Stop")).length >= 2, "repeats STOP while it lasts");
check(texts.includes("Stop. Move to your left"), "the repeat is short: 'Stop. Move to your left'");
const stopIdx = texts.findIndex((t) => t.startsWith("Stop"));
check(texts[stopIdx + 1] === "Keep going" || texts.slice(stopIdx).includes("Keep going"), "says Keep going after the danger is over");
check(said.length < walk.length / 3, `speaks far less than once per update (${said.length} of ${walk.length})`);

// Open Day fix: a long, unchanging "Slow down" (rough road) is repeated only every ~12 s
{
  const out = []; let t = 0, end = null;
  const c = new Announcer((text) => { out.push(t); end = t + 0.4 + text.length * 0.075; });
  for (let i = 0; i < 90; i++) {                     // 60 s of the same warning, obstacle not getting closer
    if (end !== null && t >= end) { c.speechEnded(end); end = null; }
    c.onGuidance(G("slow", "Obstacle ahead, 1.8 metres. Slow down", 2, 1.8), t); t += 0.66;
  }
  const late = out.filter((x) => x > 15);
  const gaps = late.slice(1).map((x, i) => x - late[i]);
  check(out.length <= 8 && gaps.every((g) => g >= 11), `long 'Slow down' repeats calmly (${out.length} times in 60 s)`);
}

// short wording
const b = new Announcer(() => {}, { detail: "short" });
check(b.wording(G("turn_left", "Chair ahead. Move to your left", 2, 2)) === "Move to your left", "short: 'Move to your left'");
check(b.wording(G("stop", "Stop. Chair ahead. Path blocked", 3, 0.8)) === "Stop. Chair ahead. Path blocked", "short keeps full danger text");
check(b.wording(G("narrow_straight", "Narrow gap. Go straight slowly", 2, 1)) === "Narrow gap. Go straight slowly", "short keeps narrow gap text");

// scene description
const scene = describeScene({ objects: [{ label: "chair", distance_m: 1.5, direction: "slightly left", visible: true },
                                        { label: "person", distance_m: 3, direction: "right", visible: true }],
                              path: { nearest_m: 1.4 } });
console.log("Scene:", scene);
check(scene.startsWith("Chair, 1.5 metres, slightly left. Person, 3 metres, on your right."), "describes the scene");

console.log(fails ? `\n${fails} FAILED` : "\nALL PASSED");
process.exit(fails ? 1 : 0);
