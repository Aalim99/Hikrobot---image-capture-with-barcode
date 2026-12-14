"""Draw the board numbers, SNs and outlines onto a picture (the saved
"labeled" image), with the same colours as the live view:

  green  SN read          amber  SN typed by the operator
  red    SN not read      blue   the panel code

A board whose codes were read but none is an SN for the product shows the
code with "NOT AN SN" (see board_tracker: the profile's SN rule is off).
"""
import cv2
import numpy as np

COLOURS = {   # BGR
    "read": (94, 197, 34),
    "manual": (36, 165, 245),
    "none": (68, 68, 239),
    "conflict": (68, 68, 239),
    "panel": (255, 140, 79),
}
MAX_DIM = 3000   # the labeled copy is for looking at, not measuring


def _text(image, text, org, scale, colour, thickness):
    font = cv2.FONT_HERSHEY_SIMPLEX
    (w, h), base = cv2.getTextSize(text, font, scale, thickness)
    x, y = int(org[0]), int(org[1])
    x = max(0, min(x, image.shape[1] - w - 4))
    y = max(h + 4, min(y, image.shape[0] - base - 4))
    cv2.rectangle(image, (x - 4, y - h - 6), (x + w + 4, y + base + 2), colour, -1)
    cv2.putText(image, text, (x, y), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)


def board_label(board) -> str:
    """The text beside a board's number (plain ASCII: OpenCV's fonts have nothing else)."""
    if board.sn:
        return board.sn
    if board.source == "conflict":
        return "CONFLICT"
    if board.rejected:
        return f"{board.rejected[0][0]} - NOT AN SN"
    return "NOT READ"


def draw_scene(image_bgr, scene, max_dim: int = MAX_DIM):
    """A labeled copy of `image_bgr` (downscaled to max_dim)."""
    scale = min(1.0, max_dim / max(image_bgr.shape[:2]))
    out = cv2.resize(image_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image_bgr.copy()
    unit = max(out.shape[:2]) / 1000.0
    thick = max(2, int(round(2 * unit)))
    font_scale = 0.6 * unit

    for board in scene.boards:
        colour = COLOURS.get(board.source, COLOURS["none"])
        if board.box is not None:
            pts = (board.box.corners * scale).astype(np.int32)
            cv2.polylines(out, [pts], True, colour, thick + 1, cv2.LINE_AA)
            anchor = pts[np.argmin(pts[:, 0] + pts[:, 1])]       # the top-left-most corner
        else:
            anchor = np.array(board.center) * scale
        cx, cy = int(anchor[0] + 22 * unit), int(anchor[1] + 22 * unit)
        cv2.circle(out, (cx, cy), int(18 * unit), colour, -1, cv2.LINE_AA)
        cv2.putText(out, str(board.number), (int(cx - 9 * unit * len(str(board.number))), int(cy + 8 * unit)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.75 * unit, (255, 255, 255), thick, cv2.LINE_AA)
        label = board_label(board)
        _text(out, label, (cx + 24 * unit, cy + 8 * unit), font_scale, colour, max(1, thick - 1))

    if scene.panel:
        _text(out, f"PANEL  {scene.panel}", (14 * unit, 34 * unit), font_scale * 1.2, COLOURS["panel"], thick)
    return out
