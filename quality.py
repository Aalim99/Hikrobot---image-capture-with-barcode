"""Image quality of each board in view: is it sharp, and is it exposed well?

  sharpness   focus score of the board's SN label, measured on the full
              resolution sensor pixels: the variance of the Laplacian
              divided by the variance of the grey levels. Dividing by the
              contrast keeps a change of light from looking like blur, and
              every board of a product carries the same kind of label, so
              the score is comparable from board to board. It is measured
              over the label's own area, turned with the code, using the
              isotropic Laplacian: a label lying at 45 degrees scores the
              same as a straight one (OpenCV's 3x3 kernel, used before 1.5,
              scored it about half as high - enough to look blurred).
  brightness  median grey level (0-255) over the board's outline
  clipped     share of the board's pixels that are burnt out (250 or more)

Without an outline (a joined panel before its board size is learned) the
exposure can only be measured round the white SN label, which says little
about the board: then only 'too dark' is judged, and such measurements do
not teach the reference.

A product's normal values (its reference) are learned from the boards of
captures that had no problems; boards are then judged against it:

  blurred      sharpness below half the reference
  too_dark     brightness below 60 % of the reference (always below 25)
  too_bright   brightness above 140 % of the reference
  overexposed  clipped 15 points above the reference (always above 30 %)

Until enough boards have been captured only the 'always' limits apply.
"""
from dataclasses import dataclass

import cv2
import numpy as np

CLIP_LEVEL = 250
DARK_ALWAYS = 25.0
CLIPPED_ALWAYS = 0.30
BLUR_RATIO = 0.5
DARK_RATIO = 0.6
BRIGHT_RATIO = 1.4
CLIPPED_EXTRA = 0.15
MIN_SAMPLES = 5            # boards before the learned reference is used
KEEP = 40
LABEL_MARGIN = 0.25        # measure focus on the SN code plus this much round it
MAX_FOCUS_DIM = 1200       # larger label crops are cut to their centre (cost, not accuracy)
# The isotropic 3x3 Laplacian: the same response to an edge at any angle.
LAPLACIAN = np.float32([[1, 4, 1], [4, -20, 4], [1, 4, 1]]) / 6
FOCUS_SCALE = 16.0         # keeps a straight label's score where OpenCV's 3x3 kernel put it
FOCUS_MEASURE = 2          # stored with a learned reference; one learned with another measure is learned again

MESSAGES = {
    "blurred": "image blurred - board or hand still moving? lens focus?",
    "too_dark": "image too dark - check the light or the exposure",
    "too_bright": "image too bright - check the light or the exposure",
    "overexposed": "image overexposed - white areas are burnt out",
}


@dataclass(frozen=True)
class Quality:
    sharpness: float | None      # None when the board's SN code was not found
    brightness: float
    clipped: float
    on_board: bool = True        # exposure measured over the board outline (not just round the label)


def _gray(image):
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image


def focus_score(image, mask=None) -> float:
    """Variance of the Laplacian over variance of the grey levels, inside
    `mask` (non-zero pixels) when one is given."""
    gray = _gray(image).astype(np.float32)
    if mask is None:
        values, inner = gray, None
    else:
        values = gray[mask > 0]
        # where the whole 3x3 neighbourhood is inside the mask
        inner = cv2.erode((mask > 0).astype(np.uint8), np.ones((3, 3), np.uint8),
                          borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0
    if values.size == 0:
        return 0.0
    variance = float(values.var())
    if variance < 4.0:           # a flat patch: nothing to focus on
        return 0.0
    response = cv2.filter2D(gray, cv2.CV_32F, LAPLACIAN, borderType=cv2.BORDER_REPLICATE)
    if inner is not None:
        response = response[inner]
        if response.size == 0:
            return 0.0
    return FOCUS_SCALE * float(response.var()) / variance


def exposure(image, mask=None) -> tuple:
    """(median grey level, share of pixels at CLIP_LEVEL or more)."""
    gray = _gray(image)
    values = gray[mask > 0] if mask is not None else gray.ravel()
    if values.size == 0:
        return 0.0, 0.0
    return float(np.median(values)), float(np.count_nonzero(values >= CLIP_LEVEL) / values.size)


def label_rect(det, frame_width, frame_height, margin=LABEL_MARGIN):
    left, top, width, height = det.rect
    grow_x, grow_y = width * margin, height * margin
    x0, y0 = max(0, int(left - grow_x)), max(0, int(top - grow_y))
    x1, y1 = min(frame_width, int(left + width + grow_x)), min(frame_height, int(top + height + grow_y))
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def label_quad(det, margin=LABEL_MARGIN):
    """The SN code plus `margin` round it, turned with the code: four (x, y)
    frame points, or None when the code's corners do not span an area (a
    reader that gives none, or only the line it read along)."""
    if len(det.corners) != 4:
        return None
    tl, tr, br, bl = (np.asarray(p, np.float64) for p in det.corners)
    along = ((tr - tl) + (br - bl)) / 2
    across = ((bl - tl) + (br - tr)) / 2
    length, thickness = float(np.hypot(*along)), float(np.hypot(*across))
    if length < 8 or thickness < 8:
        return None
    centre = (tl + tr + br + bl) / 4
    half_along, half_across = along * (0.5 + margin), across * (0.5 + margin)
    return np.array([centre - half_along - half_across, centre + half_along - half_across,
                     centre + half_along + half_across, centre - half_along + half_across])


def label_sharpness(frame, det) -> float | None:
    """Focus score of a code and the label round it, at full resolution."""
    quad = label_quad(det)
    if quad is None:
        rect = label_rect(det, frame.width, frame.height)
        if rect is None:
            return None
        crop, _ = frame.crop_bgr(rect)
        if crop is None or not crop.size:
            return None
        return focus_score(_centre_cut(crop, MAX_FOCUS_DIM))
    (x0, y0), (x1, y1) = np.floor(quad.min(axis=0)), np.ceil(quad.max(axis=0))
    crop, (left, top, _w, _h) = frame.crop_bgr((int(x0), int(y0), int(x1 - x0) + 1, int(y1 - y0) + 1))
    if crop is None or not crop.size:
        return None
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.round(quad - (left, top)).astype(np.int32)], 255)
    return focus_score(_centre_cut(crop, MAX_FOCUS_DIM), _centre_cut(mask, MAX_FOCUS_DIM))


