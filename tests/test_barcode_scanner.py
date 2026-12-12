import logging
import math

import numpy as np
import pytest

import barcode_scanner
from barcode_scanner import (
    StableBarcodeDetector,
    decode_barcodes,
    decode_detections,
    formats_for,
    read_upright,
    reads_type,
    scan_frame,
)
from board_geometry import BoardBox, code_axis, code_center
from helpers import bayer_frame, bgr_frame, linear_image, qr_image, resize_to_width, scene
from synthetic_boards import cut_scene


def _blank_frame(size=300):
    return np.full((size, size, 3), 255, dtype=np.uint8)


def test_decode_barcodes_reads_qr_code():
    assert decode_barcodes(qr_image("SN-ABC-123")) == ["SN-ABC-123"]


def test_decode_barcodes_empty_on_blank_frame():
    assert decode_barcodes(_blank_frame()) == []


def test_stable_detector_requires_consecutive_matches():
    detector = StableBarcodeDetector(required_matches=2)
    frame = qr_image("SN-XYZ")

    assert detector.update(frame) is None  # 1st read: not yet stable
    assert detector.raw_detected is True
    assert detector.update(frame) == "SN-XYZ"  # 2nd consecutive read: stable


def test_stable_detector_resets_on_blank_frame():
    detector = StableBarcodeDetector(required_matches=2)
    frame = qr_image("SN-RESET")

    detector.update(frame)
    assert detector.update(frame) == "SN-RESET"

    assert detector.update(_blank_frame()) is None
    assert detector.raw_detected is False

    # seeing the same SN again afterwards needs required_matches again
    assert detector.update(frame) is None
    assert detector.update(frame) == "SN-RESET"


def test_decode_detections_reports_position_for_overlay():
    detections = decode_detections(qr_image("SN-POS-1", size=300))

    assert len(detections) == 1
    det = detections[0]
    assert det.text == "SN-POS-1"
    left, top, width, height = det.rect
    assert width > 0 and height > 0
    assert 0 <= left < 300 and 0 <= top < 300
    assert left + width <= 300 and top + height <= 300


def test_update_from_texts_matches_frame_decoding():
    detector = StableBarcodeDetector(required_matches=2)

    assert detector.update_from_texts(["SN-1"]) is None
    assert detector.update_from_texts(["SN-1"]) == "SN-1"
    assert detector.raw_detected is True

    assert detector.update_from_texts([]) is None
    assert detector.raw_detected is False


def test_stable_detector_switches_to_new_value_after_required_matches():
    detector = StableBarcodeDetector(required_matches=2)
    frame_a = qr_image("SN-A")
    frame_b = qr_image("SN-B")

    detector.update(frame_a)
    assert detector.update(frame_a) == "SN-A"

    # a different code seen once resets the streak to 1, not yet stable
    assert detector.update(frame_b) is None
    assert detector.update(frame_b) == "SN-B"


# ---- scanning a scan area inside a big camera frame ----

QR_AT = (1200, 700)  # top-left of the QR in the test scene
QR_SIZE = 300


def _big_scene():
    return scene(2400, 1600, [(qr_image("SN-ROI-77", QR_SIZE), QR_AT)])


def test_scan_frame_finds_barcode_inside_roi_and_reports_frame_coordinates():
    frame = bayer_frame(_big_scene(), "BayerRG8")
    result = scan_frame(frame, roi_pixels=(1100, 600, 500, 500))

    assert [d.text for d in result.detections] == ["SN-ROI-77"]
    left, top, w, h = result.detections[0].rect
    # rect is in FRAME pixels (offset back from the crop): it lies inside the
    # pasted QR image. Crop coordinates would be ~100px smaller and fail this.
    assert QR_AT[0] <= left and left + w <= QR_AT[0] + QR_SIZE
    assert QR_AT[1] <= top and top + h <= QR_AT[1] + QR_SIZE
    assert w > QR_SIZE // 2 and h > QR_SIZE // 2


def test_scan_frame_ignores_barcodes_outside_the_roi():
    frame = bayer_frame(_big_scene(), "BayerRG8")
    result = scan_frame(frame, roi_pixels=(0, 0, 800, 600))

    assert result.detections == []


