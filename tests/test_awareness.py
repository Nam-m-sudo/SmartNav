"""
(Updated for the Open Day final rules - see also tests/test_openday.py.)
Checks the Part 8 step 5 awareness rules without a camera:
    python tests\\test_awareness.py
Fake YOLO objects are moved frame by frame (3 frames per second, like the phone).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
from awareness import Awareness, DANGER, CAUTION   # noqa: E402

fails = 0


def check(ok, msg):
    global fails
    print(("PASS " if ok else "FAIL ") + msg)
    fails += 0 if ok else 1


def obj(i, cls, d, l, r, visible=True):
    return {"id": i, "cls": cls, "label": cls, "dist_eff": d, "angle_l": l, "angle_r": r,
            "visible": visible, "priority": 3, "box": [0.4, 0.3, 0.6, 0.9]}


def run(frames, mode="outdoor", guidance=None, stairs=None):
    a = Awareness()
    out, notes = [], []
    for k, objs in enumerate(frames):
        g, n = a.update(objs, None, guidance, mode, stairs[k] if stairs else None, now=1000 + k / 3)
        out.append(g)
        notes.append(n)
    return out, notes, a


# 1) a car crossing in front, 3 m away (moves 8 deg per frame = 24 deg/s), a parked car stays still
frames = [[obj(1, "car", 3.0, -38 + 8 * k, -23 + 8 * k), obj(2, "car", 9.0, 25, 32)] for k in range(6)]
out, _, _ = run(frames)
check(out[-1] and out[-1]["say"] == "Stop. Moving vehicle in front of you" and out[-1]["urgency"] == DANGER,
      f"car crossing 3 m in front -> '{out[-1] and out[-1]['say']}'")

# 2) the phone turns (everything slides the same way) - a parked car in front must NOT be 'crossing'
frames = [[obj(1, "car", 6.0, -8 + 6 * k, 6 + 6 * k), obj(2, "person", 7.0, 20 + 6 * k, 24 + 6 * k),
           obj(3, "car", 9.0, -30 + 6 * k, -24 + 6 * k)] for k in range(6)]
out, _, _ = run(frames)
check(not (out[-1] and "crossing" in out[-1]["say"].lower()) and not (out[-1] and "moving" in out[-1]["say"].lower()),
      f"phone turning, parked car -> no 'crossing' ({out[-1] and out[-1]['say']})")

# 3) a vehicle coming straight at you from 8 m (3 m/s)
frames = [[obj(1, "motorcycle", 8.0 - 1.0 * k, 3, 9)] for k in range(6)]
out, _, _ = run(frames)
check(out[-1] and out[-1]["say"] == "Stop. Moving vehicle in front of you",
      f"bike coming from slightly right -> '{out[-1] and out[-1]['say']}'")

# 4) a car driving past BESIDE you (coming closer, not in your path) -> side warning, not Stop
frames = [[obj(1, "car", 5.0 - 1.0 * k, -40, -24)] for k in range(4)]
out, _, _ = run(frames)
check(out[-1] is None, f"car driving past on the left (not in your path) -> quiet ({out[-1] and out[-1]['say']})")

# 4b) a PARKED bike beside the path -> nothing to say (it is not in the way)
frames = [[obj(1, "motorcycle", 2.0, -40, -26)] for k in range(5)]
out, _, _ = run(frames)
check(out[-1] is None, f"parked bike beside the path -> quiet ({out[-1] and out[-1]['say']})")

# 4c) a PARKED truck in your path 5 m ahead, open space -> early "Move ... left/right", NOT Stop
frames = [[obj(1, "truck", 5.0 - 0.3 * k, -6, 10)] for k in range(5)]
out, _, _ = run(frames, guidance={"command": "keep_going", "say": "Keep going", "urgency": 0, "heading_deg": 0})
check(out[-1] and out[-1]["urgency"] == CAUTION and "Move" in out[-1]["say"] and "left" in out[-1]["say"],
      f"parked truck ahead, space on the left -> '{out[-1] and out[-1]['say']}'")

# 4d) two parked bikes, one each side, gap in the middle -> narrow gap
frames = [[obj(1, "motorcycle", 3.0, -25, -6), obj(2, "motorcycle", 3.2, 7, 22)] for k in range(4)]
out, _, _ = run(frames, guidance={"command": "keep_going", "say": "Keep going", "urgency": 0, "heading_deg": 0})
check(out[-1] and out[-1]["say"] == "Narrow gap. Go straight slowly", f"gap between two bikes -> '{out[-1] and out[-1]['say']}'")

# 5) person very close to the side
frames = [[obj(1, "person", 1.0, 14, 24)] for k in range(3)]
out, _, _ = run(frames, mode="indoor")
check(out[-1] and out[-1]["say"] == "Person close. Move to your left",
      f"person 1 m to the right -> '{out[-1] and out[-1]['say']}'")

# 5b) person right in front, wall close on your left -> move to the open right side
a5 = Awareness()
geo_wall_l = {"wall_left_m": 0.3, "wall_right_m": None, "headings": None}
for k in range(3):
    g, _ = a5.update([obj(1, "person", 1.0, -4, 4)], geo_wall_l, None, "indoor", now=500 + k / 3)
check(g and g["say"] == "Person close. Move to your right", f"person in front, wall on the left -> '{g and g['say']}'")

# 5c) person in front on narrow stairs (walls both sides) -> stop and wait
a6 = Awareness()
for k in range(3):
    g, _ = a6.update([obj(1, "person", 1.0, -4, 4)], {"wall_left_m": 0.3, "wall_right_m": 0.35}, None, "indoor",
                     now=600 + k / 3)
check(g and g["say"] == "Person close. Wait", f"person in front, walls both sides -> '{g and g['say']}'")

# 6) busy road: 7 different vehicles within a few seconds -> one notice
frames = [[obj(10 + k, "car", 10.0, 30, 40)] for k in range(8)]
_, notes, _ = run(frames)
busy = [n for n in notes if n]
check(len(busy) == 1 and "Busy road" in busy[0]["say"], "many vehicles -> 'Busy road' said once")

# 7) stairs WITH the up/down question (STAIRS_ASK = True; the Open Day default is False)
import config as _cfg
_cfg.STAIRS_ASK = True
# 7) stairs: asked once, then guided after the answer 'down'
st_left = {"deg": -20, "dist_m": 3.0, "near": False, "dir": None, "side": "on your left", "box": [0, .4, .3, 1]}
st_near = dict(st_left, deg=0, dist_m=1.0, near=True, side="ahead")
a = Awareness()
seq = [[st_left], None, [st_left], None, None, [st_left], None, [st_near], None, [st_near], None]
says, notices = [], []
for k, run_ in enumerate(seq):
    g, n = a.update([], None, None, "indoor", run_, now=2000 + k / 3)
    if n:
        notices.append(n)
        a.set_stairs_choice("down", now=2000 + k / 3)
    says.append(g["say"] if g else None)
check(len(notices) == 1 and "up or down" in notices[0]["say"], "new stairs -> asks 'up or down' once")
check(any(s and s.startswith("Stairs on your left") for s in says), "after 'down': 'Stairs on your left. Move to your left'")
check(any(s and s.startswith("Stop. Stairs going down start here") for s in says), "at the stairs: 'Stop. Stairs going down start here...'")
check(says[-1] and says[-1].startswith("On the stairs"), "then calm: 'On the stairs ... go down slowly'")

# 7b) on the stairs with a wall right beside you on the left -> keep to the right
for k in range(3):                                   # a wall must be seen in 3 frames before it is mentioned
    g, _ = a.update([], {"wall_left_m": 0.3, "wall_right_m": 1.2}, None, "indoor", [st_near], now=2000 + (len(seq) + k) / 3)
check(g and "Wall on your left. Keep to your right" in g["say"], f"on the stairs, wall on the left -> '{g and g['say']}'")
# 7c) a person on the stairs ahead-right -> person warning with side, wins over the calm stairs line
g, _ = a.update([obj(9, "person", 1.0, 12, 22)], {"wall_left_m": 1.0, "wall_right_m": 1.0}, None, "indoor",
                [st_near], now=2000 + (len(seq) + 3) / 3)
# (the wall on the LEFT is still there, so it can't say "keep to your left": it says walk slowly)
check(g and g["say"] == "Person close. Move to your right", f"person on the stairs, wall on the free side -> '{g and g['say']}'")

# 8) at the top of the stairs the planner sees a clear flat path -> "off the stairs", calm mode ends
keep = {"command": "keep_going", "say": "Keep going", "urgency": 0, "heading_deg": 0}
notes2, last = [], None
for k in range(10):
    last, n = a.update([], None, keep, "indoor", None, now=2013 + k / 3)
    if n:
        notes2.append(n["say"])
check(any("off the stairs" in x for x in notes2) and last and last["say"] == "Keep going",
      f"flat floor at the top -> 'Flat floor now. You are off the stairs', then normal guidance ({notes2})")

# 9) before the answer, the planner's 'Obstacle ahead' inside the stairs box is called "Stairs ahead"
b2 = Awareness()
geo = {"path_nearest_xy": [0.5, 0.7], "headings": None}
st = {"deg": 0, "dist_m": 1.8, "near": False, "dir": "up", "side": "ahead", "box": [0.3, 0.4, 0.9, 0.85], "conf": 0.3}
slow = {"command": "slow", "say": "Obstacle ahead, 1.8 metres. Slow down", "urgency": 2, "heading_deg": 0}
g, _ = b2.update([], geo, slow, "indoor", [st], now=3000)
check(g["say"] == "Stairs ahead, 1.8 metres. Slow down", f"steps seen by depth inside the stairs box -> '{g['say']}'")

print(f"\n{fails} FAILED" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
