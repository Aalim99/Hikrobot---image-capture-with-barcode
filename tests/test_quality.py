"""Image quality: the focus score and exposure, the learned reference, the
issues it gives, and how they reach the boards in view."""
import math

import cv2
import numpy as np
import pytest

import board_checks
import quality
from barcode_scanner import Detection, read_upright, scan_frame
from board_finder import find_separate_boards
from board_geometry import BoardBox, code_center
from board_layout import build_scan
from board_rules import classify
from board_tracker import BoardTracker, Scene, SceneBoard
from frame import BGR, Frame
from profiles import Profile
from quality import Quality
from synthetic_boards import cut_scene, panel_scene

SIX = [str(12349500 + i) for i in range(6)]


@pytest.fixture(scope="module")
def cut_image():
    image, _ = cut_scene(SIX, size=(2000, 1400), angles=[0] * 6)
    return image


def scan(image, panel=False):
    frame = Frame(image, BGR, frame_id=1, timestamp=0.0)
    profile = Profile(panel_enabled=panel)
    detections = scan_frame(frame).detections
    preview, scale = frame.preview(1600)
    outlines = None
    if not panel:
        seeds = [code_center(d) for d in classify(detections, profile).sn]
        outlines = find_separate_boards(preview, scale, seeds, profile.background_tolerance)
    result = build_scan(detections, profile, outlines, (frame.width, frame.height))
    return [quality.measure(frame, preview, scale, b) for b in result.boards]


def label(image):
    """The SN label of the first board, cut out."""
    detections = scan_frame(Frame(image, BGR, frame_id=1, timestamp=0.0)).detections
    x, y, w, h = next(d for d in detections if d.text == SIX[0]).rect
    return image[y - 10:y + h + 10, x - 10:x + w + 10]


# ---------- measuring ----------

def test_blur_drops_the_focus_score_but_light_does_not(cut_image):
    sharp = quality.focus_score(label(cut_image))
    assert quality.focus_score(cv2.GaussianBlur(label(cut_image), (0, 0), 0.8)) < 0.4 * sharp
    for gain in (0.5, 1.3):
        relit = np.clip(label(cut_image).astype(np.float32) * gain, 0, 255).astype(np.uint8)
        assert quality.focus_score(relit) == pytest.approx(sharp, rel=0.15)
    assert quality.focus_score(np.full((50, 50), 128, np.uint8)) == 0.0     # nothing to focus on


def tilted_label_score(angle, blur=0.0):
    """Sharpness of the first board's SN label, the boards lying at `angle` degrees."""
    image, truth = cut_scene(SIX[:2], size=(2000, 1000), cols=2, angles=[angle, angle])
    if blur:
        image = cv2.GaussianBlur(image, (0, 0), blur)
    frame = Frame(image, BGR, frame_id=1, timestamp=0.0)
    box = BoardBox(truth[0]["center"], truth[0]["size"], math.radians(-angle))
    code = next(d for d in read_upright(frame, box) if d.text == SIX[0])
    return quality.label_sharpness(frame, code)


def test_a_label_lying_at_an_angle_scores_like_a_straight_one():
    straight = tilted_label_score(5)
    for angle in (20, 35, -45):
        assert tilted_label_score(angle) == pytest.approx(straight, rel=0.15)
    assert tilted_label_score(35, blur=0.6) < 0.5 * tilted_label_score(35)    # and blur still shows


def test_the_label_area_turns_with_the_code():
    code = Detection("X", (0, 0, 0, 0), "Code128", ((100, 100), (200, 100), (200, 140), (100, 140)))
    assert quality.label_quad(code).tolist() == [[75, 90], [225, 90], [225, 150], [75, 150]]
    turned = Detection("X", (0, 0, 0, 0), "Code128", ((100, 100), (100, 0), (140, 0), (140, 100)))
    quad = quality.label_quad(turned)
    assert quad.min(axis=0).tolist() == [90, -25] and quad.max(axis=0).tolist() == [150, 125]
    line = Detection("X", (100, 100, 100, 0), "Code128", ((100, 100), (200, 100), (200, 100), (100, 100)))
    assert quality.label_quad(line) is None                         # only the line it was read along


def test_exposure_is_the_median_and_the_burnt_out_share():
    image = np.full((10, 10), 100, np.uint8)
    image[:3] = 255
    assert quality.exposure(image) == (100.0, 0.3)
    mask = np.zeros((10, 10), np.uint8)
    mask[5:] = 1
    assert quality.exposure(image, mask) == (100.0, 0.0)


def test_every_cut_board_is_measured_alike(cut_image):
    measured = scan(cut_image)
    assert len(measured) == 6 and all(q.on_board for q in measured)
    sharp = [q.sharpness for q in measured]
    assert min(sharp) > 0.85 * max(sharp)
    assert all(70 < q.brightness < 95 and q.clipped < 0.3 for q in measured)


def test_a_dark_or_blurred_picture_measures_so(cut_image):
    sharp = scan(cut_image)
    dark = scan(np.clip(cut_image.astype(np.float32) * 0.5, 0, 255).astype(np.uint8))
    blurred = scan(cv2.GaussianBlur(cut_image, (0, 0), 0.6))
    assert np.median([q.brightness for q in dark]) < 0.6 * np.median([q.brightness for q in sharp])
    assert np.median([q.sharpness for q in blurred]) < 0.5 * np.median([q.sharpness for q in sharp])


