"""Settings load/save for Project Sandwich, backed by settings.json.

The file is written whole and then swapped in, so a crash or power cut while
saving leaves the old file. One that cannot be read anyway is kept as
settings.json.bak, never overwritten.

"bottom_camera" holds the second camera, under the glass (the products that
have "Capture the bottom too" use it): its own device, exposure, Picture edit
settings and calibration. Its keys are merged one by one, so a setting added
to it later reaches an existing file too.
"""
import copy
import json
import os
from pathlib import Path

import app_log
from app_paths import app_dir

DEFAULT_SETTINGS = {
    "output_dir": str(Path.home() / "Barcode_Captures"),
    "camera_serial": "",          # "" = use the first Hikrobot camera found
    "exposure_auto": True,
    "exposure_us": 10000.0,       # used when exposure_auto is off
    "gain_auto": False,
    "gain_db": 0.0,               # used when gain_auto is off
    "white_balance": "camera",    # "camera" = leave as the camera has it, "auto", or "off"
    "gamma_override": False,      # False = leave gamma as the camera has it
    "gamma": 1.0,                 # used when gamma_override is on
    "rotate": 0,                  # the picture turned right by 0 / 90 / 180 / 270 degrees (orientation.py)...
    "flip": False,                # ... after swapping left and right
    "acquisition_fps": 10.0,      # cap; full-res 8-bit Bayer is ~26 MB/frame at 26 MP
    "auto_detect": True,          # find the boards and capture by itself; False = only when CAPTURE (F2) is pressed
    "capture_delay_seconds": 1.5,
    "barcode_lost_reset_seconds": 1.5,
    "image_format": "jpg",        # "jpg" or "png" (lossless, larger and slower to write)
    "jpeg_quality": 95,
    "picture": {},                # Picture edit (F4): sharpen, noise reduction... for the saved pictures (picture.py)
    "barcode_stable_reads": 2,
    "alerts_enabled": True,       # red banner when boards need the operator
    "alert_sound": True,          # ...and a beep
    "alert_delay_seconds": 2.0,   # how long a problem must last before the alert
    "show_all_barcodes": False,   # draw every code, not just the chosen SNs (for setting up rules)
    "duplicate_check": True,      # look for SNs captured twice
    "duplicate_scope": "all",     # "picture" (two boards in one picture) | "all" (and every earlier capture)
    "alert_modes": {},            # per kind of problem: "alert" | "hold" | "ignore" (see alerts.py; unset = "alert")
    "active_profile": "",
    "roi": None,                  # legacy: the scan area now lives in the product profile
}

BOTTOM_CAMERA_DEFAULTS = {
    "camera_serial": "",          # must be chosen: the bottom camera is never "the first one found"
    "exposure_auto": True,
    "exposure_us": 10000.0,
    "gain_auto": False,
    "gain_db": 0.0,
    "white_balance": "camera",
    "gamma_override": False,
    "gamma": 1.0,
    "rotate": 0,                  # turned and flipped to look like the top view: then the boards are
    "flip": False,                # matched with the top ones without a calibration (bottom_match.py)
    "acquisition_fps": 3.0,       # still pictures: leaves the USB bandwidth to the top camera
    "picture": {},                # Picture edit (F4) -> BOTTOM
    "calibration": None,          # which bottom pixels belong to which board (bottom_calibration.py)
}
DEFAULT_SETTINGS["bottom_camera"] = BOTTOM_CAMERA_DEFAULTS


def bottom_settings(settings: dict) -> dict:
    """The bottom camera's settings, every key present (a fresh dict)."""
    stored = settings.get("bottom_camera")
    return copy.deepcopy({**BOTTOM_CAMERA_DEFAULTS, **(stored if isinstance(stored, dict) else {})})


SETTINGS_PATH = app_dir() / "settings.json"


def load_settings() -> dict:
    log = app_log.get("config")
    data = {}
    if SETTINGS_PATH.exists():
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not a settings file")
        except (ValueError, OSError) as exc:    # ValueError: bad JSON, or not UTF-8 at all
            data = {}
            backup = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".bak")
            try:
                os.replace(SETTINGS_PATH, backup)
                log.warning("%s could not be read (%s): kept as %s, the default settings are used",
                            SETTINGS_PATH, exc, backup.name)
            except OSError:
                log.warning("%s could not be read (%s): the default settings are used", SETTINGS_PATH, exc)
    merged = {**DEFAULT_SETTINGS, **data}
    merged["bottom_camera"] = bottom_settings(merged)
    if merged != data:  # don't touch the file when nothing actually changed
        try:
            save_settings(merged)
        except OSError:
            log.exception("Could not write %s; the settings apply until the app is closed", SETTINGS_PATH)
    return merged


def save_settings(settings: dict) -> None:
    part = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".part")
    part.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(part, SETTINGS_PATH)


def profiles_path() -> Path:
    """profiles.json lives next to settings.json."""
    return SETTINGS_PATH.with_name("profiles.json")
