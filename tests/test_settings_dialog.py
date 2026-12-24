import pytest
from PySide6.QtCore import QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

import alerts
import config
import hik_camera
from ui.settings_dialog import SettingsDialog
from ui.theme import STYLESHEET


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    return app


@pytest.fixture
def make_dialog(qapp):
    """Build dialogs and tear them down before the QApplication goes away.

    Leaving top-level widgets alive until interpreter shutdown crashes PySide6
    at exit (it destroys the QApplication first).
    """
    made = []

    def make(*args, **kwargs):
        dialog = SettingsDialog(*args, **kwargs)
        made.append(dialog)
        return dialog

    yield make
    for dialog in made:
        dialog.close()
        dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def settings(**overrides):
    return {**config.DEFAULT_SETTINGS, **overrides}


def test_lists_connected_cameras_and_preselects_the_saved_one(fake, make_dialog):
    fake.FAKE.devices = [("MV-CS200-10UC", "DA111"), ("MV-CS200-10UC", "DA222")]
    dialog = make_dialog(None, settings(camera_serial="DA222"))

    labels = [dialog.camera_combo.itemText(i) for i in range(dialog.camera_combo.count())]
    assert labels[0].startswith("Automatic") and "MV-CS200-10UC  (DA111)" in labels
    assert dialog.camera_combo.currentData() == "DA222"
    assert dialog.camera_note.isHidden()


def test_saved_camera_that_is_unplugged_stays_selected(fake, make_dialog):
    fake.FAKE.devices = [("MV-CS200-10UC", "DA111")]
    dialog = make_dialog(None, settings(camera_serial="GONE"))
    assert dialog.camera_combo.currentData() == "GONE"
    assert "not connected" in dialog.camera_combo.currentText()
    assert dialog.values()["camera_serial"] == "GONE"      # saving must not silently switch cameras


def test_no_camera_and_missing_sdk_are_explained_not_fatal(fake, make_dialog, monkeypatch):
    fake.FAKE.devices = []
    dialog = make_dialog(None, settings())
    assert not dialog.camera_note.isHidden() and "USB 3.0" in dialog.camera_note.text()

    monkeypatch.setattr(hik_camera, "_sdk", None)
    monkeypatch.setattr(hik_camera, "mvimport_candidates", lambda: iter([]))
    dialog._refresh_cameras()
    assert "MvImport" in dialog.camera_note.text()
    assert dialog.camera_combo.count() == 1                # just "Automatic"


def test_values_reflect_the_edited_fields(fake, make_dialog):
    dialog = make_dialog(None, settings())
    dialog.output_dir.setText("  D:/Boards  ")
    dialog.image_format.setCurrentIndex(dialog.image_format.findData("png"))
    dialog.jpeg_quality.setValue(80)
    dialog.exposure_auto.setChecked(False)
    dialog.exposure_us.setValue(4500)
    dialog.gain_auto.setChecked(False)
    dialog.gain_db.setValue(6.5)
    dialog.wb_combo.setCurrentIndex(dialog.wb_combo.findData("auto"))
    dialog.gamma_override.setChecked(True)
    dialog.gamma.setValue(2.2)
    dialog.fps.setValue(12)
    dialog.auto_detect.setChecked(False)
    dialog.delay.setValue(2.5)
    dialog.lost_reset.setValue(3)
    dialog.stable_reads.setValue(4)
    dialog.alerts_enabled.setChecked(False)
    dialog.alert_delay.setValue(4.5)
    dialog.show_all.setChecked(True)
    dialog.duplicate_scope.setCurrentIndex(dialog.duplicate_scope.findData("picture"))
    dialog.duplicate_check.setChecked(False)
    blurred = dialog.alert_modes["blurred"]
    blurred.setCurrentIndex(blurred.findData(alerts.IGNORE))

    assert dialog.values() == {
        "output_dir": "D:/Boards", "image_format": "png", "jpeg_quality": 80, "camera_serial": "",
        "exposure_auto": False, "exposure_us": 4500.0, "gain_auto": False, "gain_db": 6.5,
        "white_balance": "auto", "gamma_override": True, "gamma": 2.2,
        "acquisition_fps": 12.0, "auto_detect": False, "capture_delay_seconds": 2.5,
        "barcode_lost_reset_seconds": 3.0, "barcode_stable_reads": 4,
        "alerts_enabled": False, "alert_sound": True, "alert_delay_seconds": 4.5, "show_all_barcodes": True,
        "duplicate_check": False, "duplicate_scope": "picture",
        "alert_modes": {**{kind.key: alerts.ALERT for kind in alerts.KINDS}, "blurred": alerts.IGNORE},
        "bottom_camera": config.BOTTOM_CAMERA_DEFAULTS,                  # untouched
    }
    assert set(dialog.values()) <= set(config.DEFAULT_SETTINGS)   # nothing unknown leaks into settings.json


