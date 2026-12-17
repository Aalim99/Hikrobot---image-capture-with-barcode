"""Beauty (Picture edit -> Beauty): faces made a little nicer in the saved picture.

Just for fun, next to the PCB settings. The faces are found by YuNet, a small
face detector that ships with the app (assets/models, MIT licence, the model
OpenCV's own tests use) and runs in OpenCV's dnn module: no extra package.
YuNet gives each face's box and five points (eyes, nose tip, mouth corners);
every setting works from those:

  smooth     0..100  skin smoothing (eyes, brows and lips stay sharp)
  bright     0..100  lighter skin
  tone     -50..50   cooler (-) or warmer, rosier (+) skin
  blush      0..100  pink on the cheeks
  lips       0..100  redder, fuller lip colour
  eyes       0..100  brighter, crisper eyes
  big_eyes   0..100  larger eyes (a gentle local zoom)
  slim       0..100  slimmer cheeks and jaw (pushed gently inwards)

The two shape settings move pixels (one remap per face), the others change
colour through soft masks, so nothing has a hard edge. A picture with no face
in it comes back unchanged (the very same array).

Faces are found on a copy at most DETECT_MAX_SIDE px wide, so a 26 MP frame
costs about as much as the live view. When the model cannot be loaded (an
old OpenCV without FaceDetectorYN, a missing file) the settings do nothing and
that is logged once.
"""
import threading

import cv2
import numpy as np

import app_log
from app_paths import resource_dir

MODEL = resource_dir() / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
DETECT_MAX_SIDE = 1280        # faces are found on a copy this size at most
SCORE = 0.6                   # YuNet's confidence needed for a face
MIN_FACE = 24                 # px in the picture: smaller faces are left alone
SMOOTH_WIDTH = 360            # the skin is smoothed on a copy where the face is this wide

# field (on picture.PictureLook, after "beauty_") -> (lowest, highest)
LIMITS = {"smooth": (0, 100), "bright": (0, 100), "tone": (-50, 50), "blush": (0, 100), "lips": (0, 100),
          "eyes": (0, 100), "big_eyes": (0, 100), "slim": (0, 100)}
NAMES = {"smooth": "smooth", "bright": "bright", "tone": "tone", "blush": "blush", "lips": "lips",
         "eyes": "eyes", "big_eyes": "big eyes", "slim": "slim"}

_local = threading.local()    # one detector per thread: the save pool and the live feed run at once
_warned = []
LOG = app_log.get("beauty")


class Face:
    """One face, in picture px: box (x, y, w, h) and the five points."""

    def __init__(self, row):
        self.box = tuple(float(v) for v in row[:4])
        points = np.asarray(row[4:14], np.float32).reshape(5, 2)
        # YuNet: the person's right eye (left in the picture), left eye, nose tip, right / left mouth corner
        self.eye_r, self.eye_l, self.nose, self.mouth_r, self.mouth_l = points
        self.score = float(row[14]) if len(row) > 14 else 1.0

    @property
    def eye_distance(self) -> float:
        return max(1.0, float(np.hypot(*(self.eye_l - self.eye_r))))

    def scaled(self, factor):
        face = Face(np.zeros(15, np.float32))
        face.box = tuple(v * factor for v in self.box)
        face.eye_r, face.eye_l, face.nose, face.mouth_r, face.mouth_l = (
            p * factor for p in (self.eye_r, self.eye_l, self.nose, self.mouth_r, self.mouth_l))
        face.score = self.score
        return face


def _detector():
    detector = getattr(_local, "detector", None)
    if detector is None and not _warned:
        try:
            detector = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), SCORE, 0.3, 50)
        except (AttributeError, cv2.error) as exc:
            _warned.append(True)
            LOG.warning("Beauty is off: the face finder could not be loaded (%s)", exc)
            return None
        _local.detector = detector
    return detector


def available() -> bool:
    return _detector() is not None


