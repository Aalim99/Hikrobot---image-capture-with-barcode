"""Background work, so a 26 MP frame never stalls the window.

LiveFeed      newest frame -> the live view's picture, as fast as the camera
              delivers (never waiting for a scan). While the live view is
              zoomed in it also cuts the visible part from the full frame, so
              zooming shows real detail; in Barcode edit (set_look) it shows the
              picture the way the barcode reader sees it, in Picture edit
              (set_picture) the way it will be saved.
VisionWorker  newest frame -> one board_reader scan (codes, outlines, boards
              turned upright) + quality of each board -> one PanelScan. Skips
              frames when it cannot keep up (always works on the latest one,
              never a backlog). In Barcode edit (set_tuning) it counts the codes
              read with and without the settings instead of scanning boards.
              A scan of many boards can take a good part of a second: the live
              view does not wait for it, and the outlines catch up with a board
              that moves at the scan rate.
BottomMatcher newest bottom frame -> the boards' outlines in it, paired with the
              boards on top (bottom_match.py), while there is no calibration.
SceneSaveTask converts the full frame, crops every board, writes the files,
              then adds the capture's rows to the day's report.
"""
import copy
import dataclasses
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime

import cv2
import numpy as np
from PySide6.QtCore import QObject, QRunnable, QThread, Signal

import app_log
import barcode_image
import bottom_match
import capture_report
import picture as picture_mod
import quality
import roi as roi_mod
from barcode_scanner import scan_frame
from board_finder import find_separate_boards
from board_reader import BoardReader, tilt_degrees
from capture_session import save_scene_capture
from profiles import Profile

PREVIEW_MAX_DIM = 1600            # the picture boards are found on (not the one shown)
LIVE_MAX_DIM = 1280               # the live view's picture, longest edge; zooming in uses the sharp cut
LIVE_MAX_FPS = 25                 # the live view never asks for more pictures than this
LIVE_RESEND_S = 1.0               # a picture the window never took is replaced after this
CAMERA_FPS_WINDOW_S = 2.0         # the camera's frame rate is measured over this long
DETAIL_MAX_DIM = 2560             # the sharp cut shown while zoomed in, longest edge
DETAIL_SLACK = 0.25               # cut this much extra round the visible part, for small pans
PICTURE_FULL_RES_MAX = 4_000_000  # Picture edit: a sharp cut up to this many pixels gets the settings at full
                                  # resolution (exactly the saved pixels); a bigger one after shrinking it
UNREADABLE_PROBE_INTERVAL = 0.4   # the "barcode present but unreadable?" probe is slower
MIN_CYCLE = 0.04                  # never spin faster than ~25 scans/s
BOTTOM_CYCLE_S = 0.25              # the bottom outlines are looked for at most this often
BASELINE_EVERY_S = 1.0            # Barcode edit: the codes read without the settings, counted this often


@dataclass
class VisionResult:
    frame_id: int
    frame_size: tuple              # full-resolution (width, height)
    scan: object = None            # board_layout.PanelScan, or None while scanning is off
    unreadable_rect: tuple | None = None
    raw_detected: bool = False     # any barcode or board seen at all this scan
    scanned: bool = False          # False while scanning is switched off
    generation: int = 0            # which scan settings produced this (see VisionWorker)
    seconds: float = 0.0           # how long this scan took
    tuned: tuple | None = None     # Barcode edit: (codes read with the settings, codes read without)


@dataclass
class LivePicture:
    frame_id: int
    rgb: np.ndarray                # (h, w, 3) RGB picture of the whole frame
    frame_size: tuple              # full-resolution (width, height)
    detail: np.ndarray | None = None      # (h, w, 3) RGB cut of the zoomed-in part, sharper than `rgb`
    detail_rect: tuple | None = None      # the frame pixels `detail` covers
    camera_fps: float | None = None       # frames a second the camera delivers (None = not known yet)


