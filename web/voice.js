/*
 * SmartNav voice guidance (Part 5).
 *
 * Analogy: a good guide walking beside you does NOT read out every thought.
 *   - Danger ("Stop") is shouted at once, cutting off anything else, and
 *     repeated while it lasts.
 *   - A change of plan ("Move to your left") is said once, then repeated now and then
 *     while it still applies, or sooner if the obstacle gets clearly closer.
 *   - When the way is clear again they say "Keep going" once, then stay quiet
 *     (a short reassurance every so often, so you know they are still there).
 *
 * Two pieces:
 *   Speaker   - talks through the phone's built-in voice; knows priorities
 *               (a more urgent message cuts off a less urgent one; otherwise
 *               only the NEWEST waiting message is kept - old ones are useless).
 *   Announcer - looks at each guidance result and decides IF and WHAT to say.
 *
 * Announcer has no browser code in it, so tests/test_voice.js can check its
 * rules on a laptop with Node.
 */

// urgency levels from server/planner.py
const CLEAR = 0, INFO = 1, CAUTION = 2, DANGER = 3;

const VOICE_DEFAULTS = {
  enabled: true,
  rate: 1.15,              // Open Day final: a bit faster (was 1.05). 0.9 slow, 1.3 fast
  detail: "full",          // "full" = "Chair ahead. Move to your left"   "short" = "Move to your left"
  reassureS: 15,           // say "Keep going" every N s while clear (0 = never)
  beeps: true,             // beep before danger messages
  repeatS: { 3: 4, 2: 6, 1: 8 },     // silence (after speech ENDS) before repeating, per urgency
  longStopS: 15,           // a Stop that lasts longer than this ...
  longStopRepeatS: 8,      // ... is repeated only every 8 s (the user has already stopped)
  longCautionS: 12,        // Open Day fix: a warning that stays the same longer than this ...
  longCautionRepeatS: 12,  // ... is repeated only every 12 s (was every ~7 s: "Slow down ... Slow down ...")
  closerByM: 0.6,          // obstacle this much closer than last said -> say again sooner
  minGapS: 1.8,            // never repeat the same command faster than this
};

// ---------------------------------------------------------------------------
class Announcer {
  constructor(speak, opts = {}) {
    this.speak = speak;                     // speak(text, urgency)
    this.opts = Object.assign({}, VOICE_DEFAULTS, opts);
    this.reset();
  }

  reset() {
    this.lastCmd = null;      // command currently in force
    this.lastUrg = null;
    this.spokenCmd = null;    // command we last SAID
    this.spokenAt = -1e9;     // when (seconds)
    this.spokenAhead = null;  // ahead distance when we last said it
    this.lastText = "";       // last sentence said (for the Repeat button)
    this.endedAt = -1e9;      // when the voice last FINISHED speaking
    this.cmdSince = 0;        // when the current command started
  }

  /** The Speaker tells us when it has finished talking (repeats wait from here). */
  speechEnded(now) { this.endedAt = now; }

  setOptions(opts) { Object.assign(this.opts, opts); }

  /** Called for every new guidance result. now = seconds. Returns text spoken or null. */
  onGuidance(g, now) {
    if (!g || !this.opts.enabled) return null;
    if (g.quiet) {                          // shown on screen only (e.g. the same door again a few seconds later)
      this.lastCmd = g.command;
      this.lastUrg = g.urgency;
      return null;
    }
    const changed = g.command !== this.lastCmd;
    const prevUrg = this.lastUrg;
    if (changed) this.cmdSince = now;
    this.lastCmd = g.command;
    this.lastUrg = g.urgency;

    let say = false;
    if (changed) {
      if (g.urgency === CLEAR) {
        // only announce "clear" if we had said something else before (or at the very start)
        say = prevUrg === null || prevUrg >= INFO || this.spokenCmd === null;
      } else {
        say = true;
      }
    } else {
      const since = now - this.spokenAt;
      const quiet = now - Math.max(this.endedAt, this.spokenAt);   // silence so far
      let gap = this.opts.repeatS[g.urgency] || 6;
      if (g.urgency === DANGER && now - this.cmdSince > this.opts.longStopS) gap = this.opts.longStopRepeatS;
      if (g.urgency === CAUTION && now - this.cmdSince > this.opts.longCautionS) gap = this.opts.longCautionRepeatS;
      if (g.no_repeat) {
        say = false;                        // e.g. "Door ahead. Open the door" - said once only
      } else if (g.urgency === CLEAR) {
        say = this.opts.reassureS > 0 && since >= this.opts.reassureS;
      } else if (this.endedAt < this.spokenAt && since < 8) {
        say = false;                        // still saying the last one - never pile up repeats
      } else if (quiet >= gap) {
        say = true;
      } else if (g.urgency >= CAUTION && since >= this.opts.minGapS &&
                 this.spokenAhead !== null && g.ahead_m !== undefined &&
                 this.spokenAhead - g.ahead_m >= this.opts.closerByM) {
        say = true;                         // the obstacle is clearly closer now
      }
    }
    if (!say) return null;

    const repeat = !changed && g.command === this.spokenCmd;
    const text = repeat ? this.shortWording(g) : this.wording(g);
    this.spokenCmd = g.command;
    this.spokenAt = now;
    this.spokenAhead = g.ahead_m === undefined ? null : g.ahead_m;
    this.lastText = text;
    this.speak(text, g.urgency);
    return text;
  }

