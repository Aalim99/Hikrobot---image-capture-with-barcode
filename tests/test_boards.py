"""Multi-board reading: rules, outlines, geometry, layout and tracking.

Scenes come from synthetic_boards (drawn boards whose labels carry the SN
plus another code that is NOT the SN), decoded with the real barcode reader.
"""
import math

import cv2
import numpy as np
import pytest

import board_finder
import board_geometry
import board_reader
from barcode_scanner import Detection, formats_for, scan_frame
from board_geometry import BoardBox
from board_layout import BoardObs, PanelScan, build_scan, reading_order
from board_rules import classify, is_2d
import alerts
import annotate
from board_tracker import BoardTracker, with_buffer
from frame import Frame
from profiles import Profile, pattern_for
from synthetic_boards import PCB, _paste, cut_scene, make_board, panel_scene, render_code, strip_scene

SNS = [f"1234952{i}" for i in range(6)]
PREVIEW = 1600


def decode(image):
    return scan_frame(Frame(image, "BGR8"), None, check_unreadable=False).detections


def preview(image):
    scale = PREVIEW / max(image.shape[:2])
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), scale


def outlines(image, detections=(), tolerance=18.0, seeds=None):
    """Board outlines, seeded like the app does: one seed per board = its SN
    code, and every code read passed in (the labels under them are board)."""
    small, scale = preview(image)
    if seeds is None:
        seeds = [board_geometry.code_center(d) for d in classify(detections, Profile()).sn]
    return board_finder.find_separate_boards(small, scale, seeds, tolerance, codes=detections)


def truth_box(t):
    return BoardBox(t["center"], t["size"], math.radians(-t["angle"]))


def iou(a, b):
    area, _ = cv2.intersectConvexConvex(a.corners, b.corners)
    return area / (a.area + b.area - area)


def nearest(boxes, point):
    return min(boxes, key=lambda b: math.hypot(b.center[0] - point[0], b.center[1] - point[1]))


# ---------- rules ----------

@pytest.mark.parametrize("name,expected", [
    ("QRCode", True), ("DataMatrix", True), ("Aztec", True), ("PDF417", True), ("QRCODE", True),
    ("QR-Code", True), ("MicroQRCode", True), ("MicroPDF417", True), ("Code128", False), ("EAN13", False),
    ("ITF", False), ("LINEAR", False),
])
def test_2d_or_1d(name, expected):
    assert is_2d(name) is expected


def _det(text, sym="Code128", center=(100, 100)):
    x, y = center
    return Detection(text, (x - 50, y - 5, 100, 10), sym, ((x - 50, y), (x + 50, y), (x + 50, y + 2), (x - 50, y + 2)))


def test_only_the_code_matching_the_profile_is_the_sn():
    codes = [_det("12349524"), _det("7654321"), _det("PN1000001"), _det("UPN-SAMPLE-0001"),
             _det("1234T56T7654321-000626", "DataMatrix")]
    result = classify(codes, Profile())
    assert [d.text for d in result.sn] == ["12349524"]
    assert [d.text for d in result.panel] == ["1234T56T7654321-000626"]
    assert len(result.other) == 3


def test_panel_code_is_ignored_when_panel_mode_is_off():
    result = classify([_det("PANEL-1", "QRCode")], Profile(panel_enabled=False))
    assert result.panel == [] and len(result.other) == 1


def test_2d_board_sn_and_2d_panel_are_told_apart_by_pattern():
    profile = Profile(board_code="2d", sn_pattern=r"^SN\d{6}$", panel_pattern=r"^PNL-")
    codes = [_det("SN123456", "DataMatrix"), _det("PNL-77", "QRCode"), _det("12349524"), _det("JUNK", "QRCode")]
    result = classify(codes, profile)
    assert [d.text for d in result.sn] == ["SN123456"]
    assert [d.text for d in result.panel] == ["PNL-77"]
    assert {d.text for d in result.other} == {"12349524", "JUNK"}


def test_an_invalid_pattern_matches_nothing_instead_of_crashing():
    assert classify([_det("12349524")], Profile(sn_pattern="([")).sn == []


# ---------- board outlines (cut boards) ----------

def test_every_cut_board_is_found_with_its_outline():
    image, truth = cut_scene(SNS, angles=[-6, 4, 0, 7, -3, 2])
    boxes = outlines(image, decode(image))
    assert len(boxes) == 6
    for t in truth:
        assert iou(truth_box(t), nearest(boxes, t["center"])) > 0.9


def test_a_board_with_an_unreadable_label_is_still_found():
    image, truth = cut_scene(SNS, unreadable=("12349523",))
    detections = decode(image)
    assert "12349523" not in {d.text for d in detections}
    boxes = outlines(image, detections)
    assert len(boxes) == 6
    missing = next(t for t in truth if t["sn"] == "12349523")
    assert iou(truth_box(missing), nearest(boxes, missing["center"])) > 0.9


@pytest.mark.parametrize("background", [(40, 40, 40), (200, 120, 60), (230, 230, 230)])
def test_works_on_other_plain_backgrounds(background):
    image, truth = cut_scene(SNS[:3], background=background, cols=3, angles=[0, 3, -3])
    boxes = outlines(image, decode(image))
    assert len(boxes) == 3


