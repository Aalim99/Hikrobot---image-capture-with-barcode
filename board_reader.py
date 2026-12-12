"""One scan of the boards in a frame: what the vision thread does with every
frame, and the self-test does once. No Qt here.

  1. decode the scan area straight-on (barcode_scanner.scan_frame)
  2. cut boards: find every board's outline, seeded by the SNs read
  3. boards that have an outline but no SN: turn each one upright by its
     outline and read it again (see BoardReader.read)
  4. lay the codes out on the boards (board_layout.build_scan)
"""
import math
import time
from dataclasses import dataclass, field

from barcode_scanner import read_upright, scan_frame
from board_finder import find_separate_boards
from board_geometry import code_center
from board_layout import build_scan
from board_rules import classify

UPRIGHT_BUDGET_S = 0.25    # per scan, for reading boards turned upright (always at least one board)


@dataclass
class BoardRead:
    scan: object                        # board_layout.PanelScan
    detections: list                    # every code decoded, straight-on and upright
    outlines: list | None               # cut boards' outlines (None in panel mode)
    unreadable_rect: tuple | None = None
    upright: list = field(default_factory=list)   # boxes (BoardBox) of the boards read only once turned upright


def _inside(pixels, point):
    left, top, w, h = pixels
    return left <= point[0] <= left + w and top <= point[1] <= top + h


def tilt_degrees(box) -> float:
    """A board's tilt from square, -45..45 degrees."""
    return (math.degrees(box.axis) + 45) % 90 - 45


class BoardReader:
    """Reads the boards in one frame after another; keeps whose turn it is to
    be turned upright next."""

    def __init__(self):
        self._turn = 0

    def read(self, frame, preview_bgr, scale, profile, pixels=None, probe=False, budget=None) -> BoardRead:
        """`preview_bgr` is the frame shrunk by `scale` (outlines are found on
        it); `pixels` the scan area in frame pixels, or None for all of it;
        `probe` adds the "barcode present but unreadable?" check."""
        size = (frame.width, frame.height)
        decoded = scan_frame(frame, pixels, check_unreadable=probe)
        detections = decoded.detections
        outlines = None if profile.panel_enabled else self._outlines(detections, preview_bgr, scale, profile, pixels)
        scan = build_scan(detections, profile, outlines, size)

        found, upright = self._read_upright(frame, scan, UPRIGHT_BUDGET_S if budget is None else budget)
        if found:
            detections = detections + found
            scan = build_scan(detections, profile, outlines, size)
            if outlines is not None and any(len(b.sn_candidates) > 1 for b in scan.boards):
                # two SNs in one outline: boards that touch. The SNs just read
                # are seeds too, so the outlines can now tell them apart.
                outlines = self._outlines(detections, preview_bgr, scale, profile, pixels)
                scan = build_scan(detections, profile, outlines, size)
        return BoardRead(scan, detections, outlines, None if found else decoded.unreadable_rect, upright)

    @staticmethod
    def _outlines(detections, preview_bgr, scale, profile, pixels):
        # cut boards on a plain background: every board's outline, seeded by
        # one code per board (its SN)
        seeds = [code_center(d) for d in classify(detections, profile).sn]
        outlines = find_separate_boards(preview_bgr, scale, seeds, profile.background_tolerance)
        return [b for b in outlines if _inside(pixels, b.center)] if pixels else outlines

    def _read_upright(self, frame, scan, budget):
        """Codes on boards that have an outline but no SN yet, read with each
        board turned upright.

        A long, thin SN barcode on a board lying at an angle is missed when
        the picture is read straight-on, however sharp it is: no straight
        line across the picture crosses all of its bars. Each such board is
        turned upright by its own outline and read again. That costs time,
        so a scan spends at most `budget` seconds on it (always at least one
        board) and the next scan carries on where this one stopped: every
        board gets its turn, and the tracker adds the reads up across scans.
        """
        todo = [b for b in scan.boards if b.box is not None and not b.sn]
        if not todo:
            return [], []
        started = time.monotonic()
        first = self._turn % len(todo)
        found, boxes = [], []
        for i in range(len(todo)):
            if i and time.monotonic() - started >= budget:
                break
            self._turn = first + i + 1
            board = todo[(first + i) % len(todo)]
            known = {d.text for d in board.codes}
            new = [d for d in read_upright(frame, board.box) if d.text not in known]
            if new:
                found.extend(new)
                boxes.append(board.box)
        return found, boxes
