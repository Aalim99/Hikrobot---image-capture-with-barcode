"""Barcode edit: the product's barcode image settings (barcode_image.py), how
they reach the decoder, the vision worker's tuning mode and the panel.

The settings change only the decoder's copy of the picture; tests elsewhere
(test_main_window) check that the live view and saved pictures do not change.
"""
import math

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

import barcode_image
import board_reader
from barcode_image import Look
from barcode_scanner import decode_detections, read_upright, scan_frame
from board_geometry import BoardBox
from frame import Frame
from helpers import bgr_frame
from profiles import Profile, ProfileStore
from roi import Roi
from synthetic_boards import cut_scene, render_code
from ui.theme import C, STYLESHEET
from ui.workers import VisionWorker, live_picture
from viewport import VisibleArea

SIX = [str(12349530 + i) for i in range(6)]


def gray_ramp():
    return np.tile(np.arange(256, dtype=np.uint8), (8, 1))


def bordered(code, pad=40):
    return cv2.copyMakeBorder(code, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)


def speckled(image, density, seed=3):
    """Salt-and-pepper noise: a dusty label or a noisy sensor."""
    out = image.copy()
    rng = np.random.default_rng(seed)
    mask = rng.random(image.shape[:2])
    out[mask < density] = 0
    out[mask > 1 - density] = 255
    return out


# ---------- the settings ----------

def test_the_default_changes_nothing_and_costs_nothing():
    gray = gray_ramp()
    assert not Look().active and Look().to_dict() == {} and Look().summary() == ""
    assert barcode_image.apply(gray, Look()) is gray


def test_invert_brightness_contrast_and_gamma():
    gray = gray_ramp()
    assert np.array_equal(barcode_image.apply(gray, Look(invert=True)), 255 - gray)
    brighter = barcode_image.apply(gray, Look(brightness=40)).astype(int)
    assert brighter[0, 0] == 40 and brighter[0, 100] == 140 and brighter[0, 250] == 255
    steeper = barcode_image.apply(gray, Look(contrast=2.0)).astype(int)
    assert steeper[0, 128] == 128 and steeper[0, 100] == 72 and steeper[0, 40] == 0 and steeper[0, 220] == 255
    lifted = barcode_image.apply(gray, Look(gamma=2.0)).astype(int)
    assert lifted[0, 0] == 0 and lifted[0, 255] == 255 and lifted[0, 64] == 128     # dark tones lifted, ends kept


def test_sharpen_steepens_an_edge_and_even_light_and_denoise_do_their_part():
    edge = np.zeros((40, 40), np.uint8)
    edge[:, 20:] = 200
    soft = cv2.GaussianBlur(edge, (0, 0), 2)
    sharp = barcode_image.apply(soft, Look(sharpen=2.0))
    assert np.abs(np.diff(sharp[20].astype(int))).max() > np.abs(np.diff(soft[20].astype(int))).max()

    shaded = (np.tile(np.linspace(30, 220, 512), (512, 1))).astype(np.uint8)   # light falling off across a label
    shaded[::16, :] = (shaded[::16, :] * 0.6).astype(np.uint8)                  # faint lines on it
    even = barcode_image.apply(shaded, Look(even_light=3.0))
    assert even.shape == shaded.shape and not np.array_equal(even, shaded)

    specks = speckled(np.full((50, 50), 128, np.uint8), 0.05)
    assert np.count_nonzero(barcode_image.apply(specks, Look(denoise=1)) != 128) < np.count_nonzero(specks != 128) / 10


def test_a_smaller_copy_gets_smaller_kernels():
    specks = speckled(np.full((50, 50), 128, np.uint8), 0.05)
    assert np.array_equal(barcode_image.apply(specks, Look(denoise=1), scale=0.3), specks)    # 1 px: nothing to do
    soft = cv2.GaussianBlur(gray_ramp(), (0, 0), 1)
    assert np.array_equal(barcode_image.apply(soft, Look(sharpen=2), scale=0.1), soft)


def test_settings_from_a_file_are_kept_in_range_and_only_differences_are_stored():
    look = Look.from_dict({"invert": True, "brightness": 500, "contrast": "1.5", "gamma": float("nan"),
                           "sharpen": True, "denoise": 7, "even_light": None, "colour": "red"})
    assert look == Look(invert=True, brightness=100, contrast=1.5, denoise=2)
    assert look.to_dict() == {"invert": True, "brightness": 100, "contrast": 1.5, "denoise": 2}
    assert Look.from_dict(look.to_dict()) == look
    assert Look.from_dict("junk") == Look() and Look.from_dict({"invert": "yes"}) == Look()
    assert look.summary() == "noise reduction strong, brightness +100, contrast 1.5, invert"


