"""Find the outline of every board lying separately on a plain background.

Used when the boards are already cut (panel mode OFF). No teach step:

  1. The background colour is measured from the edge of the picture (the
     margin around the fixture), so it works on white today and on another
     plain colour later.
  2. Foreground = everything clearly different from it. Holes (white labels,
     shiny parts) are filled, small specks removed.
     A white label running right across a board is the colour of a white
     tray, so it would cut the board in two (and a third blob of the codes
     printed on it). Round every code read, the board on either side of the
     label is joined up again (bridge_codes) before blobs are counted.
  3. A blob holding two or more SN codes is two boards touching: it is split
     with a watershed seeded at the codes.
  4. Blobs far from the typical board size (dust, a cable, a hand) are
     dropped. A board-sized blob with no readable code is still returned -
     that is how a board with a damaged label gets noticed. A blob BIGGER
     than that lying wholly in the picture is kept too: another, bigger kind
     of board on the same tray (a hand or a cable comes in from the edge).

Measured on boards cut out of a real panel photo and scattered on white at
random angles: every board found, IoU 0.995 against the true outline.

Works on a downscaled copy (the live preview) for speed; boxes come back in
full-frame pixels.

Joined boards (an uncut panel) are NOT separated here - see board_geometry
(learned geometry) for that case.
"""
import math

import cv2
import numpy as np

from board_geometry import BoardBox, code_axis, code_center, code_length

MIN_AREA_FRACTION = 0.0015   # of the picture: anything smaller is not a board
SIZE_RANGE = (0.35, 2.8)     # accepted area, relative to the typical board
MAX_AREA_FRACTION = 0.25     # of the picture: a bigger blob is never a board (the background,
                             # wrongly told apart) - even lying wholly in the picture
LAB_WEIGHTS = (0.6, 1.0, 1.0)   # lighting changes L more than colour
BRIDGE_ALONG = 1.5           # the part of the picture round a code where a label is bridged,
BRIDGE_ACROSS = 1.2          # in code lengths: along its reading line and across it
PAD = 2                      # pixels round a blob's own part of the picture (the watershed
                             # turns the edge of the picture it is given into boundary)


def _background_colour(lab, strip: int):
    edge = np.concatenate([lab[:strip].reshape(-1, 3), lab[-strip:].reshape(-1, 3),
                           lab[:, :strip].reshape(-1, 3), lab[:, -strip:].reshape(-1, 3)]).astype(np.float32)
    ref = np.median(edge, axis=0)
    # refine on the dominant colour only, so a fixture corner in view does not skew it
    close = edge[np.linalg.norm(edge - ref, axis=1) < 25]
    return np.median(close, axis=0) if len(close) > len(edge) * 0.2 else ref


def _differs(lab, ref, tolerance):
    """Uint8 mask (0/1) of the pixels of `lab` (8-bit Lab) further than
    `tolerance` from the colour `ref`, L weighted less (LAB_WEIGHTS).

    Each channel is 8-bit, so its share of the distance comes from a
    256-entry table: the same numbers as working it out pixel by pixel,
    about 7 times faster."""
    values = np.arange(256, dtype=np.float32)
    squared = None
    for channel, background, weight in zip(cv2.split(lab), ref, LAB_WEIGHTS):
        share = cv2.LUT(channel, ((values - background) * np.float32(weight)) ** 2)
        squared = share if squared is None else cv2.add(squared, share)
    return (np.sqrt(squared) > tolerance).astype(np.uint8)


