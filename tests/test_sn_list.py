"""The SN list: reading Excel / CSV / text files, the stored list and its
progress, and the not-in-list check on the boards in view."""
import re
from dataclasses import replace
from datetime import datetime

import openpyxl
import pytest

import board_checks
import sn_list
from board_tracker import Scene, SceneBoard
from sn_list import SnList, SnListError, read_sn_file

EIGHT = re.compile(r"^\d{8}$")


def xlsx(path, rows, sheet="Sheet1", extra_sheets=()):
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = sheet
    for row in rows:
        ws.append(list(row))
    for name, more in extra_sheets:
        other = book.create_sheet(name)
        for row in more:
            other.append(list(row))
    book.save(path)
    return path


# ---------- reading ----------

def test_the_sn_column_is_found_among_other_columns_below_a_header(tmp_path):
    path = xlsx(tmp_path / "lot_7.xlsx", [
        ("Lot 7 - DDR4", None, None),
        ("No", "Part", "Serial number"),
        (1, "PN1000001", "12349520"),
        (2, "PN1000001", 12349521),          # Excel turned this one into a number
        (3, "PN1000001", 12349522.0),
    ])
    result = read_sn_file(path, EIGHT)
    assert result.sns == ["12349520", "12349521", "12349522"]
    assert result.where == "sheet 'Sheet1', column C" and result.header_rows == 1
    assert result.not_matching == [] and result.padded == []


def test_a_row_number_column_never_passes_for_sns(tmp_path):
    rows = [("No", "SN")] + [(123456 + i, f"0{1234560 + i}") for i in range(5)]
    assert read_sn_file(xlsx(tmp_path / "rows.xlsx", rows), EIGHT).where.endswith("column B")
    # even when every SN lost its zero, real SNs need fewer zeros put back than row numbers
    rows = [("No", "SN")] + [(i + 1, 1234560 + i) for i in range(30)]
    result = read_sn_file(xlsx(tmp_path / "all_lost.xlsx", rows), EIGHT)
    assert result.where.endswith("column B") and result.sns[0] == "01234560" and len(result.padded) == 30


def test_lost_leading_zeros_are_padded_back_and_reported(tmp_path):
    path = xlsx(tmp_path / "zeros.xlsx", [("SN",), ("01234567",), (1234568,), (12349520,)])
    result = read_sn_file(path, EIGHT)
    assert result.sns == ["01234567", "01234568", "12349520"]
    assert result.padded == [("1234568", "01234568")]
    assert "lost leading zeros" in result.summary() and "1234568 -> 01234568" in result.summary()


def test_repeats_are_counted_once_and_odd_cells_are_reported(tmp_path):
    path = xlsx(tmp_path / "messy.xlsx", [("SN",), ("12349520",), (" 12349521 ",), ("12349520",),
                                          ("TBD",), (None,), ("12349522",), ("1234",)])
    result = read_sn_file(path, EIGHT)
    assert result.sns == ["12349520", "12349521", "12349522"]
    assert result.duplicates == 1
    assert result.not_matching == ["TBD", "1234"]
    summary = result.summary()
    assert "3 SNs found" in summary and "1 repeated SN counted once" in summary and "'TBD'" in summary


def test_the_sheet_with_the_sns_is_used(tmp_path):
    path = xlsx(tmp_path / "book.xlsx", [("Notes",), ("nothing here",)],
                extra_sheets=[("Lot", [("SN",), ("12349530",), ("12349531",)])])
    result = read_sn_file(path, EIGHT)
    assert result.sns == ["12349530", "12349531"] and result.where.startswith("sheet 'Lot'")


def test_csv_with_semicolons_and_the_excel_zero_trick(tmp_path):
    path = tmp_path / "lot.csv"
    path.write_text('No;SN;Note\n1;="01234567";a\n2;12349521;b\n', encoding="utf-8-sig")
    result = read_sn_file(path, EIGHT)
    assert result.sns == ["01234567", "12349521"] and result.where == "column B"


def test_a_plain_text_file_with_one_sn_per_line(tmp_path):
    path = tmp_path / "sns.txt"
    path.write_text("12349520\n12349521\n\n12349522\n", encoding="utf-8")
    assert read_sn_file(path, EIGHT).sns == ["12349520", "12349521", "12349522"]


def test_the_products_own_rule_decides_what_an_sn_is(tmp_path):
    path = xlsx(tmp_path / "qr.xlsx", [("Board", "SN"), ("A", "CB000001"), ("B", "CB000002")])
    assert read_sn_file(path, re.compile(r"^CB\d{6}$")).sns == ["CB000001", "CB000002"]


