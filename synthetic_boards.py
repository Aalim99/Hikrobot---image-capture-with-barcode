"""Synthetic boards for demo mode and the tests.

Draws boards shaped like the real thing: a green PCB in portrait, with a
white label turned 90 degrees that carries the SN as a Code128 plus other
codes (part number, revision) that are NOT the SN - the same situation as a
real label, where the profile's rules must pick the right code.

  panel_scene()  boards joined in a panel: rails, routed slots and a 2D
                 panel code on the rail
  cut_scene()    boards cut and lying separately on a plain background,
                 optionally rotated
  strip_scene()  narrow strip boards whose white label runs right across
                 them, edge to edge, on a white tray

Each returns the image and the ground truth (SN, centre, size) so tests can
check what the app finds.
"""
import math

import cv2
import numpy as np

PCB = (60, 105, 45)          # BGR solder-mask green
PCB_EDGE = (80, 130, 66)
COPPER = (150, 175, 185)


def render_code(text, fmt="Code128", scale=2):
    """Grayscale image of a barcode with its quiet zone (uses zxing-cpp's writer)."""
    import zxingcpp

    fmt_enum = getattr(zxingcpp.BarcodeFormat, fmt)
    if hasattr(zxingcpp, "create_barcode"):
        barcode = zxingcpp.create_barcode(text, fmt_enum)
        image = np.array(zxingcpp.write_barcode_to_image(barcode, scale=scale))
    else:  # zxing-cpp 2.x
        image = np.array(zxingcpp.write_barcode(fmt_enum, text, width=0, height=0, quiet_zone=10))
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    if fmt == "Code128" and image.shape[0] > 30 * scale:
        image = image[: 30 * scale]   # a short bar height, like a real label
    return image.astype(np.uint8)


def make_label(sn, extras=("PN1000001",), readable=True, scale=2):
    """A white label (landscape) with the SN code at the bottom and other codes above it."""
    rows = [render_code(text, "Code128", scale) for text in extras]
    sn_code = render_code(sn, "Code128", scale)
    if not readable:
        # smeared / scratched: present but undecodable
        sn_code = cv2.GaussianBlur(sn_code, (0, 0), 6)
        sn_code[:, ::7] = 255
    rows.append(sn_code)
    width = max(r.shape[1] for r in rows) + 20
    pad = 8
    height = sum(r.shape[0] for r in rows) + pad * (len(rows) + 1) + 24
    label = np.full((height, width), 255, np.uint8)
    y = pad
    for r in rows:
        label[y:y + r.shape[0], 10:10 + r.shape[1]] = r
        y += r.shape[0] + pad
    cv2.putText(label, f"SN {sn}", (10, height - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 0, 1, cv2.LINE_AA)
    return label


def make_board(sn, size=None, readable=True, seed=0):
    """One portrait board with its label turned 90 degrees (codes read vertically)."""
    label = cv2.rotate(make_label(sn, readable=readable), cv2.ROTATE_90_COUNTERCLOCKWISE)
    lh, lw = label.shape
    w, h = size or (lw + 140, lh + 220)
    board = np.full((h, w, 3), PCB, np.uint8)
    rng = np.random.default_rng(seed)
    for _ in range(40):   # components
        x, y = int(rng.integers(5, w - 40)), int(rng.integers(5, h - 30))
        cw, ch = int(rng.integers(8, 34)), int(rng.integers(6, 24))
        shade = int(rng.integers(15, 60))
        cv2.rectangle(board, (x, y), (x + cw, y + ch), (shade, shade, shade + 6), -1)
    cv2.rectangle(board, (w - 26, 20), (w - 8, h - 20), COPPER, -1)     # edge connector
    cv2.rectangle(board, (0, 0), (w - 1, h - 1), PCB_EDGE, 2)
    lx, ly = 30, (h - lh) // 2
    board[ly:ly + lh, lx:lx + lw] = cv2.cvtColor(label, cv2.COLOR_GRAY2BGR)
    return board


def _paste(canvas, image, center, angle_deg=0.0):
    """Paste `image` centred at `center`, rotated; returns the four corners."""
    h, w = image.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle_deg, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos) + 2, int(h * cos + w * sin) + 2
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    rotated = cv2.warpAffine(image, m, (nw, nh), flags=cv2.INTER_LINEAR)
    mask = cv2.warpAffine(np.full((h, w), 255, np.uint8), m, (nw, nh), flags=cv2.INTER_NEAREST)
    x0, y0 = int(round(center[0] - nw / 2)), int(round(center[1] - nh / 2))
    region = canvas[y0:y0 + nh, x0:x0 + nw]
    sel = mask[: region.shape[0], : region.shape[1]] > 0
    region[sel] = rotated[: region.shape[0], : region.shape[1]][sel]


def board_at(sn, center, angle=0.0, size=(2736, 1824), background=(245, 245, 245), seed=1):
    """ONE board lying at `center` (a place of the bottom camera's calibration).
    Returns (image, truth) like cut_scene."""
    canvas = np.full((size[1], size[0], 3), background, np.uint8)
    board = make_board(sn, seed=seed)
    _paste(canvas, board, center, angle)
    return canvas, [{"sn": sn, "center": tuple(center), "size": (board.shape[1], board.shape[0]), "angle": angle}]


