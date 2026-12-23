"""`main.py --self-test` (or `ProjectSandwich.exe --self-test`): check that this
installation works, without a camera and without showing a window.

It reads synthetic boards (joined in a panel, and cut on a table), saves a
capture with its report, runs every Picture edit setting on a picture,
loads the Beauty face finder and runs its settings on a drawn face,
calibrates a synthetic bottom camera and saves each board's bottom with it,
imports an SN list, runs the real window for a few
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
CUT_ANGLES = [0, 30, -45, 15, 60, -20]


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
    """The scene the app would see: one scan (as the vision thread runs it,
    with no time limit on turning boards upright) counted twice."""
    import math

    from board_reader import BoardReader
    from board_tracker import BoardTracker
    from frame import BGR, Frame

    frame = Frame(image, BGR, frame_id=1, timestamp=0.0)
    preview, scale = frame.preview(1600)
    scan = BoardReader().read(frame, preview, scale, profile, budget=math.inf).scan
    tracker = BoardTracker(stable_reads=2)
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

    # boards lying at any angle: half of them are read only once turned upright
    image, _ = cut_scene(SIX, size=(2400, 1500), angles=CUT_ANGLES)
    scene, frame = _read(image, Profile(panel_enabled=False))
    if sorted(b.sn or "" for b in scene.boards) != SIX or any(b.box is None for b in scene.boards):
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
    return f"6 outlines at up to {max(map(abs, CUT_ANGLES))} degrees, crops and report saved, search finds {SIX[3]}"


def _picture():
    """Every Picture edit setting on a 5 MP picture: the filters they need are in this build."""
    import numpy as np

    import picture
    from synthetic_boards import cut_scene

    image, _ = cut_scene(SIX, size=(2736, 1824), angles=[0] * 6)
    look = picture.PictureLook(sharpen=1.0, denoise=2, even_light=2, brightness=5, contrast=1.1, gamma=1.1,
                               saturation=1.2)
    started = time.monotonic()
    out = picture.apply(image, look)
    seconds = time.monotonic() - started
    if out.shape != image.shape or out.dtype != np.uint8 or np.array_equal(out, image):
        raise RuntimeError("the picture settings changed nothing")
    if picture.apply(image, picture.PictureLook()) is not image:
        raise RuntimeError("the default settings changed the picture")
    return f"sharpen, noise reduction, local contrast, tone and colour on 5 MP in {seconds:.2f} s"


def _beauty():
    """The face finder (assets/models) is in this build and loads, and every Beauty setting runs."""
    import numpy as np

    import beauty
    import picture

    if not beauty.available():
        raise RuntimeError(f"the face finder did not load from {beauty.MODEL}")
    image, face = beauty.synthetic_face()
    beauty.find_faces(image)                    # runs (a drawn face is not a face to it)
    look = picture.PictureLook(**{"beauty_" + key: 50 for key in beauty.LIMITS})
    started = time.monotonic()
    out = beauty.apply(image, look, faces=[face])
    seconds = time.monotonic() - started
    if out.shape != image.shape or np.array_equal(out, image):
        raise RuntimeError("the Beauty settings changed nothing")
    return f"face finder loaded, every Beauty setting on a face in {seconds:.2f} s"


def _bottom(folder):
    import bottom_calibration
    from board_finder import find_separate_boards
    from capture_session import save_scene_capture
    from demo_source import BOTTOM_SIZE, bottom_mapping, underside
    from frame import BGR, Frame
    from profiles import Profile
    from synthetic_boards import board_at, cut_scene

    import cv2
    import numpy as np

    size = (2400, 1500)
    truth = bottom_mapping(size, BOTTOM_SIZE)          # the glass seen from below: mirrored, turned, other size

    def below(top):
        return cv2.warpPerspective(underside(top), truth, BOTTOM_SIZE, borderValue=(245, 245, 245))

    def middle(image):
        boxes = find_separate_boards(*Frame(image, BGR).preview(1600))
        if len(boxes) != 1:
            raise RuntimeError(f"{len(boxes)} boards found where one lies")
        return boxes[0].center

    places = []
    for place in [(400, 300), (2000, 320), (1980, 1200), (420, 1180), (1200, 750)]:
        top, _ = board_at(SIX[0], place, size=size)
        places.append((middle(top), middle(below(top))))
    calibration = bottom_calibration.fit(places, size, BOTTOM_SIZE)
    corners = [(0, 0), (size[0], 0), (size[0], size[1]), (0, size[1])]
    off = np.linalg.norm(bottom_calibration.to_bottom(calibration.h, corners)
                         - bottom_calibration.to_bottom(truth, corners), axis=1).max()
    if off > 15:
        raise RuntimeError(f"the calibration is {off:.0f} px off at a corner")

    image, _ = cut_scene(SIX, size=size, angles=CUT_ANGLES)
    scene, frame = _read(image, Profile(panel_enabled=False))
    saved = save_scene_capture(str(Path(folder) / "bottom"), scene, frame.bgr(best=True), panel_mode=False,
                               bottom_bgr=below(image), bottom_mapping=calibration.h)
    if len(saved.bottom_boards) != len(SIX) or not all(path.is_file() for _, path in saved.bottom_boards):
        raise RuntimeError(f"{len(saved.bottom_boards)} of {len(SIX)} bottom crops written")

    # and without a calibration: the bottom view flipped to look like the top one, the boards tell where they are
    from bottom_match import match
    from orientation import Orientation

    view = Orientation(0, True)
    outlines = find_separate_boards(*Frame(view.apply(below(image)), BGR).preview(1600))
    found = match([b.box for b in scene.boards], outlines)
    expected = bottom_calibration.to_bottom(view.matrix(BOTTOM_SIZE) @ truth, [b.center for b in scene.boards])
    far = np.linalg.norm(bottom_calibration.to_bottom(found.h, [b.center for b in scene.boards]) - expected, axis=1)
    if len(found.pairs) != len(SIX) or far.max() > 15:
        raise RuntimeError(f"without a calibration: {found.summary()}, {far.max():.0f} px off")
    return (f"calibrated from {len(places)} places (error {calibration.error_px:.1f} px, {off:.1f} px at the "
            f"corners), {len(saved.bottom_boards)} bottom crops saved; without a calibration {len(found.pairs)} boards matched")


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
    from version import APP_NAME, __version__

    log = app_log.get("selftest")
    checks = _Checks(log)
    log.info("Self-test of %s %s", APP_NAME, __version__)
    # a file Windows still holds open must not turn a passed test into a crash
    with tempfile.TemporaryDirectory(prefix="barcode_selftest_", ignore_cleanup_errors=True) as tmp:
        checks.run("imports", _imports)
        checks.run("barcode decoder", _decoder)
        checks.run("panel of boards", _panel)
        checks.run("cut boards + saving + report + search", lambda: _cut(tmp))
        checks.run("picture settings", _picture)
        checks.run("beauty (faces)", _beauty)
        checks.run("bottom camera", lambda: _bottom(tmp))
        checks.run("SN list from Excel", lambda: _sn_list(tmp))
        checks.run("window", lambda: _window(tmp))
        checks.run("Hikrobot SDK (info)", _sdk)

    verdict = "ALL PASSED" if not checks.failed else f"{checks.failed} FAILED"
    text = "\n".join([f"{APP_NAME} {__version__} self-test: {verdict}", *checks.lines]) + "\n"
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
