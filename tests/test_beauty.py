"""Beauty (beauty.py, Picture edit -> Beauty): the face settings, how they are
kept with the other picture settings, and their section in the panel.

The face finder wants a real face, and no photo of a person is kept in this
repository, so the settings are tried on a drawn face whose points are given
(beauty.synthetic_face); the finder itself is only checked to load and to
find nothing on boards."""
import cv2
import numpy as np
import pytest

import beauty
import picture
from picture import PictureLook
from synthetic_boards import cut_scene


@pytest.fixture(scope="module")
def face():
    return beauty.synthetic_face()


def lab(image):
    return cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(float)


def spot(image, centre, radius):
    """The pixels of a small square around `centre`."""
    x, y = int(centre[0]), int(centre[1])
    return image[y - radius:y + radius, x - radius:x + radius]


def run(face, **settings):
    image, f = face
    return beauty.apply(image, PictureLook(**{"beauty_" + k: v for k, v in settings.items()}), faces=[f])


def cheek(f):
    return (f.eye_r[0], (f.eye_r[1] + f.mouth_r[1]) / 2)


def test_the_face_finder_loads_and_finds_no_face_on_boards():
    assert beauty.available()
    image, _ = cut_scene(["12340001", "12340002"], size=(1200, 800), angles=[0, 30])
    assert beauty.find_faces(image) == []
    look = PictureLook(beauty_smooth=80)
    assert beauty.apply(image, look) is image               # no face: the very same picture


def test_beauty_settings_are_kept_in_range_and_in_words():
    look = PictureLook.from_dict({"beauty_smooth": 250, "beauty_tone": -80, "beauty_slim": "x", "beauty_lips": 33.6})
    assert (look.beauty_smooth, look.beauty_tone, look.beauty_slim, look.beauty_lips) == (100, -50, 0, 34)
    assert look.active and look.beauty
    assert look.to_dict() == {"beauty_smooth": 100, "beauty_tone": -50, "beauty_lips": 34}
    assert look.summary() == "beauty: smooth 100, tone -50, lips 34"
    assert not PictureLook().beauty and PictureLook().to_dict() == {}
    assert PictureLook.from_dict({"sharpen": 1}).beauty is False       # settings from before Beauty


def test_nothing_changes_without_a_beauty_setting_or_a_face(face):
    image, f = face
    assert beauty.apply(image, PictureLook(sharpen=1), faces=[f]) is image
    assert beauty.apply(image, PictureLook(beauty_smooth=50), faces=[]) is image


def test_smooth_quiets_the_skin_and_keeps_the_eyes(face):
    image, f = face
    out = run(face, smooth=80)
    grain = lambda img: spot(img, cheek(f), 12).std(axis=(0, 1)).mean()     # noqa: E731
    assert grain(out) < grain(image) * 0.6
    # the eye's dark pupil keeps its sharp edge
    eye = (int(f.eye_r[0]), int(f.eye_r[1]))
    assert spot(out, eye, 3).mean() < spot(image, eye, 3).mean() + 15


def test_bright_and_tone_change_the_skin_only(face):
    image, f = face
    out = run(face, bright=60, tone=40)
    before, after = lab(spot(image, cheek(f), 10)), lab(spot(out, cheek(f), 10))
    assert after[..., 0].mean() > before[..., 0].mean() + 8           # lighter
    assert after[..., 2].mean() > before[..., 2].mean() + 3           # warmer (more yellow)
    assert np.array_equal(out[:40, :40], image[:40, :40])             # the background far away: untouched
    cool = run(face, tone=-40)
    assert lab(spot(cool, cheek(f), 10))[..., 2].mean() < before[..., 2].mean() - 3


