"""Which part of the bottom camera's picture belongs to which board.

The product lies on a glass plate, and both cameras see that same flat
plate: the top camera from above, the bottom camera from below. A flat plate
seen by two cameras is related by one 3x3 homography H: a point of the glass
at (x, y) in the top picture is at H(x, y) in the bottom picture. H holds
everything that differs between the two views - the mirror (the bottom
camera looks up), the turn between the cameras, their distances and their
different resolutions - so nothing about the cameras has to be measured.

H is fitted from "places": ONE board is put on the glass, its middle is found
in both pictures, it is moved and found again... At least 4 places, spread
over the glass (corners and middle); from 5 places on, a place that does not
fit the others (a board found wrongly) is left out by itself (RANSAC).

With H, each board's outline in the top picture (its BoardBox) gives the same
board in the bottom picture: crop_bottom cuts it out upright like the top
crop and turns it the way the board reads when turned over (left to right),
so text on the underside reads normally.

A calibration belongs to two cameras at their picture sizes: when a camera
or its picture size changes, problem_for says so and the bottom crops stop
until it is calibrated again. A camera that is MOVED cannot be noticed: the
live view's bottom outlines then miss the boards - calibrate again.
"""
import math
from dataclasses import dataclass, replace
from datetime import date

import cv2
import numpy as np

from board_geometry import upright_transform
from orientation import Orientation, between

MIN_PLACES = 4            # a homography needs 4 point pairs
RANSAC_FROM = 5           # from this many places a place that does not fit is left out
RANSAC_FRACTION = 0.012   # of the bottom picture's longer side: further off than this does not fit
MIN_SPREAD = 0.08         # of the top picture's shorter side: how far apart the places must be (both ways)
GOOD_ERROR_FRACTION = 0.004   # mean error up to this share of the bottom picture's longer side is good


class CalibrationError(ValueError):
    """The places cannot give a calibration; the message says what to do."""


@dataclass(frozen=True)
class Calibration:
    h: np.ndarray              # 3x3: top picture px -> bottom picture px
    top_size: tuple            # (w, h) of the pictures it was made with
    bottom_size: tuple
    places: tuple              # ((top x, y), (bottom x, y)) per place, as found
    used: tuple                # one bool per place: fits (False: left out by RANSAC)
    error_px: float            # mean distance, in bottom px, between where H puts each used place and where it was found
    made: str = ""             # date, YYYY-MM-DD
    top_serial: str = ""
    bottom_serial: str = ""
    top_view: Orientation = Orientation()       # how each picture was flipped / turned when it was made
    bottom_view: Orientation = Orientation()

    def turned(self, top_view, bottom_view) -> "Calibration":
        """The same calibration for the pictures flipped / turned as given:
        rotating a view needs no new calibration."""
        if (top_view, bottom_view) == (self.top_view, self.bottom_view):
            return self
        top = between(self.top_view, top_view, self.top_size)
        bottom = between(self.bottom_view, bottom_view, self.bottom_size)
        h = bottom @ self.h @ np.linalg.inv(top)
        places = tuple((tuple(to_bottom(top, [t])[0]), tuple(to_bottom(bottom, [b])[0])) for t, b in self.places)
        return replace(self, h=h, places=places, top_view=top_view, bottom_view=bottom_view,
                       top_size=top_view.size(self.top_view.size(self.top_size)),
                       bottom_size=bottom_view.size(self.bottom_view.size(self.bottom_size)))

    @property
    def good(self) -> bool:
        return self.error_px <= GOOD_ERROR_FRACTION * max(self.bottom_size)

    def summary(self) -> str:
        left_out = sum(1 for u in self.used if not u)
        return (f"calibrated {self.made or 'on an unknown date'}: {sum(self.used)} places"
                + (f" ({left_out} left out - they did not fit)" if left_out else "")
                + f", error {self.error_px:.1f} px" + ("" if self.good else " (high: calibrate again)"))

    def problem_for(self, top_size, bottom_size, top_serial="", bottom_serial=""):
        """Why this calibration does not fit these cameras' pictures (None: it does)."""
        if tuple(top_size) != tuple(self.top_size) or tuple(bottom_size) != tuple(self.bottom_size):
            return (f"calibrated for {self.top_size[0]}x{self.top_size[1]} (top) and "
                    f"{self.bottom_size[0]}x{self.bottom_size[1]} (bottom) pictures, these are "
                    f"{top_size[0]}x{top_size[1]} and {bottom_size[0]}x{bottom_size[1]}: calibrate again")
        for which, then, now in (("top", self.top_serial, top_serial), ("bottom", self.bottom_serial, bottom_serial)):
            if then and now and then != now:
                return f"calibrated with another {which} camera ({then}, now {now}): calibrate again"
        return None

    def to_dict(self) -> dict:
        return {"h": [[float(v) for v in row] for row in self.h],
                "top_size": list(self.top_size), "bottom_size": list(self.bottom_size),
                "places": [[*map(float, top), *map(float, bottom)] for top, bottom in self.places],
                "used": list(self.used), "error_px": round(float(self.error_px), 3), "made": self.made,
                "top_serial": self.top_serial, "bottom_serial": self.bottom_serial,
                "top_view": self.top_view.to_settings(), "bottom_view": self.bottom_view.to_settings()}

    @classmethod
    def from_dict(cls, data):
        """The stored calibration, or None when there is none or it is damaged."""
        if not isinstance(data, dict):
            return None
        try:
            h = np.array(data["h"], dtype=np.float64)
            places = tuple(((float(p[0]), float(p[1])), (float(p[2]), float(p[3]))) for p in data.get("places", ()))
            used = tuple(bool(u) for u in data.get("used", (True,) * len(places)))
            calibration = cls(h, tuple(int(v) for v in data["top_size"]), tuple(int(v) for v in data["bottom_size"]),
                              places, used, float(data.get("error_px", 0.0)), str(data.get("made", "")),
                              str(data.get("top_serial", "")), str(data.get("bottom_serial", "")),
                              *(Orientation.from_settings(data.get(key) or {}) for key in ("top_view", "bottom_view")))
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            return None
        if h.shape != (3, 3) or not np.all(np.isfinite(h)) or len(calibration.top_size) != 2 \
                or len(calibration.bottom_size) != 2 or len(used) != len(places):
            return None
        return calibration