def find_faces(bgr):
    """The faces in `bgr`, biggest first (empty when none, or no face finder)."""
    detector = _detector()
    if detector is None or bgr is None or bgr.size == 0:
        return []
    height, width = bgr.shape[:2]
    factor = min(1.0, DETECT_MAX_SIDE / max(height, width))
    small = bgr if factor >= 1.0 else cv2.resize(bgr, (max(1, int(width * factor)), max(1, int(height * factor))),
                                                 interpolation=cv2.INTER_AREA)
    detector.setInputSize((small.shape[1], small.shape[0]))
    try:
        _, rows = detector.detect(np.ascontiguousarray(small))
    except cv2.error as exc:
        LOG.debug("Face finder failed: %s", exc)
        return []
    if rows is None:
        return []
    faces = [Face(row).scaled(1.0 / factor) for row in rows]
    faces = [f for f in faces if f.box[2] >= MIN_FACE and f.box[3] >= MIN_FACE]
    return sorted(faces, key=lambda f: -f.box[2] * f.box[3])


def active(look) -> bool:
    return any(getattr(look, "beauty_" + key, 0) for key in LIMITS)


def summary(look) -> str:
    """e.g. "beauty: smooth 60, blush 30"."""
    parts = [f"{NAMES[key]} {getattr(look, 'beauty_' + key):+d}" if key == "tone"
             else f"{NAMES[key]} {getattr(look, 'beauty_' + key)}"
             for key in LIMITS if getattr(look, "beauty_" + key, 0)]
    return "beauty: " + ", ".join(parts) if parts else ""


# ---------------------------------------------------------------- masks

def _blob(shape, centre, radius):
    """A soft round spot: 1 in the middle, fading to 0 at `radius` (Gaussian)."""
    height, width = shape
    ys, xs = np.ogrid[:height, :width]
    d2 = (xs - centre[0]) ** 2 + (ys - centre[1]) ** 2
    return np.exp(-d2 / (2.0 * (radius / 2.0) ** 2)).astype(np.float32)


def _ellipse(shape, centre, axes, angle=0.0, feather=1.0):
    mask = np.zeros(shape, np.uint8)
    cv2.ellipse(mask, (int(round(centre[0])), int(round(centre[1]))),
                (max(1, int(round(axes[0]))), max(1, int(round(axes[1])))), angle, 0, 360, 255, -1)
    mask = mask.astype(np.float32) / 255.0
    if feather > 0.5:
        mask = cv2.GaussianBlur(mask, (0, 0), feather)
    return mask


def _skin(roi_bgr):
    """How skin-like each pixel is, 0..1 (YCrCb, with soft edges)."""
    ycrcb = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2YCrCb).astype(np.float32)
    cr, cb = ycrcb[:, :, 1], ycrcb[:, :, 2]
    cr_ok = np.clip((cr - 128.0) / 8.0, 0, 1) * np.clip((180.0 - cr) / 8.0, 0, 1)
    cb_ok = np.clip((cb - 70.0) / 8.0, 0, 1) * np.clip((135.0 - cb) / 8.0, 0, 1)
    return cr_ok * cb_ok


# ---------------------------------------------------------------- shape

