"""Calibrating the bottom camera: one board put on the glass at a few places,
found in both cameras' pictures (or clicked in the bottom one), fitted."""
import time

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

import bottom_calibration as bc
from demo_source import DemoBottomCamera
from frame import BGR, Frame
from synthetic_boards import board_at, cut_scene
from ui.calibrate_dialog import CalibrateDialog
from ui.theme import STYLESHEET

SIZE = (2000, 1400)
PLACES = [(350, 300), (1650, 320), (1640, 1100), (360, 1080), (1000, 700), (700, 500)]


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    return app


class Glass:
    """The top camera over the glass: shows `image`."""

    def __init__(self):
        self.width, self.height = SIZE
        self.serial = "TOP-1"
        self.connected = True
        self.image = np.full((SIZE[1], SIZE[0], 3), 245, np.uint8)

    def latest(self):
        return Frame(self.image, BGR, 1, time.time())


@pytest.fixture
def rig(qapp):
    top = Glass()
    under = DemoBottomCamera(top)
    under.open()
    dialog = CalibrateDialog(None, top, under)
    yield dialog, top, under
    dialog.done(0)
    dialog.deleteLater()


def put(top, place, angle=0.0):
    top.image, _ = board_at("12349520", place, angle, size=SIZE)


def test_places_of_one_board_give_the_calibration(rig):
    dialog, top, under = rig
    assert not dialog.save_btn.isEnabled() and dialog.fit_text.text() == "0 of at least 4 places."
    for i, place in enumerate(PLACES):
        put(top, place, angle=[0, 10, -15, 5, 30, -5][i])
        dialog.add_place()
        assert len(dialog.places) == i + 1, dialog.message.text()
        assert dialog.save_btn.isEnabled() == (i + 1 >= 4)
    calibration = dialog.calibration
    assert calibration.good and calibration.used == (True,) * 6
    grid = [(x, y) for x in np.linspace(0, SIZE[0], 6) for y in np.linspace(0, SIZE[1], 5)]
    off = np.linalg.norm(bc.to_bottom(calibration.h, grid) - bc.to_bottom(under.mapping(), grid), axis=1)
    assert off.max() < 6                                   # board middles found in two pictures, to a few px
    assert (calibration.top_serial, calibration.bottom_serial) == ("TOP-1", "DEMO-BOTTOM")
    assert len(dialog.bottom_pane.quads) == 6 and len(dialog.top_pane.points) == 6
    assert dialog.fit_text.text().startswith("Calibrated ")

    dialog.remove_last()
    assert len(dialog.places) == 5 and dialog.calibration is not None


def test_more_than_one_board_or_none_is_refused(rig):
    dialog, top, _ = rig
    top.image, _ = cut_scene(["12349520", "12349521"], size=SIZE, cols=2, angles=[0, 0])
    dialog.add_place()
    assert dialog.places == [] and "Top camera: 2 boards found - put exactly ONE board" in dialog.message.text()
    top.image = np.full((SIZE[1], SIZE[0], 3), 245, np.uint8)
    dialog.add_place()
    assert "Top camera: no boards found" in dialog.message.text()


def test_the_board_can_be_clicked_in_the_bottom_picture_instead(rig):
    dialog, top, under = rig
    dialog.by_hand.setChecked(True)
    put(top, PLACES[0])
    dialog.add_place()
    assert dialog.places == [] and dialog.bottom_pane.clickable and not dialog.add_btn.isEnabled()
    assert "Click the middle of the board in the bottom picture" in dialog.message.text()
    x, y = bc.to_bottom(under.mapping(), [PLACES[0]])[0]
    dialog.bottom_pane.clicked.emit(float(x), float(y))
    assert len(dialog.places) == 1 and not dialog.bottom_pane.clickable and dialog.add_btn.isEnabled()
    assert dialog.places[0][1] == (pytest.approx(x), pytest.approx(y))


def test_the_bottom_camera_not_finding_the_board_asks_for_a_click(rig, monkeypatch):
    import ui.calibrate_dialog as module
    dialog, top, under = rig
    real = module.find_boards
    monkeypatch.setattr(module, "find_boards", lambda frame, tol: real(frame, tol) if frame.width == SIZE[0] else [])
    put(top, PLACES[1])
    dialog.add_place()
    assert dialog.bottom_pane.clickable
    assert "Bottom camera: the board was not found by itself (0 found)" in dialog.message.text()
    dialog.remove_last()                                  # changed their mind: back to Add place
    assert not dialog.bottom_pane.clickable and dialog.add_btn.isEnabled()


def test_places_in_a_line_say_what_to_do(rig):
    dialog, top, _ = rig
    for place in [(400, 700), (800, 700), (1200, 700), (1600, 700)]:
        put(top, place)
        dialog.add_place()
    assert len(dialog.places) == 4 and dialog.calibration is None and not dialog.save_btn.isEnabled()
    assert "too close together or in one line" in dialog.fit_text.text()
