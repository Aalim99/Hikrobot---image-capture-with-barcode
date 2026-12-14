"""Settings dialog. Returns the edited values; the main window applies them.

Two tabs: General (saving, auto-capture, camera) and Alerts (the banner and
beep, and what to do about each kind of problem: one row per alerts.KINDS
entry, so a new kind of alert shows up here by itself).
"""
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QGridLayout,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shiboken6 import isValid

import alerts
import hik_camera
from app_paths import app_dir
from ui.sizing import fit_to_content

MIN_WIDTH = 1000


def log_folder():
    return app_dir() / "logs"


def _open_log_folder():
    folder = log_folder()
    folder.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def _section(title):
    card = QFrame()
    card.setObjectName("card")
    outer = QVBoxLayout(card)
    outer.setContentsMargins(18, 14, 18, 16)
    outer.setSpacing(10)
    caption = QLabel(title.upper())
    caption.setObjectName("caption")
    outer.addWidget(caption)
    form = QFormLayout()
    form.setHorizontalSpacing(16)
    form.setVerticalSpacing(10)
    outer.addLayout(form)
    return card, form, outer


def _note(text=""):
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def _row(*widgets):
    row = QHBoxLayout()
    row.setSpacing(12)
    for widget in widgets:
        row.addWidget(widget)
    return row


def _spin(low, high, value, decimals=None, step=None, suffix=""):
    box = QDoubleSpinBox() if decimals is not None else QSpinBox()
    if decimals is not None:
        box.setDecimals(decimals)
    box.setRange(low, high)
    if step:
        box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(suffix)
    box.setFixedWidth(150)
    return box


def _show_mode(combo):
    """A choice other than the default stands out (the theme colours by 'mode')."""
    combo.setProperty("mode", combo.currentData())
    combo.style().unpolish(combo)
    combo.style().polish(combo)


