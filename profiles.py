"""Product profiles: the per-product rules for reading a board or a panel.

Each product (board type) gets its own profile, picked in the header before
work starts:

  board_code       "1d" or "2d": which kind of code carries the board's SN
  sn_pattern       regular expression the SN must match (e.g. ^\\d{8}$)
  panel_enabled    the panel's own 2D code is required and names the folder
  panel_pattern    regular expression for the panel code ("" = any 2D code
                   that is not on a board)
  expected_boards  how many boards should be in view (0 = however many)
  scan_area        the box the operator drew, as 0..1 fractions
  geometry         board size/position relative to its SN label, learned
                   automatically from cut boards (see board_geometry.py)
  outline_buffer   extra space added round every board outline, on each
                   side, as a share of the board's shorter side (0.10 = 10%).
                   The outline on screen and the saved crop both include it.
  quality_ref      this product's normal sharpness / brightness, learned
                   from boards in good captures (see quality.py)
  barcode_image    how the picture is adjusted before its barcodes are
                   decoded (invert, sharpen...; see barcode_image.py), set
                   in Barcode edit. None = the camera's picture as it is
  capture_bottom   the bottom camera (under the glass) is captured with
                   every capture of this product, saved as ..._bottom

Stored in profiles.json next to the app (per machine, not tracked by git).
A broken file is kept as profiles.json.bak rather than silently replaced.
"""
import json
import os
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import quality
from app_paths import app_dir
from barcode_image import Look

PROFILES_PATH = app_dir() / "profiles.json"

BOARD_CODES = ("1d", "2d")
DEFAULT_OUTLINE_BUFFER = 0.10
MAX_OUTLINE_BUFFER = 0.5


_RUNS = re.compile(r"[0-9]+|[A-Z]+|[a-z]+|.", re.S)
_PLAIN = set("-_/:")    # literal outside a character class: left unescaped so the pattern stays readable


def pattern_for(text: str) -> str:
    """An SN pattern for codes shaped like `text`: the same digits, letters
    and other characters in the same places, e.g.
    1234B56B7654321-000008 -> ^\\d{4}[A-Z]\\d{2}[A-Z]\\d{7}-\\d{6}$
    Edit it by hand when the length can vary. "" for an empty text."""
    parts = []
    for run in _RUNS.finditer(text or ""):
        chunk = run.group()
        n = len(chunk)
        count = f"{{{n}}}" if n > 1 else ""
        if chunk[0] in "0123456789":
            parts.append(r"\d" + count)
        elif "A" <= chunk[0] <= "Z":
            parts.append("[A-Z]" + count)
        elif "a" <= chunk[0] <= "z":
            parts.append("[a-z]" + count)
        else:
            parts.append(chunk if chunk in _PLAIN else f"\\x{ord(chunk):02x}" if ord(chunk) < 32 else re.escape(chunk))
    return f"^{''.join(parts)}$" if parts else ""


def _compile(pattern):
    if not pattern:
        return None
    try:
        return re.compile(pattern)
    except re.error:
        return None