def test_saved_values_show_up_in_the_fields(fake, make_dialog):
    dialog = make_dialog(None, settings(image_format="png", white_balance="off", gamma_override=True, gamma=2.5))
    assert dialog.image_format.currentData() == "png"
    assert dialog.wb_combo.currentData() == "off"
    assert dialog.gamma_override.isChecked() and dialog.gamma.value() == 2.5


def test_defaults_leave_the_camera_alone(fake, make_dialog):
    values = make_dialog(None, settings()).values()
    assert values["white_balance"] == "camera" and values["gamma_override"] is False
    assert values["image_format"] == "jpg"


def test_jpeg_quality_only_matters_for_jpeg(fake, make_dialog):
    dialog = make_dialog(None, settings())
    assert dialog.jpeg_quality.isEnabled()
    dialog.image_format.setCurrentIndex(dialog.image_format.findData("png"))
    assert not dialog.jpeg_quality.isEnabled()
    dialog.image_format.setCurrentIndex(dialog.image_format.findData("jpg"))
    assert dialog.jpeg_quality.isEnabled()


def test_gamma_value_is_only_editable_when_set_is_ticked(fake, make_dialog):
    dialog = make_dialog(None, settings())
    assert not dialog.gamma.isEnabled()
    dialog.gamma_override.setChecked(True)
    assert dialog.gamma.isEnabled()


def test_balance_now_calls_the_camera_and_reports_the_outcome(fake, make_dialog):
    calls = []
    dialog = make_dialog(None, settings(), on_balance_once=lambda: calls.append(1) or True)
    assert dialog.balance_btn.isEnabled() and dialog.balance_note.isHidden()
    dialog.balance_btn.click()
    assert calls == [1]
    assert not dialog.balance_note.isHidden() and "measured" in dialog.balance_note.text()

    refused = make_dialog(None, settings(), on_balance_once=lambda: False)
    refused.balance_btn.click()
    assert "did not accept" in refused.balance_note.text()


def test_balance_now_is_unavailable_without_a_camera_to_ask(fake, make_dialog):
    assert not make_dialog(None, settings()).balance_btn.isEnabled()                       # no callback
    assert not make_dialog(None, settings(), demo=True, on_balance_once=lambda: True).balance_btn.isEnabled()


def test_manual_fields_are_disabled_while_auto_is_on(fake, make_dialog):
    dialog = make_dialog(None, settings(exposure_auto=True, gain_auto=False))
    assert not dialog.exposure_us.isEnabled() and dialog.gain_db.isEnabled()
    dialog.exposure_auto.setChecked(False)
    dialog.gain_auto.setChecked(True)
    assert dialog.exposure_us.isEnabled() and not dialog.gain_db.isEnabled()


def test_demo_mode_leaves_camera_settings_alone(make_dialog):
    dialog = make_dialog(None, settings(), demo=True)
    values = dialog.values()
    assert not dialog.camera_combo.isEnabled() and not dialog.exposure_us.isEnabled()
    assert "camera_serial" not in values and "exposure_us" not in values
    assert values["output_dir"] == config.DEFAULT_SETTINGS["output_dir"]
    assert "white_balance" not in values and "gamma" not in values and "bottom_camera" not in values
    assert not dialog.wb_combo.isEnabled() and not dialog.gamma_override.isEnabled()
    assert not dialog.bottom_camera.camera_combo.isEnabled() and not dialog.bottom_camera.exposure_us.isEnabled()
    assert values["image_format"] == "jpg"       # saving options still apply in demo mode


def test_empty_output_folder_is_not_accepted(fake, make_dialog):
    dialog = make_dialog(None, settings())
    dialog.output_dir.setText("   ")
    dialog._accept()
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_dialog_is_tall_enough_for_its_wrapped_notes(fake, make_dialog):
    """Wrapped notes need extra height; without it the controls above get squashed."""
    fake.FAKE.devices = []                                   # shows the "no camera" note too
    dialog = make_dialog(None, settings())
    dialog.show()
    QTest.qWait(150)
    assert dialog.height() >= dialog.layout().totalHeightForWidth(dialog.width())
    for spin in (dialog.exposure_us, dialog.gain_db, dialog.fps, dialog.delay):
        assert spin.height() >= spin.sizeHint().height() - 2, "a control was squashed"
    dialog.close()


def test_alert_sound_and_delay_follow_the_alert_switch(fake, make_dialog):
    dialog = make_dialog(None, settings(alerts_enabled=True))
    assert dialog.alert_sound.isEnabled() and dialog.alert_delay.isEnabled()
    dialog.alerts_enabled.setChecked(False)
    assert not dialog.alert_sound.isEnabled() and not dialog.alert_delay.isEnabled()


