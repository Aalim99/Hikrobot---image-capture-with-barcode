"""The picture the barcode reader decodes, adjusted per product (Barcode edit).

Some labels read better after a little help: a noisy print, a blurred SN
barcode, glare on a glossy label, a dark laser-etched code. A product's
Look says how to adjust the grey image just before it is decoded:

  denoise     0 off, 1 light (3 px median), 2 strong (5 px: for 2D codes;
              it can smear the thin bars of a 1D barcode)
  even_light  0 off, up to 4: evens out glare and shadow (CLAHE clip limit)
  brightness  -100..100 added to every pixel
  contrast    0.5..3 times, around mid-grey
  gamma       0.3..3: above 1 lifts the dark tones, below 1 darkens the light ones
  sharpen     0..3: unsharp mask amount
  invert      light codes on a dark background read as dark on light

applied in that order. Only the decoder's copy changes: the live view, the
board outlines, the quality check and the saved pictures keep the camera's
picture.

zxing-cpp tries 2D codes (QR, DataMatrix) inverted by itself, but not 1D
barcodes: `invert` is what makes light bars on a dark surface readable, and
it stops ordinary dark-on-light 1D barcodes being read (Barcode edit shows
the codes read with and without the settings, so this is seen at once).

Kernel sizes are in full-resolution frame pixels; `scale` shrinks them for a
downscaled copy (the live preview), which is then an approximation.
"""
from dataclasses import asdict, dataclass, fields

import cv2
import numpy as np

SHARPEN_SIGMA = 1.5        # frame pixels: the blur the unsharp mask subtracts
EVEN_LIGHT_TILE = 256      # frame pixels per CLAHE tile
DENOISE_SIZES = {1: 3, 2: 5}

# field -> (lowest, highest) for numbers; invert is a bool
LIMITS = {"brightness": (-100, 100), "contrast": (0.5, 3.0), "gamma": (0.3, 3.0), "sharpen": (0.0, 3.0),
          "even_light": (0.0, 4.0), "denoise": (0, 2)}


@dataclass(frozen=True)
class Look:
    invert: bool = False
    brightness: int = 0
    contrast: float = 1.0
    gamma: float = 1.0
    sharpen: float = 0.0
    even_light: float = 0.0
    denoise: int = 0

    @classmethod
    def from_dict(cls, data) -> "Look":
        """Unknown keys are ignored; damaged values fall back to the default, numbers are kept in range."""
        if not isinstance(data, dict):
            return cls()
        default, values = cls(), {}
        for f in fields(cls):
            if f.name not in data:
                continue
            raw = data[f.name]
            if f.name == "invert":
                if isinstance(raw, bool):
                    values["invert"] = raw
                continue
            if isinstance(raw, bool):
                continue
            try:
                number = float(raw)
            except (TypeError, ValueError):
                continue
            if number != number:   # NaN
                continue
            low, high = LIMITS[f.name]
            number = min(max(number, low), high)
            kind = type(getattr(default, f.name))
            values[f.name] = int(round(number)) if kind is int else round(number, 2)
        return cls(**values)

    def to_dict(self) -> dict:
        """Only what differs from the default ({} = the camera's picture as it is)."""
        default = asdict(Look())
        return {key: value for key, value in asdict(self).items() if value != default[key]}

    @property
    def active(self) -> bool:
        return self != Look()

    def summary(self) -> str:
        """In words, for the live view and the log: e.g. "invert, sharpen 1.5"."""
        parts = []
        if self.denoise:
            parts.append("noise reduction " + ("light" if self.denoise == 1 else "strong"))
        if self.even_light:
            parts.append(f"even light {self.even_light:g}")
        if self.brightness:
            parts.append(f"brightness {self.brightness:+d}")
        if self.contrast != 1.0:
            parts.append(f"contrast {self.contrast:g}")
        if self.gamma != 1.0:
            parts.append(f"gamma {self.gamma:g}")
        if self.sharpen:
            parts.append(f"sharpen {self.sharpen:g}")
        if self.invert:
            parts.append("invert")
        return ", ".join(parts)


def tone_table(look: Look) -> np.ndarray | None:
    """Brightness, contrast and gamma as one 256-entry table; None when they change nothing."""
    if look.brightness == 0 and look.contrast == 1.0 and look.gamma == 1.0:
        return None
    x = np.arange(256, dtype=np.float32)
    x = (x - 128.0) * look.contrast + 128.0 + look.brightness
    x = np.clip(x, 0, 255) / 255.0
    x = np.power(x, 1.0 / look.gamma) * 255.0
    return np.clip(np.round(x), 0, 255).astype(np.uint8)


def apply(gray: np.ndarray, look: Look, scale: float = 1.0) -> np.ndarray:
    """`gray` (uint8, one channel) the way the barcode reader sees it.

    The same array comes back when the look changes nothing. `scale` is the
    image's size relative to the full frame (the preview is smaller)."""
    if not look.active:
        return gray
    out = gray
    size = DENOISE_SIZES.get(look.denoise, 0)
    if size:
        size = int(round(size * scale)) | 1          # odd, as medianBlur needs
        if size >= 3:
            out = cv2.medianBlur(out, size)
    if look.even_light > 0:
        tile = max(8.0, EVEN_LIGHT_TILE * scale)
        grid = (max(1, int(round(out.shape[1] / tile))), max(1, int(round(out.shape[0] / tile))))
        out = cv2.createCLAHE(clipLimit=float(look.even_light), tileGridSize=grid).apply(out)
    table = tone_table(look)
    if table is not None:
        out = cv2.LUT(out, table)
    if look.sharpen > 0:
        sigma = SHARPEN_SIGMA * scale
        if sigma >= 0.3:
            blurred = cv2.GaussianBlur(out, (0, 0), sigma)
            out = cv2.addWeighted(out, 1.0 + look.sharpen, blurred, -look.sharpen, 0)
    if look.invert:
        out = cv2.bitwise_not(out)
    return out


def to_gray(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