def test_blush_reddens_the_cheeks_not_the_forehead(face):
    image, f = face
    out = run(face, blush=80)
    forehead = ((f.eye_r[0] + f.eye_l[0]) / 2, f.box[1] + f.box[3] * 0.12)
    cheek_gain = lab(spot(out, cheek(f), 8))[..., 1].mean() - lab(spot(image, cheek(f), 8))[..., 1].mean()
    forehead_gain = lab(spot(out, forehead, 8))[..., 1].mean() - lab(spot(image, forehead, 8))[..., 1].mean()
    assert cheek_gain > 6 and forehead_gain < 1.5


def test_lips_redden_the_lips(face):
    image, f = face
    mouth = (f.mouth_r + f.mouth_l) / 2
    out = run(face, lips=80)
    assert lab(spot(out, mouth, 4))[..., 1].mean() > lab(spot(image, mouth, 4))[..., 1].mean() + 6


def test_bigger_eyes_grow_the_eyes(face):
    image, f = face
    out = run(face, big_eyes=100)

    def white(img):     # the white of the right eye, in its neighbourhood
        x, y, d = int(f.eye_r[0]), int(f.eye_r[1]), int(f.eye_distance)
        return int((img[y - d // 3:y + d // 3, x - d // 2:x + d // 2].min(axis=2) > 200).sum())

    assert white(out) > white(image) * 1.25


def test_slim_narrows_the_jaw(face):
    image, f = face
    out = run(face, slim=100)
    row = int((f.mouth_r[1] + f.mouth_l[1]) / 2)

    def width(img):     # skin pixels across the jaw line (skin is red-dominant, the background green)
        line = img[row].astype(int)
        return int((line[:, 2] > line[:, 1] + 20).sum())

    assert width(out) < width(image) - 6


def test_picture_apply_does_beauty_first_and_the_save_path_keeps_it(face, monkeypatch):
    image, f = face
    monkeypatch.setattr(beauty, "find_faces", lambda bgr: [f])
    look = PictureLook(beauty_blush=80, sharpen=0.5)
    out = picture.apply(image, look)
    assert lab(spot(out, cheek(f), 8))[..., 1].mean() > lab(spot(image, cheek(f), 8))[..., 1].mean() + 6
    assert "beauty: blush 80" in look.summary()


# ---------- the panel ----------

def test_the_beauty_section_opens_with_its_button_and_presets_set_every_slider():
    from PySide6.QtWidgets import QApplication
    from ui.picture_edit_panel import BEAUTY, PRESETS, PictureEditPanel
    QApplication.instance() or QApplication([])
    panel = PictureEditPanel()
    sent = []
    panel.lookChanged.connect(sent.append)
    panel.set_look(PictureLook(sharpen=1.0))
    assert panel.beauty_box.isHidden() and panel.beauty_btn.text() == "✨ Beauty ▸"
    panel.beauty_btn.click()
    assert not panel.beauty_box.isHidden() and panel.beauty_btn.text() == "✨ Beauty ▾"

    glam = panel.preset.findText("Glam")
    panel.preset.activated.emit(glam)
    look = sent[-1]
    assert look.sharpen == 1.0                                      # the other settings stay
    assert {k: getattr(look, k) for k in BEAUTY if getattr(look, k)} == PRESETS["Glam"]
    assert panel.preset.currentIndex() == 0 and panel.beauty_btn.text() == "✨ Beauty: ON ▾"

    panel.sliders["beauty_slim"].setValue(70)
    assert sent[-1].beauty_slim == 70
    panel.beauty_reset_btn.click()
    assert not sent[-1].beauty and sent[-1].sharpen == 1.0
    panel.reset_btn.click()
    assert sent[-1] == PictureLook()
    panel.deleteLater()


def test_beauty_settings_that_are_on_are_never_hidden():
    from PySide6.QtWidgets import QApplication
    from ui.picture_edit_panel import PictureEditPanel
    QApplication.instance() or QApplication([])
    panel = PictureEditPanel()
    assert panel.beauty_box.isHidden()
    panel.set_look(PictureLook(beauty_lips=40))
    assert not panel.beauty_box.isHidden() and "ON" in panel.beauty_btn.text()
    assert panel.look().beauty_lips == 40
    panel.deleteLater()
