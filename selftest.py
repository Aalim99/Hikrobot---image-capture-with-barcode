"""`main.py --self-test` (or `BarcodeCapture.exe --self-test`): check that this
installation works, without a camera and without showing a window.

It reads synthetic boards (joined in a panel, and cut on a table), saves a
capture with its report, imports an SN list, runs the real window for a few
seconds on the synthetic camera, and reports whether the Hikrobot MVS SDK is
installed (reported, not required: the SDK comes from the MVS install on
the PC that has the camera).

Everything is written to a temporary folder that is removed afterwards;
settings, profiles and SN lists of the installation are not touched. The
result goes to the log, to the --report file and (when there is a console)
to the screen. Exit code 0 = every check passed.
"""
import os
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path

SIX = [str(12349500 + i) for i in range(6)]
PANEL = "SELFTEST-PANEL-01"


class _Checks:
    def __init__(self, log):
        self.log = log
        self.lines = []
        self.failed = 0

    def run(self, name, fn):
        started = time.monotonic()
        try:
            detail = fn() or ""
        except Exception as exc:   # every failure is reported, then the next check runs
            self.failed += 1
            self.lines.append(f"FAIL  {name}: {type(exc).__name__}: {exc}")
            self.log.error("Self-test %s failed:\n%s", name, traceback.format_exc())
        else:
            self.lines.append(f"PASS  {name}: {detail} ({time.monotonic() - started:.1f} s)")
        self.log.info("Self-test %s", self.lines[-1])


def _imports():
    import cv2
    import numpy
    import openpyxl
    import PySide6
    import zxingcpp

    try:
        from importlib.metadata import version
        zxing_version = version("zxing-cpp")
    except Exception:   # no package metadata (e.g. inside the .exe)
        zxing_version = getattr(zxingcpp, "__version__", "?")
    return (f"PySide6 {PySide6.__version__}, OpenCV {cv2.__version__}, NumPy {numpy.__version__}, "
            f"zxing-cpp {zxing_version}, openpyxl {openpyxl.__version__}")


def _decoder():
    import barcode_scanner

    if barcode_scanner.BACKEND_NAME != "zxing-cpp":
        raise RuntimeError(f"expected the zxing-cpp decoder, got {barcode_scanner.backend_description()}")
    return barcode_scanner.backend_description()


def _read(image, profile):
    from barcode_scanner import scan_frame
    from board_finder import find_separate_boards
    from board_geometry import code_center
    from board_layout import build_scan
    from board_rules import classify
    from board_tracker import BoardTracker
    from frame import BGR, Frame

    frame = Frame(image, BGR, frame_id=1, timestamp=0.0)
    detections = scan_frame(frame).detections
    outlines = None
    if not profile.panel_enabled:
        preview, scale = frame.preview(1600)
        seeds = [code_center(d) for d in classify(detections, profile).sn]
        outlines = find_separate_boards(preview, scale, seeds, profile.background_tolerance)
    tracker = BoardTracker(stable_reads=2)
    scan = build_scan(detections, profile, outlines, (frame.width, frame.height))
    for t in (0.0, 0.1):
        tracker.update(t, scan)
    return tracker.scene(profile.panel_enabled), frame


def _panel():
    from profiles import Profile
    from synthetic_boards import panel_scene

    image, _ = panel_scene(SIX, PANEL, size=(2400, 1500))
    scene, _ = _read(image, Profile(panel_enabled=True))
    sns = [b.sn for b in scene.boards]
    if sns != SIX or scene.panel != PANEL:
        raise RuntimeError(f"read {sns} / panel {scene.panel!r}, expected {SIX} / {PANEL!r}")
    return f"6 boards numbered in order, panel code {PANEL}"


def _cut(folder):
    import capture_report
    from capture_session import save_scene_capture
    from profiles import Profile
    from synthetic_boards import cut_scene

    image, _ = cut_scene(SIX, size=(2400, 1500), angles=[0, 3, -3, 2, -2, 0])
    scene, frame = _read(image, Profile(panel_enabled=False))
    if sorted(b.sn for b in scene.boards) != SIX or any(b.box is None for b in scene.boards):
        raise RuntimeError(f"read {[(b.sn, b.box is not None) for b in scene.boards]}")
    saved = save_scene_capture(str(folder), scene, frame.bgr(best=True), panel_mode=False)
    if not all(path is not None and path.is_file() for _, _, path in saved.boards):
        raise RuntimeError("not every board crop was written")
    now = datetime.now()
    report = capture_report.CaptureReport()
    if report.add(capture_report.report_path(folder, now),
                  capture_report.rows_for(saved, scene, folder, "self-test", "self-test", now)):
        raise RuntimeError(f"report not written: {report.last_error}")
    hits = capture_report.search(folder, SIX[3]).hits
    if not hits or hits[0].image is None or not hits[0].image.is_file():
        raise RuntimeError("the saved SN is not found in the report")
    return f"6 outlines, crops and report saved, search finds {SIX[3]}"


