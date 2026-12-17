"""The saved picture, made sharper and clearer (Picture edit, F4).

One setting for every product, stored in settings.json under "picture". A
PictureLook says how to adjust the full-resolution colour picture just
before it is saved:

  denoise         0 off, 1 light, 2 strong: an edge-preserving (bilateral)
                  filter, so grain goes but edges and print stay
  even_light      0 off, up to 4: local contrast, brings out faint print and
                  markings, in shadow and in light alike (CLAHE on the lightness
                  only, so colours do not shift)
  brightness      -100..100 added to every pixel
  contrast        0.5..2 times, around mid-grey
  gamma           0.3..3: above 1 lifts the dark tones, below 1 darkens the light ones
  saturation      0..2: colour strength (0 = grey, 1 = as taken)
  sharpen         0..3: unsharp mask amount, on the brightness only (no colour fringes)
  sharpen_radius  0.5..3 px: the size of the detail sharpened

and the Beauty settings (beauty.py, just for fun): beauty_smooth, beauty_bright,
beauty_tone, beauty_blush, beauty_lips, beauty_eyes, beauty_big_eyes and
beauty_slim, done first, on the faces found in the picture only. The others are
applied in the order above (grain is removed before sharpening can make it
worse). The default changes nothing, and apply() then hands back the very
same picture, so the saved files are exactly what they were before.

Software can make edges crisper and grain quieter, but it cannot add detail
the lens and sensor never caught: focus, light and a short exposure come
first. The quality check (blur / exposure) keeps measuring the camera's own
picture, so sharpening never hides a focus problem.

Kernel sizes are in full-resolution frame pixels; `scale` shrinks them for a
downscaled copy (the live view), which is then an approximation.
"""
from dataclasses import asdict, dataclass, fields

import cv2

import beauty
from barcode_image import EVEN_LIGHT_TILE, tone_table

# denoise level -> (bilateral diameter in frame px, colour sigma, space sigma). Measured on a soft,
# grainy synthetic board (noise std 7): light brings the grain from 4.3 to 1.0 (1.8 with sharpen 1),
# strong to 0.6 (0.9), with the bar edges as steep as before. Fine print fainter than the colour
# sigma is smoothed too, so strong is for a grainy picture only.
DENOISE = {1: (7, 25.0, 3.0), 2: (9, 45.0, 4.0)}

# field -> (lowest, highest)
LIMITS = {"sharpen": (0.0, 3.0), "sharpen_radius": (0.5, 3.0), "denoise": (0, 2), "even_light": (0.0, 4.0),
          "brightness": (-100, 100), "contrast": (0.5, 2.0), "gamma": (0.3, 3.0), "saturation": (0.0, 2.0),
          **{"beauty_" + key: limits for key, limits in beauty.LIMITS.items()}}


@dataclass(frozen=True)
class PictureLook:
    sharpen: float = 0.0
    sharpen_radius: float = 1.0
    denoise: int = 0
    even_light: float = 0.0
    brightness: int = 0
    contrast: float = 1.0
    gamma: float = 1.0
    saturation: float = 1.0
    # Beauty (faces only, beauty.py)
    beauty_smooth: int = 0
    beauty_bright: int = 0
    beauty_tone: int = 0
    beauty_blush: int = 0
    beauty_lips: int = 0
    beauty_eyes: int = 0
    beauty_big_eyes: int = 0
    beauty_slim: int = 0

    @classmethod
    def from_dict(cls, data) -> "PictureLook":
        """Unknown keys are ignored; damaged values fall back to the default, numbers are kept in range."""
        if not isinstance(data, dict):
            return cls()
        default, values = cls(), {}
        for f in fields(cls):
            raw = data.get(f.name)
            if raw is None or isinstance(raw, bool):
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
        """Only what differs from the default ({} = the picture as the camera took it)."""
        default = asdict(PictureLook())
        return {key: value for key, value in asdict(self).items() if value != default[key]}

    @property
    def active(self) -> bool:
        """Changes the picture at all (a radius without sharpening changes nothing)."""
        return self.sharpen > 0 or bool(self.denoise) or self.even_light > 0 or self.brightness != 0 \
            or self.contrast != 1.0 or self.gamma != 1.0 or self.saturation != 1.0 or self.beauty

    @property
    def beauty(self) -> bool:
        """Any Beauty setting is on."""
        return beauty.active(self)

    def summary(self) -> str:
        """In words, for the live view, the log and log.txt: e.g. "noise reduction light, sharpen 1.2"."""
        parts = []
        if self.denoise:
            parts.append("noise reduction " + ("light" if self.denoise == 1 else "strong"))
        if self.even_light:
            parts.append(f"local contrast {self.even_light:g}")
        if self.brightness:
            parts.append(f"brightness {self.brightness:+d}")
        if self.contrast != 1.0:
            parts.append(f"contrast {self.contrast:g}")
        if self.gamma != 1.0:
            parts.append(f"gamma {self.gamma:g}")
        if self.saturation != 1.0:
            parts.append(f"colour {self.saturation:g}")
        if self.sharpen:
            parts.append(f"sharpen {self.sharpen:g}" + (f" ({self.sharpen_radius:g} px)"
                                                        if self.sharpen_radius != 1.0 else ""))
        if self.beauty:
            parts.append(beauty.summary(self))
        return ", ".join(parts)


def apply(bgr, look: PictureLook, scale: float = 1.0):
    """`bgr` (uint8, 3 channels) adjusted by `look`.

    The same array comes back when the look changes nothing. `scale` is the
    image's size relative to the full frame (the live view's is smaller)."""
    if look is None or not look.active:
        return bgr
    out = beauty.apply(bgr, look) if look.beauty else bgr
    if look.denoise in DENOISE:
        diameter, colour, space = DENOISE[look.denoise]
        diameter = int(round(diameter * scale)) | 1
        if diameter >= 3:
            out = cv2.bilateralFilter(out, diameter, colour, space * scale)
    if look.even_light > 0:
        tile = max(8.0, EVEN_LIGHT_TILE * scale)
        grid = (max(1, int(round(out.shape[1] / tile))), max(1, int(round(out.shape[0] / tile))))
        lab = cv2.cvtColor(out, cv2.COLOR_BGR2LAB)
        lab[:, :, 0] = cv2.createCLAHE(clipLimit=float(look.even_light), tileGridSize=grid).apply(lab[:, :, 0])
        out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    table = tone_table(look)
    if table is not None:
        out = cv2.LUT(out, table)
    if look.saturation != 1.0:
        grey = cv2.cvtColor(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        out = cv2.addWeighted(out, look.saturation, grey, 1.0 - look.saturation, 0)
    if look.sharpen > 0:
        sigma = look.sharpen_radius * scale
        if sigma >= 0.3:
            # the brightness' fine detail, added to all three colours alike: edges get
            # crisper and the colours keep their hue (no coloured fringes)
            grey = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
            blurred = cv2.GaussianBlur(grey, (0, 0), sigma)
            detail = cv2.addWeighted(grey, look.sharpen, blurred, -look.sharpen, 0, dtype=cv2.CV_16S)
            out = cv2.add(out, cv2.merge([detail, detail, detail]), dtype=cv2.CV_8U)
    return out
