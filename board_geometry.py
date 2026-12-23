"""Board boxes (rotated rectangles in frame pixels) and the maths around them.

A BoardBox is stored explicitly - centre, width/height and the direction of
its width axis in image coordinates (x right, y down) - instead of OpenCV's
RotatedRect angle convention, which differs between versions.

"Learned geometry" is how a panel's boards get exact crops with no teach
step: whenever boards are found cut and separate (board_finder), the app
measures where each board sits relative to its own SN code - centre offset
and size, in the code's frame (u = the code's reading direction, v = 90
degrees to it). Every board of a product has its label in the same place, so
from then on a board can be placed from its SN code alone, even while the
boards are still joined in a panel.
"""
import math
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class BoardBox:
    center: tuple      # (x, y)
    size: tuple        # (w, h): w along `axis`, h across it
    axis: float        # direction of the width axis, radians
    source: str = "outline"   # "outline" (found in the image) or "learned" (placed from the SN)

    @property
    def corners(self) -> np.ndarray:
        cx, cy = self.center
        w, h = self.size
        ux, uy = math.cos(self.axis), math.sin(self.axis)
        vx, vy = -uy, ux
        return np.array([
            (cx - ux * w / 2 - vx * h / 2, cy - uy * w / 2 - vy * h / 2),
            (cx + ux * w / 2 - vx * h / 2, cy + uy * w / 2 - vy * h / 2),
            (cx + ux * w / 2 + vx * h / 2, cy + uy * w / 2 + vy * h / 2),
            (cx - ux * w / 2 + vx * h / 2, cy - uy * w / 2 + vy * h / 2),
        ], dtype=np.float32)

    @property
    def bounds(self):
        pts = self.corners
        return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())

    @property
    def area(self) -> float:
        return float(self.size[0] * self.size[1])

    def contains(self, point, margin: float = 0.0) -> bool:
        """Point inside the box, optionally grown by `margin` pixels on each side."""
        box = self if margin == 0 else BoardBox(self.center, (self.size[0] + 2 * margin,
                                                              self.size[1] + 2 * margin), self.axis, self.source)
        return cv2.pointPolygonTest(box.corners.reshape(-1, 1, 2), (float(point[0]), float(point[1])), False) >= 0

    def scaled(self, factor: float) -> "BoardBox":
        return BoardBox((self.center[0] * factor, self.center[1] * factor),
                        (self.size[0] * factor, self.size[1] * factor), self.axis, self.source)

    def padded(self, fraction: float) -> "BoardBox":
        """The box grown by `fraction` of its shorter side on every side.

        An even border all round, so a long board gets the same margin at its
        ends as along its edges."""
        if fraction <= 0:
            return self
        grow = 2 * fraction * min(self.size)
        return BoardBox(self.center, (self.size[0] + grow, self.size[1] + grow), self.axis, self.source)

    def unpadded(self, fraction: float) -> "BoardBox":
        """The box before padded(fraction): the board's real edges."""
        if fraction <= 0:
            return self
        grow = 2 * fraction * min(self.size) / (1 + 2 * fraction)
        return BoardBox(self.center, (self.size[0] - grow, self.size[1] - grow), self.axis, self.source)

    def moved(self, dx: float, dy: float) -> "BoardBox":
        return BoardBox((self.center[0] + dx, self.center[1] + dy), self.size, self.axis, self.source)

    @classmethod
    def from_points(cls, points, source="outline") -> "BoardBox":
        """Smallest rotated rectangle around a contour / point set."""
        rect = cv2.minAreaRect(np.asarray(points, dtype=np.float32).reshape(-1, 1, 2))
        pts = cv2.boxPoints(rect)
        edge = pts[1] - pts[0]
        other = pts[2] - pts[1]
        return cls((float(rect[0][0]), float(rect[0][1])),
                   (float(np.hypot(*edge)), float(np.hypot(*other))),
                   float(math.atan2(edge[1], edge[0])), source)


# ---------- codes ----------

def code_center(det):
    if det.corners:
        pts = np.asarray(det.corners, dtype=np.float64)
        return float(pts[:, 0].mean()), float(pts[:, 1].mean())
    left, top, w, h = det.rect
    return left + w / 2.0, top + h / 2.0


