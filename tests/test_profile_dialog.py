"""The product profile editor: fields reach the profile, Save only when valid."""
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from profiles import Profile, ProfileStore
from ui.profile_dialog import ProfileDialog
from ui.theme import STYLESHEET


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    return app


@pytest.fixture
def dialog(qapp, tmp_path):
    store = ProfileStore([Profile(name="Board A", outline_buffer=0.15),
                          Profile(name="Board B", outline_buffer=0.0)], "Board A", tmp_path / "profiles.json")
    made = ProfileDialog(None, store)
    yield made
    made.close()
    made.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_outline_buffer_is_shown_per_profile_and_saved(dialog):
    assert dialog.buffer.value() == 15
    dialog.list.setCurrentRow(1)
    assert dialog.buffer.value() == 0

    dialog.buffer.setValue(12)
    dialog.save_btn.click()
    profiles, active = dialog.result_profiles()
    assert active == "Board B"
    assert [p.outline_buffer for p in profiles] == [0.15, 0.12]


def test_outline_buffer_has_a_sensible_range(dialog):
    dialog.buffer.setValue(500)
    assert dialog.buffer.value() == 50
    dialog.buffer.setValue(-5)
    assert dialog.buffer.value() == 0


def test_an_invalid_pattern_blocks_save(dialog):
    dialog.pattern.setText("([")
    assert not dialog.save_btn.isEnabled()
    dialog.pattern.setText(r"^\d{8}$")
    assert dialog.save_btn.isEnabled()
