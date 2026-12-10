"""Zoom and pan of the live picture, as plain maths (no Qt).

zoom 1 shows the whole frame fitted into the widget (letterboxed). Above 1
the picture is magnified about `center`: the frame point (as 0..1 fractions)
shown in the middle of the widget. Wherever the magnified picture is larger
than the widget, it is kept covering the widget, so panning stops at the
picture's edges instead of sliding into empty space.

Everything the view draws or hit-tests goes through image_rect(), so board
outlines, the scan area and clicks all follow the zoom.
"""
from dataclasses import dataclass

from imaging import fit_letterbox

PIXEL_ZOOM = 4.0     # the most magnification: one frame pixel = this many screen pixels
MIN_MAX_ZOOM = 2.0   # ...but always allow at least 2x
STEP = 1.25          # one wheel notch / one button press


@dataclass(frozen=True)
class VisibleArea:
    """What the live view needs a sharper picture of."""
    rect: tuple     # (left, top, width, height) in frame pixels
    screen: tuple   # (width, height) it covers on screen, in screen pixels


def _place(start, size, span):
    """Clamp one axis: centred when it fits, else covering the span."""
    if size <= span:
        return (span - size) / 2.0
    return min(0.0, max(span - size, start))


@dataclass
class Viewport:
    zoom: float = 1.0
    center: tuple = (0.5, 0.5)

    @property
    def zoomed(self) -> bool:
        return self.zoom > 1.0 + 1e-6

    def reset(self):
        self.zoom = 1.0
        self.center = (0.5, 0.5)

    def max_zoom(self, fw, fh, ww, wh) -> float:
        _dw, _dh, _ox, _oy, scale = fit_letterbox(fw, fh, ww, wh)
        if scale <= 0:
            return MIN_MAX_ZOOM
        return max(MIN_MAX_ZOOM, PIXEL_ZOOM / scale)

    def image_rect(self, fw, fh, ww, wh):
        """(left, top, width, height) of the whole frame in widget pixels."""
        dw, dh, ox, oy, _scale = fit_letterbox(fw, fh, ww, wh)
        if dw <= 0 or dh <= 0:
            return 0.0, 0.0, 0.0, 0.0
        if not self.zoomed:
            return float(ox), float(oy), float(dw), float(dh)
        w, h = dw * self.zoom, dh * self.zoom
        left = _place(ww / 2.0 - self.center[0] * w, w, ww)
        top = _place(wh / 2.0 - self.center[1] * h, h, wh)
        return left, top, w, h

    def settle(self, fw, fh, ww, wh):
        """Make `center` agree with the clamped picture, so the next pan
        moves at once instead of first undoing an overshoot."""
        if not self.zoomed:
            self.reset()
            return
        left, top, w, h = self.image_rect(fw, fh, ww, wh)
        if w > 0 and h > 0:
            self.center = ((ww / 2.0 - left) / w, (wh / 2.0 - top) / h)

    def zoom_at(self, factor, point, fw, fh, ww, wh) -> bool:
        """Multiply the zoom by `factor`, keeping the frame point under the
        widget position `point` where it is. Returns True if anything changed."""
        left, top, w, h = self.image_rect(fw, fh, ww, wh)
        if w <= 0 or h <= 0:
            return False
        new_zoom = min(max(self.zoom * factor, 1.0), self.max_zoom(fw, fh, ww, wh))
        if abs(new_zoom - self.zoom) < 1e-9:
            return False
        px, py = point
        fx = min(max((px - left) / w, 0.0), 1.0)
        fy = min(max((py - top) / h, 0.0), 1.0)
        dw, dh, _ox, _oy, _scale = fit_letterbox(fw, fh, ww, wh)
        nw, nh = dw * new_zoom, dh * new_zoom
        self.zoom = new_zoom
        self.center = ((ww / 2.0 - px) / nw + fx, (wh / 2.0 - py) / nh + fy)
        self.settle(fw, fh, ww, wh)
        return True

    def pan(self, dx, dy, fw, fh, ww, wh) -> bool:
        """Drag the picture by (dx, dy) screen pixels."""
        if not self.zoomed:
            return False
        before = self.center
        _left, _top, w, h = self.image_rect(fw, fh, ww, wh)
        if w <= 0 or h <= 0:
            return False
        self.center = (self.center[0] - dx / w, self.center[1] - dy / h)
        self.settle(fw, fh, ww, wh)
        return self.center != before

    def visible_frame_rect(self, fw, fh, ww, wh):
        """The part of the frame on screen: (left, top, width, height) in frame pixels."""
        left, top, w, h = self.image_rect(fw, fh, ww, wh)
        if w <= 0 or h <= 0:
            return 0, 0, 0, 0
        x0 = max(0.0, -left) / w * fw
        y0 = max(0.0, -top) / h * fh
        x1 = min(w, ww - left) / w * fw
        y1 = min(h, wh - top) / h * fh
        x0, y0 = int(max(0, x0)), int(max(0, y0))
        x1, y1 = int(min(fw, round(x1 + 0.5))), int(min(fh, round(y1 + 0.5)))
        return x0, y0, max(0, x1 - x0), max(0, y1 - y0)

    def visible_area(self, fw, fh, ww, wh):
        """VisibleArea while zoomed in, else None (the normal preview is enough)."""
        if not self.zoomed:
            return None
        left, top, w, h = self.image_rect(fw, fh, ww, wh)
        screen = (min(w, ww - left) - max(0.0, -left), min(h, wh - top) - max(0.0, -top))
        return VisibleArea(self.visible_frame_rect(fw, fh, ww, wh), (int(round(screen[0])), int(round(screen[1]))))