def mixed_tray(big_center, big_size=(660, 1000), size=(3600, 2000)):
    """Three labelled boards and one board of another kind, 4 times their
    area and with no readable code (like a memory module among strips)."""
    canvas = np.full((size[1], size[0], 3), 245, np.uint8)
    truth = []
    for i, (x, angle) in enumerate([(450, -5), (1100, 3), (1750, 6)]):
        board = make_board(SNS[i], seed=i + 1)
        _paste(canvas, board, (x, 1000), angle)
        truth.append({"sn": SNS[i], "center": (x, 1000), "size": (board.shape[1], board.shape[0]), "angle": angle})
    big = make_board("12349599", size=big_size, readable=False, seed=9)
    _paste(canvas, big, big_center, 8)
    truth.append({"sn": None, "center": big_center, "size": big_size, "angle": 8})
    return canvas, truth


def test_a_bigger_kind_of_board_lying_wholly_in_the_picture_is_found():
    image, truth = mixed_tray((2800, 1000))
    detections = decode(image)
    assert {d.text for d in detections} >= set(SNS[:3])
    boxes = outlines(image, detections)
    assert len(boxes) == 4
    for t in truth:
        assert iou(truth_box(t), nearest(boxes, t["center"])) > 0.9


def test_something_big_coming_in_from_the_edge_is_not_a_board():
    image, truth = mixed_tray((3450, 1000))      # runs off the right edge, like a hand reaching in
    boxes = outlines(image, decode(image))
    assert len(boxes) == 3
    for t in truth[:3]:
        assert iou(truth_box(t), nearest(boxes, t["center"])) > 0.9


def test_a_blob_over_a_quarter_of_the_picture_is_never_a_board():
    image, _ = mixed_tray((2750, 1000), big_size=(1400, 1500))      # 2.1 M px of 7.2 M, wholly inside
    assert len(outlines(image, decode(image))) == 3


@pytest.mark.parametrize("turned", [True, False])
def test_a_white_label_right_across_a_strip_board_does_not_cut_it_in_two(turned):
    # on a white tray the label is "background": without the codes the
    # board falls apart into the two ends (and the codes in between)
    image, truth = strip_scene(SNS[:4], angles=[0, 4, -3, 6], turned=turned)
    detections = decode(image)
    assert {d.text for d in detections} >= set(SNS[:4])
    small, scale = preview(image)
    seeds = [board_geometry.code_center(d) for d in classify(detections, Profile()).sn]
    assert len(board_finder.find_separate_boards(small, scale, seeds)) > 4     # what it did before
    boxes = outlines(image, detections)
    assert len(boxes) == 4
    for t in truth:
        assert iou(truth_box(t), nearest(boxes, t["center"])) > 0.9


def test_strip_boards_with_a_label_across_each_get_their_own_sn():
    image, truth = strip_scene(SNS[:4], angles=[0, 4, -3, 6])
    read = read_boards(image)
    assert sorted(b.sn for b in read.scan.boards) == sorted(SNS[:4])
    for board in read.scan.boards:
        assert board.box is not None and board.box.contains(board_geometry.code_center(board.sn_code))
        t = next(t for t in truth if t["sn"] == board.sn)
        assert iou(truth_box(t), board.box) > 0.9


def test_the_same_sn_read_twice_does_not_split_its_board():
    image, truth = cut_scene(SNS[:3], size=(2000, 1200), cols=3, angles=[0, 3, -3])
    detections = decode(image)
    sn = next(d for d in detections if d.text == SNS[1])
    shift = board_geometry.code_length(sn) * 0.7      # a second scan line further along the bars
    twice = Detection(sn.text, sn.rect, sn.symbology, tuple((x, y + shift) for x, y in sn.corners))
    both = detections + [twice]
    raw = [board_geometry.code_center(d) for d in classify(both, Profile()).sn]
    assert len(outlines(image, both, seeds=raw)) == 4          # two seeds split the board
    small, scale = preview(image)
    boxes = board_reader.BoardReader._outlines(both, small, scale, Profile(panel_enabled=False), None)
    assert len(boxes) == 3
    for t in truth:
        assert iou(truth_box(t), nearest(boxes, t["center"])) > 0.9


def touching_boards():
    """Two straight boards side by side, the second pushed against the first."""
    image, truth = cut_scene(SNS[:2], size=(1400, 900), cols=2, angles=[0, 0])
    shift = int(truth[1]["center"][0] - truth[0]["center"][0] - truth[0]["size"][0]) - 2
    m = np.float32([[1, 0, -shift], [0, 1, 0]])
    right = cv2.warpAffine(image, m, (image.shape[1], image.shape[0]), borderValue=(245, 245, 245))
    combined = image.copy()
    half = int(truth[0]["center"][0] + truth[0]["size"][0] / 2) + 1
    combined[:, half:] = right[:, half:]
    return combined


def test_touching_boards_are_split_by_their_codes():
    combined = touching_boards()
    boxes = outlines(combined, decode(combined))
    assert len(boxes) == 2