def detail_cut(frame, area, picture_scale, picture=None):
    """The part of the frame the zoomed-in view shows, at the resolution the
    screen can use (never more than the sensor has). Only that part is
    converted from the camera's mosaic. None when the picture is already as
    sharp as the screen needs.

    With `picture` (picture.PictureLook, Picture edit) the cut is converted
    and adjusted the way the saved picture is, so zoomed in on a label the
    screen shows the pixels that will be saved.

    Returns (rgb, (left, top, width, height)) or (None, None)."""
    left, top, width, height = area.rect
    if width <= 0 or height <= 0:
        return None, None
    needed = max(area.screen[0] / width, area.screen[1] / height)   # screen px per frame px
    if picture_scale >= needed * 0.95:
        return None, None
    x0 = max(0, int(left - DETAIL_SLACK * width))
    y0 = max(0, int(top - DETAIL_SLACK * height))
    x1 = min(frame.width, int(left + width + DETAIL_SLACK * width + 1))
    y1 = min(frame.height, int(top + height + DETAIL_SLACK * height + 1))
    if x1 <= x0 or y1 <= y0:
        return None, None
    cut, rect = frame.crop_bgr((x0, y0, x1 - x0, y1 - y0), best=picture is not None)
    if cut is None:
        return None, None
    full_res = picture is not None and cut.shape[0] * cut.shape[1] <= PICTURE_FULL_RES_MAX
    if full_res:
        cut = picture_mod.apply(cut, picture)
    scale = min(1.0, needed, DETAIL_MAX_DIM / max(cut.shape[:2]))
    if scale < 1.0:
        size = (max(1, int(round(cut.shape[1] * scale))), max(1, int(round(cut.shape[0] * scale))))
        cut = cv2.resize(cut, size, interpolation=cv2.INTER_AREA)
    if picture is not None and not full_res:
        cut = picture_mod.apply(cut, picture, scale)
    return np.ascontiguousarray(cv2.cvtColor(cut, cv2.COLOR_BGR2RGB)), rect


def _as_reader_sees(rgb, look, scale):
    """`rgb` in gray through `look`, as the barcode reader gets it."""
    gray = barcode_image.apply(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), look, scale)
    return np.ascontiguousarray(cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB))


def live_picture(frame, view=None, look=None, picture=None):
    """The live view's picture of `frame`: the whole frame, plus the sharp cut
    of `view` (viewport.VisibleArea, None = not zoomed in). With `look`
    (barcode_image.Look, Barcode edit) both show what the barcode reader
    sees: gray, through the product's settings. With `picture`
    (picture.PictureLook, Picture edit) both show the picture as it will be
    saved (the whole frame approximately: its kernels are scaled down)."""
    rgb, scale = frame.fast_preview(LIVE_MAX_DIM)
    detail, detail_rect = detail_cut(frame, view, scale, picture) if view is not None else (None, None)
    if picture is not None:
        bgr = picture_mod.apply(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), picture, scale)
        rgb = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    if look is not None:
        rgb = _as_reader_sees(rgb, look, scale)
        if detail is not None:
            detail = _as_reader_sees(detail, look, detail.shape[1] / detail_rect[2])
    return LivePicture(frame.frame_id, rgb, (frame.width, frame.height), detail, detail_rect)


