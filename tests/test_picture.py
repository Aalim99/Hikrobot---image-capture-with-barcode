"""Picture edit (picture.py): the settings that make the saved picture sharper
and clearer, how they are saved (with the original kept), and the live view's
preview of them."""
import json
import math

import cv2
import numpy as np
import pytest

import barcode_image
import picture
from board_geometry import BoardBox
from board_tracker import Scene, SceneBoard
from capture_session import next_attempt_number, save_scene_capture
from frame import Frame
from helpers import bayer_frame, detail_image
from picture import LIMITS, PictureLook
from synthetic_boards import cut_scene
from viewport import VisibleArea
from ui.workers import SceneSaveTask, detail_cut, live_picture

EVERYTHING = PictureLook(sharpen=1.5, sharpen_radius=1.5, denoise=2, even_light=2, brightness=5, contrast=1.2,
                         gamma=1.1, saturation=1.2)


def blurred_step(size=64, low=60, high=180, sigma=1.0):
    """A slightly soft vertical edge in colour: the left half dark teal, the right light orange."""
    img = np.zeros((size, size, 3), np.uint8)
    img[:, : size // 2] = (low, low + 20, low - 30)
    img[:, size // 2:] = (high - 60, high - 20, high)
    return cv2.GaussianBlur(img, (0, 0), sigma)


def edge_slope(img):
    """The steepest brightness step between neighbouring columns (higher = crisper edge)."""
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(float).mean(axis=0)
    return float(np.abs(np.diff(grey)).max())


def noisy_flat(value=(90, 120, 150), std=8, size=128, seed=3):
    rng = np.random.default_rng(seed)
    img = np.empty((size, size, 3), np.float32)
    img[:] = value
    img += rng.normal(0, std, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


# ---------- the settings ----------

def test_the_default_changes_nothing_and_hands_back_the_same_picture():
    img = detail_image()
    assert not PictureLook().active and PictureLook().to_dict() == {} and PictureLook().summary() == ""
    assert picture.apply(img, PictureLook()) is img
    assert picture.apply(img, None) is img
    assert not PictureLook(sharpen_radius=2.0).active        # a radius alone sharpens nothing
    assert picture.apply(img, PictureLook(sharpen_radius=2.0)) is img


def test_settings_survive_the_settings_file_and_damaged_values_are_tamed():
    look = PictureLook(sharpen=1.2, denoise=1, saturation=1.3)
    assert PictureLook.from_dict(json.loads(json.dumps(look.to_dict()))) == look
    assert look.to_dict() == {"sharpen": 1.2, "denoise": 1, "saturation": 1.3}
    tamed = PictureLook.from_dict({"sharpen": 99, "contrast": "x", "gamma": float("nan"), "denoise": True,
                                   "brightness": -500, "saturation": "1.5", "unknown": 3})
    assert tamed == PictureLook(sharpen=LIMITS["sharpen"][1], brightness=-100, saturation=1.5)
    assert PictureLook.from_dict(None) == PictureLook() and PictureLook.from_dict([1, 2]) == PictureLook()
    assert PictureLook.from_dict({"denoise": 1.6}).denoise == 2


def test_the_summary_says_what_is_on_in_words():
    assert PictureLook(sharpen=1.2, denoise=1).summary() == "noise reduction light, sharpen 1.2"
    assert EVERYTHING.summary() == ("noise reduction strong, local contrast 2, brightness +5, contrast 1.2, gamma 1.1, "
                                    "colour 1.2, sharpen 1.5 (1.5 px)")


def test_the_input_picture_is_never_changed():
    img = detail_image()
    before = img.copy()
    picture.apply(img, EVERYTHING)
    assert np.array_equal(img, before)


# ---------- what each setting does ----------

def test_sharpen_makes_edges_crisper_without_changing_flat_areas_or_colours():
    img = blurred_step()
    sharp = picture.apply(img, PictureLook(sharpen=1.5))
    assert edge_slope(sharp) > edge_slope(img) * 1.3
    flat_before, flat_after = img[:, :8].reshape(-1, 3).mean(0), sharp[:, :8].reshape(-1, 3).mean(0)
    assert np.abs(flat_after - flat_before).max() < 1.5        # far from the edge: as it was
    # the same detail goes on all three colours, so the colour differences (hue) stay
    diff = sharp.astype(int) - img.astype(int)
    unclipped = (sharp > 2).all(-1) & (sharp < 253).all(-1)
    assert np.array_equal(diff[..., 0][unclipped], diff[..., 2][unclipped])
    # a bigger radius sharpens coarser detail: it reaches further from the edge
    wide = picture.apply(img, PictureLook(sharpen=1.5, sharpen_radius=3.0))
    mid = img.shape[1] // 2
    assert abs(int(wide[5, mid - 6, 1]) - int(img[5, mid - 6, 1])) > abs(int(sharp[5, mid - 6, 1]) - int(img[5, mid - 6, 1]))


def test_noise_reduction_quiets_grain_and_keeps_the_edges():
    flat = noisy_flat()
    for level, at_most in ((1, 0.75), (2, 0.5)):
        quiet = picture.apply(flat, PictureLook(denoise=level))
        assert quiet.astype(float).std(axis=(0, 1)).mean() < flat.astype(float).std(axis=(0, 1)).mean() * at_most
    step = np.zeros((64, 64, 3), np.uint8)
    step[:, 32:] = 200
    for level in (1, 2):
        kept = picture.apply(step, PictureLook(denoise=level))
        assert edge_slope(kept) >= edge_slope(step) * 0.9


def test_brightness_contrast_and_gamma_are_the_same_curve_as_barcode_edit():
    img = detail_image()
    look = PictureLook(brightness=-20, contrast=1.4, gamma=1.3)
    table = barcode_image.tone_table(look)
    assert table is not None and np.array_equal(picture.apply(img, look), cv2.LUT(img, table))


def test_local_contrast_brings_out_faint_print_in_shadow_and_light():
    x = np.linspace(0.45, 1.0, 1024, dtype=np.float32)
    light = np.tile(x, (512, 1))[..., None]                     # light falling off to the left
    pattern = np.full((512, 1024, 3), 200, np.float32)
    pattern[::8] = pattern[1::8] = 170                          # faint print: thin lines barely darker than the paper
    img = np.clip(pattern * light, 0, 255).astype(np.uint8)

    def print_contrast(image, columns):
        grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(float)[:, columns]
        return grey[4::8].mean() - grey[0::8].mean()            # paper between the lines minus the lines

    for columns in (slice(0, 100), slice(-100, None)):          # in the shadow and in the light
        weak = print_contrast(picture.apply(img, PictureLook(even_light=1)), columns)
        strong = print_contrast(picture.apply(img, PictureLook(even_light=3)), columns)
        assert print_contrast(img, columns) * 1.5 < weak < strong


def test_colour_strength():
    img = detail_image()
    grey = picture.apply(img, PictureLook(saturation=0.0))
    assert np.abs(grey[..., 0].astype(int) - grey[..., 2].astype(int)).max() <= 1
    spread = lambda i: (i.max(-1).astype(int) - i.min(-1).astype(int)).mean()   # noqa: E731
    assert spread(picture.apply(img, PictureLook(saturation=1.6))) > spread(img) * 1.3
    assert spread(picture.apply(img, PictureLook(saturation=0.5))) < spread(img) * 0.7


def test_the_smaller_live_picture_is_close_to_the_saved_one_shrunk():
    img = cv2.resize(detail_image(480, 640), (2560, 1920), interpolation=cv2.INTER_CUBIC)
    look = PictureLook(sharpen=1.0, denoise=1, contrast=1.2, saturation=1.2)
    saved_then_shrunk = cv2.resize(picture.apply(img, look), (640, 480), interpolation=cv2.INTER_AREA)
    preview = picture.apply(cv2.resize(img, (640, 480), interpolation=cv2.INTER_AREA), look, scale=0.25)
    assert np.abs(saved_then_shrunk.astype(int) - preview.astype(int)).mean() < 6


# ---------- saving ----------

def _scene(truth):
    boards = tuple(SceneBoard(i, i, t["sn"], "read", BoardBox(t["center"], t["size"], math.radians(-t["angle"])),
                              t["center"]) for i, t in enumerate(truth, start=1))
    return Scene(boards, None, "off", (), True, ("", tuple(b.sn for b in boards)))


def _read(path):
    return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)


def test_the_original_is_kept_next_to_the_adjusted_picture(tmp_path):
    image, truth = cut_scene(["12349520", "12349521"], size=(1200, 600), cols=2, angles=[0, 0])
    adjusted = picture.apply(image, PictureLook(sharpen=1.0))
    saved = save_scene_capture(str(tmp_path), _scene(truth), adjusted, panel_mode=False, image_format="png",
                               original_bgr=image)
    batch = saved.folder
    assert np.array_equal(_read(batch / "BATCH_12349520_attempt_1_original.png"), image)
    assert np.array_equal(_read(batch / "BATCH_12349520_attempt_1_full.png"), adjusted)
    crop = _read(tmp_path / "12349520" / "12349520_attempt_1.png")
    t = truth[0]
    x, y = int(t["center"][0] - crop.shape[1] / 2), int(t["center"][1] - crop.shape[0] / 2)
    assert np.abs(crop.astype(int) - adjusted[y:y + crop.shape[0], x:x + crop.shape[1]].astype(int)).mean() < \
        np.abs(crop.astype(int) - image[y:y + crop.shape[0], x:x + crop.shape[1]].astype(int)).mean()
    # the next capture of the same boards is attempt 2, counting the _original too
    (batch / "BATCH_12349520_attempt_1_full.png").unlink()
    (batch / "BATCH_12349520_attempt_1_labeled.png").unlink()
    (batch / "BATCH_12349520_attempt_1_boards.txt").unlink()
    assert next_attempt_number(batch, "BATCH_12349520") == 2


def test_without_settings_there_is_no_original(tmp_path):
    image, truth = cut_scene(["12349520"], size=(600, 600), cols=1, angles=[0])
    saved = save_scene_capture(str(tmp_path), _scene(truth), image, panel_mode=False)
    assert not any("original" in p.name for p in saved.folder.iterdir())


class _Sink:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class _Signals:
    def __init__(self):
        self.saved, self.failed = _Sink(), _Sink()


def _save_task(tmp_path, look, folder):
    image, truth = cut_scene(["12349520", "12349521"], size=(1200, 600), cols=2, angles=[0, 0])
    frame = bayer_frame(image, "BayerBG8")
    signals = _Signals()
    SceneSaveTask(signals, str(tmp_path / folder), _scene(truth), frame, False, {"Camera": "test"}, 95,
                  "png", picture=look).run()
    assert signals.failed.calls == [] and len(signals.saved.calls) == 1
    return frame, signals.saved.calls[0][0]


def test_the_save_task_saves_the_adjusted_picture_and_keeps_the_camera_one(tmp_path):
    frame, saved = _save_task(tmp_path, PictureLook(sharpen=1.5, denoise=1), "on")
    camera = frame.bgr(best=True)
    full = _read(saved.full_image)
    original = _read(saved.folder / "BATCH_12349520_attempt_1_original.png")
    assert np.array_equal(original, camera)
    assert np.array_equal(full, picture.apply(camera, PictureLook(sharpen=1.5, denoise=1)))
    assert not np.array_equal(full, camera)


def test_the_save_task_without_settings_saves_exactly_what_it_did_before(tmp_path):
    frame, saved = _save_task(tmp_path, PictureLook(), "default")
    _, before = _save_task(tmp_path, None, "none")
    assert np.array_equal(_read(saved.full_image), frame.bgr(best=True))
    assert not any("original" in p.name for p in saved.folder.iterdir())
    names = sorted(p.relative_to(tmp_path / "default").as_posix() for p in (tmp_path / "default").rglob("*")
                   if p.is_file() and p.suffix == ".png")
    for name in names:
        assert (tmp_path / "default" / name).read_bytes() == (tmp_path / "none" / name).read_bytes(), name


# ---------- the live view in Picture edit ----------

def test_the_live_picture_shows_the_picture_as_it_will_be_saved():
    image = cv2.resize(detail_image(480, 640), (2560, 1920), interpolation=cv2.INTER_CUBIC)
    frame = Frame(image, "BGR8")
    camera = live_picture(frame).rgb
    look = PictureLook(saturation=0.0)
    shown = live_picture(frame, picture=look).rgb
    assert shown.shape == camera.shape
    assert np.abs(shown[..., 0].astype(int) - shown[..., 2].astype(int)).max() <= 1    # grey, as it will be saved
    assert np.array_equal(live_picture(frame).rgb, camera)                             # and back to the camera's


@pytest.mark.parametrize("pixel_format", ["BayerBG8", "BayerRG8"])
def test_zoomed_in_the_screen_shows_the_saved_pixels(pixel_format):
    image = cv2.resize(detail_image(480, 640), (2560, 1920), interpolation=cv2.INTER_CUBIC)
    frame = bayer_frame(image, pixel_format)
    look = PictureLook(sharpen=1.5, denoise=1)
    view = VisibleArea((800, 600, 400, 300), (1600, 1200))        # zoomed in beyond 1:1
    detail, rect = detail_cut(frame, view, 0.5, look)
    assert detail is not None and detail.shape[:2] == (rect[3], rect[2])               # full resolution
    left, top, width, height = rect
    saved = picture.apply(frame.bgr(best=True), look)[top:top + height, left:left + width]
    inner = (slice(8, -8), slice(8, -8))                                                 # away from the cut's border
    shown = cv2.cvtColor(detail, cv2.COLOR_RGB2BGR)
    assert np.array_equal(shown[inner], saved[inner])
    plain, _ = detail_cut(frame, view, 0.5)
    assert not np.array_equal(cv2.cvtColor(plain, cv2.COLOR_RGB2BGR)[inner], shown[inner])


def test_zoomed_out_a_big_cut_is_adjusted_after_shrinking():
    image = cv2.resize(detail_image(480, 640), (4000, 3000), interpolation=cv2.INTER_CUBIC)
    frame = Frame(image, "BGR8")
    view = VisibleArea((0, 0, 3000, 2250), (1000, 750))
    detail, rect = detail_cut(frame, view, 0.25, PictureLook(saturation=0.0))
    assert detail is not None and detail.shape[1] < rect[2]                             # shrunk
    assert np.abs(detail[..., 0].astype(int) - detail[..., 2].astype(int)).max() <= 1


def test_the_live_feed_takes_the_picture_settings():
    from ui.workers import LiveFeed
    feed = LiveFeed(camera=None)
    feed.set_picture(PictureLook(sharpen=1.0))
    assert feed._picture == PictureLook(sharpen=1.0)
    feed.set_picture(None)
    assert feed._picture is None



# ---------- the panel ----------

@pytest.mark.parametrize("beauty_open", [False, True], ids=["beauty closed", "beauty open"])
@pytest.mark.parametrize("sides", [False, True], ids=["top only", "top and bottom"])
@pytest.mark.parametrize("points, room", [(10.0, 0.85), (12.0, 1.0)])
def test_the_panel_fits_the_sidebar(points, room, sides, beauty_open):
    # as in test_barcode_edit: on the Windows CI runner the offscreen platform has no fonts and draws every
    # letter as a square as wide as the font is high, about twice Segoe UI; the panel must fit even then
    from PySide6.QtWidgets import QApplication, QWidget
    from ui.main_window import SIDEBAR_WIDTH
    from ui.picture_edit_panel import PictureEditPanel
    from ui.theme import STYLESHEET, sans
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    font, style = app.font(), app.style().name()
    app.setStyle("Fusion")
    app.setFont(sans(points))
    try:
        panel = PictureEditPanel()
        panel.set_sides(sides, "bottom")
        panel.beauty_btn.setChecked(beauty_open)
        widest = sorted(((w.minimumSizeHint().width(), type(w).__name__, w.text() if hasattr(w, "text") else "")
                         for w in panel.findChildren(QWidget)), reverse=True)[:3]
        assert panel.minimumSizeHint().width() <= SIDEBAR_WIDTH * room, f"widest parts: {widest}"
        panel.deleteLater()
    finally:
        app.setStyle(style)
        app.setFont(font)


def test_top_and_bottom_show_only_for_a_product_with_the_bottom_and_say_which_is_edited():
    from PySide6.QtWidgets import QApplication
    from ui.picture_edit_panel import PictureEditPanel
    QApplication.instance() or QApplication([])
    panel = PictureEditPanel()
    chosen = []
    panel.sideChosen.connect(chosen.append)
    assert panel.sides.isHidden() and "One setting for every product" in panel.about.text()
    panel.set_sides(True)
    assert not panel.sides.isHidden() and panel.side == "top" and panel.side_btns["top"].isChecked()
    assert "Each camera has its own settings" in panel.about.text() and "…_original" in panel.about.text()
    panel.side_btns["bottom"].click()
    assert chosen == ["bottom"] and panel.side == "bottom" and "…_bottom_original" in panel.about.text()
    panel.side_btns["bottom"].click()                                   # already chosen: nothing new
    panel.show_side("top")                                              # the window chose it: not sent back
    assert chosen == ["bottom"] and panel.side_btns["top"].isChecked()
    panel.deleteLater()
