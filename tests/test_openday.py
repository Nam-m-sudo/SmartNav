"""
Open Day final - the test cases agreed before building (Part 8 step 9).
    python tests\\test_openday.py
Fake depth "headings" (free distance per walking direction) and fake YOLO objects
are fed to the real planner + awareness code, several frames each (like the phone).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import config                                   # noqa: E402
from awareness import Awareness, DANGER, CAUTION  # noqa: E402
from planner import Planner                     # noqa: E402

fails = 0
DEGS = config.HEADINGS_DEG_LANDSCAPE            # wide lens: -30 .. +30


def check(ok, name, got):
    global fails
    print(("PASS " if ok else "FAIL ") + f"{name}  ->  '{got}'")
    fails += 0 if ok else 1


def geo(clear, narrow=None, **kw):
    """clear = {deg: free metres}; missing directions are free (6 m)."""
    heads = [{"deg": d, "clear_m": clear.get(d, 6.0), "narrow_m": (narrow or {}).get(d, clear.get(d, 6.0))}
             for d in DEGS]
    g = {"headings": heads, "path_nearest_m": clear.get(0), "path_nearest_xy": [0.5, 0.6] if 0 in clear else None,
         "drop_nearest_m": None, "drop_depth_m": None, "step_up_m": None, "center_flat": False,
         "wall_left_m": None, "wall_right_m": None}
    g.update(kw)
    return g


def plan(g, mode="indoor", frames=5, objects=None, fast=False, steps_ago=None):
    p = Planner()
    p.mode = mode
    p.fast = fast
    if steps_ago is not None:
        import time
        p.last_steps_time = time.time() - steps_ago
    out = None
    for _ in range(frames):
        out = p.update(g, objects or [], [])
    return out["say"]


def obj(i, cls, d, l, r, label=None):
    return {"id": i, "cls": cls, "label": label or config.SPEAK_NAMES.get(cls, cls), "dist_eff": d,
            "angle_l": l, "angle_r": r, "visible": True, "priority": config.NAV_CLASSES.get(cls, 1),
            "box": [0.4, 0.3, 0.6, 0.9]}


def aware(frames, geo_=None, guidance=None, mode="outdoor"):
    """frames: list of object lists (3 per second). Returns (last guidance, all says, notices)."""
    a = Awareness()
    says, notes, g = [], [], None
    for k, objs in enumerate(frames):
        g, n = a.update(objs, geo_, guidance, mode, None, now=1000 + k / 3)
        says.append(g["say"] if g else None)
        if n:
            notes.append(n["say"])
    return g, says, notes


KEEP = {"command": "keep_going", "say": "Keep going", "urgency": 0, "heading_deg": 0, "ahead_m": 6}

print("--- INDOOR ---")
s = plan(geo({0: 1.2, -10: 1.25, 10: 1.3, -20: 1.3, -30: 1.3, 20: 3.0, 30: 4.0}))
check("Move slightly to your right" in s or "Move to your right" in s, "I1 chair 1.2 m ahead, space on the right", s)
s = plan(geo({d: 1.1 for d in DEGS}, narrow={0: 3.0}))
check(s == "Narrow gap. Go straight slowly", "I2 chair left + bed right, gap in the middle", s)
s = plan(geo({0: 2.5, -10: 2.6, 10: 2.6}))
check(s == "Keep going", "I3 obstacle 2.5 m away (not near yet)", s)
s = plan(geo({0: 2.5, -10: 2.6, 10: 2.6}), fast=True)
check(s == "Walking fast. Slow down", "I4 walking fast, obstacle 2.5 m", s)
s = plan(geo({0: 0.8, -10: 0.95, -20: 1.0, -30: 1.05, 10: 0.8, 20: 0.8, 30: 0.8}))
check(s == "Wall ahead. Turn to your left", "I5 wall ahead, left more open", s)
s = plan(geo({0: 0.8, 10: 0.95, 20: 1.0, 30: 1.05, -10: 0.8, -20: 0.8, -30: 0.8}), steps_ago=3)
check(s == "Landing. Turn to your right", "I6 landing (steps 3 s ago), right more open", s)
s = plan(geo({0: 1.6}, step_up_m=1.6))
check(s == "Steps ahead. Walk carefully", "I7 steps up ahead", s)
s = plan(geo({0: 0.6, -10: 0.6, 10: 0.6}, stairs_up_m=0.6))
check("Steps" in s, "I7b a flight of stairs rising right ahead (slope) -> steps, not 'Path blocked'", s)
# I10 (cupboard test video): open space on the LEFT seen from 2.5 m; up close the cupboard fills the view
p10 = Planner(); p10.mode = "indoor"
for _ in range(3):
    p10.update(geo({0: 2.5, 10: 2.5, 20: 2.5, 30: 2.6, -10: 2.6, -20: 4.0, -30: 5.0}), [], [])
for _ in range(4):
    out10 = p10.update(geo({d: 0.8 for d in DEGS}), [], [])
check("left" in out10["say"] and "Path blocked" not in out10["say"], "I10 cupboard: gap on the left seen earlier -> left, not 'Path blocked'", out10["say"])
s = plan(geo({d: 0.7 for d in DEGS}), steps_ago=3)
check(s == "Steps ahead. Walk carefully", "I7c ON the stairs, next steps look like a wall -> calm steps, not 'Stop. Path blocked'", s)
s = plan(geo({d: 0.7 for d in DEGS}))
check(s == "Stop. Path blocked", "I8 nothing open anywhere", s)
says = [plan(geo({0: x, -10: x + 0.05, 10: x + 0.05, -20: x + 0.1, 20: x + 0.12, -30: x + 0.2, 30: x + 0.25}))
        for x in (0.95, 1.1, 1.3, 1.45)]
check(not any("Slow down" in x for x in says), "I9 obstacles 1-1.5 m, sides only a bit better: never a bare 'Slow down'",
      " | ".join(says))

# I11 stairs model (no question): stairs ahead / on the left
st_a = {"deg": 2, "dist_m": 3.0, "near": False, "dir": None, "side": "ahead", "box": [.3, .4, .7, .9], "conf": 0.5}
st_l = dict(st_a, deg=-22, side="on your left")
for st, want in ((st_a, "Steps ahead. Walk carefully"), (st_l, "Steps on your left. Walk carefully")):
    a11 = Awareness()
    for k in range(4):
        g11, n11 = a11.update([], None, KEEP, "indoor", [st] if k % 2 == 0 else None, now=4000 + k / 3)
    check(g11 and g11["say"] == want and n11 is None, f"I11 stairs model sees stairs {st['side']} (no question)", g11 and g11["say"])

print("--- OUTDOOR, calm road ---")
s = plan(geo({0: 3.0, -10: 3.1, 10: 3.2}), mode="outdoor")
check(s == "Keep going", "C1 depth 'something' 3 m ahead on a footpath -> no 'Obstacle ahead, 3 metres'", s)
g_left_wall = geo({-20: 2.0, -30: 2.0})
g, says, _ = aware([[obj(1, "car", 5.0 - 0.3 * k, -6, 10)] for k in range(5)], g_left_wall, KEEP)
check(g and "Car ahead" in g["say"] and "right" in g["say"] and g["urgency"] < DANGER,
      "C2 parked car in your path ~5 m, space on the right", g and g["say"])
g, says, _ = aware([[obj(1, "car", 1.8, -8, 12)] for k in range(4)], g_left_wall, KEEP)
check(g and g["say"].startswith("Car in front of you. Move to your") and g["urgency"] < DANGER,
      "C3 parked car within 2 m -> move to the open side, no Stop", g and g["say"])
g, says, _ = aware([[obj(1, "car", 4.5 - 1.0 * k, -5, 8)] for k in range(3)], None, KEEP)
check(g and g["say"] == "Stop. Moving vehicle in front of you" and g["urgency"] == DANGER,
      "C4 car coming at you, in your path, within 3 m", g and g["say"])
g, says, _ = aware([[obj(1, "car", 2.5, 30 - 6 * k, 50 - 6 * k)] for k in range(5)], None, KEEP)
check(g and g["say"] == "Stop. Moving vehicle in front of you", "C5 moving car HALF into your path, 2.5 m", g and g["say"])
g, says, _ = aware([[obj(1, "car", 5.0 - 1.0 * k, -45, -28)] for k in range(4)], None, KEEP)
check(g is None or g["say"] == "Keep going", "C6 car driving past clearly beside you -> nothing", g and g["say"])

g, says, _ = aware([[obj(1, "car", 2.0 + 0.6 * k, 10, 26)] for k in range(10)], None, KEEP)   # (first second: speed not known yet)
check(g is None or "Car" not in g["say"], "C7 car driving AWAY in front of you -> no 'Move'", g and g["say"])

print("--- OUTDOOR, busy road / crowd ---")
crowd = [[obj(1, "person", 1.4, -45, -32), obj(2, "person", 1.1, 30, 42), obj(3, "person", 2.0, -40, -30),
          obj(4, "person", 1.6, 34, 46), obj(5, "person", 2.2, 26, 36)] for k in range(6)]
g, says, _ = aware(crowd, None, KEEP)
check(not any(x and ("Person" in x or "Obstacle" in x) for x in says), "B1 crowd around you, nobody in front", says[-1])
g, says, _ = aware([[obj(1, "person", 2.1, -4, 4)] for k in range(6)], None, KEEP)
notes = [x for x in says if x and x.startswith("Person coming nearby")]
check(len(set(notes)) == 1 and not any(x and "Stop" in x for x in says), "B2 person in front 2 m -> said once", notes)
g, says, _ = aware([[obj(1, "person", 1.0, -3, 5)] for k in range(3)], {"wall_left_m": None, "wall_right_m": 0.3}, KEEP)
check(g and g["say"] == "Person close. Move to your left", "B3 person 1 m in front, wall on the right", g and g["say"])
g, says, _ = aware([[obj(1, "motorcycle", 1.5, -30 + 10 * k, -15 + 10 * k)] for k in range(4)], None, KEEP)
check(g and g["say"] == "Stop. Moving vehicle in front of you" and g["urgency"] == DANGER,
      "B4 bike cutting across in front, 1.5 m", g and g["say"])
g, _, notes = aware([[obj(10 + k, "car", 9.0, 30, 40)] for k in range(12)], None, KEEP)
check(len(notes) == 1 and "Busy road" in notes[0], "B5 many vehicles -> 'Busy road' once", notes)
stop_person = {"command": "stop_turn_left", "say": "Stop. Person ahead. Move to your left", "urgency": 3,
               "heading_deg": -20, "ahead_m": 0.8}
g, says, _ = aware([[obj(1, "person", 2.0, -4, 4)] for k in range(3)], None, stop_person)
check(not any(x and "Stop" in x for x in says), "B6 planner's 'Stop. Person ahead' is replaced (never Stop for people)", says)

print(f"\n{fails} FAILED" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