def test_auto_detect_is_on_by_default_and_owns_the_timing_fields(fake, make_dialog):
    dialog = make_dialog(None, settings())
    assert config.DEFAULT_SETTINGS["auto_detect"] is True
    assert dialog.auto_detect.isChecked() and dialog.values()["auto_detect"] is True
    assert dialog.delay.isEnabled() and dialog.lost_reset.isEnabled()
    dialog.auto_detect.setChecked(False)                   # CAPTURE button: no countdown, nothing to lose
    assert not dialog.delay.isEnabled() and not dialog.lost_reset.isEnabled()
    assert dialog.values()["auto_detect"] is False
    assert dialog.stable_reads.isEnabled()                 # still how many reads make an SN sure

    saved_off = make_dialog(None, settings(auto_detect=False))
    assert not saved_off.auto_detect.isChecked() and not saved_off.delay.isEnabled()


@pytest.mark.parametrize("tab", [0, 1, 2], ids=["general", "alerts", "bottom camera"])
def test_every_checkbox_label_fits(fake, make_dialog, tab):
    from PySide6.QtWidgets import QCheckBox

    dialog = make_dialog(None, settings())
    dialog.tabs.setCurrentIndex(tab)
    dialog.show()
    QApplication.processEvents()
    boxes = [b for b in dialog.findChildren(QCheckBox) if b.isVisible()]
    assert (dialog.show_all, dialog.alerts_enabled, dialog.bottom_camera.exposure_auto)[tab] in boxes
    cut = [b.text() for b in boxes if b.width() < b.sizeHint().width()]
    assert cut == []


# ---------- the Alerts tab ----------

def test_the_alerts_tab_has_a_choice_for_every_kind_of_problem(fake, make_dialog):
    from PySide6.QtWidgets import QComboBox, QLabel

    dialog = make_dialog(None, settings())
    assert dialog.tabs.tabText(1) == "Alerts"
    assert list(dialog.alert_modes) == [kind.key for kind in alerts.KINDS]
    page = dialog.tabs.widget(1)
    labels = {label.text() for label in page.findChildren(QLabel)}
    assert {kind.label for kind in alerts.KINDS} <= labels
    for combo in dialog.alert_modes.values():
        assert isinstance(combo, QComboBox) and combo.parent() is not None
        assert [combo.itemData(i) for i in range(combo.count())] == list(alerts.MODES)
        assert [combo.itemText(i) for i in range(combo.count())] == ["Hold + alert", "Hold silently", "Ignore"]
        assert combo.currentData() == alerts.ALERT


def test_the_saved_choices_show_up_and_can_be_put_back(fake, make_dialog):
    dialog = make_dialog(None, settings(alert_modes={"blurred": "ignore", "not_in_list": "hold"}))
    assert dialog.alert_modes["blurred"].currentData() == alerts.IGNORE
    assert dialog.alert_modes["not_in_list"].currentData() == alerts.HOLD
    assert dialog.alert_modes["sn_not_read"].currentData() == alerts.ALERT
    from PySide6.QtWidgets import QPushButton

    reset = next(b for b in dialog.tabs.widget(1).findChildren(QPushButton) if b.text() == "All back to Hold + alert")
    reset.click()
    assert set(dialog.values()["alert_modes"].values()) == {alerts.ALERT}


def test_the_old_image_quality_switch_shows_as_ignore(fake, make_dialog):
    dialog = make_dialog(None, settings(quality_check=False))
    assert {dialog.alert_modes[k].currentData() for k in alerts.IMAGE_KINDS} == {alerts.IGNORE}
    assert dialog.alert_modes["sn_not_read"].currentData() == alerts.ALERT


# ---------- the Bottom camera tab ----------

def test_the_bottom_camera_is_chosen_by_hand_and_keeps_its_own_settings(fake, make_dialog):
    fake.FAKE.devices = [("MV-CS200-10UC", "DA111"), ("MV-CS060-10UC", "DA222")]
    saved = {**config.BOTTOM_CAMERA_DEFAULTS, "camera_serial": "DA222", "exposure_us": 30000.0,
             "picture": {"sharpen": 1.0}, "calibration": {"error_px": 2.0}}
    dialog = make_dialog(None, settings(camera_serial="DA111", bottom_camera=saved))
    bottom = dialog.bottom_camera
    assert dialog.tabs.tabText(2) == "Bottom camera"
    assert bottom.camera_combo.itemText(0) == "Not chosen"          # never "the first one found"
    assert bottom.camera_combo.currentData() == "DA222" and bottom.exposure_us.value() == 30000
    assert dialog.camera_combo.currentData() == "DA111"             # the top camera's own choice

    bottom.exposure_auto.setChecked(False)
    bottom.exposure_us.setValue(12000)
    bottom.fps.setValue(4)
    values = dialog.values()["bottom_camera"]
    assert values["camera_serial"] == "DA222" and values["exposure_us"] == 12000.0
    assert values["acquisition_fps"] == 4.0 and values["exposure_auto"] is False
    assert values["picture"] == {"sharpen": 1.0} and values["calibration"] == {"error_px": 2.0}   # kept
    assert dialog.values()["exposure_us"] == config.DEFAULT_SETTINGS["exposure_us"]   # the top's untouched