def test_scan_frame_without_roi_scans_everything():
    frame = bayer_frame(_big_scene(), "BayerGB8")
    result = scan_frame(frame, roi_pixels=None)

    assert [d.text for d in result.detections] == ["SN-ROI-77"]


def test_scan_frame_works_on_bgr_frames_too():
    result = scan_frame(bgr_frame(_big_scene()), roi_pixels=(1100, 600, 500, 500))
    assert [d.text for d in result.detections] == ["SN-ROI-77"]


def test_scan_frame_roi_at_odd_offsets_still_decodes():
    frame = bayer_frame(_big_scene(), "BayerBG8")
    result = scan_frame(frame, roi_pixels=(1111, 611, 487, 483))
    assert [d.text for d in result.detections] == ["SN-ROI-77"]


def test_scan_frame_flags_a_barcode_too_small_to_read():
    bar = resize_to_width(linear_image("code128", "SN-PCB-000123"), 240)
    frame = bgr_frame(scene(1920, 1080, [(bar, (800, 450))]))

    result = scan_frame(frame, roi_pixels=(700, 350, 500, 400))
    assert result.detections == []
    assert result.unreadable_rect is not None
    left, top, _w, _h = result.unreadable_rect
    assert 700 <= left < 1200 and 350 <= top < 750, "hint must be in frame coordinates"


def test_scan_frame_skips_the_unreadable_probe_when_not_asked():
    bar = resize_to_width(linear_image("code128", "SN-PCB-000123"), 240)
    frame = bgr_frame(scene(1920, 1080, [(bar, (800, 450))]))
    assert scan_frame(frame, (700, 350, 500, 400), check_unreadable=False).unreadable_rect is None


# ---------- reading only the barcode types the product needs ----------

def _limited():
    """Reading only some barcode types needs zxing-cpp 3 (its "AllLinear" group)."""
    zxingcpp = pytest.importorskip("zxingcpp")
    if not hasattr(zxingcpp.BarcodeFormat, "AllLinear"):
        pytest.skip("zxing-cpp older than 3.0 reads every barcode type")


def _names(formats):
    return sorted(kind.name for kind in formats)


def test_a_product_reads_only_the_barcode_types_it_needs():
    _limited()
    assert _names(formats_for("1d", False)) == ["AllLinear"]
    assert _names(formats_for("2d", False)) == ["DataMatrix", "QRCode"]
    assert _names(formats_for("1d", True)) == ["AllLinear", "DataMatrix", "QRCode"]   # + the panel code
    assert _names(formats_for("2d", True)) == ["DataMatrix", "QRCode"]
    assert _names(formats_for("1d", False, ["PDF417", "PDF417", "NoSuchType"])) == ["AllLinear", "PDF417"]


def test_which_codes_a_limited_read_finds():
    _limited()
    linear, matrix = formats_for("1d", False), formats_for("2d", False)
    assert reads_type(linear, "Code128") and not reads_type(linear, "QRCode")
    assert reads_type(matrix, "MicroQRCode") and reads_type(matrix, "DataMatrix")
    assert not reads_type(matrix, "PDF417") and not reads_type(matrix, "Code128")
    assert reads_type(None, "PDF417")


def _sn_and_panel_code():
    return bgr_frame(scene(1600, 800, [(linear_image("code128", "12349524"), (100, 150)),
                                       (qr_image("PANEL-0001", 300), (1100, 250))]))


def test_a_scan_limited_to_1d_types_reads_the_sn_but_not_the_qr_code():
    _limited()
    frame = _sn_and_panel_code()
    assert sorted(d.text for d in scan_frame(frame).detections) == ["12349524", "PANEL-0001"]
    assert [d.text for d in scan_frame(frame, formats=formats_for("1d", False)).detections] == ["12349524"]
    assert [d.text for d in scan_frame(frame, formats=formats_for("2d", False)).detections] == ["PANEL-0001"]


