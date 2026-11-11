"""
Free-space planner: distances -> ONE clear instruction.

Analogy: think of a sighted friend walking next to you. Every moment they
glance at the 7 directions in front of you, ask "how far could you walk that
way before bumping into something?", and then say the simplest useful thing:

    nothing close ahead           -> "Keep going"
    something ahead, space beside -> "Move slightly to your left" / "Move to your right"
    something very close          -> "Stop" (+ which way is free)
    (Open Day fix: obstacle dodging says "Move ... right/left", so it is never
     confused with the route's street turns "In 30 metres, turn left")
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
        self.lens = "normal"
        self.fast = False               # walking fast (phone step counter) - set by the pipeline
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
        self.flight_history = []
        self.pre_side = None            # (side, time) open side seen from 1.5-3 m away
        self.door_seen = False
        self.door_announced = False
        self.last_door_time = -1e9
        self.last_door_time_seen = -1e9
        self.last_drop_time = 0.0
        self.last_drop_m = None
        self.last_steps_time = -1e9     # when steps were last seen (a wall soon after = a landing)

    # ------------------------------------------------------------------
    def update(self, geo, objects, doors=None):
        if geo is None:
            return None
        geo = self._fuse_objects(geo, objects)
        g = self._door_check(geo, doors, objects) or self._decide(geo, objects)
        if self.mode == "outdoor" and g["urgency"] >= DANGER and g["command"] not in ("stop_drop", "stop_step_up") \
                and not self._name_ahead(geo, objects):
            g["confirm_danger"] = True       # outdoors an unknown "Stop" must be seen twice (one noisy depth frame is not enough)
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

    def _door_check(self, geo, doors, objects=None):
        """'Door ahead. Open the door to continue' - ONCE per door, and only when
        the thing blocking your path really is a closed door right in front of you.

        Part 8 step 3 fix 2: the door model cannot see a door that FILLS the
        picture (no door edges visible), and dark doors are found only now and
        then. So we also REMEMBER a door seen ahead in the last few seconds:
        if you are now facing a flat surface right in front of you, it is that door.
        As soon as the middle of the view opens up (door opened), it clears."""
        heads = {h["deg"]: h["clear_m"] for h in geo["headings"]}
        ahead = heads.get(0, config.OBSTACLE_RANGE_M)
        xy = geo.get("path_nearest_xy")
        now = time.time()
        min_h = config.DOOR_MIN_HEIGHT.get(self.lens, 0.45) if isinstance(config.DOOR_MIN_HEIGHT, dict) \
            else config.DOOR_MIN_HEIGHT
        # a person / vehicle / animal right in front always wins over a door
        ahead_obj = self._obj_ahead(geo, objects or [])
        if ahead_obj is not None and ahead_obj.get("priority", 1) >= 3:   # (spoken names like "bike" aren't COCO names)
            self.door_seen = False
            return None
        mid = [heads[k] for k in heads if abs(k) <= 12]      # the middle of the view (3 directions)
        # a CLOSED door is a flat surface: the middle directions all blocked at about the same distance.
        # (once it is opened the middle opens up -> no door message, even if the open door leaf is still seen)
        flat_block = bool(mid) and max(mid) < config.DOOR_NEAR_M and max(mid) - min(mid) < 0.6
        in_path = None
        for d in doors or []:
            x1, y1, x2, y2 = d["box"]
            centred = x1 < 0.62 and x2 > 0.38                     # covers the middle of the view
            if centred and (y2 - y1) >= min_h * 0.75 and d.get("closed", True):
                self.last_door_time_seen = now                   # a door ahead (maybe still a few metres away)
            close = (y2 - y1) >= min_h
            blocking = xy is not None and x1 - 0.05 <= xy[0] <= x2 + 0.05 and y1 - 0.05 <= xy[1] <= y2 + 0.05
            if centred and close and blocking and ahead < config.DOOR_NEAR_M and d.get("closed", True):
                in_path = d
                break
        if (in_path is None and now - self.last_door_time_seen < config.DOOR_MEMORY_S and flat_block
                and geo.get("center_flat", True)):
            in_path = {"memory": True}                       # too close for the door model: remembered door
        if in_path is None:
            self.door_seen = False
            return None
        if not self.door_seen:                               # a new door episode starts
            self.door_seen = True
            self.door_announced = now - self.last_door_time > config.DOOR_REPEAT_S
            if self.door_announced:
                self.last_door_time = now
        # keep the door instruction in force while it is in front of you, but say it only once.
        # Same door again within DOOR_REPEAT_S (you stepped back, turned a little): show it but stay
        # QUIET - before, it switched to "Turn right" while you were facing the closed door.
        g = self._g("door", "Door ahead. Open the door to continue", CAUTION, ahead)
        g["no_repeat"] = True
        g["quiet"] = not self.door_announced          # always set (True/False) so an older value never sticks
        return g

    # ------------------------------------------------------------------
    def _decide(self, geo, objects):
        """Open Day final (Part 8 step 9) - simple rules:
          - nothing within STEER distance (about 1.5 m)        -> "Keep going"
          - obstacle near, space on a side                       -> "<X> ahead. Move slightly to your left/right"
          - things both sides, slim gap straight on              -> "Narrow gap. Go straight slowly"
          - very close                                           -> "Stop. <X> ahead. Move to your left/right"
          - wall ahead, one side more open (landing: steps turn) -> "Wall ahead. Turn to your left" / "Landing. Turn to your right"
          - truly nothing open                                   -> "Stop. Path blocked"
          - "Slow down" ONLY when you walk fast (phone step counter) and something is within 3 m
          - steps: "Steps ahead. Walk carefully" / "Steps going down ahead. Walk carefully"."""
        heads = geo["headings"]
        max_deg = max(abs(h["deg"]) for h in heads)
        by_deg = {h["deg"]: h["clear_m"] for h in heads}
        ahead = by_deg.get(0, config.OBSTACLE_RANGE_M)
        name = self._name_ahead(geo, objects)
        drop = geo.get("drop_nearest_m")
        now = time.time()

        # 1) steps going DOWN (most dangerous) - seen in 3 of the last 4 frames (2 for a deep flight)
        seen = drop is not None and drop < config.DROP_STOP_M
        self.drop_history = (self.drop_history + [seen])[-4:]
        deep = (geo.get("drop_depth_m") or 0) >= config.DEEP_DROP_M
        need = config.DEEP_DROP_CONFIRM_FRAMES if deep else config.DROP_CONFIRM_FRAMES
        if seen and sum(self.drop_history) >= need:
            self.last_drop_time = now
            self.last_drop_m = drop
            self.last_steps_time = now
        if now - self.last_drop_time < config.HAZARD_HOLD_S:
            d = self.last_drop_m if self.last_drop_m is not None else 1.0
            if d < config.DROP_DANGER_M:
                return self._g("stop_drop", "Stop. Steps going down. Walk carefully", DANGER, ahead, drop_m=d)
            return self._g("drop_ahead", "Steps going down ahead. Walk carefully", CAUTION, ahead, drop_m=d)

        # 1b) steps UP: a low edge across the whole path, or a whole flight rising ahead (slope)
        step = geo.get("step_up_m")
        self.flight_history = (self.flight_history + [geo.get("stairs_up_m") is not None])[-4:]
        if geo.get("stairs_up_m") is not None and sum(self.flight_history) >= 3:     # a flight: 3 of the last 4 frames
            step = geo["stairs_up_m"] if step is None else min(step, geo["stairs_up_m"])
        self.step_history = (self.step_history + [step is not None])[-4:]
        if sum(self.step_history) < config.STEP_CONFIRM_FRAMES.get(self.mode, 1):
            step = None
        on_steps = now - self.last_steps_time < config.ON_STEPS_S        # already walking up / down a flight
        flight = geo.get("stairs_up_m") is not None and sum(self.flight_history) >= 3
        if step is not None and step < (config.FLIGHT_WARN_M if flight else config.STEP_WARN_M) and not name:
            self.last_steps_time = now
            if step < config.STOP_DISTANCE_M and not on_steps:
                return self._g("stop_step_up", "Stop. Steps in front of you. Walk carefully", DANGER, step)
            # on the flight every next step is "in front of you" - one calm instruction, no beep
            return self._g("step_up", "Steps ahead. Walk carefully", CAUTION, step)

        # 2) walking FAST towards something (phone step counter) -> the only "Slow down"
        if self.fast and ahead < config.FAST_OBSTACLE_M and ahead >= self._p("STEER_DISTANCE_M"):
            return self._g("fast_slow", "Walking fast. Slow down", CAUTION, ahead)

        # 3) path ahead is free enough -> keep going. But if something is coming up (within
        #    3 m), work out the open side NOW, while the gap is still in view - up close the
        #    obstacle fills the picture (tested: cupboard -> "Stop. Path blocked" with space on the left)
        if ahead >= self._p("STEER_DISTANCE_M"):
            if ahead < config.PREPLAN_M:
                pre = self._best_heading(heads, ahead) or self._more_open(heads, ahead)
                if pre is not None:
                    self.pre_side = (-1 if pre["deg"] < 0 else 1, now)
            return self._g("keep_going", "Keep going", CLEAR, ahead)

        what = f"{name} ahead" if name else "Obstacle ahead"
        best = self._best_heading(heads, ahead)

        # 4) narrow gap straight through (chair + bed, doorway) - checked before giving up on a side
        if best is None or ahead < config.STOP_DISTANCE_M:
            gap = self._narrow_gap(heads, ahead)
            if gap is not None:
                if gap["deg"] == 0:
                    return self._g("narrow_straight", "Narrow gap. Go straight slowly", CAUTION, ahead)
                side = "left" if gap["deg"] < 0 else "right"
                return self._g(f"narrow_{side}", f"Narrow gap slightly to your {side}. Go slowly", CAUTION, ahead,
                               heading=gap["deg"])

        # 5) no clearly better direction: still give the MORE OPEN side (never a bare "Slow down")
        weak = best is None
        if best is None:
            best = self._more_open(heads, ahead)
        # the open side seen from further away (pre-planned), then: which side of the named object has more room
        if best is None and self.pre_side and now - self.pre_side[1] < config.PRE_SIDE_S:
            d = config.SLIGHT_MAX_DEG + 1
            best = {"deg": d if self.pre_side[0] > 0 else -d, "clear_m": ahead}
            weak = False
        if best is None and name:
            ob = self._obj_ahead(geo, objects)
            if ob is not None and "angle_l" in ob:
                room_l, room_r = ob["angle_l"] + max_deg, max_deg - ob["angle_r"]
                if abs(room_l - room_r) >= config.OBJECT_ROOM_DEG:
                    d = config.SLIGHT_MAX_DEG + 1
                    best = {"deg": -d if room_l > room_r else d, "clear_m": ahead}
                    weak = False
        # the side chosen a few seconds ago (the gap is now out of the camera's view) - as in step3_fix2
        if best is None and self.last_side and now - self.last_side_time < config.SIDE_MEMORY_S:
            open_l, open_r = self._openness(heads)
            mine, other = (open_l, open_r) if self.last_side < 0 else (open_r, open_l)
            if self.mode != "outdoor" or mine >= other - 0.3:
                d = config.SLIGHT_MAX_DEG if self.last_side > 0 else -config.SLIGHT_MAX_DEG
                best = {"deg": d, "clear_m": ahead}
                weak = False
        outdoor_unknown = self.mode == "outdoor" and not name

        if ahead < config.STOP_DISTANCE_M:
            if best is not None and weak:
                # close, and only a little more room on one side = a wall in front (on a landing: the steps turn)
                side = "left" if best["deg"] < 0 else "right"
                if now - self.last_steps_time < config.LANDING_MEMORY_S:
                    return self._g(f"landing_{side}", f"Landing. Turn to your {side}", DANGER, ahead, heading=best["deg"])
                return self._g(f"wall_{side}", f"Wall ahead. Turn to your {side}", DANGER, ahead, heading=best["deg"])
            if best is not None:
                side = "left" if best["deg"] < 0 else "right"
                return self._g(f"stop_turn_{side}", f"Stop. {what}. Move to your {side}", DANGER, ahead,
                               heading=best["deg"])
            turn = self._turn_side(heads)
            if turn is not None:
                side = "left" if turn < 0 else "right"
                if now - self.last_steps_time < config.LANDING_MEMORY_S:
                    return self._g(f"landing_{side}", f"Landing. Turn to your {side}", DANGER, ahead,
                                   heading=-max_deg if turn < 0 else max_deg)
                return self._g(f"wall_{side}", f"Wall ahead. Turn to your {side}", DANGER, ahead,
                               heading=-max_deg if turn < 0 else max_deg)
            if outdoor_unknown and ahead >= config.OUTDOOR_BLOCK_STOP_M:
                return self._quiet(what, ahead)               # outdoors a "blocked" footpath is almost always depth noise
            if on_steps:
                # on a staircase the next steps look like a wall to the depth model (tested on your stairs:
                # "Stop. Path blocked" / "Stop. Steps in front of you" kept swapping) -> it IS the steps
                return self._g("step_up", "Steps ahead. Walk carefully", CAUTION, ahead)
            return self._g("stop", "Stop. Path blocked", DANGER, ahead)

        if best is None:
            turn = self._turn_side(heads)
            if turn is not None:
                side = "left" if turn < 0 else "right"
                return self._g(f"turn_{side}", f"{what}. Move to your {side}", CAUTION, ahead,
                               heading=-max_deg if turn < 0 else max_deg)
            return self._quiet(what, ahead)                   # no direction to give: shown on screen, not spoken

        side = "left" if best["deg"] < 0 else "right"
        if abs(best["deg"]) <= config.SLIGHT_MAX_DEG:
            return self._g(f"slight_{side}", f"{what}. Move slightly to your {side}", CAUTION, ahead,
                           heading=best["deg"])
        return self._g(f"turn_{side}", f"{what}. Move to your {side}", CAUTION, ahead, heading=best["deg"])

    def _quiet(self, what, ahead):
        """Something near but no useful direction: shown on the screen, NOT spoken
        (she asked: only speak an obstacle together with which way to go)."""
        g = self._g("obstacle_quiet", f"{what}", INFO, ahead)
        g["quiet"] = True
        return g

    def _more_open(self, heads, ahead):
        """The side direction that reaches furthest past the obstacle (at least
        MORE_OPEN_BY_M further than straight ahead), preferring small turns and the
        side used last time. None if no direction is better at all."""
        best, best_score = None, -1e9
        for h in heads:
            if h["deg"] == 0 or h["clear_m"] < ahead + config.MORE_OPEN_BY_M:
                continue
            side = -1 if h["deg"] < 0 else 1
            score = h["clear_m"] - abs(h["deg"]) * config.TURN_PENALTY_PER_DEG
            if side == self.last_side:
                score += 0.3
            if score > best_score:
                best, best_score = h, score
        return best

    def _turn_side(self, heads):
        """Wall ahead: which half (left/right) is more open overall? -1 / +1 / None (equal)."""
        open_l, open_r = self._openness(heads)
        if abs(open_l - open_r) < config.TURN_SIDE_MIN_M:
            return None
        return -1 if open_l > open_r else 1

    def _p(self, key):
        """Planner setting for the current mode (outdoor has its own calmer values)."""
        if self.mode == "outdoor" and key in config.PLANNER_OUTDOOR:
            return config.PLANNER_OUTDOOR[key]
        return getattr(config, key)

    @staticmethod
    def _openness(heads):
        """Average free distance on the LEFT and on the RIGHT half of the view.
        (Outdoors: a building on one side, open space on the other -> choose the
        open side, not just whichever single direction happens to look longest.)"""
        cap = config.OPENNESS_CAP_M
        left = [min(h["clear_m"], cap) for h in heads if h["deg"] < 0]
        right = [min(h["clear_m"], cap) for h in heads if h["deg"] > 0]
        return (sum(left) / len(left) if left else 0.0, sum(right) / len(right) if right else 0.0)

    def _best_heading(self, heads, ahead):
        """Most open direction, preferring small turns and the side used last time."""
        need = max(ahead + self._p("BETTER_BY_M"), config.MIN_FREE_M)
        open_l, open_r = self._openness(heads)
        w = self._p("OPENNESS_WEIGHT")
        best, best_score = None, -1e9
        for h in heads:
            if h["deg"] == 0 or h["clear_m"] < need:
                continue
            side = -1 if h["deg"] < 0 else 1
            score = h["clear_m"] - abs(h["deg"]) * config.TURN_PENALTY_PER_DEG
            score += w * ((open_l - open_r) if side < 0 else (open_r - open_l))
            if side == self.last_side:
                score += self._p("SIDE_STICKINESS_M")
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
    def _obj_ahead(geo, objects):
        """The YOLO object blocking the path (or None)."""
        xy = geo.get("path_nearest_xy")
        if not xy:
            return None
        for o in objects:
            x1, y1, x2, y2 = o["box"]
            if x1 <= xy[0] <= x2 and y1 <= xy[1] <= y2:
                return o
        return None

    @classmethod
    def _name_ahead(cls, geo, objects):
        """Name of what's blocking the path, if YOLO knows it."""
        o = cls._obj_ahead(geo, objects)
        return o["label"].capitalize() if o is not None else None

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
        if entering_danger and g.get("confirm_danger"):
            entering_danger = False          # handled below like any other change (needs confirming)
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
            need = self._p("CONFIRM_FRAMES")
            if g.get("confirm_danger"):
                need = 2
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
