"""
Turning the depth map into "where is the floor, and what sticks up from it".

Analogy: imagine the depth map as millions of tiny dots floating in 3-D space
in front of you. Most dots in the lower part of the picture lie on one flat
surface - the floor. We find that flat surface (RANSAC plane fitting), then
anything that rises more than ~12 cm above it, inside your walking range, is
an obstacle - whether YOLO knows its name or not (wall, wardrobe, desk leg,
bottle on the floor, mattress roll...).

Camera coordinates used here:  X = right, Y = down, Z = forward (metres).
"""

import math

import numpy as np

import config

_rng = np.random.default_rng(0)


class FloorTracker:
    """
    Remembers the floor between frames (the floor doesn't jump around) and the
    SCALE correction for the depth model.

    Scale: the depth model's distances on a phone camera are all off by one
    common factor. We know the phone is held PHONE_HEIGHT_M above the floor, so
    if the model "sees" the floor 2.2 m below the camera, every distance is
    multiplied by 1.3 / 2.2. The floor is our ruler.
    """

    def __init__(self, mode="indoor"):
        self.mode = mode
        self.reset()

    def reset(self):
        self.normal = None       # unit vector pointing UP from the floor
        self.scale = None        # multiply raw depth by this to get real metres
        self.height = None       # camera height above the floor (real metres)
        self.found_last = False

    def update(self, normal, d_raw):
        """normal/d_raw from this frame's plane fit (None if no floor seen).
        Returns (normal, scale, camera_height_m) to use for this frame."""
        manual = config.DEPTH_SCALE.get(self.mode, 1.0)
        if normal is None:
            self.found_last = False
            n = self.normal if self.normal is not None else np.array([0.0, -1.0, 0.0])
            s = self.scale if self.scale is not None else manual
            hgt = self.height if self.height is not None else config.PHONE_HEIGHT_M
            return n, s, hgt

        self.found_last = True
        if config.AUTO_SCALE_FROM_FLOOR:
            lo, hi = config.SCALE_LIMITS[self.mode]
            s_new = config.PHONE_HEIGHT_M / d_raw
            if not lo <= s_new <= hi:
                # impossible correction -> this flat surface is NOT the floor
                # (desk top, bed, table seen from close up). Ignore it.
                return self.update(None, None)
        else:
            s_new = manual
        # outdoors the rough ground makes each frame's floor fit wobble by +-5 deg -> follow it more slowly
        a = config.FLOOR_SMOOTHING_OUTDOOR if self.mode == "outdoor" else config.FLOOR_SMOOTHING
        if self.normal is None:
            self.normal, self.scale = normal, s_new
        else:
            n = a * normal + (1 - a) * self.normal
            self.normal = n / np.linalg.norm(n)
            b = config.SCALE_SMOOTHING
            self.scale = b * s_new + (1 - b) * self.scale
        self.height = d_raw * self.scale
        return self.normal, self.scale, self.height


_fov_long_deg = config.CAMERA_FOV_LONG_DEG


def set_fov(deg):
    """Field of view (long side) of the camera that took the current frame."""
    global _fov_long_deg
    _fov_long_deg = float(deg or config.CAMERA_FOV_LONG_DEG)


def get_fov():
    return _fov_long_deg


def focal_px(depth_shape):
    """Approximate focal length (pixels) from the camera's field of view."""
    long_side = max(depth_shape)
    return (long_side / 2) / math.tan(math.radians(_fov_long_deg) / 2)