class LiveFeed(QThread):
    """Makes the live view's pictures, apart from the scan, so the picture
    moves as fast as the camera delivers. At most one picture waits for the
    window at a time (the window calls shown() when it has it), so a busy
    window never builds up a backlog."""
    pictureReady = Signal(object)    # LivePicture

    def __init__(self, camera, parent=None):
        super().__init__(parent)
        self._camera = camera
        self._view = None      # viewport.VisibleArea while the live view is zoomed in
        self._look = None      # barcode_image.Look in Barcode edit
        self._picture = None   # picture.PictureLook in Picture edit
        self._waiting = threading.Event()   # a picture was sent and the window has not taken it yet
        self._sent_at = 0.0
        self._ids = deque()    # (when, frame id) of the frames seen, for the camera's frame rate
        self._errors = app_log.Throttle(app_log.get("live"))

    # Called from the UI thread; swapping a reference is atomic enough here.
    def set_view(self, area):
        self._view = area

    def set_look(self, look):
        """Barcode edit: show the picture through `look`; None = the camera's picture."""
        self._look = look

    def set_picture(self, look):
        """Picture edit: show the picture as it will be saved; None = the camera's picture."""
        self._picture = look

    def shown(self):
        """The window has the last picture: the next one may come."""
        self._waiting.clear()

    def camera_fps(self, now, frame_id):
        """Frames a second the camera delivered over the last couple of seconds
        (from its frame numbers, so frames the window never showed count too)."""
        ids = self._ids
        if ids and frame_id < ids[-1][1]:    # the camera was reconnected and counts from 1 again
            ids.clear()
        ids.append((now, frame_id))
        while len(ids) > 2 and now - ids[1][0] >= CAMERA_FPS_WINDOW_S:
            ids.popleft()
        span = ids[-1][0] - ids[0][0]
        if span < CAMERA_FPS_WINDOW_S / 2:
            return None
        return (ids[-1][1] - ids[0][1]) / span

    def run(self):
        last_id = None
        while not self.isInterruptionRequested():
            now = time.monotonic()
            frame = self._camera.latest()
            busy = self._waiting.is_set() and now - self._sent_at < LIVE_RESEND_S
            if frame is None or frame.frame_id == last_id or busy:
                self.msleep(5)
                continue
            last_id = frame.frame_id
            try:
                picture = live_picture(frame, self._view, self._look, self._picture)
            except Exception as exc:  # a convert hiccup must not kill the live view
                self._errors.exception(type(exc).__name__, "Live picture failed; carrying on with the next frame",
                                       now)
                self.msleep(200)
                continue
            picture.camera_fps = self.camera_fps(now, frame.frame_id)
            self._sent_at = time.monotonic()
            self._waiting.set()
            self.pictureReady.emit(picture)
            spare = 1.0 / LIVE_MAX_FPS - (time.monotonic() - now)
            if spare > 0:
                self.msleep(int(spare * 1000))


