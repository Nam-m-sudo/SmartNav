"""
How much of the time would the phone be TALKING on a video?
Runs the real pipeline on frames sampled at the live rate (~1.7/s), feeds the
guidance to the real voice rules (web/voice.js via Node), and models speech
time (~0.075 s per character at Normal speed).

    python tests\\talk_time.py C:\\path\\to\\video.mp4 [--rate 1.7]
"""
import json, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import cv2
import pipeline, planner

args = [a for a in sys.argv[1:] if not a.startswith("--")]
rate = float(sys.argv[sys.argv.index("--rate") + 1]) if "--rate" in sys.argv else 1.7
for video in args:
    if video.replace(".", "").isdigit():
        continue
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    step, i, t, seq = fps / rate, 0, 0.0, []
    nxt = 0.0
    fake_now = [1000.0]
    planner.time.time = lambda: fake_now[0]          # video time, not wall time
    pipeline.time.time = lambda: fake_now[0]
    while True:
        ok, f = cap.read()
        if not ok:
            break
        if i >= nxt:
            nxt += step
            h, w = f.shape[:2]; s = 640 / max(h, w)
            f = cv2.resize(f, (round(w * s), round(h * s)))
            fake_now[0] = 1000.0 + i / fps
            r, _ = pipeline.process(f, want_display=False)
            if r["guidance"]:
                seq.append({"t": i / fps, "g": r["guidance"]})
        i += 1
    js = r"""
const { Announcer } = require(process.argv[1]);
const seq = JSON.parse(require('fs').readFileSync(0, 'utf8'));
let cur = null, queued = null, talk = 0, said = [], reported = true, now = 0;
const dur = (t) => 0.4 + t.length * 0.075;            // ~Normal speed
const start = (m) => { cur = { ...m, end: now + dur(m.text) }; said.push({ t: now, ...m }); talk += dur(m.text); reported = false; };
const a = new Announcer((text, urg) => {
  const m = { text, urg };
  if (cur && urg > cur.urg) { talk -= cur.end - now; start(m); }   // cut in
  else if (cur) queued = m;                                          // wait (newest only)
  else start(m);
});
const advance = (t) => {
  while (cur && cur.end <= t) {
    now = cur.end; cur = null;
    if (queued) { const q = queued; queued = null; start(q); }
    else { a.speechEnded(now); reported = true; }
  }
  now = t;
};
for (const s of seq) { advance(s.t); a.onGuidance(s.g, s.t); }
advance(1e9);
const total = seq.length ? seq[seq.length-1].t - seq[0].t + 1 : 1;
for (const s of said) console.log(`${s.t.toFixed(1).padStart(6)}s [${s.urg}] ${s.text}`);
console.log(`TALKING ${Math.min(100, 100*talk/total).toFixed(0)}% of ${total.toFixed(0)} s, ${said.length} messages`);
"""
    out = subprocess.run(["node", "-e", js, str(Path(__file__).resolve().parent.parent / "web" / "voice.js")],
                         input=json.dumps(seq), capture_output=True, text=True)
    print(f"=== {Path(video).name}")
    print(out.stdout + out.stderr)
