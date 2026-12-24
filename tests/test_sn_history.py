"""Which SNs were captured before, from the capture reports."""
import time
from datetime import datetime

import capture_report
import sn_history
from board_checks import apply
from board_tracker import Scene, SceneBoard
from capture_engine import CaptureEngine
from sn_history import SnHistory


def write_report(out, day, *rows):
    """rows: (time, capture, sn)"""
    lines = []
    for at, capture, sn in rows:
        row = dict.fromkeys(capture_report.COLUMNS, "")
        row.update(Date=day, Time=at, Capture=capture, SN=sn)
        lines.append(list(row.values()))
    path = capture_report.report_path(out, datetime.fromisoformat(day))
    capture_report._append(path, lines)
    return path


def loaded(history, timeout=5.0):
    assert history._loaded.wait(timeout)
    return history


def test_the_last_capture_in_any_report_is_found(tmp_path):
    write_report(tmp_path, "2026-11-30", ("08:00:00", "BATCH_1", "12340001"), ("08:00:00", "BATCH_1", ""))
    write_report(tmp_path, "2026-12-02", ("09:00:00", "BATCH_2", "12340001"), ("10:00:00", "BATCH_3", "-5"))
    history = loaded(SnHistory(tmp_path))
    assert history.find("12340001") == "2026-12-02 09:00:00, BATCH_2"
    assert history.find("-5") == "2026-12-02 10:00:00, BATCH_3", "as it was read, without Excel's quote mark"
    assert history.find("") is None and history.find("12340002") is None


def test_a_new_capture_is_known_at_once(tmp_path):
    history = loaded(SnHistory(tmp_path / "nothing yet"))
    history.add(["12340001", None], "BATCH_1", datetime(2026, 12, 24, 15, 0, 1))
    assert history.find("12340001") == "2026-12-24 15:00:01, BATCH_1"


def test_a_report_locked_by_another_program_is_read_later(tmp_path, monkeypatch):
    monkeypatch.setattr(sn_history, "RETRY_SECONDS", 0.05)
    write_report(tmp_path, "2026-12-01", ("08:00:00", "BATCH_1", "12340001"))
    real, locked = capture_report.read_rows, {"now": True}

    def read(path):
        if locked["now"]:
            raise PermissionError("in use")
        return real(path)

    monkeypatch.setattr(capture_report, "read_rows", read)
    history = loaded(SnHistory(tmp_path))
    assert history.find("12340001") is None
    locked["now"] = False
    end = time.time() + 5
    while history.find("12340001") is None and time.time() < end:
        time.sleep(0.02)
    assert history.find("12340001")


def test_a_duplicate_is_a_problem_of_its_board():
    boards = (SceneBoard(1, 1, "12340001", "read"), SceneBoard(2, 2, "12340002", "read"))
    scene = Scene(boards, complete=True, key=("", ("12340001", "12340002")))
    checked = apply(scene, captured={"12340002": "2026-12-01 08:00:00, BATCH_1"}.get)
    assert [b.issues for b in checked.boards] == [(), ("captured_before",)] and not checked.complete
    assert checked.problems == ("Board 2: SN 12340002 was already captured (2026-12-01 08:00:00, BATCH_1)",)


def test_boards_taken_away_one_by_one_after_a_capture_are_not_new_ones():
    engine = CaptureEngine(capture_delay=0.1)
    engine.begin_capture(("", ("A", "B", "C")), 0.0)
    engine.report_saved("BATCH_A", 1, 0.0)
    left = Scene((SceneBoard(1, 1, "A", "read"), SceneBoard(2, 3, "C", "read")), complete=True, key=("", ("A", "C")))
    for i in range(1, 100):
        engine.observe(i * 0.1, left, True)
        assert engine.tick(i * 0.1).capture is None
    assert engine.tick(9.9).status.kind == "already"