  /** Repeats drop the "<thing> ahead" part: "Stop. Chair ahead. Move to your left" -> "Stop. Move to your left". */
  shortWording(g) {
    return g.say.split(". ")
      .filter((p, i, all) => !(all.length > 1 && /\bahead\b/i.test(p) && !/^(narrow|steps|stop)/i.test(p)))
      .join(". ");
  }

  /** Text to say for a guidance result, depending on the detail setting. */
  wording(g) {
    let text = g.say;
    if (this.opts.detail === "short" && g.urgency < DANGER) {
      // "Chair ahead. Move to your left" -> "Move to your left";  "Obstacle ahead, 1.5 metres. Slow down" -> "Slow down"
      const parts = text.split(". ");
      if (parts.length > 1 && /\bahead\b/i.test(parts[0]) && !/^(narrow|steps)/i.test(parts[0])) {
        text = parts.slice(1).join(". ");
      }
    }
    return text;
  }
}

// ---------------------------------------------------------------------------
// "What's around me?" - one sentence describing what YOLO currently sees.
// ---------------------------------------------------------------------------
function describeScene(result) {
  if (!result) return "No picture yet.";
  const objs = (result.objects || []).filter((o) => o.visible !== false).slice(0, 4);
  const parts = objs.map((o) => {
    const dist = o.distance_m !== null && o.distance_m !== undefined
      ? `, ${formatMetres(o.distance_m)}` : "";
    return `${capitalise(o.label)}${dist}, ${whereWords(o.direction)}`;
  });
  let text = parts.length ? parts.join(". ") + "." : "I don't recognise any objects right now.";
  const p = result.path;
  if (p) {
    text += p.nearest_m ? ` Something in your path at ${formatMetres(p.nearest_m)}.` : " Your path ahead is clear.";
  }
  return text;
}

function formatMetres(m) {
  const v = Math.round(m * 10) / 10;
  return (Number.isInteger(v) ? v.toFixed(0) : v.toFixed(1)) + (v === 1 ? " metre" : " metres");
}

function whereWords(direction) {
  if (direction === "ahead") return "ahead";
  if (direction === "left" || direction === "right") return "on your " + direction;
  return direction || "ahead";              // "slightly left" / "slightly right"
}

const capitalise = (s) => s.charAt(0).toUpperCase() + s.slice(1);

// ---------------------------------------------------------------------------
// Speaker - the browser part (phone voice + beeps)
// ---------------------------------------------------------------------------
class Speaker {
  constructor() {
    this.rate = VOICE_DEFAULTS.rate;
    this.beeps = true;
    this.onIdle = null;       // called when the voice finishes and nothing is waiting
    this.current = null;      // {text, urgency, started}
    this.queued = null;       // newest waiting message
    this.idleSince = 0;       // when the voice last went quiet (ms) - route messages wait for this
    this.voice = null;
    this.audio = null;
    this.ok = typeof window !== "undefined" && "speechSynthesis" in window;
    if (this.ok) {
      const pick = () => { this.voice = Speaker.pickVoice(window.speechSynthesis.getVoices()); };
      pick();
      window.speechSynthesis.addEventListener?.("voiceschanged", pick);
      // iPhone/Chrome sometimes get stuck "speaking" forever - unstick them
      setInterval(() => this.watchdog(), 1000);
    }
  }