def test_the_colour_distance_is_the_one_worked_out_pixel_by_pixel():
    image, _ = cut_scene(SNS, size=(1600, 1000), angles=[0, 30, -40, 0, 50, 0])
    image[::3] = np.random.default_rng(5).integers(0, 256, image[::3].shape, dtype=np.uint8)   # every colour
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    ref = board_finder._background_colour(lab, 10)
    diff = (lab.astype(np.float32) - ref) * np.array(board_finder.LAB_WEIGHTS, np.float32)
    distance = np.sqrt((diff ** 2).sum(axis=2))
    for tolerance in (10.0, 18.0, 30.0):
        assert np.array_equal(board_finder._differs(lab, ref, tolerance), (distance > tolerance).astype(np.uint8))


def _outlines_on_the_whole_picture(image, scale, seeds, tolerance=18.0):
    """find_separate_boards working on the whole picture for every blob (as it did before 1.6.1)."""
    h, w = image.shape[:2]
    fg = board_finder.foreground_mask(image, tolerance)
    small = [(x * scale, y * scale) for x, y in seeds if 0 <= x * scale < w and 0 <= y * scale < h]
    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    blobs = []
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] < board_finder.MIN_AREA_FRACTION * h * w:
            continue
        blob = (labels == label).astype(np.uint8)
        inside = [s for s in small if blob[int(s[1]), int(s[0])]]
        if len(inside) >= 2:
            radius = max(2, int(min(h, w) * 0.01))
            blobs += [(part, True) for part in board_finder._split_by_seeds(blob, inside, radius) if part.any()]
        else:
            blobs.append((blob, bool(inside)))
    areas = np.array([float(b.sum()) for b, _ in blobs])
    typical = float(np.median(areas[[s for _, s in blobs]]))
    boxes = []
    for (blob, _), area in zip(blobs, areas):
        if board_finder.SIZE_RANGE[0] * typical <= area <= board_finder.SIZE_RANGE[1] * typical:
            contour = max(cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
            boxes.append(BoardBox.from_points(contour, source="outline").scaled(1.0 / scale))
    return boxes


def _turned(image, seeds, angle, border=(250, 200)):
    """The picture turned by `angle` on a wider background, and where the seeds went."""
    image = cv2.copyMakeBorder(image, border[0], border[0], border[1], border[1], cv2.BORDER_CONSTANT,
                               value=(245, 245, 245))
    h, w = image.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    turned = cv2.warpAffine(image, m, (w, h), borderValue=(245, 245, 245))
    return turned, [tuple(m @ (x + border[1], y + border[0], 1.0)) for x, y in seeds]


@pytest.mark.parametrize("angle", [0, 15, -40])
def test_each_blob_worked_on_in_its_own_part_gives_the_outlines_of_the_whole_picture(angle):
    straight = touching_boards()
    seeds = [board_geometry.code_center(d) for d in decode(straight) if d.text in SNS]
    image, seeds = _turned(straight, seeds, angle)
    for scale in (1.0, 0.5):
        small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        found = board_finder.find_separate_boards(small, scale, seeds)
        assert len(found) == 2       # split by the watershed
        assert [(b.center, b.size, b.axis) for b in found] == \
               [(b.center, b.size, b.axis) for b in _outlines_on_the_whole_picture(small, scale, seeds)]


# ---------- boards lying at an angle (board_reader) ----------

def read_boards(image, reader=None, budget=10.0):
    frame = Frame(image, "BGR8")
    preview, scale = frame.preview(PREVIEW)
    return (reader or board_reader.BoardReader()).read(frame, preview, scale, Profile(panel_enabled=False),
                                                       budget=budget)


def test_boards_at_steep_angles_are_read_once_turned_upright():
    image, truth = cut_scene(SNS, size=(2400, 1500), angles=[30, -40, 25, 50, -35, 45])
    assert not {d.text for d in decode(image)} & set(SNS)          # nothing straight-on
    read = read_boards(image)
    assert sorted(b.sn for b in read.scan.boards) == sorted(SNS) and len(read.upright) == 6
    for board in read.scan.boards:
        assert board.box.contains(board_geometry.code_center(board.sn_code))
        t = next(t for t in truth if t["sn"] == board.sn)
        assert board.box.contains(t["center"])


def test_with_no_time_to_spare_each_scan_turns_the_next_board_upright():
    image, _ = cut_scene(SNS, size=(2400, 1500), angles=[30, -40, 25, 50, -35, 45])
    reader = board_reader.BoardReader()
    seen = []
    for _ in SNS:
        read = read_boards(image, reader, budget=0)
        assert len(read.upright) == 1
        seen += [b.sn for b in read.scan.boards if b.sn]
    assert sorted(seen) == sorted(SNS)


def test_touching_boards_at_an_angle_are_split_once_both_are_read():
    image = cv2.copyMakeBorder(touching_boards(), 250, 250, 200, 200, cv2.BORDER_CONSTANT, value=(245, 245, 245))
    h, w = image.shape[:2]
    image = cv2.warpAffine(image, cv2.getRotationMatrix2D((w / 2, h / 2), -40, 1.0), (w, h),
                           borderValue=(245, 245, 245))
    read = read_boards(image)
    assert sorted(b.sn for b in read.scan.boards) == SNS[:2]
    assert all(b.sn_candidates == (b.sn,) and b.box.contains(board_geometry.code_center(b.sn_code))
               for b in read.scan.boards)


def test_boards_partly_read_straight_on_are_completed_upright():
    # around 20 degrees some SNs are still read straight-on, the others only upright
    image, _ = cut_scene(SNS, size=(2400, 1500), angles=[20, 18, 22, 16, 24, 20])
    read = read_boards(image)
    assert sorted(b.sn for b in read.scan.boards) == sorted(SNS) and 0 < len(read.upright) < 6


def test_a_code_already_read_straight_on_is_not_added_twice():
    # board 3's SN cannot be read at all; its other code (the PN) is read straight-on
    image, _ = cut_scene(SNS, size=(2400, 1500), unreadable=(SNS[2],), angles=[0] * 6)
    read = read_boards(image)
    unread = [b for b in read.scan.boards if not b.sn]
    assert len(unread) == 1 and [d.text for d in unread[0].codes] == ["PN1000001"]
    assert read.upright == []        # turned upright, nothing new was read


def test_boards_read_straight_on_are_not_read_again():
    image, _ = cut_scene(SNS, size=(2400, 1500), angles=[0, 3, -3, 2, -2, 0])
    read = read_boards(image)
    assert sorted(b.sn for b in read.scan.boards) == sorted(SNS) and read.upright == []


# ---------- reading only the barcode types the product needs (board_reader) ----------

def _limited():
    """Reading only some barcode types needs zxing-cpp 3 (its "AllLinear" group)."""
    zxingcpp = pytest.importorskip("zxingcpp")
    if not hasattr(zxingcpp.BarcodeFormat, "AllLinear"):
        pytest.skip("zxing-cpp older than 3.0 reads every barcode type")


def _spy(monkeypatch, name):
    """Record the `formats` every call of board_reader.<name> is given."""
    calls, real = [], getattr(board_reader, name)

    def spy(*args, formats=None, **kwargs):
        calls.append(formats)
        return real(*args, formats=formats, **kwargs)

    monkeypatch.setattr(board_reader, name, spy)
    return calls


def _read(reader, image, profile, now, **kwargs):
    frame = Frame(image, "BGR8")
    small, scale = frame.preview(PREVIEW)
    return reader.read(frame, small, scale, profile, now=now, **kwargs)


def test_once_every_board_is_read_a_scan_reads_only_the_products_barcode_types(monkeypatch):
    _limited()
    image, _ = cut_scene(SNS, size=(2400, 1500), angles=[0] * 6)
    profile, reader = Profile(panel_enabled=False), board_reader.BoardReader()
    calls = _spy(monkeypatch, "scan_frame")
    reads = [_read(reader, image, profile, now=0),                  # nothing known yet: every type
             _read(reader, image, profile, now=1),                  # every board read: only 1D types
             _read(reader, image, profile, now=2, show_all=True)]   # the "Show every barcode" setup aid
    assert calls == [None, formats_for("1d", False), None]
    assert [r.full for r in reads] == [True, False, True]
    assert all(sorted(b.sn for b in r.scan.boards) == sorted(SNS) for r in reads)


def test_boards_at_an_angle_are_turned_upright_and_read_with_only_the_products_types(monkeypatch):
    _limited()
    image, _ = cut_scene(SNS[:3], size=(2400, 1500), angles=[30, -40, 50])
    profile, reader = Profile(panel_enabled=False), board_reader.BoardReader()
    _read(reader, image, profile, now=0, budget=10.0)
    calls = _spy(monkeypatch, "read_upright")
    read = _read(reader, image, profile, now=1, budget=10.0)
    assert not read.full and sorted(b.sn for b in read.scan.boards) == sorted(SNS[:3])
    assert calls == [formats_for("1d", False)] * 3


@pytest.mark.parametrize("expected,full", [(3, [True, False, False, False, False]),    # all there: never again
                                           (4, [True, False, False, True, False])])    # one missing: every 3 s
def test_every_type_is_read_again_every_few_seconds_only_while_something_is_missing(expected, full):
    _limited()
    image, _ = cut_scene(SNS[:3], size=(2400, 1500), angles=[0] * 3)
    profile, reader = Profile(panel_enabled=False, expected_boards=expected), board_reader.BoardReader()
    assert [_read(reader, image, profile, now).full for now in (0, 1, 2, 3.5, 4)] == full


def test_a_panel_code_of_another_type_is_found_within_seconds_and_read_from_then_on():
    _limited()
    image, _ = cut_scene(SNS[:3], size=(2400, 1500), angles=[0] * 3)
    pdf417 = cv2.cvtColor(render_code("PANEL-0002", "PDF417", 2), cv2.COLOR_GRAY2BGR)
    image[80:80 + pdf417.shape[0], 80:80 + pdf417.shape[1]] = pdf417
    profile, reader = Profile(name="PDF417 panel", panel_enabled=True), board_reader.BoardReader()

    assert _read(reader, np.full_like(image, 245), profile, now=0).full    # the first scan reads every type
    fast = _read(reader, image, profile, now=1)          # only the product's types: no panel code
    assert not fast.full and fast.scan.panel is None and len(fast.scan.boards) == 3
    found = _read(reader, image, profile, now=3.5)       # missing for 3 s: every type once
    assert found.full and found.scan.panel.text == "PANEL-0002" and found.learned == ["PDF417"]
    after = _read(reader, image, profile, now=4)         # PDF417 is one of the product's types now
    assert not after.full and after.scan.panel.text == "PANEL-0002" and after.learned == []
    assert reader.formats(Profile(name="Another product", panel_enabled=True)) == formats_for("1d", True)


def test_an_empty_background_has_no_boards():
    image = np.full((900, 1200, 3), 245, np.uint8)
    cv2.circle(image, (600, 450), 4, (0, 0, 0), -1)     # a speck of dust
    assert outlines(image) == []


# ---------- geometry ----------

def test_box_corners_and_contains():
    box = BoardBox((100, 100), (60, 20), math.radians(30))
    assert box.contains((100, 100)) and not box.contains((140, 100))
    rebuilt = BoardBox.from_points(box.corners)
    assert iou(box, rebuilt) > 0.98


def test_crop_turns_a_tilted_board_upright_and_keeps_it_whole():
    image = np.full((600, 800, 3), 255, np.uint8)
    box = BoardBox((400, 300), (300, 120), math.radians(12))
    cv2.fillPoly(image, [box.corners.astype(np.int32)], (0, 0, 255))
    crop = board_geometry.crop_board(image, box, margin=0.05)
    h, w = crop.shape[:2]
    assert abs(w - 330) <= 2 and abs(h - 132) <= 2
    inner = crop[int(h * 0.15):int(h * 0.85), int(w * 0.1):int(w * 0.9)]
    assert (inner[:, :, 2] > 200).mean() > 0.97 and (inner[:, :, 0] < 60).mean() > 0.97


def test_the_upright_transform_maps_back_onto_the_board():
    box = BoardBox((420, 310), (300, 120), math.radians(-37))
    matrix, out_w, out_h = board_geometry.upright_transform(box, margin=0)
    assert (out_w, out_h) == (300, 120)
    back = cv2.invertAffineTransform(matrix)
    upright_corners = np.float32([[0, 0], [out_w, 0], [out_w, out_h], [0, out_h]])
    in_frame = cv2.transform(upright_corners.reshape(-1, 1, 2), back).reshape(-1, 2)
    centre = cv2.transform(np.float32([[[out_w / 2, out_h / 2]]]), back)[0, 0]
    assert np.allclose(centre, box.center, atol=0.5)
    # the upright picture's corners are the board's corners, in the same order
    assert np.allclose(in_frame, box.corners, atol=0.5)


def test_crop_never_turns_a_board_more_than_45_degrees():
    image = np.zeros((400, 400, 3), np.uint8)
    portrait = BoardBox((200, 200), (300, 100), math.radians(88))   # really an upright portrait board
    crop = board_geometry.crop_board(image, portrait, margin=0)
    assert crop.shape[0] > crop.shape[1]


def test_learned_geometry_places_the_board_from_its_code_alone():
    box = BoardBox((500, 400), (300, 700), math.radians(-90 + 5))
    theta = math.radians(5)
    cx, cy = 450, 520
    det = Detection("12349524", (0, 0, 1, 1), "Code128",
                    ((cx - 60 * math.cos(theta), cy - 60 * math.sin(theta)),
                     (cx + 60 * math.cos(theta), cy + 60 * math.sin(theta)), (0, 0), (0, 0)))
    geometry = board_geometry.learn([board_geometry.measure(box, det)])
    placed = board_geometry.project(geometry, det)
    assert placed.source == "learned" and iou(placed, box) > 0.98


def test_no_code_direction_means_no_projection():
    det = Detection("12349524", (0, 0, 10, 10), "Code128")
    assert board_geometry.measure(BoardBox((0, 0), (1, 1), 0), det) is None
    assert board_geometry.project({"dx": 0, "dy": 0, "w": 1, "h": 1}, det) is None


def test_learning_keeps_a_bounded_history_and_uses_the_median():
    samples = [{"dx": 10.0, "dy": 0.0, "w": 100.0, "h": 50.0}] * 5 + [{"dx": 999.0, "dy": 0.0, "w": 100.0, "h": 50.0}]
    geometry = board_geometry.learn(samples)
    assert geometry["dx"] == 10.0 and geometry["samples"] == 6
    many = board_geometry.learn(samples * 20, geometry, keep=40)
    assert many["samples"] == 40


# ---------- layout ----------

def test_one_sn_per_board_numbered_left_to_right_with_the_panel_code():
    image, _ = panel_scene(SNS)
    scan = build_scan(decode(image), Profile())
    assert scan.strategy == "codes"
    assert [b.sn for b in scan.boards] == SNS
    assert scan.panel is not None and scan.panel.text == "PANEL-0001"


def test_grid_is_numbered_row_by_row_from_the_top_left():
    image, truth = panel_scene(SNS, cols=3)
    scan = build_scan(decode(image), Profile())
    expected = [t["sn"] for t in sorted(truth, key=lambda t: (round(t["center"][1]), t["center"][0]))]
    assert [b.sn for b in scan.boards] == expected


def test_reading_order_tolerates_a_slightly_crooked_row():
    rng = np.random.default_rng(0)
    boards = [BoardObs(center=(100 + i * 300, 500 + rng.uniform(-60, 60)), box=BoardBox((0, 0), (250, 500), 0))
              for i in range(6)]
    ordered = reading_order(list(reversed(boards)))
    assert [b.center[0] for b in ordered] == sorted(b.center[0] for b in boards)


def test_outlines_give_every_cut_board_a_box_and_mark_the_unread_one():
    image, truth = cut_scene(SNS, unreadable=("12349523",))
    detections = decode(image)
    scan = build_scan(detections, Profile(panel_enabled=False), outlines(image, detections))
    assert scan.strategy == "outlines" and len(scan.boards) == 6
    assert all(b.box is not None for b in scan.boards)
    assert sorted(b.sn for b in scan.boards if b.sn) == sorted(set(SNS) - {"12349523"})
    unread = [b for b in scan.boards if b.sn is None]
    assert len(unread) == 1
    expected = next(t for t in truth if t["sn"] == "12349523")
    assert math.hypot(unread[0].center[0] - expected["center"][0], unread[0].center[1] - expected["center"][1]) < 30
    # the other code on each label is never taken as the SN
    assert all(b.sn != "PN1000001" for b in scan.boards)


def _learned_profile():
    image, _ = cut_scene(SNS, angles=[0, 0, 0, 0, 0, 0])
    detections = decode(image)
    scan = build_scan(detections, Profile(panel_enabled=False), outlines(image, detections))
    samples = [board_geometry.measure(b.box, b.sn_code) for b in scan.boards if b.sn_code is not None]
    return Profile(geometry=board_geometry.learn(samples))


def test_learned_geometry_gives_panel_boards_their_outline():
    profile = _learned_profile()
    image, truth = panel_scene(SNS)
    scan = build_scan(decode(image), profile)
    assert scan.strategy == "learned"
    for board, t in zip(scan.boards, truth):
        assert board.sn == t["sn"]
        assert iou(board.box, truth_box(t)) > 0.85


def test_a_gap_in_a_learned_row_is_an_unread_board():
    profile = _learned_profile()
    image, truth = panel_scene(SNS, unreadable=("12349522",))
    scan = build_scan(decode(image), profile)
    assert [b.sn for b in scan.boards] == ["12349520", "12349521", None, "12349523", "12349524", "12349525"]
    assert iou(scan.boards[2].box, truth_box(truth[2])) > 0.8


def test_a_2d_code_on_a_board_is_not_mistaken_for_the_panel_code():
    box = BoardBox((100, 100), (100, 100), 0)
    on_board = _det("PNL-ON-BOARD", "QRCode", (100, 100))
    on_rail = _det("PNL-RAIL", "QRCode", (400, 20))
    scan = build_scan([on_board, on_rail, _det("12349524", center=(90, 110))], Profile(), outlines=[box])
    assert scan.panel.text == "PNL-RAIL"


def test_several_sns_outside_every_outline_each_become_a_board():
    box = BoardBox((100, 100), (100, 100), 0)
    codes = [_det("12349520", center=(100, 100)), _det("12349521", center=(600, 100)),
             _det("12349522", center=(900, 100))]
    scan = build_scan(codes, Profile(panel_enabled=False), outlines=[box])
    assert sorted(b.sn for b in scan.boards) == ["12349520", "12349521", "12349522"]
    assert sum(1 for b in scan.boards if b.box is None) == 2


# ---------- tracking across scans ----------

def _scan(*boards, panel=None):
    obs = [BoardObs(center=c, box=BoardBox(c, (200, 400), 0), sn=sn, sn_candidates=(sn,) if sn else ())
           for c, sn in boards]
    return PanelScan(boards=obs, panel=_det(panel, "QRCode") if panel else None)


ROW = [((100, 300), "A1"), ((350, 300), "A2"), ((600, 300), "A3")]


def test_an_sn_counts_once_read_twice_and_survives_a_missed_scan():
    tracker = BoardTracker(stable_reads=2)
    tracker.update(0.0, _scan(*ROW))
    assert not tracker.scene().complete
    tracker.update(0.1, _scan(*ROW))
    assert tracker.scene().complete
    tracker.update(0.2, _scan(((100, 300), "A1"), ((350, 300), None), ((600, 300), "A3")))
    scene = tracker.scene()
    assert scene.complete and [b.sn for b in scene.boards] == ["A1", "A2", "A3"]


def test_an_unread_board_is_a_problem_until_the_operator_types_its_sn():
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _scan(((100, 300), "A1"), ((350, 300), None)))
    scene = tracker.scene()
    assert not scene.complete and scene.problems == ("Board 2: SN not read - click it to enter",)

    tracker.set_manual(tracker.track_at((350, 300)), " A2 ")
    scene = tracker.scene()
    assert scene.complete and scene.boards[1].sn == "A2" and scene.boards[1].source == "manual"


