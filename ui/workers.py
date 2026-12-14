"""Background work, so a 26 MP frame never stalls the window.

VisionWorker  newest frame -> downscaled preview + one board_reader scan
              (codes, outlines, boards turned upright) + quality of each
              board -> one PanelScan. Skips frames when it cannot keep up
              (always works on the latest one, never a backlog). While the
              live view is zoomed in it also cuts the visible part from the
              full frame, so zooming shows real detail. In Barcode edit
              (set_tuning) it shows the picture the way the barcode reader
              sees it and counts the codes read with and without the
              settings, instead of scanning boards.
SceneSaveTask converts the full frame, crops every board, writes the files,
              then adds the capture's rows to the day's report.
"""
import copy
import time
from dataclasses import dataclass
from datetime import datetime

import cv2
import numpy as np
from PySide6.QtCore import QObject, QRunnable, QThread, Signal

import app_log
import barcode_image
import capture_report
import quality
import roi as roi_mod
from barcode_scanner import scan_frame
from board_reader import BoardReader, tilt_degrees
from capture_session import save_scene_capture
from frame import shrink
from profiles import Profile

PREVIEW_MAX_DIM = 1600
DETAIL_MAX_DIM = 2560             # the sharp cut shown while zoomed in, longest edge
DETAIL_SLACK = 0.25               # cut this much extra round the visible part, for small pans
UNREADABLE_PROBE_INTERVAL = 0.4   # the "barcode present but unreadable?" probe is slower
MIN_CYCLE = 0.04                  # never spin faster than ~25 scans/s
BASELINE_EVERY_S = 1.0            # Barcode edit: the codes read without the settings, counted this often


@dataclass
class VisionResult:
    frame_id: int
    preview: np.ndarray            # (h, w, 3) RGB
    frame_size: tuple              # full-resolution (width, height)
    scan: object = None            # board_layout.PanelScan, or None while scanning is off
    unreadable_rect: tuple | None = None
    raw_detected: bool = False     # any barcode or board seen at all this scan
    scanned: bool = False          # False while scanning is switched off
    generation: int = 0            # which scan settings produced this (see VisionWorker)
    seconds: float = 0.0           # how long this scan took
    detail: np.ndarray | None = None      # (h, w, 3) RGB cut of the zoomed-in part, sharper than the preview
    detail_rect: tuple | None = None      # the frame pixels `detail` covers
    tuned: tuple | None = None     # Barcode edit: (codes read with the settings, codes read without)


