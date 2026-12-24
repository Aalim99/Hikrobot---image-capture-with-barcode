"""The bottom boards paired with the top boards by the pattern they lie in. The
wrong SN's folder is worse than none: when it is not sure it must refuse."""
import math

import cv2
import numpy as np
import pytest

import bottom_calibration as bc
from board_finder import find_separate_boards
from board_geometry import BoardBox
from bottom_match import MatchError, match
from demo_source import BOTTOM_SIZE, bottom_mapping, underside
from frame import BGR, Frame
from orientation import Orientation
from synthetic_boards import cut_scene

TOP = (2000, 1400)
LIKE_TOP = Orientation(0, True)
UPSIDE_DOWN = Orientation(2, True)


def mapping(view=LIKE_TOP, tilt=0.0):
    h = view.matrix(BOTTOM_SIZE) @ bottom_mapping(TOP, BOTTOM_SIZE)
    lean = np.array([[1, 0, 0], [0, 1, 0], [tilt, tilt / 2, 1.0]])         # the cameras not quite square to the glass
    return lean @ h


def grid(cols, rows, size=(200, 320), jitter=0.0, seed=0):
    rng = np.random.default_rng(seed)
    return [BoardBox((TOP[0] * (c + 0.5) / cols + rng.normal(0, jitter), TOP[1] * (r + 0.5) / rows + rng.normal(0, jitter)),
                     size, math.radians(rng.normal(0, jitter / 10))) for r in range(rows) for c in range(cols)]


def below(boxes, h, noise=1.5, seed=0):
    """The boxes as found in the bottom picture, in another order."""
    rng = np.random.default_rng(seed)
    found = [BoardBox.from_points(bc.bottom_quad(h, b) + rng.normal(0, noise, (4, 2))) for b in boxes]
    order = rng.permutation(len(boxes))
    return [found[i] for i in order], {int(i): k for k, i in enumerate(order)}


@pytest.mark.parametrize("cols,rows", [(1, 1), (2, 1), (1, 3), (3, 2), (5, 4)])
@pytest.mark.parametrize("tilt", [0.0, 2e-5])
def test_every_board_is_paired_with_itself(cols, rows, tilt):
    top = grid(cols, rows, size=(200, 240), jitter=8)
    h = mapping(tilt=tilt)
    bottom, truth = below(top, h)
    found = match(top, bottom)
    assert dict(found.pairs) == truth
    for box in top:                     # its bottom outline is its top outline
        assert np.linalg.norm(bc.bottom_quad(found.h, box) - bc.bottom_quad(h, box), axis=1).max() < 12


def test_a_board_missing_in_the_bottom_picture_gets_its_place_from_the_others():
    top, h = grid(3, 2), mapping()
    bottom, truth = below(top, h)
    del bottom[truth[4]]
    found = match(top, bottom)
    assert len(found.pairs) == 5 and 4 not in dict(found.pairs)
    assert np.linalg.norm(bc.bottom_quad(found.h, top[4]) - bc.bottom_quad(h, top[4]), axis=1).max() < 12
    assert found.summary().endswith("5 of 6 outlines found, 1 placed from the others")


def test_dust_and_cables_do_not_disturb():
    top, h = grid(3, 2, jitter=10), mapping()
    bottom, truth = below(top, h)
    bottom += [BoardBox((900.0, 760.0), (60.0, 40.0), 0.3), BoardBox((60.0, 700.0), (30.0, 900.0), 0.0)]
    assert dict(match(top, bottom).pairs) == truth


@pytest.mark.parametrize("gone", [(0, 3), (2, 5)])
def test_a_missing_column_fits_in_two_ways_and_is_refused(gone):
    top = grid(3, 2)
    bottom, truth = below(top, mapping())
    bottom = [b for k, b in enumerate(bottom) if k not in [truth[g] for g in gone]]
    with pytest.raises(MatchError, match="more than one way"):
        match(top, bottom)


def test_a_view_turned_the_wrong_way_is_noticed_when_the_pattern_shows_it():
    top = grid(3, 2)[:5]                                        # five boards: the empty corner tells
    with pytest.raises(MatchError, match="rotate / flip the bottom view"):
        match(top, below(top, mapping(UPSIDE_DOWN))[0])