def test_the_profile_keeps_its_barcode_image(tmp_path):
    store = ProfileStore([Profile(name="A"), Profile(name="B")], "A", tmp_path / "profiles.json")
    store.profiles[0].set_look(Look(sharpen=1.5, invert=True))
    store.save()
    again = ProfileStore.load(tmp_path / "profiles.json")
    assert again.profiles[0].look() == Look(sharpen=1.5, invert=True)
    assert again.profiles[0].barcode_image == {"invert": True, "sharpen": 1.5}
    assert again.profiles[1].barcode_image is None and not again.profiles[1].look().active
    assert Profile.from_dict({"name": "old file"}).barcode_image is None
    assert Profile.from_dict({"barcode_image": {"gamma": 9, "x": 1}}).barcode_image == {"gamma": 3.0}
    assert Profile.from_dict({"barcode_image": {"gamma": 1.0}}).barcode_image is None


# ---------- what the decoder reads with them ----------

def test_a_specked_datamatrix_is_read_after_noise_reduction():
    image = speckled(bordered(render_code("1234B56B7654321-000008", "DataMatrix", 4)), 0.08)
    frame = bgr_frame(cv2.cvtColor(image, cv2.COLOR_GRAY2BGR))
    assert scan_frame(frame, None, check_unreadable=False).detections == []
    found = scan_frame(frame, None, check_unreadable=False, look=Look(denoise=1)).detections
    assert [d.text for d in found] == ["1234B56B7654321-000008"]


def test_light_bars_on_a_dark_surface_need_invert_and_ordinary_ones_must_not_have_it():
    code = bordered(render_code("12349524", "Code128", 2))
    etched = 255 - code                         # light bars on a dark surface: zxing-cpp tries 2D codes
    assert decode_detections(etched) == []      # inverted by itself, but not 1D barcodes
    assert [d.text for d in decode_detections(etched, look=Look(invert=True))] == ["12349524"]
    assert decode_detections(code, look=Look(invert=True)) == []


def test_a_blurred_barcode_on_a_tilted_board_is_read_upright_after_sharpening():
    image, truth = cut_scene(SIX[:2], size=(2400, 1400), cols=2, angles=[35, 35])
    image = cv2.GaussianBlur(image, (0, 0), 1.3)
    t = truth[0]
    box = BoardBox(t["center"], t["size"], math.radians(-35))
    frame = bgr_frame(image)
    assert SIX[0] not in {d.text for d in read_upright(frame, box)}
    assert SIX[0] in {d.text for d in read_upright(frame, box, look=Look(sharpen=1.0))}


def test_the_reader_uses_the_products_settings_but_finds_the_outlines_on_the_camera_picture(monkeypatch):
    image, _ = cut_scene(SIX[:3], size=(2400, 1500), angles=[0] * 3)
    frame = Frame(image, "BGR8")
    small, scale = frame.preview(1600)
    plain = Profile(name="plain", panel_enabled=False)
    tuned = Profile(name="tuned", panel_enabled=False, barcode_image={"contrast": 1.2, "gamma": 1.1})
    seen = []
    real = board_reader.scan_frame
    monkeypatch.setattr(board_reader, "scan_frame", lambda *a, look=None, **kw: seen.append(look) or real(*a, look=look, **kw))
    a = board_reader.BoardReader().read(frame, small, scale, plain, now=0)
    b = board_reader.BoardReader().read(frame, small, scale, tuned, now=0)
    assert seen == [Look(), Look(contrast=1.2, gamma=1.1)]
    assert [o.center for o in a.outlines] == [o.center for o in b.outlines]
    assert sorted(x.sn for x in b.scan.boards) == sorted(SIX[:3])


# ---------- Barcode edit: the live picture and the vision worker ----------

class OneFrame:
    def __init__(self, image):
        self.frame = Frame(image, "BGR8", frame_id=1, timestamp=0.0)

    def latest(self):
        return self.frame


def test_the_live_picture_shows_what_the_reader_sees_in_barcode_edit():
    image, _ = cut_scene(SIX, size=(2400, 1500), angles=[0] * 6)
    frame = Frame(speckled(image, 0.02), "BGR8")
    camera = live_picture(frame).rgb
    gray = cv2.cvtColor(camera, cv2.COLOR_RGB2GRAY)
    plain = live_picture(frame, look=Look()).rgb          # Barcode edit, nothing changed: the reader's gray picture
    assert plain.shape == camera.shape and np.array_equal(plain[..., 0], gray)
    assert np.array_equal(plain[..., 0], plain[..., 2])
    inverted = live_picture(frame, look=Look(invert=True, denoise=1)).rgb
    assert inverted.shape == camera.shape
    assert abs(float(inverted.mean()) - (255 - float(camera.mean()))) < 6       # inverted
    assert np.array_equal(live_picture(frame).rgb, camera)                      # and back to the camera's


