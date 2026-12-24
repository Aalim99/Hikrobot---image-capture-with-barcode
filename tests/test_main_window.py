"""The real MainWindow driven end to end: vision thread, board outlines,
tracker, state machine, alerts, operator input, async save, scan-area editing.

The camera here is a stand-in that shows whatever synthetic scene a test puts
in front of it. Waiting uses a real QEventLoop: QTest.qWait holds Python's GIL
while it waits, which starves the vision thread and makes everything crawl.
"""
import csv
import logging
import re
import time

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer, qInstallMessageHandler
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

import openpyxl

import alerts
import capture_engine
import capture_report
import config
import quality
import sn_list
import ui.main_window as main_window_module
import board_reader
from barcode_scanner import scan_frame
from demo_source import DemoBottomCamera
from frame import BGR, Frame
from profiles import Profile, ProfileStore
from roi import Roi
from synthetic_boards import PCB, cut_scene, panel_scene
from ui.main_window import MainWindow
from ui.video_view import board_colour
from ui.workers import LIVE_MAX_DIM
from ui.theme import C, STYLESHEET

SIX = [str(12349500 + i) for i in range(6)]
QUESTION = {"answer": QMessageBox.Yes}     # what the operator answers to a Yes/No question
SIZE = (2000, 1400)
BLANK = np.full((SIZE[1], SIZE[0], 3), 245, np.uint8)


def buffered(size, fraction=0.10):
    """A board's (w, h) with the profile's outline buffer on every side."""
    border = 2 * fraction * min(size)
    return size[0] + border, size[1] + border


def pump(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_until(predicate, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        pump(25)
    return predicate()


class StageCamera:
    """Shows `image` (or an empty table) as a fresh frame every 0.1 s."""

    def __init__(self):
        self.image = BLANK
        self.connected = True
        self.error = None
        self.warnings = []
        self.title = "Stage camera"
        self.applied = []
        self.width, self.height = SIZE

    def latest(self):
        now = time.time()
        return Frame(self.image, BGR, frame_id=int(now * 10), timestamp=now)

    def details(self):
        return {"Camera": "stage"}

    def describe(self):
        return "stage"

    def open(self):
        return True

    def reconfigure(self, settings):
        return True

    def apply_settings(self, settings):
        self.applied.append(settings)

    def balance_once(self):
        return True

    def close(self):
        pass


class UnderCamera(DemoBottomCamera):
    """The bottom camera under the stage camera's glass (the demo's, at its own
    resolution), counting how often the window opens and closes it."""

    def __init__(self, top):
        super().__init__(top)
        self.opened = self.closed = 0

    def open(self):
        self.opened += 1
        return super().open()

    def close(self):
        if self.connected:
            self.closed += 1
        super().close()

    def unplug(self, why="Camera stopped responding"):
        self.connected, self.error = False, why


class FakeDialog:
    """Stands in for ManualSnDialog: 'types' the queued answer."""
    answers = []
    asked = []
    sn_lists = []

    def __init__(self, parent, title, prompt, current="", pattern=None, sn_list=None):
        FakeDialog.asked.append(title)
        FakeDialog.sn_lists.append(sn_list)
        self._answer = None

    def exec(self):
        self._answer = FakeDialog.answers.pop(0)
        return 1

    def value(self):
        return self._answer


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    return app


class Rig:
    def __init__(self, win, camera, tmp_path, boxes):
        self.win, self.camera, self.tmp_path, self.boxes = win, camera, tmp_path, boxes

    @property
    def captures(self):
        return self.tmp_path / "captures"

    def files(self, pattern="*"):
        return sorted(p for p in self.captures.rglob(pattern) if p.is_file()) if self.captures.exists() else []

    def show(self, image):
        self.camera.image = BLANK if image is None else image

    def arm(self):
        if not self.win.engine.running:
            self.win.start_btn.click()

    def status(self):
        return self.win.engine.tick(time.monotonic()).status.kind

    def pos(self, frame_x, frame_y):
        rect = self.win.view._image_rect()
        return QPoint(int(rect.left() + frame_x / SIZE[0] * rect.width()),
                      int(rect.top() + frame_y / SIZE[1] * rect.height()))


def make_rig(qapp, tmp_path, monkeypatch, profile, bottom=False, extra_profiles=(), **settings_changed):
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(sn_list, "SN_LISTS_DIR", tmp_path / "sn_lists")
    boxes = []
    for kind in ("critical", "warning", "information"):
        monkeypatch.setattr(QMessageBox, kind, lambda *a, _k=kind, **kw: boxes.append((_k, a)))
    QUESTION["answer"] = QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: boxes.append(("question", a)) or QUESTION["answer"])
    monkeypatch.setattr(main_window_module, "ManualSnDialog", FakeDialog)
    monkeypatch.setattr(main_window_module, "_beep", lambda: boxes.append(("beep", ())))
    FakeDialog.answers, FakeDialog.asked, FakeDialog.sn_lists = [], [], []

    settings = config.load_settings()
    settings.update(output_dir=str(tmp_path / "captures"), capture_delay_seconds=0.3,
                    barcode_lost_reset_seconds=0.6, alert_delay_seconds=0.4, **settings_changed)
    store = ProfileStore.load(tmp_path / "profiles.json")
    for other in extra_profiles:
        store.put(other)
    store.put(profile)
    store.set_active(profile.name)
    camera = StageCamera()
    under = UnderCamera(camera) if bottom else None
    win = MainWindow(camera, settings, profiles=store, bottom_camera=under)
    win.engine.stop()                    # nothing may be captured before a test is ready
    win._refresh_buttons()
    win.resize(1440, 900)
    win.show()
    assert wait_until(lambda: win._have_frame), "the live view never received a frame"
    rig = Rig(win, camera, tmp_path, boxes)
    rig.under = under
    return rig


@pytest.fixture
def panel_rig(qapp, tmp_path, monkeypatch):
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="Panel product", panel_enabled=True))
    yield rig
    rig.win.close()


@pytest.fixture
def cut_rig(qapp, tmp_path, monkeypatch):
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="Cut product", panel_enabled=False))
    yield rig
    rig.win.close()


def test_stylesheet_has_no_parse_errors(qapp):
    messages = []
    previous = qInstallMessageHandler(lambda _t, _c, msg: messages.append(msg))
    try:
        qapp.setStyleSheet("")
        qapp.setStyleSheet(STYLESHEET)
    finally:
        qInstallMessageHandler(previous)
    assert [m for m in messages if "stylesheet" in m.lower() or "parse" in m.lower()] == []



def test_the_window_carries_the_apps_name_and_version(panel_rig):
    from PySide6.QtWidgets import QLabel
    from version import __version__
    assert panel_rig.win.windowTitle() == f"Project Sandwich {__version__}"
    assert "PROJECT SANDWICH" in [label.text() for label in panel_rig.win.findChildren(QLabel)]


# ---------- panel mode ----------

def test_panel_is_saved_under_its_code_with_a_numbered_folder_per_board(panel_rig):
    image, _ = panel_scene(SIX, "1234T56T7654321-000626", size=SIZE)
    panel_rig.show(image)
    panel_rig.arm()
    assert wait_until(lambda: panel_rig.win.session_count == 1)

    folder = panel_rig.captures / "1234T56T7654321-000626"
    assert sorted(p.name for p in folder.iterdir() if p.is_dir()) == [f"{i + 1:02d}_{sn}" for i, sn in enumerate(SIX)]
    listing = (folder / "1234T56T7654321-000626_attempt_1_boards.txt").read_text(encoding="utf-8")
    assert all(f"{i + 1}\t{sn}\tread" in listing for i, sn in enumerate(SIX))
    assert panel_rig.win.count_label.text() == "6"
    assert panel_rig.win.history[0][1:] == ("1234T56T7654321-000626", 1, 6)


def test_only_the_sn_is_used_never_the_other_codes_on_the_label(panel_rig):
    image, _ = panel_scene(SIX, "PANEL-A", size=SIZE)
    panel_rig.show(image)
    # PN1000001 is on every label too, but only the SN rule's code names a board
    assert wait_until(lambda: [b.sn for b in panel_rig.win._scene.boards] == SIX)


def test_grid_panels_are_numbered_row_by_row(panel_rig):
    image, truth = panel_scene(SIX, "PANEL-G", size=SIZE, cols=3)
    panel_rig.show(image)
    expected = [t["sn"] for t in sorted(truth, key=lambda t: (round(t["center"][1]), t["center"][0]))]
    assert wait_until(lambda: [b.sn for b in panel_rig.win._scene.boards] == expected)


def test_missing_panel_code_raises_the_alert_and_can_be_typed(panel_rig):
    image, truth = panel_scene(SIX, "PANEL-X", size=SIZE)
    top = int(truth[0]["center"][1] - truth[0]["size"][1] / 2)
    image[top - 95:top - 12] = PCB                     # a rail with no panel code on it
    panel_rig.show(image)
    panel_rig.arm()
    assert wait_until(lambda: panel_rig.status() == "attention")
    assert wait_until(lambda: panel_rig.win.alert.isVisible())
    assert panel_rig.win.alert_panel_btn.isVisible()
    assert panel_rig.files() == []

    FakeDialog.answers = ["TYPED-PANEL"]
    panel_rig.win.alert_panel_btn.click()
    assert wait_until(lambda: panel_rig.win.session_count == 1)
    assert (panel_rig.captures / "TYPED-PANEL").is_dir()


# ---------- cut boards ----------

def test_cut_boards_get_their_own_folders_with_crops_and_a_batch_folder(cut_rig):
    image, truth = cut_scene(SIX, size=SIZE, angles=[0, 3, -3, 2, -2, 0])
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)

    for sn, t in zip(SIX, truth):
        crop = cv2.imdecode(np.fromfile(str(cut_rig.captures / sn / f"{sn}_attempt_1.jpg"), np.uint8), cv2.IMREAD_COLOR)
        w, h = buffered(t["size"])
        assert abs(crop.shape[0] - h) < 25 and abs(crop.shape[1] - w) < 25
    batch = cut_rig.captures / f"BATCH_{SIX[0]}"
    assert (batch / f"BATCH_{SIX[0]}_attempt_1_labeled.jpg").exists()
    assert (batch / f"BATCH_{SIX[0]}_attempt_1_full.jpg").exists()


def test_capturing_cut_boards_teaches_the_profile_the_board_size(cut_rig):
    image, truth = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    geometry = cut_rig.win.profile.geometry
    # the board's real size, not the buffered outline (else it would grow with every capture)
    assert geometry is not None
    assert sorted((geometry["w"], geometry["h"])) == pytest.approx(sorted(truth[0]["size"]), abs=15)
    stored = ProfileStore.load(cut_rig.tmp_path / "profiles.json").get("Cut product")
    assert stored.geometry is not None and stored.geometry["samples"] >= 6


ANGLED = [30, -40, 25, 50, -35, 45]


def angled_boards():
    image, truth = cut_scene(SIX, size=SIZE, angles=ANGLED)
    # the premise: read straight-on, not one of these SNs is found
    straight = scan_frame(Frame(image, BGR), None, check_unreadable=False).detections
    assert not {d.text for d in straight} & set(SIX)
    return image, truth


def test_boards_lying_at_any_angle_are_read_and_captured(cut_rig, caplog):
    caplog.set_level(logging.INFO, logger="barcode")
    image, _ = angled_boards()
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    rows = report_rows(cut_rig)
    assert [r["SN"] for r in rows] == SIX
    assert {(r["SN source"], r["Quality"]) for r in rows} == {("read", "ok")}
    assert any("read after turning it upright" in r.getMessage() for r in caplog.records)


def test_one_board_a_scan_is_enough_to_read_every_angled_board(cut_rig, monkeypatch):
    monkeypatch.setattr(board_reader, "UPRIGHT_BUDGET_S", 0.0)    # no time to spare: one board per scan
    image, _ = angled_boards()
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1, timeout=20)
    assert [r["SN"] for r in report_rows(cut_rig)] == SIX


def test_after_learning_a_panel_of_the_same_product_gets_crops_too(cut_rig):
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)

    cut_rig.win.profile.panel_enabled = True          # same product, now still as a panel
    cut_rig.win._profile_changed()
    others = [str(12349600 + i) for i in range(6)]
    panel, truth = panel_scene(others, "PANEL-LEARNED", size=SIZE)
    cut_rig.show(panel)
    assert wait_until(lambda: cut_rig.win.session_count == 2)
    crop_path = cut_rig.captures / "PANEL-LEARNED" / f"01_{others[0]}" / f"{others[0]}_attempt_1.jpg"
    crop = cv2.imdecode(np.fromfile(str(crop_path), np.uint8), cv2.IMREAD_COLOR)
    assert abs(crop.shape[0] - buffered(truth[0]["size"])[1]) < 40


