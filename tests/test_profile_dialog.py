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


def test_it_opens_with_room_for_every_field(dialog):
    # the learned-size and normal-picture notes wrap over several lines; squeezed,
    # the text boxes above them clipped their letters
    from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit

    dialog.show()
    QApplication.processEvents()
    fields = [w for kind in (QLineEdit, QAbstractSpinBox, QComboBox) for w in dialog.findChildren(kind)
              if w.isVisible() and not isinstance(w.parent(), QAbstractSpinBox)]
    assert len(fields) >= 7
    squeezed = [(w.objectName() or type(w).__name__, w.height(), w.sizeHint().height())
                for w in fields if w.height() < w.sizeHint().height()]
    assert squeezed == []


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


def test_the_learned_normal_picture_is_shown_and_can_be_forgotten(qapp, tmp_path):
    import quality
    from quality import Quality
    learned = quality.learn([Quality(25.0, 80.0, 0.2)] * 8)
    store = ProfileStore([Profile(name="Board A", quality_ref=learned), Profile(name="Board B")],
                         "Board A", tmp_path / "profiles.json")
    dialog = ProfileDialog(None, store)
    try:
        assert dialog.quality_label.text().startswith("Normal picture learned from 8 boards: sharpness 25.0")
        dialog.forget_quality_btn.click()
        assert "not learned yet (0 of 5 boards)" in dialog.quality_label.text()
        assert not dialog.forget_quality_btn.isEnabled()
        dialog.save_btn.click()
        profiles, _ = dialog.result_profiles()
        assert profiles[0].quality_ref is None
        dialog.list.setCurrentRow(1)
        assert "not learned yet" in dialog.quality_label.text()
    finally:
        dialog.close()
        dialog.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_a_damaged_quality_reference_is_dropped_on_load():
    assert Profile.from_dict({"name": "X", "quality_ref": {"sharpness": 1}}).quality_ref is None
    assert Profile.from_dict({"name": "X", "quality_ref": "junk"}).quality_ref is None


def test_a_reference_learned_with_the_older_focus_measure_is_learned_again():
    import quality
    from quality import Quality
    learned = quality.learn([Quality(25.0, 80.0, 0.2)] * 8)
    assert Profile.from_dict({"name": "X", "quality_ref": learned}).quality_ref == learned
    older = {k: v for k, v in learned.items() if k != "focus"}     # as version 1.4 stored it
    assert Profile.from_dict({"name": "X", "quality_ref": older}).quality_ref is None
    fresh = quality.learn([Quality(10.0, 80.0, 0.2)], older)        # nothing carried over from it
    assert fresh["samples"] == 1 and fresh["sharpness"] == 10.0