def test_the_live_picture_zoomed_in_shows_the_sharp_cut_through_the_settings_too():
    image, _ = cut_scene(SIX[:3], size=(2400, 1500), angles=[0] * 3)
    frame = Frame(image, "BGR8")
    view = VisibleArea((200, 200, 400, 300), (1000, 750))
    plain = live_picture(frame, view)
    tuned = live_picture(frame, view, Look(invert=True))
    assert tuned.detail_rect == plain.detail_rect and tuned.detail is not None
    assert np.allclose(tuned.detail[..., 0].astype(int), 255 - cv2.cvtColor(plain.detail, cv2.COLOR_RGB2GRAY), atol=2)


def test_tuning_counts_the_codes_read_with_the_settings_and_without():
    image, _ = cut_scene(SIX, size=(2400, 1500), angles=[0] * 6)
    image = speckled(image, 0.02)
    worker = VisionWorker(OneFrame(image), Profile(name="cut", panel_enabled=False))

    worker.set_tuning(Look(invert=True, denoise=1))
    shown = worker._process(worker._camera.frame, False)
    assert shown.tuned is not None and not shown.scanned and shown.scan is None
    with_look, without = shown.tuned
    assert with_look == [] and len(without) < 12       # invert hides ordinary 1D barcodes

    worker.set_tuning(Look(denoise=1))
    with_look, without = worker._process(worker._camera.frame, False).tuned
    assert len(with_look) == 12 and len(without) < len(with_look)
    left_half = Roi(0.0, 0.0, 0.5, 1.0)
    worker.set_tuning(Look(denoise=1), left_half)
    with_look, without = worker._process(worker._camera.frame, False).tuned
    assert 0 < len(with_look) < 12 and all(d.rect[0] < 1200 for d in with_look)

    worker.set_tuning(None)
    back = worker._process(worker._camera.frame, False)
    assert back.tuned is None and back.scanned


# ---------- the panel ----------

@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    return app


@pytest.fixture
def panel(qapp):
    from ui.barcode_edit_panel import BarcodeEditPanel
    made = BarcodeEditPanel()
    made.resize(330, 900)
    yield made
    made.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_the_panel_shows_a_look_and_sends_every_change(panel):
    sent = []
    panel.lookChanged.connect(sent.append)
    panel.set_look(Look(brightness=-20, contrast=1.5, gamma=0.8, sharpen=1.2, even_light=2.0, denoise=1))
    assert sent == [] and panel.look() == Look(brightness=-20, contrast=1.5, gamma=0.8, sharpen=1.2,
                                                  even_light=2.0, denoise=1)
    assert panel._values["contrast"].text() == "×1.50" and panel._values["brightness"].text() == "-20"
    panel.invert.setChecked(True)
    assert sent[-1].invert and sent[-1].sharpen == 1.2
    panel.sliders["sharpen"].setValue(25)
    assert sent[-1].sharpen == 2.5 and panel._values["sharpen"].text() == "2.5"
    panel.denoise.setCurrentIndex(2)
    assert sent[-1].denoise == 2
    panel.reset_btn.click()
    assert sent[-1] == Look() and not panel.reset_btn.isEnabled()


def test_the_panel_says_whether_the_settings_help(panel):
    panel.show_counts(None, None)
    assert panel.count.text() == "…"
    panel.set_look(Look(denoise=1))
    panel.show_counts(12, 3)
    assert panel.count.text() == "12 codes" and panel.compare.text() == "with these settings · 3 without them"
    assert C["ok"] in panel.count.styleSheet()
    panel.show_counts(2, 3)
    assert C["warn"] in panel.count.styleSheet()        # worse than the camera picture
    panel.set_look(Look())
    panel.show_counts(1, 1)
    assert panel.count.text() == "1 code" and panel.compare.text() == "with the camera picture as it is"


@pytest.mark.parametrize("points, room", [(10.0, 0.85), (12.0, 1.0)])
def test_the_panel_fits_the_sidebar(qapp, points, room):
    # measured the way main.py starts the app (Fusion, sans 10 pt). On the Windows CI runner the offscreen
    # platform has no fonts and draws every letter as a square as wide as the font is high, about twice
    # Segoe UI: the panel must fit the sidebar even then, and with a 12 pt font too
    from PySide6.QtWidgets import QWidget
    from ui.barcode_edit_panel import BarcodeEditPanel
    from ui.main_window import SIDEBAR_WIDTH
    from ui.theme import sans
    font, style = qapp.font(), qapp.style().name()
    qapp.setStyle("Fusion")
    qapp.setFont(sans(points))
    try:
        panel = BarcodeEditPanel()
        panel.set_product("DDR4 SO-DIMM")
        widest = sorted(((w.minimumSizeHint().width(), type(w).__name__, w.text() if hasattr(w, "text") else "")
                         for w in panel.findChildren(QWidget)), reverse=True)[:3]
        assert panel.minimumSizeHint().width() <= SIDEBAR_WIDTH * room, f"widest parts: {widest}"
        panel.deleteLater()
    finally:
        qapp.setStyle(style)
        qapp.setFont(font)
