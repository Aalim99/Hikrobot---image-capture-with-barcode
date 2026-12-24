"""Barcode/QR decoding from a camera frame, with debounce.

The decoder backend is picked at import time, in preference order:

  zxing-cpp  broadest coverage (QR, DataMatrix, Code128, Code39, Aztec,
             PDF417, EAN/UPC...). Ships self-contained wheels, so it needs
             no extra system libraries - this is the one to have.
  pyzbar     ZBar. Good coverage but no DataMatrix, and on Windows its DLL
             needs the VC++ 2013 runtime installed, which often isn't.
  opencv     always present, but QR codes only.

Nothing here raises if a backend is missing: the app falls back and reports
which decoder is live, rather than refusing to start.

The camera frame is 20-26 MP, so the app decodes only the scan area the
operator drew (scan_frame) instead of the whole picture, and only the barcode
types the product needs (formats_for): on a 26 MP frame, reading every type
zxing-cpp knows takes about 9 times longer than reading every 1D type, most
of it spent looking for PDF417 and DataMatrix codes.
"""
from dataclasses import dataclass
from functools import lru_cache

import cv2

import app_log
import barcode_image

KNOWN_BACKENDS = ("zxing-cpp", "pyzbar", "opencv")

# The barcode types a normal scan reads (zxing-cpp names); see formats_for().
LINEAR_FORMATS = ("AllLinear",)              # every 1D type: a 1D SN
MATRIX_FORMATS = ("DataMatrix", "QRCode")    # a 2D SN, and the panel code


@dataclass(frozen=True)
class Detection:
    text: str
    rect: tuple  # (left, top, width, height) in frame pixels
    symbology: str
    # ((x, y) * 4) top-left, top-right, bottom-right, bottom-left in reading
    # order, so top-left -> top-right is the code's own direction. For a
    # linear code this is a thin quad along the bars' reading line.
    corners: tuple = ()


@dataclass(frozen=True)
class ScanResult:
    detections: list
    unreadable_rect: tuple | None  # a barcode is visible but cannot be decoded


def _new_linear_detector():
    """OpenCV's 1D barcode detector, if this build has it (4.8+)."""
    try:
        return cv2.barcode.BarcodeDetector()
    except (AttributeError, cv2.error):
        return None


_presence_detector = _new_linear_detector()


def locate_unreadable_barcode(frame_bgr):
    """Find a 1D barcode that is visibly present but could not be decoded.

    A linear barcode needs roughly 2 pixels per narrow bar to decode, so a
    small or blurred one is seen but not read. Call this only when decoding
    found nothing: it turns a silent non-detection into a message telling
    the operator to move the camera closer or zoom in.

    Returns (left, top, width, height) or None.
    """
    if _presence_detector is None:
        return None
    try:
        ok, corners = _presence_detector.detect(frame_bgr)
    except cv2.error:
        return None
    if not ok or corners is None or len(corners) == 0:
        return None
    return _rect_from_points(corners[0])


def _rect_from_points(points):
    xs = [int(p[0]) for p in points]
    ys = [int(p[1]) for p in points]
    left, top = min(xs), min(ys)
    return left, top, max(xs) - left, max(ys) - top


def _format_name(fmt):
    return getattr(fmt, "name", None) or str(fmt)


_formats_refused = False   # this zxing-cpp would not take a list of barcode types: every type is read


def _read_zxing(zxingcpp, gray, formats):
    global _formats_refused
    if formats is None or _formats_refused:
        return zxingcpp.read_barcodes(gray)
    try:
        return zxingcpp.read_barcodes(gray, formats=formats)
    except TypeError:   # an older zxing-cpp wants its own flags, not a list...
        results = zxingcpp.read_barcodes(gray)   # ...unless the picture is the trouble: then this raises too
        _formats_refused = True
        app_log.get("scanner").warning("This zxing-cpp cannot be told which barcode types to read, so it reads "
                                       "every type (slower); 'pip install -U zxing-cpp' makes scans faster")
        return results


def _make_zxing(zxingcpp):
    def decode(frame_bgr, formats=None):
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY) if frame_bgr.ndim == 3 else frame_bgr
        detections = []
        for result in _read_zxing(zxingcpp, gray, formats):
            text = result.text.strip()
            if not text:
                continue
            pos = result.position
            corners = [
                (pos.top_left.x, pos.top_left.y),
                (pos.top_right.x, pos.top_right.y),
                (pos.bottom_right.x, pos.bottom_right.y),
                (pos.bottom_left.x, pos.bottom_left.y),
            ]
            detections.append(Detection(text, _rect_from_points(corners), _format_name(result.format),
                                        tuple((float(x), float(y)) for x, y in corners)))
        return detections

    return decode