@pytest.mark.parametrize("name,content,message", [
    ("old.xls", b"x", "Save As"),
    ("lot.pdf", b"x", ".xlsx"),
    ("broken.xlsx", b"not a zip", "Could not open"),
])
def test_files_that_cannot_be_used_say_why(tmp_path, name, content, message):
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(SnListError, match=re.escape(message)):
        read_sn_file(path, EIGHT)


def test_a_file_without_matching_sns_points_at_the_product_rule(tmp_path):
    path = xlsx(tmp_path / "wrong.xlsx", [("SN",), ("CB000001",)])
    with pytest.raises(SnListError, match="right product"):
        read_sn_file(path, EIGHT)


# ---------- the stored list ----------

def test_progress_missing_and_storage(tmp_path):
    listed = SnList("lot_7.xlsx", ["12349520", "12349521", "AB12"], "C:/lots/lot_7.xlsx", "2026-12-10 08:00:00")
    assert listed.contains("12349521") and listed.contains(" ab12 ") and not listed.contains("12349529")
    assert listed.mark_captured(["12349521", "12349529", "ab12"], datetime(2026, 12, 10, 9, 0)) == ["12349521", "ab12"]
    assert listed.mark_captured(["12349521"]) == []          # counted once
    assert (listed.done, listed.total, listed.missing()) == (2, 3, ["12349520"])

    path = tmp_path / "sn_lists" / "Board A.json"
    listed.save(path)
    again = SnList.load(path)
    assert (again.name, again.sns, again.source, again.done) == ("lot_7.xlsx", listed.sns, listed.source, 2)
    assert again.captured["12349521"] == "2026-12-10 09:00:00" and again.missing() == ["12349520"]


def test_a_broken_list_file_is_kept_aside(tmp_path):
    path = tmp_path / "Board A.json"
    path.write_text("{ not json", encoding="utf-8")
    assert SnList.load(path) is None
    assert (tmp_path / "Board A.json.bak").exists() and not path.exists()
    assert SnList.load(tmp_path / "missing.json") is None


def test_each_product_has_its_own_list_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sn_list, "SN_LISTS_DIR", tmp_path)
    assert sn_list.list_path("DDR4 SO-DIMM") == tmp_path / "DDR4 SO-DIMM.json"
    assert sn_list.list_path('Board: A/B') == tmp_path / "Board_ A_B.json"
    SnList("x", ["12349520"]).save(sn_list.list_path("A"))
    sn_list.clear("A")
    sn_list.clear("A")                                       # nothing left: no error
    assert not sn_list.list_path("A").exists()


# ---------- the check on the boards ----------

def _scene(*boards, problems=()):
    made = tuple(SceneBoard(i, i, sn, source) for i, (sn, source) in enumerate(boards, start=1))
    return Scene(made, None, "off", tuple(problems), not problems, ("", tuple(b.sn or "?" for b in made)))


def test_a_board_outside_the_list_is_a_problem_that_holds_the_capture():
    listed = SnList("lot_7.xlsx", ["12349520", "12349521"])
    scene = board_checks.apply(_scene(("12349520", "read"), ("12349529", "read"), ("12349521", "manual")), listed)
    assert [b.in_list for b in scene.boards] == [True, False, True]
    assert [b.issues for b in scene.boards] == [(), ("not_in_list",), ()]
    assert scene.problems == ("Board 2: SN 12349529 is not in the SN list (lot_7.xlsx)",)
    assert not scene.complete


def test_typed_sns_are_checked_too_and_unread_boards_are_left_to_the_tracker():
    listed = SnList("lot_7.xlsx", ["12349520"])
    base = _scene(("TYPED-1", "manual"), (None, "none"), problems=("Board 2: SN not read - click it to enter",))
    scene = board_checks.apply(base, listed)
    assert scene.boards[0].issues == ("not_in_list",) and scene.boards[1].in_list is None
    assert scene.problems == base.problems + ("Board 1: SN TYPED-1 is not in the SN list (lot_7.xlsx)",)


def test_no_list_means_no_check_and_a_full_match_stays_complete():
    scene = _scene(("12349520", "read"), ("12349529", "read"))
    assert board_checks.apply(scene, None) is scene
    checked = board_checks.apply(scene, SnList("all", ["12349520", "12349529"]))
    assert checked.complete and checked.problems == () and all(b.in_list for b in checked.boards)
    assert board_checks.apply(replace(scene, boards=()), SnList("x", [])).boards == ()


def test_issue_labels_for_the_screen():
    assert board_checks.issue_text(("not_in_list",)) == "NOT IN LIST"
