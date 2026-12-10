"""Find the outline of every board lying separately on a plain background.

Used when the boards are already cut (panel mode OFF). No teach step:

  1. The background colour is measured from the edge of the picture (the
     margin around the fixture), so it works on white today and on another
     plain colour later.
  2. Foreground = everything clearly different from it. Holes (white labels,
     shiny parts) are filled, small specks removed.
  3. A blob holding two or more SN codes is two boards touching: it is split
     with a watershed seeded at the codes.
  4. Blobs far from the typical board size (dust, a cable, a hand) are
     dropped. A board-sized blob with no readable code is still returned -
     that is how a board with a damaged label gets noticed.

Measured on boards cut out of a real panel photo and scattered on white at
random angles: every board found, IoU 0.995 against the true outline.

Works on a downscaled copy (the live preview) for speed; boxes come back in
full-frame pixels.

Joined boards (an uncut panel) are NOT separated here - see board_geometry
(learned geometry) for that case.
"""
import cv2
import numpy as np

from board_geometry import BoardBox

MIN_AREA_FRACTION = 0.0015   # of the picture: anything smaller is not a board
SIZE_RANGE = (0.35, 2.8)     # accepted area, relative to the typical board


def _background_colour(lab, strip: int):
    edge = np.concatenate([lab[:strip].reshape(-1, 3), lab[-strip:].reshape(-1, 3),
                           lab[:, :strip].reshape(-1, 3), lab[:, -strip:].reshape(-1, 3)])
    ref = np.median(edge, axis=0)
    # refine on the dominant colour only, so a fixture corner in view does not skew it
    close = edge[np.linalg.norm(edge - ref, axis=1) < 25]
    return np.median(close, axis=0) if len(close) > len(edge) * 0.2 else ref


def foreground_mask(image_bgr, tolerance: float = 18.0):
    """Uint8 mask (0/1) of everything that is not the plain background."""
    lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    h, w = lab.shape[:2]
    ref = _background_colour(lab, max(4, min(h, w) // 100))
    diff = (lab - ref) * np.array([0.6, 1.0, 1.0], np.float32)   # lighting changes L more than colour
    fg = (np.sqrt((diff ** 2).sum(axis=2)) > tolerance).astype(np.uint8)

    k = max(3, (min(h, w) // 250) | 1)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    contours, _ = cv2.findContours(fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(fg)
    cv2.drawContours(filled, contours, -1, 1, thickness=-1)
    k2 = max(3, (min(h, w) // 150) | 1)
    return cv2.morphologyEx(filled, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k2, k2)))


def _split_by_seeds(blob, seeds):
    """Watershed a blob holding several boards, one marker per seed."""
    dist = cv2.distanceTransform(blob, cv2.DIST_L2, 5)
    elevation = cv2.normalize(-dist, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    markers = np.zeros(blob.shape, np.int32)
    markers[blob == 0] = 1
    radius = max(2, int(min(blob.shape) * 0.01))
    for i, (x, y) in enumerate(seeds):
        cv2.circle(markers, (int(x), int(y)), radius, i + 2, -1)
    regions = cv2.watershed(cv2.cvtColor(elevation, cv2.COLOR_GRAY2BGR), markers)
    return [((regions == i + 2) & (blob > 0)).astype(np.uint8) for i in range(len(seeds))]


def find_separate_boards(image_bgr, scale: float, seeds=(), tolerance: float = 18.0):
    """Board boxes in full-frame pixels.

    image_bgr  downscaled picture (e.g. the live preview)
    scale      preview size / frame size
    seeds      SN code centres in full-frame pixels, ONE per board (used to split
               touching boards - passing every code on a label would split a
               board into pieces)
    """
    h, w = image_bgr.shape[:2]
    fg = foreground_mask(image_bgr, tolerance)
    seeds_small = [(x * scale, y * scale) for x, y in seeds
                   if 0 <= x * scale < w and 0 <= y * scale < h]

    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    min_area = MIN_AREA_FRACTION * h * w
    blobs = []   # (mask, seeded)
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] < min_area:
            continue
        blob = (labels == label).astype(np.uint8)
        inside = [s for s in seeds_small if blob[int(s[1]), int(s[0])]]
        if len(inside) >= 2:
            blobs.extend((part, True) for part in _split_by_seeds(blob, inside) if part.any())
        else:
            blobs.append((blob, bool(inside)))
    if not blobs:
        return []

    areas = np.array([float(b.sum()) for b, _ in blobs])
    seeded = areas[[s for _, s in blobs]] if any(s for _, s in blobs) else areas[areas > areas.max() * 0.2]
    typical = float(np.median(seeded))
    boxes = []
    for (blob, _), area in zip(blobs, areas):
        if not (SIZE_RANGE[0] * typical <= area <= SIZE_RANGE[1] * typical):
            continue
        contours, _ = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            continue
        contour = max(contours, key=cv2.contourArea)
        boxes.append(BoardBox.from_points(contour, source="outline").scaled(1.0 / scale))
    return boxes