def _make_pyzbar(zbar_decode):
    def decode(frame_bgr, formats=None):   # pyzbar reads every type it knows
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY) if frame_bgr.ndim == 3 else frame_bgr
        detections = []
        for obj in zbar_decode(gray):
            try:
                text = obj.data.decode("utf-8").strip()
            except UnicodeDecodeError:
                continue
            if not text:
                continue
            r = obj.rect
            corners = tuple((float(p.x), float(p.y)) for p in getattr(obj, "polygon", ())[:4])
            detections.append(Detection(text, (r.left, r.top, r.width, r.height), obj.type,
                                        corners if len(corners) == 4 else ()))
        return detections

    return decode


def _make_opencv():
    qr_detector = cv2.QRCodeDetector()
    linear_detector = _new_linear_detector()

    def decode(frame_bgr, formats=None):   # QR codes (and 1D, with a recent OpenCV) only
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY) if frame_bgr.ndim == 3 else frame_bgr
        detections = []

        try:
            ok, texts, points, _ = qr_detector.detectAndDecodeMulti(gray)
        except cv2.error:
            ok, texts, points = False, [], None
        if ok and points is not None:
            for text, quad in zip(texts, points):
                text = (text or "").strip()
                if text:
                    detections.append(Detection(text, _rect_from_points(quad), "QRCODE",
                                                tuple((float(x), float(y)) for x, y in quad)))

        if linear_detector is not None:
            try:
                ok, texts, types, corners = linear_detector.detectAndDecodeMulti(gray)
            except cv2.error:
                ok = False
            if ok and corners is not None:
                for text, kind, quad in zip(texts, types, corners):
                    text = (text or "").strip()
                    if text:
                        detections.append(Detection(text, _rect_from_points(quad), kind or "LINEAR",
                                                    tuple((float(x), float(y)) for x, y in quad)))

        return detections

    return decode


def _select_backend():
    """(name, decode function, the zxingcpp module or None)."""
    try:
        import zxingcpp

        return "zxing-cpp", _make_zxing(zxingcpp), zxingcpp
    except ImportError:
        pass

    try:
        from pyzbar.pyzbar import decode as zbar_decode

        return "pyzbar", _make_pyzbar(zbar_decode), None
    except (ImportError, OSError):
        # pyzbar raises at import time when its ZBar DLL cannot be loaded
        pass

    return "opencv", _make_opencv(), None


BACKEND_NAME, _decode, _zxing = _select_backend()


def backend_description() -> str:
    if BACKEND_NAME == "zxing-cpp":
        return "zxing-cpp (QR, DataMatrix, Code128, Code39, EAN/UPC...)"
    if BACKEND_NAME == "pyzbar":
        return "pyzbar (QR, Code128, Code39, EAN/UPC - no DataMatrix)"
    return "OpenCV fallback (QR codes only - run 'pip install zxing-cpp' for more)"


def formats_for(board_code: str, panel_enabled: bool, extra=()):
    """The barcode types a scan of a product reads, for decode_detections():
    every 1D type for a 1D SN ("1d"), DataMatrix and QR for a 2D SN, plus
    DataMatrix and QR for the panel code in panel mode, plus `extra` (names
    of other types the product turned out to use, e.g. "PDF417").

    None (= every type) when the decoder cannot be told, i.e. it is not
    zxing-cpp or an older zxing-cpp that lacks these names."""
    if _zxing is None or _formats_refused:
        return None
    names = list(LINEAR_FORMATS if board_code == "1d" else MATRIX_FORMATS)
    if panel_enabled:
        names += MATRIX_FORMATS
    kinds = _zxing.BarcodeFormat
    values = []
    for name in dict.fromkeys(names):
        value = getattr(kinds, name, None)
        if value is None:
            return None
        values.append(value)
    for name in dict.fromkeys(extra):
        value = getattr(kinds, name, None)
        if value is not None and value not in values:
            values.append(value)
    return tuple(values)


@lru_cache(maxsize=32)
def _names_read(formats):
    return frozenset(kind.name for kind in _zxing.barcode_formats_list(formats))


def reads_type(formats, symbology: str) -> bool:
    """True when a read limited to `formats` (from formats_for) finds codes of
    type `symbology` (a Detection's), e.g. "MicroQRCode" is read with "QRCode".
    Always True for None (every type)."""
    if formats is None or _zxing is None:
        return True
    try:
        return symbology in _names_read(formats)
    except Exception:   # a zxing-cpp without barcode_formats_list: assume it is read
        return True


def decode_detections(frame_bgr, formats=None, look=None, mirrored=False) -> list[Detection]:
    """Decode every readable code in the image (BGR or grey), keeping its
    position. `formats` (from formats_for) limits the barcode types looked
    for; None looks for every type. `look` (barcode_image.Look) adjusts the
    decoder's copy of the picture first (the product's Barcode edit).
    `mirrored`: the picture was flipped (Frame.mirrored). Not every type can be
    read as a mirror image (a Data Matrix cannot), so it is flipped back for
    the decoder; the positions returned are in the picture given."""
    if look is not None and look.active:
        frame_bgr = barcode_image.apply(barcode_image.to_gray(frame_bgr), look)
    if not mirrored:
        return _decode(frame_bgr, formats)
    last = frame_bgr.shape[1] - 1
    return [Detection(d.text, (last + 1 - d.rect[0] - d.rect[2], *d.rect[1:]), d.symbology,
                      tuple((last - x, y) for x, y in d.corners))
            for d in _decode(cv2.flip(frame_bgr, 1), formats)]