def test_an_unread_board_is_marked_alerts_and_waits_for_the_operator(cut_rig, caplog):
    caplog.set_level(logging.INFO, logger="barcode")
    image, truth = cut_scene(SIX, size=SIZE, unreadable=(SIX[2],), angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.status() == "attention")
    win = cut_rig.win
    assert wait_until(lambda: win.alert.isVisible())
    assert "Board 3: SN not read" in win.alert_text.text()
    assert ("beep", ()) in cut_rig.boxes
    board3 = next(b for b in win._scene.boards if b.number == 3)
    assert board3.sn is None and board3.box is not None
    pump(800)
    assert cut_rig.files() == [], "nothing is saved while a board has no SN"

    # the operator clicks board 3 on the picture and scans its label
    FakeDialog.answers = [SIX[2]]
    QTest.mouseClick(win.view, Qt.LeftButton, Qt.NoModifier, cut_rig.pos(*board3.center))
    assert FakeDialog.asked == ["Board 3"]
    assert wait_until(lambda: win.session_count == 1)
    assert not win.alert.isVisible()
    assert (cut_rig.captures / SIX[2] / f"{SIX[2]}_attempt_1.jpg").exists()
    listing = (cut_rig.captures / f"BATCH_{SIX[0]}" / f"BATCH_{SIX[0]}_attempt_1_boards.txt").read_text(encoding="utf-8")
    assert f"3\t{SIX[2]}\tmanual" in listing

    # the log tells the story afterwards
    log = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("barcode"))
    assert "Alert: Board 3: SN not read" in log
    assert f"Board 3: SN typed '{SIX[2]}' (was None)" in log
    assert "Capture: automatic (every board read); 6 boards" in log
    assert f"Saved BATCH_{SIX[0]} attempt 1 (6 boards)" in log


def test_the_outline_shown_includes_the_buffer_and_clicking_the_buffer_opens_the_board(cut_rig):
    image, truth = cut_scene(SIX, size=SIZE, unreadable=(SIX[1],), angles=[0] * 6)
    cut_rig.show(image)
    win = cut_rig.win
    assert wait_until(lambda: len(win._scene.boards) == 6 and sum(b.sn is not None for b in win._scene.boards) == 5)
    board = next(b for b in win._scene.boards if b.source == "none")
    t = next(t for t in truth if t["sn"] == SIX[1])
    assert sorted(board.box.size) == pytest.approx(sorted(buffered(t["size"])), abs=15)

    # a click in the buffer just outside the board's real edge still picks it
    x = t["center"][0] + t["size"][0] / 2 + 0.6 * 0.10 * min(t["size"])
    FakeDialog.answers = [None]
    QTest.mouseClick(win.view, Qt.LeftButton, Qt.NoModifier, cut_rig.pos(x, t["center"][1]))
    assert FakeDialog.asked == [f"Board {board.number}"]


def test_the_buffer_is_set_per_product(cut_rig):
    image, truth = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    win = cut_rig.win
    assert wait_until(lambda: len(win._scene.boards) == 6 and all(b.box is not None for b in win._scene.boards))
    win.profile.outline_buffer = 0.0
    win._profile_changed()
    assert wait_until(lambda: len(win._scene.boards) == 6 and all(b.box is not None for b in win._scene.boards))
    assert sorted(win._scene.boards[0].box.size) == pytest.approx(sorted(truth[0]["size"]), abs=12)


def test_zoom_buttons_and_a_sharp_cut_of_what_is_zoomed(cut_rig):
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    win = cut_rig.win
    assert not win.zoom_fit_btn.isEnabled() and win.zoom_label.text() == "100%"
    for _ in range(6):
        win.zoom_in_btn.click()
    assert win.view.zoom == pytest.approx(1.25 ** 6)
    assert win.zoom_label.text() == f"{1.25 ** 6 * 100:.0f}%" and win.zoom_fit_btn.isEnabled()
    assert win.feed._view is not None

    # the live feed now sends a full-resolution cut of the visible part with every picture
    assert wait_until(lambda: win.view._detail is not None)
    _image, rgb, (left, top, width, height) = win.view._detail
    area = win.feed._view
    assert left <= area.rect[0] and top <= area.rect[1]
    assert left + width >= area.rect[0] + area.rect[2] - 1 and top + height >= area.rect[1] + area.rect[3] - 1
    # sharper than the live picture: closer to one sensor pixel per screen pixel
    assert rgb.shape[1] / width > LIVE_MAX_DIM / SIZE[0]

    win.zoom_out_btn.click()
    assert win.view.zoom == pytest.approx(1.25 ** 5)
    win.zoom_fit_btn.click()
    assert win.view.zoom == 1.0 and win.feed._view is None and win.view._detail is None
    assert wait_until(lambda: win._picture_times and win.view._detail is None)


# ---------- the live view's speed ----------

def test_the_live_view_moves_at_the_cameras_rate_while_a_slow_scan_runs(cut_rig, monkeypatch):
    # many boards on a slow PC: one scan takes most of a second
    real = board_reader.BoardReader.read
    monkeypatch.setattr(board_reader.BoardReader, "read", lambda *a, **k: time.sleep(0.8) or real(*a, **k))
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    win = cut_rig.win
    shown, scans = [], []
    real_show = win.view.show_frame
    monkeypatch.setattr(win.view, "show_frame", lambda rgb, w, h: shown.append(time.monotonic()) or real_show(rgb, w, h))
    win.worker.resultReady.connect(lambda result: scans.append(result.frame_id))
    pump(1600)
    assert len(scans) <= 3
    assert len(shown) >= 10            # the stage camera delivers 10 frames a second: ~16 shown
    # the outlines still come from the (slow) scans, and show up
    assert wait_until(lambda: len(win.view._scene.boards) == 6 and win.view._detections)


def test_the_live_chip_tells_the_picture_rate_from_the_scan_rate(cut_rig):
    win = cut_rig.win
    pattern = r"LIVE  ·  (\d+) fps  ·  ([\d.]+) scans/s"
    # judged once the rate comes from a full set of pictures, not the first few (a start-up burst)
    assert wait_until(lambda: len(win._picture_times) == win._picture_times.maxlen
                      and re.fullmatch(pattern, win.live_chip.text()))
    pump(2 * main_window_module.TICK_MS)                   # the chip is redrawn on the next tick
    fps = int(re.fullmatch(pattern, win.live_chip.text()).group(1))
    assert 5 <= fps <= 15                                  # the stage camera's 10 frames a second
    assert C["ok"] in win.live_chip.styleSheet()


def test_a_camera_that_delivers_few_frames_is_named_as_the_cause(cut_rig, monkeypatch, caplog):
    monkeypatch.setattr(main_window_module, "SLOW_CAMERA_SECONDS", 0.5)
    win, camera = cut_rig.win, cut_rig.camera
    slow = lambda: Frame(camera.image, BGR, frame_id=int(time.time() * 2), timestamp=time.time())   # 2 frames/s
    monkeypatch.setattr(camera, "latest", slow)
    with caplog.at_level(logging.WARNING, logger="barcode.window"):
        assert wait_until(lambda: "camera only 2 fps" in win.live_chip.text(), timeout=8)
        assert C["warn"] in win.live_chip.styleSheet()
        pump(600)
    said = [r.getMessage() for r in caplog.records if "delivers only" in r.getMessage()]
    assert len(said) == 1 and "USB 3" in said[0]           # logged once, with what to check
    monkeypatch.undo()                                     # back to 10 frames a second
    assert wait_until(lambda: "camera only" not in win.live_chip.text() and " fps" in win.live_chip.text(),
                      timeout=8)


def test_an_unread_board_can_be_clicked_while_zoomed_in(cut_rig):
    image, truth = cut_scene(SIX, size=SIZE, unreadable=(SIX[4],), angles=[0] * 6)
    cut_rig.show(image)
    win = cut_rig.win
    assert wait_until(lambda: len(win._scene.boards) == 6 and sum(b.sn is not None for b in win._scene.boards) == 5)
    board = next(b for b in win._scene.boards if b.source == "none")
    # zoom in on that board with the wheel-equivalent, then click its centre
    centre = cut_rig.pos(*board.center)
    win.view.zoom_by(3.0, (centre.x(), centre.y()))
    assert win.view.zoom == pytest.approx(3.0)
    FakeDialog.answers = ["TYPED-ZOOM"]
    QTest.mouseClick(win.view, Qt.LeftButton, Qt.NoModifier, cut_rig.pos(*board.center))
    assert FakeDialog.asked == [f"Board {board.number}"]
    assert next(b for b in win._scene.boards if b.number == board.number).sn == "TYPED-ZOOM"


def test_the_boards_list_also_opens_the_entry(cut_rig):
    image, _ = cut_scene(SIX, size=SIZE, unreadable=(SIX[4],), angles=[0] * 6)
    cut_rig.show(image)
    assert wait_until(lambda: any(b.source == "none" for b in cut_rig.win._scene.boards))
    unread = next(b for b in cut_rig.win._scene.boards if b.source == "none")
    FakeDialog.answers = ["TYPED-5"]
    cut_rig.win._edit_board(unread.track_id)
    assert next(b for b in cut_rig.win._scene.boards if b.number == unread.number).sn == "TYPED-5"


def test_alerts_can_be_switched_off(cut_rig):
    cut_rig.win._apply_settings({"alerts_enabled": False})
    image, _ = cut_scene(SIX, size=SIZE, unreadable=(SIX[1],))
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.status() == "attention")
    pump(300)
    assert not cut_rig.win.alert.isVisible() and ("beep", ()) not in cut_rig.boxes


def test_capture_anyway_saves_unread_boards_as_not_read(cut_rig):
    image, _ = cut_scene(SIX, size=SIZE, unreadable=(SIX[1],), angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.status() == "attention")
    cut_rig.win.alert_anyway_btn.click()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    batch = cut_rig.captures / f"BATCH_{SIX[0]}"
    assert (batch / f"BATCH_{SIX[0]}_attempt_1_02_NOT_READ.jpg").exists()
    assert "Captured with problems" in (batch / "log.txt").read_text(encoding="utf-8")
    board2 = report_rows(cut_rig)[1]
    assert (board2["SN"], board2["SN source"], board2["Trigger"]) == ("", "not read", "capture anyway (operator)")
    assert "Board 2: SN not read" in board2["Problems"]


# ---------- capture report and search ----------

def report_rows(rig):
    paths = sorted((rig.captures / "_reports").glob("captures_*.csv"))
    assert len(paths) == 1
    with open(paths[0], encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_every_capture_adds_its_boards_to_the_days_report(cut_rig):
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    rows = report_rows(cut_rig)
    assert [r["SN"] for r in rows] == SIX and [r["Board No"] for r in rows] == [str(i) for i in range(1, 7)]
    assert {(r["Product"], r["Trigger"], r["SN source"], r["Capture"]) for r in rows} == {
        ("Cut product", "automatic (every board read)", "read", f"BATCH_{SIX[0]}")}
    assert all((cut_rig.captures / r["Crop image"]).is_file() and (cut_rig.captures / r["Full image"]).is_file()
               for r in rows)
    assert not cut_rig.win.report_warning.isVisible()


def test_a_report_open_in_excel_shows_a_warning_and_catches_up_later(cut_rig, monkeypatch):
    real_append = capture_report._append
    locked = {"on": True}

    def append(path, rows):
        if locked["on"]:
            raise PermissionError(13, "Permission denied", str(path))
        real_append(path, rows)

    monkeypatch.setattr(capture_report, "_append", append)
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    win = cut_rig.win
    assert win.report_warning.isVisible() and "6 rows will be added" in win.report_warning.text()
    assert win.report_timer.isActive()
    assert cut_rig.status() == "saved"                 # the images are saved: not a failed capture

    locked["on"] = False                               # Excel closed; the timer's retry runs
    win._retry_report()
    assert not win.report_warning.isVisible() and not win.report_timer.isActive()
    assert [r["SN"] for r in report_rows(cut_rig)] == SIX


class FakeSearch:
    made = []

    def __init__(self, parent, output_dir, text=""):
        FakeSearch.made.append((output_dir, text))

    def exec(self):
        return 0


def test_find_field_and_ctrl_f_open_the_search(cut_rig, monkeypatch):
    monkeypatch.setattr(main_window_module, "SearchDialog", FakeSearch)
    FakeSearch.made = []
    win = cut_rig.win
    win.find_entry.setText("9500")
    win.find_entry.returnPressed.emit()
    assert FakeSearch.made == [(str(cut_rig.captures), "9500")] and win.find_entry.text() == ""
    win.activateWindow()
    win.find_entry.setFocus()
    QTest.keyClick(win.find_entry, Qt.Key_F, Qt.ControlModifier)
    assert FakeSearch.made[-1] == (str(cut_rig.captures), "")


def test_stop_prevents_capture_and_start_resumes(cut_rig):
    image, _ = cut_scene(SIX, size=SIZE)
    cut_rig.show(image)
    assert wait_until(lambda: len(cut_rig.win._scene.boards) == 6)
    pump(800)
    assert cut_rig.files() == [] and not cut_rig.win.capture_btn.isEnabled()
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)


