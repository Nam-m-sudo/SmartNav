/*
 * SmartNav - Part 8 step 5 (Open Day): one-off notices + the stairs question.
 *
 *   "Busy road. Many vehicles around. Stay on the footpath and walk carefully."
 *      -> said once (the server repeats it at most once a minute)
 *   "Stairs on your left. Do you want to go up or down? Say up, down, or no."
 *      -> said, then the phone LISTENS for "up" / "down" / "no".
 *         The big Up / Down / No buttons work too (iPhone only allows the
 *         microphone after a tap, and a helper can tap for the user).
 *      -> the answer goes to the laptop (/api/stairs), which then guides:
 *         "Stairs on your left. Move to your left" ... "Stop. Stairs going down
 *         start here. Hold the railing ..." ... "On the stairs ... go down slowly"
 *
 * Uses speaker (app.js) and listenOnce (outdoor.js).
 */
(function () {
  "use strict";
  let lastNoticeId = null;
  let askingEpisode = null;
  let hideTimer = null;
  const panel = () => document.getElementById("stairsAsk");

  function parseChoice(text) {
    const t = (text || "").toLowerCase();
    if (/\b(down|downstairs|go down|below|neeche|kelage)\b/.test(t)) return "down";
    if (/\b(up|upstairs|go up|above|upar|mele)\b/.test(t)) return "up";
    if (/\b(no|not|nope|cancel|stop|don't|dont|skip)\b/.test(t)) return "no";
    return null;
  }

  async function sendChoice(choice) {
    hidePanel();
    askingEpisode = null;
    const words = { up: "Okay. Going up.", down: "Okay. Going down.", no: "Okay. Not taking the stairs." };
    speaker.say(words[choice], 2);
    try {
      await fetch("/api/stairs", { method: "POST", headers: { "Content-Type": "application/json" },
                                   body: JSON.stringify({ choice }) });
    } catch (e) { /* laptop busy: the user can tap again */ }
  }

  function showPanel() {
    const p = panel();
    if (!p) return;
    p.hidden = false;
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hidePanel, 25000);       // no answer: normal guidance continues
  }
  function hidePanel() { const p = panel(); if (p) p.hidden = true; }

  /** wait until the question has been SPOKEN and finished (it may wait in the quiet queue first) */
  function whenAsked(text, ms) {
    return new Promise((resolve) => {
      const t0 = Date.now();
      let started = false;
      const tick = () => {
        const cur = speaker.current;
        if (cur && cur.text === text) started = true;
        if ((started && (!cur || cur.text !== text)) || Date.now() - t0 > ms) resolve();
        else setTimeout(tick, 150);
      };
      tick();
    });
  }

  async function listenForChoice(episode, question) {
    if (typeof listenOnce !== "function") return;
    await whenAsked(question, 16000);
    if (askingEpisode !== episode) return;          // already answered by a tap
    let text = null;
    try { text = await listenOnce(); } catch (e) { return; }   // no microphone here: buttons only
    try { speaker.resetAudio(); } catch (e) { /* */ }
    if (askingEpisode !== episode) return;
    const c = parseChoice(text);
    if (c) sendChoice(c);
    else speaker.say("Sorry, I did not hear. Tap up, down or no.", 2);
  }

  window.handleAwareness = function (result) {
    const n = result.notice;
    if (n && n.id !== lastNoticeId) {
      lastNoticeId = n.id;
      // the stairs question is wanted soon (max 6 s wait); "Busy road" can wait for a gap
      sayWhenQuiet(n.say, n.urgency || 2, n.ask ? { important: true, maxWaitS: 6 } : { maxWaitS: 20, key: "notice" });
      if (n.ask === "stairs") {
        askingEpisode = result.stairs ? result.stairs.episode : n.id;
        showPanel();
        listenForChoice(askingEpisode, n.say);
      }
    }
    const st = result.stairs;
    if (st && st.choice && !panel().hidden) hidePanel();   // answered (maybe from another device)
  };

  document.querySelectorAll("#stairsAsk button").forEach((b) =>
    b.addEventListener("click", () => { speaker.unlock(); sendChoice(b.dataset.choice); }));

  if (typeof module !== "undefined") module.exports = { parseChoice };
})();
