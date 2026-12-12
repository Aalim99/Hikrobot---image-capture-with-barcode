"""Settings load/save for the barcode capture app, backed by settings.json."""
import json
from pathlib import Path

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
    "acquisition_fps": 10.0,      # cap; full-res 8-bit Bayer is ~20 MB/frame
    "capture_delay_seconds": 1.5,
    "barcode_lost_reset_seconds": 1.5,
    "image_format": "jpg",        # "jpg" or "png" (lossless, larger and slower to write)
    "jpeg_quality": 95,
    "barcode_stable_reads": 2,
    "alerts_enabled": True,       # red banner when boards need the operator
    "alert_sound": True,          # ...and a beep
    "alert_delay_seconds": 2.0,   # how long a problem must last before the alert
    "show_all_barcodes": False,   # draw every code, not just the chosen SNs (for setting up rules)
    "alert_modes": {},            # per kind of problem: "alert" | "hold" | "ignore" (see alerts.py; unset = "alert")
    "active_profile": "",
    "roi": None,                  # legacy: the scan area now lives in the product profile
}

SETTINGS_PATH = app_dir() / "settings.json"


def load_settings() -> dict:
    data = {}
    if SETTINGS_PATH.exists():
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
        if not isinstance(data, dict):
            data = {}
    merged = {**DEFAULT_SETTINGS, **data}
    if merged != data:  # don't touch the file when nothing actually changed
        save_settings(merged)
    return merged


def save_settings(settings: dict) -> None:
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")


def profiles_path() -> Path:
    """profiles.json lives next to settings.json."""
    return SETTINGS_PATH.with_name("profiles.json")