def test_same_boards_are_captured_once_until_taken_away(cut_rig):
    cut_rig.win._apply_settings({"alert_modes": {"captured_before": alerts.IGNORE}})
    image, _ = cut_scene(SIX, size=SIZE)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    pump(1000)
    assert cut_rig.win.session_count == 1
    cut_rig.show(None)
    pump(1200)
    cut_rig.show(image)
    assert wait_until(lambda: cut_rig.win.session_count == 2)
    assert (cut_rig.captures / SIX[0] / f"{SIX[0]}_attempt_2.jpg").exists()


def test_boards_outside_the_scan_area_are_ignored(cut_rig):
    image, truth = cut_scene(SIX, size=SIZE)
    cut_rig.win._apply_scan_area(Roi(0.0, 0.0, 0.4, 0.45))     # only the top-left board
    cut_rig.show(image)
    assert wait_until(lambda: len(cut_rig.win._scene.boards) == 1 and cut_rig.win._scene.boards[0].sn)
    assert cut_rig.win._scene.boards[0].sn == SIX[0]
    assert ProfileStore.load(cut_rig.tmp_path / "profiles.json").get("Cut product").scan_area == [0.0, 0.0, 0.4, 0.45]


def test_editing_the_scan_area_pauses_and_saves_into_the_profile(cut_rig):
    win = cut_rig.win
    cut_rig.arm()
    win.edit_btn.click()
    assert win._editing and win.engine.paused and not win.start_btn.isEnabled()
    assert wait_until(lambda: win.pill.text().endswith("BARCODE EDIT"))
    viewport = win.side_stack.currentWidget().viewport()
    assert win.edit_panel.minimumSizeHint().width() <= viewport.width()     # nothing cut off at the side
    start, end = cut_rig.pos(100, 100), cut_rig.pos(1000, 700)
    QTest.mousePress(win.view, Qt.LeftButton, Qt.NoModifier, start)
    for i in range(1, 7):
        QTest.mouseMove(win.view, QPoint(start.x() + (end.x() - start.x()) * i // 6, start.y() + (end.y() - start.y()) * i // 6))
    QTest.mouseRelease(win.view, Qt.LeftButton, Qt.NoModifier, end)
    win.edit_btn.click()
    assert not win._editing and not win.engine.paused
    assert win.roi.x == pytest.approx(0.05, abs=0.01) and win.roi.right == pytest.approx(0.5, abs=0.01)
    assert ProfileStore.load(cut_rig.tmp_path / "profiles.json").get("Cut product").scan_area == pytest.approx(win.roi.to_list())


def specked(image, density=0.03, seed=3):
    """Salt-and-pepper noise over the whole picture: the labels cannot be read as they are."""
    out = image.copy()
    mask = np.random.default_rng(seed).random(image.shape[:2])
    out[mask < density] = 0
    out[mask > 1 - density] = 255
    return out


def test_barcode_edit_shows_the_readers_picture_and_saves_its_settings_with_the_area(cut_rig):
    from barcode_image import Look
    win = cut_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    noisy = specked(image)
    cut_rig.show(noisy)
    assert wait_until(lambda: len(win._scene.boards) == 6)
    pump(500)
    assert not all(b.sn for b in win._scene.boards)          # the specks hide the SNs
    camera_mean = float(win.view._buffer.mean())

    win.edit_btn.click()                                      # F3
    assert win._editing and win.side_stack.currentIndex() == 1 and win.edit_btn.text() == "✓  Done"
    assert win.edit_panel.product.text() == "Cut product"
    win.edit_panel.invert.setChecked(True)                    # the live view turns inverted
    assert wait_until(lambda: abs(float(win.view._buffer.mean()) - (255 - camera_mean)) < 8)
    assert wait_until(lambda: win.edit_panel.count.text() == "0 codes")

    win.edit_panel.invert.setChecked(False)
    win.edit_panel.denoise.setCurrentIndex(1)
    win.edit_panel.sliders["brightness"].setValue(-60)
    assert wait_until(lambda: win.edit_panel.count.text() == "12 codes")
    assert win.edit_panel.compare.text().startswith("with these settings · ")
    assert len(win.view._detections) == 12                    # every code read is marked on the picture
    # the picture follows at the camera's frame rate, apart from the scan that counted the codes
    assert wait_until(lambda: abs(float(win.view._buffer.mean()) - (camera_mean - 60)) < 10)

    QTest.keyClick(win.view, Qt.Key_Escape)                   # Cancel keeps the old settings
    assert not win._editing and win.side_stack.currentIndex() == 0
    assert win.profile.barcode_image is None and not win.look_label.isVisible()
    assert wait_until(lambda: abs(float(win.view._buffer.mean()) - camera_mean) < 3)

    win.edit_btn.click()
    assert win.edit_panel.look() == Look()
    win.edit_panel.denoise.setCurrentIndex(1)
    win.edit_panel.sliders["brightness"].setValue(-60)
    win.edit_btn.click()                                      # Done
    assert not win._editing and win.profile.look() == Look(brightness=-60, denoise=1)
    saved = ProfileStore.load(cut_rig.tmp_path / "profiles.json").get("Cut product")
    assert saved.barcode_image == {"brightness": -60, "denoise": 1}
    assert win.look_label.isVisible() and win.look_label.text() == "barcode image: noise reduction light, brightness -60"

    # production reads through the settings; the live view and the saved pictures stay the camera's
    assert wait_until(lambda: len(win._scene.boards) == 6 and all(b.sn for b in win._scene.boards))
    assert sorted(b.sn for b in win._scene.boards) == sorted(SIX)
    assert abs(float(win.view._buffer.mean()) - camera_mean) < 3
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    full = next(p for p in cut_rig.files("*_full.jpg"))
    picture = cv2.imdecode(np.fromfile(str(full), np.uint8), cv2.IMREAD_COLOR)
    assert abs(float(picture.mean()) - float(noisy.mean())) < 3


def test_switching_product_changes_the_rules(cut_rig):
    win = cut_rig.win
    win.profiles.put(Profile(name="Ten digits", sn_pattern=r"^\d{10}$", panel_enabled=False))
    win._fill_profile_combo()
    image, _ = cut_scene(SIX, size=SIZE)
    cut_rig.show(image)
    assert wait_until(lambda: all(b.sn for b in win._scene.boards) and len(win._scene.boards) == 6)
    win._profile_chosen(win.profile_combo.findText("Ten digits"))
    assert win.profile.name == "Ten digits"
    assert wait_until(lambda: win._scene.boards and all(b.sn is None for b in win._scene.boards))


def test_codes_the_profile_does_not_take_are_named_and_one_click_in_profiles_fixes_it(cut_rig, monkeypatch):
    from ui.profile_dialog import ProfileDialog
    win = cut_rig.win
    win.profiles.put(Profile(name="Ten digits", sn_pattern=r"^\d{10}$", panel_enabled=False))
    win._fill_profile_combo()
    win._profile_chosen(win.profile_combo.findText("Ten digits"))
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: len(win._scene.boards) == 6 and all(b.rejected for b in win._scene.boards))
    assert wait_until(lambda: win.alert.isVisible())
    assert "but none of them is an SN for this product (1D barcode, pattern ^\\d{10}$)" in win.alert_text.text()
    assert {code for b in win._scene.boards for code, _ in b.rejected} == set(SIX) | {"PN1000001"}

    seen = {}

    class PickTheSn(ProfileDialog):
        """The operator picks board 1's SN under Codes in view, clicks Use as SN, then Save."""
        def __init__(self, parent, store, codes=(), **kwargs):
            seen["codes"] = list(codes)
            super().__init__(parent, store, codes=codes, **kwargs)

        def exec(self):
            index = self.code_pick.findData(SIX[0])
            self.code_pick.setCurrentIndex(index)
            self.code_pick.activated.emit(index)
            self.use_code_btn.click()
            self._save()
            return self.result()

    monkeypatch.setattr(main_window_module, "ProfileDialog", PickTheSn)
    win._open_profiles()
    assert set(seen["codes"]) >= {(sn, "Code128") for sn in SIX} | {("PN1000001", "Code128")}
    assert win.profile.name == "Ten digits" and win.profile.sn_pattern == r"^\d{8}$"
    assert wait_until(lambda: len(win._scene.boards) == 6 and all(b.sn for b in win._scene.boards))
    assert wait_until(lambda: win.session_count == 1)


def test_typed_single_board_capture(cut_rig):
    cut_rig.arm()
    cut_rig.win.manual_entry.setText("HAND/TYPED:1")
    cut_rig.win.capture_btn.click()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    assert (cut_rig.captures / "HAND_TYPED_1" / "HAND_TYPED_1_attempt_1.jpg").exists()
    assert cut_rig.win.manual_entry.text() == ""


def test_save_failure_is_reported_until_capture_anyway_saves(cut_rig, tmp_path, monkeypatch):
    monkeypatch.setattr(capture_engine, "FLASH_SECONDS", 0.2)
    win = cut_rig.win
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x")
    win.settings["output_dir"] = str(blocker)
    image, _ = cut_scene(SIX, size=SIZE)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: any(kind == "critical" for kind, _ in cut_rig.boxes))
    assert win.session_count == 0
    pump(700)          # the red flash is over, the boards are still there: never "already captured"
    assert win.pill.text().endswith("SAVE FAILED") and win.detail_label.text().startswith("Not saved: ")

    win.settings["output_dir"] = str(tmp_path / "captures")    # the operator fixes the folder
    win.anyway_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    assert wait_until(lambda: win.pill.text().endswith("ALREADY CAPTURED"))
    assert (cut_rig.captures / SIX[0] / f"{SIX[0]}_attempt_1.jpg").exists()


def test_a_profiles_file_that_cannot_be_written_does_not_stop_a_capture(cut_rig, monkeypatch, caplog):
    def locked():
        raise PermissionError("profiles.json is open in another program")

    monkeypatch.setattr(cut_rig.win.profiles, "save", locked)
    image, _ = cut_scene(SIX, size=SIZE)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.win.session_count == 1)
    assert "Could not save the product profiles" in caplog.text
    assert not [kind for kind, _ in cut_rig.boxes if kind == "warning"]     # no box in the middle of a capture


def test_settings_that_cannot_be_saved_still_apply_and_say_so(cut_rig, monkeypatch):
    def read_only(settings):
        raise PermissionError("settings.json is read-only")

    monkeypatch.setattr(config, "save_settings", read_only)
    cut_rig.win._apply_settings({"capture_delay_seconds": 3.0})
    assert cut_rig.win.engine.capture_delay == 3.0
    assert [a[1] for kind, a in cut_rig.boxes if kind == "warning"] == ["Settings not saved"]


def test_settings_reach_the_engine_tracker_and_camera(cut_rig):
    win = cut_rig.win
    assert not win.worker._show_all
    win._apply_settings({"capture_delay_seconds": 3.0, "alert_delay_seconds": 5.0, "barcode_stable_reads": 4,
                         "show_all_barcodes": True})
    assert (win.engine.capture_delay, win.engine.alert_delay, win.tracker.stable_reads) == (3.0, 5.0, 4)
    assert win.view._show_codes is True and win.worker._show_all is True   # every code drawn, every type read
    win._apply_settings({"white_balance": "auto"})
    assert cut_rig.camera.applied and cut_rig.camera.applied[-1].white_balance == "auto"


def test_show_every_barcode_from_the_last_session_reads_every_type(qapp, tmp_path, monkeypatch):
    asked = []
    real = board_reader.BoardReader.read

    def read(self, *args, show_all=False, **kwargs):
        asked.append(show_all)
        return real(self, *args, show_all=show_all, **kwargs)

    monkeypatch.setattr(board_reader.BoardReader, "read", read)
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="Cut product", panel_enabled=False),
                   show_all_barcodes=True)
    try:
        assert wait_until(lambda: asked) and all(asked) and rig.win.view._show_codes is True
    finally:
        rig.win.close()


