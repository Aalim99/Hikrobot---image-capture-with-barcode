"""Rotate / flip: the frame itself is turned, a mosaic stays a mosaic, and what
was stored for the picture (scan area, calibration, learned places) moves along."""
import math

import cv2
import numpy as np
import pytest

import bottom_calibration as bc
from barcode_scanner import scan_frame
from board_geometry import BoardBox, measure, mirrored, project
from demo_source import bottom_mapping
from frame import Frame
from helpers import BAYER_BLOCKS, bayer_frame, bgr_frame
from orientation import Orientation, TurnedCamera, between, turn_box
from synthetic_boards import render_code

ALL = [Orientation(turns, flip) for flip in (False, True) for turns in range(4)]
SIZE = (320, 240)


def picture(width=SIZE[0], height=SIZE[1]):
    small = np.random.default_rng(1).integers(0, 255, (height // 20, width // 20, 3), dtype=np.uint8)
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC)


@pytest.mark.parametrize("start", ALL)
def test_each_button_changes_the_picture_as_it_is_shown(start):
    shown = start.apply(picture())
    for button, expected in ((start.turned_right(), cv2.rotate(shown, cv2.ROTATE_90_CLOCKWISE)),
                             (start.turned_left(), cv2.rotate(shown, cv2.ROTATE_90_COUNTERCLOCKWISE)),
                             (start.flipped_sideways(), cv2.flip(shown, 1)),
                             (start.flipped_upside_down(), cv2.flip(shown, 0))):
        assert np.array_equal(button.apply(picture()), expected)
        assert Orientation.from_settings(button.to_settings()) == button


@pytest.mark.parametrize("damaged", [{}, {"rotate": "x", "flip": 1}, {"rotate": None}, {"rotate": float("inf")}])
def test_damaged_settings_mean_as_the_camera_sees_it(damaged):
    assert not Orientation.from_settings(damaged).active


@pytest.mark.parametrize("way", ALL)
@pytest.mark.parametrize("pixel_format", sorted(BAYER_BLOCKS))
def test_a_turned_mosaic_has_the_colours_of_the_turned_picture(way, pixel_format):
    turned = way.frame(bayer_frame(picture(), pixel_format))
    # turning the mosaic gives exactly the mosaic of the turned picture
    assert np.array_equal(turned.data, bayer_frame(way.apply(picture()), turned.pixel_format).data)
    assert turned.mirrored == way.flip and (turned.width, turned.height) == way.size(SIZE)


def test_a_mosaic_with_an_odd_edge_keeps_its_colours():
    frame = Frame(bayer_frame(picture()).data[:239, :319], "BayerRG8")
    turned = Orientation(1, True).frame(frame)
    even = picture()[:238, :318]
    assert np.array_equal(turned.data, bayer_frame(Orientation(1, True).apply(even), turned.pixel_format).data)


@pytest.mark.parametrize("old", ALL)
@pytest.mark.parametrize("new", ALL)
def test_points_and_scan_areas_move_with_the_picture(old, new):
    raw = np.zeros((SIZE[1], SIZE[0]), np.uint8)
    raw[50, 70] = 255
    (y0, x0), (y1, x1) = (np.argwhere(o.apply(raw))[0] for o in (old, new))
    assert np.allclose(between(old, new, old.size(SIZE)) @ (x0, y0, 1), (x1, y1, 1))

    raw[:] = 0
    raw[60:120, 32:96] = 1                           # an area of the glass, as fractions of each picture
    areas = []
    for way in (old, new):
        ys, xs = np.nonzero(way.apply(raw))
        w, h = way.size(SIZE)
        areas.append([xs.min() / w, ys.min() / h, (np.ptp(xs) + 1) / w, (np.ptp(ys) + 1) / h])
    assert np.allclose(turn_box(areas[0], old, new), areas[1])


@pytest.mark.parametrize("fmt,text", [("DataMatrix", "1234T56T7654321"), ("Code128", "12345678"), ("QRCode", "ABC123")])
def test_codes_are_read_in_a_flipped_picture_and_found_where_they_are(fmt, text):
    code = cv2.copyMakeBorder(render_code(text, fmt, 6), 60, 60, 60, 200, cv2.BORDER_CONSTANT, value=255)
    image = cv2.cvtColor(code, cv2.COLOR_GRAY2BGR)
    straight, = scan_frame(bgr_frame(image)).detections
    for way in ALL:
        found, = scan_frame(way.frame(bgr_frame(image))).detections
        assert found.text == text
        m = way.matrix((image.shape[1], image.shape[0]))
        middle = np.mean(straight.corners, axis=0)
        assert np.hypot(*(np.mean(found.corners, axis=0) - (m @ (*middle, 1))[:2])) < 4


def test_a_learned_board_place_is_right_after_a_flip():
    class Code:
        rect = (0, 0, 1, 1)

        def __init__(self, corners):
            self.corners = corners

    corners = [(100, 100), (180, 110), (178, 130), (98, 120)]
    geometry = measure(BoardBox((190.0, 60.0), (200.0, 120.0), math.atan2(10, 80)), Code(corners))
    geometry["history"] = [dict(geometry)]
    flipped = mirrored(geometry)
    box = project(flipped, Code([(319 - x, y) for x, y in corners]))       # read in the same direction as before
    assert np.allclose(box.center, (319 - 190, 60)) and np.allclose(box.size, (200, 120))
    assert mirrored(flipped) == geometry and mirrored(None) is None


@pytest.mark.parametrize("top_view", ALL)
@pytest.mark.parametrize("bottom_view", ALL)
def test_a_calibration_and_the_bottom_crops_stay_right_however_the_views_are_turned(top_view, bottom_view):
    top, bottom = (800, 560), (640, 480)
    h = bottom_mapping(top, bottom)
    points = [(120, 100), (680, 104), (672, 460), (128, 452), (400, 280)]
    made = bc.fit(list(zip(points, bc.to_bottom(h, points))), top, bottom)
    turned = made.turned(top_view, bottom_view)
    assert turned.top_size == top_view.size(top) and turned.bottom_size == bottom_view.size(bottom)
    back = bc.Calibration.from_dict(turned.to_dict()).turned(Orientation(), Orientation())
    assert np.allclose(bc.to_bottom(back.h, points), bc.to_bottom(h, points), atol=0.01)

    # the crop shows the underside as the camera itself sees it (never as a mirror image)
    under = picture(*bottom)
    box = BoardBox((400.0, 280.0), (160.0, 220.0), 0.0)
    where = (top_view.matrix(top) @ (*box.center, 1))[:2]
    crop = bc.crop_bottom(bottom_view.apply(under), turned.h,
                          BoardBox(tuple(where), top_view.size(box.size), 0.0), flipped=bottom_view.flip)
    plain = bc.crop_bottom(under, made.h, box)
    same = [crop.shape == way.shape and float(np.mean(cv2.absdiff(crop, way)[4:-4, 4:-4])) < 12      # (up to a pixel of shift)
            for way in (np.rot90(plain, k).copy() for k in range(4))]
    assert sum(same) == 1


def test_the_turned_camera_keeps_one_turned_picture_for_everyone():
    class Camera:
        serial = "X"
        frame = bgr_frame(picture(), frame_id=1)

        def latest(self):
            return self.frame

    camera = TurnedCamera(Camera())
    assert camera.latest() is Camera.frame and camera.serial == "X"
    camera.orientation = Orientation(1)
    first, second = camera.latest(), camera.latest()
    assert first.data is second.data and first.width == SIZE[1] and first.frame_id == 1
    camera.orientation = Orientation(0, True)
    assert camera.latest().width == SIZE[0] and camera.latest().mirrored