def _warp(roi, face, look, origin):
    """Big eyes and slim, as one remap of the face's area."""
    s_eye = look.beauty_big_eyes / 100.0 * 0.32
    s_slim = look.beauty_slim / 100.0
    if not s_eye and not s_slim:
        return roi
    height, width = roi.shape[:2]
    xs, ys = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
    map_x, map_y = xs.copy(), ys.copy()
    d = face.eye_distance
    ox, oy = origin
    if s_eye:
        radius = 0.48 * d
        for eye in (face.eye_r, face.eye_l):
            cx, cy = eye[0] - ox, eye[1] - oy
            dx, dy = xs - cx, ys - cy
            r = np.sqrt(dx * dx + dy * dy)
            inside = r < radius
            k = np.where(inside, 1.0 - s_eye * (1.0 - (r / radius) ** 2) ** 2, 1.0)
            map_x += np.where(inside, dx * (k - 1.0), 0.0)
            map_y += np.where(inside, dy * (k - 1.0), 0.0)
    if s_slim:
        x, y, w, h = face.box
        mid_x = (face.eye_r[0] + face.eye_l[0]) / 2.0 - ox
        jaw_y = (face.mouth_r[1] + face.mouth_l[1]) / 2.0 - oy
        radius = 0.34 * w
        shift = 0.06 * w * s_slim
        for side in (-1, 1):
            cx = mid_x + side * 0.40 * w          # on the cheek, near the face's edge
            cy = jaw_y
            mx = cx - side * shift                 # where that point moves to (inwards)
            dx, dy = xs - cx, ys - cy
            # each pixel near c shows what lay further out: the full shift at c, none at `radius`
            falloff = np.maximum(1.0 - (dx * dx + dy * dy) / (radius * radius), 0.0) ** 2
            map_x += falloff * (cx - mx)
    return cv2.remap(roi, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


# ---------------------------------------------------------------- colour

def _colour(roi, face, look, origin):
    height, width = roi.shape[:2]
    shape = (height, width)
    ox, oy = origin
    d = face.eye_distance
    x, y, w, h = face.box
    eye_r = face.eye_r - (ox, oy)
    eye_l = face.eye_l - (ox, oy)
    mouth_r = face.mouth_r - (ox, oy)
    mouth_l = face.mouth_l - (ox, oy)
    mouth = (mouth_r + mouth_l) / 2.0
    mouth_w = max(4.0, float(np.hypot(*(mouth_l - mouth_r))))
    face_c = (x + w / 2.0 - ox, y + h * 0.55 - oy)

    face_area = _ellipse(shape, face_c, (w * 0.52, h * 0.62), feather=0.06 * w)
    skin = face_area * _skin(roi)
    skin = cv2.GaussianBlur(skin, (0, 0), max(1.0, 0.02 * w))
    keep_sharp = np.maximum.reduce([_blob(shape, eye_r, 0.55 * d), _blob(shape, eye_l, 0.55 * d),
                                    _ellipse(shape, mouth, (mouth_w * 0.65, mouth_w * 0.35), feather=0.08 * mouth_w)])
    smooth_mask = skin * (1.0 - np.clip(keep_sharp * 1.3, 0, 1))
    out = roi.astype(np.float32)

    if look.beauty_smooth:
        amount = look.beauty_smooth / 100.0
        factor = min(1.0, SMOOTH_WIDTH / max(w, 1.0))
        small = roi if factor >= 1.0 else cv2.resize(roi, (max(1, int(width * factor)), max(1, int(height * factor))),
                                                     interpolation=cv2.INTER_AREA)
        size = 9 if amount < 0.6 else 13
        soft = cv2.bilateralFilter(small, size, 20 + 50 * amount, size)
        soft = cv2.bilateralFilter(soft, size, 20 + 50 * amount, size)
        if soft.shape[:2] != roi.shape[:2]:
            soft = cv2.resize(soft, (width, height), interpolation=cv2.INTER_LINEAR)
        alpha = (smooth_mask * min(0.9, amount * 1.05))[:, :, None]
        out = out * (1.0 - alpha) + soft.astype(np.float32) * alpha

    lab = None
    if look.beauty_bright or look.beauty_tone or look.beauty_blush or look.beauty_lips or look.beauty_eyes:
        lab = cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_BGR2LAB).astype(np.float32)
        L, A, B = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]
        if look.beauty_bright:
            amount = look.beauty_bright / 100.0
            # lift the darker skin more than the lighter: brighter without washing out
            L += skin * amount * (12.0 + 0.18 * (255.0 - L))
            A -= skin * amount * 2.0
        if look.beauty_tone:
            t = look.beauty_tone / 50.0
            A += skin * t * 5.0
            B += skin * t * 7.0
        if look.beauty_blush:
            amount = look.beauty_blush / 100.0
            down = np.array([0.0, 0.62 * d], np.float32)
            out_r = (eye_r - eye_l) / d * 0.12 * d
            cheeks = np.maximum(_blob(shape, eye_r + down + out_r, 0.75 * d),
                                _blob(shape, eye_l + down - out_r, 0.75 * d)) * face_area
            A += cheeks * amount * 16.0
            B += cheeks * amount * 2.0
            L -= cheeks * amount * 3.0
        if look.beauty_lips:
            amount = look.beauty_lips / 100.0
            area = _ellipse(shape, mouth + (0, 0.06 * mouth_w), (mouth_w * 0.62, mouth_w * 0.38),
                            feather=0.06 * mouth_w)
            ring = face_area * (1.0 - _ellipse(shape, mouth, (mouth_w * 0.8, mouth_w * 0.55), feather=1))
            skin_a = float((A * ring).sum() / max(ring.sum(), 1.0))
            lip = area * np.clip((A - skin_a - 2.0) / 8.0, 0, 1)
            lip = cv2.GaussianBlur(lip, (0, 0), max(1.0, 0.03 * mouth_w))
            A += lip * amount * 18.0
            B += lip * amount * 4.0
            L -= lip * amount * 4.0
        if look.beauty_eyes:
            amount = look.beauty_eyes / 100.0
            eyes = np.maximum(_blob(shape, eye_r, 0.45 * d), _blob(shape, eye_l, 0.45 * d))
            detail = L - cv2.GaussianBlur(L, (0, 0), max(1.0, 0.04 * d))
            L += eyes * amount * (1.2 * detail + 8.0)
        lab = np.clip(lab, 0, 255).astype(np.uint8)
        out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR).astype(np.float32)
    return np.clip(out, 0, 255).astype(np.uint8)


