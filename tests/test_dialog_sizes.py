"""Every dialog opens big enough for its content, whatever the font.

Windows draws the UI font (Segoe UI) larger than the Linux test machines draw
theirs. A dialog with a fixed minimum size then squashed its controls and cut
off checkbox labels on Windows only; the 12 pt case reproduces that here.
"""
import re

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QLineEdit

import config
import sn_list
from profiles import Profile, ProfileStore
from ui.calibrate_dialog import CalibrateDialog
from ui.manual_sn_dialog import ManualSnDialog
from ui.profile_dialog import ProfileDialog
from ui.search_dialog import SearchDialog
from ui.settings_dialog import SettingsDialog
from ui.sn_list_dialog import MissingDialog
from ui.theme import STYLESHEET


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    return app


@pytest.fixture(params=[None, 12.0], ids=["default font", "12 pt font"])
def font(qapp, request):
    before = qapp.font()
    if request.param:
        bigger = qapp.font()
        bigger.setPointSizeF(request.param)
        qapp.setFont(bigger)
    yield
    qapp.setFont(before)


def pump(ms=150):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _on_tab(dialog, index):
    dialog.tabs.setCurrentIndex(index)
    return dialog


def _calibrate_dialog():
    import numpy as np

    from demo_source import DemoBottomCamera
    from frame import BGR, Frame

    class Top:
        width, height, serial, connected = 2000, 1400, "TOP", True

        def latest(self):
            return Frame(np.full((1400, 2000, 3), 245, np.uint8), BGR, 1, 0.0)

    under = DemoBottomCamera(Top())
    under.open()
    return CalibrateDialog(None, under.top, under)


LOT = sn_list.SnList(name="lot_7.xlsx", sns=[str(12349500 + i) for i in range(30)])

DIALOGS = {
    # not demo, no camera connected: the camera card shows its extra note too
    "settings": lambda tmp: SettingsDialog(None, {**config.DEFAULT_SETTINGS, "output_dir": str(tmp)}),
    "settings, alerts tab": lambda tmp: _on_tab(SettingsDialog(None, {**config.DEFAULT_SETTINGS, "output_dir": str(tmp)}), 1),
    "settings, bottom camera tab": lambda tmp: _on_tab(SettingsDialog(None, {**config.DEFAULT_SETTINGS,
                                                                            "output_dir": str(tmp)}), 2),
    "profiles": lambda tmp: ProfileDialog(None, ProfileStore(
        [Profile(name="Board A"), Profile(name="Board B", panel_enabled=True)], "Board A", tmp / "profiles.json")),
    "profiles, codes in view": lambda tmp: ProfileDialog(None, ProfileStore(
        [Profile(name="Board A", board_code="2d")], "Board A", tmp / "profiles.json"),
        codes=[(f"1234B56B7654321-0000{i:02d}-REV-A-LONG-SUFFIX", "DataMatrix") for i in range(12)]),
    "search": lambda tmp: SearchDialog(None, tmp, "1234"),
    "calibrate the bottom camera": lambda tmp: _calibrate_dialog(),
    "missing SNs": lambda tmp: MissingDialog(None, LOT),
    "type an SN": lambda tmp: ManualSnDialog(None, "Board 3", "Type or scan the SN of board 3", current="12349599",
                                             pattern=re.compile(r"^\d{8}$"), sn_list=LOT),
}


@pytest.mark.parametrize("name", list(DIALOGS))
def test_dialog_opens_big_enough_for_its_content(name, font, fake, tmp_path):
    fake.FAKE.devices = []
    dialog = DIALOGS[name](tmp_path)
    try:
        dialog.show()
        pump()
        layout = dialog.layout()
        assert dialog.width() >= layout.totalMinimumSize().width()
        if layout.hasHeightForWidth():
            assert dialog.height() >= layout.totalHeightForWidth(dialog.width())

        cut = [b.text() for b in dialog.findChildren(QCheckBox) if b.isVisible() and b.width() < b.sizeHint().width()]
        assert cut == [], "checkbox labels cut off"
        fields = [w for kind in (QLineEdit, QAbstractSpinBox, QComboBox) for w in dialog.findChildren(kind)
                  if w.isVisible() and not isinstance(w.parent(), (QAbstractSpinBox, QComboBox))]
        squashed = [(type(w).__name__, w.height(), w.sizeHint().height())
                    for w in fields if w.height() < w.sizeHint().height() - 1]
        assert squashed == [], "fields squashed"
    finally:
        dialog.close()
        dialog.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