def test_camera_warnings_are_visible_then_clear(cut_rig):
    cut_rig.camera.warnings = ["could not set Gamma"]
    assert wait_until(cut_rig.win.warn_label.isVisible)
    assert cut_rig.win.warn_label.text() == "⚠ 1 camera setting not applied"
    cut_rig.camera.warnings = []
    assert wait_until(lambda: not cut_rig.win.warn_label.isVisible())


def test_window_closes_cleanly_with_a_save_in_flight(qapp, tmp_path, monkeypatch):
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="C", panel_enabled=False))
    image, _ = cut_scene(SIX, size=SIZE)
    rig.show(image)
    rig.arm()
    assert wait_until(lambda: rig.win.engine._saving or rig.win.session_count > 0)
    rig.win.close()
    assert not rig.win.worker.isRunning()
    assert list(rig.captures.rglob("*_full.jpg")), "the capture being written was finished before exit"


def test_legacy_scan_area_moves_into_the_first_profile(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    settings = config.load_settings()
    settings["roi"] = [0.1, 0.2, 0.3, 0.4]
    win = MainWindow(StageCamera(), settings)
    try:
        assert win.roi == Roi(0.1, 0.2, 0.3, 0.4)
        assert (tmp_path / "profiles.json").exists()
    finally:
        win.close()


# ---------- SN list ----------

def write_list(path, sns):
    book = openpyxl.Workbook()
    book.active.append(["No", "Serial number"])
    for i, sn in enumerate(sns, start=1):
        book.active.append([i, int(sn)])          # as Excel stores a typed number
    book.save(path)
    return path


def import_list(rig, monkeypatch, sns, name="lot_7.xlsx"):
    path = write_list(rig.tmp_path / name, sns)
    monkeypatch.setattr(main_window_module.QFileDialog, "getOpenFileName", lambda *a, **kw: (str(path), ""))
    rig.win.sn_import_btn.click()
    return path


def test_a_board_outside_the_sn_list_holds_the_capture_until_capture_anyway(cut_rig, monkeypatch):
    win = cut_rig.win
    import_list(cut_rig, monkeypatch, SIX[:5])                  # board 6 is not on the list
    question = next(a for kind, a in cut_rig.boxes if kind == "question")
    assert "5 SNs found in sheet 'Sheet', column B" in question[2]
    assert win.sn_list.total == 5 and win.sn_list_progress.text().startswith("0 / 5 captured")
    assert (cut_rig.tmp_path / "sn_lists" / "Cut product.json").is_file()

    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: cut_rig.status() == "attention")
    assert wait_until(lambda: win.alert.isVisible())
    assert f"Board 6: SN {SIX[5]} is not in the SN list (lot_7.xlsx)" in win.alert_text.text()
    board6 = next(b for b in win._scene.boards if b.number == 6)
    assert board6.issues == ("not_in_list",) and board6.in_list is False
    pump(600)
    assert cut_rig.files() == [], "nothing is saved while a board is not on the list"

    FakeDialog.answers = [None]                                  # the operator looks, then cancels
    QTest.mouseClick(win.view, Qt.LeftButton, Qt.NoModifier, cut_rig.pos(*board6.center))
    assert FakeDialog.sn_lists[-1] is win.sn_list               # the entry dialog checks the list too

    win.alert_anyway_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    rows = report_rows(cut_rig)
    assert [r["In SN list"] for r in rows] == ["yes"] * 5 + ["no"]
    assert "is not in the SN list" in rows[5]["Problems"]
    listing = (cut_rig.captures / f"BATCH_{SIX[0]}" / f"BATCH_{SIX[0]}_attempt_1_boards.txt").read_text(encoding="utf-8")
    assert f"6\t{SIX[5]}\tread" in listing and listing.rstrip().endswith("\tno\tok")
    assert win.sn_list_progress.text() == "5 / 5 captured  ·  all captured"
    stored = sn_list.SnList.load(cut_rig.tmp_path / "sn_lists" / "Cut product.json")
    assert stored.done == 5 and stored.missing() == []


def test_boards_on_the_list_are_captured_and_counted(cut_rig, monkeypatch):
    win = cut_rig.win
    extra = ["12349590", "12349591"]
    import_list(cut_rig, monkeypatch, SIX + extra)
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    assert win.sn_list_progress.text() == "6 / 8 captured  ·  2 to go"
    assert win.sn_list_bar.value() == 6 and win.sn_list_bar.maximum() == 8
    shown = []

    class FakeMissing:
        def __init__(self, parent, listed):
            shown.append(listed.missing())

        def exec(self):
            return 0

    monkeypatch.setattr(main_window_module, "MissingDialog", FakeMissing)
    win.sn_missing_btn.click()
    assert shown == [extra]


def test_re_importing_keeps_what_was_captured(cut_rig, monkeypatch):
    win = cut_rig.win
    import_list(cut_rig, monkeypatch, SIX[:3])
    win.sn_list.mark_captured(SIX[:2])
    import_list(cut_rig, monkeypatch, SIX[1:4], name="lot_7_v2.xlsx")
    question = [a for kind, a in cut_rig.boxes if kind == "question"][-1]
    assert "This replaces lot_7.xlsx (2 / 3 captured)" in question[2]
    assert win.sn_list.name == "lot_7_v2.xlsx" and win.sn_list.missing() == SIX[2:4]


def test_each_product_has_its_own_sn_list(cut_rig, monkeypatch):
    win = cut_rig.win
    import_list(cut_rig, monkeypatch, SIX)
    win.profiles.put(Profile(name="Other product", panel_enabled=False))
    win._fill_profile_combo()
    win._profile_chosen(win.profile_combo.findText("Other product"))
    assert win.sn_list is None and win.sn_list_progress.text() == "none - every SN is accepted"
    assert not win.sn_clear_btn.isVisible()
    win._profile_chosen(win.profile_combo.findText("Cut product"))
    assert win.sn_list is not None and win.sn_list.total == 6


def test_clearing_the_list_stops_the_check(cut_rig, monkeypatch):
    win = cut_rig.win
    import_list(cut_rig, monkeypatch, SIX[:1])
    QUESTION["answer"] = QMessageBox.No
    win.sn_clear_btn.click()
    assert win.sn_list is not None
    QUESTION["answer"] = QMessageBox.Yes
    win.sn_clear_btn.click()
    assert win.sn_list is None and not (cut_rig.tmp_path / "sn_lists" / "Cut product.json").exists()
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)


def test_a_file_without_sns_is_refused_with_the_reason(cut_rig, monkeypatch):
    path = cut_rig.tmp_path / "wrong.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["SN"])
    book.active.append(["CB000001"])
    book.save(path)
    monkeypatch.setattr(main_window_module.QFileDialog, "getOpenFileName", lambda *a, **kw: (str(path), ""))
    cut_rig.win.sn_import_btn.click()
    assert cut_rig.win.sn_list is None
    critical = [a for kind, a in cut_rig.boxes if kind == "critical"]
    assert critical and "right product" in critical[-1][2]


def test_declining_the_import_changes_nothing(cut_rig, monkeypatch):
    QUESTION["answer"] = QMessageBox.No
    import_list(cut_rig, monkeypatch, SIX)
    assert cut_rig.win.sn_list is None and not (cut_rig.tmp_path / "sn_lists").exists()


def test_a_typed_single_board_outside_the_list_asks_first(cut_rig, monkeypatch):
    win = cut_rig.win
    import_list(cut_rig, monkeypatch, SIX)
    cut_rig.arm()
    QUESTION["answer"] = QMessageBox.No
    win.manual_entry.setText("12349599")
    win.capture_btn.click()
    pump(500)
    assert win.session_count == 0 and win.manual_entry.text() == "12349599"
    QUESTION["answer"] = QMessageBox.Yes
    win.capture_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    assert report_rows(cut_rig)[0]["In SN list"] == "no"


# ---------- image quality ----------

def capture_good_boards(rig):
    image, truth = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    rig.show(image)
    rig.arm()
    assert wait_until(lambda: rig.win.session_count == 1)
    forget_captured(rig)
    return image, truth


def forget_captured(rig):
    """The boards captured so far are new ones again: for tests that are not about duplicates."""
    rig.win.sn_history._seen.clear()


def take_away(rig):
    rig.show(None)
    assert wait_until(lambda: not rig.win._scene.boards)
    pump(800)


def blur_board(image, t, sigma=0.6):
    """`image` with one board (from cut_scene's truth) slightly out of focus."""
    out = image.copy()
    (cx, cy), (w, h) = t["center"], t["size"]
    x0, y0, x1, y1 = int(cx - w / 2) - 20, int(cy - h / 2) - 20, int(cx + w / 2) + 20, int(cy + h / 2) + 20
    out[y0:y1, x0:x1] = cv2.GaussianBlur(image[y0:y1, x0:x1], (0, 0), sigma)
    return out


def test_good_captures_teach_the_products_normal_picture(cut_rig):
    assert cut_rig.win.profile.quality_ref is None
    capture_good_boards(cut_rig)
    ref = cut_rig.win.profile.quality_ref
    assert ref["samples"] == 6 and quality.ready(ref)
    assert ProfileStore.load(cut_rig.tmp_path / "profiles.json").get("Cut product").quality_ref["samples"] == 6
    rows = report_rows(cut_rig)
    assert {r["Quality"] for r in rows} == {"ok"}
    assert all(float(r["Sharpness"]) > 0 and 50 < float(r["Brightness"]) < 120 for r in rows)


def test_a_blurred_board_holds_the_capture_and_raises_the_alert(cut_rig):
    win = cut_rig.win
    image, truth = capture_good_boards(cut_rig)
    take_away(cut_rig)
    cut_rig.show(blur_board(image, truth[1]))
    assert wait_until(lambda: cut_rig.status() == "attention")
    assert wait_until(lambda: win.alert.isVisible())
    assert "Board 2: image blurred" in win.alert_text.text()
    assert [b.issues for b in win._scene.boards] == [(), ("blurred",)] + [()] * 4
    pump(500)
    assert win.session_count == 1, "a blurred board is not saved automatically"

    win.alert_anyway_btn.click()
    assert wait_until(lambda: win.session_count == 2)
    rows = report_rows(cut_rig)[6:]
    assert [r["Quality"] for r in rows] == ["ok", "blurred", "ok", "ok", "ok", "ok"]
    assert "image blurred" in rows[1]["Problems"]
    assert win.profile.quality_ref["samples"] == 11, "the blurred board does not teach the reference"


def test_a_dark_picture_holds_the_capture(cut_rig):
    win = cut_rig.win
    image, _ = capture_good_boards(cut_rig)
    take_away(cut_rig)
    cut_rig.show(np.clip(image.astype(np.float32) * 0.5, 0, 255).astype(np.uint8))
    assert wait_until(lambda: cut_rig.status() == "attention")
    assert wait_until(lambda: "image too dark" in win.alert_text.text())
    assert all("too_dark" in b.issues for b in win._scene.boards)
    assert win.session_count == 1


def test_the_old_quality_switch_off_now_means_ignore(cut_rig):
    win = cut_rig.win
    image, truth = capture_good_boards(cut_rig)
    win.settings["quality_check"] = False           # saved by a version before Settings -> Alerts
    take_away(cut_rig)
    cut_rig.show(blur_board(image, truth[1]))
    assert wait_until(lambda: win.session_count == 2)
    row = report_rows(cut_rig)[7]
    assert (row["Quality"], row["Trigger"]) == ("blurred", "automatic (ignored: Image blurred)")
    assert row["Problems"] == f"Board 2: {quality.MESSAGES['blurred']} (ignored)"


# ---------- what to do about each problem (Settings -> Alerts) ----------