def apply(bgr, look, faces=None):
    """`bgr` with the faces in it made nicer by `look`'s beauty settings. The
    same array comes back when nothing changes (no setting on, or no face)."""
    if look is None or not active(look):
        return bgr
    faces = find_faces(bgr) if faces is None else faces
    if not faces:
        return bgr
    out = bgr.copy()
    height, width = out.shape[:2]
    for face in faces:
        x, y, w, h = face.box
        pad_x, pad_y = 0.35 * w, 0.35 * h
        x0, y0 = max(0, int(x - pad_x)), max(0, int(y - pad_y))
        x1, y1 = min(width, int(x + w + pad_x) + 1), min(height, int(y + h + pad_y) + 1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        roi = out[y0:y1, x0:x1]
        changed = _colour(_warp(roi, face, look, (x0, y0)), face, look, (x0, y0))
        # fade the edit in at the area's border, so the area's edge never shows
        edge = np.zeros(roi.shape[:2], np.float32)
        margin = max(2, int(0.08 * min(roi.shape[:2])))
        edge[margin:-margin, margin:-margin] = 1.0
        edge = cv2.GaussianBlur(edge, (0, 0), margin / 2.0)[:, :, None]
        out[y0:y1, x0:x1] = np.clip(roi * (1.0 - edge) + changed * edge, 0, 255).astype(np.uint8)
    return out


def synthetic_face(size=(640, 480), noise=6.0, seed=1):
    """(picture, Face): a plain drawn face, skin-coloured with dark eyes and red
    lips, and the Face YuNet would give for it. For the tests and the
    self-test: the face finder itself is not asked (it wants a real face)."""
    width, height = size
    rng = np.random.default_rng(seed)
    image = np.full((height, width, 3), (70, 90, 60), np.uint8)              # a green-grey background
    cx, cy = width / 2.0, height / 2.0
    fw, fh = width * 0.30, height * 0.62
    cv2.ellipse(image, (int(cx), int(cy)), (int(fw / 2), int(fh / 2)), 0, 0, 360, (120, 150, 200), -1)  # skin
    d = fw * 0.42                                                            # eye distance
    eye_r, eye_l = (cx - d / 2, cy - fh * 0.10), (cx + d / 2, cy - fh * 0.10)
    for eye in (eye_r, eye_l):
        cv2.ellipse(image, (int(eye[0]), int(eye[1])), (int(d * 0.20), int(d * 0.10)), 0, 0, 360, (235, 235, 235), -1)
        cv2.circle(image, (int(eye[0]), int(eye[1])), int(d * 0.08), (40, 30, 30), -1)
    mouth_y = cy + fh * 0.22
    mouth_r, mouth_l = (cx - d * 0.38, mouth_y), (cx + d * 0.38, mouth_y)
    cv2.ellipse(image, (int(cx), int(mouth_y)), (int(d * 0.38), int(d * 0.12)), 0, 0, 360, (95, 90, 185), -1)  # lips
    nose = (cx, cy + fh * 0.05)
    if noise:
        image = np.clip(image + rng.normal(0, noise, image.shape), 0, 255).astype(np.uint8)
    row = [cx - fw / 2, cy - fh / 2, fw, fh, *eye_r, *eye_l, *nose, *mouth_r, *mouth_l, 0.99]
    return image, Face(np.asarray(row, np.float32))