@dataclass
class Profile:
    name: str = "Default (8-digit SN)"
    board_code: str = "1d"
    sn_pattern: str = r"^\d{8}$"
    panel_enabled: bool = True
    panel_pattern: str = ""
    expected_boards: int = 0
    scan_area: list | None = None
    geometry: dict | None = None
    background_tolerance: float = 18.0
    outline_buffer: float = DEFAULT_OUTLINE_BUFFER   # extra space round each board, x its shorter side
    quality_ref: dict | None = None
    barcode_image: dict | None = None     # barcode_image.Look: a dict of what differs from the default
    capture_bottom: bool = False          # also capture the bottom camera (under the glass)
    notes: str = field(default="")

    # ---- rules ----

    def sn_regex(self):
        """Compiled SN pattern, or None when it is empty or invalid."""
        return _compile(self.sn_pattern)

    def panel_regex(self):
        return _compile(self.panel_pattern)

    def look(self) -> Look:
        """How the picture is adjusted for the barcode reader (Barcode edit)."""
        return Look.from_dict(self.barcode_image)

    def set_look(self, look: Look):
        self.barcode_image = look.to_dict() or None

    def sn_rule(self) -> str:
        """The SN rule in words, for messages: e.g. "2D code, pattern ^[A-Z0-9]+$"."""
        kind = "2D code" if self.board_code == "2d" else "1D barcode"
        return f"{kind}, pattern {self.sn_pattern}" if self.sn_pattern else f"{kind}, no pattern"

    def errors(self) -> list:
        problems = []
        if not self.name.strip():
            problems.append("The profile needs a name.")
        if self.board_code not in BOARD_CODES:
            problems.append("Board code type must be 1D or 2D.")
        if not self.sn_pattern:
            problems.append("The SN pattern is empty, so no barcode would count as a serial number.")
        elif self.sn_regex() is None:
            problems.append("The SN pattern is not a valid regular expression.")
        if self.panel_pattern and self.panel_regex() is None:
            problems.append("The panel pattern is not a valid regular expression.")
        if self.expected_boards < 0:
            problems.append("Expected boards cannot be negative.")
        return problems

    # ---- (de)serialisation ----

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in (data or {}).items() if k in known}
        profile = cls(**values)
        profile.name = str(profile.name)
        profile.board_code = profile.board_code if profile.board_code in BOARD_CODES else "1d"
        profile.sn_pattern = str(profile.sn_pattern or "")
        profile.panel_enabled = bool(profile.panel_enabled)
        profile.capture_bottom = profile.capture_bottom is True
        profile.panel_pattern = str(profile.panel_pattern or "")
        try:
            profile.expected_boards = max(0, int(profile.expected_boards))
        except (TypeError, ValueError):
            profile.expected_boards = 0
        try:
            profile.background_tolerance = float(profile.background_tolerance)
        except (TypeError, ValueError):
            profile.background_tolerance = 18.0
        try:
            buffer = float(profile.outline_buffer)
        except (TypeError, ValueError):
            buffer = DEFAULT_OUTLINE_BUFFER
        profile.outline_buffer = min(max(buffer, 0.0), MAX_OUTLINE_BUFFER) if buffer == buffer else DEFAULT_OUTLINE_BUFFER
        if not isinstance(profile.geometry, dict):
            profile.geometry = None
        if not (quality.current(profile.quality_ref) and isinstance(profile.quality_ref.get("history"), list)):
            profile.quality_ref = None   # damaged, or learned with an older focus measure: learned again
        if not (isinstance(profile.scan_area, list) and len(profile.scan_area) == 4):
            profile.scan_area = None
        profile.set_look(profile.look())      # damaged or out-of-range values: cleaned, defaults dropped
        return profile


class ProfileStore:
    def __init__(self, profiles, active, path=None):
        self.path = Path(path) if path else PROFILES_PATH
        self.profiles = list(profiles) or [Profile()]
        self.active = active if any(p.name == active for p in self.profiles) else self.profiles[0].name

    @classmethod
    def load(cls, path=None, legacy_roi=None) -> "ProfileStore":
        """Read profiles.json, creating it with one example profile if missing.

        legacy_roi is the scan area from an older settings.json; it is moved
        into the first profile so an existing setup keeps working.
        """
        path = Path(path) if path else PROFILES_PATH
        data = None
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or not isinstance(data.get("profiles"), list):
                    raise ValueError("not a profiles file")
            except (ValueError, OSError):
                try:
                    path.replace(path.with_name(path.name + ".bak"))
                except OSError:
                    pass
                data = None
        if data is None:
            first = Profile(scan_area=list(legacy_roi) if legacy_roi else None)
            store = cls([first], first.name, path)
            store.save()
            return store
        profiles = [Profile.from_dict(item) for item in data["profiles"] if isinstance(item, dict)]
        return cls(profiles, data.get("active", ""), path)

    def save(self):
        """Written whole, then swapped in: a crash or power cut while saving
        leaves the old file (this runs after every capture)."""
        payload = {"active": self.active, "profiles": [p.to_dict() for p in self.profiles]}
        part = self.path.with_name(self.path.name + ".part")
        part.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(part, self.path)

    # ---- access ----

    @property
    def names(self) -> list:
        return [p.name for p in self.profiles]

    @property
    def active_profile(self) -> Profile:
        return self.get(self.active)

    def get(self, name):
        for profile in self.profiles:
            if profile.name == name:
                return profile
        return self.profiles[0]

    def set_active(self, name):
        if name in self.names:
            self.active = name

    def put(self, profile: Profile, old_name=None):
        """Add or replace a profile (old_name supports renaming)."""
        target = old_name if old_name is not None else profile.name
        for i, existing in enumerate(self.profiles):
            if existing.name == target:
                self.profiles[i] = profile
                if self.active == target:
                    self.active = profile.name
                return
        self.profiles.append(profile)

    def remove(self, name):
        if len(self.profiles) <= 1:
            return
        self.profiles = [p for p in self.profiles if p.name != name]
        if self.active == name:
            self.active = self.profiles[0].name
