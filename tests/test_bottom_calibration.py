"""The bottom camera's calibration: one homography from the top picture to the
bottom picture (the glass is flat), fitted from places of one board, and each
board's bottom cut out of the bottom picture with it."""
import math

import cv2
import numpy as np
import pytest

import bottom_calibration as bc
from board_geometry import BoardBox, crop_board
from demo_source import bottom_mapping

TOP, BOTTOM = (2000, 1400), (2048, 1536)      # different cameras: different sizes
TRUE_H = bottom_mapping(TOP, BOTTOM)          # mirrored, turned 2 degrees, scaled, shifted
SPREAD = [(300, 250), (1700, 260), (1680, 1150), (320, 1130), (1000, 700), (650, 500), (1400, 900)]


def places(points, h=TRUE_H, noise=0.0, seed=0):
    rng = np.random.default_rng(seed)
    found = bc.to_bottom(h, points) + rng.normal(0, noise, (len(points), 2))
    return [(tuple(t), tuple(b)) for t, b in zip(points, found)]


def grid():
    return [(x, y) for x in np.linspace(0, TOP[0], 9) for y in np.linspace(0, TOP[1], 7)]


@pytest.mark.parametrize("count", [4, 6])
def test_the_fit_finds_the_mapping_from_4_or_more_places(count):
    calibration = bc.fit(places(SPREAD[:count], noise=0.8), TOP, BOTTOM, made="2026-12-20")
    off = np.linalg.norm(bc.to_bottom(calibration.h, grid()) - bc.to_bottom(TRUE_H, grid()), axis=1)
    assert off.max() < 4.0         # everywhere on the glass, even the corners outside the places: within a board's buffer
    assert calibration.used == (True,) * count and calibration.good
    assert calibration.error_px < 1.5
    assert calibration.summary().startswith(f"calibrated 2026-12-20: {count} places, error ")


def test_a_place_that_does_not_fit_is_left_out_from_5_places_on():
    found = places(SPREAD, noise=0.5)
    found[4] = (found[4][0], (found[4][1][0] + 150, found[4][1][1] - 90))   # a board found wrongly
    calibration = bc.fit(found, TOP, BOTTOM)
    assert calibration.used == (True, True, True, True, False, True, True)
    off = np.linalg.norm(bc.to_bottom(calibration.h, grid()) - bc.to_bottom(TRUE_H, grid()), axis=1)
    assert off.max() < 3.0 and calibration.error_px < 1.0
    assert "(1 left out - they did not fit)" in calibration.summary()


@pytest.mark.parametrize("points,why", [
    ([(300, 250), (700, 600), (1100, 950), (1500, 1300), (900, 775)], "in one line"),
    ([(900, 600), (1000, 610), (980, 700), (910, 690), (950, 650)], "too close together"),
])
def test_places_in_one_line_or_bunched_up_are_refused(points, why):
    with pytest.raises(bc.CalibrationError, match="too close together or in one line"):
        bc.fit(places(points), TOP, BOTTOM)


def test_fewer_than_4_places_or_places_that_contradict_each_other_are_refused():
    with pytest.raises(bc.CalibrationError, match="3 of at least 4 places"):
        bc.fit(places(SPREAD[:3]), TOP, BOTTOM)
    swapped = places(SPREAD[:4])
    swapped[0], swapped[1] = (swapped[0][0], swapped[1][1]), (swapped[1][0], swapped[0][1])   # two places mixed up
    with pytest.raises(bc.CalibrationError, match="do not fit together"):
        bc.fit(swapped, TOP, BOTTOM)


def test_it_is_stored_and_read_back_and_damage_means_none():
    calibration = bc.fit(places(SPREAD[:5], noise=0.5), TOP, BOTTOM, made="2026-12-20",
                         top_serial="TOP-1", bottom_serial="BOT-1")
    back = bc.Calibration.from_dict(calibration.to_dict())
    assert np.allclose(back.h, calibration.h) and back.top_size == TOP and back.bottom_size == BOTTOM
    assert np.allclose(np.array(back.places), np.array(calibration.places)) and back.used == calibration.used
    assert (back.made, back.top_serial, back.bottom_serial) == ("2026-12-20", "TOP-1", "BOT-1")
    for damaged in (None, {}, {"h": [[1, 0], [0, 1]], "top_size": [1, 1], "bottom_size": [1, 1]},
                    {**calibration.to_dict(), "h": "x"}, {**calibration.to_dict(), "top_size": [5]}):
        assert bc.Calibration.from_dict(damaged) is None


