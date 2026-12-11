"""Turn one scan's barcodes (+ any board outlines) into numbered boards.

Where the boards come from, best first:

  outlines   board_finder found each board's outline (cut boards on a plain
             background). Codes are assigned to the outline they sit in; an
             outline with no SN is a board whose label could not be read.
  learned    no outlines, but the profile has learned where a board sits
             relative to its SN label: each SN code places its board. In a
             regular row a gap the size of a board is a board whose SN was
             not read.
  codes      nothing else known: each SN code is one board, with no box
             (numbered and named, but no crop).

Reading order: rows from the top, left to right within a row; a board joins
a row when its centre is within half a board height of the row's centre.
"""
from dataclasses import dataclass, field

import numpy as np

import board_geometry
from board_rules import classify


@dataclass
class BoardObs:
    center: tuple
    box: object = None                 # BoardBox or None
    sn: str | None = None              # the SN chosen for this board in this scan
    sn_candidates: tuple = ()          # every distinct SN text found on it
    sn_code: object = None             # the Detection the SN came from
    codes: tuple = ()                  # every code on this board
    quality: object = None             # quality.Quality measured in this scan, or None


@dataclass
class PanelScan:
    boards: list                       # BoardObs, in reading order
    panel: object = None               # Detection of the panel code, or None
    panel_candidates: tuple = ()       # distinct panel texts seen
    codes: tuple = ()                  # every code decoded
    strategy: str = "codes"            # outlines | learned | codes
    frame_size: tuple = (0, 0)
    notes: tuple = field(default_factory=tuple)


def _board_scale(boards):
    sizes = [min(b.box.size) for b in boards if b.box is not None]
    if sizes:
        return float(np.median(sizes))
    lengths = [board_geometry.code_length(b.sn_code) for b in boards if b.sn_code is not None]
    return float(np.median(lengths)) if lengths else 50.0


def rows_of(boards):
    """Boards grouped into rows (top first), each row sorted left to right."""
    if not boards:
        return []
    heights = []
    for b in boards:
        if b.box is not None:
            left, top, right, bottom = b.box.bounds
            heights.append(bottom - top)
        elif getattr(b, "code_length", None):
            heights.append(b.code_length)
        elif getattr(b, "sn_code", None) is not None:
            heights.append(board_geometry.code_length(b.sn_code))
    tolerance = 0.5 * (float(np.median(heights)) if heights else 50.0)
    rows = []
    for board in sorted(boards, key=lambda b: b.center[1]):
        if rows and abs(board.center[1] - np.mean([r.center[1] for r in rows[-1]])) <= tolerance:
            rows[-1].append(board)
        else:
            rows.append([board])
    return [sorted(row, key=lambda b: b.center[0]) for row in rows]


def reading_order(boards):
    """Boards sorted into rows (top first), each row left to right."""
    return [b for row in rows_of(boards) for b in row]


def _dedupe_sn_codes(codes):
    """The same SN read twice in one scan (e.g. two scan lines) counts once."""
    kept = []
    for det in codes:
        cx, cy = board_geometry.code_center(det)
        if any(k.text == det.text and np.hypot(cx - board_geometry.code_center(k)[0],
                                               cy - board_geometry.code_center(k)[1])
               < board_geometry.code_length(k) for k in kept):
            continue
        kept.append(det)
    return kept


def _assign(boards, codes, sn_codes):
    for board in boards:
        inside = [d for d in codes if board.box.contains(board_geometry.code_center(d))]
        sns = [d for d in sn_codes if d in inside]
        texts = tuple(dict.fromkeys(d.text for d in sns))
        board.codes = tuple(inside)
        board.sn_candidates = texts
        if sns:
            board.sn_code = sns[0]
            board.sn = sns[0].text


def _fill_row_gaps(boards):
    """In a regular row of learned boxes, a board-sized gap is an unread board."""
    filled = list(boards)
    for row in rows_of(boards):
        if len(row) < 3:
            continue
        steps = np.diff([b.center[0] for b in row])
        pitch = float(np.median(steps))
        if pitch <= 0:
            continue
        for left, right, step in zip(row, row[1:], steps):
            missing = int(round(step / pitch)) - 1
            for k in range(1, missing + 1):
                f = k / (missing + 1)
                cx = left.center[0] + (right.center[0] - left.center[0]) * f
                cy = left.center[1] + (right.center[1] - left.center[1]) * f
                box = left.box.moved(cx - left.center[0], cy - left.center[1])
                filled.append(BoardObs(center=(cx, cy), box=box))
    return filled


def build_scan(detections, profile, outlines=None, frame_size=(0, 0)) -> PanelScan:
    """One scan's view of the boards; see the module docstring."""
    classified = classify(detections, profile)
    sn_codes = _dedupe_sn_codes(classified.sn)
    boards, strategy, notes = [], "codes", []

    if outlines:
        strategy = "outlines"
        boards = [BoardObs(center=b.center, box=b) for b in outlines]
        _assign(boards, detections, sn_codes)
        # an SN outside every outline (outline missed) still makes a board
        used = {id(b.sn_code) for b in boards if b.sn_code is not None}
        for det in sn_codes:
            if id(det) not in used and not any(b.box is not None and b.box.contains(board_geometry.code_center(det))
                                               for b in boards):
                boards.append(BoardObs(center=board_geometry.code_center(det), sn=det.text,
                                       sn_candidates=(det.text,), sn_code=det, codes=(det,)))
    elif profile.geometry and sn_codes:
        projected = [(det, board_geometry.project(profile.geometry, det)) for det in sn_codes]
        if all(box is not None for _, box in projected):
            strategy = "learned"
            boards = [BoardObs(center=box.center, box=box) for _, box in projected]
            boards = _fill_row_gaps(boards)
            _assign(boards, detections, sn_codes)
        else:
            notes.append("this barcode reader gives no code direction, so learned board positions cannot be used")
    if strategy == "codes":
        boards = [BoardObs(center=board_geometry.code_center(det), sn=det.text, sn_candidates=(det.text,),
                           sn_code=det, codes=(det,)) for det in sn_codes]

    # the panel code: 2D, matches the panel rule, and not on any board
    panel_codes = [d for d in classified.panel
                   if not any(b.box is not None and b.box.contains(board_geometry.code_center(d)) for b in boards)]
    panel_texts = tuple(dict.fromkeys(d.text for d in panel_codes))
    return PanelScan(
        boards=reading_order(boards),
        panel=panel_codes[0] if panel_codes else None,
        panel_candidates=panel_texts,
        codes=tuple(detections),
        strategy=strategy,
        frame_size=frame_size,
        notes=tuple(notes),
    )
