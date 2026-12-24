"""Which board in the bottom picture is which board in the top picture, found
from the boards themselves: no calibration.

Both cameras look at the same boards on the glass, so the boards lie in the
same pattern in both pictures. Two things have to be known:

  * The bottom camera looks up, so its picture is a mirror image. The operator
    flips / turns the bottom view (the buttons above the live view) until it
    looks like the top view. That is needed, not only nicer to look at: six
    equal boards in two rows look the same upside down, and only the operator
    can tell which end is which.
  * Then the bottom pattern is the top pattern moved, scaled and turned a
    little. Every such move that puts two top boards on two bottom boards is
    tried, and the one that puts the most boards on a board of the same shape
    wins.

Saving a bottom in the wrong SN's folder is worse than not saving it, so match()
refuses (MatchError, saying why) when fewer than most boards fit, when a second
move fits as many boards, or when the pattern fits only with the view turned.

From the pairs found comes the same mapping a calibration gives (top pixel ->
bottom pixel), fitted on the boards' corners, so each board's bottom outline is
its top outline, and a board not found in the bottom picture (one dark on dark)
still gets its place from the others.

A board that is about as wide as it is long (a round one) has no clear direction:
the rectangle drawn round it jumps to another angle from picture to picture, and
its corners say nothing. Only its middle and size are used then.
"""
import math
from dataclasses import dataclass

import cv2
import numpy as np

from bottom_calibration import to_bottom

MAX_TURN = 45.0            # degrees between the two views once they look the same
NEAR = 0.35                # a board's middle may be this far off, x its shorter side
AREA_RANGE = 1.7           # the same board's area may differ this much (x or /) after scaling
SCALE_RANGE = 1.35         # the boards' distances and their sizes must give the same scale, within this
LONG = 1.35                # longer than wide by this: its direction counts too
SAME_CORNERS = 0.12        # corners this close (x the shorter side) are the same corners
MAX_TILT = 15.0            # degrees between the directions of the same board
PAIRS_TRIED = 40           # pairs of top boards tried, those furthest apart first
MAX_CORNER_ERROR = 0.15    # mean corner error allowed, x the boards' shorter side
HOMOGRAPHY_FROM = 4        # boards: from here the cameras' tilt is fitted too
TURN_THE_VIEW = "rotate / flip the bottom view until it looks like the top view"


class MatchError(ValueError):
    """The boards could not be told apart for sure; the message says why."""


@dataclass(frozen=True)
class Match:
    h: np.ndarray          # 3x3: top picture px -> bottom picture px
    pairs: tuple           # (index of the top box, index of the bottom box)
    boards: int            # top boards there are

    def summary(self) -> str:
        placed = self.boards - len(self.pairs)
        return (f"matched with the top by the boards' places: {len(self.pairs)} of {self.boards} outlines found"
                + (f", {placed} placed from the others" if placed else ""))


def _shapes(boxes):
    """Per box: middle (complex), area, long-side direction (radians), long / short side."""
    middles = np.array([complex(*b.center) for b in boxes])
    areas = np.array([max(b.area, 1.0) for b in boxes])
    along = np.array([b.axis if b.size[0] >= b.size[1] else b.axis + math.pi / 2 for b in boxes])
    ratio = np.array([max(b.size) / max(min(b.size), 1.0) for b in boxes])
    return middles, areas, along, ratio