def test_a_blur_set_to_ignore_is_captured_and_still_recorded(cut_rig):
    win = cut_rig.win
    image, truth = capture_good_boards(cut_rig)
    win._apply_settings({"alert_modes": {"blurred": alerts.IGNORE}})
    take_away(cut_rig)
    cut_rig.show(blur_board(image, truth[1]))
    assert wait_until(lambda: win.session_count == 2)
    assert not win.alert.isVisible() and ("beep", ()) not in cut_rig.boxes
    rows = report_rows(cut_rig)[6:]
    assert [r["Quality"] for r in rows] == ["ok", "blurred", "ok", "ok", "ok", "ok"]
    assert rows[1]["Problems"] == f"Board 2: {quality.MESSAGES['blurred']} (ignored)"
    assert {r["Trigger"] for r in rows} == {"automatic (ignored: Image blurred)"}
    log = (cut_rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")
    assert "Problems set to Ignore (Settings -> Alerts): Board 2: image blurred" in log
    assert win.profile.quality_ref["samples"] == 11, "the blurred board does not teach the reference"
    assert config.load_settings()["alert_modes"] == {"blurred": "ignore"}


def test_a_blur_set_to_hold_silently_holds_without_banner_or_beep(cut_rig):
    win = cut_rig.win
    image, truth = capture_good_boards(cut_rig)
    win._apply_settings({"alert_modes": {"blurred": alerts.HOLD}})
    take_away(cut_rig)
    cut_rig.show(blur_board(image, truth[1]))
    assert wait_until(lambda: cut_rig.status() == "attention")
    pump(800)                                          # well past the alert delay
    assert not win.alert.isVisible() and ("beep", ()) not in cut_rig.boxes
    assert win.session_count == 1, "the capture is still held"
    board2 = next(b for b in win._scene.boards if b.number == 2)
    assert board2.issues == ("blurred",) and board_colour(board2) == "err"
    assert "image blurred" in win.detail_label.text()

    win.anyway_btn.click()
    assert wait_until(lambda: win.session_count == 2)
    row = report_rows(cut_rig)[7]
    assert (row["Problems"], row["Trigger"]) == (f"Board 2: {quality.MESSAGES['blurred']}",
                                                 "capture anyway (operator)")


def test_an_unread_sn_set_to_ignore_is_captured_as_not_read_once(cut_rig):
    win = cut_rig.win
    win._apply_settings({"alert_modes": {"sn_not_read": alerts.IGNORE}})
    image, _ = cut_scene(SIX, size=SIZE, unreadable=(SIX[2],), angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    board3 = next(b for b in win._scene.boards if b.number == 3)
    assert board3.sn is None and not board3.needs_operator and board_colour(board3) == "warn"
    assert not win.alert.isVisible() and ("beep", ()) not in cut_rig.boxes
    assert (cut_rig.captures / f"BATCH_{SIX[0]}" / f"BATCH_{SIX[0]}_attempt_1_03_NOT_READ.jpg").exists()
    row = report_rows(cut_rig)[2]
    assert (row["SN"], row["SN source"], row["Trigger"]) == ("", "not read", "automatic (ignored: SN not read)")
    assert row["Problems"] == "Board 3: SN not read - click it to enter (ignored)"
    pump(1000)
    assert win.session_count == 1, "the same boards are not captured again"


def test_boards_not_in_the_list_set_to_ignore_are_captured_without_asking(cut_rig, monkeypatch):
    win = cut_rig.win
    import_list(cut_rig, monkeypatch, SIX[:5])
    win._apply_settings({"alert_modes": {"not_in_list": alerts.IGNORE}})
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    rows = report_rows(cut_rig)
    assert [r["In SN list"] for r in rows] == ["yes"] * 5 + ["no"]
    assert rows[5]["Problems"] == f"Board 6: SN {SIX[5]} is not in the SN list (lot_7.xlsx) (ignored)"

    take_away(cut_rig)                                 # a typed single board is not asked about either
    asked = len([box for box in cut_rig.boxes if box[0] == "question"])
    win.manual_entry.setText("12349599")
    win.capture_btn.click()
    assert wait_until(lambda: win.session_count == 2)
    assert len([box for box in cut_rig.boxes if box[0] == "question"]) == asked
    assert report_rows(cut_rig)[-1]["In SN list"] == "no"


def test_angled_boards_are_not_judged_blurred_against_straight_ones(cut_rig):
    capture_good_boards(cut_rig)            # the normal picture is learned from straight boards
    assert quality.ready(cut_rig.win.profile.quality_ref)
    take_away(cut_rig)
    image, _ = angled_boards()
    cut_rig.show(image)
    assert wait_until(lambda: cut_rig.win.session_count == 2)
    assert [(r["SN"], r["Quality"]) for r in report_rows(cut_rig)[6:]] == [(sn, "ok") for sn in SIX]


def test_the_focus_meter_shows_while_zoomed_in(cut_rig):
    win = cut_rig.win
    image, truth = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    assert wait_until(lambda: len([b for b in win._scene.boards if b.sn]) == 6)
    assert win.view._focus_text == ""                      # not zoomed: no meter
    centre = cut_rig.pos(*truth[0]["center"])
    win.view.zoom_by(3.0, (centre.x(), centre.y()))
    assert wait_until(lambda: "learning normal, 0/5" in win.view._focus_text)

    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    assert wait_until(lambda: "% of normal" in win.view._focus_text)
    percent = float(win.view._focus_text.split()[1].rstrip("%"))
    assert 80 < percent < 120


# ---------- Picture edit: how the pictures are saved ----------

def press_key(rig, key):
    rig.win.activateWindow()
    rig.win.find_entry.setFocus()
    QTest.keyClick(rig.win.find_entry, key)


def colour_spread(buffer):
    """How colourful the live view is: 0 = grey."""
    return float(np.abs(buffer[..., 0].astype(int) - buffer[..., 2].astype(int)).mean())


def read_image(path):
    return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)


def test_picture_edit_shows_the_picture_as_saved_and_nothing_is_captured_meanwhile(cut_rig):
    from picture import PictureLook
    win = cut_rig.win
    assert win.picture_btn.text() == "Picture edit   (F4)" and not win.picture_look.active
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    assert wait_until(lambda: len(win._scene.boards) == 6)
    pump(300)
    camera_mean, camera_colour = float(win.view._buffer.mean()), colour_spread(win.view._buffer)
    assert camera_colour > 2

    press_key(cut_rig, Qt.Key_F4)
    assert win._edit_kind == "picture" and win.side_stack.currentIndex() == 2
    assert win.picture_btn.text() == "✓  Done   (F4)"
    assert not win.start_btn.isEnabled() and not win.edit_btn.isEnabled()
    assert wait_until(lambda: win.pill.text().endswith("PICTURE EDIT"))
    assert wait_until(lambda: not win._scene.boards and not win.view._detections), "no outlines over the picture"
    win.engine.start()                                        # even armed, nothing is captured while editing
    pump(1200)
    assert cut_rig.files() == [] and win.session_count == 0
    assert not win._scene.boards and not win.view._detections, "nothing is read while editing"
    press_key(cut_rig, Qt.Key_F3)                             # Barcode edit cannot start on top of it
    assert win._edit_kind == "picture"

    win.picture_panel.sliders["saturation"].setValue(0)       # the live view follows: grey
    assert wait_until(lambda: colour_spread(win.view._buffer) < 0.8)
    win.picture_panel.original_btn.pressed.emit()             # hold: the camera's picture
    assert wait_until(lambda: colour_spread(win.view._buffer) > camera_colour * 0.8)
    win.picture_panel.original_btn.released.emit()
    assert wait_until(lambda: colour_spread(win.view._buffer) < 0.8)

    press_key(cut_rig, Qt.Key_Escape)                         # Cancel: nothing changes
    assert win._edit_kind is None and win.side_stack.currentIndex() == 0
    assert win.picture_look == PictureLook() and config.load_settings()["picture"] == {}
    assert wait_until(lambda: colour_spread(win.view._buffer) > camera_colour * 0.8)
    assert abs(float(win.view._buffer.mean()) - camera_mean) < 3
    assert wait_until(lambda: win.session_count == 1), "reading and capturing carry on afterwards"
    assert not any("original" in p.name for p in cut_rig.files())


def test_done_saves_the_settings_and_every_capture_then_keeps_the_original_too(cut_rig, caplog):
    from picture import PictureLook
    caplog.set_level(logging.INFO, logger="barcode")
    win = cut_rig.win
    win.picture_btn.click()                                   # F4
    assert win.picture_panel.look() == PictureLook()
    win.picture_panel.sliders["brightness"].setValue(-40)
    win.picture_panel.sliders["sharpen"].setValue(10)        # 1.0
    win.picture_panel.done_btn.click()
    assert win._edit_kind is None and win.picture_look == PictureLook(brightness=-40, sharpen=1.0)
    assert config.load_settings()["picture"] == {"brightness": -40, "sharpen": 1.0}
    assert win.picture_btn.text() == "Picture edit: ON   (F4)"
    assert "brightness -40, sharpen 1" in win.picture_btn.toolTip()
    log = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("barcode"))
    assert "Picture edit: the pictures are saved with brightness -40, sharpen 1" in log

    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    batch = cut_rig.captures / f"BATCH_{SIX[0]}"
    full = read_image(batch / f"BATCH_{SIX[0]}_attempt_1_full.jpg")
    original = read_image(batch / f"BATCH_{SIX[0]}_attempt_1_original.jpg")
    assert abs(float(original.mean()) - float(image.mean())) < 3                 # the camera's picture
    assert abs(float(full.mean()) - (float(image.mean()) - 40)) < 6              # through the settings
    crop = read_image(cut_rig.captures / SIX[0] / f"{SIX[0]}_attempt_1.jpg")
    assert float(crop.mean()) < float(original.mean()) - 20                       # the crops too
    assert "Picture: brightness -40, sharpen 1 (the camera's picture is kept as ..._original)" in \
        (batch / "log.txt").read_text(encoding="utf-8")

    # a later session starts with the same settings
    win2_settings = config.load_settings()
    assert PictureLook.from_dict(win2_settings["picture"]) == win.picture_look


def test_picture_edit_cannot_start_during_barcode_edit(cut_rig):
    win = cut_rig.win
    win.edit_btn.click()                                      # Barcode edit
    assert win._edit_kind == "barcode" and not win.picture_btn.isEnabled()
    press_key(cut_rig, Qt.Key_F4)
    assert win._edit_kind == "barcode" and win.side_stack.currentIndex() == 1
    win.edit_btn.click()
    assert win._edit_kind is None and win.picture_btn.isEnabled()


def test_the_picture_edit_panel_fits_the_sidebar(cut_rig):
    win = cut_rig.win
    win.picture_btn.click()
    pump(100)
    viewport = win.side_stack.currentWidget().viewport()
    assert win.picture_panel.minimumSizeHint().width() <= viewport.width()       # nothing cut off at the side
    win.picture_panel.cancel_btn.click()
    assert win._edit_kind is None


# ---------- auto detect off: one capture per CAPTURE press ----------

@pytest.fixture
def manual_rig(qapp, tmp_path, monkeypatch):
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="Cut product", panel_enabled=False), auto_detect=False)
    yield rig
    rig.win.close()


def press_f2(rig):
    rig.win.activateWindow()
    rig.win.find_entry.setFocus()
    QTest.keyClick(rig.win.find_entry, Qt.Key_F2)


def idle(win):
    """Auto detect off and no CAPTURE under way: nothing read, nothing drawn."""
    return (win.pill.text().endswith("READY") and not win.engine.shot and not win._scene.boards
            and not win.view._detections)


def log_text(caplog):
    return "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("barcode"))


def test_with_auto_detect_off_the_boards_are_read_and_captured_only_when_capture_is_pressed(manual_rig, caplog):
    caplog.set_level(logging.INFO, logger="barcode")
    win = manual_rig.win
    assert win.start_btn.text() == "◉  CAPTURE   (F2)" and not win.engine.auto
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    manual_rig.show(image)
    pump(1200)
    assert idle(win), "boards in view are not read before CAPTURE is pressed"
    assert "scans/s" not in win.live_chip.text() and "Press CAPTURE (F2)" in win.detail_label.text()
    assert manual_rig.files() == []

    press_f2(manual_rig)
    assert win.engine.shot or win.session_count == 1
    assert wait_until(lambda: win.session_count == 1)
    assert (manual_rig.captures / SIX[0] / f"{SIX[0]}_attempt_1.jpg").exists()
    assert "Capture: CAPTURE button (every board read); 6 boards" in log_text(caplog)
    assert report_rows(manual_rig)[0]["Trigger"] == "CAPTURE button (every board read)"

    # the result is shown for a moment, then reading stops and the outlines go
    assert wait_until(lambda: idle(win))
    pump(1000)
    assert win.session_count == 1 and idle(win), "one press, one capture"

    # the same boards, still in view, are read again by the next press: they are duplicates now
    win.start_btn.click()
    assert wait_until(lambda: manual_rig.status() == "attention")
    assert win.session_count == 1
    win.anyway_btn.click()
    assert wait_until(lambda: win.session_count == 2)
    assert (manual_rig.captures / SIX[0] / f"{SIX[0]}_attempt_2.jpg").exists()


