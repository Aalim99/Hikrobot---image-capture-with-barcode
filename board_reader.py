"""One scan of the boards in a frame: what the vision thread does with every
frame, and the self-test does once. No Qt here.

  1. decode the scan area straight-on (barcode_scanner.scan_frame)
  2. cut boards: find every board's outline, seeded by the SNs read
  3. boards that have an outline but no SN: turn each one upright by its
     outline and read it again (see BoardReader.read)
  4. lay the codes out on the boards (board_layout.build_scan)

Steps 1 and 3 read only the barcode types the product needs (see
barcode_scanner.formats_for): reading every type zxing-cpp knows takes most
of a scan's time on a 26 MP frame. While something is missing (no boards, a
board without SN, no panel code) every type is read once every
DISCOVER_EVERY_S, and an SN or panel code of another type found that way is
read on every scan from then on (BoardReader.formats).

Steps 1 and 3 decode the picture adjusted by the product's Barcode edit
settings (profile.look(), see barcode_image.py); the outlines in step 2 are
found on the camera's picture.
"""
import math
import time
from dataclasses import dataclass, field

from barcode_scanner import formats_for, reads_type, read_upright, scan_frame
from board_finder import find_separate_boards
from board_geometry import code_center
from board_layout import build_scan, dedupe_sn_codes
from board_rules import classify

UPRIGHT_BUDGET_S = 0.25    # per scan, for reading boards turned upright (always at least one board)
DISCOVER_EVERY_S = 3.0     # while something is missing, read every barcode type this often


@dataclass
class BoardRead:
    scan: object                        # board_layout.PanelScan
    detections: list                    # every code decoded, straight-on and upright
    outlines: list | None               # cut boards' outlines (None in panel mode)
    unreadable_rect: tuple | None = None
    upright: list = field(default_factory=list)   # boxes (BoardBox) of the boards read only once turned upright
    full: bool = False                  # every barcode type was looked for, not only the product's
    learned: list = field(default_factory=list)   # barcode types this scan found the product uses (new ones)


def _inside(pixels, point):
    left, top, w, h = pixels
    return left <= point[0] <= left + w and top <= point[1] <= top + h


def tilt_degrees(box) -> float:
    """A board's tilt from square, -45..45 degrees."""
    return (math.degrees(box.axis) + 45) % 90 - 45


class BoardReader:
    """Reads the boards in one frame after another; keeps whose turn it is to
    be turned upright next, and which barcode types each product uses."""

    def __init__(self):
        self._turn = 0
        self._last_full = None     # when every barcode type was last looked for (monotonic seconds)
        self._missing = True       # the last scan left something unread
        self._learned = {}         # profile name -> names of barcode types found beyond formats_for's

    def formats(self, profile):
        """The barcode types a scan of `profile` reads (None = every type)."""
        return formats_for(profile.board_code, profile.panel_enabled, sorted(self._learned.get(profile.name, ())))

    def read(self, frame, preview_bgr, scale, profile, pixels=None, probe=False, budget=None,
             show_all=False, now=None) -> BoardRead:
        """`preview_bgr` is the frame shrunk by `scale` (outlines are found on
        it); `pixels` the scan area in frame pixels, or None for all of it;
        `probe` adds the "barcode present but unreadable?" check; `show_all`
        (the *Show every barcode* setup aid) reads every barcode type."""
        now = time.monotonic() if now is None else now
        fast = self.formats(profile)
        full = fast is None or show_all or (
            self._missing and (self._last_full is None or now - self._last_full >= DISCOVER_EVERY_S))
        formats = None if full else fast
        if full:
            self._last_full = now

        size = (frame.width, frame.height)
        look = profile.look()      # Barcode edit: the decoder's copy of the picture only
        decoded = scan_frame(frame, pixels, check_unreadable=probe, formats=formats, look=look)
        detections = decoded.detections
        outlines = None if profile.panel_enabled else self._outlines(detections, preview_bgr, scale, profile, pixels)
        scan = build_scan(detections, profile, outlines, size)

        found, upright = self._read_upright(frame, scan, UPRIGHT_BUDGET_S if budget is None else budget, formats,
                                            look)
        if found:
            detections = detections + found
            scan = build_scan(detections, profile, outlines, size)
            if outlines is not None and any(len(b.sn_candidates) > 1 for b in scan.boards):
                # two SNs in one outline: boards that touch. The SNs just read
                # are seeds too, so the outlines can now tell them apart.
                outlines = self._outlines(detections, preview_bgr, scale, profile, pixels)
                scan = build_scan(detections, profile, outlines, size)

        self._missing = (not scan.boards or any(not b.sn for b in scan.boards)
                         or (profile.panel_enabled and scan.panel is None)
                         or len(scan.boards) < (profile.expected_boards or 0))
        learned = self._learn(scan, profile, fast)
        return BoardRead(scan, detections, outlines, None if found else decoded.unreadable_rect, upright,
                         full=formats is None, learned=learned)

    def _learn(self, scan, profile, fast):
        """Barcode types the product's SNs or panel code turned out to be that
        a normal scan does not read (e.g. a PDF417 panel code): read from now on."""
        if fast is None:
            return []
        codes = [b.sn_code for b in scan.boards if b.sn_code is not None]
        if scan.panel is not None:
            codes.append(scan.panel)
        known = self._learned.setdefault(profile.name, set())
        new = []
        for code in codes:
            name = code.symbology
            if name not in known and name not in new and not reads_type(fast, name):
                new.append(name)
        known.update(new)
        return new

    @staticmethod
    def _outlines(detections, preview_bgr, scale, profile, pixels):
        # cut boards on a plain background: every board's outline, seeded by
        # one code per board (its SN). The same SN read twice in one place
        # (two scan lines) is one seed: two would split its board in two;
        # the same SN on two boards (a real duplicate) stays two. Every code
        # read is passed too: the white label under it is board, not
        # background (a label right across a strip board would cut it in two).
        seeds = [code_center(d) for d in dedupe_sn_codes(classify(detections, profile).sn)]
        outlines = find_separate_boards(preview_bgr, scale, seeds, profile.background_tolerance, codes=detections)
        return [b for b in outlines if _inside(pixels, b.center)] if pixels else outlines

    def _read_upright(self, frame, scan, budget, formats=None, look=None):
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
            new = [d for d in read_upright(frame, board.box, formats=formats, look=look) if d.text not in known]
            if new:
                found.extend(new)
                boxes.append(board.box)
        return found, boxes
