"""Rotate / flip a camera's picture (the buttons above the live view).

Each camera has one Orientation: a left-right flip, then quarter turns to the
right. It is applied to the frame itself, as the camera delivers it
(TurnedCamera), so everything that follows works on the picture the operator
sees: the live view, the scan area, the outlines, the barcodes and the saved
pictures. No pixel is changed, they only move: a raw Bayer mosaic stays a
mosaic (its colour pattern turns with it), so nothing is lost or converted.

What was stored for the picture as it was before is moved along: the scan
area (turn_box) and the bottom camera's calibration (Calibration.turned),
through matrix(), which says where a pixel goes.
"""
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np

from frame import BAYER_LAYOUT, Frame

HELD_FPS = 10     # a held picture is handed out as this many new frames a second

_TURNS = {1: cv2.ROTATE_90_CLOCKWISE, 2: cv2.ROTATE_180, 3: cv2.ROTATE_90_COUNTERCLOCKWISE}


@dataclass(frozen=True)
class Orientation:
    turns: int = 0          # quarter turns to the right, after the flip
    flip: bool = False      # left and right swapped

    @classmethod
    def from_settings(cls, settings) -> "Orientation":
        """From a camera's settings ("rotate": 0/90/180/270, "flip"); damaged values mean as it is."""
        try:
            turns = int(settings.get("rotate", 0)) // 90 % 4
        except (TypeError, ValueError, OverflowError):
            turns = 0
        return cls(turns, settings.get("flip") is True)

    def to_settings(self) -> dict:
        return {"rotate": self.turns * 90, "flip": self.flip}

    @property
    def active(self) -> bool:
        return self.flip or bool(self.turns)

    # ---- the buttons: each acts on the picture as it is shown now ----

    def turned_right(self) -> "Orientation":
        return Orientation((self.turns + 1) % 4, self.flip)

    def turned_left(self) -> "Orientation":
        return Orientation((self.turns - 1) % 4, self.flip)

    def flipped_sideways(self) -> "Orientation":
        return Orientation(-self.turns % 4, not self.flip)

    def flipped_upside_down(self) -> "Orientation":
        return Orientation((2 - self.turns) % 4, not self.flip)

    def summary(self) -> str:
        if not self.active:
            return "as the camera sees it"
        return " + ".join((["flipped left-right"] if self.flip else [])
                          + ([f"turned {self.turns * 90}° right"] if self.turns else []))

    # ---- pictures and points ----

    def apply(self, data):
        """The picture (or mosaic) `data`, flipped and turned."""
        if self.flip:
            data = cv2.flip(data, 1)
        return cv2.rotate(data, _TURNS[self.turns]) if self.turns else data

    def undo(self, data):
        """The picture before apply() made it `data`."""
        if self.turns:
            data = cv2.rotate(data, _TURNS[4 - self.turns])
        return cv2.flip(data, 1) if self.flip else data

    def size(self, size) -> tuple:
        """(width, height) after turning a picture of `size`."""
        return (size[1], size[0]) if self.turns % 2 else tuple(size)

    def matrix(self, size, last: int = 1) -> np.ndarray:
        """3x3: a point of the camera's own picture of `size` -> the same point
        after turning. `last` is 1 for pixels (the last one is at width - 1),
        0 for edges and fractions."""
        w, h = size
        m = np.array([[-1.0, 0.0, w - last], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]) if self.flip else np.eye(3)
        for _ in range(self.turns):
            m = np.array([[0.0, -1.0, h - last], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]) @ m
            w, h = h, w
        return m

    def frame(self, frame: Frame) -> Frame:
        """`frame` flipped and turned. A mosaic with an odd edge loses that last
        row or column: its 2x2 colour pattern must stay whole."""
        if not self.active:
            return frame
        data, pixel_format = frame.data, frame.pixel_format
        if pixel_format in BAYER_LAYOUT:
            data = data[:data.shape[0] & ~1, :data.shape[1] & ~1]
            cell = np.array([list(row) for row in BAYER_LAYOUT[pixel_format]])
            cell = np.rot90(cell[:, ::-1] if self.flip else cell, -self.turns)
            rows = tuple("".join(row) for row in cell)
            pixel_format = next(name for name, layout in BAYER_LAYOUT.items() if layout == rows)
        return Frame(self.apply(data), pixel_format, frame.frame_id, frame.timestamp,
                     mirrored=frame.mirrored != self.flip)


def between(old: Orientation, new: Orientation, size, last: int = 1) -> np.ndarray:
    """3x3: a point of the picture turned as `old` (of `size`) -> the same point turned as `new`."""
    raw = old.size(size)        # turning back swaps the sides just as turning did
    return new.matrix(raw, last) @ np.linalg.inv(old.matrix(raw, last))


def turn_box(box, old: Orientation, new: Orientation) -> list:
    """A scan area [x, y, w, h] in fractions of the picture, moved along."""
    x, y, w, h = (float(v) for v in box)
    m = between(old, new, (1.0, 1.0), last=0)
    (x0, y0), (x1, y1) = ((m @ (px, py, 1.0))[:2] for px, py in ((x, y), (x + w, y + h)))
    # + 0.0: no "-0.0" in the stored file
    return [round(float(v), 9) + 0.0 for v in (min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))]


class TurnedCamera:
    """A camera whose pictures come out turned; everything else is the camera's.

    hold() puts one still picture (still.py) in place of the live ones, for
    everyone who takes pictures from here, until release().

    Several threads ask for the newest frame: turning a 26 MP frame takes some
    milliseconds, so the last one turned is kept for all of them."""

    def __init__(self, camera, orientation: Orientation = Orientation()):
        self.camera = camera
        self.orientation = orientation
        self._lock = threading.Lock()
        self._held = None       # (the still picture as a camera frame or None, since when), None = live
        self._made = (None, None, None)       # (the camera's pixels, orientation, turned frame)

    def __getattr__(self, name):
        return getattr(self.camera, name)

    def hold(self, frame):
        """Deliver `frame` (not turned yet) instead of the camera's pictures; None: no picture at all."""
        self._held = (frame, time.monotonic())

    def release(self):
        self._held = None

    def _newest(self):
        held = self._held
        if held is None:
            return self.camera.latest()
        frame, since = held
        if frame is None:
            return None
        # numbered on like a camera's frames, so it is read again and again (stable reads); taken when it was taken
        number = frame.frame_id + int((time.monotonic() - since) * HELD_FPS)
        return Frame(frame.data, frame.pixel_format, number, frame.timestamp, mirrored=frame.mirrored)

    def latest(self):
        frame, orientation = self._newest(), self.orientation
        if frame is None or not orientation.active:
            return frame
        with self._lock:
            data, made_as, turned = self._made
            if data is not frame.data or made_as != orientation:
                turned = orientation.frame(frame)
                self._made = (frame.data, orientation, turned)
        return Frame(turned.data, turned.pixel_format, frame.frame_id, frame.timestamp, mirrored=turned.mirrored)