def test_without_an_outline_exposure_comes_from_round_the_label():
    image, _ = panel_scene(SIX, "PANEL-A", size=(2000, 1400))
    measured = scan(image, panel=True)
    assert measured and all(q is not None and not q.on_board and q.sharpness > 0 for q in measured)


# ---------- reference and issues ----------

GOOD = Quality(25.0, 80.0, 0.2)


def reference(n=quality.MIN_SAMPLES, q=GOOD):
    return quality.learn([q] * n)


def test_the_reference_is_the_median_of_the_last_good_boards():
    ref = quality.learn([Quality(20.0, 70.0, 0.1), Quality(30.0, 90.0, 0.3), Quality(25.0, 80.0, 0.2)])
    assert (ref["sharpness"], ref["brightness"], ref["clipped"], ref["samples"]) == (25.0, 80.0, 0.2, 3)
    more = quality.learn([Quality(25.0, 80.0, 0.2, on_board=False)] * 50, ref)
    assert more["samples"] == quality.KEEP
    assert more["brightness"] is None and more["sharpness"] == 25.0   # label-only samples teach no exposure
    assert quality.learn([], None) is None
    assert quality.current(ref)
    unmeasured = quality.learn([Quality(None, 80.0, 0.2, on_board=False)], ref)   # nothing to learn from
    assert unmeasured["samples"] == 3


def test_before_enough_boards_only_the_always_limits_apply():
    young = reference(quality.MIN_SAMPLES - 1)
    assert not quality.ready(young)
    assert quality.issues(Quality(5.0, 80.0, 0.2), young) == ()             # blurry, but nothing to compare with
    assert quality.issues(Quality(25.0, 20.0, 0.0), young) == ("too_dark",)
    assert quality.issues(Quality(25.0, 200.0, 0.5), young) == ("overexposed",)


@pytest.mark.parametrize("measured,expected", [
    (Quality(24.0, 82.0, 0.21), ()),
    (Quality(11.0, 82.0, 0.21), ("blurred",)),
    (Quality(24.0, 40.0, 0.0), ("too_dark",)),
    (Quality(24.0, 130.0, 0.25), ("too_bright",)),
    (Quality(24.0, 100.0, 0.40), ("overexposed",)),
    (Quality(10.0, 30.0, 0.0), ("blurred", "too_dark")),
    (Quality(None, 82.0, 0.21), ()),
])
def test_issues_against_a_learned_reference(measured, expected):
    assert quality.issues(measured, reference()) == expected


def test_label_only_measurements_are_only_judged_for_darkness_and_focus():
    ref = reference()
    assert quality.issues(Quality(24.0, 250.0, 0.9, on_board=False), ref) == ()
    assert quality.issues(Quality(24.0, 10.0, 0.0, on_board=False), ref) == ("too_dark",)
    assert quality.issues(Quality(10.0, 200.0, 0.5, on_board=False), ref) == ("blurred",)


def test_focus_percent_needs_a_reference():
    assert quality.focus_percent(Quality(20.0, 80.0, 0.2), reference()) == pytest.approx(80.0)
    assert quality.focus_percent(Quality(20.0, 80.0, 0.2), None) is None
    assert quality.focus_percent(Quality(None, 80.0, 0.2), reference()) is None


def test_one_jerky_scan_does_not_count():
    assert quality.combine([GOOD, Quality(5.0, 80.0, 0.2), GOOD]).sharpness == 25.0
    assert quality.combine([Quality(None, 60.0, 0.1), Quality(30.0, 70.0, 0.1)]) == Quality(30.0, 65.0, 0.1)
    assert quality.combine([None]) is None


# ---------- on the boards in view ----------

def _scene(*qualities):
    boards = tuple(SceneBoard(i, i, f"1234950{i}", "read", quality=q) for i, q in enumerate(qualities, start=1))
    return Scene(boards, None, "off", (), True, ("", tuple(b.sn for b in boards)))


def test_a_board_with_a_bad_picture_holds_the_capture():
    scene = board_checks.apply(_scene(GOOD, Quality(11.0, 80.0, 0.2), None), None, reference(), True)
    assert [b.issues for b in scene.boards] == [(), ("blurred",), ()]
    assert scene.problems == ("Board 2: image blurred - board or hand still moving? lens focus?",)
    assert not scene.complete
    assert [board_checks.quality_text(b) for b in scene.boards] == ["ok", "blurred", ""]


def test_switched_off_the_pictures_are_not_judged():
    scene = _scene(Quality(11.0, 10.0, 0.9))
    assert board_checks.apply(scene, None, reference(), False) is scene


def test_issue_labels_for_quality():
    assert board_checks.issue_text(("blurred", "too_dark")) == "BLURRED · TOO DARK"


def test_the_tracker_gives_each_board_the_median_of_its_last_scans():
    from board_geometry import BoardBox
    from board_layout import BoardObs, PanelScan
    tracker = BoardTracker(stable_reads=1)
    for t, sharp in enumerate((25.0, 26.0, 24.0, 4.0)):     # the latest frame was shaken
        obs = BoardObs(center=(100, 100), box=BoardBox((100, 100), (200, 300), 0), sn="12349500",
                       sn_candidates=("12349500",), quality=Quality(sharp, 80.0, 0.2))
        tracker.update(t * 0.1, PanelScan(boards=[obs]))
    assert tracker.scene().boards[0].quality.sharpness == 24.0     # median of 26, 24, 4