def test_two_different_reads_on_one_board_block_the_capture():
    tracker = BoardTracker(stable_reads=2)
    for t, sn in enumerate(["A1", "B1", "A1", "B1"]):
        tracker.update(t * 0.1, _scan(((100, 300), sn)))
    scene = tracker.scene()
    assert not scene.complete and scene.boards[0].source == "conflict"
    assert "two different SNs" in scene.problems[0]


def test_boards_taken_away_are_forgotten_with_what_was_typed():
    tracker = BoardTracker(stable_reads=1, lost_after=1.0)
    tracker.update(0.0, _scan(((100, 300), None)))
    tracker.set_manual(tracker.track_at((100, 300)), "TYPED")
    tracker.update(2.0, _scan())
    assert tracker.scene().empty
    tracker.update(2.1, _scan(((100, 300), None)))
    assert tracker.scene().boards[0].sn is None


def test_panel_code_required_read_or_typed():
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _scan(*ROW))
    scene = tracker.scene(panel_required=True)
    assert not scene.complete and "Panel barcode not read" in scene.problems[0]

    tracker.update(0.1, _scan(*ROW, panel="PANEL-9"))
    scene = tracker.scene(panel_required=True)
    assert scene.complete and scene.panel == "PANEL-9" and scene.key == ("PANEL-9", ("A1", "A2", "A3"))

    tracker.set_panel_manual("TYPED-PANEL")
    assert tracker.scene(panel_required=True).panel == "TYPED-PANEL"