def test_a_new_bottom_camera_starts_slow_and_not_chosen(fake, make_dialog):
    dialog = make_dialog(None, settings())
    assert dialog.bottom_camera.camera_combo.currentData() == ""
    assert dialog.bottom_camera.fps.value() == 3.0


def test_one_camera_cannot_be_top_and_bottom(fake, make_dialog):
    fake.FAKE.devices = [("MV-CS200-10UC", "DA111"), ("MV-CS060-10UC", "DA222")]
    dialog = make_dialog(None, settings(camera_serial="DA111"))
    bottom = dialog.bottom_camera
    bottom.camera_combo.setCurrentIndex(bottom.camera_combo.findData("DA111"))
    dialog._accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.tabs.currentIndex() == 2 and "top camera already" in bottom.camera_note.text()
    bottom.camera_combo.setCurrentIndex(bottom.camera_combo.findData("DA222"))
    dialog._accept()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_balance_now_asks_the_bottom_camera_for_the_bottom(fake, make_dialog):
    asked = []
    dialog = make_dialog(None, settings(), on_balance_once=lambda: asked.append("top") or True,
                         on_balance_bottom=lambda: asked.append("bottom") or True)
    dialog.bottom_camera.balance_btn.click()
    dialog.balance_btn.click()
    assert asked == ["bottom", "top"]
    assert not make_dialog(None, settings()).bottom_camera.balance_btn.isEnabled()   # nothing to ask


def _calibration(made="2026-12-20"):
    import bottom_calibration as bc
    from demo_source import bottom_mapping
    h = bottom_mapping((2000, 1400), (2048, 1536))
    top = [(300, 250), (1700, 260), (1680, 1150), (320, 1130), (1000, 700)]
    return bc.fit(list(zip(top, bc.to_bottom(h, top))), (2000, 1400), (2048, 1536), made=made)


def test_calibrate_keeps_the_new_calibration_for_save_and_cancel_keeps_the_old(fake, make_dialog):
    old = _calibration("2026-12-01")
    dialog = make_dialog(None, settings(bottom_camera={"calibration": old.to_dict()}),
                         on_calibrate=lambda parent: asked.append(parent) or answers.pop(0))
    asked, answers = [], [None, _calibration("2026-12-20")]
    assert dialog.calibration_status.text() == "Calibrated 2026-12-01: 5 places, error 0.0 px."
    assert dialog.calibrate_btn.isEnabled()

    dialog.calibrate_btn.click()                                   # the operator cancelled it
    assert asked == [dialog] and dialog.values()["bottom_camera"]["calibration"] == old.to_dict()
    dialog.calibrate_btn.click()
    assert dialog.calibration_status.text() == ("New: calibrated 2026-12-20: 5 places, error 0.0 px. "
                                                "Kept when you press Save.")
    assert dialog.values()["bottom_camera"]["calibration"]["made"] == "2026-12-20"


def test_calibrate_needs_the_bottom_camera_open_and_is_not_for_the_demo(fake, make_dialog):
    dialog = make_dialog(None, settings())
    assert not dialog.calibrate_btn.isEnabled()
    assert dialog.calibration_status.text().startswith("Not calibrated: each board's bottom is found by itself once")
    demo = make_dialog(None, settings(), demo=True, on_calibrate=lambda parent: None)
    assert not demo.calibrate_btn.isEnabled()


def test_where_duplicates_are_looked_for(fake, make_dialog):
    dialog = make_dialog(None, settings())
    twice, before = dialog.alert_modes["sn_duplicate"], dialog.alert_modes["captured_before"]
    assert dialog.values()["duplicate_check"] is True and dialog.values()["duplicate_scope"] == "all"
    assert twice.isEnabled() and before.isEnabled()
    dialog.duplicate_scope.setCurrentIndex(dialog.duplicate_scope.findData("picture"))
    assert twice.isEnabled() and not before.isEnabled()
    dialog.duplicate_check.setChecked(False)
    assert not twice.isEnabled() and not before.isEnabled() and not dialog.duplicate_scope.isEnabled()

    dialog = make_dialog(None, settings(duplicate_check=False, duplicate_scope="picture"))
    assert not dialog.duplicate_check.isChecked() and dialog.duplicate_scope.currentData() == "picture"