def detail_cut(full_bgr, area, preview_scale):
    """The part of the frame the zoomed-in view shows, at the resolution the
    screen can use (never more than the sensor has). None when the preview is
    already as sharp as the screen needs.

    Returns (rgb, (left, top, width, height)) or (None, None)."""
    frame_h, frame_w = full_bgr.shape[:2]
    left, top, width, height = area.rect
    if width <= 0 or height <= 0:
        return None, None
    needed = max(area.screen[0] / width, area.screen[1] / height)   # screen px per frame px
    if preview_scale >= needed * 0.95:
        return None, None
    x0 = max(0, int(left - DETAIL_SLACK * width))
    y0 = max(0, int(top - DETAIL_SLACK * height))
    x1 = min(frame_w, int(left + width + DETAIL_SLACK * width + 1))
    y1 = min(frame_h, int(top + height + DETAIL_SLACK * height + 1))
    if x1 <= x0 or y1 <= y0:
        return None, None
    cut = full_bgr[y0:y1, x0:x1]
    scale = min(1.0, needed, DETAIL_MAX_DIM / max(cut.shape[:2]))
    if scale < 1.0:
        size = (max(1, int(round(cut.shape[1] * scale))), max(1, int(round(cut.shape[0] * scale))))
        cut = cv2.resize(cut, size, interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(cv2.cvtColor(cut, cv2.COLOR_BGR2RGB)), (x0, y0, x1 - x0, y1 - y0)


class VisionWorker(QThread):
    resultReady = Signal(object)

    def __init__(self, camera, profile=None, parent=None):
        super().__init__(parent)
        self._camera = camera
        self._profile = copy.deepcopy(profile or Profile())
        self._scanning = True
        self._show_all = False   # read every barcode type (the *Show every barcode* setup aid)
        self._view = None     # viewport.VisibleArea while the live view is zoomed in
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
        """Barcode edit: show the picture through `look` (barcode_image.Look)
        and count the codes read in `area` (roi.Roi, None = the whole frame)
        with and without it, instead of scanning boards. look=None ends it."""
        self._tuning = None if look is None else (look, area)
        self.generation += 1

    def set_show_all(self, show_all: bool):
        """Read every barcode type, not only the product's (for writing
        profile rules). Not a scan setting: results already queued stay valid."""
        self._show_all = show_all

    def set_view(self, area):
        """What the zoomed-in live view shows (None = whole frame). Not a scan
        setting: results already queued stay valid."""
        self._view = area

    def run(self):
        last_id = None
        last_probe = 0.0
        while not self.isInterruptionRequested():
            frame = self._camera.latest()
            if frame is None or frame.frame_id == last_id:
                self.msleep(15)
                continue
            last_id = frame.frame_id
            started = time.monotonic()
            generation = self.generation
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
        view = self._view
        detail = detail_rect = None
        if view is None:
            bgr, scale = frame.preview(PREVIEW_MAX_DIM)
        else:   # one colour conversion of the whole frame serves the preview and the zoomed cut
            full = frame.bgr()
            bgr, scale = shrink(full, PREVIEW_MAX_DIM)
            detail, detail_rect = detail_cut(full, view, scale)
        preview = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        size = (frame.width, frame.height)
        scanned, profile = self._scanning, self._profile
        if not scanned:
            return VisionResult(frame.frame_id, preview, size, detail=detail, detail_rect=detail_rect)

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
        return VisionResult(frame.frame_id, preview, size, scan, read.unreadable_rect,
                            bool(read.detections) or bool(read.outlines), True,
                            detail=detail, detail_rect=detail_rect)


    def _tune(self, frame, look, area):
        """One Barcode edit frame: the picture as the reader sees it, and what it reads."""
        view = self._view
        detail = detail_rect = None
        if view is None:
            bgr, scale = frame.preview(PREVIEW_MAX_DIM)
        else:
            full = frame.bgr()
            bgr, scale = shrink(full, PREVIEW_MAX_DIM)
            detail, detail_rect = detail_cut(full, view, scale)
        shown = barcode_image.apply(barcode_image.to_gray(bgr), look, scale)
        preview = np.ascontiguousarray(cv2.cvtColor(shown, cv2.COLOR_GRAY2RGB))
        if detail is not None:
            gray = cv2.cvtColor(detail, cv2.COLOR_RGB2GRAY)
            gray = barcode_image.apply(gray, look, detail.shape[1] / detail_rect[2])
            detail = np.ascontiguousarray(cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB))

        pixels = roi_mod.to_pixels(area, frame.width, frame.height) if area else None
        # the product's barcode types, as a scan reads them (every type is much slower on 26 MP)
        formats = None if self._show_all else self._reader.formats(self._profile)
        codes = scan_frame(frame, pixels, check_unreadable=False, formats=formats, look=look).detections
        now = time.monotonic()
        if not look.active:
            self._baseline = (pixels, now, codes)
        elif self._baseline is None or self._baseline[0] != pixels or now - self._baseline[1] >= BASELINE_EVERY_S:
            self._baseline = (pixels, now, scan_frame(frame, pixels, check_unreadable=False, formats=formats).detections)
        return VisionResult(frame.frame_id, preview, (frame.width, frame.height), detail=detail,
                            detail_rect=detail_rect, tuned=(codes, self._baseline[2]))


class SaveSignals(QObject):
    saved = Signal(object, str)    # SceneSaved, title
    failed = Signal(str, str)      # message, title


class SceneSaveTask(QRunnable):
    def __init__(self, signals, output_dir, scene, frame, panel_mode, details,
                 jpeg_quality, image_format="jpg", report=None, product="", trigger=""):
        super().__init__()
        self._signals = signals
        self._args = (output_dir, scene, frame, panel_mode, details, jpeg_quality, image_format)
        self._report = report            # capture_report.CaptureReport, or None for no report
        self._context = (product, trigger)

    def run(self):
        output_dir, scene, frame, panel_mode, details, quality, image_format = self._args
        label = scene.panel or next((b.sn for b in scene.boards if b.sn), "capture")
        when = datetime.now()
        try:
            saved = save_scene_capture(output_dir, scene, frame.bgr(best=True), panel_mode, details=details,
                                       image_format=image_format, jpeg_quality=quality, when=when)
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