def _centre_cut(image, max_dim):
    h, w = image.shape[:2]
    if max(h, w) <= max_dim:
        return image
    y0, x0 = max(0, (h - max_dim) // 2), max(0, (w - max_dim) // 2)
    return image[y0:y0 + max_dim, x0:x0 + max_dim]


def measure(frame, preview_bgr, scale, obs) -> Quality | None:
    """The quality of one observed board (board_layout.BoardObs).

    Sharpness comes from the SN code at full resolution (frame.crop_bgr),
    brightness from the board's outline on the preview; without an outline,
    from the area round the SN code."""
    sharpness = label_sharpness(frame, obs.sn_code) if obs.sn_code is not None else None

    h, w = preview_bgr.shape[:2]
    if obs.box is not None:
        corners = np.round(np.asarray(obs.box.corners) * scale).astype(np.int32)
    elif obs.sn_code is not None:
        rect = label_rect(obs.sn_code, frame.width, frame.height, margin=1.0)
        if rect is None:
            return None
        x, y, rw, rh = (v * scale for v in rect)
        corners = np.round([(x, y), (x + rw, y), (x + rw, y + rh), (x, y + rh)]).astype(np.int32)
    else:
        return None
    on_board = obs.box is not None
    x0, y0 = np.clip(corners.min(axis=0), 0, [w, h])
    x1, y1 = np.clip(corners.max(axis=0) + 1, 0, [w, h])
    if x1 <= x0 or y1 <= y0:
        return None
    region = preview_bgr[y0:y1, x0:x1]
    mask = np.zeros(region.shape[:2], np.uint8)
    cv2.fillPoly(mask, [corners - [x0, y0]], 255)
    brightness, clipped = exposure(region, mask)
    return Quality(sharpness, brightness, clipped, on_board)


def combine(samples) -> Quality | None:
    """Per-value median of a board's last few measurements (one jerky frame does not count)."""
    samples = [q for q in samples if q is not None]
    if not samples:
        return None
    sharp = [q.sharpness for q in samples if q.sharpness is not None]
    board = [q for q in samples if q.on_board]
    exposed = board or samples
    return Quality(float(np.median(sharp)) if sharp else None,
                   float(np.median([q.brightness for q in exposed])),
                   float(np.median([q.clipped for q in exposed])), bool(board))


def learn(samples, previous=None, keep: int = KEEP):
    """The product's reference: medians over the last `keep` good boards."""
    if not current(previous):
        previous = None
    history = list((previous or {}).get("history", []))
    history.extend({"sharpness": q.sharpness,
                    "brightness": q.brightness if q.on_board else None,
                    "clipped": q.clipped if q.on_board else None}
                   for q in samples if q is not None and (q.sharpness is not None or q.on_board))
    history = history[-keep:]
    if not history:
        return previous

    def median(name):
        values = [h[name] for h in history if h.get(name) is not None]
        return float(np.median(values)) if values else None

    return {"sharpness": median("sharpness"), "brightness": median("brightness"), "clipped": median("clipped"),
            "samples": len(history), "history": history, "focus": FOCUS_MEASURE}


def current(reference) -> bool:
    """A reference learned with today's focus measure (an older one's
    sharpness numbers are on another scale, so it is learned again)."""
    return isinstance(reference, dict) and reference.get("focus") == FOCUS_MEASURE


def ready(reference) -> bool:
    return bool(reference) and reference.get("samples", 0) >= MIN_SAMPLES


def issues(q: Quality | None, reference=None) -> tuple:
    """Issue names for one board, worst first."""
    if q is None:
        return ()
    found = []
    ref = reference if ready(reference) else {}
    if q.sharpness is not None and ref.get("sharpness") and q.sharpness < BLUR_RATIO * ref["sharpness"]:
        found.append("blurred")
    bright, clip = (ref.get("brightness"), ref.get("clipped")) if q.on_board else (None, None)
    if q.brightness < DARK_ALWAYS or (bright and q.brightness < DARK_RATIO * bright):
        found.append("too_dark")
    elif bright and q.brightness > BRIGHT_RATIO * bright:
        found.append("too_bright")
    if q.on_board and (q.clipped > CLIPPED_ALWAYS or (clip is not None and q.clipped > clip + CLIPPED_EXTRA)):
        found.append("overexposed")
    return tuple(found)


def focus_percent(q: Quality | None, reference) -> float | None:
    if q is None or q.sharpness is None or not ready(reference) or not reference.get("sharpness"):
        return None
    return 100.0 * q.sharpness / reference["sharpness"]