class VisionWorker(QThread):
    resultReady = Signal(object)

    def __init__(self, camera, profile=None, parent=None):
        super().__init__(parent)
        self._camera = camera
        self._profile = copy.deepcopy(profile or Profile())
        self._scanning = True
        self._show_all = False   # read every barcode type (the *Show every barcode* setup aid)
        self.generation = 0   # bumped whenever the scan settings change
        self._errors = app_log.Throttle(app_log.get("vision"))
        self._notes = app_log.Throttle(app_log.get("vision"))
        self._reader = BoardReader()
        self._tuning = None   # Barcode edit: (barcode_image.Look, roi.Roi or None), else None
        self._baseline = None  # (area pixels, when, codes read without the settings)

    # Called from the UI thread; swapping a reference is atomic enough here.
    # Results already queued for the UI were made with the old settings, so
    # each result carries the generation it was produced under and the UI
    # drops stale ones.
    def set_profile(self, profile):
        self._profile = copy.deepcopy(profile)
        self.generation += 1

    def set_scanning(self, scanning: bool):
        self._scanning = scanning
        self.generation += 1

    def set_tuning(self, look, area=None):
        """Barcode edit: count the codes read in `area` (roi.Roi, None = the
        whole frame) with `look` (barcode_image.Look) and without it, instead
        of scanning boards. look=None ends it."""
        self._tuning = None if look is None else (look, area)
        self.generation += 1

    def set_show_all(self, show_all: bool):
        """Read every barcode type, not only the product's (for writing
        profile rules). Not a scan setting: results already queued stay valid."""
        self._show_all = show_all

    def run(self):
        last_id = None
        last_probe = 0.0
        while not self.isInterruptionRequested():
            generation = self.generation     # before the frame: one taken before a change must not pass as new
            frame = self._camera.latest()
            if frame is None or frame.frame_id == last_id:
                self.msleep(15)
                continue
            last_id = frame.frame_id
            started = time.monotonic()
            probe = started - last_probe >= UNREADABLE_PROBE_INTERVAL
            if probe:
                last_probe = started

            try:
                result = self._process(frame, probe)
                result.generation = generation
                result.seconds = time.monotonic() - started
            except Exception as exc:  # a decode/convert hiccup must not kill the worker
                self._errors.exception(type(exc).__name__, "Scan failed; carrying on with the next frame",
                                       time.monotonic())
                self.msleep(200)
                continue
            self.resultReady.emit(result)

            spare = MIN_CYCLE - (time.monotonic() - started)
            if spare > 0:
                self.msleep(int(spare * 1000))

    def _process(self, frame, probe):
        tuning = self._tuning
        if tuning is not None:
            return self._tune(frame, *tuning)
        size = (frame.width, frame.height)
        scanned, profile = self._scanning, self._profile
        if not scanned:
            return VisionResult(frame.frame_id, size)

        bgr, scale = frame.preview(PREVIEW_MAX_DIM)
        area = roi_mod.Roi.from_list(profile.scan_area)
        pixels = roi_mod.to_pixels(area, frame.width, frame.height) if area else None
        read = self._reader.read(frame, bgr, scale, profile, pixels, probe, show_all=self._show_all)
        for box in read.upright:
            self._notes.info("upright", "A board was read after turning it upright "
                                        f"(board at {tilt_degrees(box):.0f} degrees)", time.monotonic())
        for name in read.learned:
            self._notes.info(f"learned {profile.name} {name}",
                             f"'{profile.name}' uses {name} codes: they are read on every scan from now on",
                             time.monotonic())
        scan = read.scan
        for board in scan.boards:   # sharpness of each SN label at full resolution, exposure on the preview
            board.quality = quality.measure(frame, bgr, scale, board)
        return VisionResult(frame.frame_id, size, scan, read.unreadable_rect,
                            bool(read.detections) or bool(read.outlines), True)

    def _tune(self, frame, look, area):
        """One Barcode edit frame: the codes read in the area with the settings and without."""
        pixels = roi_mod.to_pixels(area, frame.width, frame.height) if area else None
        # the product's barcode types, as a scan reads them (every type is much slower on 26 MP)
        formats = None if self._show_all else self._reader.formats(self._profile)
        codes = scan_frame(frame, pixels, check_unreadable=False, formats=formats, look=look).detections
        now = time.monotonic()
        if not look.active:
            self._baseline = (pixels, now, codes)
        elif self._baseline is None or self._baseline[0] != pixels or now - self._baseline[1] >= BASELINE_EVERY_S:
            self._baseline = (pixels, now, scan_frame(frame, pixels, check_unreadable=False, formats=formats).detections)
        return VisionResult(frame.frame_id, (frame.width, frame.height), tuned=(codes, self._baseline[2]))


def match_bottom(frame, top_boxes, tolerance):
    """The boards of the bottom `frame` paired with `top_boxes` (BoardBoxes, their
    real edges): a bottom_match.Match, or MatchError saying why not."""
    small, scale = frame.preview(PREVIEW_MAX_DIM)
    return bottom_match.match(top_boxes, find_separate_boards(small, scale, tolerance=tolerance))


@dataclass
class BottomMatched:
    frame_size: tuple              # of the bottom picture
    job: object                    # the BottomMatcher.set_job() value it was made for
    match: object = None           # bottom_match.Match, or None
    problem: str = ""              # why there is none


class BottomMatcher(QThread):
    """Finds the boards in the bottom camera's newest frame and pairs them with
    the boards on top, for the outlines in the bottom view. Idle without a job."""
    matched = Signal(object)       # BottomMatched

    def __init__(self, camera, parent=None):
        super().__init__(parent)
        self._camera = camera
        self._job = None
        self._errors = app_log.Throttle(app_log.get("bottom"))

    def set_job(self, job):
        """(the top boards' boxes, background tolerance), or None: nothing to do."""
        self._job = job

    def run(self):
        done = None
        while not self.isInterruptionRequested():
            job, frame = self._job, self._camera.latest()
            if job is None or frame is None or done == (frame.frame_id, id(job)):
                self.msleep(30)
                continue
            started = time.monotonic()
            done = (frame.frame_id, id(job))
            result = BottomMatched((frame.width, frame.height), job)
            try:
                result.match = match_bottom(frame, *job)
            except bottom_match.MatchError as exc:
                result.problem = str(exc)
            except Exception as exc:  # one odd frame must not kill the thread
                self._errors.exception(type(exc).__name__, "Matching the bottom failed; carrying on with the next "
                                       "frame", started)
                self.msleep(200)
                continue
            self.matched.emit(result)
            self.msleep(max(1, int((BOTTOM_CYCLE_S - (time.monotonic() - started)) * 1000)))


