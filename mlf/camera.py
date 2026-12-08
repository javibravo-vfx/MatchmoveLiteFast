"""Camera interchange: OpenCV axes, pixel intrinsics, camera-to-world matrices."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import numpy as np


@dataclass
class Guide:
    reference_image: str
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    camera_to_world: np.ndarray | None = None
    lock_focal: bool = True
    distortion: tuple[float, float, float, float] | None = None

    @classmethod
    def read(cls, path):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        w, h = int(d["width"]), int(d["height"])
        if min(w, h) <= 0:
            raise ValueError("Image dimensions must be positive")
        if "fx" in d:
            fx = float(d["fx"])
        else:
            fov = float(d["horizontal_fov_degrees"])
            if not 0 < fov < 180:
                raise ValueError("Horizontal FOV must be between 0 and 180 degrees")
            fx = w / (2 * math.tan(math.radians(fov) / 2))
        fy = float(d.get("fy", fx))
        cx, cy = float(d.get("cx", w / 2)), float(d.get("cy", h / 2))
        if min(fx, fy) <= 0 or not np.isfinite([fx, fy, cx, cy]).all():
            raise ValueError("Invalid camera intrinsics")
        matrix = d.get("camera_to_world")
        if matrix is not None:
            matrix = np.asarray(matrix, dtype=float)
            if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
                    or not np.allclose(matrix[3], [0, 0, 0, 1])
                    or not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), atol=1e-5)
                    or not np.isclose(np.linalg.det(matrix[:3, :3]), 1, atol=1e-5)):
                raise ValueError("camera_to_world must be a rigid 4x4 OpenCV-axis transform")
        distortion = d.get("distortion")
        if distortion is not None:
            distortion = tuple(map(float, distortion))
            if len(distortion) != 4 or not np.isfinite(distortion).all():
                raise ValueError("distortion must contain k1, k2, p1, p2")
        return cls(d["reference_image"], w, h, fx, fy, cx, cy, matrix,
                   bool(d.get("lock_focal", True)), distortion)

    def params(self, window):
        # Camera calibration is relative to displayWindow. Proxy contains dataWindow.
        x, y, w, h = window
        if min(w, h) <= 0:
            raise ValueError("Invalid proxy dimensions")
        params = [self.fx, self.fy, self.cx - x, self.cy - y]
        if self.distortion is not None:
            params += list(self.distortion)
        return ",".join(str(v) for v in params)


def quaternion_rotation(q):
    q = np.asarray(q, dtype=float)
    q /= np.linalg.norm(q)
    w, x, y, z = q
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                     [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                     [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])


def colmap_c2w(q, t):
    r = quaternion_rotation(q)
    m = np.eye(4)
    m[:3, :3] = r.T
    m[:3, 3] = -r.T @ np.asarray(t)
    return m


def anchor_transform(solved, target):
    """Rigidly align a solve to the reference camera. Does NOT infer metric scale."""
    return target @ np.linalg.inv(solved)
