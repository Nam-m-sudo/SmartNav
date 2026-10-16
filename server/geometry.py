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
            lo, hi = config.SCALE_LIMITS
            s_new = float(np.clip(config.PHONE_HEIGHT_M / d_raw, lo, hi))
        else:
            s_new = manual
        a = config.FLOOR_SMOOTHING
        if self.normal is None:
            self.normal, self.scale = normal, s_new
        else:
            n = a * normal + (1 - a) * self.normal
            self.normal = n / np.linalg.norm(n)
            b = config.SCALE_SMOOTHING
            self.scale = b * s_new + (1 - b) * self.scale
        self.height = d_raw * self.scale
        return self.normal, self.scale, self.height


def focal_px(depth_shape):
    """Approximate focal length (pixels) from the phone camera's field of view."""
    long_side = max(depth_shape)
    return (long_side / 2) / math.tan(math.radians(config.CAMERA_FOV_LONG_DEG) / 2)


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


def analyze(depth, floor_tracker):
    """
    Returns a dict with:
      floor_found, camera_height_m, camera_pitch_deg, scale (raw depth -> metres),
      path_nearest_m      - nearest obstacle inside your walking corridor
      path_nearest_xy     - where it is in the depth map (normalised x, y)
      sectors             - nearest obstacle per direction slice (left -> right)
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

    obstacle = ((height > config.OBSTACLE_MIN_HEIGHT_M) & (height < config.OBSTACLE_MAX_HEIGHT_M)
                & (fwd > 0.1) & (fwd < config.OBSTACLE_RANGE_M))
    floor = np.abs(height) < config.FLOOR_INLIER_M * 2

    # nearest obstacle in the corridor straight ahead (your body width + margin)
    in_path = obstacle & (np.abs(side) < config.PATH_HALF_WIDTH_M)
    path_nearest, path_xy = None, None
    if in_path.sum() >= config.MIN_OBSTACLE_POINTS:
        vals = fwd[in_path]
        path_nearest = float(np.percentile(vals, 5))
        i = np.argmin(np.abs(np.where(in_path, fwd, 1e9) - path_nearest))
        r, c = np.unravel_index(i, fwd.shape)
        path_xy = [round(float(cols[r, c]) / w, 3), round(float(rows[r, c]) / h, 3)]

    # nearest obstacle per direction slice (used by the planner in Part 4)
    angles = np.degrees(np.arctan2(side, np.maximum(fwd, 1e-3)))
    edges = np.linspace(-config.SECTOR_SPAN_DEG / 2, config.SECTOR_SPAN_DEG / 2, config.SECTOR_COUNT + 1)
    sectors = []
    for i in range(config.SECTOR_COUNT):
        m = obstacle & (angles >= edges[i]) & (angles < edges[i + 1])
        near = float(np.percentile(fwd[m], 5)) if m.sum() >= config.MIN_OBSTACLE_POINTS else None
        sectors.append({"from_deg": round(edges[i], 1), "to_deg": round(edges[i + 1], 1),
                        "nearest_m": round(near, 2) if near is not None else None})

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
        "sectors": sectors,
        "obstacle_mask": obstacle_mask,
        "floor_mask": floor_mask,
    }
