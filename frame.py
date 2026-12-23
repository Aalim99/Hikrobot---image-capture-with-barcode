"""One camera frame, plus the conversions the app needs from it.

The camera delivers a raw 8-bit Bayer mosaic (about 26 MB at full resolution
on the 26 MP MV-CH250-90VC). Converting all of that to BGR costs ~79 MB and
tens of milliseconds, so the app never does it unless it has to:

  crop_bgr()      debayers only the scan-area crop used for barcode decoding
                  (and the zoomed-in part of the live view)
  preview()       debayers + shrinks, for finding boards and measuring quality
  fast_preview()  the live view's picture, straight from the mosaic's colours
  bgr()           full-resolution conversion, only when a capture is saved

Frames from the demo camera are already BGR and skip the Bayer step.
"""
import cv2
import numpy as np

# GenICam names the 2x2 block at the top-left of the sensor; OpenCV's 4-letter
# constants use the same convention (its older 2-letter ones are reversed -
# tests/test_frame.py proves this mapping against synthetic mosaics).
BAYER_TO_BGR = {
    "BayerRG8": cv2.COLOR_BayerRGGB2BGR,
    "BayerGR8": cv2.COLOR_BayerGRBG2BGR,
    "BayerGB8": cv2.COLOR_BayerGBRG2BGR,
    "BayerBG8": cv2.COLOR_BayerBGGR2BGR,
}
# Edge-aware demosaicing for the image that gets saved. OpenCV only offers it
# under the older two-letter (reversed-convention) names, so RG maps to BG_EA etc.
# Measured as a small but consistent gain over bilinear (about 7% lower mean
# error on a synthetic fine-detail image) at no extra cost on a 20 MP frame.
BAYER_TO_BGR_EA = {
    "BayerRG8": cv2.COLOR_BayerBG2BGR_EA,
    "BayerGR8": cv2.COLOR_BayerGB2BGR_EA,
    "BayerGB8": cv2.COLOR_BayerGR2BGR_EA,
    "BayerBG8": cv2.COLOR_BayerRG2BGR_EA,
}
# Where red, green and blue sit in each 2x2 cell of the mosaic, as (row, column),
# for fast_preview(): GenICam names the top row of the cell, e.g. BayerBG8 is
# B G / G R. One of the two greens is enough for a picture on screen.
BAYER_PLANES = {
    "BayerRG8": ((0, 0), (0, 1), (1, 1)),
    "BayerBG8": ((1, 1), (0, 1), (0, 0)),
    "BayerGR8": ((0, 1), (0, 0), (1, 0)),
    "BayerGB8": ((1, 0), (0, 0), (0, 1)),
}
# The 2x2 cell itself, row by row (GenICam names its top row, then R and B are opposite).
BAYER_LAYOUT = {
    "BayerRG8": ("RG", "GB"),
    "BayerBG8": ("BG", "GR"),
    "BayerGR8": ("GR", "BG"),
    "BayerGB8": ("GB", "RG"),
}
MONO = "Mono8"
BGR = "BGR8"


class Frame:
    def __init__(self, data, pixel_format, frame_id=0, timestamp=0.0, mirrored=False):
        if pixel_format not in BAYER_TO_BGR and pixel_format not in (MONO, BGR):
            raise ValueError(f"unsupported pixel format: {pixel_format}")
        self.data = data
        self.pixel_format = pixel_format
        self.frame_id = frame_id
        self.timestamp = timestamp
        self.mirrored = mirrored      # flipped by the operator (orientation.py): text and codes are mirror images

    @property
    def width(self) -> int:
        return self.data.shape[1]

    @property
    def height(self) -> int:
        return self.data.shape[0]

    def _to_bgr(self, data, best=False):
        if self.pixel_format == BGR:
            return data
        if self.pixel_format == MONO:
            return cv2.cvtColor(data, cv2.COLOR_GRAY2BGR)
        table = BAYER_TO_BGR_EA if best else BAYER_TO_BGR
        return cv2.cvtColor(data, table[self.pixel_format])

    def bgr(self, best=False):
        """Full-resolution BGR image (large - call only when saving).

        best=True uses edge-aware demosaicing; use it for the image that is
        kept. Preview and barcode reading stay on the plain method.
        """
        return self._to_bgr(self.data, best)

    def crop_bgr(self, rect, best=False):
        """Debayer just `rect` = (left, top, width, height); best=True with the
        saved picture's edge-aware method (Picture edit shows those pixels).

        Returns (image, actual_rect). The rectangle is snapped outward to even
        pixels so the Bayer colour phase of the crop matches the sensor's, and
        clipped to the frame; add actual_rect's origin to any coordinate found
        in the crop to get frame coordinates.
        """
        left, top, width, height = rect
        # snap outward: floor the origin, ceil the far edge, so the crop always
        # covers what was asked for
        right = min(self.width, (left + width + 1) & ~1)
        bottom = min(self.height, (top + height + 1) & ~1)
        left = max(0, left) & ~1
        top = max(0, top) & ~1
        # an odd-sized frame edge: trim rather than hand OpenCV an odd mosaic
        right -= (right - left) & 1
        bottom -= (bottom - top) & 1
        if right <= left or bottom <= top:
            return None, (0, 0, 0, 0)
        crop = self.data[top:bottom, left:right]
        return self._to_bgr(np.ascontiguousarray(crop), best), (left, top, right - left, bottom - top)

    def preview(self, max_dim=1600):
        """BGR image shrunk so its longest edge is <= max_dim.

        Returns (image, scale) where scale = preview_size / frame_size.
        """
        return shrink(self._to_bgr(self.data), max_dim)

    def fast_preview(self, max_dim=1280):
        """RGB picture for the screen, shrunk so its longest edge is <= max_dim,
        about three times faster than preview() on a 26 MP Bayer frame: each
        colour is taken straight from its own pixels of the mosaic and shrunk,
        without debayering the whole frame first. For looking at, not for
        reading barcodes (that stays on preview() and crop_bgr()).

        Returns (rgb, scale) where scale = picture size / frame size.
        """
        if self.pixel_format not in BAYER_PLANES:
            bgr, scale = shrink(self._to_bgr(self.data), max_dim)
            return np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)), scale
        height, width = self.data.shape[:2]
        scale = min(1.0, max_dim / max(width, height))
        size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
        mosaic = self.data[:height & ~1, :width & ~1]      # whole 2x2 cells only
        planes = []
        for row, col in BAYER_PLANES[self.pixel_format]:  # R, G, B
            plane = mosaic[row::2, col::2]
            interpolation = cv2.INTER_AREA if size[0] <= plane.shape[1] else cv2.INTER_LINEAR
            planes.append(cv2.resize(plane, size, interpolation=interpolation))
        return cv2.merge(planes), scale


def shrink(bgr, max_dim):
    """`bgr` scaled down so its longest edge is <= max_dim: (image, scale)."""
    height, width = bgr.shape[:2]
    scale = min(1.0, max_dim / max(width, height))
    if scale < 1.0:
        size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
        bgr = cv2.resize(bgr, size, interpolation=cv2.INTER_AREA)
    return bgr, scale
