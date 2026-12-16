"""A fake camera that renders a synthetic scene, for running the app with no
hardware attached (python main.py --demo).

Items cycle through the view with gaps in between, each carrying a barcode in
a *different place*, so the real detect -> countdown -> capture -> item-removed
flow can be exercised end to end - and so you have to draw the scan area in
the right spot, just like with the real camera.

It has the same interface as hik_camera.HikCamera.
"""
import time

import cv2
import numpy as np

import bottom_calibration
from app_paths import resource_dir
from frame import BGR, Frame

ASSETS = resource_dir() / "assets"

# serial -> where its label sits in the frame, as (centre x, centre y) fractions
DEMO_ITEMS = {
    "SN-DEMO-0001": (0.70, 0.30),
    "SN-DEMO-0002": (0.28, 0.62),
    "SN-DEMO-0003": (0.50, 0.46),   # Code128 label, wider
}
ITEM_VISIBLE_SECONDS = 9.0
GAP_SECONDS = 3.0
CYCLE = ITEM_VISIBLE_SECONDS + GAP_SECONDS
DEMO_FPS = 10

QR_FRACTION = 0.14           # QR label width as a fraction of frame width
LINEAR_FRACTION = 0.30       # Code128 label width (a linear code needs ~2px per bar)

_BOARD = (52, 92, 40)
_SOLDER = (168, 178, 182)