def test_capture_holds_on_a_board_without_sn_and_the_sn_can_be_typed(manual_rig):
    win = manual_rig.win
    image, _ = cut_scene(SIX, size=SIZE, unreadable=(SIX[2],), angles=[0] * 6)
    manual_rig.show(image)
    win.start_btn.click()
    assert wait_until(lambda: win.alert.isVisible())
    assert "Board 3: SN not read" in win.alert_text.text()
    assert win.start_btn.text() == "■  CANCEL   (F2)"
    pump(800)
    assert manual_rig.files() == [], "the press waits for every SN, as auto detect does"

    board3 = next(b for b in win._scene.boards if b.number == 3)
    FakeDialog.answers = [SIX[2]]
    QTest.mouseClick(win.view, Qt.LeftButton, Qt.NoModifier, manual_rig.pos(*board3.center))
    assert wait_until(lambda: win.session_count == 1)
    assert (manual_rig.captures / SIX[2] / f"{SIX[2]}_attempt_1.jpg").exists()
    assert not win.alert.isVisible() and win.start_btn.text() == "◉  CAPTURE   (F2)"
    assert wait_until(lambda: idle(win))


def test_capture_anyway_saves_what_the_press_found(manual_rig):
    win = manual_rig.win
    image, _ = cut_scene(SIX, size=SIZE, unreadable=(SIX[1],), angles=[0] * 6)
    manual_rig.show(image)
    win.start_btn.click()
    assert wait_until(lambda: win.alert.isVisible())
    win.alert_anyway_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    batch = manual_rig.captures / f"BATCH_{SIX[0]}"
    assert (batch / f"BATCH_{SIX[0]}_attempt_1_02_NOT_READ.jpg").exists()
    assert not win.engine.shot and wait_until(lambda: idle(win))
    pump(800)
    assert win.session_count == 1


def test_pressing_again_cancels_and_an_empty_view_says_nothing_was_captured(manual_rig, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="barcode")
    monkeypatch.setattr(capture_engine, "SHOT_GIVE_UP_SECONDS", 1.0)
    win = manual_rig.win
    image, _ = cut_scene(SIX, size=SIZE, unreadable=(SIX[1],), angles=[0] * 6)
    manual_rig.show(image)
    win.start_btn.click()
    assert wait_until(lambda: win.alert.isVisible())
    win.start_btn.click()                                   # CANCEL
    assert win.start_btn.text() == "◉  CAPTURE   (F2)"
    assert wait_until(lambda: idle(win) and not win.alert.isVisible())
    pump(600)
    assert manual_rig.files() == [] and "CAPTURE cancelled" in log_text(caplog)

    manual_rig.show(None)                                   # nothing on the table
    win.start_btn.click()
    assert wait_until(lambda: win.pill.text().endswith("NOTHING CAPTURED"))
    assert "no board found in view" in win.detail_label.text()
    assert win.start_btn.text() == "◉  CAPTURE   (F2)" and not win.engine.shot
    assert "CAPTURE: Nothing captured: no board found in view" in log_text(caplog)
    assert wait_until(lambda: idle(win), timeout=capture_engine.FLASH_SECONDS * 2 + 3)
    assert manual_rig.files() == [] and win.session_count == 0


def test_auto_detect_is_switched_in_settings_without_a_restart(cut_rig):
    win = cut_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    assert wait_until(lambda: len(win._scene.boards) == 6)  # auto detect reads even before START

    win._apply_settings({"auto_detect": False})
    assert win.start_btn.text() == "◉  CAPTURE   (F2)" and config.load_settings()["auto_detect"] is False
    assert wait_until(lambda: idle(win))
    pump(800)
    assert idle(win) and cut_rig.files() == []

    win._apply_settings({"auto_detect": True})
    assert win.start_btn.text() == "▶  START   (F2)"
    assert wait_until(lambda: len(win._scene.boards) == 6)
    pump(600)
    assert cut_rig.files() == [], "back to auto detect, still waiting for START"
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)


def test_profiles_lists_only_the_codes_read_in_the_last_few_seconds():
    from types import SimpleNamespace
    limit = main_window_module.CODES_IN_VIEW_SECONDS
    holder = SimpleNamespace(_recent_codes={("OLD-1", "QRCode"): 0.0, ("NEW-2", "DataMatrix"): 5.0,
                                            ("NEW-1", "Code128"): limit + 1.0})
    assert MainWindow._codes_in_view(holder, now=limit + 2.0) == [("NEW-1", "Code128"), ("NEW-2", "DataMatrix")]
    assert holder._recent_codes == {("NEW-2", "DataMatrix"): 5.0, ("NEW-1", "Code128"): limit + 1.0}


# ---------- the bottom camera (under the glass) ----------

@pytest.fixture
def both_rig(qapp, tmp_path, monkeypatch):
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="Both sides", panel_enabled=False, capture_bottom=True),
                   bottom=True, extra_profiles=[Profile(name="Top only", panel_enabled=False)])
    assert wait_until(lambda: rig.win._bottom_have_frame), "the bottom camera's view never got a frame"
    yield rig
    rig.win.close()


def test_a_product_without_the_bottom_never_opens_the_bottom_camera(qapp, tmp_path, monkeypatch):
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="Top only", panel_enabled=False), bottom=True)
    try:
        pump(400)
        win = rig.win
        assert rig.under.opened == 0 and not win.stage.dual and win.bottom_view.isHidden()
        assert win.view.geometry() == win.stage.rect() and win.view._caption == ""    # just as before
    finally:
        rig.win.close()


def test_the_bottom_camera_shows_small_in_the_corner_and_a_click_swaps(both_rig):
    win, stage = both_rig.win, both_rig.win.stage
    assert both_rig.under.opened == 1 and stage.dual and not win.bottom_view.isHidden()
    assert win.view._caption == "TOP" and win.bottom_view._caption == "BOTTOM"
    assert win.view._scan_area_hint and not win.bottom_view._scan_area_hint     # only the top has a scan area
    assert win.bottom_view.frame_size == (2048, 1536)                     # its own resolution
    inset = win.bottom_view.geometry()
    assert abs(inset.width() - stage.width() * 0.28) <= 2 and inset.right() < stage.width() <= inset.right() + 14
    assert abs(inset.height() - inset.width() * 1536 / 2048) <= 2        # the bottom picture's shape
    assert win.view.geometry() == stage.rect()

    win.view.zoom_in()
    assert win.zoom_label.text() != "100%"
    QTest.mouseClick(win.bottom_view, Qt.LeftButton, pos=QPoint(20, 20))
    assert stage.bottom_big and win.bottom_view.geometry() == stage.rect()
    assert win.view.width() < stage.width() / 3 and win.view.zoom == 1.0   # the top: small, whole frame
    assert win.zoom_label.text() == "100%"                                 # the label follows the big view
    win.zoom_in_btn.click()
    assert win.bottom_view.zoom > 1.0 and win.view.zoom == 1.0

    QTest.mouseClick(win.view, Qt.LeftButton, pos=QPoint(20, 20))         # the small top view: swaps back
    assert not stage.bottom_big and win.view.geometry() == stage.rect() and win.bottom_view.zoom == 1.0


def test_choosing_a_product_opens_or_closes_the_bottom_camera(both_rig):
    win = both_rig.win
    win._profile_chosen(win.profile_combo.findText("Top only"))           # as the operator picks it
    assert both_rig.under.closed == 1 and not both_rig.under.connected
    assert not win.stage.dual and win.bottom_view.isHidden() and win.view._caption == ""
    win._profile_chosen(win.profile_combo.findText("Both sides"))
    assert wait_until(lambda: both_rig.under.connected) and both_rig.under.opened == 2
    assert win.stage.dual


def test_barcode_edit_brings_the_top_camera_back_big(both_rig):
    win = both_rig.win
    win.stage.swap()
    assert win.stage.bottom_big
    win.edit_btn.click()
    assert win._edit_kind == "barcode" and not win.stage.bottom_big
    win.edit_btn.click()


def test_an_unplugged_bottom_camera_says_so_in_its_view(both_rig):
    both_rig.under.unplug("Camera stopped responding (unplugged, or the USB link dropped)")
    assert wait_until(lambda: both_rig.win.bottom_view._offline is not None)
    assert both_rig.win.bottom_view._offline == ("NO SIGNAL", "Camera stopped responding (unplugged, or the USB "
                                                              "link dropped)")


def test_a_capture_saves_the_bottom_picture_taken_with_the_top_one(both_rig, caplog):
    caplog.set_level(logging.INFO, logger="barcode")
    win = both_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    batch = both_rig.captures / f"BATCH_{SIX[0]}"
    bottom = read_image(batch / f"BATCH_{SIX[0]}_attempt_1_bottom.jpg")
    assert bottom.shape[:2] == (1536, 2048)                                 # the bottom camera's own picture
    assert not (batch / f"BATCH_{SIX[0]}_attempt_1_bottom_original.jpg").exists()
    log = (batch / "log.txt").read_text(encoding="utf-8")
    assert "Bottom camera: Demo bottom camera (synthetic)" in log and "Bottom pixel format: BGR8" in log
    taken = next(line for line in log.splitlines() if "Bottom taken:" in line)
    assert abs(float(taken.split(":", 1)[1].split()[0])) < 0.5             # together with the top picture
    assert f"Bottom image: BATCH_{SIX[0]}_attempt_1_bottom.jpg (2048x1536)" in log
    assert "Bottom crops: not made - the bottom camera is not calibrated" in log
    assert win.bottom_view._scene is None                                   # no outlines without a calibration
    assert {r["Bottom full image"] for r in report_rows(both_rig)} == {f"BATCH_{SIX[0]}/BATCH_{SIX[0]}_attempt_1_bottom.jpg"}
    # the board folders are as before (per-board bottoms come with the calibration)
    assert sorted(p.name for p in (both_rig.captures / SIX[0]).iterdir()) == [f"{SIX[0]}_attempt_1.jpg", "log.txt"]


def test_a_missing_bottom_camera_holds_the_capture_until_capture_anyway_saves_the_top(both_rig, caplog):
    caplog.set_level(logging.INFO, logger="barcode")
    win = both_rig.win
    both_rig.under.unplug("Camera stopped responding (unplugged, or the USB link dropped)")
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    both_rig.arm()
    assert wait_until(lambda: win.alert.isVisible())
    assert "Bottom camera not ready: Camera stopped responding" in win.alert_text.text()
    assert ("beep", ()) in both_rig.boxes
    pump(600)
    assert both_rig.files() == [], "nothing is saved while the bottom camera is missing"

    win.alert_anyway_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    batch = both_rig.captures / f"BATCH_{SIX[0]}"
    assert (batch / f"BATCH_{SIX[0]}_attempt_1_full.jpg").exists()
    assert not any("bottom" in p.name for p in both_rig.files())
    log = (batch / "log.txt").read_text(encoding="utf-8")
    assert "Bottom: not captured (Bottom camera not ready: Camera stopped responding" in log
    rows = report_rows(both_rig)
    assert {r["Bottom full image"] for r in rows} == {""}
    assert all("Bottom camera not ready" in r["Problems"] for r in rows)


def test_the_bottom_camera_coming_back_lets_the_held_boards_go(both_rig):
    win = both_rig.win
    both_rig.under.unplug("unplugged")
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    both_rig.arm()
    assert wait_until(lambda: win.alert.isVisible())
    both_rig.under.open()                                                    # plugged back in
    assert wait_until(lambda: win.session_count == 1)
    assert (both_rig.captures / f"BATCH_{SIX[0]}" / f"BATCH_{SIX[0]}_attempt_1_bottom.jpg").exists()