def code_axis(det):
    """Reading direction of a code (radians), or None if the backend gave no corners."""
    if not det.corners:
        return None
    (x0, y0), (x1, y1) = det.corners[0], det.corners[1]
    if x0 == x1 and y0 == y1:
        return None
    return math.atan2(y1 - y0, x1 - x0)


def code_length(det) -> float:
    if det.corners:
        (x0, y0), (x1, y1) = det.corners[0], det.corners[1]
        length = math.hypot(x1 - x0, y1 - y0)
        if length > 0:
            return length
    return float(max(det.rect[2], det.rect[3], 1))


# ---------- crops ----------

def upright_transform(box: BoardBox, margin: float = 0.0):
    """The affine matrix that turns `box` upright, and the upright size.

    Rotates by the smallest angle that makes the box axis-aligned (never more
    than 45 degrees), so a board photographed straight stays as it is.
    `margin` adds a share of each side. Returns (matrix, out_w, out_h); map a
    point of the upright image back with cv2.invertAffineTransform(matrix).
    """
    w, h = box.size
    axis = box.axis
    # bring the axis into (-45, 45] degrees, swapping width/height as needed
    while axis > math.pi / 4:
        axis -= math.pi / 2
        w, h = h, w
    while axis <= -math.pi / 4:
        axis += math.pi / 2
        w, h = h, w
    w *= 1 + 2 * margin
    h *= 1 + 2 * margin
    cx, cy = box.center
    matrix = cv2.getRotationMatrix2D((cx, cy), math.degrees(axis), 1.0)
    matrix[0, 2] += w / 2 - cx
    matrix[1, 2] += h / 2 - cy
    return matrix, max(1, int(round(w))), max(1, int(round(h)))


def crop_board(image, box: BoardBox, margin: float = 0.0):
    """Upright full-resolution crop of a rotated box (see upright_transform).

    Any part of the box outside the picture comes out white. The board's
    buffer (BoardBox.padded) is normally already in `box`; `margin` adds a
    share of each side on top.
    """
    matrix, out_w, out_h = upright_transform(box, margin)
    return cv2.warpAffine(image, matrix, (out_w, out_h), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))


# ---------- learned geometry ----------

def measure(box: BoardBox, det):
    """Where `box` sits relative to SN code `det`: dict(dx, dy, w, h) in the code's frame."""
    theta = code_axis(det)
    if theta is None:
        return None
    ux, uy = math.cos(theta), math.sin(theta)
    vx, vy = -uy, ux
    cx, cy = code_center(det)
    dx_img, dy_img = box.center[0] - cx, box.center[1] - cy
    # the box's width axis relative to the code: either along u or along v
    relative = (box.axis - theta) % math.pi
    along_u = min(relative, math.pi - relative) < math.pi / 4
    w_u, h_v = (box.size if along_u else (box.size[1], box.size[0]))
    return {"dx": dx_img * ux + dy_img * uy, "dy": dx_img * vx + dy_img * vy, "w": w_u, "h": h_v}


def learn(samples, previous=None, keep: int = 40):
    """Median geometry from measurements; merges with an earlier learned result."""
    history = list((previous or {}).get("history", []))
    history.extend(s for s in samples if s)
    history = history[-keep:]
    if not history:
        return previous
    arr = {key: float(np.median([s[key] for s in history])) for key in ("dx", "dy", "w", "h")}
    arr["history"] = history
    arr["samples"] = len(history)
    return arr


def mirrored(geometry):
    """Learned geometry for the picture flipped: the code still reads in its
    own direction, the board is on the other side of that line."""
    if not geometry:
        return geometry
    out = {**geometry, "dy": -geometry["dy"]}
    if "history" in geometry:
        out["history"] = [{**s, "dy": -s["dy"]} for s in geometry["history"]]
    return out


def project(geometry, det):
    """Board box for SN code `det` from learned geometry, or None."""
    theta = code_axis(det)
    if theta is None or not geometry:
        return None
    ux, uy = math.cos(theta), math.sin(theta)
    vx, vy = -uy, ux
    cx, cy = code_center(det)
    center = (cx + geometry["dx"] * ux + geometry["dy"] * vx, cy + geometry["dx"] * uy + geometry["dy"] * vy)
    return BoardBox(center, (geometry["w"], geometry["h"]), theta, source="learned")
