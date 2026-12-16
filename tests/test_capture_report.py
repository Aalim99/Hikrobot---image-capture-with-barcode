"""The capture report: one CSV row per board, Excel-safe, nothing lost while
Excel has the file open, and search by SN over every day's report."""
import csv
import logging
import math
from dataclasses import replace
from datetime import datetime

import pytest

import capture_report
from board_geometry import BoardBox
from board_tracker import Scene, SceneBoard
from capture_report import COLUMNS, CaptureReport, report_path, rows_for, search
from capture_session import save_scene_capture
from synthetic_boards import cut_scene

SNS = ["12349520", "12349521", "12349522"]
DAY1 = datetime(2026, 12, 9, 8, 15, 0)
DAY2 = datetime(2026, 12, 10, 14, 30, 5)


def _scene(truth, panel=None, unread=(), problems=()):
    boards = []
    for i, t in enumerate(truth, start=1):
        sn = None if t["sn"] in unread else t["sn"]
        box = BoardBox(t["center"], t["size"], math.radians(-t["angle"]))
        boards.append(SceneBoard(i, i, sn, "read" if sn else "none", box, t["center"]))
    return Scene(tuple(boards), panel, "read" if panel else "off", tuple(problems), not problems,
                 (panel or "", tuple(b.sn or "?" for b in boards)))


def _capture(out, sns=SNS, panel=None, unread=(), problems=(), when=DAY2):
    image, truth = cut_scene(sns, size=(1500, 700), cols=3, angles=[0] * len(sns))
    scene = _scene(truth, panel, unread, problems)
    saved = save_scene_capture(str(out), scene, image, panel_mode=panel is not None, when=when)
    return saved, scene


