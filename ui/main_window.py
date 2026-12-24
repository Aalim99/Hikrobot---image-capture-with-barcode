"""The operator window: live view with numbered boards, scan-area editing,
product profiles, SN list, Start/Stop, Snap / Import image, operator alerts, history and search."""
import dataclasses
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import alerts
import app_log
import board_checks
import board_geometry
import bottom_calibration
import bottom_match
import capture_report
import config as config_module
import picture as picture_mod
import quality
import roi as roi_mod
import sn_list as sn_list_module
import still as still_mod
from barcode_scanner import BACKEND_NAME
from board_tracker import BoardTracker, Scene, SceneBoard, with_buffer
from capture_engine import CaptureEngine
from capture_session import sanitize_sn
from hik_camera import CameraSettings, HikCamera
from orientation import Orientation, TurnedCamera, turn_box
from profiles import ProfileStore
from sn_history import SnHistory
from ui.barcode_edit_panel import BarcodeEditPanel
from ui.calibrate_dialog import CalibrateDialog
from ui.live_stage import LiveStage
from ui.manual_sn_dialog import ManualSnDialog
from ui.picture_edit_panel import PictureEditPanel
from ui.profile_dialog import ProfileDialog
from ui.search_dialog import SearchDialog
from ui.settings_dialog import SettingsDialog
from ui.sn_list_dialog import MissingDialog
from ui.theme import C, mono, pill_style, sans
from ui.video_view import VideoView, board_colour
from ui.workers import BottomMatcher, LiveFeed, SaveSignals, SceneSaveTask, VisionWorker
from version import APP_NAME, __version__

LOG = app_log.get("window")

TICK_MS = 30
HISTORY_LIMIT = 10
CHOOSE_BOTTOM = "No bottom camera chosen: choose it in Settings → Bottom camera"
BOTTOM_STALE_SECONDS = 2.0   # a bottom picture older than this is not "taken together" with the top one
REPORT_RETRY_MS = 20000   # rows waiting for a report that is open in Excel are retried this often
STALE_FRAME_SECONDS = 3.0
SLOW_CAMERA_FPS = 5.0          # a camera delivering fewer frames than this (below its cap) is reported
SLOW_CAMERA_SECONDS = 5.0      # ... once it has been that slow for this long
SCANS_SHOWN_SECONDS = 2.0      # scans/s is shown while the last scan is at most this old
SIDEBAR_WIDTH = 330
CODES_IN_VIEW_SECONDS = 10.0   # Profiles lists the codes read this recently (other types are read every few s)
ALERT_BEEP_MS = 2500

# engine status kind -> (pill text, pill colour, readout colour)
PILLS = {
    "stopped": ("STOPPED", "muted", "dim"),
    "paused": ("PAUSED", "muted", "dim"),
    "countdown": ("ALL BOARDS READ", "warn", "text"),
    "saving": ("SAVING…", "accent", "text"),
    "saved": ("SAVED", "ok", "ok"),
    "failed": ("SAVE FAILED", "err", "dim"),
    "blocked": ("CAMERA NOT READY", "err", "dim"),
    "already": ("ALREADY CAPTURED", "accent", "muted"),
    "reading": ("READING BOARDS…", "accent", "text"),
    "attention": ("NEEDS ATTENTION", "err", "err"),
    "unreadable": ("BARCODE UNREADABLE", "warn", "dim"),
    "watching": ("WATCHING", "accent", "dim"),
    "ready": ("READY", "accent", "dim"),                  # auto detect off: waiting for CAPTURE
    "looking": ("READING BOARDS…", "accent", "text"),     # auto detect off: a CAPTURE under way
    "nothing": ("NOTHING CAPTURED", "warn", "dim"),       # auto detect off: a CAPTURE found no board
}


def _card():
    frame = QFrame()
    frame.setObjectName("card")
    return frame


def _caption(text):
    label = QLabel(text)
    label.setObjectName("caption")
    return label


class _SideList(QScrollArea):
    """A borderless, scrolling column for a sidebar list, so a small window
    scrolls the list instead of squashing its rows. It asks for the height of
    its rows (down to `min_rows` rows when space is short); with
    `fill=True` it asks for nothing and takes the space that is left."""

    ROW = 34

    def __init__(self, min_rows, fill=False):
        super().__init__()
        self._min_rows = min_rows
        self.setObjectName("sidelist")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored if fill else QSizePolicy.Preferred)
        if fill:
            self.setMinimumHeight(min_rows * self.ROW)    # Ignored would otherwise let it shrink to nothing
        holder = QWidget()
        holder.setObjectName("sidelist_body")
        holder.installEventFilter(self)
        self.column = QVBoxLayout(holder)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(4)
        self.column.setAlignment(Qt.AlignTop)
        self.setWidget(holder)

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self.widget().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(0, min(self.widget().sizeHint().height(), self._min_rows * self.ROW))

    def eventFilter(self, watched, event):
        if watched is self.widget() and event.type() == QEvent.LayoutRequest:
            self.updateGeometry()     # rows were added or removed: the sidebar re-divides its height
        return super().eventFilter(watched, event)


def _set_variant(widget, variant):
    widget.setProperty("variant", variant)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _button(text, variant=None, callback=None):
    button = QPushButton(text)
    button.setFocusPolicy(Qt.NoFocus)   # keep keyboard focus on the view / entry field
    button.setCursor(Qt.PointingHandCursor)
    if variant:
        button.setProperty("variant", variant)
    if callback:
        button.clicked.connect(callback)
    return button


def _rate(times):
    """Events a second from the times of the last few (None = too few to say)."""
    if len(times) < 3:
        return None
    span = times[-1] - times[0]
    return (len(times) - 1) / span if span > 0 else None


def _beep():
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_ICONHAND)
    except Exception:   # not Windows (or no sound device)
        QApplication.beep()