def to_bottom(h, points) -> np.ndarray:
    """Top picture points (N x 2) -> the same points of the glass in the bottom picture."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 1, 2)
    return cv2.perspectiveTransform(pts, np.asarray(h, dtype=np.float64)).reshape(-1, 2)


def _check_spread(top_points, top_size):
    """Refuse places in one line or all close together: they cannot fix the
    whole glass (a small error would turn into a big one at the far edge)."""
    pts = np.asarray(top_points, dtype=np.float64)
    spread = math.sqrt(max(0.0, float(np.linalg.eigvalsh(np.cov(pts.T))[0])))
    if spread < MIN_SPREAD * min(top_size):
        raise CalibrationError("The places are too close together or in one line: move the board further - "
                               "to the corners of the glass and the middle.")


def _folds(h, top_size) -> bool:
    """True when H turns the top picture inside out: places that cannot all be right."""
    w, ht = top_size
    corners = to_bottom(h, [(0, 0), (w, 0), (w, ht), (0, ht)]).astype(np.float32)
    return not cv2.isContourConvex(corners.reshape(-1, 1, 2))


def fit(places, top_size, bottom_size, made=None, top_serial="", bottom_serial="") -> Calibration:
    """The calibration from `places` ((top point, bottom point) pairs, one per
    place of the board); raises CalibrationError saying what to do."""
    places = tuple((tuple(map(float, t)), tuple(map(float, b))) for t, b in places)
    if len(places) < MIN_PLACES:
        raise CalibrationError(f"{len(places)} of at least {MIN_PLACES} places: move the board and add another.")
    top = np.array([t for t, _ in places], dtype=np.float64)
    bottom = np.array([b for _, b in places], dtype=np.float64)
    _check_spread(top, top_size)

    used = np.ones(len(places), dtype=bool)
    if len(places) >= RANSAC_FROM:
        threshold = RANSAC_FRACTION * max(bottom_size)
        h, mask = cv2.findHomography(top, bottom, cv2.RANSAC, threshold, maxIters=5000, confidence=0.999)
        if h is not None and mask is not None and int(mask.sum()) >= MIN_PLACES:
            used = mask.ravel().astype(bool)
    if used.sum() < MIN_PLACES:
        raise CalibrationError("The places do not fit together: check each one and remove the wrong one.")
    _check_spread(top[used], top_size)
    h, _ = cv2.findHomography(top[used], bottom[used], 0)     # least squares on the places that fit
    if h is None or not np.all(np.isfinite(h)) or _folds(h, top_size):
        raise CalibrationError("The places do not fit together: check each one and remove the wrong one.")
    error = float(np.mean(np.linalg.norm(to_bottom(h, top[used]) - bottom[used], axis=1)))
    return Calibration(h, tuple(int(v) for v in top_size), tuple(int(v) for v in bottom_size), places,
                       tuple(bool(u) for u in used), error, made or date.today().isoformat(),
                       top_serial, bottom_serial)


def bottom_quad(h, box) -> np.ndarray:
    """A top BoardBox's 4 corners in the bottom picture (4 x 2)."""
    return to_bottom(h, box.corners)


def local_scale(h, point) -> float:
    """Bottom picture pixels per top picture pixel near `point` (each way)."""
    x, y = point
    p, px, py = to_bottom(h, [(x, y), (x + 1.0, y), (x, y + 1.0)])
    area = abs((px[0] - p[0]) * (py[1] - p[1]) - (px[1] - p[1]) * (py[0] - p[0]))
    return math.sqrt(area) if area > 0 else 1.0


def is_mirror(h, point) -> bool:
    """Whether `h` swaps left and right near `point`."""
    x, y = point
    p, px, py = to_bottom(h, [(x, y), (x + 1.0, y), (x, y + 1.0)])
    return (px[0] - p[0]) * (py[1] - p[1]) - (px[1] - p[1]) * (py[0] - p[0]) < 0


def crop_bottom(bottom_bgr, h, box, margin: float = 0.0, flipped: bool = False):
    """The bottom of the board in top BoardBox `box`: cut out of the bottom
    picture upright like its top crop (board_geometry.crop_board), at the
    bottom camera's own resolution, and turned over left to right so that
    the underside reads as it does in the hand. Outside the picture: white.

    `flipped`: the bottom picture was flipped by the operator (Frame.mirrored).
    The camera itself sees the underside reading normally, so the crop is
    turned over exactly when it would otherwise come out as a mirror image."""
    matrix, out_w, out_h = upright_transform(box, margin)
    crop_to_top = np.vstack([cv2.invertAffineTransform(matrix), (0.0, 0.0, 1.0)])
    scale = local_scale(h, box.center)
    size = (max(1, int(round(out_w * scale))), max(1, int(round(out_h * scale))))
    to_crop_px = np.diag([1.0 / scale, 1.0 / scale, 1.0])     # bottom-crop px -> top-crop px
    crop_to_bottom = np.asarray(h, dtype=np.float64) @ crop_to_top @ to_crop_px
    crop = cv2.warpPerspective(bottom_bgr, crop_to_bottom, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    return cv2.flip(crop, 1) if is_mirror(h, box.center) != flipped else crop