def _render_item(width, height, seed):
    """A dark bench with a green board covered in small components."""
    frame = np.full((height, width, 3), (28, 30, 34), dtype=np.uint8)
    mx, my = int(width * 0.06), int(height * 0.07)
    cv2.rectangle(frame, (mx, my), (width - mx, height - my), _BOARD, -1)
    cv2.rectangle(frame, (mx, my), (width - mx, height - my), (86, 128, 74), max(2, width // 600))

    rng = np.random.default_rng(seed)
    for _ in range(70):
        x = int(rng.integers(mx + 20, width - mx - 120))
        y = int(rng.integers(my + 20, height - my - 80))
        w = int(rng.integers(30, 130))
        h = int(rng.integers(20, 80))
        shade = int(rng.integers(20, 70))
        cv2.rectangle(frame, (x, y), (x + w, y + h), (shade, shade, shade + 8), -1)
        cv2.rectangle(frame, (x, y), (x + w, y + h), _SOLDER, 2)
    return frame


def _label_image(serial, frame_width):
    linear = ASSETS / f"{serial}-code128.png"
    path = linear if linear.exists() else ASSETS / f"{serial}.png"
    try:   # not cv2.imread: it cannot open a Windows path with non-ASCII letters in it
        img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    except OSError:
        return None
    if img is None:
        return None
    target_w = int(frame_width * (LINEAR_FRACTION if linear.exists() else QR_FRACTION))
    target_h = int(img.shape[0] * target_w / img.shape[1])
    interpolation = cv2.INTER_AREA if target_w < img.shape[1] else cv2.INTER_NEAREST
    return cv2.cvtColor(cv2.resize(img, (target_w, target_h), interpolation=interpolation),
                        cv2.COLOR_GRAY2BGR)


BOARDS_PER_BATCH = 6
SCENES = ("single", "panel", "cut")


def batch_serials(batch: int):
    """The SNs of demo batch N (8 digits, like the real labels)."""
    return [str(12349500 + batch * 10 + i) for i in range(BOARDS_PER_BATCH)]


def batch_panel_code(batch: int) -> str:
    return f"1234T56T7654321-{626 + batch:06d}"


class DemoCamera:
    """scene: "single" (one item at a time), "panel" (boards joined in a panel
    with a panel code) or "cut" (boards cut and scattered; every second batch
    has one damaged label, to try the click-to-enter flow)."""

    def __init__(self, width: int = 2736, height: int = 1824, scene: str = "single"):
        if scene not in SCENES:
            raise ValueError(f"unknown demo scene {scene!r} (use one of {SCENES})")
        self.scene_kind = scene
        self.width = width
        self.height = height
        self.actual_width = width
        self.actual_height = height
        self.connected = True
        self.error = None
        self.warnings = []
        self.model = "Demo camera"
        self.serial = "DEMO"
        self.pixel_format = BGR

        self._scenes = {}
        self._batches = {}
        for index, (serial, (cx, cy)) in enumerate(DEMO_ITEMS.items() if scene == "single" else ()):
            scene = _render_item(width, height, seed=index * 17)
            label = _label_image(serial, width)
            if label is not None:
                h, w = label.shape[:2]
                x, y = int(cx * width - w / 2), int(cy * height - h / 2)
                pad = max(8, width // 300)
                cv2.rectangle(scene, (x - pad, y - pad), (x + w + pad, y + h + pad), (255, 255, 255), -1)
                scene[y:y + h, x:x + w] = label
            self._scenes[serial] = scene

        self._empty = np.full((height, width, 3), (24, 26, 30), dtype=np.uint8)
        cv2.putText(self._empty, "DEMO - nothing in view", (int(width * 0.30), height // 2),
                    cv2.FONT_HERSHEY_SIMPLEX, width / 1400, (90, 96, 110), max(2, width // 900))
        self._start = time.time()

    def _current_serial(self):
        elapsed = time.time() - self._start
        if elapsed % CYCLE > ITEM_VISIBLE_SECONDS:
            return None
        return list(DEMO_ITEMS)[int(elapsed // CYCLE) % len(DEMO_ITEMS)]

    def _current_batch(self):
        elapsed = time.time() - self._start
        if elapsed % CYCLE > ITEM_VISIBLE_SECONDS:
            return None
        return int(elapsed // CYCLE)

    def _batch_image(self, batch):
        if batch not in self._batches:
            from synthetic_boards import cut_scene, panel_scene

            sns = batch_serials(batch)
            if self.scene_kind == "panel":
                image, _ = panel_scene(sns, batch_panel_code(batch), size=(self.width, self.height))
            else:
                damaged = (sns[2],) if batch % 2 else ()
                image, _ = cut_scene(sns, size=(self.width, self.height), unreadable=damaged, seed=batch + 1)
            self._batches = {batch: image}       # keep only the current one
        return self._batches[batch]

    def latest(self):
        now = time.time()
        if self.scene_kind == "single":
            serial = self._current_serial()
            data = self._empty if serial is None else self._scenes[serial]
        else:
            batch = self._current_batch()
            data = self._empty if batch is None else self._batch_image(batch)
        return Frame(data, BGR, frame_id=int(now * DEMO_FPS), timestamp=now)

    @property
    def title(self) -> str:
        return "Demo camera (synthetic)"

    def describe(self) -> str:
        return f"demo camera, {self.width}x{self.height}"

    def details(self) -> dict:
        return {"Camera": "Demo camera (synthetic)", "Pixel format": BGR}

    def open(self) -> bool:
        return True

    def reconfigure(self, settings) -> bool:
        return True

    def apply_settings(self, settings):
        pass

    def balance_once(self) -> bool:
        return True

    def close(self):
        pass


# ---------- the bottom camera, under the glass ----------

BOTTOM_SIZE = (2048, 1536)    # another resolution than the top one, as a bottom camera with fewer MP
BOTTOM_TURN_DEGREES = 2.0     # the two cameras are never quite square to each other
BOTTOM_COVER = 1.06           # the bottom camera sees a little more of the glass than the top one


def bottom_mapping(top_size, bottom_size=BOTTOM_SIZE):
    """3x3 matrix: a top-picture pixel -> where the demo bottom camera sees the
    same spot of the glass. Seen from below, left and right swap (a mirror);
    then scaled to the bottom camera's size, turned a little and centred."""
    tw, th = top_size
    bw, bh = bottom_size
    mirror = np.array([[-1.0, 0.0, tw], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    centre_top = np.array([[1.0, 0.0, -tw / 2], [0.0, 1.0, -th / 2], [0.0, 0.0, 1.0]])
    scale = min(bw / tw, bh / th) / BOTTOM_COVER
    angle = np.deg2rad(BOTTOM_TURN_DEGREES)
    turn = np.array([[scale * np.cos(angle), -scale * np.sin(angle), 0.0],
                     [scale * np.sin(angle), scale * np.cos(angle), 0.0], [0.0, 0.0, 1.0]])
    centre_bottom = np.array([[1.0, 0.0, bw / 2 + bw * 0.01], [0.0, 1.0, bh / 2 - bh * 0.015], [0.0, 0.0, 1.0]])
    return centre_bottom @ turn @ centre_top @ mirror


def underside(top_bgr):
    """The boards of a top picture as the bottom camera sees them: the same
    shapes, plain board underneath - the labels (and the parts) are on top.
    Everything a board encloses (label, parts) is painted board colour."""
    hsv = cv2.cvtColor(top_bgr, cv2.COLOR_BGR2HSV)
    green = (hsv[..., 1] > 60).astype(np.uint8)          # board colour (the background is grey or white)
    outside = 1 - green
    height, width = green.shape
    reach = np.zeros((height + 2, width + 2), np.uint8)
    cv2.floodFill(outside, reach, (0, 0), 2)             # what can be reached from the edge is not a board
    out = top_bgr.copy()
    out[outside == 1] = _BOARD                           # enclosed by board: label, parts
    board = (outside != 2).astype(np.uint8)
    contours, _ = cv2.findContours(board, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        if cv2.contourArea(contour) > 0.004 * width * height:
            _print_underside(out, cv2.minAreaRect(contour))
    return out


def _print_underside(picture, rect, text="BOTTOM"):
    """White print on a board's underside, drawn as the glass shows it from
    above: mirrored. Turned over (as the saved bottom crops are), it reads."""
    (cx, cy), (w, h), angle = rect
    if w < h:                                            # along the board's long side
        w, h, angle = h, w, angle - 90
    thickness = max(2, int(h / 40))
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 1.0, thickness)
    scale = 0.55 * w / tw
    thickness = max(2, int(thickness * scale))
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness)
    patch = np.zeros((th + base + 8, tw + 8), np.uint8)
    cv2.putText(patch, text, (4, th + 4), cv2.FONT_HERSHEY_SIMPLEX, scale, 255, thickness, cv2.LINE_AA)
    patch = cv2.flip(patch, 1)
    ph, pw = patch.shape
    turn = cv2.getRotationMatrix2D((pw / 2, ph / 2), -angle, 1.0)
    turn[:, 2] += (cx - pw / 2, cy - ph / 2)
    ink = cv2.warpAffine(patch, turn, (picture.shape[1], picture.shape[0])) > 128
    picture[ink] = (235, 235, 235)


class DemoBottomCamera:
    """The demo's bottom camera: the boards the top demo camera shows right
    now, seen from below through the glass (mirrored, labels gone), at another
    resolution, through bottom_mapping(). Same interface as HikCamera."""

    def __init__(self, top, size=BOTTOM_SIZE):
        self.top = top
        self.width, self.height = size
        self.actual_width, self.actual_height = size
        self.connected = False          # opened when a product needs it
        self.error = "not opened"
        self.warnings = []
        self.model = "Demo bottom camera"
        self.serial = "DEMO-BOTTOM"
        self.pixel_format = BGR
        self._made = (None, None)       # (top picture it was made from, bottom picture)

    def mapping(self):
        return bottom_mapping((self.top.width, self.top.height), (self.width, self.height))

    def calibration(self):
        """The demo cameras come calibrated: where the demo puts the boards is known."""
        tw, th = self.top.width, self.top.height
        points = [(tw * x, th * y) for x, y in ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9), (0.5, 0.5))]
        found = bottom_calibration.to_bottom(self.mapping(), points)
        return bottom_calibration.fit(list(zip(points, found)), (tw, th), (self.width, self.height),
                                      made="demo", top_serial=getattr(self.top, "serial", ""),
                                      bottom_serial=self.serial)

    def latest(self):
        if not self.connected:
            return None
        top = self.top.latest()
        if top is None:
            return None
        source, picture = self._made
        if source is not top.data:
            corner = tuple(int(c) for c in top.data[2, 2])
            picture = cv2.warpPerspective(underside(top.data), self.mapping(), (self.width, self.height),
                                          flags=cv2.INTER_AREA, borderValue=corner)
            self._made = (top.data, picture)
        now = time.time()
        return Frame(picture, BGR, frame_id=int(now * 3), timestamp=now)

    @property
    def title(self) -> str:
        return "Demo bottom camera (synthetic)"

    def describe(self) -> str:
        return f"demo bottom camera, {self.width}x{self.height}"

    def details(self) -> dict:
        return {"Camera": "Demo bottom camera (synthetic)", "Pixel format": BGR}

    def open(self) -> bool:
        self.connected, self.error = True, None
        return True

    def reconfigure(self, settings) -> bool:
        return self.open()

    def apply_settings(self, settings):
        pass

    def balance_once(self) -> bool:
        return self.connected

    def close(self):
        self.connected, self.error = False, "not opened"