@pytest.mark.parametrize("top,bottom,why", [
    ([], grid(2, 1), "no board outline in the top"),
    (grid(2, 1), [], "no board outline found in the bottom"),
    (grid(1, 1), grid(2, 1), "1 board in the top picture but 2 outlines"),
    (grid(3, 2), grid(1, 1), "do not|does not"),
    (grid(3, 2), [BoardBox((300.0 * i, 200.0), (200.0, 320.0), 0.0) for i in range(6)], "do not|more than one"),
])
def test_what_cannot_be_the_same_boards_is_refused(top, bottom, why):
    with pytest.raises(MatchError, match=why):
        match(top, bottom)


def test_never_a_wrong_board_however_many_outlines_are_missing():
    """Random trays with boards missing from the bottom: right or refused, never wrong."""
    rng = np.random.default_rng(5)
    right = 0
    for trial in range(150):
        cols, rows = int(rng.integers(1, 5)), int(rng.integers(1, 4))
        top = grid(cols, rows, jitter=float(rng.choice([0, 5, 15])), seed=trial)
        bottom, truth = below(top, mapping(), noise=3, seed=trial)
        lost = set(rng.choice(len(top), int(rng.integers(0, max(1, len(top) // 2) + 1)), replace=False).tolist())
        kept = [k for i, k in truth.items() if i not in lost]
        places = {k: n for n, k in enumerate(kept)}
        try:
            found = match(top, [bottom[k] for k in kept])
        except MatchError:
            continue
        assert all(places[truth[i]] == j for i, j in found.pairs), (trial, cols, rows, lost)
        right += 1
    assert right > 75


def test_with_the_outlines_really_found_in_both_pictures():
    sns = [str(12349500 + i) for i in range(6)]
    image, truth = cut_scene(sns, size=TOP, angles=[0, 12, -8, 5, -15, 3])
    bottom = cv2.warpPerspective(underside(image), mapping(), BOTTOM_SIZE, borderValue=(245, 245, 245))
    top_boxes = find_separate_boards(*Frame(image, BGR).preview(1600))
    found = match(top_boxes, find_separate_boards(*Frame(bottom, BGR).preview(1600)))
    assert len(found.pairs) == 6
    for box in top_boxes:
        assert np.linalg.norm(bc.to_bottom(found.h, box.corners) - bc.bottom_quad(mapping(), box), axis=1).max() < 10


def round_board(centre, turn):
    """The outline of a board about as wide as it is long, with uneven sides."""
    angles = np.linspace(0, 2 * np.pi, 72, endpoint=False)
    r = 130 + 10 * np.cos(2 * angles) + 7 * np.cos(3 * angles + 0.5)
    points = np.stack([r * np.cos(angles), r * np.sin(angles)], axis=1)
    c, s = math.cos(turn), math.sin(turn)
    return points @ np.array([[c, s], [-s, c]]) + centre


def test_round_boards_match_however_the_rectangle_round_them_lies():
    """The rectangle round a round board jumps between angles from one frame to
    the next, in each picture on its own: the match must not come and go with it."""
    outlines = [round_board((760, 830), 0.3), round_board((1210, 860), -0.1), round_board((1080, 1200), 1.6)]
    h = mapping()
    angles = np.radians(range(0, 90, 15))

    def boxes(shapes, axis):
        found = []
        for points in shapes:                  # the rectangle at this angle, as good as any other
            u, v = np.array([math.cos(axis), math.sin(axis)]), np.array([-math.sin(axis), math.cos(axis)])
            a, b = points @ u, points @ v
            middle = u * (a.min() + a.max()) / 2 + v * (b.min() + b.max()) / 2
            found.append(BoardBox(tuple(middle), (float(np.ptp(a)), float(np.ptp(b))), axis))
        return found

    under = [bc.to_bottom(h, points) for points in outlines]
    for top_axis in angles:
        for bottom_axis in angles:
            found = match(boxes(outlines, top_axis), boxes(under, bottom_axis))
            assert found.pairs == ((0, 0), (1, 1), (2, 2))
            buffer = 0.10 * 260 * bc.local_scale(h, (1000, 1000))         # what a saved crop has to spare all round
            for points in outlines:
                off = np.linalg.norm(bc.to_bottom(found.h, points) - bc.to_bottom(h, points), axis=1)
                assert off.max() < buffer