def test_expected_board_count_and_duplicate_sns_are_problems():
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _scan(((100, 300), "A1"), ((350, 300), "A1")))
    problems = tracker.scene(expected_boards=3).problems
    assert any("appears on more than one board" in p for p in problems)
    assert any("Expected 3 boards, found 2" in p for p in problems)


def test_numbers_follow_reading_order_and_the_key_is_stable():
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _scan(((600, 300), "C"), ((100, 300), "A"), ((350, 700), "D"), ((350, 300), "B")))
    scene = tracker.scene()
    assert [(b.number, b.sn) for b in scene.boards] == [(1, "A"), (2, "B"), (3, "C"), (4, "D")]
    tracker.update(0.1, _scan(((350, 300), "B"), ((100, 300), "A"), ((600, 300), "C"), ((350, 700), "D")))
    assert tracker.scene().key == scene.key


def test_a_code_of_the_wrong_type_is_never_the_sn_even_if_its_text_matches():
    # 1D product: a QR that happens to hold 8 digits is not the board SN
    result = classify([_det("12349524", "QRCode"), _det("12349525")], Profile(panel_enabled=False))
    assert [d.text for d in result.sn] == ["12349525"]
    # 2D product: a Code128 with the right text is not the board SN either
    result = classify([_det("SN123456"), _det("SN123457", "DataMatrix")],
                      Profile(board_code="2d", sn_pattern=r"^SN\d{6}$", panel_enabled=False))
    assert [d.text for d in result.sn] == ["SN123457"]


