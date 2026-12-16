"""settings.json is per-machine runtime state. It must be created when
missing, but never rewritten when nothing changed - an unconditional
rewrite on every launch dirties the working tree and blocks git pull.
"""
import json

import config


def _use_temp_settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(config, "SETTINGS_PATH", path)
    return path


def test_creates_file_with_defaults_when_missing(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    settings = config.load_settings()

    assert path.exists()
    assert settings == config.DEFAULT_SETTINGS
    assert json.loads(path.read_text(encoding="utf-8")) == config.DEFAULT_SETTINGS


def test_does_not_rewrite_an_up_to_date_file(tmp_path, monkeypatch):
    _use_temp_settings(tmp_path, monkeypatch)
    config.load_settings()

    writes = []
    monkeypatch.setattr(config, "save_settings", lambda s: writes.append(s))
    config.load_settings()

    assert writes == [], "loading unchanged settings must not write the file"


def test_adds_newly_introduced_keys(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    path.write_text(json.dumps({"output_dir": "D:/Boards"}))

    settings = config.load_settings()

    assert settings["output_dir"] == "D:/Boards"  # user value kept
    assert settings["capture_delay_seconds"] == config.DEFAULT_SETTINGS["capture_delay_seconds"]
    assert json.loads(path.read_text(encoding="utf-8"))["output_dir"] == "D:/Boards"


def test_corrupt_file_falls_back_to_defaults(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    path.write_text("{not valid json")

    assert config.load_settings() == config.DEFAULT_SETTINGS


def test_a_file_that_cannot_be_read_is_kept_as_a_backup_not_overwritten(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    broken = b'{"output_dir": "D:/Boards", "jpeg_quality": 9\xff\xfe'    # cut off, and not even UTF-8
    path.write_bytes(broken)

    assert config.load_settings() == config.DEFAULT_SETTINGS
    assert (tmp_path / "settings.json.bak").read_bytes() == broken
    assert json.loads(path.read_text(encoding="utf-8")) == config.DEFAULT_SETTINGS


def test_a_save_cut_short_leaves_the_old_file(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    config.save_settings({"output_dir": "D:/Boards"})

    def power_cut(src, dst):
        raise OSError("power cut")

    monkeypatch.setattr(config.os, "replace", power_cut)
    try:
        config.save_settings({"output_dir": "E:/Other"})
    except OSError:
        pass
    assert json.loads(path.read_text(encoding="utf-8")) == {"output_dir": "D:/Boards"}


def test_a_settings_folder_that_cannot_be_written_does_not_stop_the_app(tmp_path, monkeypatch):
    _use_temp_settings(tmp_path, monkeypatch)

    def read_only(settings):
        raise PermissionError("read-only folder")

    monkeypatch.setattr(config, "save_settings", read_only)
    assert config.load_settings() == config.DEFAULT_SETTINGS


def test_non_object_json_falls_back_to_defaults(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    path.write_text("[1, 2, 3]")

    assert config.load_settings() == config.DEFAULT_SETTINGS


def test_scan_area_roundtrips_through_the_file(tmp_path, monkeypatch):
    _use_temp_settings(tmp_path, monkeypatch)
    settings = config.load_settings()
    assert settings["roi"] is None

    settings["roi"] = [0.25, 0.3, 0.4, 0.2]
    config.save_settings(settings)
    assert config.load_settings()["roi"] == [0.25, 0.3, 0.4, 0.2]


def test_the_bottom_cameras_settings_are_merged_key_by_key(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    path.write_text(json.dumps({"bottom_camera": {"camera_serial": "DA222", "exposure_us": 30000.0}}))
    settings = config.load_settings()
    bottom = settings["bottom_camera"]
    assert bottom["camera_serial"] == "DA222" and bottom["exposure_us"] == 30000.0     # kept
    assert bottom["acquisition_fps"] == 3.0 and bottom["calibration"] is None          # added
    assert json.loads(path.read_text(encoding="utf-8"))["bottom_camera"] == bottom


def test_a_damaged_bottom_camera_block_is_replaced_by_the_defaults(tmp_path, monkeypatch):
    path = _use_temp_settings(tmp_path, monkeypatch)
    path.write_text(json.dumps({"bottom_camera": "junk"}))
    assert config.load_settings()["bottom_camera"] == config.BOTTOM_CAMERA_DEFAULTS


def test_each_load_gets_its_own_bottom_camera_settings(tmp_path, monkeypatch):
    _use_temp_settings(tmp_path, monkeypatch)
    first = config.load_settings()
    first["bottom_camera"]["picture"]["sharpen"] = 1.0       # changing one copy...
    assert config.load_settings()["bottom_camera"]["picture"] == {}          # ...never the defaults
    assert config.BOTTOM_CAMERA_DEFAULTS["picture"] == {}
