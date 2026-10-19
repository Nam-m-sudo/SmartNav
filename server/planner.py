"""
Free-space planner: distances -> ONE clear instruction.

Analogy: think of a sighted friend walking next to you. Every moment they
glance at the 7 directions in front of you, ask "how far could you walk that
way before bumping into something?", and then say the simplest useful thing:

    nothing close ahead           -> "Keep going"
    something ahead, space beside -> "Go slightly left" / "Turn right"
    something very close          -> "Stop" (+ which way is free)
    floor drops away (stairs)     -> "Stop. Steps ahead"

A good friend also doesn't change their mind every half second, so:
  - a new instruction must be seen twice in a row before it replaces the old
    one (except STOP, which is always immediate - safety first)
  - once it said "left", it keeps preferring left unless right is clearly better
"""

import time

import config

def metres(m):
    """1.0 -> '1 metre', 1.5 -> '1.5 metres', 2.0 -> '2 metres' (how a person says it)."""
    v = round(m, 1)
    num = f"{v:.0f}" if v == int(v) else f"{v:.1f}"
    return f"{num} metre" + ("" if v == 1 else "s")


# urgency levels (used by the phone for colour / vibration / voice priority)
CLEAR, INFO, CAUTION, DANGER = 0, 1, 2, 3


class Planner:
    def __init__(self):
        self.mode = "indoor"
        self.reset()

    def reset(self):
        self.current = None          # guidance dict currently in force
        self.pending = None          # candidate waiting for confirmation
        self.pending_count = 0
        self.last_side = 0           # -1 = last steered left, +1 = right
        self.last_side_time = 0.0
        self.last_change = 0.0
        self.drop_history = []
        self.step_history = []
        self.door_seen = False
        self.door_announced = False
        self.last_door_time = -1e9
        self.last_drop_time = 0.0
        self.last_drop_m = None

    # ------------------------------------------------------------------
    def update(self, geo, objects, doors=None):
        if geo is None:
            return None
        geo = self._fuse_objects(geo, objects)
        g = self._door_check(geo, doors) or self._decide(geo, objects)
        return self._stabilise(g)

    @staticmethod
    def _fuse_objects(geo, objects):
        """People / vehicles / animals that YOLO sees block the directions they
        cover, at their (closest) estimated distance - a safety net for when the
        depth map misses or misjudges them."""
        movers = [o for o in objects or [] if o.get("priority", 1) >= 3 and o.get("dist_eff") is not None
                  and o.get("visible", True)]
        if not movers:
            return geo
        geo = dict(geo)
        heads = [dict(h) for h in geo["headings"]]
        m = config.OBJECT_BLOCK_MARGIN_DEG
        nearest_mid = None
        for o in movers:
            d = o["dist_eff"]
            for h in heads:
                if o["angle_l"] - m <= h["deg"] <= o["angle_r"] + m:
                    h["clear_m"] = round(min(h["clear_m"], d), 2)
                    h["narrow_m"] = round(min(h.get("narrow_m", d), d), 2)
            if o["angle_l"] - m <= 0 <= o["angle_r"] + m and (nearest_mid is None or d < nearest_mid[0]):
                nearest_mid = (d, o)
        geo["headings"] = heads
        if nearest_mid is not None:
            d, o = nearest_mid
            if geo.get("path_nearest_m") is None or d < geo["path_nearest_m"]:
                bx = o["box"]
                geo["path_nearest_m"] = d
                geo["path_nearest_xy"] = [round((bx[0] + bx[2]) / 2, 3), round((bx[1] + bx[3]) / 2, 3)]
        return geo

    def _door_check(self, geo, doors):
        """'Door ahead. Open the door to continue' - ONCE per door, and only when
        the thing blocking your path really is a closed door right in front of you."""
        if not doors:
            self.door_seen = False
            return None
        ahead = {h["deg"]: h["clear_m"] for h in geo["headings"]}.get(0, config.OBSTACLE_RANGE_M)
        xy = geo.get("path_nearest_xy")
        in_path = None
        for d in doors:
            x1, y1, x2, y2 = d["box"]
            centred = x1 < 0.62 and x2 > 0.38                     # covers the middle of the view
            close = (y2 - y1) >= config.DOOR_MIN_HEIGHT
            blocking = xy is not None and x1 - 0.05 <= xy[0] <= x2 + 0.05 and y1 - 0.05 <= xy[1] <= y2 + 0.05
            if centred and close and blocking and ahead < config.DOOR_NEAR_M:
                in_path = d
                break
        if in_path is None:
            self.door_seen = False
            return None
        now = time.time()
        if not self.door_seen:                               # a new door episode starts
            self.door_seen = True
            self.door_announced = now - self.last_door_time > config.DOOR_REPEAT_S
            if self.door_announced:
                self.last_door_time = now
        if not self.door_announced:
            return None                                      # door said very recently: normal guidance
        # keep the door instruction in force while it is in front of you, but say it only once
        g = self._g("door", "Door ahead. Open the door to continue", CAUTION, ahead)
        g["no_repeat"] = True
        return g

    # ------------------------------------------------------------------
    def _decide(self, geo, objects):
        heads = geo["headings"]
        max_deg = max(abs(h["deg"]) for h in heads)
        by_deg = {h["deg"]: h["clear_m"] for h in heads}
        ahead = by_deg.get(0, config.OBSTACLE_RANGE_M)
        name = self._name_ahead(geo, objects)
        drop = geo.get("drop_nearest_m")

        # 1) drop-off (stairs going down / step / hole) - most dangerous.
        #    Must be seen in 3 of the last 4 frames (reflections flicker, stairs don't)
        #    A deep drop (a real flight of stairs) only needs 2 of 4.
        seen = drop is not None and drop < config.DROP_STOP_M
        self.drop_history = (self.drop_history + [seen])[-4:]
        deep = (geo.get("drop_depth_m") or 0) >= config.DEEP_DROP_M
        need = config.DEEP_DROP_CONFIRM_FRAMES if deep else config.DROP_CONFIRM_FRAMES
        if seen and sum(self.drop_history) >= need:
            self.last_drop_time = time.time()
            self.last_drop_m = drop
            return self._g("stop_drop", "Stop. Steps going down ahead", DANGER, ahead, drop_m=drop)
        # keep the stairs warning for a moment - the edge often drops out of view
        if time.time() - self.last_drop_time < config.HAZARD_HOLD_S:
            return self._g("stop_drop", "Stop. Steps going down ahead", DANGER, ahead, drop_m=self.last_drop_m)

        # 1b) a step (low edge across the whole path). Up close the depth model
        #     can't reliably tell a step UP from the edge of steps DOWN, so the
        #     wording is neutral - the safe action (stop, check) is the same.
        step = geo.get("step_up_m")
        self.step_history = (self.step_history + [step is not None])[-4:]
        if sum(self.step_history) < config.STEP_CONFIRM_FRAMES.get(self.mode, 1):
            step = None                                   # not seen steadily enough yet
        if step is not None and step < config.STEER_DISTANCE_M and not name:   # named thing = not a step
            if step < config.STOP_DISTANCE_M:
                return self._g("stop_step_up", "Stop. Step in front of you", DANGER, step)
            return self._g("step_up", f"Step ahead, {metres(step)}", CAUTION, step)

        # 2) path ahead is free enough -> keep going
        if ahead >= config.STEER_DISTANCE_M:
            return self._g("keep_going", "Keep going", CLEAR, ahead)

        # 3) something ahead: find the best other direction
        best = self._best_heading(heads, ahead)

        # 3b) blocked for a normal width, but a slim corridor through the middle
        #     is open = a NARROW GAP (bed and chair, doorway). Go through slowly.
        if best is None or ahead < config.STOP_DISTANCE_M:
            gap = self._narrow_gap(heads, ahead)
            if gap is not None:
                if gap["deg"] == 0:
                    return self._g("narrow_straight", "Narrow gap. Go straight slowly", CAUTION, ahead)
                side = "left" if gap["deg"] < 0 else "right"
                return self._g(f"narrow_{side}", f"Narrow gap slightly {side}. Go slowly", CAUTION, ahead,
                               heading=gap["deg"])
        what = f"{name} ahead" if name else "Obstacle ahead"
        dist_txt = metres(ahead)

        # side remembered from a few seconds ago (gap now out of the camera's view)
        remembered = None
        if best is None and self.last_side and time.time() - self.last_side_time < config.SIDE_MEMORY_S:
            remembered = "left" if self.last_side < 0 else "right"

        if ahead < config.STOP_DISTANCE_M:
            if best is None and remembered:
                return self._g(f"stop_turn_{remembered}", f"Stop. {what}. Turn {remembered}", DANGER, ahead,
                               heading=-max_deg if remembered == "left" else max_deg)
            if best is None:
                return self._g("stop", f"Stop. {what}. Path blocked", DANGER, ahead)
            side = "left" if best["deg"] < 0 else "right"
            return self._g(f"stop_turn_{side}", f"Stop. {what}. Turn {side}", DANGER, ahead,
                           heading=best["deg"])

        if best is None and remembered:
            return self._g(f"keep_{remembered}", f"{what}. Keep {remembered}", CAUTION, ahead,
                           heading=-config.SLIGHT_MAX_DEG if remembered == "left" else config.SLIGHT_MAX_DEG)
        if best is None:
            return self._g("slow", f"{what}, {dist_txt}. Slow down", CAUTION, ahead)

        side = "left" if best["deg"] < 0 else "right"
        if abs(best["deg"]) <= config.SLIGHT_MAX_DEG:
            return self._g(f"slight_{side}", f"{what}. Go slightly {side}", CAUTION, ahead,
                           heading=best["deg"])
        return self._g(f"turn_{side}", f"{what}. Turn {side}", CAUTION, ahead, heading=best["deg"])

    def _best_heading(self, heads, ahead):
        """Most open direction, preferring small turns and the side used last time."""
        need = max(ahead + config.BETTER_BY_M, config.MIN_FREE_M)
        best, best_score = None, -1e9
        for h in heads:
            if h["deg"] == 0 or h["clear_m"] < need:
                continue
            side = -1 if h["deg"] < 0 else 1
            score = h["clear_m"] - abs(h["deg"]) * config.TURN_PENALTY_PER_DEG
            if side == self.last_side:
                score += config.SIDE_STICKINESS_M
            if score > best_score:
                best, best_score = h, score
        return best

    @staticmethod
    def _narrow_gap(heads, ahead):
        """A slim corridor (straight, or +-6 deg) that stays clear well past the obstacle."""
        need = max(config.NARROW_MIN_CLEAR_M, ahead + 0.8)
        options = [h for h in heads if abs(h["deg"]) <= 6 and h.get("narrow_m", 0) >= need]
        if not options:
            return None
        return min(options, key=lambda h: (abs(h["deg"]), -h["narrow_m"]))

    @staticmethod
    def _name_ahead(geo, objects):
        """Name of what's blocking the path, if YOLO knows it."""
        xy = geo.get("path_nearest_xy")
        if not xy:
            return None
        for o in objects:
            x1, y1, x2, y2 = o["box"]
            if x1 <= xy[0] <= x2 and y1 <= xy[1] <= y2:
                return o["label"].capitalize()
        return None

    @staticmethod
    def _g(command, say, urgency, ahead, heading=0, drop_m=None):
        return {"command": command, "say": say, "urgency": urgency,
                "ahead_m": round(ahead, 2), "heading_deg": heading, "drop_m": drop_m}

    # ------------------------------------------------------------------
    def _stabilise(self, g):
        """Don't flip-flop: confirm changes, except danger which is instant."""
        now = time.time()
        changed = False
        # Danger is instant when it STARTS. Once already stopped, a change of
        # stop-direction (Stop. Turn left <-> Stop. Turn right) must be confirmed
        # like any other change - otherwise it flip-flops at close range.
        entering_danger = (g["urgency"] == DANGER and self.current is not None
                           and self.current["urgency"] < DANGER)
        new_hazard = g["command"] in ("stop_drop", "stop_step_up") and self.current is not None \
            and self.current["command"] != g["command"]
        if self.current is None or entering_danger or new_hazard:
            self._accept(g, now)
            changed = True
        elif g["command"] == self.current["command"]:
            self.current.update(g)               # same instruction, refresh numbers/text
            if g["heading_deg"]:
                self.last_side_time = now
            self.pending, self.pending_count = None, 0
        else:
            if self.pending and self.pending["command"] == g["command"]:
                self.pending_count += 1
            else:
                self.pending, self.pending_count = g, 1
            need = config.CONFIRM_FRAMES
            if self._opposite_side(g):
                need += 1                      # switching left<->right needs extra proof
            if self.pending_count >= need:
                self._accept(g, now)
                changed = True
        out = dict(self.current)
        out["changed"] = changed
        out["since_s"] = round(now - self.last_change, 1)
        return out

    def _opposite_side(self, g):
        a, b = self.current.get("heading_deg", 0), g.get("heading_deg", 0)
        return a and b and (a < 0) != (b < 0)

    def _accept(self, g, now):
        self.current = dict(g)
        self.pending, self.pending_count = None, 0
        self.last_change = now
        if g["heading_deg"]:
            self.last_side = -1 if g["heading_deg"] < 0 else 1
            self.last_side_time = now
        elif g["command"] == "keep_going":
            self.last_side = 0