def foreground_mask(image_bgr, tolerance: float = 18.0):
    """Uint8 mask (0/1) of everything that is not the plain background."""
    lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
    h, w = lab.shape[:2]
    fg = _differs(lab, _background_colour(lab, max(4, min(h, w) // 100)), tolerance)

    k = max(3, (min(h, w) // 250) | 1)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    contours, _ = cv2.findContours(fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(fg)
    cv2.drawContours(filled, contours, -1, 1, thickness=-1)
    k2 = max(3, (min(h, w) // 150) | 1)
    return cv2.morphologyEx(filled, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k2, k2)))


def bridge_codes(fg, codes, scale):
    """Fill in the white label under each code read, so a board cut in two
    by a label across it is one blob again.

    A code's corners say where the label is, not how big it is (a linear
    code's corners are a thin line along its bars). So round each code a
    rectangle turned with it (BRIDGE_ALONG x BRIDGE_ACROSS code lengths) is
    looked at: the foreground in it plus the code itself, wrapped in its
    convex hull and kept inside that rectangle, becomes foreground. The two
    halves of a strip board and the codes between them become one straight
    piece no wider than the board; a label lying inside a board changes
    nothing (its hole is filled anyway).

    fg     uint8 0/1 mask, changed in place (the preview's size)
    codes  barcode_scanner.Detection, in full-frame pixels
    scale  preview size / frame size
    """
    h, w = fg.shape
    for det in codes:
        cx, cy = (v * scale for v in code_center(det))
        length = code_length(det) * scale
        if length < 2:
            continue
        axis = code_axis(det) or 0.0
        size = (length * BRIDGE_ALONG, length * BRIDGE_ACROSS)
        area = cv2.boxPoints(((cx, cy), size, math.degrees(axis))).astype(np.int32)
        x0, y0 = max(0, int(area[:, 0].min())), max(0, int(area[:, 1].min()))
        x1, y1 = min(w, int(area[:, 0].max()) + 1), min(h, int(area[:, 1].max()) + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        region = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillConvexPoly(region, area - (x0, y0), 1)
        ys, xs = np.nonzero(fg[y0:y1, x0:x1] & region)
        points = [np.stack([xs, ys], axis=1).astype(np.int32)]
        if det.corners:
            points.append((np.asarray(det.corners, np.float64) * scale - (x0, y0)).astype(np.int32))
        else:
            left, top, rw, rh = (v * scale for v in det.rect)
            points.append(np.array([[left, top], [left + rw, top], [left + rw, top + rh], [left, top + rh]],
                                   np.int32) - (x0, y0))
        hull = cv2.convexHull(np.concatenate(points))
        piece = np.zeros_like(region)
        cv2.fillConvexPoly(piece, hull, 1)
        fg[y0:y1, x0:x1] |= piece & region
    return fg


def _at_edge(blob, offset, width, height):
    """Whether the blob (its mask, placed at `offset`) touches the edge of a
    width x height picture."""
    x0, y0 = offset
    bh, bw = blob.shape
    return bool((x0 == 0 and blob[:, 0].any()) or (y0 == 0 and blob[0].any())
                or (x0 + bw >= width and blob[:, -1].any()) or (y0 + bh >= height and blob[-1].any()))


def _split_by_seeds(blob, seeds, radius):
    """Watershed a blob holding several boards, one marker per seed."""
    dist = cv2.distanceTransform(blob, cv2.DIST_L2, 5)
    elevation = cv2.normalize(-dist, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    markers = np.zeros(blob.shape, np.int32)
    markers[blob == 0] = 1
    for i, (x, y) in enumerate(seeds):
        cv2.circle(markers, (int(x), int(y)), radius, i + 2, -1)
    regions = cv2.watershed(cv2.cvtColor(elevation, cv2.COLOR_GRAY2BGR), markers)
    return [((regions == i + 2) & (blob > 0)).astype(np.uint8) for i in range(len(seeds))]


def find_separate_boards(image_bgr, scale: float, seeds=(), tolerance: float = 18.0, codes=()):
    """Board boxes in full-frame pixels.

    image_bgr  downscaled picture (e.g. the live preview)
    scale      preview size / frame size
    seeds      SN code centres in full-frame pixels, ONE per board (used to split
               touching boards - passing every code on a label would split a
               board into pieces)
    codes      every code read (barcode_scanner.Detection, full-frame pixels):
               the labels under them are filled in (bridge_codes)

    Each blob is worked on in its own part of the picture (its bounding box
    plus PAD), not the whole picture: the same outlines, several times faster.

    A blob bigger than SIZE_RANGE allows is still a board when it does not
    touch the edge of the picture (and is under MAX_AREA_FRACTION of it):
    boards of several sizes on one tray, e.g. a memory module 4 times the
    area of the labelled strips beside it.
    """
    h, w = image_bgr.shape[:2]
    fg = foreground_mask(image_bgr, tolerance)
    if codes:
        bridge_codes(fg, codes, scale)
    radius = max(2, int(min(h, w) * 0.01))     # of a seed's marker
    seeds_small = [(x * scale, y * scale) for x, y in seeds
                   if 0 <= x * scale < w and 0 <= y * scale < h]

    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    min_area = MIN_AREA_FRACTION * h * w
    blobs = []   # (mask of the blob's part of the picture, that part's top-left, seeded)
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] < min_area:
            continue
        left, top, width, height = (int(v) for v in stats[label, :4])
        x0, y0 = max(0, left - PAD), max(0, top - PAD)
        x1, y1 = min(w, left + width + PAD), min(h, top + height + PAD)
        blob = (labels[y0:y1, x0:x1] == label).astype(np.uint8)
        inside = [(x - x0, y - y0) for x, y in seeds_small
                  if x0 <= int(x) < x1 and y0 <= int(y) < y1 and blob[int(y) - y0, int(x) - x0]]
        if len(inside) >= 2:
            blobs.extend((part, (x0, y0), True) for part in _split_by_seeds(blob, inside, radius) if part.any())
        else:
            blobs.append((blob, (x0, y0), bool(inside)))
    if not blobs:
        return []

    areas = np.array([float(cv2.countNonZero(b)) for b, _, _ in blobs])
    seeded = areas[[s for _, _, s in blobs]] if any(s for _, _, s in blobs) else areas[areas > areas.max() * 0.2]
    typical = float(np.median(seeded))
    boxes = []
    for (blob, offset, _), area in zip(blobs, areas):
        if area < SIZE_RANGE[0] * typical:
            continue
        if area > SIZE_RANGE[1] * typical and (area > MAX_AREA_FRACTION * h * w or _at_edge(blob, offset, w, h)):
            continue
        contours, _ = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE, offset=offset)
        if not contours:
            continue
        contour = max(contours, key=cv2.contourArea)
        boxes.append(BoardBox.from_points(contour, source="outline").scaled(1.0 / scale))
    return boxes
