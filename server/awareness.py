"""
Awareness (Open Day, Part 8 step 5): things the free-space planner cannot see
by itself, because it only looks at the straight walking line in front of you.

Analogy: the planner is a friend watching your next few steps. Awareness is the
same friend also glancing around:
  - "Stop. Vehicle crossing in front"        a car / bike / bus moving across your way
  - "Vehicle coming towards you. Move to your left"
  - "Stop. Vehicle in front of you"          a vehicle close ahead, moving or not
  - "Person nearby. Walk slowly"             someone very close, even to the side
  - "Busy road. Many vehicles around ..."    many vehicles seen = you are near a main road
  - stairs: where they are, ask "up or down?", guide you to them, calm guidance ON the stairs

It looks at the objects YOLO already found (with their track IDs), remembers
where each one was over the last ~1.5 s, and works out if it is MOVING.
The phone itself moves, so a parked car also seems to slide sideways when you
turn: the movement of the other (still) objects is subtracted first.

update() returns (guidance, notice):
  guidance - the planner's instruction, or a more important awareness one
  notice   - a one-off sentence for the phone to say once ("Busy road..."), or None
"""

import math
import time
from collections import deque

import config

CLEAR, INFO, CAUTION, DANGER = 0, 1, 2, 3
VEHICLES = {"car", "motorcycle", "bus", "truck", "bicycle"}


def _side_words(deg):
    if abs(deg) <= config.STAIRS_AHEAD_DEG:
        return "ahead"
    return "on your left" if deg < 0 else "on your right"


def _metres(m):
    v = round(m * 2) / 2 if m >= 2 else round(m, 1)          # 2.5 m, 3 m ... / 1.2 m
    num = f"{v:.0f}" if v == int(v) else f"{v:.1f}"
    return f"{num} metre" + ("" if v == 1 else "s")