def test_padded_box_grows_evenly_by_the_shorter_side():
    box = BoardBox((100.0, 200.0), (300.0, 100.0), 0.3, "learned")
    grown = box.padded(0.1)
    assert grown.size == pytest.approx((320.0, 120.0))
    assert grown.center == box.center and grown.axis == box.axis and grown.source == "learned"
    assert box.padded(0) is box and box.padded(-1) is box


def test_buffer_changes_only_the_boxes_not_the_reads():
    tracker = BoardTracker(stable_reads=1)
    image, truth = cut_scene(SNS[:3], size=(1500, 700), cols=3)
    tracker.update(0.0, build_scan(decode(image), Profile(panel_enabled=False),
                                   [BoardBox(t["center"], t["size"], math.radians(-t["angle"])) for t in truth],
                                   (1500, 700)))
    scene = tracker.scene()
    buffered = with_buffer(scene, 0.2)
    assert buffered.key == scene.key and buffered.complete == scene.complete
    assert [b.sn for b in buffered.boards] == [b.sn for b in scene.boards]
    for raw, grown in zip(scene.boards, buffered.boards):
        border = 0.2 * min(raw.box.size)
        assert grown.box.size == pytest.approx((raw.box.size[0] + 2 * border, raw.box.size[1] + 2 * border))
    assert with_buffer(scene, 0) is scene