def _candidates(top, bottom, scale, short):
    """The moves z -> a z + c that put two top boards on two bottom boards at about
    `scale`, and most of the others near one."""
    n, m = len(top), len(bottom)
    pairs = sorted(((i, j) for i in range(n) for j in range(i + 1, n)), key=lambda p: -abs(top[p[1]] - top[p[0]]))
    k, l = (index.ravel() for index in np.indices((m, m)))
    k, l = k[k != l], l[k != l]
    moves = []
    for i, j in pairs[:PAIRS_TRIED]:
        if abs(top[j] - top[i]) < 1.0:
            continue
        a = (bottom[l] - bottom[k]) / (top[j] - top[i])
        keep = (np.abs(a) > scale / SCALE_RANGE) & (np.abs(a) < scale * SCALE_RANGE)
        moves.append(np.stack([a[keep], bottom[k][keep] - a[keep] * top[i]], axis=1))
    if not moves:
        return np.zeros((0, 2), complex)
    moves = np.concatenate(moves)
    # only those that put most of the boards near a board are worth a closer look
    kept = []
    for part in np.array_split(moves, len(moves) // 2000 + 1):
        off = np.abs(part[:, :1, None] * top[None, :, None] + part[:, 1:, None] - bottom[None, None, :])
        near = (off.min(axis=2) <= NEAR * np.abs(part[:, :1]) * short).sum(axis=1)
        kept.append(part[2 * near > n])
    return np.concatenate(kept)


def _score(a, c, top, bottom, short):
    """How a move fits: (pairs, mean distance off in shorter sides)."""
    (t_mid, t_area, t_along, t_ratio), (b_mid, b_area, b_along, b_ratio) = top, bottom
    off = np.abs((a * t_mid + c)[:, None] - b_mid[None, :]) / (abs(a) * short[:, None])
    area = b_area[None, :] / (t_area[:, None] * abs(a) ** 2)
    tilt = np.abs((t_along[:, None] + np.angle(a) - b_along[None, :] + math.pi / 2) % math.pi - math.pi / 2)
    longish = (t_ratio[:, None] > LONG) & (b_ratio[None, :] > LONG)
    fits = ((off <= NEAR) & (area < AREA_RANGE) & (area > 1 / AREA_RANGE)
            & (~longish | (tilt <= math.radians(MAX_TILT))))
    off = np.where(fits, off, np.inf)
    pairs = []
    for i in range(len(t_mid)):
        j = int(np.argmin(off[i]))
        if np.isfinite(off[i, j]) and int(np.argmin(off[:, j])) == i:
            pairs.append((i, j))
    return tuple(pairs), (float(np.mean([off[p] for p in pairs])) if pairs else math.inf)


def _fit(top_boxes, bottom_boxes, pairs, a, c):
    """The mapping through the corners of the paired boards, and its mean corner error in px."""
    src, dst = [], []
    for i, j in pairs:
        corners = top_boxes[i].corners.astype(np.float64)
        moved = a * (corners[:, 0] + 1j * corners[:, 1]) + c
        other = bottom_boxes[j].corners.astype(np.float64)
        found = other[:, 0] + 1j * other[:, 1]
        # the same corner first: a box may be described from any of its corners
        shift = min(range(4), key=lambda s: float(np.abs(np.roll(found, s) - moved).sum()))
        found = np.roll(found, shift)
        # the rectangles lie differently round the board: only its middle is known
        middle = moved + (found.mean() - moved.mean())
        if np.abs(found - middle).mean() > SAME_CORNERS * abs(a) * min(top_boxes[i].size):
            found = middle
        src.append(corners)
        dst.append(np.column_stack([found.real, found.imag]))
    src, dst = np.concatenate(src), np.concatenate(dst)
    h = None
    if len(pairs) >= HOMOGRAPHY_FROM:
        h, _ = cv2.findHomography(src, dst, 0)
    if h is None or not np.all(np.isfinite(h)):
        solved, *_ = np.linalg.lstsq(np.column_stack([src, np.ones(len(src))]), dst, rcond=None)
        h = np.vstack([solved.T, (0.0, 0.0, 1.0)])
    return h, float(np.mean(np.linalg.norm(to_bottom(h, src) - dst, axis=1)))


def match(top_boxes, bottom_boxes) -> Match:
    """Pair the boards of the two pictures. `top_boxes` / `bottom_boxes` are
    BoardBoxes (their real edges, no buffer), the views turned to look the
    same. Raises MatchError saying why when it is not sure."""
    n, m = len(top_boxes), len(bottom_boxes)
    if not n:
        raise MatchError("no board outline in the top picture")
    if not m:
        raise MatchError("no board outline found in the bottom picture")
    top, bottom = _shapes(top_boxes), _shapes(bottom_boxes)
    short = np.array([max(min(b.size), 1.0) for b in top_boxes])
    scale = math.sqrt(float(np.median(bottom[1])) / float(np.median(top[1])))

    if n == 1:
        if m > 1:
            raise MatchError(f"1 board in the top picture but {m} outlines in the bottom picture")
        turn = float((bottom[2][0] - top[2][0] + math.pi / 2) % math.pi - math.pi / 2)
        if min(top[3][0], bottom[3][0]) <= LONG:      # about square: any side may be the long one
            turn = (turn + math.pi / 4) % (math.pi / 2) - math.pi / 4
        a = scale * complex(math.cos(turn), math.sin(turn))
        moves = np.array([[a, bottom[0][0] - a * top[0][0]]])
    else:
        moves = _candidates(top[0], bottom[0], scale, short)

    best, turned = ((), math.inf, None), ((), math.inf)
    seen = {}
    for a, c in moves:
        pairs, off = _score(a, c, top, bottom, short)
        if abs(math.degrees(np.angle(a))) > MAX_TURN:
            if (len(pairs), -off) > (len(turned[0]), -turned[1]):
                turned = (pairs, off)
            continue
        if pairs not in seen or off < seen[pairs][0]:
            seen[pairs] = (off, (a, c))
    for pairs, (off, move) in seen.items():
        if (len(pairs), -off) > (len(best[0]), -best[1]):
            best = (pairs, off, move)
    rival = max((len(p) for p in seen if not set(p) <= set(best[0])), default=0)

    pairs, off, move = best
    enough = len(pairs) >= (1 if n == 1 else 2) and 2 * len(pairs) > n
    if len(turned[0]) > len(pairs) and 2 * len(turned[0]) > n:
        raise MatchError(f"the boards lie turned in the bottom picture: {TURN_THE_VIEW}")
    if not enough:
        raise MatchError(f"the {m} outline{'s' if m != 1 else ''} in the bottom picture "
                         f"do{'es' if m == 1 else ''} not lie like the {n} board{'s' if n != 1 else ''} on top")
    if rival >= len(pairs):
        raise MatchError(f"only {len(pairs)} of {n} boards found in the bottom picture, and they fit the top "
                         "boards in more than one way")
    h, error = _fit(top_boxes, bottom_boxes, pairs, *move)
    if error > MAX_CORNER_ERROR * abs(move[0]) * float(np.median(short)):
        raise MatchError("the outlines in the bottom picture do not line up with the boards on top")
    return Match(h, pairs, n)