def backproject(depth, step):
    """Depth map -> 3-D points (every `step` pixels). Returns X, Y, Z, rows, cols."""
    h, w = depth.shape
    f = focal_px(depth.shape)
    rows, cols = np.mgrid[step // 2:h:step, step // 2:w:step]
    z = depth[rows, cols]
    x = (cols - w / 2) / f * z
    y = (rows - h / 2) / f * z
    return x, y, z, rows, cols


def fit_floor(x, y, z, rows, h):
    """RANSAC: find the biggest flat, roughly-horizontal surface in the lower image."""
    sel = (rows > h * (1 - config.FLOOR_SEARCH_FRACTION)) & (z > 0.3) & (z < config.FLOOR_MAX_RANGE_M)
    pts = np.stack([x[sel], y[sel], z[sel]], axis=1)
    if len(pts) < config.FLOOR_MIN_POINTS:
        return None, None, 0.0
    up = np.array([0.0, -1.0, 0.0])
    max_tilt = math.cos(math.radians(config.FLOOR_MAX_TILT_DEG))
    best_inliers, best = None, (None, None)
    for _ in range(config.FLOOR_RANSAC_ITERS):
        p = pts[_rng.choice(len(pts), 3, replace=False)]
        n = np.cross(p[1] - p[0], p[2] - p[0])
        norm = np.linalg.norm(n)
        if norm < 1e-6:
            continue
        n /= norm
        if n @ up < 0:
            n = -n
        if n @ up < max_tilt:          # too steep to be a floor (that's a wall)
            continue
        d = -n @ p[0]
        if d <= 0.3:                   # floor must be well below the camera
            continue
        inl = np.abs(pts @ n + d) < config.FLOOR_INLIER_M
        if best_inliers is None or inl.sum() > best_inliers.sum():
            best_inliers, best = inl, (n, d)
    if best_inliers is None:
        return None, None, 0.0
    frac = best_inliers.sum() / len(pts)
    if frac < config.FLOOR_MIN_INLIER_FRACTION:
        return None, None, frac
    # refine with all inliers (least squares via SVD)
    q = pts[best_inliers]
    c = q.mean(axis=0)
    n = np.linalg.svd(q - c)[2][-1]
    if n @ up < 0:
        n = -n
    return n, float(-n @ c), frac


def ground_profile(fwd, side, height):
    """Height of the GROUND at every forward distance (outdoor slopes).

    Analogy: walking up a ramp, you don't call the ramp a wall - you feel the
    ground rise gently under your feet. We walk outwards from the phone in
    25 cm steps: in each step the ground may rise or fall only a little
    (a slope up to ~GROUND_MAX_SLOPE_DEG). Points that fit that gentle change
    are ground; anything jumping up sharply (a kerb, a step, a pole, a car)
    is NOT followed - it stays an obstacle. A sharp drop (stairs down) is not
    followed either, so drop-offs are still found.
    Returns an array (same shape as fwd) with the ground height under each point."""
    b = config.GROUND_BIN_M
    nb = int(config.OBSTACLE_RANGE_M / b) + 2
    idx = np.clip((fwd / b).astype(int), 0, nb - 1)
    lane = np.abs(side) < config.GROUND_LANE_HALF_M
    max_step = b * math.tan(math.radians(config.GROUND_MAX_SLOPE_DEG)) + config.GROUND_NOISE_M
    prof = np.zeros(nb)
    g = 0.0                                  # the fitted floor near your feet = height 0
    misses = 0
    for k in range(nb):
        if k * b < config.GROUND_START_M:    # very close: trust the fitted floor
            prof[k] = 0.0
            continue
        sel = lane & (idx == k)
        hs = height[sel]
        win = max_step * (1 + 0.5 * misses)    # a bit wider after a gap (slope continued behind something)
        cand = hs[(hs > g - win) & (hs < g + win)]
        if cand.size >= config.GROUND_MIN_POINTS:
            g = float(np.percentile(cand, 40))
            misses = 0
        else:
            misses = min(misses + 1, 1)      # nothing like ground here (an obstacle hides it): keep the last height
        prof[k] = g
    return prof[idx]


def analyze(depth, floor_tracker):
    """
    Returns a dict with:
      floor_found, camera_height_m, camera_pitch_deg, scale (raw depth -> metres),
      path_nearest_m      - nearest obstacle inside your walking corridor
      path_nearest_xy     - where it is in the depth map (normalised x, y)
      headings            - free distance for each walking direction (left -> right)
      drop_nearest_m      - nearest drop-off (stairs down / step) ahead
      obstacle_mask       - boolean image: True where something sticks up
      floor_mask          - boolean image: True on the floor
    """
    h, w = depth.shape
    step = config.GEOMETRY_STEP
    x, y, z, rows, cols = backproject(depth, step)
    n_fit, d_raw, frac = fit_floor(x, y, z, rows, h)
    n, scale, d = floor_tracker.update(n_fit, d_raw)
    # from here on everything is in REAL metres
    x, y, z = x * scale, y * scale, z * scale

    height = x * n[0] + y * n[1] + z * n[2] + d          # metres above the floor
    # horizontal position on the floor plane: forward distance and sideways offset
    forward_axis = np.array([0.0, 0.0, 1.0]) - n * n[2]
    forward_axis /= np.linalg.norm(forward_axis)
    side_axis = np.cross(n, forward_axis)                 # points to the right... or left
    if side_axis[0] < 0:
        side_axis = -side_axis
    fwd = x * forward_axis[0] + y * forward_axis[1] + z * forward_axis[2]
    side = x * side_axis[0] + y * side_axis[1] + z * side_axis[2]

    # OUTDOORS the ground is not one flat plane (ramps, driveway slopes, the
    # camber of a road, and the depth model bending far ground upwards). Measured
    # the height of the ground itself at every distance ahead and measure
    # "how high above the ground RIGHT THERE" instead of above one flat floor.
    ground = None
    if floor_tracker.mode == "outdoor" and config.GROUND_FOLLOW_OUTDOOR and floor_tracker.found_last:
        ground = ground_profile(fwd, side, height)
        height = height - ground

    # anything sticking up 12 cm+ (used for the STEP check, indoors and outdoors)
    low_obstacle = ((height > config.OBSTACLE_MIN_HEIGHT_M) & (height < config.OBSTACLE_MAX_HEIGHT_M)
                    & (fwd > 0.1) & (fwd < config.OBSTACLE_RANGE_M))
    # what BLOCKS walking: indoors the same; outdoors only knee-high things count
    # (mud ridges, ruts and broken paving are walked over, not around)
    outdoor = floor_tracker.mode == "outdoor"
    min_pts = config.MIN_OBSTACLE_POINTS_OUTDOOR if outdoor else config.MIN_OBSTACLE_POINTS
    if outdoor:
        obstacle = low_obstacle & (height > config.OBSTACLE_MIN_HEIGHT_OUTDOOR_M)
    else:
        obstacle = low_obstacle
    floor = np.abs(height) < config.FLOOR_INLIER_M * 2

    # nearest obstacle in the corridor straight ahead (your body width + margin)
    in_path = obstacle & (np.abs(side) < config.PATH_HALF_WIDTH_M)
    path_nearest, path_xy = None, None
    if in_path.sum() >= min_pts:
        vals = fwd[in_path]
        path_nearest = float(np.percentile(vals, 5))
        i = np.argmin(np.abs(np.where(in_path, fwd, 1e9) - path_nearest))
        r, c = np.unravel_index(i, fwd.shape)
        path_xy = [round(float(cols[r, c]) / w, 3), round(float(rows[r, c]) / h, 3)]

    # DROP-OFFS (stairs going down, a step, a hole): surface clearly BELOW the
    # floor, close ahead, spread ACROSS your walking width. Shiny tiles reflect
    # people/furniture and look like small "holes" - a real stair edge instead
    # runs across the whole corridor, so we require wide coverage.
    drop_nearest = None
    drop_depth = None
    step_up = None
    corridor = np.abs(side) < config.PATH_HALF_WIDTH_M + 0.1
    bins = np.linspace(-(config.PATH_HALF_WIDTH_M + 0.1), config.PATH_HALF_WIDTH_M + 0.1, 7)

    def coverage(mask):
        return len(set(np.digitize(side[mask], bins).tolist()) & set(range(1, 7)))

    if floor_tracker.found_last:
        drop = (height < -config.DROP_MIN_DEPTH_M) & (fwd > 0.2) & (fwd < config.DROP_RANGE_M) & corridor
        if drop.sum() >= config.MIN_DROP_POINTS and coverage(drop) >= config.DROP_MIN_COVERAGE:
            d0 = float(np.percentile(fwd[drop], 10))
            # real stairs: the floor does NOT continue at the same level beyond the
            # edge. If plenty of floor is seen further on, it was a reflection.
            # (only look just past the edge: a far landing at floor level is normal)
            floor_beyond = ((np.abs(height) < config.FLOOR_INLIER_M * 2) & corridor
                            & (fwd > d0 + 0.3) & (fwd < d0 + config.DROP_BEYOND_CHECK_M))
            # real stairs are a SHARP edge: level floor just before, clearly lower
            # just after. The depth model sometimes bends far floor gently
            # downward - that is NOT a step.
            before = corridor & (fwd > d0 - 0.6) & (fwd < d0 - 0.1) & (height > -0.5) & (height < 0.1)
            after = drop & (fwd < d0 + 0.5)
            sharp = (before.sum() >= 5 and after.sum() >= 5 and
                     np.median(height[before]) > -0.08 and
                     np.median(height[before]) - np.median(height[after]) > config.DROP_MIN_DEPTH_M)
            if floor_beyond.sum() < 0.5 * drop.sum() and sharp:
                drop_nearest = d0
                drop_depth = float(-np.median(height[drop]))      # how far below the floor

        # STEPS UP: the nearest thing in the corridor is LOW (a step), and spans
        # the whole width (a wall or chair is tall / narrow)
        near_obs = low_obstacle & corridor
        if near_obs.sum() >= config.MIN_OBSTACLE_POINTS:
            f0 = np.percentile(fwd[near_obs], 5)
            band = near_obs & (fwd < f0 + 0.25)
            if (band.sum() >= config.MIN_OBSTACLE_POINTS and np.percentile(height[band], 90) < config.STEP_MAX_HEIGHT_M
                    and np.median(height[band]) >= config.STEP_MIN_HEIGHT_M.get(floor_tracker.mode, 0.12)
                    and coverage(band) >= config.DROP_MIN_COVERAGE):
                step_up = float(f0)
                if ground is not None:
                    # outdoors a real step / kerb is a SHARP edge: flat ground just
                    # before it. (Broken paving, drains and gentle bumps are not steps.)
                    before = corridor & (fwd > f0 - 0.5) & (fwd < f0 - 0.05)
                    if before.sum() < 5 or abs(float(np.median(height[before]))) > 0.05:
                        step_up = None

    # HEADINGS (used by the planner): for each possible walking direction,
    # how far could a 70 cm-wide body walk before touching an obstacle?
    # Directions are limited to what the camera can see (portrait phone sees
    # only about +-19 degrees to each side).
    headings = []
    # a wide view (landscape, or the 0.5x lens) can check wider directions
    half_view = math.degrees(math.atan((w / 2) / focal_px(depth.shape)))
    heading_set = config.HEADINGS_DEG_LANDSCAPE if half_view >= 31 else config.HEADINGS_DEG
    for deg in heading_set:
        a = math.radians(deg)
        f2 = fwd * math.cos(a) + side * math.sin(a)       # distance along that direction
        s2 = side * math.cos(a) - fwd * math.sin(a)       # sideways offset from it
        m = obstacle & (np.abs(s2) < config.PATH_HALF_WIDTH_M) & (f2 > 0.1)
        clear = float(np.percentile(f2[m], 5)) if m.sum() >= min_pts else config.OBSTACLE_RANGE_M
        # same direction, but a SLIM corridor (squeezing through a narrow gap)
        mn = obstacle & (np.abs(s2) < config.NARROW_HALF_WIDTH_M) & (f2 > 0.1)
        narrow = float(np.percentile(f2[mn], 5)) if mn.sum() >= min_pts else config.OBSTACLE_RANGE_M
        headings.append({"deg": deg, "clear_m": round(clear, 2), "narrow_m": round(narrow, 2)})

    # A FLIGHT OF STAIRS going up (Open Day final, no stairs model): straight ahead the
    # lowest surface rises steadily with distance, like a ramp of 17-45 degrees. A wall
    # rises all at once (no slope), flat floor / ramps rise much less.
    stairs_up, stairs_slope = None, None
    corr = (np.abs(side) < config.PATH_HALF_WIDTH_M + 0.15) & (fwd > 0.3) & (fwd < config.STAIRS_SLOPE_RANGE_M) & \
        (height > -0.3) & (height < 2.2)
    if corr.sum() >= 40 and floor_tracker.found_last:          # needs the real floor as the reference
        fs, hs, ss = fwd[corr], height[corr], side[corr]
        bins = np.arange(0.3, config.STAIRS_SLOPE_RANGE_M + 0.01, 0.2)
        F, H = [], []
        for lo in bins[:-1]:
            m = (fs >= lo) & (fs < lo + 0.2)
            if m.sum() >= 5:
                F.append(lo + 0.1)
                H.append(float(np.percentile(hs[m], 20)))      # the treads (lowest surface), not the risers
        F, H = np.array(F), np.array(H)
        rise = np.where(H > 0.08)[0]                            # where the surface starts going up
        if len(rise) and len(F) - rise[0] >= 4:
            k = rise[0]
            Fk, Hk = F[k:], H[k:]
            a, b = np.polyfit(Fk, Hk, 1)
            pred = a * Fk + b
            r2 = 1 - ((Hk - pred) ** 2).sum() / max(((Hk - Hk.mean()) ** 2).sum(), 1e-6)
            stairs_slope = round(float(a), 2)
            # steps run across the WHOLE width: left half and right half both rise there
            both = True
            for f0 in Fk[1:4]:
                m = (fs >= f0 - 0.1) & (fs < f0 + 0.1)
                l, r = m & (ss < -0.1), m & (ss > 0.1)
                if l.sum() < 3 or r.sum() < 3 or np.percentile(hs[l], 20) < 0.08 or np.percentile(hs[r], 20) < 0.08:
                    both = False
            if (config.STAIRS_SLOPE_MIN <= a <= config.STAIRS_SLOPE_MAX and r2 >= 0.9 and both
                    and len(Fk) >= 5 and Hk[0] < 0.4 and np.all(np.diff(Hk) > -0.1)):   # starts low, keeps going up
                stairs_up = float(Fk[0] - 0.1)

    # WALLS right beside you (Part 8 step 8): tall things (1 m+ above the floor) within
    # arm's reach to the left / right, just ahead of you. Used on the stairs and with
    # people: "Wall on your left. Keep to your right". (Steps ahead are lower than 1 m
    # this close, so the staircase itself does not count as a wall.)
    tall = (height > config.WALL_MIN_H_M) & (height < config.OBSTACLE_MAX_HEIGHT_M) & \
        (fwd > 0.05) & (fwd < config.WALL_FWD_M) & (np.abs(side) > config.WALL_MIN_SIDE_M) & \
        (np.abs(side) < config.WALL_MAX_SIDE_M)
    wl = tall & (side < 0)
    wr = tall & (side > 0)
    wall_left = float(np.percentile(-side[wl], 10)) if wl.sum() >= config.MIN_OBSTACLE_POINTS else None
    wall_right = float(np.percentile(side[wr], 10)) if wr.sum() >= config.MIN_OBSTACLE_POINTS else None

    # pitch: how far the phone is tilted down (0 = level)
    pitch = math.degrees(math.asin(np.clip(-n[2], -1, 1)))

    # full-resolution masks for drawing (upsample the grid)
    obstacle_mask = np.kron(obstacle, np.ones((step, step), bool))[:h, :w]
    floor_mask = np.kron(floor, np.ones((step, step), bool))[:h, :w]
    return {
        "floor_found": floor_tracker.found_last,
        "floor_fraction": round(frac, 2),
        "camera_height_m": round(float(d), 2),
        "scale": round(float(scale), 3),
        "camera_pitch_deg": round(pitch, 1),
        "path_nearest_m": round(path_nearest, 2) if path_nearest is not None else None,
        "path_nearest_xy": path_xy,
        "drop_nearest_m": round(drop_nearest, 2) if drop_nearest is not None else None,
        "drop_depth_m": round(drop_depth, 2) if drop_depth is not None else None,
        "step_up_m": round(step_up, 2) if step_up is not None else None,
        "headings": headings,
        "stairs_up_m": round(stairs_up, 2) if stairs_up is not None else None,
        "stairs_slope": stairs_slope,
        "wall_left_m": round(wall_left, 2) if wall_left is not None else None,
        "wall_right_m": round(wall_right, 2) if wall_right is not None else None,
        "obstacle_mask": obstacle_mask,
        "floor_mask": floor_mask,
        # Part 8 step 5: height above the ground on the coarse grid (NaN = not usable),
        # used to tell stairs going UP from stairs going DOWN
        "height_grid": np.where((fwd > 0.1) & (fwd < config.OBSTACLE_RANGE_M), height, np.nan).astype(np.float32),
    }