def _sn_list(folder):
    import re

    import openpyxl

    import sn_list

    path = Path(folder) / "selftest_list.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["No", "SN"])
    for i, sn in enumerate(SIX, start=1):
        book.active.append([i, int(sn)])
    book.save(path)
    result = sn_list.read_sn_file(path, re.compile(r"^\d{8}$"))
    if result.sns != SIX:
        raise RuntimeError(f"read {result.sns}")
    return f"{len(result.sns)} SNs read from an .xlsx ({result.where})"


def _window(folder, seconds=20.0):
    """The real window on the synthetic camera, offscreen, until it has saved one capture."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    import config
    import sn_list
    from demo_source import DemoCamera
    from profiles import Profile, ProfileStore
    from ui.main_window import MainWindow
    from ui.theme import STYLESHEET

    folder = Path(folder)
    saved = (config.SETTINGS_PATH, sn_list.SN_LISTS_DIR)
    config.SETTINGS_PATH, sn_list.SN_LISTS_DIR = folder / "settings.json", folder / "sn_lists"
    try:
        app = QApplication.instance() or QApplication([sys.argv[0]])
        app.setStyleSheet(STYLESHEET)
        settings = config.load_settings()
        settings.update(output_dir=str(folder / "window_captures"), capture_delay_seconds=0.3, alert_sound=False)
        store = ProfileStore([Profile(name="Self-test", panel_enabled=True)], "Self-test", folder / "profiles.json")
        window = MainWindow(DemoCamera(scene="panel"), settings, demo=True, profiles=store)
        window.show()
        end = time.monotonic() + seconds
        while time.monotonic() < end and window.session_count == 0:
            loop = QEventLoop()
            QTimer.singleShot(50, loop.quit)
            loop.exec()
        count = window.session_count
        boards = len(window._scene.boards)
        window.close()
        if count == 0:
            raise RuntimeError(f"nothing captured within {seconds:.0f} s ({boards} boards in view)")
        return f"window ran on the synthetic camera and saved {window.session_boards} boards"
    finally:
        config.SETTINGS_PATH, sn_list.SN_LISTS_DIR = saved


def _sdk():
    import hik_camera

    folder = hik_camera.find_mvimport()
    if folder is None:
        return "Hikrobot MVS not found on this PC (install MVS on the PC with the camera) - not required here"
    ok, message = hik_camera.sdk_status()
    return message if ok else f"MvImport found in {folder} but not loadable: {message} - not required here"


def run(report_path=None) -> int:
    import app_log
    from version import __version__

    log = app_log.get("selftest")
    checks = _Checks(log)
    log.info("Self-test of Barcode Image Capture %s", __version__)
    # a file Windows still holds open must not turn a passed test into a crash
    with tempfile.TemporaryDirectory(prefix="barcode_selftest_", ignore_cleanup_errors=True) as tmp:
        checks.run("imports", _imports)
        checks.run("barcode decoder", _decoder)
        checks.run("panel of boards", _panel)
        checks.run("cut boards + saving + report + search", lambda: _cut(tmp))
        checks.run("SN list from Excel", lambda: _sn_list(tmp))
        checks.run("window", lambda: _window(tmp))
        checks.run("Hikrobot SDK (info)", _sdk)

    verdict = "ALL PASSED" if not checks.failed else f"{checks.failed} FAILED"
    text = "\n".join([f"Barcode Image Capture {__version__} self-test: {verdict}", *checks.lines]) + "\n"
    log.info("Self-test result: %s", verdict)
    if report_path:
        Path(report_path).write_text(text, encoding="utf-8")
    if sys.stdout is not None:   # a windowed .exe has no console
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except (OSError, ValueError):
            pass
    return 0 if not checks.failed else 1