  static pickVoice(voices) {
    const en = voices.filter((v) => /^en[-_]/i.test(v.lang));
    return en.find((v) => /en[-_]IN/i.test(v.lang))
        || en.find((v) => /en[-_]GB/i.test(v.lang) && v.localService)
        || en.find((v) => /en[-_]US/i.test(v.lang) && v.localService)
        || en[0] || null;
  }

  /** Must be called from a tap (iPhone only allows sound after a tap). */
  unlock() {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC && !this.audio) this.audio = new AC();
      if (this.audio && this.audio.state === "suspended") this.audio.resume();
    } catch (e) { /* beeps are optional */ }
  }

  /** After the microphone was used, iPhone Safari keeps the audio in "recording"
   *  mode and speech becomes very quiet. Playing a short silent sound and
   *  restarting the speech engine switches it back to normal playback. */
  resetAudio() {
    try {
      if (this.audio) { this.audio.close(); this.audio = null; }
      this.unlock();
      const a = new Audio("data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=");
      a.play().catch(() => {});
      if (this.ok) window.speechSynthesis.cancel();
      this.current = null;
    } catch (e) { /* best effort */ }
  }

  say(text, urgency = INFO) {
    if (!this.ok) return;
    const busy = this.current !== null;
    if (busy && urgency > this.current.urgency) {
      this.queued = null;
      this.cancel();                         // more urgent: cut in now
      this._start(text, urgency);
    } else if (busy) {
      this.queued = { text, urgency, at: Date.now() };   // keep only the newest
    } else {
      this._start(text, urgency);
    }
  }

  cancel() {
    if (!this.ok) return;
    this.current = null;
    this.idleSince = Date.now();
    window.speechSynthesis.cancel();
  }

  stopAll() { this.queued = null; this.cancel(); }

  _start(text, urgency) {
    if (urgency >= DANGER && this.beeps) this.beep();
    const u = new SpeechSynthesisUtterance(text);
    u.rate = this.rate;
    u.lang = this.voice ? this.voice.lang : "en-IN";
    try { if (this.voice) u.voice = this.voice; } catch (e) { /* use the default voice */ }
    const me = { text, urgency, started: Date.now() };
    this.current = me;
    this.idleSince = null;
    const done = () => {
      if (this.current !== me) return;
      this.current = null;
      const q = this.queued;
      this.queued = null;
      if (q && Date.now() - q.at < 3000) this._start(q.text, q.urgency);   // stale = skip
      else {
        this.idleSince = Date.now();
        if (this.onIdle) this.onIdle();
      }
    };
    u.onend = done;
    u.onerror = done;
    try { window.speechSynthesis.speak(u); } catch (e) { this.current = null; }   // never break the app
  }

  /** quiet (nothing speaking or waiting) for at least `ms` milliseconds? */
  quietFor(ms) {
    return !this.current && !this.queued && this.idleSince !== null && Date.now() - this.idleSince >= ms;
  }

  watchdog() {
    if (this.current && Date.now() - this.current.started > 8000) {
      const q = this.queued;
      this.cancel();
      this.queued = null;
      if (q) this._start(q.text, q.urgency);
    }
  }

  beep() {
    const ac = this.audio;
    if (!ac) return;
    try {
      [0, 0.18].forEach((t) => {
        const o = ac.createOscillator(), gain = ac.createGain();
        o.frequency.value = 1000;
        gain.gain.setValueAtTime(0.0001, ac.currentTime + t);
        gain.gain.exponentialRampToValueAtTime(0.35, ac.currentTime + t + 0.01);
        gain.gain.exponentialRampToValueAtTime(0.0001, ac.currentTime + t + 0.12);
        o.connect(gain).connect(ac.destination);
        o.start(ac.currentTime + t);
        o.stop(ac.currentTime + t + 0.13);
      });
    } catch (e) { /* ignore */ }
  }
}

if (typeof module !== "undefined") {
  module.exports = { Announcer, describeScene, formatMetres, VOICE_DEFAULTS, CLEAR, INFO, CAUTION, DANGER };
}
