"""Zoom/pan maths of the live view (viewport.py) and the sharp cut the
live feed makes of the zoomed-in part (workers.detail_cut)."""
import numpy as np
import pytest

from frame import BGR, Frame
from imaging import fit_letterbox
from ui.workers import DETAIL_MAX_DIM, detail_cut
from viewport import VisibleArea, Viewport

FRAME = (5120, 5120)       # the MV-CH250-90VC
WIDGET = (1000, 600)
SIZES = (*FRAME, *WIDGET)


def frame_point_under(view, point):
    left, top, w, h = view.image_rect(*SIZES)
    return (point[0] - left) / w * FRAME[0], (point[1] - top) / h * FRAME[1]


def test_unzoomed_is_the_letterbox():
    dw, dh, ox, oy, _ = fit_letterbox(*FRAME, *WIDGET)
    assert Viewport().image_rect(*SIZES) == (ox, oy, dw, dh)
    assert Viewport().visible_area(*SIZES) is None


def test_zooming_keeps_the_point_under_the_cursor():
    view = Viewport()
    cursor = (560.0, 250.0)
    before = frame_point_under(view, cursor)
    assert view.zoom_at(2.0, cursor, *SIZES)
    assert view.zoom == pytest.approx(2.0)
    assert frame_point_under(view, cursor) == pytest.approx(before, abs=1.0)
    view.zoom_at(3.0, cursor, *SIZES)
    assert frame_point_under(view, cursor) == pytest.approx(before, abs=1.0)


def test_zoom_is_limited_both_ways():
    view = Viewport()
    assert not view.zoom_at(0.5, (500, 300), *SIZES)       # never smaller than the whole frame
    view.zoom_at(1000.0, (500, 300), *SIZES)
    # the most: one sensor pixel = 4 screen pixels
    left, top, w, h = view.image_rect(*SIZES)
    assert w / FRAME[0] == pytest.approx(4.0)
    assert Viewport().max_zoom(400, 300, *WIDGET) == 4.0 / fit_letterbox(400, 300, *WIDGET)[4]
    assert Viewport().max_zoom(100, 100, 100, 100) == 4.0
    assert Viewport().max_zoom(10, 10, 1000, 1000) == 2.0  # tiny frame: still at least 2x


def test_panning_stops_at_the_picture_edges():
    view = Viewport()
    view.zoom_at(3.0, (500, 300), *SIZES)
    view.pan(100000, 100000, *SIZES)            # far past the top-left corner
    left, top, w, h = view.image_rect(*SIZES)
    assert left == 0 and top == 0
    assert view.visible_frame_rect(*SIZES)[:2] == (0, 0)
    # and the very next pan back moves at once (no overshoot to undo)
    assert view.pan(-50, 0, *SIZES)
    assert view.image_rect(*SIZES)[0] == pytest.approx(-50)
    view.pan(-100000, -100000, *SIZES)
    left, top, w, h = view.image_rect(*SIZES)
    assert left + w == pytest.approx(WIDGET[0]) and top + h == pytest.approx(WIDGET[1])


def test_a_narrower_picture_stays_centred_on_that_axis():
    view = Viewport()                            # square frame in a wide widget: bars left and right
    view.zoom_at(1.3, (500, 300), *SIZES)       # taller than the widget now, still narrower
    left, top, w, h = view.image_rect(*SIZES)
    assert w < WIDGET[0] and left == pytest.approx((WIDGET[0] - w) / 2)
    view.pan(300, 0, *SIZES)
    assert view.image_rect(*SIZES)[0] == pytest.approx(left)


def test_visible_rect_and_area_match_what_is_on_screen():
    view = Viewport()
    view.zoom_at(4.0, (500, 300), *SIZES)
    x, y, w, h = view.visible_frame_rect(*SIZES)
    left, top, iw, ih = view.image_rect(*SIZES)
    assert w == pytest.approx(WIDGET[0] / iw * FRAME[0], abs=2)
    assert h == pytest.approx(WIDGET[1] / ih * FRAME[1], abs=2)
    area = view.visible_area(*SIZES)
    assert area.rect == (x, y, w, h) and area.screen == WIDGET


def test_reset_goes_back_to_the_whole_frame():
    view = Viewport()
    view.zoom_at(5.0, (100, 100), *SIZES)
    view.reset()
    assert not view.zoomed and view.center == (0.5, 0.5)
    view.zoom_at(2.0, (100, 100), *SIZES)
    view.zoom_at(0.5, (100, 100), *SIZES)       # zooming all the way out also resets the centre
    assert not view.zoomed and view.center == (0.5, 0.5)


# ---------- the sharp cut ----------

def _full():
    rng = np.random.default_rng(1)
    return rng.integers(0, 255, (FRAME[1], FRAME[0], 3), dtype=np.uint8)


def test_zoomed_in_far_the_cut_is_real_sensor_pixels():
    full = _full()
    area = VisibleArea((2000, 1000, 400, 240), (1000, 600))    # 2.5 screen px per sensor px
    rgb, rect = detail_cut(Frame(full, BGR), area, 1280 / 5120)
    # + 25% slack round it, for small pans; whole 2x2 cells of the camera's mosaic
    assert rect == (1900, 940, 602, 362)
    assert rgb.shape == (362, 602, 3)                         # 1:1, not resampled
    assert np.array_equal(rgb[0, 0], full[940, 1900, ::-1])   # RGB of the very same pixel


def test_only_the_cut_is_converted_from_the_mosaic(monkeypatch):
    frame = Frame(_full()[:, :, 1].copy(), "BayerRG8")
    converted, real = [], Frame._to_bgr
    monkeypatch.setattr(Frame, "_to_bgr", lambda self, data, best=False: converted.append(data.shape) or
                        real(self, data, best))
    rgb, rect = detail_cut(frame, VisibleArea((2000, 1000, 400, 240), (1000, 600)), 1280 / 5120)
    assert rgb.shape == (rect[3], rect[2], 3)
    assert converted == [(362, 602)]          # not the 5120 x 5120 frame


def test_zoomed_in_a_little_the_cut_matches_the_screen_not_the_sensor():
    full = _full()
    area = VisibleArea((0, 0, 2560, 1536), (1000, 600))        # 0.39 screen px per sensor px
    rgb, rect = detail_cut(Frame(full, BGR), area, 1280 / 5120)
    assert rect[:2] == (0, 0)
    assert max(rgb.shape[:2]) <= DETAIL_MAX_DIM
    assert rgb.shape[1] == pytest.approx(rect[2] * 1000 / 2560, abs=2)


def test_no_cut_when_the_preview_is_already_sharp_enough():
    area = VisibleArea((0, 0, 4000, 2400), (1000, 600))         # 0.25 screen px per sensor px
    assert detail_cut(Frame(_full(), BGR), area, 1280 / 5120) == (None, None)