class Awareness:
    def __init__(self):
        self.reset()

    def reset(self):
        self.hist = {}                    # track id -> deque of (t, centre_deg, dist)
        self.vehicle_seen = {}            # track id -> last time seen (busy-road counter)
        self.busy_frames = 0
        self.last_busy_notice = -1e9
        self.last_person_near = -1e9
        self.hold = None
        self.last_cmd = None
        self.steer_mem = {}               # object id -> (side, time) last suggested
        self.person_noted = set()         # people already announced "Person coming nearby"
        # stairs
        self.stairs_runs = deque(maxlen=config.STAIRS_CONFIRM_OF)
        self.stairs = None                # latest confirmed stairs info
        self.stairs_last_seen = -1e9
        self.episode = 0
        self.choice = None                # "up" / "down" / "no" for the current episode
        self.asked = False
        self.on_stairs = False
        self.arrived_said = False
        self.stairs_raw = None            # (latest stairs box, time) - even before it is confirmed
        self.wall_hist = deque(maxlen=4)  # raw wall side per frame
        self.cur_wall = None              # steadied wall side
        self.wall_geo = None
        self.clear_run = 0
        self.left_stairs_t = -1e9

    # ------------------------------------------------------------------
    def set_stairs_choice(self, choice, now=None):
        """The user's answer to "Do you want to go up or down?" (from the phone)."""
        choice = (choice or "").lower()
        now = time.time() if now is None else now
        if now - self.stairs_last_seen > config.STAIRS_EPISODE_END_S:
            return self.choice                       # no staircase right now: nothing to answer
        if choice in ("up", "down", "no"):
            self.choice = choice
            self.asked = True
        return self.choice

    def stairs_state(self):
        s = self.stairs
        return {"episode": self.episode, "seen": s is not None, "choice": self.choice,
                "on_stairs": self.on_stairs,
                **({k: s[k] for k in ("side", "deg", "dist_m", "near", "dir", "box")} if s else {})}

    # ------------------------------------------------------------------
    def update(self, objects, geo, guidance, mode, stairs_run=None, now=None):
        now = time.time() if now is None else now
        best, notice = self._update(objects, geo, guidance, mode, stairs_run, now)
        best = self._name_stairs(best, geo, now)
        # an awareness warning is kept for a moment (a car flickering in and out of
        # the detector must not make the voice jump "Vehicle..." / "Keep going" / "Vehicle...")
        if best is not None and best.get("aw"):
            self.hold = (best, now + config.ALERT_HOLD_S)
        elif self.hold and now < self.hold[1] and (best is None or self.hold[0]["urgency"] >= best["urgency"]):
            best = self.hold[0]
        if best is None:
            return None, notice
        out = dict(best)
        if "changed" not in guidance_keys(out) or out.get("aw"):
            out["changed"] = out["command"] != self.last_cmd
        self.last_cmd = out["command"]
        return out, notice

    def _update(self, objects, geo, guidance, mode, stairs_run, now):
        notice = None
        self._update_wall(geo)
        self.last_objects = objects
        # the planner's own view: a clear, flat path for several frames = not on the stairs any more
        self.clear_run = self.clear_run + 1 if guidance and guidance.get("command") == "keep_going" else 0
        self._remember(objects, now)
        motion = self._motion(objects, now)

        # 1) stairs (indoor mostly; outdoors too: steps of buildings, footbridges)
        g_st, n_st = self._stairs(stairs_run, geo, guidance, now)
        if n_st:
            notice = n_st

        # 2) vehicles - the most dangerous thing outdoors
        g_veh = self._vehicles(objects, motion, geo)

        # 2b) a vehicle / person standing in your path a few metres ahead: steer early
        g_steer = self._steer(objects, motion, geo, guidance, now)

        # 3) people very close
        g_per = self._people(objects, motion, now, geo)

        # 4) busy road (one-off notice, outdoor)
        if mode == "outdoor":
            n_busy = self._busy_road(objects, now)
            if n_busy and notice is None:
                notice = n_busy

        # ON the stairs the planner sees the steps themselves as obstacles ("Stop.
        # Path blocked") -> the calm stairs instruction replaces it completely.
        # A person very close or a vehicle still wins.
        if g_st is not None and g_st.get("force"):
            best = g_per or g_st
            if g_per is None and guidance and "Person" in guidance.get("say", ""):
                best = guidance                              # the planner is steering round a person on the stairs
            if g_veh is not None:
                best = g_veh
            return best, notice
        # people are handled ONLY by _people (no "Person ahead. Stop" from the planner)
        if guidance and "Person" in guidance.get("say", ""):
            guidance = g_per or {"command": "person_quiet", "say": "Person nearby", "urgency": INFO,
                                 "ahead_m": guidance.get("ahead_m", 1.5), "heading_deg": 0, "drop_m": None,
                                 "quiet": True}
            g_per = None
        # otherwise: most urgent wins; on a tie vehicle / stairs replace the planner
        best = guidance
        for cand in (g_veh, g_st, g_steer, g_per):
            if cand is None:
                continue
            if best is None or cand["urgency"] > best["urgency"] or (
                    cand["urgency"] == best["urgency"] and cand.get("override_same", False)):
                best = cand
        return best, notice

    # ------------------------------------------------------------------
    def _remember(self, objects, now):
        live = set()
        for o in objects:
            if not o.get("visible", True) or o.get("dist_eff") is None:
                continue
            live.add(o["id"])
            c = (o["angle_l"] + o["angle_r"]) / 2
            h = self.hist.setdefault(o["id"], deque(maxlen=12))
            h.append((now, c, o["dist_eff"]))
            if o.get("cls") in VEHICLES:
                self.vehicle_seen[o["id"]] = now
        for k in list(self.hist):
            if k not in live and now - self.hist[k][-1][0] > 2.0:
                del self.hist[k]
        for k in list(self.vehicle_seen):
            if now - self.vehicle_seen[k] > config.BUSY_WINDOW_S:
                del self.vehicle_seen[k]

    def _rates(self, tid, now):
        """(sideways deg/s, closing m/s) over the last MOTION_WINDOW_S, or None."""
        h = self.hist.get(tid)
        if not h or len(h) < 3:
            return None
        old = [p for p in h if now - p[0] <= config.MOTION_WINDOW_S]
        if len(old) < 3 or old[-1][0] - old[0][0] < 0.5:
            return None
        # straight-line fit (least squares) through the points: steadier than first-vs-last
        ts = [p[0] for p in old]
        tm = sum(ts) / len(ts)
        var = sum((t - tm) ** 2 for t in ts) or 1e-6

        def slope(vals):
            vm = sum(vals) / len(vals)
            return sum((t - tm) * (v - vm) for t, v in zip(ts, vals)) / var
        return slope([p[1] for p in old]), -slope([p[2] for p in old])

    def _motion(self, objects, now):
        """id -> {'side': deg/s relative to the scene, 'closing': m/s}."""
        raw = {}
        for o in objects:
            r = self._rates(o["id"], now)
            if r is not None:
                raw[o["id"]] = r
        out = {}
        for tid, (side, closing) in raw.items():
            others = [s for k, (s, _) in raw.items() if k != tid]
            # camera turning moves everything the same way -> subtract the typical motion
            cam = sorted(others)[len(others) // 2] if len(others) >= 2 else 0.0
            out[tid] = {"side": side - cam, "closing": closing}
        return out

    # ------------------------------------------------------------------
    def _free_side(self, geo, prefer):
        """'left'/'right' with more free space (planner headings); `prefer` when unknown."""
        if not geo or not geo.get("headings"):
            return prefer
        cap = config.OPENNESS_CAP_M
        l = [min(h["clear_m"], cap) for h in geo["headings"] if h["deg"] < 0]
        r = [min(h["clear_m"], cap) for h in geo["headings"] if h["deg"] > 0]
        ol, orr = (sum(l) / len(l) if l else 0), (sum(r) / len(r) if r else 0)
        if abs(ol - orr) < 0.5:
            return prefer
        return "left" if ol > orr else "right"

    def _wall(self, geo):
        """'left' / 'right' if a wall is very close on that side, else None.
        Steadied over frames (tested on your staircase: the raw answer flickered)."""
        if geo is not None and geo is self.wall_geo:
            return self.cur_wall
        return self._wall_raw(geo)

    def _update_wall(self, geo):
        """Once per frame: a wall must be seen in 3 of the last 4 frames to count,
        and stays until it is gone in 3 of the last 4."""
        self.wall_geo = geo
        if geo is None or ("wall_left_m" not in geo and "wall_right_m" not in geo):
            self.cur_wall = None
            return
        self.wall_hist.append(self._wall_raw(geo))
        for side in ("left", "right"):
            n = sum(1 for w in self.wall_hist if w == side)
            if self.cur_wall != side and n >= config.WALL_CONFIRM:
                self.cur_wall = side
            elif self.cur_wall == side and n <= len(self.wall_hist) - config.WALL_CONFIRM:
                self.cur_wall = None

    @staticmethod
    def _wall_raw(geo):
        if not geo:
            return None
        wl, wr = geo.get("wall_left_m"), geo.get("wall_right_m")
        close = config.WALL_CLOSE_M
        if wl is not None and wl < close and (wr is None or wr > wl + 0.3):
            return "left"
        if wr is not None and wr < close and (wl is None or wl > wr + 0.3):
            return "right"
        return None

    def _open_side(self, geo, prefer):
        """Side with open space: away from a close wall, else the more open half of the view."""
        w = self._wall(geo)
        if w:
            return "right" if w == "left" else "left"
        return self._free_side(geo, prefer)

    @staticmethod
    def _in_path(o, d=None):
        """Its box overlaps your walking line (a ~90 cm wide corridor straight ahead).
        Half a vehicle sticking into your path counts too."""
        d = d or o.get("dist_eff") or 3.0
        m = max(config.VEHICLE_FRONT_DEG, math.degrees(math.atan(config.PATH_CORRIDOR_HALF_M / max(d, 0.5))))
        return o["angle_l"] - m <= 0 <= o["angle_r"] + m

    def _vehicles(self, objects, motion, geo):
        """Open Day final:
          MOVING vehicle in your path within 3 m  -> "Stop. Moving vehicle in front of you" (at once)
          vehicle coming at you, in your path <6 m -> "Vehicle coming towards you. Move to your left/right"
          vehicles moving AROUND you (not in your path) -> nothing
        Parked / standing vehicles are steered around in _steer."""
        best = None
        for o in objects:
            if o.get("cls") not in VEHICLES or o.get("dist_eff") is None:
                continue
            d = o["dist_eff"]
            if d > config.VEHICLE_WARN_M or not self._in_path(o, d):
                continue
            centre = (o["angle_l"] + o["angle_r"]) / 2
            mv = motion.get(o["id"], {"side": 0.0, "closing": 0.0})
            crossing = abs(mv["side"]) >= config.VEHICLE_CROSS_DEG_S
            coming = mv["closing"] >= config.VEHICLE_APPROACH_M_S
            if not (crossing or coming):
                continue                                    # parked / standing: handled by _steer
            g = None
            if d <= config.VEHICLE_STOP_M:
                g = _g("veh_stop_moving", "Stop. Moving vehicle in front of you", DANGER, d)
            elif coming and d <= config.VEHICLE_COMING_M:
                side = self._open_side(geo, "left" if centre > 0 else "right")
                g = _g(f"veh_come_{side}", f"Vehicle coming towards you. Move to your {side}", CAUTION, d)
            if g is not None:
                g["override_same"] = True
                if best is None or (g["urgency"], -d) > (best["urgency"], -best["ahead_m"]):
                    best = g
        return best

    # ------------------------------------------------------------------
    def _steer(self, objects, motion, geo, guidance, now):
        """EARLY steering around a vehicle / person standing in your path (up to 6 m
        away - the planner itself only reacts from 2.5 m): look for open space and say
        "Truck ahead, 4 metres. Move slightly to your left". Two things on both sides
        with a gap between them: "Narrow gap. Go straight slowly"."""
        if guidance is not None and (guidance["urgency"] >= DANGER or guidance.get("heading_deg")
                                     or str(guidance.get("command", "")).startswith("narrow")):
            return None                                     # the planner is already steering / stopping
        heads = [dict(h) for h in (geo or {}).get("headings") or
                 [{"deg": d, "clear_m": config.OBSTACLE_RANGE_M, "narrow_m": config.OBSTACLE_RANGE_M}
                  for d in config.HEADINGS_DEG_LANDSCAPE]]
        max_deg = max(abs(h["deg"]) for h in heads)
        targets = []
        for o in objects:
            cls, d = o.get("cls"), o.get("dist_eff")
            if d is None or not o.get("visible", True):
                continue
            if cls not in VEHICLES or d > config.STEER_VEHICLE_M:
                continue                                    # people: _people (never "Stop" for a person)
            if motion.get(o["id"], {}).get("closing", 0.0) <= -config.VEHICLE_AWAY_M_S:
                continue                                    # driving AWAY from you: not an obstacle
            targets.append(o)
        if not targets:
            return None
        m = config.OBJECT_BLOCK_MARGIN_DEG
        in_path = [o for o in targets if self._in_path(o)]

        # gap between two things, one on each side, nothing right on your walking line
        if not any(o["angle_l"] <= 0 <= o["angle_r"] for o in targets):
            left = [o for o in targets if o["angle_r"] < 0 and o["dist_eff"] <= config.NARROW_OBJ_M
                    and o["angle_r"] > -config.NARROW_GAP_DEG]
            right = [o for o in targets if o["angle_l"] > 0 and o["dist_eff"] <= config.NARROW_OBJ_M
                     and o["angle_l"] < config.NARROW_GAP_DEG]
            if left and right:
                d = min(o["dist_eff"] for o in left + right)
                g = _g("aw_narrow", "Narrow gap. Go straight slowly", CAUTION, d)
                g["override_same"] = guidance is not None and guidance["urgency"] <= CAUTION
                return g
        if not in_path:
            return None

        o = min(in_path, key=lambda x: x["dist_eff"])
        d = o["dist_eff"]
        for x in targets:                                   # everything we know blocks its directions
            for h in heads:
                if x["angle_l"] - m <= h["deg"] <= x["angle_r"] + m:
                    h["clear_m"] = min(h["clear_m"], x["dist_eff"])
        need = d + config.PLANNER_OUTDOOR["BETTER_BY_M"]
        cap = config.OPENNESS_CAP_M
        ol = sum(min(h["clear_m"], cap) for h in heads if h["deg"] < 0) / max(1, sum(h["deg"] < 0 for h in heads))
        orr = sum(min(h["clear_m"], cap) for h in heads if h["deg"] > 0) / max(1, sum(h["deg"] > 0 for h in heads))
        remembered = self.steer_mem.get(o["id"])
        best, best_score = None, -1e9
        wall = self._wall(geo)
        for h in heads:
            if h["deg"] == 0 or h["clear_m"] < need:
                continue
            side = -1 if h["deg"] < 0 else 1
            if wall and (side < 0) == (wall == "left"):
                continue                                    # never steer into a wall right beside you
            score = min(h["clear_m"], cap) - abs(h["deg"]) * config.TURN_PENALTY_PER_DEG
            score += 0.6 * ((ol - orr) if side < 0 else (orr - ol))
            if remembered and remembered[0] == side and now - remembered[1] < 4:
                score += 0.8                                # keep the same side (no left/right flip-flop)
            if score > best_score:
                best, best_score = h, score
        name = o["label"].capitalize()
        dist_txt = _metres(d)
        if best is None:
            # no depth answer: step to the side where the object leaves more room
            room_l, room_r = o["angle_l"] + max_deg, max_deg - o["angle_r"]
            if max(room_l, room_r) >= 10:
                best = {"deg": -config.SLIGHT_MAX_DEG - 1 if room_l > room_r else config.SLIGHT_MAX_DEG + 1}
        if best is None:
            g = _g("aw_slow", f"{name} ahead, {dist_txt}. Slow down", CAUTION, d)
        else:
            side = "left" if best["deg"] < 0 else "right"
            self.steer_mem[o["id"]] = (-1 if side == "left" else 1, now)
            how = "Move slightly to your" if abs(best["deg"]) <= config.SLIGHT_MAX_DEG else "Move to your"
            if d <= config.VEHICLE_CLOSE_M:                 # parked vehicle right in front: still no "Stop"
                g = _g(f"aw_close_{side}", f"{name} in front of you. Move to your {side}", CAUTION, d,
                       heading=best["deg"])
            else:
                g = _g(f"aw_{side}", f"{name} ahead, {dist_txt}. {how} {side}", CAUTION, d, heading=best["deg"])
        # replaces the planner's "Keep going" (it hasn't reacted yet) or its side-less "Slow down"
        g["override_same"] = guidance is None or guidance.get("command") in ("slow", "keep_going")
        return g

    def _people(self, objects, motion, now, geo=None):
        """Open Day final - never "Stop" for a person, and quiet in a crowd:
          nearest person in front about 2 m -> "Person coming nearby, 2 metres"   (once per person)
          nearest person in front about 1 m -> "Person close. Move to your left/right" (the open side)
          people walking around you, not in front -> nothing"""
        front = []
        for o in objects:
            if o.get("cls") != "person" or o.get("dist_eff") is None:
                continue
            c = (o["angle_l"] + o["angle_r"]) / 2
            if abs(c) > config.PERSON_FRONT_DEG and not self._in_path(o):
                continue                                  # beside you: say nothing
            front.append(o)
        if not front:
            return None
        o = min(front, key=lambda x: x["dist_eff"])
        d = o["dist_eff"]
        c = (o["angle_l"] + o["angle_r"]) / 2
        self.last_person_near = now
        if d <= config.PERSON_CLOSE_M:
            wl, wr = (geo or {}).get("wall_left_m"), (geo or {}).get("wall_right_m")
            if wl is not None and wr is not None and wl < config.WALL_CLOSE_M and wr < config.WALL_CLOSE_M:
                return _g("person_wait", "Person close. Wait", CAUTION, d)
            side = self._open_side(geo, "left" if c > 0 else "right")    # away from where the person is
            g = _g(f"person_close_{side}", f"Person close. Move to your {side}", CAUTION, d)
            g["override_same"] = True                     # a person 1 m away matters more than "Steps ahead"
            return g
        if config.PERSON_NOTE_MIN_M <= d <= config.PERSON_NOTE_M and o["id"] not in self.person_noted:
            self.person_noted.add(o["id"])
            g = _g("person_note", f"Person coming nearby, {_metres(round(d))}", INFO, d)
            g["no_repeat"] = True
            return g
        return None

    def _busy_road(self, objects, now):
        visible = sum(1 for o in objects if o.get("cls") in VEHICLES and o.get("visible", True)
                      and (o.get("dist_eff") or 99) <= config.BUSY_MAX_DIST_M)
        self.busy_frames = self.busy_frames + 1 if visible >= config.BUSY_VISIBLE else 0
        busy = len(self.vehicle_seen) >= config.BUSY_DISTINCT or self.busy_frames >= 3
        if busy and now - self.last_busy_notice > config.BUSY_REPEAT_S:
            self.last_busy_notice = now
            return {"id": f"busy{int(now)}", "say": "Busy road. Many vehicles around. "
                    "Stay on the footpath and walk carefully.", "urgency": CAUTION}
        return None

    # ------------------------------------------------------------------
    def _stairs(self, run, geo, guidance, now):
        """run = None (stairs model did not run this frame) or the list of stairs
        boxes it found (each with deg, dist_m, near, dir)."""
        if run is not None:
            self.stairs_runs.append(run[0] if run else None)
            if run:
                self.stairs_raw = (run[0], now)
            hits = [r for r in self.stairs_runs if r is not None]
            sure = bool(run) and run[0].get("conf", 0) >= config.STAIRS_SURE_CONF   # very clear stairs: no need to wait
            if len(hits) >= config.STAIRS_CONFIRM or sure:
                self.stairs = hits[-1]
                self.stairs_last_seen = now
            elif not hits:
                self.stairs = None
        notice = None
        if self.on_stairs and self.clear_run >= config.STAIRS_OFF_CLEAR_FRAMES:
            # tested on your staircase video: "On the stairs" went on along the flat corridor at the top
            self.on_stairs = False
            self.left_stairs_t = now
            return None, {"id": f"offstairs{int(now * 10)}", "say": "Flat floor now. You are off the stairs.",
                          "urgency": INFO}
        gone = now - self.stairs_last_seen
        if gone > config.STAIRS_EPISODE_END_S:              # stairs gone for a while: next stairs = new question
            if self.asked or self.on_stairs:
                self.choice, self.asked, self.on_stairs, self.arrived_said = None, False, False, False
            self.stairs = None
            return None, None
        s = self.stairs
        if s is not None and (not self.stairs_raw or now - self.stairs_raw[1] > config.STAIRS_NAME_S):
            s = None                                         # not seen in the last few seconds: don't guide by an old box
        if s is None:                                        # briefly out of view: keep "on the stairs" mode
            if self.on_stairs and self.choice in ("up", "down") and gone < config.STAIRS_ON_HOLD_S:
                return self._on_stairs_g(guidance, geo), None
            return None, None

        # Open Day final: no question - the stairs model only makes sure steps are announced EARLY
        if not config.STAIRS_ASK:
            d = s.get("dist_m")
            if guidance and guidance["urgency"] >= DANGER and not str(guidance.get("command", "")).startswith(("stop", "wall", "landing")):
                return None, None
            if abs(s["deg"]) > config.STAIRS_AHEAD_DEG:
                side = "left" if s["deg"] < 0 else "right"
                g = _g(f"steps_side_{side}", f"Steps on your {side}. Walk carefully", CAUTION, d or 3)
            else:
                g = _g("step_up", "Steps ahead. Walk carefully", CAUTION, d or 3)   # same command as the planner's
            g["override_same"] = True
            if guidance and guidance["urgency"] >= DANGER:
                g["override_same"] = False
                g["urgency"] = DANGER                     # replace the planner's "Stop. Path blocked" in front of stairs
                g["say"] = "Stop. Steps in front of you. Walk carefully" if s.get("near") else g["say"]
                g["command"] = "stop_step_up" if s.get("near") else g["command"]
            return g, None

        # a NEW staircase: say where it is and ask
        if not self.asked:
            self.asked = True
            self.episode += 1
            where = "in front of you" if s["near"] else (
                f"{s['side']}, about {_metres(s['dist_m'])}" if s.get("dist_m") else s["side"])
            dir_txt = f" going {s['dir']}" if s.get("dir") else ""
            notice = {"id": f"stairs{self.episode}", "ask": "stairs",
                      "say": f"Stairs{dir_txt} {where}. Do you want to go up or down? Say up, down, or no.",
                      "urgency": CAUTION}
            return None, notice

        if self.choice not in ("up", "down"):
            return None, None                                # "no" (or no answer yet): normal guidance
        want = self.choice
        mismatch = s.get("dir") and s["dir"] != want
        if s["near"] and abs(s["deg"]) <= config.STAIRS_AHEAD_DEG * 1.5 and \
                now - self.left_stairs_t > config.STAIRS_REENTER_S:
            self.on_stairs = True
            if mismatch:
                g = _g("stairs_mismatch", f"Careful. These stairs seem to go {s['dir']}, not {want}", DANGER, s.get("dist_m") or 1)
                g["no_repeat"] = True
                return g, None
            if not self.arrived_said:
                self.arrived_said = True
                g = _g(f"stairs_start_{want}", f"Stop. Stairs going {want} start here. "
                       f"Hold the railing and go {want} one step at a time", DANGER, s.get("dist_m") or 0.8)
                g["no_repeat"] = True
                return g, None
            return self._on_stairs_g(guidance, geo), None
        if self.on_stairs:                                   # already on the flight (stairs seen ahead/below)
            return self._on_stairs_g(guidance, geo), None
        if guidance and "Person" in guidance.get("say", ""):
            return None, None                                # a person in the way: the planner's person message wins
        if abs(s["deg"]) > config.STAIRS_AHEAD_DEG:
            side = "left" if s["deg"] < 0 else "right"
            d = s.get("dist_m")
            g = _g(f"stairs_go_{side}", f"Stairs {s['side']}" + (f", {_metres(d)}" if d else "")
                   + f". Move to your {side}", CAUTION, d or 3)
            if guidance and guidance["urgency"] >= DANGER:
                return None, None                            # something in the way right now wins
            g["override_same"] = True
            return g, None
        d = s.get("dist_m")
        head = "Stairs ahead" + (f", {_metres(d)}" if d else "")
        # a person on / near the stairs: say where, and send you to the OTHER side if it is open
        people = [o for o in getattr(self, "last_objects", []) or [] if o.get("cls") == "person"
                  and (o.get("dist_eff") or 99) <= config.PERSON_NEAR_STAIRS_M + 0.5     # (also briefly hidden ones)
                  and abs((o["angle_l"] + o["angle_r"]) / 2) <= config.PERSON_MAX_DEG]
        if people:
            p = min(people, key=lambda o: o["dist_eff"])
            pc = (p["angle_l"] + p["angle_r"]) / 2
            pside = "right" if pc > 0 else "left"
            other = "left" if pc > 0 else "right"
            if abs(pc) <= config.PERSON_SIDE_DEG:
                g = _g("stairs_person_front", f"{head}. Person on the stairs in front of you. Wait", CAUTION, d or 3)
            elif self._wall(geo) == other:
                g = _g(f"stairs_person_{pside}", f"{head}. Person on your {pside}. Walk slowly", CAUTION, d or 3)
            else:
                g = _g(f"stairs_person_{pside}", f"{head}. Person on your {pside}. Keep to your {other}", CAUTION, d or 3)
            g["override_same"] = True
            return (None if guidance and guidance["urgency"] >= DANGER else g), None
        open_side = self._stairs_open_side(s, geo, guidance)
        if open_side:
            # a wall (or something else) blocks one side of the stairs -> go to the open side
            wall = self._wall(geo)
            why = f". Wall on your {wall}" if wall else ""
            g = _g(f"stairs_ahead_{open_side}", f"{head}{why}. Move to your {open_side}", CAUTION, d or 3)
        else:
            g = _g("stairs_ahead", f"{head}. Walk slowly", CAUTION, d or 3)
        g["override_same"] = True
        return (None if guidance and guidance["urgency"] >= DANGER else g), None

    def _stairs_open_side(self, s, geo, guidance):
        """Which way to step so the stairs are taken through open space:
          - a wall right beside you -> the other side
          - the planner is steering round something that is NOT the staircase -> its side
        None = straight on is fine."""
        wall = self._wall(geo)
        if wall:
            return "right" if wall == "left" else "left"
        if guidance and guidance.get("heading_deg"):
            xy = (geo or {}).get("path_nearest_xy")
            box = s["box"]
            inside = xy and box[0] <= xy[0] <= box[2] and box[1] <= xy[1] <= box[3]
            if not inside:
                return "left" if guidance["heading_deg"] < 0 else "right"
        return None

    def _name_stairs(self, g, geo, now):
        """The planner's 'Obstacle ahead' IS the staircase when the thing in your path
        lies inside the stairs box -> say "Stairs ahead, 1.8 metres" instead."""
        if g is None or g.get("aw") or "Obstacle ahead" not in g.get("say", "") or not self.stairs_raw:
            return g
        box, t = self.stairs_raw[0]["box"], self.stairs_raw[1]
        xy = (geo or {}).get("path_nearest_xy")
        if now - t > config.STAIRS_NAME_S or not xy:
            return g
        if box[0] - 0.05 <= xy[0] <= box[2] + 0.05 and box[1] - 0.05 <= xy[1] <= box[3] + 0.05:
            if not config.STAIRS_ASK:
                # the "obstacle" IS the staircase: don't steer around it ("Stop. Stairs ahead. Move to your
                # right" swapping with "Steps ahead" in the stairs test) - one steady steps instruction
                return {"command": "step_up", "say": "Steps ahead. Walk carefully", "urgency": CAUTION,
                        "ahead_m": g.get("ahead_m", 1.0), "heading_deg": 0, "drop_m": None,
                        "changed": g.get("changed", False)}
            g = dict(g)
            g["say"] = g["say"].replace("Obstacle ahead", "Stairs ahead")
        return g

    def _on_stairs_g(self, guidance, geo=None):
        """While on the stairs the planner sees the steps themselves as 'obstacles'
        - replace those warnings with one calm instruction (see update()).
        A wall right beside you: "On the stairs. Wall on your left. Keep to your right"."""
        wall = self._wall(geo)
        if wall:
            other = "right" if wall == "left" else "left"
            g = _g(f"on_stairs_{self.choice}_{other}",
                   f"On the stairs. Wall on your {wall}. Keep to your {other} and go {self.choice} slowly", CAUTION, 1.0)
        else:
            g = _g(f"on_stairs_{self.choice}", f"On the stairs. Hold the railing and go {self.choice} slowly",
                   CAUTION, 1.0)
        g["override_same"] = True
        g["force"] = True
        return g


def _g(command, say, urgency, ahead, heading=0):
    return {"command": command, "say": say, "urgency": urgency, "ahead_m": round(float(ahead), 2),
            "heading_deg": heading, "drop_m": None, "aw": True}


def guidance_keys(g):
    return g.keys() if g else ()