def decode_barcodes(frame_bgr) -> list[str]:
    return [d.text for d in decode_detections(frame_bgr)]


def _shift(rect, dx, dy):
    left, top, width, height = rect
    return left + dx, top + dy, width, height


def scan_frame(frame, roi_pixels=None, check_unreadable=True, formats=None, look=None) -> ScanResult:
    """Decode the scan area of a Frame; positions come back in frame pixels.

    roi_pixels is (left, top, width, height) or None to scan the whole frame.
    Only the crop is debayered and decoded, so a small scan area is cheap
    and a thin 1D barcode keeps its full sensor resolution.

    check_unreadable adds the (slower) "is there a barcode I cannot read?"
    probe when nothing decoded. formats: see decode_detections; a barcode
    the probe sees is looked for with every type before it counts as
    unreadable, as it may just be of a type `formats` leaves out. look: see
    decode_detections; the probe looks at the camera's picture.
    """
    if roi_pixels is None:
        roi_pixels = (0, 0, frame.width, frame.height)
    image, (left, top, _w, _h) = frame.crop_bgr(roi_pixels)
    if image is None:
        return ScanResult([], None)

    decoded = decode_detections(image, formats, look, frame.mirrored)
    unreadable = None
    if not decoded and check_unreadable:
        found = locate_unreadable_barcode(image)
        if found is not None and formats is not None:
            decoded = decode_detections(image, None, look, frame.mirrored)
        if found is not None and not decoded:
            unreadable = _shift(found, left, top)
    detections = [
        Detection(d.text, _shift(d.rect, left, top), d.symbology,
                  tuple((x + left, y + top) for x, y in d.corners))
        for d in decoded
    ]
    return ScanResult(detections, unreadable)


def read_upright(frame, box, margin: float = 0.03, formats=None, look=None) -> list[Detection]:
    """Decode a board after turning it upright; positions come back in frame pixels.

    A 1D barcode is read along straight lines across the picture. A long,
    thin SN barcode tilted more than a few degrees is crossed by no line from
    end to end, so it is missed however sharp it is. Turning the board
    upright by its outline (`box`, a board_geometry.BoardBox) fixes that.
    Only the board's own rectangle of the frame is debayered. formats, look:
    see decode_detections.
    """
    import math

    from board_geometry import BoardBox, upright_transform

    # the frame area the upright picture is taken from: the box, grown as
    # upright_transform grows it
    grow = 1 + 2 * margin
    outer = BoardBox(box.center, (box.size[0] * grow, box.size[1] * grow), box.axis)
    x0, y0, x1, y1 = outer.bounds
    image, (left, top, _w, _h) = frame.crop_bgr(
        (int(math.floor(x0)), int(math.floor(y0)), int(math.ceil(x1 - x0)) + 2, int(math.ceil(y1 - y0)) + 2))
    if image is None:
        return []
    local = BoardBox((box.center[0] - left, box.center[1] - top), box.size, box.axis, box.source)
    matrix, out_w, out_h = upright_transform(local, margin)
    upright = cv2.warpAffine(image, matrix, (out_w, out_h), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    back = cv2.invertAffineTransform(matrix)

    def to_frame(x, y):
        return (float(back[0, 0] * x + back[0, 1] * y + back[0, 2] + left),
                float(back[1, 0] * x + back[1, 1] * y + back[1, 2] + top))

    found = []
    for d in decode_detections(upright, formats, look, frame.mirrored):
        quad = d.corners
        if not quad:  # a backend without corners: the rect's, in reading order
            x, y, w, h = d.rect
            quad = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
        corners = tuple(to_frame(x, y) for x, y in quad)
        found.append(Detection(d.text, _rect_from_points(corners), d.symbology, corners))
    return found


class StableBarcodeDetector:
    """Only reports a value once it has read the same code N times in a row.

    Guards against a single misread frame triggering a capture under the
    wrong serial number.
    """

    def __init__(self, required_matches: int = 2):
        self.required_matches = max(1, required_matches)
        self._last_value = None
        self._count = 0
        self.raw_detected = False  # whether the most recent update saw any code at all

    def update(self, frame_bgr):
        return self.update_from_texts(decode_barcodes(frame_bgr))

    def update_from_texts(self, texts):
        """Feed already-decoded values, so the caller can decode just once."""
        value = texts[0] if texts else None
        self.raw_detected = value is not None

        if value is None:
            self._last_value = None
            self._count = 0
            return None

        if value == self._last_value:
            self._count += 1
        else:
            self._last_value = value
            self._count = 1

        return value if self._count >= self.required_matches else None
