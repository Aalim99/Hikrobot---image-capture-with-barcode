"""Where the app keeps its files (source vs .exe) and the error/event log."""
import logging
import sys
import threading
from pathlib import Path

import pytest

import app_log
import app_paths


@pytest.fixture
def log_dir(tmp_path):
    previous_hooks = (sys.excepthook, threading.excepthook)
    yield tmp_path / "logs"
    app_log.close()
    sys.excepthook, threading.excepthook = previous_hooks


def _text(log_dir):
    for handler in logging.getLogger().handlers:
        handler.flush()
    return (log_dir / "app.log").read_text(encoding="utf-8")


def test_from_source_files_live_in_the_project_folder():
    project = Path(app_paths.__file__).resolve().parent
    assert app_paths.app_dir() == project and app_paths.resource_dir() == project
    assert not app_paths.frozen()


def test_as_an_exe_files_live_next_to_the_exe(monkeypatch, tmp_path):
    exe = tmp_path / "ProjectSandwich" / "ProjectSandwich.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "ProjectSandwich" / "_internal"), raising=False)
    assert app_paths.frozen()
    assert app_paths.app_dir() == exe.parent
    assert app_paths.resource_dir() == tmp_path / "ProjectSandwich" / "_internal"


def test_events_go_to_the_log_file(log_dir):
    path = app_log.setup(log_dir, console=False)
    assert path == log_dir / "app.log"
    app_log.get("window").info("Saved PANEL-1 attempt 1 (6 boards)")
    app_log.get("camera").warning("Camera disconnected")
    text = _text(log_dir)
    assert "INFO" in text and "barcode.window" in text and "Saved PANEL-1 attempt 1 (6 boards)" in text
    assert "WARNING" in text and "Camera disconnected" in text


def test_setting_up_twice_does_not_write_every_line_twice(log_dir):
    app_log.setup(log_dir, console=False)
    app_log.setup(log_dir, console=False)
    app_log.get().info("only once")
    assert _text(log_dir).count("only once") == 1


def test_errors_nobody_caught_are_logged_with_their_traceback(log_dir):
    app_log.setup(log_dir, console=False)
    app_log.install_hooks()
    try:
        raise ValueError("bad value in a button handler")
    except ValueError:
        sys.excepthook(*sys.exc_info())

    def boom():
        raise RuntimeError("worker thread died")

    thread = threading.Thread(target=boom, name="save-thread")
    thread.start()
    thread.join()
    text = _text(log_dir)
    assert "CRITICAL" in text and "ValueError: bad value in a button handler" in text
    assert "Traceback" in text
    assert "thread save-thread: RuntimeError: worker thread died" in text


def test_a_repeating_error_is_logged_once_a_minute_with_a_count(log_dir):
    app_log.setup(log_dir, console=False)
    throttle = app_log.Throttle(app_log.get("vision"), every=60)
    for second in (0, 1, 2, 3):
        try:
            raise OSError("frame broken")
        except OSError:
            throttle.exception("OSError", "Scan failed", now=second)
    try:
        raise OSError("frame broken")
    except OSError:
        assert throttle.exception("OSError", "Scan failed", now=61)
    text = _text(log_dir)
    assert text.count("Scan failed") == 2
    assert "Scan failed (repeated 3 more times)" in text