class MainWindow(QMainWindow):
    def __init__(self, camera, settings, demo=False, profiles=None, bottom_camera=None):
        """`bottom_camera`: the camera under the glass (a HikCamera of its own is
        made when none is given); opened only while the product captures the bottom."""
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1440, 900)
        self.setMinimumSize(1180, 740)

        self.camera = camera
        self.settings = settings
        self.demo = demo
        bottom = config_module.bottom_settings(settings)
        if bottom_camera is None:
            bottom_camera = HikCamera(CameraSettings.from_dict(bottom), needs_serial=CHOOSE_BOTTOM)
        self.bottom_camera = bottom_camera
        # the pictures, flipped / turned as the operator set each view: everything that looks at one takes these
        self.top_pictures = TurnedCamera(camera, Orientation.from_settings(settings))
        self.bottom_pictures = TurnedCamera(bottom_camera, Orientation.from_settings(bottom))
        self._still = None               # still.Still: a snapshot or imported picture is shown and read, not the live view
        self._bottom_matched = None      # the newest ui.workers.BottomMatched for the boards in view
        self._bottom_job = None
        self._set_exclusions()
        self._bottom_opening = False
        self._bottom_have_frame = False
        self._bottom_connected = None    # last state seen, to log connects / disconnects once
        self._bottom_problem_seen = None # the bottom camera's problem the scene was last checked with
        self._calibration_warned = None  # why the bottom crops are not made, logged once
        self._calibration_cache = (None, None)   # (stored dict, Calibration) - parsed once per change
        self._calibration_turned = (None, None, None)   # (Calibration, views, the same for those views)
        self._demo_calibration = None
        if profiles is None:
            profiles = ProfileStore.load(config_module.profiles_path(), legacy_roi=settings.get("roi"))
            profiles.set_active(settings.get("active_profile", ""))
        self.profiles = profiles

        self.engine = CaptureEngine(settings["capture_delay_seconds"], settings["barcode_lost_reset_seconds"],
                                    settings["alert_delay_seconds"])
        self.engine.set_auto(bool(settings.get("auto_detect", True)))
        self._reading = True        # the vision worker reads the boards (it starts doing so)
        self._shown_shot = None
        self.tracker = BoardTracker(settings["barcode_stable_reads"], settings["barcode_lost_reset_seconds"])
        self.session_count = 0      # captures
        self.session_boards = 0     # boards in those captures
        self.history = []           # (time, title, attempt, boards)
        self.sn_list = self._load_sn_list()
        self.sn_history = SnHistory(settings["output_dir"])     # the SNs captured before

        self._scene = Scene()
        self._geometry_samples = []
        self._recent_codes = {}     # (text, symbology) -> when last read: "Codes in view" in Profiles
        self._edit_look = None      # Barcode edit: the barcode image settings being tried
        self._edit_kind = None      # None, "barcode" (Barcode edit, F3) or "picture" (Picture edit, F4)
        self.picture_look = picture_mod.PictureLook.from_dict(settings.get("picture"))   # for the saved pictures
        self._picture_trial = None  # Picture edit: the settings being tried, {"top": look, "bottom": look}
        self._picture_side = "top"  # whose settings the sliders show
        self._holding_original = False
        self._dialog_open = False
        self._have_frame = False
        self._result_times = deque(maxlen=12)    # scans that came back, for scans/s
        self._picture_times = deque(maxlen=12)   # pictures shown in the live view, for fps
        self._camera_fps = None
        self._slow_camera_since = None
        self._slow_camera_logged = False
        self._shown_status = None
        self._shown_warnings = ()
        self._shown_alert = None
        self._boards_signature = None
        self._before = (None, "")   # (scene key, "captured before" note)
        self._camera_connected = None   # last state seen, to log connects / disconnects once

        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)        # saves run one at a time, in order
        self.save_signals = SaveSignals()
        self.save_signals.saved.connect(self._on_saved)
        self.save_signals.failed.connect(self._on_save_failed)
        self.report = capture_report.CaptureReport()
        self.report_timer = QTimer(self)
        self.report_timer.setInterval(REPORT_RETRY_MS)
        self.report_timer.timeout.connect(self._retry_report)

        self._build_ui()
        self._refresh_buttons()
        self.view.set_roi(self.roi)
        self.view.set_show_codes(bool(settings["show_all_barcodes"]))
        self._show_look()

        self.worker = VisionWorker(self.top_pictures, self.profile, self)
        self.worker.set_show_all(bool(settings["show_all_barcodes"]))
        self.worker.resultReady.connect(self._on_result)
        # the picture comes from its own thread, so the live view never waits for a scan
        self.feed = LiveFeed(self.top_pictures, self)
        self.feed.pictureReady.connect(self._on_live)
        self.view.viewChanged.connect(lambda area: self.feed.set_view(area))
        self.bottom_feed = LiveFeed(self.bottom_pictures, self)
        self.bottom_feed.pictureReady.connect(self._on_bottom_live)
        self.bottom_view.viewChanged.connect(lambda area: self.bottom_feed.set_view(area))
        self.bottom_matcher = BottomMatcher(self.bottom_pictures, self)
        self.bottom_matcher.matched.connect(self._on_bottom_matched)
        self._on_zoom(self.view.zoom)
        self._set_reading(self.engine.wants_scans(time.monotonic()), time.monotonic())
        self.worker.start()
        self.feed.start()
        self.bottom_feed.start()
        self.bottom_matcher.start()
        self._sync_bottom()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(TICK_MS)
        self.beep_timer = QTimer(self)
        self.beep_timer.setInterval(ALERT_BEEP_MS)
        self.beep_timer.timeout.connect(_beep)

        QShortcut(QKeySequence("F2"), self, activated=self._toggle_running)
        QShortcut(QKeySequence("F3"), self, activated=self._toggle_edit)
        QShortcut(QKeySequence("F4"), self, activated=self._toggle_picture_edit)
        QShortcut(QKeySequence("F5"), self, activated=self._reconnect)
        QShortcut(QKeySequence("F6"), self, activated=self._snap_pressed)
        QShortcut(QKeySequence("Escape"), self, activated=self._escape)
        QShortcut(QKeySequence.Find, self, activated=self._open_search)

    # ---------- profile ----------

    @property
    def _editing(self):
        """Barcode edit or Picture edit is on: capturing waits and the other actions are blocked."""
        return self._edit_kind is not None

    @property
    def profile(self):
        return self.profiles.active_profile

    @property
    def roi(self):
        return roi_mod.Roi.from_list(self.profile.scan_area)

    # ---------- layout ----------

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(14)

        layout.addLayout(self._build_header())

        body = QHBoxLayout()
        body.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(14)
        left.addWidget(self._build_video_card(), 1)
        left.addWidget(self._build_barcode_card())
        body.addLayout(left, 1)
        # the sidebar; Barcode edit (F3) shows its settings panel in its place
        self.side_stack = QStackedWidget()
        self.side_stack.setFixedWidth(SIDEBAR_WIDTH)
        self.side_stack.addWidget(self._build_sidebar())
        self.edit_panel = BarcodeEditPanel()
        self.edit_panel.lookChanged.connect(self._look_tried)
        edit_scroll = QScrollArea()
        edit_scroll.setObjectName("sidelist")
        edit_scroll.setWidgetResizable(True)
        edit_scroll.setFrameShape(QFrame.NoFrame)
        edit_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        edit_scroll.setWidget(self.edit_panel)
        self.side_stack.addWidget(edit_scroll)
        # ... and Picture edit (F4) its own
        self.picture_panel = PictureEditPanel()
        self.picture_panel.lookChanged.connect(self._picture_tried)
        self.picture_panel.originalHeld.connect(self._original_held)
        self.picture_panel.done.connect(lambda: self._finish_picture_edit(True))
        self.picture_panel.cancelled.connect(lambda: self._finish_picture_edit(False))
        self.picture_panel.sideChosen.connect(self._picture_side_chosen)
        picture_scroll = QScrollArea()
        picture_scroll.setObjectName("sidelist")
        picture_scroll.setWidgetResizable(True)
        picture_scroll.setFrameShape(QFrame.NoFrame)
        picture_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        picture_scroll.setWidget(self.picture_panel)
        self.side_stack.addWidget(picture_scroll)
        body.addWidget(self.side_stack)
        layout.addLayout(body, 1)

        layout.addLayout(self._build_footer())

    def _build_header(self):
        header = QHBoxLayout()
        header.setSpacing(10)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel(APP_NAME.upper())
        title.setObjectName("title")
        subtitle = QLabel("DEMO MODE · synthetic camera" if self.demo
                          else "every board numbered and saved under its serial number")
        subtitle.setObjectName("subtitle")
        if self.demo:
            subtitle.setStyleSheet(f"color: {C['warn']};")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addSpacing(18)

        product = QVBoxLayout()
        product.setSpacing(2)
        product.addWidget(_caption("PRODUCT"))
        row = QHBoxLayout()
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(230)
        self.profile_combo.setFocusPolicy(Qt.NoFocus)
        self.profile_combo.activated.connect(self._profile_chosen)
        row.addWidget(self.profile_combo)
        row.addWidget(_button("Profiles…", "ghost", self._open_profiles))
        product.addLayout(row)
        header.addLayout(product)
        self._fill_profile_combo()
        header.addStretch()

        self.pill = QLabel()
        self.pill.setMinimumWidth(230)
        self.pill.setAlignment(Qt.AlignCenter)
        header.addWidget(self.pill)
        header.addSpacing(8)

        self.clear_btn = _button("Clear box", "ghost", self._clear_box)
        self.cancel_btn = _button("Cancel", "ghost", lambda: self._finish_edit(False))
        self.edit_btn = _button("", None, self._toggle_edit)
        self.start_btn = _button("", None, self._toggle_running)
        for button in (self.clear_btn, self.cancel_btn, self.edit_btn, self.start_btn):
            button.setMinimumHeight(46)
            header.addWidget(button)
        return header

    def _build_video_card(self):
        card = _card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(10)

        bar = QHBoxLayout()
        self.live_caption = _caption("LIVE VIEW")
        bar.addWidget(self.live_caption)
        self.camera_title = QLabel(self.camera.title)
        self.camera_title.setObjectName("hint")
        bar.addWidget(self.camera_title)
        bar.addSpacing(10)
        self.warn_label = QLabel()
        self.warn_label.setStyleSheet(f"color: {C['warn']}; font-weight: 700; font-size: 9pt;")
        self.warn_label.hide()
        bar.addWidget(self.warn_label)
        bar.addStretch()
        zoom_tip = "Mouse wheel = zoom, drag = move the picture, double-click or 0 = whole frame"
        self.zoom_out_btn = _button("−", "tool", lambda: self.stage.big.zoom_out())
        self.zoom_label = QLabel("100%")
        self.zoom_label.setObjectName("hint")
        self.zoom_label.setAlignment(Qt.AlignCenter)
        self.zoom_label.setMinimumWidth(46)
        self.zoom_in_btn = _button("+", "tool", lambda: self.stage.big.zoom_in())
        self.zoom_fit_btn = _button("Fit", "tool", lambda: self.stage.big.fit())
        for widget in (self.zoom_out_btn, self.zoom_label, self.zoom_in_btn, self.zoom_fit_btn):
            widget.setToolTip(zoom_tip)
            bar.addWidget(widget)
        bar.addSpacing(16)
        self.turn_btns = []
        for text, tip, change in (
                ("⟲", "Rotate the picture 90° to the left", Orientation.turned_left),
                ("⟳", "Rotate the picture 90° to the right", Orientation.turned_right),
                ("⇆", "Flip the picture left - right", Orientation.flipped_sideways),
                ("⇅", "Flip the picture top - bottom", Orientation.flipped_upside_down)):
            button = _button(text, "tool", lambda _=False, c=change: self._turn_view(c))
            button.setToolTip(f"{tip}.\nFor the camera shown big; the saved pictures are turned the same way.")
            self.turn_btns.append(button)
            bar.addWidget(button)
        bar.addSpacing(16)
        self.look_label = QLabel("")     # the product's barcode image settings, when it has any
        self.look_label.setStyleSheet(f"color: {C['accent']}; font-size: 9pt; font-weight: 700;")
        self.look_label.setToolTip("This product's barcode image settings (Barcode edit, F3). They change only "
                                   "what the barcode reader sees, not the live view or the saved pictures.")
        self.look_label.hide()
        bar.addWidget(self.look_label)
        bar.addSpacing(12)
        self.live_chip = QLabel("STARTING")
        self.live_chip.setToolTip("fps: pictures a second in the live view (as many as the camera delivers).\n"
                                  "scans/s: how often the boards' barcodes are read; many boards take longer.\n"
                                  "'camera only N fps' (amber): the camera itself is slow - use a blue USB 3 "
                                  "port without a hub, and check the exposure time.\n"
                                  f"Barcode decoder: {BACKEND_NAME}")
        bar.addWidget(self.live_chip)
        layout.addLayout(bar)

        self.alert = QFrame()
        self.alert.setStyleSheet(f"QFrame {{ background: {C['err']}; border-radius: 10px; }}"
                                 "QLabel { color: white; font-weight: 700; }")
        alert_row = QHBoxLayout(self.alert)
        alert_row.setContentsMargins(16, 10, 10, 10)
        self.alert_text = QLabel()
        self.alert_text.setWordWrap(True)
        alert_row.addWidget(self.alert_text, 1)
        self.alert_panel_btn = _button("Enter panel code", None, self._edit_panel)
        self.alert_anyway_btn = _button("Capture anyway", None, self._capture_anyway)
        for button in (self.alert_panel_btn, self.alert_anyway_btn):
            alert_row.addWidget(button)
        self.alert.hide()
        layout.addWidget(self.alert)

        self.view = VideoView()
        self.view.editChanged.connect(self._edit_area_changed)
        self.view.editFinished.connect(self._finish_edit)
        self.view.frameClicked.connect(self._on_frame_clicked)
        self.view.panelClicked.connect(self._edit_panel)
        self.view.zoomChanged.connect(lambda zoom: self._on_zoom(zoom, self.view))
        # the bottom camera's view: a small inset in the corner while the product captures the bottom
        self.bottom_view = VideoView()
        self.bottom_view.set_caption("BOTTOM")
        self.bottom_view.set_scan_area_hint(False)
        self.bottom_view.zoomChanged.connect(lambda zoom: self._on_zoom(zoom, self.bottom_view))
        self.stage = LiveStage(self.view, self.bottom_view)
        self.stage.swapped.connect(self._on_swapped)
        layout.addWidget(self.stage, 1)
        return card

    def _build_barcode_card(self):
        card = _card()
        layout = QHBoxLayout(card)
        layout.setContentsMargins(22, 14, 22, 16)

        left = QVBoxLayout()
        left.setSpacing(0)
        self.readout_caption = _caption("BOARDS")
        left.addWidget(self.readout_caption)
        self.sn_label = QLabel("—")
        self.sn_label.setFont(mono(26, 700))
        left.addWidget(self.sn_label)
        layout.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(10)
        self.detail_label = QLabel("")
        self.detail_label.setFont(sans(11, 700))
        self.detail_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.detail_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(360)
        right.addWidget(self.detail_label)
        right.addWidget(self.progress, 0, Qt.AlignRight)
        layout.addLayout(right)
        return card

    def _build_sidebar(self):
        side = QWidget()
        side.setFixedWidth(SIDEBAR_WIDTH)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        pictures = QHBoxLayout()
        pictures.setSpacing(10)
        self.snap_btn = _button("", None, self._snap_pressed)
        self.import_btn = _button("Import image…", None, self._import_pressed)
        self.import_btn.setToolTip("Read and capture the boards in a picture from a file (jpg, png, bmp, tif).\n"
                                   "Works without a camera too.")
        for button in (self.snap_btn, self.import_btn):
            button.setMinimumHeight(38)
            pictures.addWidget(button, 1)
        layout.addLayout(pictures)

        counter = _card()
        box = QVBoxLayout(counter)
        box.setContentsMargins(18, 12, 18, 12)
        box.setSpacing(0)
        box.addWidget(_caption("BOARDS CAPTURED THIS SESSION"))
        row = QHBoxLayout()
        self.count_label = QLabel("0")
        self.count_label.setObjectName("bigcount")
        row.addWidget(self.count_label)
        self.captures_label = QLabel("")
        self.captures_label.setObjectName("hint")
        row.addWidget(self.captures_label, 1, Qt.AlignBottom | Qt.AlignRight)
        box.addLayout(row)
        layout.addWidget(counter)

        listed = _card()
        box = QVBoxLayout(listed)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(6)
        head = QHBoxLayout()
        caption = _caption("SN LIST")
        caption.setContentsMargins(4, 0, 0, 0)
        head.addWidget(caption)
        self.sn_list_name = QLabel("")
        self.sn_list_name.setFont(mono(9, 700))
        self.sn_list_name.setStyleSheet(f"color: {C['muted']};")
        head.addWidget(self.sn_list_name, 1, Qt.AlignRight)
        box.addLayout(head)
        self.sn_list_bar = QProgressBar()
        self.sn_list_bar.setTextVisible(False)
        self.sn_list_bar.setStyleSheet(f"QProgressBar::chunk {{ background: {C['ok']}; border-radius: 5px; }}")
        box.addWidget(self.sn_list_bar)
        self.sn_list_progress = QLabel("")
        self.sn_list_progress.setObjectName("hint")
        self.sn_list_progress.setContentsMargins(4, 0, 0, 0)
        box.addWidget(self.sn_list_progress)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.sn_import_btn = _button("Import…", "tool", self._import_sn_list)
        self.sn_import_btn.setToolTip("Excel (.xlsx), .csv or .txt with the SNs in one column")
        self.sn_missing_btn = _button("Missing…", "tool", self._show_missing)
        self.sn_clear_btn = _button("Clear", "tool", self._clear_sn_list)
        for button in (self.sn_import_btn, self.sn_missing_btn, self.sn_clear_btn):
            buttons.addWidget(button)
        buttons.addStretch()
        box.addLayout(buttons)
        layout.addWidget(listed)

        boards = _card()
        box = QVBoxLayout(boards)
        box.setContentsMargins(14, 14, 14, 14)
        box.setSpacing(6)
        self.boards_caption = _caption("BOARDS IN VIEW")
        self.boards_caption.setContentsMargins(4, 0, 0, 0)
        box.addWidget(self.boards_caption)
        self.boards_scroll = _SideList(min_rows=2)
        self.boards_box = self.boards_scroll.column
        box.addWidget(self.boards_scroll, 1)
        self.anyway_btn = _button("Capture anyway", "ghost", self._capture_anyway)
        self.anyway_btn.setToolTip("Save what is in view now, even with boards not read")
        box.addWidget(self.anyway_btn)
        layout.addWidget(boards)

        recent = _card()
        box = QVBoxLayout(recent)
        box.setContentsMargins(14, 14, 14, 14)
        box.setSpacing(6)
        title = _caption("RECENT CAPTURES")
        title.setContentsMargins(4, 0, 0, 0)
        box.addWidget(title)
        find = QHBoxLayout()
        find.setSpacing(6)
        self.find_entry = QLineEdit()
        self.find_entry.setPlaceholderText("Find SN or panel…  (Ctrl+F)")
        self.find_entry.setFont(mono(10))
        self.find_entry.returnPressed.connect(self._open_search)
        find.addWidget(self.find_entry, 1)
        find.addWidget(_button("Find", "tool", self._open_search))
        box.addLayout(find)
        self.report_warning = QLabel("")
        self.report_warning.setWordWrap(True)
        self.report_warning.setStyleSheet(f"color: {C['warn']}; font-size: 9pt;")
        self.report_warning.hide()
        box.addWidget(self.report_warning)
        history = _SideList(min_rows=1, fill=True)
        self.history_box = history.column
        box.addWidget(history, 1)
        box.addWidget(_button("Open captures folder", "ghost", self._open_folder))
        layout.addWidget(recent, 1)
        self._render_history()
        self._render_boards()
        self._render_sn_list()
        return side

    def _build_footer(self):
        footer = QHBoxLayout()
        footer.setSpacing(10)

        label = QLabel("Single board, typed")
        label.setStyleSheet(f"color: {C['muted']};")
        footer.addWidget(label)
        self.manual_entry = QLineEdit()
        self.manual_entry.setPlaceholderText("SN, if nothing can be read")
        self.manual_entry.setFont(mono(11))
        self.manual_entry.setFixedWidth(260)
        self.manual_entry.returnPressed.connect(self._manual_capture)
        footer.addWidget(self.manual_entry)
        self.capture_btn = _button("Capture now", "primary", self._manual_capture)
        footer.addWidget(self.capture_btn)

        footer.addStretch()
        self.output_label = QLabel()
        self.output_label.setObjectName("hint")
        footer.addWidget(self.output_label)
        footer.addSpacing(8)
        self.picture_btn = _button("", None, self._toggle_picture_edit)
        footer.addWidget(self.picture_btn)
        footer.addWidget(_button("Reconnect  (F5)", None, self._reconnect))
        footer.addWidget(_button("Settings", None, self._open_settings))
        self._refresh_output_label()
        return footer

    # ---------- small renderers ----------

    def _fill_profile_combo(self):
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItems(self.profiles.names)
        self.profile_combo.setCurrentText(self.profiles.active)
        self.profile_combo.blockSignals(False)

    def _refresh_output_label(self):
        path = self.settings["output_dir"]
        shown = QFontMetrics(self.output_label.font()).elidedText(f"saving to  {path}", Qt.ElideMiddle, 340)
        self.output_label.setText(shown)
        self.output_label.setToolTip(path)

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _render_history(self):
        self._clear_layout(self.history_box)
        if not self.history:
            empty = QLabel("nothing captured yet")
            empty.setObjectName("hint")
            empty.setContentsMargins(4, 4, 0, 0)
            self.history_box.addWidget(empty)
            return
        metrics = QFontMetrics(mono(10, 700))
        for stamp, title, attempt, boards in self.history[:HISTORY_LIMIT]:
            row = QFrame()
            row.setStyleSheet(f"QFrame {{ background: {C['panel_alt']}; border-radius: 8px; }}")
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 6, 10, 6)
            when = QLabel(stamp)
            when.setFont(mono(9))
            when.setStyleSheet(f"color: {C['dim']};")
            name = QLabel(metrics.elidedText(title, Qt.ElideMiddle, 150))
            name.setFont(mono(10, 700))
            name.setToolTip(title)
            count = QLabel(f"{boards}× #{attempt}")
            count.setFont(sans(9, 700))
            count.setStyleSheet(f"color: {C['ok']};")
            line.addWidget(when)
            line.addWidget(name, 1)
            line.addWidget(count)
            self.history_box.addWidget(row)

    def _render_boards(self):
        scene = self._scene
        expected = self.profile.expected_boards
        signature = (tuple((b.number, b.track_id, b.sn, b.source, b.issues, b.ignored) for b in scene.boards),
                     expected)
        if signature == self._boards_signature:
            return
        self._boards_signature = signature
        self._clear_layout(self.boards_box)

        with_sn = sum(1 for b in scene.boards if b.sn)
        total = len(scene.boards)
        of = f"/{expected}" if expected else ""
        self.boards_caption.setText(f"BOARDS IN VIEW   {with_sn}/{total}{of if expected and expected != total else ''}"
                                    if total else "BOARDS IN VIEW")
        self.anyway_btn.setEnabled(total > 0)
        if not scene.boards:
            empty = QLabel("no boards in view")
            empty.setObjectName("hint")
            empty.setContentsMargins(4, 4, 0, 0)
            self.boards_box.addWidget(empty)
            return
        first_problem = None
        for board in scene.boards[:24]:
            colour = board_colour(board)
            if board.sn:
                text = board.sn
            elif board.source == "conflict":
                text = "two SNs read - click"
            elif board.rejected:
                text = f"{board.rejected[0][0]} - not an SN"
            else:
                text = "NOT READ - click to enter"
            tag = {"read": "", "manual": "typed", "none": "", "conflict": ""}[board.source]
            if board.issues:
                tag = ", ".join(t for t in (tag, board_checks.issue_text(board.issues)) if t)
            font = mono(10, 700)
            tag = f"   ({tag})" if tag else ""
            metrics = QFontMetrics(font)
            room = SIDEBAR_WIDTH - 70 - metrics.horizontalAdvance(f"00   {tag}")
            shown = metrics.elidedText(text, Qt.ElideLeft, max(room, 90))      # SNs of one lot differ near the end
            button = QPushButton(f"{board.number:>2}   {shown}{tag}")
            if board.sn:
                button.setToolTip(board.sn)
            if board.rejected and not board.sn:
                button.setToolTip(f"Read on this board, but not an SN for this product ({self.profile.sn_rule()}).\n"
                                  "Profiles -> Codes in view -> Use as SN sets the SN type and pattern from it.\n"
                                  "Click to type the SN instead.")
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setFont(font)
            button.setStyleSheet(
                f"QPushButton {{ text-align: left; padding: 6px 10px; border-radius: 7px; "
                f"background: {C['panel_alt']}; color: {C[colour] if colour != 'ok' else C['text']}; "
                f"border: 1px solid {C[colour] if colour != 'ok' else C['panel_alt']}; }}"
                f"QPushButton:hover {{ background: {C['panel_hi']}; }}")
            button.clicked.connect(lambda _=False, tid=board.track_id: self._edit_board(tid))
            self.boards_box.addWidget(button)
            if first_problem is None and board.needs_operator:
                first_problem = button
        if len(scene.boards) > 24:
            more = QLabel(f"… and {len(scene.boards) - 24} more")
            more.setObjectName("hint")
            self.boards_box.addWidget(more)
        if first_problem is not None:   # a short window scrolls the list: keep the board that needs work in view
            QTimer.singleShot(0, lambda b=first_problem: self._show_in_list(b))

    def _show_in_list(self, button):
        try:
            self.boards_scroll.ensureWidgetVisible(button, 0, 4)
        except RuntimeError:   # the list was rebuilt in between and the button is gone
            pass

    def _refresh_buttons(self):
        running, editing = self._armed(), self._editing
        self._shown_shot = self.engine.shot
        if not self.engine.auto:     # auto detect off: one capture per press
            if self.engine.shot:
                self.start_btn.setText("■  CANCEL   (F2)")
                _set_variant(self.start_btn, "stop")
            else:
                self.start_btn.setText("◉  CAPTURE   (F2)")
                _set_variant(self.start_btn, "start")
        elif running:
            self.start_btn.setText("■  STOP   (F2)")
            _set_variant(self.start_btn, "stop")
        else:
            self.start_btn.setText("▶  START   (F2)")
            _set_variant(self.start_btn, "start")
        self.start_btn.setEnabled(not editing)
        self.snap_btn.setText("◉  Snap  (F6)" if self._still is None else "▶  Live  (F6)")
        _set_variant(self.snap_btn, "primary" if self._still is None else "editing")
        self.snap_btn.setToolTip("Take the picture first, then read its barcodes and capture it: the picture stays "
                                 "still meanwhile" if self._still is None
                                 else "Leave this picture and show the camera again (Esc)")
        self.snap_btn.setEnabled(not editing)
        self.import_btn.setEnabled(not editing)

        barcode, picture = self._edit_kind == "barcode", self._edit_kind == "picture"
        if barcode:
            self.edit_btn.setText("✓  Done")
            _set_variant(self.edit_btn, "editing")
        else:
            self.edit_btn.setText("✎  Barcode edit   (F3)")
            _set_variant(self.edit_btn, None)
        self.edit_btn.setEnabled(not picture)
        self.clear_btn.setVisible(barcode)
        self.cancel_btn.setVisible(barcode)
        if picture:
            self.picture_btn.setText("✓  Done   (F4)")
            _set_variant(self.picture_btn, "editing")
        else:
            on = self.picture_look.active or (self.wants_bottom and self.bottom_look.active)
            self.picture_btn.setText("Picture edit: ON   (F4)" if on else "Picture edit   (F4)")
            _set_variant(self.picture_btn, "primary" if on else None)
        bottom = self.bottom_look
        self.picture_btn.setToolTip(
            "Sharpen, noise reduction, local contrast… for the saved pictures"
            + (f"\nNow: {self.picture_look.summary()} (the camera's picture is kept too, as …_original)"
               if self.picture_look.active else "\nNow: the pictures are saved as the camera takes them")
            + ("" if not self.wants_bottom else
               f"\nBottom camera: {bottom.summary()} (kept too, as …_bottom_original)" if bottom.active
               else "\nBottom camera: saved as the camera takes them"))
        self.picture_btn.setEnabled(not barcode)
        self.clear_btn.setEnabled(self.view.working_roi is not None)

        self.capture_btn.setEnabled(running and not editing)
        self.manual_entry.setEnabled(not editing)
        self.profile_combo.setEnabled(not editing)

    def _set_pill(self, text, colour_key):
        key = (text, colour_key)
        if key != self._shown_status:
            self._shown_status = key
            self.pill.setText(f"●  {text}")
            self.pill.setStyleSheet(pill_style(colour_key))

    def _captured_before(self, scene):
        """A note when these boards (or this panel) were saved before - a re-scan becomes a new attempt."""
        if scene.key == self._before[0]:
            return self._before[1]
        out = Path(self.settings["output_dir"])
        if self.profile.panel_enabled and scene.panel:
            seen = [scene.panel] if (out / sanitize_sn(scene.panel)).is_dir() else []
        else:
            seen = [b.sn for b in scene.boards if b.sn and (out / sanitize_sn(b.sn)).is_dir()]
        note = ""
        if seen:
            note = f"{seen[0]} captured before" if len(seen) == 1 else f"{len(seen)} of these captured before"
            note += " - it will be saved as a new attempt"
        self._before = (scene.key, note)
        return note

    def _render_status(self, status):
        if self._editing and status.kind == "stopped":   # an edit while START is off: say so, not STOPPED
            status = dataclasses.replace(status, kind="paused")
        text, pill_colour, readout_colour = PILLS[status.kind]
        if status.kind == "paused" and self._editing:
            text, pill_colour = ("PICTURE EDIT" if self._edit_kind == "picture" else "BARCODE EDIT"), "warn"
        self._set_pill(text, pill_colour)

        scene = status.scene if not status.scene.empty else self._scene
        boards = scene.boards
        if self.profile.panel_enabled:
            self.readout_caption.setText(f"PANEL  ·  {len(boards)} board{'s' if len(boards) != 1 else ''}"
                                         if boards else "PANEL")
            readout = scene.panel or "—"
        else:
            self.readout_caption.setText("BOARD" if len(boards) == 1 else "BOARDS")
            readout = (boards[0].sn or "—") if len(boards) == 1 else (f"{len(boards)} boards" if boards else "—")
        self.sn_label.setText(readout)
        self.sn_label.setStyleSheet(f"color: {C[readout_colour]};")

        detail, detail_colour, fraction = "", "muted", 0.0
        if status.kind == "countdown":
            detail, detail_colour, fraction = f"capturing in {status.remaining:.1f} s", "warn", status.fraction
            before = self._captured_before(status.scene)
            if before:
                detail += f"   ·   {before}"
        elif status.kind == "stopped":
            detail = "Press START (F2) to begin capturing"
        elif status.kind == "ready":
            detail = ("Press CAPTURE (F2) to read the boards in view and capture them" if self._still is None else
                      "Press CAPTURE (F2) to read this picture again, or F6 to go back to live")
        elif status.kind == "looking":
            detail = "Reading the boards in view…"
        elif status.kind == "nothing":
            detail, detail_colour = status.detail, "warn"
        elif status.kind == "paused":
            detail = {"barcode": "Barcode edit: scan area and barcode image…",
                      "picture": "Picture edit: how the pictures are saved…"}.get(self._edit_kind, "A dialog is open")
        elif status.kind == "saving":
            detail = "Writing the images to disk…"
        elif status.kind in ("saved",):
            detail, detail_colour = status.detail, "ok"
        elif status.kind in ("failed", "blocked", "attention"):
            detail, detail_colour = status.detail, "err"
        elif status.kind == "reading":
            read = sum(1 for b in boards if b.sn)
            detail = f"Reading… {read} of {len(boards)} boards have an SN"
        elif status.kind == "already":
            detail = "Already saved - take the boards away to capture again"
        elif status.kind == "unreadable":
            detail, detail_colour = "Barcode too small or blurred - move closer or zoom in", "warn"
        elif status.kind == "watching":
            detail = ("Place the boards inside the scan area" if self.roi
                      else "Place the boards in view (or draw a scan area with  ✎ Barcode edit)")
        self.detail_label.setText(detail)
        self.detail_label.setStyleSheet(f"color: {C[detail_colour]};")
        self.progress.setValue(int(min(max(fraction, 0.0), 1.0) * 1000))

    def _render_alert(self, status):
        """The red banner (and beep) when the boards need the operator."""
        problems = alerts.alerting(status.problems, self.alert_modes)   # not the ones set to 'Hold silently'
        show = status.kind == "attention" and bool(self.settings["alerts_enabled"]) and bool(problems)
        problems = problems if show else ()
        if problems == self._shown_alert:
            return
        starting = show and not self._shown_alert
        if starting:
            LOG.warning("Alert: %s", " | ".join(problems))
        elif not show and self._shown_alert:
            LOG.info("Alert cleared")
        self._shown_alert = problems
        if not show:
            self.alert.hide()
            self.beep_timer.stop()
            return
        lines = list(problems[:3])
        if len(problems) > 3:
            lines.append(f"… and {len(problems) - 3} more")
        self.alert_text.setText("\n".join(lines))
        self.alert_panel_btn.setVisible(any(alerts.kind_of(p) == "panel_not_read" for p in problems))
        self.alert.show()
        if self.settings["alert_sound"]:
            if starting:
                _beep()
            if not self.beep_timer.isActive():
                self.beep_timer.start()
        else:
            self.beep_timer.stop()

    def _update_live_chip(self, now):
        if self._still is not None:
            text = QFontMetrics(self.live_chip.font()).elidedText(self._still.name, Qt.ElideMiddle, 220)
            colour = "warn"
        elif not self.camera.connected:
            text, colour = "OFFLINE", "err"
        elif not self._have_frame:
            text, colour = "STARTING", "warn"
        else:
            parts, colour = ["LIVE"], "ok"
            if self._camera_slow(now):
                parts.append(f"camera only {self._camera_fps:.0f} fps")
                colour = "warn"
            else:
                fps = _rate(self._picture_times)
                if fps is not None:
                    parts.append(f"{fps:.0f} fps")
            scans = _rate(self._result_times)
            if scans is not None and now - self._result_times[-1] <= SCANS_SHOWN_SECONDS:
                parts.append(f"{scans:.1f} scans/s")
            text = "  ·  ".join(parts)
        self.live_chip.setText(text)
        self.live_chip.setStyleSheet(f"color: {C[colour]}; font-weight: 700; font-size: 9pt;")
        self.camera_title.setVisible(self._still is None)
        self.live_caption.setText("LIVE VIEW" if self._still is None else "STILL PICTURE")
        title = self.camera.title
        if self.camera_title.text() != title:
            self.camera_title.setText(title)
        self._update_warnings()

    def _update_warnings(self):
        """Show camera settings the camera refused, instead of failing silently."""
        warnings = tuple(self.camera.warnings)
        if warnings == self._shown_warnings:
            return
        self._shown_warnings = warnings
        if not warnings:
            self.warn_label.hide()
            return
        count = len(warnings)
        self.warn_label.setText(f"⚠ {count} camera setting{'s' if count != 1 else ''} not applied")
        self.warn_label.setToolTip(
            "The camera did not accept:\n" + "\n".join(f"• {w}" for w in warnings)
            + "\n\nRun  python list_cameras.py --grab --features  to see what this camera supports.")
        self.warn_label.show()

    # ---------- the loop ----------

    def _checked_scene(self):
        """The tracker's boards with every check applied (SN list, quality,
        bottom camera) and each problem's alert mode; shown in the live view."""
        scene = self.tracker.scene(self.profile.panel_enabled, self.profile.expected_boards, self.profile.sn_rule())
        scene = with_buffer(scene, self.profile.outline_buffer)
        scene = board_checks.apply(scene, self.sn_list, self.profile.quality_ref, quality_on=True,
                                   captured=self._captured_lookup(scene))
        self._bottom_problem_seen = self._bottom_problem()
        scene = board_checks.bottom_check(scene, self._bottom_problem_seen)
        self._scene = alerts.apply(scene, self.alert_modes)
        self.view.set_scene(self._scene, self.profile.panel_enabled)
        self._show_bottom_boards()
        self._render_boards()
        return self._scene

    def _captured_lookup(self, scene):
        """What tells which SNs of `scene` were captured before, for board_checks.apply.
        None while only boards just captured are in view: they still lie there."""
        just = self.engine.last_captured_key
        if just is not None and {b.sn for b in scene.boards if b.sn} <= set(just[1]):
            return None
        return self._find_captured

    def _refresh_scene(self, now, raw_detected=True, unreadable=False):
        self.engine.observe(now, self._checked_scene(), raw_detected, unreadable)

    def _on_live(self, picture):
        """A new live view picture (ui.workers.LiveFeed), as often as the camera
        delivers: board outlines and codes come from the scans (_on_result)."""
        self.feed.shown()
        self._have_frame = True
        self._picture_times.append(time.monotonic())
        self._camera_fps = picture.camera_fps
        resized = self.view.frame_size != tuple(picture.frame_size)     # the first one, or turned by 90 degrees
        self.view.show_frame(picture.rgb, *picture.frame_size)
        self.view.show_detail(picture.detail, picture.detail_rect)
        if resized:
            self.stage.relayout()

    def _camera_slow(self, now):
        """The camera itself delivers few frames (USB 2 port, a hub, a long
        exposure) - not the scan: logged once each time it happens."""
        fps, cap = self._camera_fps, float(self.settings.get("acquisition_fps", 10.0))
        if fps is None or fps >= min(SLOW_CAMERA_FPS, cap * 0.8):
            self._slow_camera_since = None
            self._slow_camera_logged = False
            return False
        if self._slow_camera_since is None:
            self._slow_camera_since = now
        if now - self._slow_camera_since < SLOW_CAMERA_SECONDS:
            return False
        if not self._slow_camera_logged:
            self._slow_camera_logged = True
            LOG.warning("The camera delivers only %.1f frames a second (cap %.0f): use a blue USB 3 port "
                        "without a hub or extension; a long exposure time also limits it", fps, cap)
        return True

    def _on_result(self, result):
        now = time.monotonic()
        if (result.tuned is not None) != (self._edit_kind == "barcode"):
            return   # made for the other mode: Barcode edit began or ended since
        if result.scanned or result.tuned is not None:
            self._result_times.append(now)
        if result.tuned is not None:   # Barcode edit: the codes read with the settings being tried
            if result.generation == self.worker.generation:
                with_look, without = result.tuned
                self.view.set_overlays(with_look, None)
                self.edit_panel.show_counts(len(with_look), len(without))
            return
        if result.generation != self.worker.generation or not result.scanned:
            return   # scanned under settings that have since changed (old scan area / profile)
        scan = result.scan
        self.tracker.update(now, scan)
        if scan.strategy == "outlines":
            self._geometry_samples = [board_geometry.measure(b.box, b.sn_code)
                                      for b in scan.boards if b.box is not None and b.sn_code is not None]
        self.view.set_overlays(scan.codes, result.unreadable_rect)
        for det in scan.codes:
            self._recent_codes[(det.text, det.symbology)] = now
        self._codes_in_view(now)     # forgets the older ones: a shift's worth of codes is not kept
        self._refresh_scene(now, result.raw_detected,
                            unreadable=result.unreadable_rect is not None and not scan.codes)
        self.view.set_focus_text(self._focus_text())

    def _focus_text(self):
        """Focus meter while zoomed in: how sharp the SN labels in view are,
        against this product's normal (for turning the lens's focus ring)."""
        area = self.view.visible_area()
        if area is None:
            return ""
        x, y, w, h = area.rect
        seen = [b.quality for b in self._scene.boards
                if b.quality is not None and b.quality.sharpness is not None
                and x <= b.center[0] <= x + w and y <= b.center[1] <= y + h]
        if not seen:
            return "FOCUS - no SN label read in view"
        now = quality.combine(seen)
        percent = quality.focus_percent(now, self.profile.quality_ref)
        if percent is not None:
            return f"FOCUS {percent:.0f}% of normal"
        ref = self.profile.quality_ref
        return f"FOCUS {now.sharpness:.1f} (learning normal, {ref.get('samples', 0) if ref else 0}/{quality.MIN_SAMPLES})"

    def _tick(self):
        now = time.monotonic()
        self._log_camera_state()
        self._show_bottom_state()
        if self._still is None and not self.camera.connected:
            self._have_frame = False
            self.view.show_offline("NO SIGNAL", self.camera.error or "camera not connected")
        elif not self._have_frame:
            self.view.show_offline("STARTING…", "waiting for the first frame")
        elif self._picture_times and now - self._picture_times[-1] > STALE_FRAME_SECONDS:
            self._have_frame = False

        tick = self.engine.tick(now, self._blocked_reason())
        self._render_status(tick.status)
        self._render_alert(tick.status)
        self._update_live_chip(now)
        if tick.capture is not None:
            ignored = sorted({alerts.BY_KEY[p.kind].label for p in tick.capture.ignored})
            how = "automatic" if self.engine.auto else "CAPTURE button"
            if self._still is not None:
                how = "imported picture" if self._still.imported else "snapshot"
            self._request_capture(tick.capture, f"{how} (ignored: {', '.join(ignored)})" if ignored
                                  else f"{how} (every board read)")
        if tick.status.kind == "nothing" and self._shown_shot:
            LOG.info("CAPTURE: %s", tick.status.detail)
        if self._still is not None and self._still.saved and tick.status.kind == "ready":
            self._go_live()                 # saved, and shown long enough
        self._set_reading(self.engine.wants_scans(now) and self._edit_kind != "picture", now)
        if self.engine.shot != self._shown_shot:
            self._refresh_buttons()

    def _log_camera_state(self):
        connected = bool(self.camera.connected)
        if connected == self._camera_connected:
            return
        if connected:
            LOG.info("Camera connected: %s", self.camera.describe())
        elif self._camera_connected:
            LOG.warning("Camera disconnected: %s", self.camera.error or "no reason given")
        self._camera_connected = connected

    @property
    def alert_modes(self) -> dict:
        """What to do about each kind of problem (Settings -> Alerts)."""
        modes = alerts.modes_from(self.settings)
        if alerts.duplicate_scope(self.settings) == "off":
            modes["sn_duplicate"] = alerts.IGNORE
        return modes

    @property
    def _find_captured(self):
        """SN -> when it was captured before, or None: earlier captures are not checked."""
        return self.sn_history.find if alerts.duplicate_scope(self.settings) == "all" else None

    def _blocked_reason(self):
        if self._find_captured and not self.sn_history.ready and self.alert_modes["captured_before"] != alerts.IGNORE:
            return "still reading which SNs were captured before"
        if self._still is not None:
            return None
        if not self.camera.connected:
            return "camera offline"
        if self.camera.latest() is None:
            return "waiting for the first frame"
        return None

    # ---------- capturing ----------

    def _scan_area_text(self):
        roi = self.roi
        if roi is None:
            return "whole frame"
        return f"x {roi.x:.1%}, y {roi.y:.1%}, w {roi.w:.1%}, h {roi.h:.1%} of the frame"

    def _learn_geometry(self):
        """Cut boards were just captured with their outlines: remember where a
        board sits relative to its SN, so panels of this product get crops too."""
        samples = [s for s in self._geometry_samples if s]
        if not samples:
            return
        profile = self.profile
        profile.geometry = board_geometry.learn(samples, profile.geometry)
        self._save_profiles(tell=False)
        self.worker.set_profile(profile)

    def _learn_quality(self, scene):
        """Boards of this capture with nothing wrong teach the product's normal picture."""
        good = [b.quality for b in scene.boards
                if b.quality is not None and b.sn and not set(b.issues + b.ignored) - {"captured_before"}]
        if good:
            self.profile.quality_ref = quality.learn(good, self.profile.quality_ref)
            self._save_profiles(tell=False)

    def _request_capture(self, scene, trigger, panel_mode=None):
        now = time.monotonic()
        frame = self.top_pictures.latest()
        if frame is None:
            self.engine.report_failed("no frame available from the camera", now)
            return
        if panel_mode is None:
            panel_mode = self.profile.panel_enabled
        still = self._still
        if still is None or not still.imported:      # a picture from elsewhere is not this camera's normal
            if not panel_mode and self.tracker.strategy == "outlines":
                self._learn_geometry()
            self._learn_quality(scene)
        details = {
            **(self.camera.details() if still is None else still.details),
            "Trigger": trigger,
            "Product profile": self.profile.name,
            "Scan area": self._scan_area_text(),
            "Capture delay": f"{self.settings['capture_delay_seconds']:.1f} s",
        }
        if self.top_pictures.orientation.active:
            details["Rotate / flip"] = self.top_pictures.orientation.summary()
        if self.picture_look.active:
            details["Picture"] = f"{self.picture_look.summary()} (the camera's picture is kept as ..._original)"
        bottom = self._bottom_frame(frame, details)
        mapping, job, problem = (None, None, "") if bottom is None else self._bottom_plan(scene, frame, bottom, details)
        LOG.info("Capture: %s; %d boards (%s)%s%s", trigger, len(scene.boards),
                 ", ".join(b.sn or f"#{b.number} not read" for b in scene.boards),
                 f"; problems: {' | '.join(scene.problems)}" if scene.problems else "",
                 f"; ignored: {' | '.join(scene.ignored)}" if scene.ignored else "")
        self.pool.start(SceneSaveTask(self.save_signals, self.settings["output_dir"], scene, frame, panel_mode,
                                      details, self.settings["jpeg_quality"], self.settings["image_format"],
                                      report=self.report, product=self.profile.name, trigger=trigger,
                                      picture=self.picture_look, bottom=bottom, bottom_picture=self.bottom_look,
                                      bottom_mapping=mapping, bottom_job=job, bottom_problem=problem))

    @property
    def bottom_look(self):
        """Picture edit settings for the bottom camera's pictures."""
        return picture_mod.PictureLook.from_dict(self.bottom_settings.get("picture"))

    def _bottom_frame(self, top_frame, details):
        """The bottom camera's picture taken with `top_frame` (its newest one),
        or None; what it is, or why it is missing, goes into `details`."""
        if not self.wants_bottom:
            return None
        problem = self._bottom_problem()
        frame = None if problem else self.bottom_pictures.latest()
        if frame is None:
            why = problem or ("no bottom picture was imported" if self._still is not None else "no picture")
            details["Bottom"] = f"not captured ({why})"
            LOG.warning("Capture without the bottom picture: %s", why)
            return None
        still = self._still
        for label, value in (self.bottom_camera.details() if still is None else still.bottom_details).items():
            details["Bottom camera" if label == "Camera" else f"Bottom {label[0].lower()}{label[1:]}"] = value
        if still is None or not still.imported:
            details["Bottom taken"] = f"{frame.timestamp - top_frame.timestamp:+.2f} s from the top picture"
        if self.bottom_pictures.orientation.active:
            details["Bottom rotate / flip"] = self.bottom_pictures.orientation.summary()
        look = self.bottom_look
        if look.active:
            details["Bottom picture"] = f"{look.summary()} (the camera's picture is kept as ..._bottom_original)"
        return frame

    @property
    def bottom_calibration(self):
        """The bottom camera's calibration for the views as they are flipped /
        turned now (bottom_calibration.Calibration), or None."""
        made = self._stored_calibration()
        if made is None:
            return None
        views = (self.top_pictures.orientation, self.bottom_pictures.orientation)
        if self._calibration_turned[0] is not made or self._calibration_turned[1] != views:
            self._calibration_turned = (made, views, made.turned(*views))
        return self._calibration_turned[2]

    def _stored_calibration(self):
        """The calibration as it was made. The demo cameras come calibrated (a demo never touches the stored one)."""
        if self.demo and hasattr(self.bottom_camera, "calibration"):
            if self._demo_calibration is None:
                self._demo_calibration = self.bottom_camera.calibration()
            return self._demo_calibration
        stored = self.settings.get("bottom_camera", {}).get("calibration")
        if stored != self._calibration_cache[0]:
            self._calibration_cache = (stored, bottom_calibration.Calibration.from_dict(stored))
        return self._calibration_cache[1]

    def _calibrate(self, parent):
        """Settings -> Bottom camera -> Calibrate: the new calibration, or None (cancelled)."""
        dialog = CalibrateDialog(parent, self.top_pictures, self.bottom_pictures, self.profile.background_tolerance,
                                 current=self.bottom_calibration)
        if dialog.exec() != CalibrateDialog.Accepted or dialog.calibration is None:
            LOG.info("Bottom camera calibration: cancelled")
            return None
        LOG.info("Bottom camera calibration: %s (kept with Save in Settings)", dialog.calibration.summary())
        return dataclasses.replace(dialog.calibration, top_view=self.top_pictures.orientation,
                                   bottom_view=self.bottom_pictures.orientation)

    def _show_bottom_boards(self):
        """The boards' outlines and numbers in the bottom camera's view, where
        the calibration (or, without one, the match with the bottom outlines)
        puts them: shows at a glance which bottom goes in which SN's folder."""
        if not self.stage.dual:
            self._set_bottom_job(None)
            return
        top_size, bottom_size = self.view.frame_size, self.bottom_view.frame_size
        h = None
        if all(top_size) and all(bottom_size):
            if self.calibration_problem(top_size, bottom_size) is None:
                h = self.bottom_calibration.h
                self._set_bottom_job(None)
                self._say_bottom("")
            else:
                h = self._matched_mapping(bottom_size)
        if h is None:
            self.bottom_view.set_scene(None)
            return
        boards = []
        for board in self._scene.boards:
            box = None
            if board.box is not None:
                box = board_geometry.BoardBox.from_points(bottom_calibration.bottom_quad(h, board.box))
            centre = tuple(bottom_calibration.to_bottom(h, [board.center])[0])
            boards.append(dataclasses.replace(board, box=box, center=centre))
        self.bottom_view.set_scene(dataclasses.replace(self._scene, boards=tuple(boards), panel=None))

    # ---------- matching the bottom boards without a calibration ----------

    def _match_job(self, scene):
        """(what BottomMatcher needs to pair the bottom outlines with `scene`'s
        boards, "") or (None, why it cannot be done)."""
        if self.top_pictures.orientation.flip == self.bottom_pictures.orientation.flip:
            return None, f"to match the boards without a calibration, {bottom_match.TURN_THE_VIEW}"
        boxes = tuple(b.box.unpadded(self.profile.outline_buffer) for b in scene.boards if b.box is not None)
        if not boxes:
            return None, "no board outline in the top picture"
        return (boxes, self.profile.background_tolerance), ""

    def _set_bottom_job(self, job):
        """What the matcher works on. The boards' places jitter by a pixel from
        scan to scan; the last match stays shown until the next one comes."""
        if job is None or self._bottom_job is None or len(job[0]) != len(self._bottom_job[0]):
            self._bottom_matched = None
        self._bottom_job = job
        self.bottom_matcher.set_job(job)

    def _matched_mapping(self, bottom_size):
        """The newest match's top -> bottom mapping for the boards in view, or None; says how it is going."""
        job, problem = self._match_job(self._scene)
        self._set_bottom_job(job)
        matched = self._bottom_matched
        if self._scene.empty:
            self._say_bottom("")
        elif job is None:
            self._say_bottom("NOT MATCHED", problem)
        elif matched is None or matched.frame_size != tuple(bottom_size):
            self._say_bottom("matching…")
        elif matched.match is None:
            self._say_bottom("NOT MATCHED", matched.problem)
        else:
            self._say_bottom(f"{len(matched.match.pairs)} of {matched.match.boards} matched", matched.match.summary())
            return matched.match.h
        return None

    def _say_bottom(self, state, detail=""):
        text = f"BOTTOM · {state}" if state else "BOTTOM"
        if detail and state == "NOT MATCHED" and self.stage.bottom_big:
            text += f": {detail}"         # the small view has no room for it
        self.bottom_view.set_caption(text)
        if self.bottom_view.toolTip() != detail:
            self.bottom_view.setToolTip(detail)

    def _on_bottom_matched(self, matched):
        job = self._bottom_job
        if job is None or len(matched.job[0]) != len(job[0]):
            return                        # made for boards that are gone
        self._bottom_matched = matched
        self._show_bottom_boards()

    # ---------- rotate / flip ----------

    def _turn_view(self, change):
        """A rotate / flip button: `change` (an Orientation method) for the camera shown big."""
        if self._editing or self._dialog_open:
            return
        if self.stage.bottom_big:
            self._turn_bottom(change(self.bottom_pictures.orientation))
        else:
            self._turn_top(change(self.top_pictures.orientation))
        self.stage.big.fit()

    def _turn_top(self, new):
        """The boards in view, the scan areas and the learned board places move along."""
        old, self.top_pictures.orientation = self.top_pictures.orientation, new
        for profile in self.profiles.profiles:
            if roi_mod.Roi.from_list(profile.scan_area) is not None:
                profile.scan_area = turn_box(profile.scan_area, old, new)
            if old.flip != new.flip:
                profile.geometry = board_geometry.mirrored(profile.geometry)
        self._geometry_samples = []
        self.settings.update(new.to_settings())
        LOG.info("Top camera's picture: %s", new.summary())
        self._save_settings()
        self._save_profiles()
        self.engine.forget_order()
        self._profile_changed()

    def _turn_bottom(self, new):
        self.bottom_pictures.orientation = new
        self.settings["bottom_camera"] = {**self.bottom_settings, **new.to_settings()}
        LOG.info("Bottom camera's picture: %s", new.summary())
        self._save_settings()
        self._bottom_matched = None
        self._show_bottom_boards()

    def calibration_problem(self, top_size, bottom_size):
        """Why the calibration cannot be used for pictures of these sizes (None: it can)."""
        if self._still is not None and self._still.imported:
            return "imported pictures are not matched by the calibration (it is for the cameras as they stand now)"
        calibration = self.bottom_calibration
        if calibration is None:
            return "the bottom camera is not calibrated (Settings -> Bottom camera -> Calibrate)"
        return calibration.problem_for(top_size, bottom_size, getattr(self.camera, "serial", ""),
                                       getattr(self.bottom_camera, "serial", ""))

    def _bottom_plan(self, scene, top_frame, bottom_frame, details):
        """How each board's bottom is found in this pair of pictures: (the
        calibration's top -> bottom mapping, None, "") or, when no calibration
        fits them, (None, what to match, why that cannot be done). The save
        task does the matching, on the very picture it saves."""
        problem = self.calibration_problem((top_frame.width, top_frame.height),
                                           (bottom_frame.width, bottom_frame.height))
        if problem:
            job, why = self._match_job(scene)
            return None, job, f"{problem}; {why}" if why else ""
        details["Bottom crops"] = self.bottom_calibration.summary()
        return self.bottom_calibration.h, None, ""

    def _on_saved(self, saved, title):
        LOG.info("Saved %s attempt %d (%d boards) in %s", title, saved.attempt, len(saved.boards), saved.folder)
        if saved.bottom_problem and saved.bottom_problem != self._calibration_warned:
            LOG.warning("Bottom crops of each board are not made: %s", saved.bottom_problem)
        self._calibration_warned = saved.bottom_problem
        self.session_count += 1
        self.session_boards += len(saved.boards)
        self.count_label.setText(str(self.session_boards))
        self.captures_label.setText(f"in {self.session_count} capture{'s' if self.session_count != 1 else ''}")
        self.history.insert(0, (datetime.now().strftime("%H:%M:%S"), title, saved.attempt, len(saved.boards)))
        del self.history[HISTORY_LIMIT:]
        self._render_history()
        self._show_report_state()
        if self.sn_list is not None and self.sn_list.mark_captured([sn for _, sn, _ in saved.boards if sn]):
            self._save_sn_list()
            self._render_sn_list()
        self._before = (None, "")
        self.sn_history.add([sn for _, sn, _ in saved.boards], title, datetime.now())
        if self._still is not None:
            self._still.saved = True
        self.engine.report_saved(title, saved.attempt, time.monotonic())

    # ---------- SN list ----------

    def _load_sn_list(self):
        return sn_list_module.SnList.load(sn_list_module.list_path(self.profile.name))

    def _save_sn_list(self):
        try:
            self.sn_list.save(sn_list_module.list_path(self.profile.name))
        except OSError:
            LOG.exception("Could not save the SN list of %s", self.profile.name)

    def _render_sn_list(self):
        listed = self.sn_list
        self.sn_missing_btn.setVisible(listed is not None)
        self.sn_clear_btn.setVisible(listed is not None)
        self.sn_list_bar.setVisible(listed is not None)
        if listed is None:
            self.sn_list_name.setText("")
            self.sn_list_progress.setText("none - every SN is accepted")
            return
        metrics = QFontMetrics(self.sn_list_name.font())
        self.sn_list_name.setText(metrics.elidedText(listed.name, Qt.ElideMiddle, 190))
        self.sn_list_name.setToolTip(f"{listed.source or listed.name}\nimported {listed.imported_at}")
        self.sn_list_bar.setMaximum(max(1, listed.total))
        self.sn_list_bar.setValue(listed.done)
        left = listed.total - listed.done
        self.sn_list_progress.setText(f"{listed.done} / {listed.total} captured"
                                      + (f"  ·  {left} to go" if left else "  ·  all captured"))

    def _import_sn_list(self):
        if self._editing or self._dialog_open:
            return
        start = str(Path(self.sn_list.source).parent) if self.sn_list is not None and self.sn_list.source else ""
        path, _ = self._modal(lambda: QFileDialog.getOpenFileName(
            self, f"Import the SN list for {self.profile.name}", start,
            "SN lists (*.xlsx *.xlsm *.csv *.txt);;All files (*)"))
        if not path:
            return
        try:
            result = sn_list_module.read_sn_file(path, self.profile.sn_regex())
        except sn_list_module.SnListError as exc:
            message = str(exc)
            LOG.warning("SN list %s not imported: %s", path, message)
            self._modal(lambda: QMessageBox.critical(self, "SN list not imported", message))
            return
        replacing = ""
        if self.sn_list is not None:
            replacing = (f"\n\nThis replaces {self.sn_list.name} ({self.sn_list.done} / {self.sn_list.total} "
                         "captured). SNs in both lists stay marked as captured.")
        answer = self._modal(lambda: QMessageBox.question(
            self, "Import SN list", f"{result.summary()}\n\nUse this list for {self.profile.name}?{replacing}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes))
        if answer != QMessageBox.Yes:
            return
        new = sn_list_module.SnList.from_import(path, result)
        if self.sn_list is not None:
            new.captured = {k: v for k, v in self.sn_list.captured.items() if new.contains(k)}
        self.sn_list = new
        self._save_sn_list()
        LOG.info("SN list imported for %s: %s (%d SNs, %s; %d repeated, %d padded, %d left out)",
                 self.profile.name, new.name, new.total, result.where, result.duplicates,
                 len(result.padded), len(result.not_matching))
        self._render_sn_list()
        self._refresh_scene(time.monotonic(), raw_detected=False)

    def _show_missing(self):
        if self.sn_list is None or self._editing or self._dialog_open:
            return
        self._modal(MissingDialog(self, self.sn_list).exec)

    def _clear_sn_list(self):
        if self.sn_list is None or self._editing or self._dialog_open:
            return
        answer = self._modal(lambda: QMessageBox.question(
            self, "Clear SN list", f"Stop checking SNs against {self.sn_list.name} for {self.profile.name}?\n\n"
            f"{self.sn_list.done} / {self.sn_list.total} were captured.", QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No))
        if answer != QMessageBox.Yes:
            return
        LOG.info("SN list %s cleared for %s (%d / %d captured)", self.sn_list.name, self.profile.name,
                 self.sn_list.done, self.sn_list.total)
        sn_list_module.clear(self.profile.name)
        self.sn_list = None
        self._render_sn_list()
        self._refresh_scene(time.monotonic(), raw_detected=False)

    # ---------- capture report ----------

    def _show_report_state(self):
        waiting = self.report.waiting
        if waiting:
            self.report_warning.setText(
                f"⚠ The capture report is open in another program (Excel?). {waiting} row"
                f"{'s' if waiting != 1 else ''} will be added when it is closed.")
            self.report_timer.start()
        else:
            self.report_timer.stop()
        self.report_warning.setVisible(bool(waiting))

    def _retry_report(self):
        self.report.flush()
        self._show_report_state()

    def _open_search(self):
        if self._editing:
            return
        dialog = SearchDialog(self, self.settings["output_dir"], self.find_entry.text())
        self._modal(dialog.exec)
        self.find_entry.clear()

    def _on_save_failed(self, message, title):
        self.engine.report_failed(message, time.monotonic())
        self._modal(lambda: QMessageBox.critical(
            self, "Save failed", f"Could not save the images for {title}:\n\n{message}\n\n"
            f"Output folder: {self.settings['output_dir']}"))

    def _armed(self):
        """Captures may be made: Start pressed, or auto detect off (CAPTURE decides)."""
        return self.engine.running or not self.engine.auto

    def _capture_anyway(self):
        if not self._armed() or self._editing:
            return
        scene = self.engine.force_capture(time.monotonic())
        if scene is not None:
            LOG.info("Capture anyway pressed")
            self._request_capture(scene, "capture anyway (operator)")

    def _manual_capture(self):
        """One board whose label cannot be read at all: the operator types the SN."""
        if not self._armed() or self._editing:
            return  # Enter in the field must not bypass Stop
        sn = self.manual_entry.text().strip()
        if not sn:
            self._modal(lambda: QMessageBox.warning(self, "Manual capture", "Enter a serial number first."))
            return
        blocked = self._blocked_reason()
        if blocked:
            self._modal(lambda: QMessageBox.critical(self, "Capture failed", f"Cannot capture: {blocked}."))
            return
        if (self.sn_list is not None and not self.sn_list.contains(sn)
                and self.alert_modes["not_in_list"] != alerts.IGNORE):
            answer = self._modal(lambda: QMessageBox.question(
                self, "Not in the SN list", f"{sn} is not in the SN list ({self.sn_list.name}).\n\n"
                "Capture it anyway?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No))
            if answer != QMessageBox.Yes:
                LOG.info("Single board typed: %s is not in the SN list; not captured", sn)
                return
            LOG.info("Single board typed: %s is not in the SN list; captured anyway", sn)
        before = self._find_captured(sn) if self._find_captured else None
        if before and self.alert_modes["captured_before"] != alerts.IGNORE:
            answer = self._modal(lambda: QMessageBox.question(
                self, "SN already captured", f"{sn} was already captured ({before}).\n\n"
                "Capture it again as a new attempt?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No))
            if answer != QMessageBox.Yes:
                LOG.info("Single board typed: %s was already captured (%s); not captured again", sn, before)
                return
        LOG.info("Single board typed: %s", sn)
        scene = board_checks.apply(Scene((SceneBoard(1, -1, sn, "manual"),), None, "off", (), True, ("", (sn,))),
                                   self.sn_list, captured=self._find_captured)
        scene = alerts.apply(board_checks.bottom_check(scene, self._bottom_problem()), self.alert_modes)
        self.engine.begin_capture(scene.key, time.monotonic())
        self._request_capture(scene, "manual entry", panel_mode=False)
        self.manual_entry.clear()

    def _save_profiles(self, tell: bool = True):
        """Write profiles.json. On a full disk or a locked file the change
        still applies until the app closes, and it is logged; `tell` also
        tells the operator. Never holds up a capture."""
        try:
            self.profiles.save()
        except OSError as exc:
            LOG.exception("Could not save the product profiles to %s", self.profiles.path)
            if tell:
                self._tell_not_saved("Profiles not saved", self.profiles.path, exc)

    def _save_settings(self):
        try:
            config_module.save_settings(self.settings)
        except OSError as exc:
            LOG.exception("Could not save the settings to %s", config_module.SETTINGS_PATH)
            self._tell_not_saved("Settings not saved", config_module.SETTINGS_PATH, exc)

    def _tell_not_saved(self, title, path, exc):
        self._modal(lambda: QMessageBox.warning(
            self, title, f"Could not write {path}:\n{exc}\n\nThe change applies until the app is closed. "
                         "Free some disk space or make sure the file is not read-only, then make the change again."))

    def _modal(self, show):
        """Run a blocking dialog with auto-capture held off; returns what `show` returns."""
        self._dialog_open = True
        self._update_pause()
        try:
            return show()
        finally:
            self._dialog_open = False
            self._update_pause()

    # ---------- operator input for unread codes ----------

    def _on_zoom(self, zoom, view=None):
        if view is not None and view is not self.stage.big:
            return                     # the inset never zooms; the label is the big view's
        self.zoom_label.setText(f"{zoom * 100:.0f}%")
        self.zoom_fit_btn.setEnabled(zoom > 1.0 + 1e-6)

    def _on_swapped(self, bottom_big):
        self._show_bottom_boards()                # its caption says more when it is big
        self._on_zoom(self.stage.big.zoom)
        LOG.info("Live view: the %s camera is big", "bottom" if bottom_big else "top")
        if self._edit_kind == "picture":          # Picture edit follows the camera made big
            self._picture_side_chosen("bottom" if bottom_big else "top")

    # ---------- the bottom camera ----------

    @property
    def bottom_settings(self) -> dict:
        return config_module.bottom_settings(self.settings)

    @property
    def wants_bottom(self) -> bool:
        """The active product captures the bottom camera too."""
        return bool(self.profile.capture_bottom)

    def _set_exclusions(self):
        """Neither camera may open the other one's camera."""
        top_serial, bottom_serial = self.settings.get("camera_serial", ""), self.bottom_settings["camera_serial"]
        if isinstance(self.camera, HikCamera):
            self.camera.exclude = (bottom_serial,) if bottom_serial else ()
        if isinstance(self.bottom_camera, HikCamera):
            used = top_serial or (self.camera.serial if isinstance(self.camera, HikCamera) else "")
            self.bottom_camera.exclude = (used,) if used else ()

    def _sync_bottom(self):
        """Open the bottom camera and show its view for a product that captures
        the bottom; close it for one that does not."""
        wanted = self.wants_bottom
        self.stage.set_dual(wanted)
        self.view.set_caption("TOP" if wanted else "")
        if wanted and not self.bottom_camera.connected and not self._bottom_opening:
            self._bottom_opening = True
            self.bottom_camera.error = "Connecting to the bottom camera…"
            QTimer.singleShot(100, self._open_bottom)
        elif not wanted and self.bottom_camera.connected:
            self.bottom_camera.close()
            self._bottom_have_frame = False
            LOG.info("Bottom camera closed: %s does not capture the bottom", self.profile.name)

    def _open_bottom(self):
        self._bottom_opening = False
        if not self.wants_bottom:
            return
        self._set_exclusions()
        if self.bottom_camera.open():
            LOG.info("Bottom camera: %s", self.bottom_camera.describe())
            for warning in self.bottom_camera.warnings:
                LOG.warning("Bottom camera setting not applied: %s", warning)
        else:
            LOG.error("Bottom camera: %s", self.bottom_camera.error)

    def _on_bottom_live(self, picture):
        self.bottom_feed.shown()
        if not self.stage.dual:
            return
        resized = self.bottom_view.frame_size != tuple(picture.frame_size)
        self._bottom_have_frame = True
        self.bottom_view.show_frame(picture.rgb, *picture.frame_size)
        self.bottom_view.show_detail(picture.detail, picture.detail_rect)
        if resized:
            self.stage.relayout()

    def _bottom_problem(self):
        """Why the bottom camera cannot take its picture now ("Bottom camera
        not ready: ..."), or None - also None for a product without the bottom."""
        if not self.wants_bottom:
            return None
        if self._still is not None:
            if self._still.imported or self._still.has_bottom:
                return None                 # an imported top picture may come without a bottom one
            return self._still.bottom_problem or "Bottom camera not ready: no bottom picture with this snapshot"
        camera = self.bottom_camera
        if not camera.connected:
            return f"Bottom camera not ready: {camera.error or 'not connected'}"
        frame = camera.latest()
        if frame is None:
            return "Bottom camera not ready: no picture from it yet"
        if time.time() - frame.timestamp > BOTTOM_STALE_SECONDS:
            return f"Bottom camera not ready: no new picture for {BOTTOM_STALE_SECONDS:.0f} s"
        return None

    def _show_bottom_state(self):
        if self._bottom_problem() != self._bottom_problem_seen:
            # the bottom camera went (or came back) between two scans: hold (or free) the boards now
            self.engine.recheck(time.monotonic(), self._checked_scene())
        if not self.stage.dual:
            return
        connected = bool(self.bottom_camera.connected)
        if connected != self._bottom_connected:
            if connected:
                LOG.info("Bottom camera connected: %s", self.bottom_camera.describe())
            elif self._bottom_connected:
                LOG.warning("Bottom camera disconnected: %s", self.bottom_camera.error or "no reason given")
            self._bottom_connected = connected
        if self._still is not None:
            if not self._still.has_bottom:
                self._bottom_have_frame = False
                self.bottom_view.show_offline("NO BOTTOM PICTURE", "imported without one" if self._still.imported
                                              else "the bottom camera was not ready")
        elif not connected:
            self._bottom_have_frame = False
            self.bottom_view.show_offline("NO SIGNAL", self.bottom_camera.error or "bottom camera not connected")
        elif not self._bottom_have_frame:
            self.bottom_view.show_offline("STARTING…", "waiting for the first frame")

    def _on_frame_clicked(self, x, y):
        if self._editing or self._dialog_open:
            return
        track_id = self._board_at((x, y))
        if track_id is not None:
            self._edit_board(track_id)

    def _board_at(self, point):
        """The board the operator clicked: inside its outline as drawn (buffer
        included; where buffers of neighbouring boards overlap, the nearest
        board's centre wins), else the tracker's nearest board."""
        inside = [b for b in self._scene.boards if b.box is not None and b.box.contains(point)]
        if inside:
            return min(inside, key=lambda b: (b.center[0] - point[0]) ** 2 + (b.center[1] - point[1]) ** 2).track_id
        return self.tracker.track_at(point)

    def _edit_board(self, track_id):
        if self._editing or self._dialog_open:
            return
        board = next((b for b in self._scene.boards if b.track_id == track_id), None)
        if board is None:
            return
        dialog = ManualSnDialog(self, f"Board {board.number}", f"Board {board.number}: enter its serial number",
                                board.sn or "", self.profile.sn_regex(), sn_list=self.sn_list)
        if self._modal(dialog.exec):
            value = dialog.value()
            if value is not None:
                LOG.info("Board %d: SN typed %r (was %r)", board.number, value or None, board.sn)
                self.tracker.set_manual(track_id, value or None)
                self._refresh_scene(time.monotonic())

    def _edit_panel(self):
        if self._editing or self._dialog_open:
            return
        dialog = ManualSnDialog(self, "Panel code", "Enter the panel's code", self._scene.panel or "",
                                self.profile.panel_regex())
        if self._modal(dialog.exec):
            value = dialog.value()
            if value is not None:
                LOG.info("Panel code typed %r (was %r)", value or None, self._scene.panel)
                self.tracker.set_panel_manual(value or None)
                self._refresh_scene(time.monotonic())

    # ---------- start / stop ----------

    def _toggle_running(self):
        if self._editing:
            return
        if not self.engine.auto:
            self._capture_pressed()
            return
        if self.engine.running:
            self.engine.stop()
        else:
            self.engine.start()
        self._refresh_buttons()

    def _capture_pressed(self):
        """Auto detect off: CAPTURE reads the boards in view now and captures
        them once; pressed again while it is still reading, it cancels."""
        now = time.monotonic()
        if self.engine.shot:
            self.engine.cancel_shot()
            LOG.info("CAPTURE cancelled")
        else:
            self.engine.arm_shot(now)
            LOG.info("CAPTURE pressed")
            self._set_reading(False, now)      # start from nothing: only what is read from now on counts
            self._set_reading(True, now)
        self._refresh_buttons()

    # ---------- snapshot / imported picture ----------

    def _snap_pressed(self):
        """Snap: freeze the cameras' newest pictures, then read and capture that
        still. Pressed again: back to live."""
        if self._editing or self._dialog_open or self.engine.saving:
            return
        if self._still is not None:
            self._go_live()
            return
        top = self.camera.latest() if self.camera.connected else None
        if top is None:
            self._modal(lambda: QMessageBox.warning(self, "Snap", "There is no picture from the camera to take."))
            return
        problem = self._bottom_problem()
        bottom = self.bottom_camera.latest() if self.wants_bottom and problem is None else None
        name = f"SNAPSHOT  {datetime.now():%H:%M:%S}"
        self._show_still(still_mod.Still(
            name, details={**self.camera.details(), "Taken": "with Snap"}, bottom_problem=problem or "",
            bottom_details=self.bottom_camera.details() if bottom is not None else {}), top, bottom)

    def _import_pressed(self):
        """Import image: read and capture the boards in a picture file (and the
        bottom's, for a product that captures the bottom)."""
        if self._editing or self._dialog_open or self.engine.saving:
            return
        path = self._ask_picture(f"Import a picture of {self.profile.name}", self.settings["output_dir"])
        if not path:
            return
        under = None
        if self.wants_bottom:
            under = still_mod.bottom_file(path) or self._ask_picture(
                "Its bottom picture (Cancel: without the bottom)", str(Path(path).parent))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        error = ""
        try:
            top = still_mod.read_picture(path, self.top_pictures.orientation)
            bottom = still_mod.read_picture(under, self.bottom_pictures.orientation) if under else None
        except still_mod.PictureError as exc:
            error = str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            LOG.warning("Picture not imported: %s", error)
            self._modal(lambda: QMessageBox.critical(self, "Picture not imported", error))
            return
        self._show_still(still_mod.Still(
            f"IMPORTED  {Path(path).name}", imported=True, details={"Camera": f"none - imported from {path}"},
            bottom_details={"Camera": f"none - imported from {under}"} if under else {}), top, bottom)
        self.view.fit()
        self.bottom_view.fit()

    def _ask_picture(self, title, folder):
        path, _ = self._modal(lambda: QFileDialog.getOpenFileName(self, title, folder, still_mod.PICTURE_FILES))
        return path

    def _show_still(self, still, top, bottom):
        """`top` and `bottom` (camera frames; bottom may be None) in place of the
        live pictures; read at once and captured like a CAPTURE press: when
        every board is read, or held with the alert."""
        now = time.monotonic()
        still.captured_key = self.engine.last_captured_key if self._still is None else self._still.captured_key
        still.has_bottom = bottom is not None
        self._still = still
        self.top_pictures.hold(top)
        self.bottom_pictures.hold(bottom)
        LOG.info("%s (%dx%d%s): reading it", still.name, top.width, top.height,
                 f", bottom {bottom.width}x{bottom.height}" if bottom is not None else "")
        self._set_bottom_job(None)
        self.engine.set_auto(False)
        self.engine.arm_shot(now)
        self._set_reading(False, now)      # what was read from the live view does not count
        self._set_reading(True, now)
        self._refresh_buttons()

    def _go_live(self):
        """Leave the still: the cameras' pictures again, and auto detect as it is set."""
        still, self._still = self._still, None
        if still is None:
            return
        now = time.monotonic()
        self.top_pictures.release()
        self.bottom_pictures.release()
        self._have_frame = self._bottom_have_frame = False
        self._set_bottom_job(None)
        self._set_reading(False, now)
        self.engine.set_auto(bool(self.settings["auto_detect"]))
        # the boards captured last may still lie there: they are not new ones
        if not still.saved:
            self.engine.last_captured_key = still.captured_key
        self.engine.last_seen_time = now
        if still.imported:
            self.view.fit()
            self.bottom_view.fit()
        LOG.info("Back to the live view")
        self._refresh_buttons()

    def _set_reading(self, on, now):
        """Read the boards, or stop: with auto detect off only while a CAPTURE
        is under way (and its result is shown), so the live view is clear and
        the PC idle in between. Either way the boards are tracked afresh."""
        if on == self._reading:
            return
        self._reading = on
        self.worker.set_scanning(on)
        self.tracker.reset()
        self.view.set_overlays([], None)
        self._refresh_scene(now, raw_detected=False)
        self.engine.reset_observation()

    def _update_pause(self):
        self.engine.set_paused(self._editing or self._dialog_open)

    # ---------- scan-area editing ----------

    def _toggle_edit(self):
        if self._edit_kind == "barcode":
            self._finish_edit(True)
        elif self._edit_kind is None and not self._dialog_open:
            self._begin_edit()

    def _begin_edit(self):
        """Barcode edit: the scan area, and the barcode image settings with the
        picture shown the way the barcode reader sees it."""
        self._edit_kind = "barcode"
        self.stage.set_bottom_big(False)          # the scan area is drawn on the top camera's picture
        self._update_pause()
        self._edit_look = self.profile.look()
        self.engine.reset_observation()
        self.view.set_overlays([], None)
        self.view.begin_edit()
        self.edit_panel.set_product(self.profile.name)
        self.edit_panel.set_look(self._edit_look)
        self.edit_panel.show_counts(None, None)
        self.side_stack.setCurrentIndex(1)
        self.look_label.hide()
        self.feed.set_look(self._edit_look)
        self.worker.set_tuning(self._edit_look, self.view.working_roi)
        self._refresh_buttons()

    def _look_tried(self, look):
        if self._editing:
            self._edit_look = look
            self.edit_panel.show_counts(None, None)
            self.feed.set_look(look)
            self.worker.set_tuning(look, self.view.working_roi)

    def _edit_area_changed(self):
        self._refresh_buttons()
        if self._editing:
            self.edit_panel.show_counts(None, None)
            self.worker.set_tuning(self._edit_look, self.view.working_roi)

    def _finish_edit(self, commit):
        if self._edit_kind != "barcode":
            return
        box = self.view.end_edit(commit)
        self._edit_kind = None
        self.feed.set_look(None)
        self.worker.set_tuning(None)
        self.side_stack.setCurrentIndex(0)
        self.view.set_overlays([], None)
        if commit:
            self._apply_barcode_edit(box, self._edit_look)
        self._edit_look = None
        self._show_look()
        self.engine.reset_observation()
        self._update_pause()
        self._refresh_buttons()

    def _clear_box(self):
        self.view.clear_working_roi()
        self._refresh_buttons()

    def _escape(self):
        if self._edit_kind == "barcode":
            self._finish_edit(False)
        elif self._edit_kind == "picture":
            self._finish_picture_edit(False)
        elif not self._dialog_open and not self.engine.saving:
            self._go_live()

    # ---------- Picture edit ----------

    def _toggle_picture_edit(self):
        if self._edit_kind == "picture":
            self._finish_picture_edit(True)
        elif self._edit_kind is None and not self._dialog_open:
            self._begin_picture_edit()

    def _begin_picture_edit(self):
        """Picture edit: the settings for the saved pictures, with the live view
        showing the picture as it will be saved. Nothing is read or captured
        meanwhile, so the picture is clear of outlines."""
        self._edit_kind = "picture"
        self._update_pause()
        self._set_reading(False, time.monotonic())
        self._picture_trial = {"top": self.picture_look, "bottom": self.bottom_look}
        self._holding_original = False
        dual = self.stage.dual
        self._picture_side = "bottom" if dual and self.stage.bottom_big else "top"
        self.picture_panel.set_sides(dual, self._picture_side)
        self.picture_panel.set_look(self._picture_trial[self._picture_side])
        self.side_stack.setCurrentIndex(2)
        self.feed.set_picture(self._picture_trial["top"])
        if dual:
            self.bottom_feed.set_picture(self._picture_trial["bottom"])
        self._refresh_buttons()

    def _side_feed(self, side):
        return self.bottom_feed if side == "bottom" else self.feed

    def _picture_side_chosen(self, side):
        """TOP / BOTTOM in Picture edit: that camera big, its settings on the sliders."""
        if self._edit_kind != "picture" or side == self._picture_side:
            return
        self._original_held(False)
        self._picture_side = side
        self.picture_panel.show_side(side)
        self.picture_panel.set_look(self._picture_trial[side])
        self.stage.set_bottom_big(side == "bottom")

    def _picture_tried(self, look):
        if self._edit_kind == "picture":
            self._picture_trial[self._picture_side] = look
            if not self._holding_original:
                self._side_feed(self._picture_side).set_picture(look)

    def _original_held(self, held):
        """'Hold: original': the camera's picture as the ..._original file keeps it."""
        if self._edit_kind == "picture" and held != self._holding_original:
            self._holding_original = held
            self._side_feed(self._picture_side).set_picture(
                picture_mod.PictureLook() if held else self._picture_trial[self._picture_side])

    def _finish_picture_edit(self, commit):
        if self._edit_kind != "picture":
            return
        trials = self._picture_trial
        self._edit_kind = None
        self._picture_trial = None
        self._holding_original = False
        self.feed.set_picture(None)
        self.bottom_feed.set_picture(None)
        self.side_stack.setCurrentIndex(0)
        if commit and trials["top"] != self.picture_look:
            trial = trials["top"]
            self.picture_look = trial
            LOG.info("Picture edit: the pictures are saved %s", f"with {trial.summary()} (and the camera's own "
                     "full picture as ..._original)" if trial.active else "as the camera takes them")
            self._apply_settings({"picture": trial.to_dict()})
        if commit and trials["bottom"] != self.bottom_look:
            trial = trials["bottom"]
            LOG.info("Picture edit: the bottom pictures are saved %s", f"with {trial.summary()} (and the camera's "
                     "own full picture as ..._bottom_original)" if trial.active else "as the camera takes them")
            self._apply_settings({"bottom_camera": {**self.bottom_settings, "picture": trial.to_dict()}})
        self.engine.reset_observation()
        self._update_pause()
        self._refresh_buttons()

    def _apply_scan_area(self, box):
        self.profile.scan_area = box.to_list() if box else None
        self._save_profiles()
        self._profile_changed()

    def _apply_barcode_edit(self, box, look):
        """Done in Barcode edit: the scan area and the barcode image settings become the product's."""
        if look is not None and look != self.profile.look():
            LOG.info("Barcode image for %s: %s", self.profile.name, look.summary() or "the camera picture as it is")
            self.profile.set_look(look)
        self._apply_scan_area(box)

    def _show_look(self):
        """The live view's note of the product's barcode image settings, when it has any."""
        summary = self.profile.look().summary()
        self.look_label.setText(f"barcode image: {summary}")
        self.look_label.setVisible(bool(summary) and not self._editing)

    # ---------- profiles ----------

    def _profile_changed(self):
        """Something about the active profile changed: re-read everything from it."""
        self.worker.set_profile(self.profile)
        self._show_look()
        self.sn_list = self._load_sn_list()
        self._render_sn_list()
        self.tracker.reset()
        self.engine.reset_observation()
        self.view.set_roi(self.roi)
        self._boards_signature = None
        self._before = (None, "")
        self._sync_bottom()
        self._refresh_scene(time.monotonic(), raw_detected=False)
        self._refresh_buttons()             # Picture edit: ON may come from the bottom camera's settings

    def _profile_chosen(self, index):
        name = self.profile_combo.itemText(index)
        if name and name != self.profiles.active:
            LOG.info("Product switched to %s", name)
            self.profiles.set_active(name)
            self._save_profiles()
            if not self.demo:
                self.settings["active_profile"] = name
                self._save_settings()
            self._profile_changed()

    def _codes_in_view(self, now=None):
        """The codes read in the last few seconds, as (text, symbology), for the Profiles dialog."""
        now = time.monotonic() if now is None else now
        self._recent_codes = {key: t for key, t in self._recent_codes.items() if now - t <= CODES_IN_VIEW_SECONDS}
        return sorted(self._recent_codes)

    def _open_profiles(self):
        if self._editing or self._dialog_open:
            return
        dialog = ProfileDialog(self, self.profiles, codes=self._codes_in_view(),
                               bottom_camera="demo" if self.demo else self.bottom_settings["camera_serial"])
        if self._modal(dialog.exec):
            profiles, active = dialog.result_profiles()
            LOG.info("Profiles edited (%s); active: %s", ", ".join(p.name for p in profiles), active)
            self.profiles.profiles = profiles
            self.profiles.set_active(active)
            self._save_profiles()
            if not self.demo:
                self.settings["active_profile"] = self.profiles.active
                self._save_settings()
            self._fill_profile_combo()
            self._profile_changed()

    # ---------- settings / camera ----------

    def _open_settings(self):
        if self._editing or self._dialog_open:
            return
        dual = self.stage.dual
        dialog = SettingsDialog(self, self.settings, demo=self.demo, on_balance_once=self.camera.balance_once,
                                on_balance_bottom=self.bottom_camera.balance_once if dual else None,
                                on_calibrate=self._calibrate if dual and not self.demo and self._still is None
                                else None)
        if self._modal(dialog.exec):
            self._apply_settings(dialog.values())

    def _apply_settings(self, new):
        old = self.settings
        old_bottom = self.bottom_settings
        device_changed = new.get("camera_serial", old["camera_serial"]) != old["camera_serial"]
        tuning_changed = any(new.get(key, old[key]) != old[key] for key in
                             ("exposure_auto", "exposure_us", "gain_auto", "gain_db", "acquisition_fps",
                              "white_balance", "gamma_override", "gamma"))
        changed = {key: value for key, value in new.items() if old.get(key) != value}
        if changed:
            LOG.info("Settings changed: %s", ", ".join(f"{k}={v!r}" for k, v in sorted(changed.items())))
        old.update(new)
        self._save_settings()

        self.engine.capture_delay = old["capture_delay_seconds"]
        self.engine.lost_reset = old["barcode_lost_reset_seconds"]
        self.engine.alert_delay = old["alert_delay_seconds"]
        if self.sn_history.output_dir != old["output_dir"]:
            self.sn_history.close()
            self.sn_history = SnHistory(old["output_dir"])
        if self._still is None and bool(old["auto_detect"]) != self.engine.auto:
            self.engine.set_auto(bool(old["auto_detect"]))
            self._set_reading(self.engine.wants_scans(time.monotonic()), time.monotonic())
            self._refresh_buttons()
        self.picture_look = picture_mod.PictureLook.from_dict(old.get("picture"))
        self._refresh_buttons()
        self.tracker.stable_reads = max(1, int(old["barcode_stable_reads"]))
        self.tracker.lost_after = old["barcode_lost_reset_seconds"]
        self.view.set_show_codes(bool(old["show_all_barcodes"]))
        self.worker.set_show_all(bool(old["show_all_barcodes"]))
        self._shown_alert = None
        self._refresh_output_label()

        bottom = self.bottom_settings
        bottom_device_changed = bottom["camera_serial"] != old_bottom["camera_serial"]
        bottom_tuning_changed = any(bottom[key] != old_bottom[key] for key in
                                    ("exposure_auto", "exposure_us", "gain_auto", "gain_db", "acquisition_fps",
                                     "white_balance", "gamma_override", "gamma"))
        # the top camera found by itself may be the one now chosen for the bottom: it lets go of it
        if (bottom_device_changed and not old["camera_serial"] and bottom["camera_serial"]
                and getattr(self.camera, "serial", "") == bottom["camera_serial"]):
            device_changed = True
        self._set_exclusions()

        if device_changed:
            self._reconnect()
        elif tuning_changed:
            self.camera.apply_settings(CameraSettings.from_dict(old))
        if self.stage.dual and bottom_device_changed and not device_changed:
            self._reconnect_bottom()
        elif self.stage.dual and bottom_tuning_changed:
            self.bottom_camera.apply_settings(CameraSettings.from_dict(bottom))

    def _reconnect(self):
        self._go_live()
        LOG.info("Reconnecting the camera")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._have_frame = False
            self._set_exclusions()
            self.camera.reconfigure(CameraSettings.from_dict(self.settings))
        finally:
            QApplication.restoreOverrideCursor()
        if self.stage.dual:
            self._reconnect_bottom()

    def _reconnect_bottom(self):
        LOG.info("Reconnecting the bottom camera")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._bottom_have_frame = False
            self._set_exclusions()
            if self.bottom_camera.reconfigure(CameraSettings.from_dict(self.bottom_settings)):
                LOG.info("Bottom camera: %s", self.bottom_camera.describe())
            else:
                LOG.error("Bottom camera: %s", self.bottom_camera.error)
        finally:
            QApplication.restoreOverrideCursor()

    def _open_folder(self):
        folder = Path(self.settings["output_dir"])
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # ---------- shutdown ----------

    def closeEvent(self, event):
        self.timer.stop()
        self.beep_timer.stop()
        threads = (self.feed, self.bottom_feed, self.bottom_matcher, self.worker)
        for thread in threads:
            thread.requestInterruption()
        for thread in threads:
            thread.wait(3000)
        self.pool.waitForDone(15000)   # let any image still being written finish
        self.report_timer.stop()
        self.sn_history.close()
        if self.report.flush():
            self.report.dump_waiting()
        self.camera.close()
        self.bottom_camera.close()
        super().closeEvent(event)