def test_bottom_camera_set_to_ignore_captures_the_top_only_and_says_so(both_rig):
    win = both_rig.win
    win._apply_settings({"alert_modes": {"bottom_not_ready": alerts.IGNORE}})
    both_rig.under.unplug("unplugged")
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    assert not any("bottom" in p.name for p in both_rig.files())
    rows = report_rows(both_rig)
    assert {r["Trigger"] for r in rows} == {"automatic (ignored: Bottom camera not ready)"}
    assert "Bottom: not captured (Bottom camera not ready: unplugged)" in \
        (both_rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")


def test_a_product_without_the_bottom_is_never_held_by_the_bottom_camera(cut_rig):
    win = cut_rig.win
    assert not win.bottom_camera.connected                       # the real camera class, never opened
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    assert not any("bottom" in p.name.lower() for p in cut_rig.files())
    assert "Bottom" not in (cut_rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")


def test_the_bottom_camera_going_holds_the_boards_at_the_next_tick_not_the_next_scan(both_rig):
    # so a countdown that ends just after the bottom camera went cannot fire without it
    win = both_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    assert win.engine.scene.complete
    both_rig.under.unplug("unplugged")
    win._tick()                                   # no event processed in between: no new scan has come
    assert not win.engine.scene.complete
    assert "Bottom camera not ready: unplugged" in win.engine.scene.problems


def calibrate(rig):
    win = rig.win
    win._apply_settings({"bottom_camera": {**win.bottom_settings, "calibration": rig.under.calibration().to_dict()}})


def test_with_a_calibration_each_board_gets_its_bottom_and_the_bottom_view_shows_the_boards(both_rig):
    import bottom_calibration as bc
    win = both_rig.win
    calibrate(both_rig)
    assert config.load_settings()["bottom_camera"]["calibration"]["made"] == "demo"     # stored
    image, truth = cut_scene(SIX, size=SIZE, angles=[0, 5, -5, 10, 0, -10])
    both_rig.show(image)
    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    for sn in SIX:
        bottom = read_image(both_rig.captures / sn / f"{sn}_attempt_1_bottom.jpg")
        assert bottom is not None and bottom.shape[0] > bottom.shape[1]       # upright, like the top crop
    log = (both_rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")
    assert "Bottom crops: calibrated demo: 5 places, error 0.0 px" in log
    assert [r["Bottom image"] for r in report_rows(both_rig)] == [f"{sn}/{sn}_attempt_1_bottom.jpg" for sn in SIX]

    shown = {b.sn: b for b in win.bottom_view._scene.boards}
    assert set(shown) == set(SIX) and win.bottom_view._scene.panel is None
    for t in truth:
        where = bc.to_bottom(both_rig.under.mapping(), [t["center"]])[0]
        assert np.hypot(*(np.array(shown[t["sn"]].box.center) - where)) < 12    # on the board in the bottom picture


def like_the_top(win):
    """The operator flips the bottom view so that it looks like the top view (it is a mirror image)."""
    win.stage.set_bottom_big(True)
    win.turn_btns[2].click()                                     # flip left - right
    win.stage.set_bottom_big(False)


def test_without_a_calibration_the_bottom_boards_are_matched_once_the_view_looks_like_the_top(both_rig):
    import bottom_calibration as bc
    win = both_rig.win
    image, truth = cut_scene(SIX, size=SIZE, angles=[0, 5, -5, 10, 0, -10])
    both_rig.show(image)
    assert wait_until(lambda: "NOT MATCHED" in win.bottom_view._caption)
    assert "rotate / flip the bottom view until it looks like the top view" in win.bottom_view.toolTip()
    like_the_top(win)
    assert config.load_settings()["bottom_camera"]["flip"] is True and not win.top_pictures.orientation.active
    assert wait_until(lambda: win.bottom_view._caption == "BOTTOM · 6 of 6 matched"
                      and all(b.sn for b in win.bottom_view._scene.boards)), win.bottom_view._caption

    view = win.bottom_pictures.orientation.matrix((2048, 1536)) @ both_rig.under.mapping()
    shown = {b.sn: b for b in win.bottom_view._scene.boards}
    for t in truth:                                               # each SN on its own board
        assert np.hypot(*(np.array(shown[t["sn"]].box.center) - bc.to_bottom(view, [t["center"]])[0])) < 12

    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    under = both_rig.under.latest().data
    for t in truth:
        sn = t["sn"]
        bottom = read_image(both_rig.captures / sn / f"{sn}_attempt_1_bottom.jpg")
        board = next(b for b in win._scene.boards if b.sn == sn)
        expected = bc.crop_bottom(under, both_rig.under.mapping(), board.box)      # the true place, print readable
        assert np.abs(np.subtract(bottom.shape[:2], expected.shape[:2])).max() < 12
        expected = cv2.resize(expected, (bottom.shape[1], bottom.shape[0]))
        assert float(np.mean(cv2.absdiff(bottom, expected))) < 8
    log = (both_rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")
    assert "Bottom crops: matched with the top by the boards' places: 6 of 6 outlines found" in log
    assert "Bottom rotate / flip: flipped left-right" in log
    whole = read_image(both_rig.captures / f"BATCH_{SIX[0]}" / f"BATCH_{SIX[0]}_attempt_1_bottom.jpg")
    assert float(np.mean(cv2.absdiff(whole, cv2.flip(under, 1)))) < 5             # saved as it is shown


def test_a_bottom_that_cannot_be_matched_is_not_saved_under_any_sn(both_rig, monkeypatch):
    win = both_rig.win
    like_the_top(win)
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    assert wait_until(lambda: "6 of 6" in win.bottom_view._caption)
    other, _ = cut_scene(SIX[:2], size=SIZE, angles=[0] * 2)
    made = both_rig.under.latest
    monkeypatch.setattr(both_rig.under, "latest", lambda: Frame(cv2.resize(other, (2048, 1536)), BGR,
                                                                frame_id=made().frame_id, timestamp=time.time()))
    assert wait_until(lambda: "NOT MATCHED" in win.bottom_view._caption) and win.bottom_view._scene is None
    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    assert not list((both_rig.captures / SIX[0]).glob("*_bottom.jpg"))
    assert "Bottom crops: not made - " in (both_rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")


def test_turning_the_views_keeps_the_calibration(both_rig):
    import bottom_calibration as bc
    win = both_rig.win
    calibrate(both_rig)
    image, truth = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    win.turn_btns[1].click()                                      # the top: 90 degrees right
    like_the_top(win)
    top, bottom = win.top_pictures.orientation, win.bottom_pictures.orientation
    assert wait_until(lambda: win.view.frame_size == (SIZE[1], SIZE[0]) and win.bottom_view._scene is not None
                      and len(win.bottom_view._scene.boards) == 6 and all(b.sn for b in win.bottom_view._scene.boards))
    shown = {b.sn: b for b in win.bottom_view._scene.boards}
    seen = {b.sn: b for b in win._scene.boards}
    for t in truth:
        middle = (*t["center"], 1)
        assert np.hypot(*(np.array(seen[t["sn"]].box.center) - (top.matrix(SIZE) @ middle)[:2])) < 12
        where = bc.to_bottom(bottom.matrix((2048, 1536)) @ both_rig.under.mapping(), [t["center"]])[0]
        assert np.hypot(*(np.array(shown[t["sn"]].box.center) - where)) < 12


def test_rotating_the_top_view_turns_the_scan_area_and_the_saved_picture_but_captures_nothing_again(cut_rig):
    win = cut_rig.win
    win._apply_scan_area(Roi(0.0, 0.0, 1.0, 0.5))
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    win.turn_btns[1].click()
    assert win.profile.scan_area == [0.5, 0.0, 0.5, 1.0]          # the upper half is the right half now
    win.turn_btns[1].click()
    assert win.profile.scan_area == [0.0, 0.5, 1.0, 0.5]
    assert config.load_settings()["rotate"] == 180
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    assert [b.sn for b in win._scene.boards] == [SIX[2], SIX[1], SIX[0]]       # numbered as they are seen
    batch = cut_rig.captures / f"BATCH_{SIX[2]}"
    full = read_image(batch / f"BATCH_{SIX[2]}_attempt_1_full.jpg")
    assert float(np.mean(cv2.absdiff(full, cv2.rotate(image, cv2.ROTATE_180)))) < 5
    assert "Rotate / flip: turned 180° right" in (batch / "log.txt").read_text(encoding="utf-8")

    win.turn_btns[0].click()                                      # turned while they lie there: the same boards
    win.turn_btns[0].click()
    assert wait_until(lambda: [b.sn for b in win._scene.boards] == SIX[:3])
    pump(1200)
    assert win.session_count == 1


def test_the_view_is_not_turned_while_editing(cut_rig):
    win = cut_rig.win
    win.edit_btn.click()
    win.turn_btns[1].click()
    assert not win.top_pictures.orientation.active
    win.cancel_btn.click()


def test_a_calibration_for_other_cameras_makes_no_crops_and_says_why_once(both_rig, caplog):
    caplog.set_level(logging.INFO, logger="barcode")
    win = both_rig.win
    other = both_rig.under.calibration().to_dict()
    other["bottom_size"] = [2448, 2048]
    win._apply_settings({"bottom_camera": {**win.bottom_settings, "calibration": other}})
    for attempt in (1, 2):
        image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
        both_rig.show(image)
        both_rig.arm()
        assert wait_until(lambda: win.session_count == attempt)
        if attempt == 1:
            forget_captured(both_rig)
            both_rig.show(None)
            pump(900)                                                          # boards taken away
    assert not any(p.name.endswith("_attempt_1_bottom.jpg") and p.parent.name in SIX for p in both_rig.files())
    log = (both_rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")
    assert "Bottom crops: not made - calibrated for 2000x1400 (top) and 2448x2048 (bottom) pictures" in log
    warned = [r for r in caplog.records if "Bottom crops of each board are not made" in r.getMessage()]
    assert len(warned) == 1
    assert win.bottom_view._scene is None


def test_calibrate_from_settings_opens_with_both_cameras(both_rig, monkeypatch):
    win = both_rig.win
    seen = {}

    class FakeCalibrate:
        Accepted = 1

        def __init__(self, parent, top, bottom, tolerance, current=None):
            seen.update(parent=parent, top=top, bottom=bottom, tolerance=tolerance, current=current)
            self.calibration = both_rig.under.calibration()

        def exec(self):
            return 1

    monkeypatch.setattr(main_window_module, "CalibrateDialog", FakeCalibrate)
    result = win._calibrate("settings dialog")
    assert seen == {"parent": "settings dialog", "top": win.top_pictures, "bottom": win.bottom_pictures,
                    "tolerance": win.profile.background_tolerance, "current": None}
    assert result is not None and result.made == "demo"


def test_settings_can_calibrate_only_while_the_bottom_camera_is_open(both_rig, monkeypatch):
    win = both_rig.win
    given = []

    class Settings:
        def __init__(self, parent, settings, **kwargs):
            given.append(kwargs)

        def exec(self):
            return 0

    monkeypatch.setattr(main_window_module, "SettingsDialog", Settings)
    win._open_settings()
    assert given[-1]["on_calibrate"] == win._calibrate
    win._profile_chosen(win.profile_combo.findText("Top only"))
    win._open_settings()
    assert given[-1]["on_calibrate"] is None and given[-1]["on_balance_bottom"] is None


def test_picture_edit_has_its_own_settings_for_the_bottom_camera(both_rig, caplog):
    from picture import PictureLook
    caplog.set_level(logging.INFO, logger="barcode")
    win, panel = both_rig.win, both_rig.win.picture_panel
    win.picture_btn.click()
    assert not panel.sides.isHidden() and panel.side == "top" and not win.stage.bottom_big
    panel.sliders["brightness"].setValue(-30)                        # the top camera's
    assert win.feed._picture == PictureLook(brightness=-30) and win.bottom_feed._picture == PictureLook()

    panel.side_btns["bottom"].click()
    assert win.stage.bottom_big and panel.look() == PictureLook()      # the bottom camera's own, big
    panel.sliders["sharpen"].setValue(10)
    assert win.bottom_feed._picture == PictureLook(sharpen=1.0) and win.feed._picture == PictureLook(brightness=-30)
    panel.original_btn.pressed.emit()
    assert win.bottom_feed._picture == PictureLook() and win.feed._picture == PictureLook(brightness=-30)
    panel.original_btn.released.emit()

    QTest.mouseClick(win.view, Qt.LeftButton, pos=QPoint(20, 20))     # the small top view: back to TOP
    assert panel.side == "top" and panel.look() == PictureLook(brightness=-30) and not win.stage.bottom_big
    panel.done_btn.click()
    stored = config.load_settings()
    assert stored["picture"] == {"brightness": -30} and stored["bottom_camera"]["picture"] == {"sharpen": 1.0}
    assert win.bottom_look == PictureLook(sharpen=1.0) and win.feed._picture is None and win.bottom_feed._picture is None
    log = "\n".join(r.getMessage() for r in caplog.records)
    assert "Picture edit: the bottom pictures are saved with sharpen 1" in log

    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    batch = both_rig.captures / f"BATCH_{SIX[0]}"
    assert (batch / f"BATCH_{SIX[0]}_attempt_1_bottom_original.jpg").exists()
    assert (batch / f"BATCH_{SIX[0]}_attempt_1_original.jpg").exists()
    assert "Bottom picture: sharpen 1 (the camera's picture is kept as ..._bottom_original)" in \
        (batch / "log.txt").read_text(encoding="utf-8")


def test_picture_edit_cancel_keeps_both_cameras_settings(both_rig):
    from picture import PictureLook
    win, panel = both_rig.win, both_rig.win.picture_panel
    win.stage.swap()                                                   # the bottom big: Picture edit starts there
    win.picture_btn.click()
    assert panel.side == "bottom" and panel.side_btns["bottom"].isChecked()
    panel.sliders["contrast"].setValue(150)
    panel.cancel_btn.click()
    assert win.bottom_look == PictureLook() and config.load_settings()["bottom_camera"]["picture"] == {}
    assert win.bottom_feed._picture is None


def test_picture_edit_for_a_product_without_the_bottom_shows_no_choice(cut_rig):
    win = cut_rig.win
    win.picture_btn.click()
    assert win.picture_panel.sides.isHidden() and win.picture_panel.side == "top"
    win.picture_panel.cancel_btn.click()


# ---------- Snap and Import image ----------

def press_f6(rig):
    rig.win.activateWindow()
    QTest.keyClick(rig.win.find_entry, Qt.Key_F6)


def log_file(rig):
    return (rig.captures / f"BATCH_{SIX[0]}" / "log.txt").read_text(encoding="utf-8")


def choose_files(monkeypatch, *paths):
    """The file dialogs return `paths` in turn ("" = Cancel); returns the titles asked."""
    queue, asked = list(paths), []

    def dialog(parent, title, *_):
        asked.append(title)
        return str(queue.pop(0)), ""

    monkeypatch.setattr(main_window_module.QFileDialog, "getOpenFileName", dialog)
    return asked


def save_picture(path, image):
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imencode(path.suffix, image)[1].tofile(str(path))
    return path


def test_snap_freezes_the_picture_then_reads_and_captures_it(cut_rig):
    win = cut_rig.win                                   # STOPPED: Snap works all the same
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    pump(300)
    press_f6(cut_rig)
    cut_rig.show(None)                                  # the boards are gone the moment after
    assert "SNAPSHOT" in win._still.name and win.snap_btn.text() == "▶  Live  (F6)"
    assert wait_until(lambda: win.session_count == 1)
    assert "SNAPSHOT" in win.live_chip.text()
    full = read_image(cut_rig.captures / f"BATCH_{SIX[0]}" / f"BATCH_{SIX[0]}_attempt_1_full.jpg")
    assert np.abs(full.astype(int) - image).mean() < 3
    assert {r["Trigger"] for r in report_rows(cut_rig)} == {"snapshot (every board read)"}

    assert wait_until(lambda: win._still is None), "back to live by itself once saved"
    assert win.engine.auto and not win.engine.running, "auto detect as it was: still STOPPED"
    assert wait_until(lambda: win._have_frame and not win._scene.boards)


def test_a_snapshot_with_a_problem_stays_until_it_is_solved(cut_rig):
    win = cut_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6, unreadable=SIX[5:])
    cut_rig.show(image)
    pump(300)
    win.snap_btn.click()
    cut_rig.show(None)
    assert wait_until(lambda: cut_rig.status() == "attention")
    pump(1000)
    assert win.session_count == 0 and len(win._scene.boards) == 6
    FakeDialog.answers = [SIX[5]]
    win._edit_board(next(b.track_id for b in win._scene.boards if not b.sn))
    assert wait_until(lambda: win.session_count == 1)
    assert (cut_rig.captures / SIX[5] / f"{SIX[5]}_attempt_1.jpg").exists()


def test_back_to_live_without_saving_and_reading_a_still_again(cut_rig):
    win = cut_rig.win
    win.snap_btn.click()                                # an empty table
    assert wait_until(lambda: cut_rig.status() == "nothing", timeout=12)
    assert wait_until(lambda: cut_rig.status() == "ready", timeout=12)
    assert win._still is not None and wait_until(lambda: "read this picture again" in win.detail_label.text())
    win.start_btn.click()
    assert win.engine.shot
    QTest.keyClick(win, Qt.Key_Escape)
    assert win._still is None and win.engine.auto and cut_rig.files() == []


def test_boards_just_captured_live_are_no_duplicates_after_a_look_at_a_snapshot(cut_rig):
    win = cut_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    pump(300)
    cut_rig.arm()
    win.snap_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    assert wait_until(lambda: win._still is None)
    assert wait_until(lambda: cut_rig.status() == "already")
    pump(1500)
    assert win.session_count == 1 and not win.alert.isVisible(), "they still lie there: neither again nor an alert"


def test_snap_without_a_camera_picture_says_so(cut_rig):
    cut_rig.camera.connected, cut_rig.camera.error = False, "unplugged"
    cut_rig.win.snap_btn.click()
    assert cut_rig.win._still is None and cut_rig.boxes[-1][0] == "warning"


def test_snap_takes_both_cameras_pictures(both_rig):
    win = both_rig.win
    like_the_top(win)
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    pump(700)
    win.snap_btn.click()
    both_rig.show(None)
    both_rig.under.unplug()                             # neither camera matters any more
    assert wait_until(lambda: win.session_count == 1)
    for sn in SIX:
        assert (both_rig.captures / sn / f"{sn}_attempt_1_bottom.jpg").exists()


def test_a_snapshot_without_the_bottom_is_held_never_mixed_with_a_later_bottom(both_rig):
    win = both_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    both_rig.under.unplug()
    pump(300)
    win.snap_btn.click()
    both_rig.under.open()
    assert wait_until(lambda: both_rig.status() == "attention")
    assert "Bottom camera not ready" in " ".join(win._scene.problems)
    win.anyway_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    assert not both_rig.files("*_bottom.jpg")


def test_import_reads_and_captures_a_picture_file_without_a_camera(cut_rig, tmp_path, monkeypatch):
    win = cut_rig.win
    cut_rig.camera.connected, cut_rig.camera.error = False, "unplugged"
    image, _ = cut_scene(SIX, size=(2600, 1800), angles=[0] * 6)
    asked = choose_files(monkeypatch, save_picture(tmp_path / "in" / "photo.png", image))
    win.import_btn.click()
    assert wait_until(lambda: win.session_count == 1)
    assert len(asked) == 1, "a top-only product asks for no bottom"
    assert win.view.frame_size == (2600, 1800)
    assert {r["Trigger"] for r in report_rows(cut_rig)} == {"imported picture (every board read)"}
    assert "imported from" in log_file(cut_rig) and "photo.png" in log_file(cut_rig)
    assert win.profile.geometry is None and win.profile.quality_ref is None, "it teaches nothing about the camera"
    assert wait_until(lambda: win._still is None)
    assert wait_until(lambda: not win._have_frame)


def test_a_file_that_is_no_picture_is_refused(cut_rig, tmp_path, monkeypatch):
    bad = tmp_path / "bad.jpg"
    bad.write_text("text")
    choose_files(monkeypatch, bad)
    cut_rig.win.import_btn.click()
    assert cut_rig.win._still is None and cut_rig.boxes[-1][0] == "critical"
    choose_files(monkeypatch, "")
    cut_rig.win.import_btn.click()
    assert cut_rig.win._still is None


def test_a_saved_capture_can_be_imported_again_with_its_bottom(both_rig, monkeypatch):
    win = both_rig.win
    like_the_top(win)
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    both_rig.show(image)
    pump(700)
    both_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    forget_captured(both_rig)
    both_rig.show(None)
    folder = both_rig.captures / f"BATCH_{SIX[0]}"
    asked = choose_files(monkeypatch, folder / f"BATCH_{SIX[0]}_attempt_1_full.jpg")
    win.import_btn.click()
    assert len(asked) == 1, "its own bottom picture is taken without asking"
    assert wait_until(lambda: win.session_count == 2)
    before, after = (read_image(folder / f"BATCH_{SIX[0]}_attempt_{n}_bottom.jpg") for n in (1, 2))
    assert np.abs(before.astype(int) - after).mean() < 3, "not turned a second time"
    for sn in SIX:
        assert (both_rig.captures / sn / f"{sn}_attempt_2_bottom.jpg").exists()


def test_import_without_a_bottom_picture_saves_the_top_only(both_rig, tmp_path, monkeypatch):
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    asked = choose_files(monkeypatch, save_picture(tmp_path / "in" / "photo.png", image), "")
    both_rig.win.import_btn.click()
    assert len(asked) == 2
    assert wait_until(lambda: both_rig.win.session_count == 1)
    assert not both_rig.files("*_bottom.jpg")
    assert "no bottom picture was imported" in log_file(both_rig)


def test_settings_saved_while_a_snapshot_is_shown_keep_it(cut_rig):
    win = cut_rig.win
    win.snap_btn.click()
    win._apply_settings({"jpeg_quality": 90})
    assert win._still is not None and not win.engine.auto
    win._reconnect()
    assert win._still is None and win.engine.auto


# ---------- SNs captured before ----------

def test_boards_captured_before_are_held_and_can_be_captured_anyway(cut_rig):
    win = cut_rig.win
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    pump(1500)
    assert not win.alert.isVisible(), "the boards just captured still lie there: no alert"
    take_away(cut_rig)
    cut_rig.show(image)
    assert wait_until(lambda: win.alert.isVisible())
    assert f"Board 1: SN {SIX[0]} was already captured (" in win.alert_text.text()
    pump(700)
    assert win.session_count == 1
    win.alert_anyway_btn.click()
    assert wait_until(lambda: win.session_count == 2)
    assert "was already captured" in report_rows(cut_rig)[6]["Problems"]


def test_boards_captured_before_the_app_was_started_are_known(qapp, tmp_path, monkeypatch):
    from datetime import datetime
    row = dict.fromkeys(capture_report.COLUMNS, "")
    row.update(Date="2026-12-01", Time="08:00:00", Capture="BATCH_X", SN=SIX[2])
    capture_report._append(capture_report.report_path(tmp_path / "captures", datetime(2026, 12, 1)),
                           [list(row.values())])
    rig = make_rig(qapp, tmp_path, monkeypatch, Profile(name="Cut product", panel_enabled=False))
    try:
        image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
        rig.show(image)
        rig.arm()
        assert wait_until(lambda: rig.status() == "attention")
        assert [b.issues for b in rig.win._scene.boards] == [(), (), ("captured_before",), (), (), ()]
        rig.win._apply_settings({"output_dir": str(tmp_path / "other")})     # nothing captured there yet
        assert wait_until(lambda: rig.win.session_count == 1)
    finally:
        rig.win.close()


def test_a_typed_sn_captured_before_asks_first(cut_rig):
    win = cut_rig.win
    cut_rig.arm()
    for answer, count in ((None, 1), (QMessageBox.No, 1), (QMessageBox.Yes, 2)):
        QUESTION["answer"] = answer
        win.manual_entry.setText("12340077")
        win._manual_capture()
        assert wait_until(lambda: win.session_count == count and not win.engine.saving)
        assert [k for k, _ in cut_rig.boxes].count("question") == (0 if answer is None else
                                                                  1 if answer == QMessageBox.No else 2)


def test_earlier_captures_do_not_matter_when_only_the_picture_is_checked(cut_rig):
    win = cut_rig.win
    win._apply_settings({"duplicate_scope": "picture"})
    image, _ = cut_scene(SIX, size=SIZE, angles=[0] * 6)
    cut_rig.show(image)
    cut_rig.arm()
    assert wait_until(lambda: win.session_count == 1)
    take_away(cut_rig)
    cut_rig.show(image)
    assert wait_until(lambda: win.session_count == 2)
    assert {r["Problems"] for r in report_rows(cut_rig)} == {""}
    take_away(cut_rig)
    twice, _ = cut_scene(SIX[:5] + SIX[:1], size=SIZE, angles=[0] * 6)
    cut_rig.show(twice)
    assert wait_until(lambda: cut_rig.status() == "attention")
    assert {p.kind for p in win._scene.problems} == {"sn_duplicate"}

    win._apply_settings({"duplicate_check": False})
    assert wait_until(lambda: win.session_count == 3), "off: not even two boards in one picture"
    win._apply_settings({"duplicate_check": True, "duplicate_scope": "all"})
    take_away(cut_rig)
    cut_rig.show(image)
    assert wait_until(lambda: cut_rig.status() == "attention")
    assert {p.kind for p in win._scene.problems} == {"captured_before"}, "captures made meanwhile are known"