def _rows(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_every_board_is_a_row_with_paths_relative_to_the_output_folder(tmp_path):
    out = tmp_path / "captures"
    saved, scene = _capture(out, panel="PANEL-7")
    report = CaptureReport()
    assert report.add(report_path(out, DAY2), rows_for(saved, scene, out, "Board A", "automatic", DAY2)) == 0

    path = out / "_reports" / "captures_2026-12-10.csv"
    rows = _rows(path)
    assert [r["SN"] for r in rows] == SNS
    first = rows[0]
    assert first["Date"] == "2026-12-10" and first["Time"] == "14:30:05"
    assert (first["Product"], first["Capture"], first["Panel"], first["Board No"]) == ("Board A", "PANEL-7", "PANEL-7", "1")
    assert (first["SN source"], first["Trigger"], first["Attempt"]) == ("read", "automatic", "1")
    assert first["Crop image"] == f"PANEL-7/01_{SNS[0]}/{SNS[0]}_attempt_1.jpg"
    assert first["Full image"] == "PANEL-7/PANEL-7_attempt_1_full.jpg"
    assert (out / first["Crop image"]).is_file() and (out / first["Full image"]).is_file()
    assert first["In SN list"] == "" and first["Problems"] == ""


def test_the_file_starts_with_one_bom_and_one_header_however_often_it_grows(tmp_path):
    out = tmp_path / "captures"
    report = CaptureReport()
    for _ in range(2):
        saved, scene = _capture(out)
        report.add(report_path(out, DAY2), rows_for(saved, scene, out, "A", "automatic", DAY2))
    data = (out / "_reports" / "captures_2026-12-10.csv").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf") and data.count(b"\xef\xbb\xbf") == 1
    assert data.count(b"Date,Time,Product") == 1
    rows = _rows(out / "_reports" / "captures_2026-12-10.csv")
    assert len(rows) == 6 and [r["Attempt"] for r in rows] == ["1"] * 3 + ["2"] * 3
    assert list(rows[0]) == list(COLUMNS)


def test_unread_boards_and_problems_are_recorded_per_board(tmp_path):
    out = tmp_path / "captures"
    problems = ("Board 2: SN not read - click it to enter", "Expected 4 boards, found 3")
    saved, scene = _capture(out, unread=(SNS[1],), problems=problems)
    rows = rows_for(saved, scene, out, "A", "capture anyway (operator)", DAY2)
    by_column = [dict(zip(COLUMNS, row)) for row in rows]
    assert by_column[1]["SN"] == "" and by_column[1]["SN source"] == "not read"
    assert by_column[1]["Problems"] == " | ".join(problems)
    assert by_column[0]["Problems"] == "Expected 4 boards, found 3"     # not board 2's problem
    assert by_column[1]["Crop image"].endswith("_02_NOT_READ.jpg")


def test_typed_sns_are_marked_typed(tmp_path):
    out = tmp_path / "captures"
    saved, scene = _capture(out)
    scene = replace(scene, boards=(replace(scene.boards[0], source="manual"),) + scene.boards[1:])
    rows = rows_for(saved, scene, out, "A", "automatic", DAY2)
    assert [r[COLUMNS.index("SN source")] for r in rows] == ["typed", "read", "read"]


def test_a_barcode_cannot_put_an_excel_formula_in_the_report(tmp_path):
    out = tmp_path / "captures"
    evil = '=HYPERLINK("http://example.invalid","x")'
    saved, scene = _capture(out, sns=["12349520", "12349521"])
    scene = replace(scene, boards=(replace(scene.boards[0], sn=evil),) + scene.boards[1:])
    saved = replace(saved, boards=((1, evil, None),) + saved.boards[1:])
    CaptureReport().add(report_path(out, DAY2), rows_for(saved, scene, out, "A", "automatic", DAY2))
    text = (out / "_reports" / "captures_2026-12-10.csv").read_text(encoding="utf-8-sig")
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text
    assert search(out, "HYPERLINK").hits[0].value("SN") == evil     # search gives the real value back


def test_rows_wait_while_the_file_is_locked_and_go_in_with_the_next_save(tmp_path, monkeypatch, caplog):
    out = tmp_path / "captures"
    real_append = capture_report._append
    locked = {"on": True}

    def append(path, rows):
        if locked["on"]:
            raise PermissionError(13, "Permission denied", str(path))
        real_append(path, rows)

    monkeypatch.setattr(capture_report, "_append", append)
    report = CaptureReport()
    caplog.set_level(logging.INFO, logger="barcode.report")
    first, scene1 = _capture(out)
    assert report.add(report_path(out, DAY2), rows_for(first, scene1, out, "A", "automatic", DAY2)) == 3
    second, scene2 = _capture(out)
    assert report.add(report_path(out, DAY2), rows_for(second, scene2, out, "A", "automatic", DAY2)) == 6
    assert report.waiting == 6 and "captures_2026-12-10.csv" in report.last_error
    assert not (out / "_reports" / "captures_2026-12-10.csv").exists()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "open in Excel" in warnings[0].getMessage()   # said once, not per save

    locked["on"] = False                       # Excel closed
    third, scene3 = _capture(out)
    assert report.add(report_path(out, DAY2), rows_for(third, scene3, out, "A", "automatic", DAY2)) == 0
    rows = _rows(out / "_reports" / "captures_2026-12-10.csv")
    assert [r["Attempt"] for r in rows] == ["1"] * 3 + ["2"] * 3 + ["3"] * 3     # in order, none lost
    assert report.waiting == 0 and report.last_error == ""
    assert any("rows that were waiting are in" in r.getMessage() for r in caplog.records)


def test_rows_that_waited_overnight_still_go_to_their_own_day(tmp_path, monkeypatch):
    out = tmp_path / "captures"
    real_append = capture_report._append
    monkeypatch.setattr(capture_report, "_append", lambda path, rows: (_ for _ in ()).throw(PermissionError()))
    report = CaptureReport()
    saved, scene = _capture(out, when=DAY1)
    report.add(report_path(out, DAY1), rows_for(saved, scene, out, "A", "automatic", DAY1))
    monkeypatch.setattr(capture_report, "_append", real_append)
    saved, scene = _capture(out, when=DAY2)
    report.add(report_path(out, DAY2), rows_for(saved, scene, out, "A", "automatic", DAY2))
    assert [r["Date"] for r in _rows(out / "_reports" / "captures_2026-12-09.csv")] == ["2026-12-09"] * 3
    assert [r["Date"] for r in _rows(out / "_reports" / "captures_2026-12-10.csv")] == ["2026-12-10"] * 3


def test_rows_that_never_reached_the_file_end_up_in_the_log(tmp_path, monkeypatch, caplog):
    out = tmp_path / "captures"
    monkeypatch.setattr(capture_report, "_append", lambda path, rows: (_ for _ in ()).throw(PermissionError()))
    report = CaptureReport()
    saved, scene = _capture(out)
    report.add(report_path(out, DAY2), rows_for(saved, scene, out, "A", "automatic", DAY2))
    caplog.set_level(logging.ERROR, logger="barcode.report")
    report.dump_waiting()
    text = caplog.text
    assert all(sn in text for sn in SNS) and "never writable" in text


# ---------- search ----------

def _two_days(out):
    report = CaptureReport()
    saved, scene = _capture(out, panel="PANEL-OLD", when=DAY1)
    report.add(report_path(out, DAY1), rows_for(saved, scene, out, "A", "automatic", DAY1))
    saved, scene = _capture(out, sns=["12349530", "12349531", "12349520"], when=DAY2)
    report.add(report_path(out, DAY2), rows_for(saved, scene, out, "B", "automatic", DAY2))


def test_search_finds_part_of_an_sn_newest_first_across_days(tmp_path):
    out = tmp_path / "captures"
    _two_days(out)
    hits = search(out, "9520").hits
    assert [(h.value("Date"), h.value("SN")) for h in hits] == [("2026-12-10", "12349520"), ("2026-12-09", "12349520")]
    assert hits[0].image == out / "12349520" / "12349520_attempt_1.jpg" and hits[0].image.is_file()
    assert hits[1].image.parent.name == "01_12349520" and hits[1].folder == hits[1].image.parent
    assert hits[1].full_image == out / "PANEL-OLD" / "PANEL-OLD_attempt_1_full.jpg"


def test_search_also_matches_the_panel_code_in_any_case(tmp_path):
    out = tmp_path / "captures"
    _two_days(out)
    assert [h.value("SN") for h in search(out, "panel-old").hits] == SNS     # boards in order within a capture


def test_an_empty_search_lists_the_newest_rows_and_is_capped(tmp_path):
    out = tmp_path / "captures"
    _two_days(out)
    everything = search(out, "")
    assert len(everything.hits) == 6 and not everything.truncated
    assert [h.value("SN") for h in everything.hits] == ["12349530", "12349531", "12349520"] + SNS
    capped = search(out, "", limit=4)
    assert len(capped.hits) == 4 and capped.truncated


def test_search_with_no_reports_or_a_broken_one(tmp_path):
    out = tmp_path / "captures"
    assert search(out, "1234").hits == []
    _two_days(out)
    (out / "_reports" / "captures_2026-12-11.csv").write_bytes(b"\xff\xfe\x00broken")
    result = search(out, "9520")
    assert len(result.hits) == 2 and [p.name for p in result.unreadable] == ["captures_2026-12-11.csv"]


@pytest.mark.parametrize("problems,number,expected", [
    (("Board 1: x", "Board 12: y", "Panel barcode not read"), 1, ["Board 1: x", "Panel barcode not read"]),
    (("Board 1: x", "Board 12: y"), 12, ["Board 12: y"]),
])
def test_board_problems_only_take_that_boards_own(problems, number, expected):
    assert capture_report.board_problems(problems, number) == expected


# ---------- the bottom camera's columns, and a day file started by an older version ----------

def test_a_capture_with_the_bottom_names_its_bottom_picture_on_every_row(tmp_path):
    out = tmp_path / "captures"
    image, truth = cut_scene(SNS, size=(1500, 700), cols=3, angles=[0, 0, 0])
    scene = _scene(truth, "PANEL-8")
    saved = save_scene_capture(str(out), scene, image, panel_mode=True, when=DAY2,
                               bottom_bgr=image[::2, ::2].copy())
    CaptureReport().add(report_path(out, DAY2), rows_for(saved, scene, out, "A", "automatic", DAY2))
    rows = _rows(out / "_reports" / "captures_2026-12-10.csv")
    assert {r["Bottom full image"] for r in rows} == {"PANEL-8/PANEL-8_attempt_1_bottom.jpg"}
    assert {r["Bottom image"] for r in rows} == {""}                 # per-board bottoms need calibration
    hit = search(out, SNS[1]).hits[0]
    assert hit.bottom_image == out / "PANEL-8" / "PANEL-8_attempt_1_bottom.jpg" and hit.bottom_image.is_file()

    saved, scene = _capture(out, panel="PANEL-9")                    # a product without the bottom
    CaptureReport().add(report_path(out, DAY2), rows_for(saved, scene, out, "B", "automatic", DAY2))
    hit = search(out, "PANEL-9").hits[0]
    assert hit.value("Bottom full image") == "" and hit.bottom_image is None


def test_a_day_file_with_older_columns_is_left_alone_and_the_rows_go_to_a_second_file(tmp_path):
    out = tmp_path / "captures"
    old_columns = [c for c in COLUMNS if not c.startswith("Bottom")]
    path = report_path(out, DAY2)
    path.parent.mkdir(parents=True)
    old = ("\ufeff" + ",".join(old_columns) + "\r\n"
           + ",".join(["2026-12-10", "08:00:00"] + ["x"] * (len(old_columns) - 2)) + "\r\n").encode("utf-8")
    path.write_bytes(old)

    saved, scene = _capture(out, panel="PANEL-NEW")
    CaptureReport().add(path, rows_for(saved, scene, out, "A", "automatic", DAY2))
    assert path.read_bytes() == old                                               # not a byte added
    second = out / "_reports" / "captures_2026-12-10_2.csv"
    assert [r["Panel"] for r in _rows(second)] == ["PANEL-NEW"] * 3 and list(_rows(second)[0]) == list(COLUMNS)
    assert capture_report.writable_path(path) == second                           # and it keeps going there

    # search reads both, the newer file first
    assert [h.value("Panel") for h in search(out, "").hits] == ["PANEL-NEW"] * 3 + ["x"]