class SaveSignals(QObject):
    saved = Signal(object, str)    # SceneSaved, title
    failed = Signal(str, str)      # message, title


def _through(frame, look):
    """(picture to keep, camera's own picture to keep too or None): `frame`
    converted like the saved picture, through `look` when it changes anything."""
    image = frame.bgr(best=True)
    if look is not None and look.active:
        return picture_mod.apply(image, look), image
    return image, None


class SceneSaveTask(QRunnable):
    def __init__(self, signals, output_dir, scene, frame, panel_mode, details,
                 jpeg_quality, image_format="jpg", report=None, product="", trigger="", picture=None,
                 bottom=None, bottom_picture=None, bottom_mapping=None, bottom_job=None, bottom_problem=""):
        super().__init__()
        self._signals = signals
        self._args = (output_dir, scene, frame, panel_mode, details, jpeg_quality, image_format)
        self._report = report            # capture_report.CaptureReport, or None for no report
        self._context = (product, trigger)
        self._picture = picture          # picture.PictureLook (Picture edit), or None for the camera's picture
        self._bottom = bottom            # the bottom camera's Frame, or None (no bottom for this capture)
        self._bottom_picture = bottom_picture   # its Picture edit settings
        self._bottom_mapping = bottom_mapping   # calibration: top px -> bottom px, for each board's bottom
        self._bottom_job = bottom_job           # without one: (top boxes, tolerance), matched on this very picture
        self._bottom_problem = bottom_problem   # why neither can be done

    def _mapping(self, details):
        """(top px -> bottom px or None, why None); says in `details` how it was found."""
        if self._bottom is None or self._bottom_mapping is not None:
            return self._bottom_mapping, ""
        problem = self._bottom_problem
        if self._bottom_job is not None:
            try:
                found = match_bottom(self._bottom, *self._bottom_job)
                details["Bottom crops"] = found.summary()
                return found.h, ""
            except bottom_match.MatchError as exc:
                problem = str(exc)
            except Exception as exc:     # the pictures are saved all the same
                app_log.get("save").exception("Matching the bottom failed")
                problem = f"{type(exc).__name__}: {exc}"
        details["Bottom crops"] = f"not made - {problem}"
        return None, problem

    def run(self):
        output_dir, scene, frame, panel_mode, details, quality, image_format = self._args
        label = scene.panel or next((b.sn for b in scene.boards if b.sn), "capture")
        when = datetime.now()
        try:
            image, original = _through(frame, self._picture)     # original None: nothing changed
            bottom, bottom_original = (None, None) if self._bottom is None else \
                _through(self._bottom, self._bottom_picture)
            mapping, bottom_problem = self._mapping(details)
            saved = save_scene_capture(output_dir, scene, image, panel_mode, details=details,
                                       image_format=image_format, jpeg_quality=quality, when=when,
                                       original_bgr=original, bottom_bgr=bottom,
                                       bottom_original_bgr=bottom_original, bottom_mapping=mapping,
                                       bottom_flipped=self._bottom is not None and self._bottom.mirrored)
            saved = dataclasses.replace(saved, bottom_problem=bottom_problem)
        except Exception as exc:  # OSError (disk/permissions), cv2.error, MemoryError...
            app_log.get("save").exception("Saving %s failed", label)
            self._signals.failed.emit(f"{type(exc).__name__}: {exc}", label)
            return
        if self._report is not None:
            product, trigger = self._context
            try:   # the images are safe on disk; a report hiccup must not turn this into a failed save
                rows = capture_report.rows_for(saved, scene, output_dir, product, trigger, when)
                self._report.add(capture_report.report_path(output_dir, when), rows)
            except Exception:
                app_log.get("save").exception("Adding %s to the capture report failed", saved.title)
        self._signals.saved.emit(saved, saved.title)