def cut_scene(sns, size=(2736, 1824), background=(245, 245, 245), cols=3, angles=None,
              unreadable=(), seed=1):
    """Boards lying separately on a plain background. Returns (image, truth)."""
    canvas = np.full((size[1], size[0], 3), background, np.uint8)
    rng = np.random.default_rng(seed)
    rows = math.ceil(len(sns) / cols)
    truth = []
    for i, sn in enumerate(sns):
        board = make_board(sn, readable=sn not in unreadable, seed=seed + i)
        angle = angles[i] if angles is not None else float(rng.uniform(-6, 6))
        cx = size[0] * (i % cols + 0.5) / cols
        cy = size[1] * (i // cols + 0.5) / rows
        _paste(canvas, board, (cx, cy), angle)
        truth.append({"sn": sn, "center": (cx, cy), "size": (board.shape[1], board.shape[0]), "angle": angle})
    return canvas, truth


def make_strip(sn, turned=True, length=500, seed=0):
    """A narrow strip board with its white label right across it, edge to edge:
    on a white tray the label looks like a gap cutting the board in two.
    `turned`: label turned 90 degrees (codes read along the strip), else
    the codes read across it."""
    label = make_label(sn)
    if turned:
        label = cv2.rotate(label, cv2.ROTATE_90_COUNTERCLOCKWISE)
    lh, lw = label.shape
    w, h = lw, lh + length
    board = np.full((h, w, 3), PCB, np.uint8)
    rng = np.random.default_rng(seed)
    for _ in range(25):   # components
        x, y = int(rng.integers(3, w - 24)), int(rng.integers(3, h - 18))
        shade = int(rng.integers(15, 60))
        cv2.rectangle(board, (x, y), (x + 20, y + 14), (shade, shade, shade + 6), -1)
    ly = int(rng.integers(length // 4, 3 * length // 4))
    board[ly:ly + lh, :] = cv2.cvtColor(label, cv2.COLOR_GRAY2BGR)
    return board


def strip_scene(sns, size=(2736, 1824), background=(245, 245, 245), angles=None, turned=True, seed=1):
    """Strip boards (make_strip) side by side on a plain tray. Returns (image, truth)."""
    canvas = np.full((size[1], size[0], 3), background, np.uint8)
    angles = angles if angles is not None else [0.0] * len(sns)
    truth = []
    for i, (sn, angle) in enumerate(zip(sns, angles)):
        board = make_strip(sn, turned=turned, seed=seed + i)
        cx, cy = size[0] * (i + 0.5) / len(sns), size[1] / 2
        _paste(canvas, board, (cx, cy), angle)
        truth.append({"sn": sn, "center": (cx, cy), "size": (board.shape[1], board.shape[0]), "angle": angle})
    return canvas, truth


def panel_scene(sns, panel_code="PANEL-0001", size=(2736, 1824), background=(245, 245, 245),
                cols=None, unreadable=(), seed=1, gap=18):
    """Boards joined in a panel with rails, slots and a QR panel code. Returns (image, truth)."""
    cols = cols or len(sns)
    rows = math.ceil(len(sns) / cols)
    boards = [make_board(sn, readable=sn not in unreadable, seed=seed + i) for i, sn in enumerate(sns)]
    bh, bw = boards[0].shape[:2]
    rail = 90
    pw = cols * bw + (cols + 1) * gap
    ph = rows * bh + (rows - 1) * gap + 2 * rail
    panel = np.full((ph, pw, 3), PCB, np.uint8)
    truth = []
    ox, oy = (size[0] - pw) // 2, (size[1] - ph) // 2
    for i, (sn, board) in enumerate(zip(sns, boards)):
        c, r = i % cols, i // cols
        x = gap + c * (bw + gap)
        y = rail + r * (bh + gap)
        # routed slots above/below each board, tabs left in the middle
        cv2.rectangle(panel, (x, y - 10), (x + bw // 2 - 20, y - 2), background, -1)
        cv2.rectangle(panel, (x + bw // 2 + 20, y - 10), (x + bw, y - 2), background, -1)
        cv2.rectangle(panel, (x, y + bh + 2), (x + bw, y + bh + 10), background, -1)
        panel[y:y + bh, x:x + bw] = board
        truth.append({"sn": sn, "center": (ox + x + bw / 2, oy + y + bh / 2), "size": (bw, bh), "angle": 0.0})
    qr = cv2.cvtColor(render_code(panel_code, "QRCode", 2), cv2.COLOR_GRAY2BGR)
    qy = (rail - qr.shape[0]) // 2
    panel[max(qy, 0):max(qy, 0) + qr.shape[0], pw - qr.shape[1] - 30:pw - 30] = qr[: rail]
    canvas = np.full((size[1], size[0], 3), background, np.uint8)
    canvas[oy:oy + ph, ox:ox + pw] = panel
    return canvas, truth
