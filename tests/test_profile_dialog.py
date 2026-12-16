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


CODES = [("1234B56B7654321-000008", "DataMatrix"), ("PN1000001", "Code128"), ("12349524", "Code128")]


@pytest.fixture
def with_codes(qapp, tmp_path):
    store = ProfileStore([Profile(name="New product", board_code="2d", sn_pattern="^[A-Z0-9]+$", panel_enabled=False)],
                         "New product", tmp_path / "profiles.json")
    made = ProfileDialog(None, store, codes=CODES)
    yield made
    made.close()
    made.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _pick(dialog, text):
    index = dialog.code_pick.findData(text)
    assert index > 0
    dialog.code_pick.setCurrentIndex(index)
    dialog.code_pick.activated.emit(index)


def test_the_presets_say_which_take_a_dash(dialog):
    presets = {dialog.presets.itemText(i): dialog.presets.itemData(i) for i in range(1, dialog.presets.count())}
    assert presets["Letters and digits (no -)"] == "^[A-Z0-9]+$"
    assert presets["Letters, digits and -"] == "^[A-Z0-9-]+$"
    dialog.presets.activated.emit(list(presets).index("Letters, digits and -") + 1)
    assert dialog.pattern.text() == "^[A-Z0-9-]+$"


def test_codes_in_view_are_listed_and_tested_with_their_type(with_codes):
    d = with_codes
    assert d.code_pick.isEnabled() and d.code_pick.count() == 1 + len(CODES)
    assert d.code_pick.itemText(0).startswith("Pick one of 3 codes")
    assert d.code_pick.itemText(1) == "1234B56B7654321-000008   (DataMatrix)"
    assert not d.use_code_btn.isEnabled()

    _pick(d, "1234B56B7654321-000008")           # right type, but the pattern has no "-"
    assert d.sample.text() == "1234B56B7654321-000008"
    assert d.sample_result.text() == "✗ not an SN: pattern does not match"
    assert d.use_code_btn.isEnabled()
    _pick(d, "12349524")                          # matches the pattern, but it is a 1D barcode
    assert d.sample_result.text() == "✗ not an SN: it is a 1D barcode"
    d.pattern.setText("^[A-Z0-9-]+$")
    _pick(d, "1234B56B7654321-000008")
    assert d.sample_result.text() == "✓ board SN"
    d.sample.setText("TYPED-1")                   # typed by hand: the type is not known, the pattern decides
    assert d.sample_result.text() == "✓ board SN"


def test_use_as_sn_sets_the_type_and_pattern_and_the_scan_then_reads_it(with_codes):
    from board_layout import build_scan
    from barcode_scanner import Detection
    d = with_codes
    _pick(d, "PN1000001")
    d.use_code_btn.click()
    assert d.code_type.currentData() == "1d" and d.pattern.text() == r"^[A-Z]{2}\d{7}$"
    assert d.sample_result.text() == "✓ board SN"

    _pick(d, "1234B56B7654321-000008")
    d.use_code_btn.click()
    assert d.code_type.currentData() == "2d" and d.pattern.text() == r"^\d{4}[A-Z]\d{2}[A-Z]\d{7}-\d{6}$"
    assert d.sample_result.text() == "✓ board SN"
    d.save_btn.click()
    profiles, active = d.result_profiles()
    assert active == "New product"
    profile = profiles[0]
    assert (profile.board_code, profile.sn_pattern) == ("2d", r"^\d{4}[A-Z]\d{2}[A-Z]\d{7}-\d{6}$")

    def det(text, sym):
        return Detection(text, (0, 0, 20, 20), sym, ((0, 0), (20, 0), (20, 20), (0, 20)))
    scan = build_scan([det("1234T56T7654321-000009", "DataMatrix"), det("PN1000001", "Code128")], profile)
    assert [b.sn for b in scan.boards] == ["1234T56T7654321-000009"]


def test_without_codes_in_view_the_row_says_how_to_get_them(dialog):
    assert not dialog.code_pick.isEnabled() and dialog.code_pick.count() == 1
    assert dialog.code_pick.currentText() == "Put a board under the camera to list its codes here"
    assert not dialog.use_code_btn.isEnabled()
    dialog.use_code_btn.click()                   # disabled: nothing changes
    assert dialog.pattern.text() == r"^\d{8}$"


# ---------- the bottom camera, per product ----------

def test_each_product_chooses_whether_the_bottom_is_captured(qapp, tmp_path):
    store = ProfileStore([Profile(name="Top only"), Profile(name="Both sides", capture_bottom=True)],
                         "Top only", tmp_path / "profiles.json")
    dialog = ProfileDialog(None, store, bottom_camera="DA222")
    try:
        assert not dialog.bottom.isChecked()
        dialog.list.setCurrentRow(1)
        assert dialog.bottom.isChecked() and dialog.bottom_note.isHidden()
        dialog.list.setCurrentRow(0)
        dialog.bottom.setChecked(True)
        dialog.save_btn.click()
        profiles, _ = dialog.result_profiles()
        assert [p.capture_bottom for p in profiles] == [True, True]
    finally:
        dialog.close()
        dialog.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_ticking_the_bottom_without_a_bottom_camera_says_where_to_choose_it(qapp, tmp_path):
    store = ProfileStore([Profile(name="Board A")], "Board A", tmp_path / "profiles.json")
    dialog = ProfileDialog(None, store)
    try:
        dialog.show()
        assert dialog.bottom_note.isHidden()
        dialog.bottom.setChecked(True)
        assert not dialog.bottom_note.isHidden() and "Settings → Bottom camera" in dialog.bottom_note.text()
    finally:
        dialog.close()
        dialog.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_the_bottom_choice_survives_the_profiles_file(tmp_path):
    store = ProfileStore([Profile(name="Both sides", capture_bottom=True)], "Both sides", tmp_path / "profiles.json")
    store.save()
    again = ProfileStore.load(tmp_path / "profiles.json")
    assert again.get("Both sides").capture_bottom is True
    assert Profile.from_dict({"name": "X"}).capture_bottom is False      # profiles from before 2.0