def test_it_says_when_it_does_not_fit_the_cameras_any_more():
    calibration = bc.fit(places(SPREAD[:5]), TOP, BOTTOM, top_serial="TOP-1", bottom_serial="BOT-1")
    assert calibration.problem_for(TOP, BOTTOM, "TOP-1", "BOT-1") is None
    assert calibration.problem_for(TOP, BOTTOM) is None                      # serials not known: sizes decide
    assert calibration.problem_for(TOP, (2448, 2048), "TOP-1", "BOT-1") == (
        "calibrated for 2000x1400 (top) and 2048x1536 (bottom) pictures, these are 2000x1400 and 2448x2048: "
        "calibrate again")
    assert calibration.problem_for(TOP, BOTTOM, "TOP-1", "BOT-2") == \
        "calibrated with another bottom camera (BOT-1, now BOT-2): calibrate again"


def underside_view(seed=3):
    """What the glass holds, seen from below but drawn in top picture pixels
    (as if looking through the boards): random texture plus a red mark."""
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (TOP[1] // 20, TOP[0] // 20, 3), dtype=np.uint8)
    return cv2.resize(small, TOP, interpolation=cv2.INTER_LINEAR)


def test_a_boards_bottom_is_cut_out_upright_at_the_bottom_cameras_resolution_and_turned_over():
    glass = underside_view()
    box = BoardBox((1200.0, 640.0), (420.0, 600.0), math.radians(8))
    # a red mark on the right of the board as the top camera sees it (through the board)
    cv2.circle(glass, (int(1200 + 150 * math.cos(math.radians(8))), int(640 + 150 * math.sin(math.radians(8)))),
               25, (0, 0, 255), -1)
    bottom = cv2.warpPerspective(glass, TRUE_H, BOTTOM, flags=cv2.INTER_LINEAR)
    calibration = bc.fit(places(SPREAD, noise=0.3), TOP, BOTTOM)

    crop = bc.crop_bottom(bottom, calibration.h, box)
    scale = bc.local_scale(TRUE_H, box.center)
    assert scale == pytest.approx(2048 / 2000 / 1.06, abs=0.01)          # the bottom camera's pixels, not the top's
    top_crop = crop_board(glass, box)                                    # 420 x 600, upright
    assert abs(crop.shape[1] - 420 * scale) <= 1 and abs(crop.shape[0] - 600 * scale) <= 1
    expected = cv2.flip(cv2.resize(top_crop, (crop.shape[1], crop.shape[0]), interpolation=cv2.INTER_AREA), 1)
    inner = (slice(6, -6), slice(6, -6))
    assert float(np.mean(cv2.absdiff(crop[inner], expected[inner]))) < 12      # the same spot of the glass

    red = np.argwhere((crop[..., 2] > 200) & (crop[..., 0] < 60) & (crop[..., 1] < 60))
    assert len(red) and red[:, 1].mean() < crop.shape[1] * 0.3          # turned over: the mark is on the left now


def test_with_the_wrong_mapping_the_crop_is_not_the_same_spot():
    # guards the test above: an identity mapping must fail it
    glass = underside_view()
    box = BoardBox((1200.0, 640.0), (420.0, 600.0), 0.0)
    bottom = cv2.warpPerspective(glass, TRUE_H, BOTTOM)
    crop = bc.crop_bottom(bottom, np.eye(3), box)
    expected = cv2.flip(crop_board(glass, box), 1)
    assert float(np.mean(cv2.absdiff(crop, expected))) > 30


def test_the_corners_of_a_board_in_the_bottom_picture():
    box = BoardBox((1000.0, 700.0), (400.0, 600.0), 0.0)
    quad = bc.bottom_quad(TRUE_H, box)
    assert quad.shape == (4, 2)
    assert np.allclose(quad, bc.to_bottom(TRUE_H, box.corners))
    # mirrored: the top's left edge is on the right in the bottom picture
    assert quad[0][0] > quad[1][0]