def test_a_barcode_of_a_type_the_product_does_not_use_is_not_called_unreadable():
    # a product with a 2D SN, and a 1D code in view: before the probe calls
    # the 1D code unreadable, every type is read
    _limited()
    frame = bgr_frame(scene(1400, 800, [(linear_image("code128", "PN1000001"), (300, 150))]))
    matrix = formats_for("2d", False)
    assert scan_frame(frame, formats=matrix, check_unreadable=False).detections == []
    result = scan_frame(frame, formats=matrix)
    assert [d.text for d in result.detections] == ["PN1000001"] and result.unreadable_rect is None


def test_an_older_zxing_cpp_that_refuses_a_list_of_types_reads_every_type(monkeypatch, caplog):
    _limited()
    zxingcpp = barcode_scanner._zxing
    real = zxingcpp.read_barcodes

    def older(image, **kwargs):
        if "formats" in kwargs:
            raise TypeError("read_barcodes(): incompatible function arguments")
        return real(image)

    monkeypatch.setattr(zxingcpp, "read_barcodes", older)
    monkeypatch.setattr(barcode_scanner, "_formats_refused", False)
    with caplog.at_level(logging.WARNING):
        assert [d.text for d in decode_detections(qr_image("SN-OLD-1"), formats_for("1d", False))] == ["SN-OLD-1"]
    assert formats_for("1d", False) is None          # every type from now on, without asking again
    assert "reads every type" in caplog.text


def test_a_picture_zxing_cpp_cannot_take_does_not_turn_the_barcode_types_off(monkeypatch):
    _limited()
    zxingcpp = barcode_scanner._zxing

    def refuse(image, **kwargs):
        raise TypeError("unsupported image")

    monkeypatch.setattr(zxingcpp, "read_barcodes", refuse)
    monkeypatch.setattr(barcode_scanner, "_formats_refused", False)
    with pytest.raises(TypeError):
        decode_detections(qr_image("SN-1"), formats_for("1d", False))
    assert formats_for("1d", False) is not None


# ---------- boards lying at an angle ----------

TILTED_SNS = ["12349530", "12349531"]


def _tilted(angle, make_frame=bgr_frame):
    """A frame with two boards at `angle` degrees, and the first board's outline."""
    image, truth = cut_scene(TILTED_SNS, size=(2400, 1400), cols=2, angles=[angle, angle])
    t = truth[0]
    return make_frame(image), BoardBox(t["center"], t["size"], math.radians(-angle))


def _sn(detections):
    return [d for d in detections if d.text == TILTED_SNS[0]]


@pytest.mark.parametrize("angle", [35, -50])
def test_a_tilted_board_missed_straight_on_is_read_upright(angle):
    frame, box = _tilted(angle)
    # the premise: the long, thin SN barcode is not read straight-on at this angle
    assert not _sn(scan_frame(frame, None, check_unreadable=False).detections)

    found = _sn(read_upright(frame, box))
    assert len(found) == 1
    code = found[0]
    # positions are frame pixels, on the board, not in the upright cut
    assert box.contains(code_center(code))
    left, top, width, height = code.rect
    assert box.contains((left + width / 2, top + height / 2))
    # the code keeps its direction: the label lies square on the board
    off = math.degrees(code_axis(code) - box.axis)
    assert abs((off + 45) % 90 - 45) < 3


def test_reading_upright_works_on_the_raw_camera_mosaic():
    frame, box = _tilted(-35, lambda image: bayer_frame(image, "BayerRG8"))
    found = _sn(read_upright(frame, box))
    assert len(found) == 1 and box.contains(code_center(found[0]))


def test_a_straight_board_reads_the_same_upright_as_straight_on():
    frame, box = _tilted(0)
    straight = _sn(scan_frame(frame, None, check_unreadable=False).detections)
    upright = _sn(read_upright(frame, box))
    assert len(straight) == len(upright) == 1
    assert np.allclose(code_center(straight[0]), code_center(upright[0]), atol=4)


def test_reading_upright_reads_only_that_board():
    frame, box = _tilted(40)
    assert {d.text for d in read_upright(frame, box)} & set(TILTED_SNS) == {TILTED_SNS[0]}