# ---------- codes read, but none is an SN for the profile ----------

DM = ["1234B56B7654321-000008", "1234T56T7654321-000009", "1234B56B7654321-000010"]
NO_DASH = Profile(name="2D, no dash", board_code="2d", sn_pattern="^[A-Z0-9]+$", panel_enabled=False,
                  background_tolerance=50)


def dm_scene(codes, size=(2400, 900)):
    """Small cut boards on a plain background, each with one DataMatrix label (the SN)."""
    image = np.full((size[1], size[0], 3), 245, np.uint8)
    for i, text in enumerate(codes):
        cx, cy = int(size[0] * (i + 0.5) / len(codes)), size[1] // 2
        cv2.rectangle(image, (cx - 300, cy - 180), (cx + 300, cy + 180), PCB, -1)
        code = cv2.cvtColor(render_code(text, "DataMatrix", 6), cv2.COLOR_GRAY2BGR)
        h, w = code.shape[:2]
        image[cy - h // 2:cy - h // 2 + h, cx - w // 2:cx - w // 2 + w] = code
    return image


def track(image, profile, scans=3):
    tracker, reader = BoardTracker(stable_reads=2), board_reader.BoardReader()
    for now in range(scans):
        tracker.update(float(now), _read(reader, image, profile, now=float(now)).scan)
    return tracker


def _boxed(*boards):
    """A scan of boards with outlines: (center, sn or None, codes on the board)."""
    obs = [BoardObs(center=c, box=BoardBox(c, (200, 400), 0), sn=sn, sn_candidates=(sn,) if sn else (),
                    codes=tuple(codes)) for c, sn, codes in boards]
    return PanelScan(boards=obs, codes=tuple(d for b in obs for d in b.codes))


def test_a_2d_sn_the_pattern_does_not_take_is_named_on_the_board_not_just_not_read():
    image = dm_scene(DM)
    tracker = track(image, NO_DASH)
    scene = tracker.scene(sn_rule=NO_DASH.sn_rule())
    assert [b.sn for b in scene.boards] == [None] * 3
    assert [b.rejected for b in scene.boards] == [((code, "DataMatrix"),) for code in DM]
    assert scene.problems[0] == (f"Board 1: read {DM[0]} (DataMatrix), but it is not an SN for this product "
                                 "(2D code, pattern ^[A-Z0-9]+$) - fix the SN type or pattern in Profiles, "
                                 "or click to enter")
    assert {alerts.kind_of(p) for p in scene.problems} == {"sn_not_read"}

    # the pattern made from one of them reads every board
    fixed = Profile(**{**NO_DASH.to_dict(), "sn_pattern": pattern_for(DM[0])})
    scene = track(image, fixed).scene(sn_rule=fixed.sn_rule())
    assert [b.sn for b in scene.boards] == DM and scene.complete
    assert all(b.rejected == () for b in scene.boards)


def test_a_code_must_be_read_steadily_before_it_is_named():
    tracker = BoardTracker(stable_reads=2)
    tracker.update(0.0, _boxed(((100, 300), None, [_det("1234B56B7654321-000008", "DataMatrix")])))
    scene = tracker.scene()
    assert scene.boards[0].rejected == () and scene.problems == ("Board 1: SN not read - click it to enter",)
    tracker.update(0.1, _boxed(((100, 300), None, [_det("1234B56B7654321-000008", "DataMatrix")])))
    assert tracker.scene().boards[0].rejected == (("1234B56B7654321-000008", "DataMatrix"),)


def test_once_any_board_reads_its_sn_an_unread_board_is_just_not_read():
    # the profile fits what is in view: board 2's SN label is unreadable, its part number is not the point
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _boxed(((100, 300), "12349524", [_det("12349524"), _det("PN1000001")]),
                               ((350, 300), None, [_det("PN1000001", center=(350, 300))])))
    scene = tracker.scene(sn_rule="1D barcode, pattern ^\\d{8}$")
    assert scene.boards[1].rejected == ()
    assert scene.problems == ("Board 2: SN not read - click it to enter",)


