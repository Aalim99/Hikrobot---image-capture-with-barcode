"""The installation self-test (main.py --self-test), which the Windows build
runs on the finished .exe."""
import subprocess
import sys
from pathlib import Path

import selftest
from version import __version__

ROOT = Path(__file__).resolve().parent.parent


def test_the_self_test_passes_here_and_writes_its_report(tmp_path):
    report = tmp_path / "report.txt"
    assert selftest.run(report) == 0
    lines = report.read_text(encoding="utf-8").splitlines()
    assert lines[0] == f"Project Sandwich {__version__} self-test: ALL PASSED"
    assert [line.split(":")[0] for line in lines[1:]] == [
        "PASS  imports", "PASS  barcode decoder", "PASS  panel of boards", "PASS  cut boards + saving + report + search",
        "PASS  picture settings", "PASS  beauty (faces)", "PASS  bottom camera", "PASS  SN list from Excel", "PASS  window",
        "PASS  Hikrobot SDK (info)"]


def test_a_failing_check_is_reported_and_fails_the_run(tmp_path, monkeypatch):
    def broken():
        raise RuntimeError("decoder missing")

    monkeypatch.setattr(selftest, "_decoder", broken)
    report = tmp_path / "report.txt"
    assert selftest.run(report) == 1
    text = report.read_text(encoding="utf-8")
    assert "self-test: 1 FAILED" in text and "FAIL  barcode decoder: RuntimeError: decoder missing" in text
    assert "PASS  window" in text                      # the other checks still ran


def test_main_runs_it_from_the_command_line(tmp_path):
    report = tmp_path / "report.txt"
    done = subprocess.run([sys.executable, str(ROOT / "main.py"), "--self-test", "--report", str(report)],
                          cwd=tmp_path, capture_output=True, text=True, timeout=120,
                          env={**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert "ALL PASSED" in done.stdout and report.is_file()
