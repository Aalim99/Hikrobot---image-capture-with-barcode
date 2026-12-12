"""Which barcode is what: board SN, panel code, or something else.

A label usually carries several codes (SN, part number, revision...). The
active profile decides which one is the board's serial number:

  * it must be the profile's code type (1D or 2D), and
  * it must match the profile's SN pattern.

The panel code is always 2D. When the board SN is also 2D, the SN pattern
decides first, and board_layout.py additionally requires the panel code to
sit outside every board.
"""
import re
from dataclasses import dataclass

_TWO_D = {"QRCODE", "MICROQRCODE", "RMQRCODE", "DATAMATRIX", "AZTEC", "PDF417",
          "COMPACTPDF417", "MICROPDF417", "MAXICODE", "QR", "MICROQR", "RMQR", "QRCODEMODEL2"}


def _normalise(symbology: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(symbology).upper())


def is_2d(symbology: str) -> bool:
    """True for matrix/stacked codes (QR, DataMatrix, Aztec, PDF417...)."""
    name = _normalise(symbology)
    return name in _TWO_D or name.startswith("QR")


@dataclass(frozen=True)
class Classified:
    sn: list
    panel: list
    other: list


def classify(detections, profile) -> Classified:
    sn_re = profile.sn_regex()
    panel_re = profile.panel_regex()
    want_2d = profile.board_code == "2d"
    sn, panel, other = [], [], []
    for det in detections:
        two_d = is_2d(det.symbology)
        if sn_re is not None and two_d == want_2d and sn_re.search(det.text):
            sn.append(det)
        elif profile.panel_enabled and two_d and (panel_re is None or panel_re.search(det.text)):
            panel.append(det)
        else:
            other.append(det)
    return Classified(sn, panel, other)