def test_two_codes_on_a_board_none_of_them_an_sn():
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _boxed(((100, 300), None, [_det("12349524"), _det("PN1000001")])))
    scene = tracker.scene(sn_rule="1D barcode, pattern ^\\d{10}$")
    assert scene.boards[0].rejected == (("12349524", "Code128"), ("PN1000001", "Code128"))
    assert scene.problems[0].startswith("Board 1: read 12349524 (Code128) / PN1000001 (Code128), "
                                        "but none of them is an SN for this product (1D barcode, pattern ^\\d{10}$)")


def test_a_named_code_follows_the_unread_alert_mode_and_the_typed_sn():
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _boxed(((100, 300), None, [_det("1234B56B7654321-000008", "DataMatrix")])))
    scene = alerts.apply(tracker.scene(sn_rule="x"), {"sn_not_read": alerts.IGNORE})
    assert scene.problems == () and "1234B56B7654321-000008" in scene.ignored[0]
    assert not scene.boards[0].needs_operator

    tracker.set_manual(tracker.track_at((100, 300)), "TYPED-1")
    scene = tracker.scene(sn_rule="x")
    assert scene.complete and scene.boards[0].source == "manual" and scene.boards[0].rejected == ()


def test_labels_on_the_picture_and_the_live_view_name_the_code():
    from ui.video_view import board_text
    tracker = BoardTracker(stable_reads=1)
    tracker.update(0.0, _boxed(((100, 300), None, [_det("1234B56B7654321-000008", "DataMatrix")]),
                               ((350, 300), None, [])))
    named, unread = tracker.scene().boards
    assert annotate.board_label(named) == "1234B56B7654321-000008 - NOT AN SN"
    assert board_text(named) == "1234B56B7654321-000008 · NOT AN SN - click"
    assert annotate.board_label(unread) == "NOT READ" and board_text(unread) == "NOT READ - click"
    picture = annotate.draw_scene(np.full((600, 800, 3), 245, np.uint8), tracker.scene())
    assert picture.shape == (600, 800, 3)