class SettingsDialog(QDialog):
    def __init__(self, parent, settings: dict, demo: bool = False, on_balance_once=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self._settings = settings
        self._demo = demo
        self._on_balance_once = on_balance_once   # callable -> bool, measures white balance now

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        # ---- saving ----
        saving, form, saving_box = _section("Saving")
        self.output_dir = QLineEdit(settings["output_dir"])
        browse = QPushButton("Browse…")
        browse.setProperty("variant", "ghost")
        browse.clicked.connect(self._browse)
        row = _row(self.output_dir, browse)
        row.setStretch(0, 1)
        form.addRow("Output folder", row)
        self.image_format = QComboBox()
        self.image_format.addItem("JPEG", "jpg")
        self.image_format.addItem("PNG (lossless)", "png")
        self.image_format.setCurrentIndex(max(self.image_format.findData(settings.get("image_format", "jpg")), 0))
        form.addRow("Image format", self.image_format)
        self.jpeg_quality = _spin(1, 100, int(settings["jpeg_quality"]))
        form.addRow("JPEG quality", self.jpeg_quality)
        saving_box.addWidget(_note("PNG keeps every pixel exactly, but the files are several times larger "
                                   "than JPEG and a 20-26 MP picture can take a few seconds to write."))
        self.image_format.currentIndexChanged.connect(self._format_changed)
        self._format_changed()

        # ---- camera ----
        camera, form, camera_box = _section("Camera")
        self.camera_combo = QComboBox()
        refresh = QPushButton("Refresh")
        refresh.setProperty("variant", "ghost")
        refresh.clicked.connect(self._refresh_cameras)
        row = _row(self.camera_combo, refresh)
        row.setStretch(0, 1)
        form.addRow("Device", row)

        self.exposure_auto = QCheckBox("Auto")
        self.exposure_us = _spin(20, 800000, float(settings["exposure_us"]), decimals=0, step=500, suffix=" µs")
        row = _row(self.exposure_auto, self.exposure_us)
        row.addStretch()
        form.addRow("Exposure", row)

        self.gain_auto = QCheckBox("Auto")
        self.gain_db = _spin(0, 48, float(settings["gain_db"]), decimals=1, step=0.5, suffix=" dB")
        row = _row(self.gain_auto, self.gain_db)
        row.addStretch()
        form.addRow("Gain", row)

        self.wb_combo = QComboBox()
        self.wb_combo.addItem("Camera default (don't change)", "camera")
        self.wb_combo.addItem("Auto", "auto")
        self.wb_combo.addItem("Off", "off")
        self.wb_combo.setCurrentIndex(max(self.wb_combo.findData(settings.get("white_balance", "camera")), 0))
        self.balance_btn = QPushButton("Balance now")
        self.balance_btn.setProperty("variant", "ghost")
        self.balance_btn.setToolTip("Point the camera at a white or grey sheet, then click.")
        self.balance_btn.clicked.connect(self._balance_now)
        row = _row(self.wb_combo, self.balance_btn)
        row.setStretch(0, 1)
        form.addRow("White balance", row)

        self.gamma_override = QCheckBox("Set")
        self.gamma = _spin(0.1, 4.0, float(settings.get("gamma", 1.0)), decimals=2, step=0.1)
        self.gamma_override.setChecked(bool(settings.get("gamma_override", False)))
        self.gamma.setEnabled(self.gamma_override.isChecked())
        self.gamma_override.toggled.connect(self.gamma.setEnabled)
        row = _row(self.gamma_override, self.gamma)
        row.addStretch()
        form.addRow("Gamma", row)

        self.fps = _spin(1, 60, float(settings["acquisition_fps"]), decimals=1, step=1, suffix=" fps")
        form.addRow("Frame rate cap", self.fps)
        camera_box.addWidget(_note("A full frame from a 20-26 MP camera is 20-26 MB, so ~10 fps is plenty for "
                                   "reading barcodes and keeps the USB 3.0 link comfortable."))
        camera_box.addWidget(_note("'Camera default' puts back whatever the camera had when it connected. "
                                   "Settings a camera does not support are skipped; a warning then appears "
                                   "next to the camera name."))
        self.balance_note = _note()
        self.balance_note.hide()
        camera_box.addWidget(self.balance_note)
        self.camera_note = _note()
        self.camera_note.hide()
        camera_box.addWidget(self.camera_note)

        self.exposure_auto.setChecked(bool(settings["exposure_auto"]))
        self.gain_auto.setChecked(bool(settings["gain_auto"]))
        self.exposure_auto.toggled.connect(lambda on: self.exposure_us.setEnabled(not on))
        self.gain_auto.toggled.connect(lambda on: self.gain_db.setEnabled(not on))
        self.exposure_us.setEnabled(not self.exposure_auto.isChecked())
        self.gain_db.setEnabled(not self.gain_auto.isChecked())

        # ---- auto capture ----
        auto, form, _ = _section("Auto-capture")
        self.auto_detect = QCheckBox("Find the boards and capture by itself")
        self.auto_detect.setChecked(bool(settings.get("auto_detect", True)))
        self.auto_detect.setToolTip("On: the boards are read all the time and captured as soon as every SN is read.\n"
                                    "Off: nothing is read until CAPTURE (F2) is pressed; then the boards in view "
                                    "are read and captured once.")
        form.addRow("Auto detect", self.auto_detect)
        self.delay = _spin(0, 60, float(settings["capture_delay_seconds"]), decimals=1, step=0.5, suffix=" s")
        form.addRow("Delay after barcode is read", self.delay)
        self.lost_reset = _spin(0, 60, float(settings["barcode_lost_reset_seconds"]), decimals=1, step=0.5, suffix=" s")
        form.addRow("Barcode gone before re-capture", self.lost_reset)
        self.stable_reads = _spin(1, 10, int(settings["barcode_stable_reads"]))
        form.addRow("Identical reads required", self.stable_reads)
        # the delay and the re-capture wait only apply when the boards are captured by themselves
        self.auto_detect.toggled.connect(lambda on: (self.delay.setEnabled(on), self.lost_reset.setEnabled(on)))
        self.delay.setEnabled(self.auto_detect.isChecked())
        self.lost_reset.setEnabled(self.auto_detect.isChecked())
        self.show_all = QCheckBox("Show every barcode, not just the SNs")
        self.show_all.setChecked(bool(settings.get("show_all_barcodes", False)))
        form.addRow("Setup aid", self.show_all)

        # General tab, two columns: Saving + Auto-capture on the left, Camera on the right
        general = QWidget()
        columns = QHBoxLayout(general)
        columns.setContentsMargins(0, 12, 0, 0)
        columns.setSpacing(14)
        left, right = QVBoxLayout(), QVBoxLayout()
        left.setSpacing(14)
        left.addWidget(saving)
        left.addWidget(auto)
        left.addStretch()
        right.addWidget(camera)
        right.addStretch()
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)

        self.tabs = QTabWidget()
        self.tabs.addTab(general, "General")
        self.tabs.addTab(self._alerts_tab(settings), "Alerts")
        root.addWidget(self.tabs)

        # ---- buttons ----
        buttons = QHBoxLayout()
        logs = QPushButton("Open log folder")
        logs.setProperty("variant", "ghost")
        logs.setToolTip(f"The app's error and event log: {log_folder()}")
        logs.clicked.connect(_open_log_folder)
        buttons.addWidget(logs)
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setProperty("variant", "primary")
        save.setDefault(True)
        save.clicked.connect(self._accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        root.addLayout(buttons)

        if demo:
            for widget in (self.camera_combo, refresh, self.exposure_auto, self.exposure_us,
                           self.gain_auto, self.gain_db, self.fps, self.wb_combo, self.balance_btn,
                           self.gamma_override, self.gamma):
                widget.setEnabled(False)
            self.camera_note.setText("Demo mode: the camera is simulated, so camera settings are off.")
            self.camera_note.show()
            self.camera_combo.addItem("Demo camera (synthetic)", "")
        else:
            self._fill_cameras()
        if self._on_balance_once is None:
            self.balance_btn.setEnabled(False)
        fit_to_content(self, MIN_WIDTH)

    def _alerts_tab(self, settings):
        page = QWidget()
        columns = QHBoxLayout(page)
        columns.setContentsMargins(0, 12, 0, 0)
        columns.setSpacing(14)

        # ---- the banner and the beep ----
        banner, form, banner_box = _section("Banner and sound")
        self.alerts_enabled = QCheckBox("Red banner when boards need the operator")
        self.alerts_enabled.setChecked(bool(settings.get("alerts_enabled", True)))
        form.addRow("Alert", self.alerts_enabled)
        self.alert_sound = QCheckBox("Beep while the alert is showing")
        self.alert_sound.setChecked(bool(settings.get("alert_sound", True)))
        form.addRow("Sound", self.alert_sound)
        self.alert_delay = _spin(0, 30, float(settings.get("alert_delay_seconds", 2.0)), decimals=1, step=0.5, suffix=" s")
        form.addRow("Alert after", self.alert_delay)
        self.alerts_enabled.toggled.connect(lambda on: (self.alert_sound.setEnabled(on), self.alert_delay.setEnabled(on)))
        self.alert_sound.setEnabled(self.alerts_enabled.isChecked())
        self.alert_delay.setEnabled(self.alerts_enabled.isChecked())
        banner_box.addWidget(_note("These apply to every problem set to 'Hold + alert'. "
                                   "Switching the banner off makes all of them silent."))
        for mode in alerts.MODES:
            banner_box.addWidget(_note(f"{alerts.MODE_LABELS[mode]}: {alerts.MODE_TIPS[mode]}"))

        # ---- one row per kind of problem ----
        problems, _, problems_box = _section("What to do about each problem")
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        modes = alerts.modes_from(settings)
        self.alert_modes = {}
        row, group = 0, None
        for kind in alerts.KINDS:
            if kind.group != group:
                group = kind.group
                caption = QLabel(group.upper())
                caption.setObjectName("caption")
                grid.addWidget(caption, row, 0, 1, 2)
                row += 1
            label = QLabel(kind.label)
            label.setToolTip(kind.explains)
            combo = QComboBox()
            for mode in alerts.MODES:
                combo.addItem(alerts.MODE_LABELS[mode], mode)
                combo.setItemData(combo.count() - 1, alerts.MODE_TIPS[mode], Qt.ToolTipRole)
            combo.setCurrentIndex(combo.findData(modes[kind.key]))
            combo.setToolTip(kind.explains)
            _show_mode(combo)
            combo.currentIndexChanged.connect(lambda _=0, c=combo: _show_mode(c))
            grid.addWidget(label, row, 0)
            grid.addWidget(combo, row, 1)
            self.alert_modes[kind.key] = combo
            row += 1
        grid.setColumnStretch(0, 1)
        problems_box.addLayout(grid)
        reset = QPushButton("All back to Hold + alert")
        reset.setProperty("variant", "ghost")
        reset.clicked.connect(self._reset_alert_modes)
        problems_box.addWidget(_note("Hover a problem for when it happens and what Ignore does. "
                                     "Ignored problems are still written to the report and the log."))
        buttons = _row(reset)
        buttons.addStretch()
        problems_box.addLayout(buttons)

        left = QVBoxLayout()
        left.addWidget(banner)
        left.addStretch()
        right = QVBoxLayout()
        right.addWidget(problems)
        right.addStretch()
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        return page

    def _reset_alert_modes(self):
        for combo in self.alert_modes.values():
            combo.setCurrentIndex(combo.findData(alerts.ALERT))

    def _format_changed(self):
        self.jpeg_quality.setEnabled(self.image_format.currentData() == "jpg")

    def _balance_now(self):
        ok = bool(self._on_balance_once and self._on_balance_once())
        self.balance_note.setText(
            "White balance measured from what the camera sees now." if ok
            else "The camera did not accept it (not connected, or not supported by this camera).")
        self.balance_note.show()
        QTimer.singleShot(0, self._fit_height)

    def _fill_cameras(self):
        current = self._settings["camera_serial"]
        self.camera_combo.clear()
        self.camera_combo.addItem("Automatic - first camera found", "")
        try:
            devices = hik_camera.list_devices()
            note = "" if devices else "No camera found - check the USB 3.0 cable."
        except hik_camera.SdkError as exc:
            devices, note = [], str(exc)
        self.camera_note.setText(note)
        self.camera_note.setVisible(bool(note))
        for device in devices:
            self.camera_combo.addItem(device.label, device.serial)
        index = self.camera_combo.findData(current)
        if index < 0 and current:
            self.camera_combo.addItem(f"{current}  (not connected)", current)
            index = self.camera_combo.count() - 1
        self.camera_combo.setCurrentIndex(max(index, 0))

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self):
        # Once shown, word-wrapped notes (and a note that appeared since) may
        # need more room than the first estimate; grow, never shrink.
        if not isValid(self):   # the deferred call can outlive the dialog
            return
        fit_to_content(self, MIN_WIDTH)

    def _refresh_cameras(self):
        self._fill_cameras()
        QTimer.singleShot(0, self._fit_height)   # a note may have appeared

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "Choose output folder", self.output_dir.text())
        if path:
            self.output_dir.setText(path)

    def _accept(self):
        if not self.output_dir.text().strip():
            self.output_dir.setFocus()
            self.output_dir.setPlaceholderText("Choose where images are saved")
            return
        self.accept()

    def values(self) -> dict:
        """The settings as edited (merge into the existing dict)."""
        values = {
            "output_dir": self.output_dir.text().strip(),
            "image_format": self.image_format.currentData(),
            "jpeg_quality": int(self.jpeg_quality.value()),
            "auto_detect": self.auto_detect.isChecked(),
            "capture_delay_seconds": float(self.delay.value()),
            "barcode_lost_reset_seconds": float(self.lost_reset.value()),
            "barcode_stable_reads": int(self.stable_reads.value()),
            "alerts_enabled": self.alerts_enabled.isChecked(),
            "alert_modes": {key: combo.currentData() for key, combo in self.alert_modes.items()},
            "alert_sound": self.alert_sound.isChecked(),
            "alert_delay_seconds": float(self.alert_delay.value()),
            "show_all_barcodes": self.show_all.isChecked(),
        }
        if not self._demo:
            values.update({
                "camera_serial": self.camera_combo.currentData() or "",
                "exposure_auto": self.exposure_auto.isChecked(),
                "exposure_us": float(self.exposure_us.value()),
                "gain_auto": self.gain_auto.isChecked(),
                "gain_db": float(self.gain_db.value()),
                "white_balance": self.wb_combo.currentData(),
                "gamma_override": self.gamma_override.isChecked(),
                "gamma": float(self.gamma.value()),
                "acquisition_fps": float(self.fps.value()),
            })
        return values
