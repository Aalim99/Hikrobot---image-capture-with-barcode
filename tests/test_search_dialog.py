"""The 'Find a capture' dialog: searching the reports and opening what was found."""
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from capture_report import CaptureReport, report_path, rows_for
from test_capture_report import DAY1, DAY2, SNS, _capture
from ui.search_dialog import SHOWN, SearchDialog
from ui.theme import STYLESHEET


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    return app


@pytest.fixture
def make(qapp):
    made = []

    def build(out, text=""):
        opened = []
        dialog = SearchDialog(None, str(out), text, opener=opened.append)
        made.append(dialog)
        return dialog, opened

    yield build
    for dialog in made:
        dialog.close()
        dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _reports(out):
    report = CaptureReport()
    saved, scene = _capture(out, panel="PANEL-OLD", when=DAY1)
    report.add(report_path(out, DAY1), rows_for(saved, scene, out, "Board A", "automatic", DAY1))
    saved, scene = _capture(out, sns=["12349530", "12349531", "12349520"], when=DAY2)
    report.add(report_path(out, DAY2), rows_for(saved, scene, out, "Board B", "manual entry", DAY2))


def _cell(dialog, row, name):
    return dialog.table.item(row, [n for n, _ in SHOWN].index(name)).text()


def test_the_text_typed_in_the_window_is_searched_straight_away(make, tmp_path):
    out = tmp_path / "captures"
    _reports(out)
    dialog, _ = make(out, "9520")
    assert dialog.table.rowCount() == 2
    assert [_cell(dialog, r, "Date") for r in range(2)] == ["2026-12-10", "2026-12-09"]
    assert _cell(dialog, 1, "Panel") == "PANEL-OLD" and _cell(dialog, 1, "Board") == "1"
    assert _cell(dialog, 0, "Product") == "Board B" and _cell(dialog, 0, "Trigger") == "manual entry"
    assert dialog.summary.text().startswith("2 boards for '9520'")


def test_open_image_full_picture_and_folder_of_the_selected_row(make, tmp_path):
    out = tmp_path / "captures"
    _reports(out)
    dialog, opened = make(out, "9520")
    dialog.table.selectRow(1)
    dialog.image_btn.click()
    dialog.full_btn.click()
    dialog.folder_btn.click()
    assert opened == [out / "PANEL-OLD" / "01_12349520" / "12349520_attempt_1.jpg",
                      out / "PANEL-OLD" / "PANEL-OLD_attempt_1_full.jpg",
                      out / "PANEL-OLD" / "01_12349520"]
    assert all(p.exists() for p in opened)


def test_double_click_opens_the_board_image(make, tmp_path):
    out = tmp_path / "captures"
    _reports(out)
    dialog, opened = make(out, "12349531")
    dialog.table.cellDoubleClicked.emit(0, 0)
    assert opened == [out / "12349531" / "12349531_attempt_1.jpg"]


def test_a_moved_file_is_explained_not_opened(make, tmp_path):
    out = tmp_path / "captures"
    _reports(out)
    (out / "12349531" / "12349531_attempt_1.jpg").unlink()
    dialog, opened = make(out, "12349531")
    dialog.image_btn.click()
    assert opened == [] and "moved or deleted" in dialog.message.text()


def test_searching_again_and_nothing_found(make, tmp_path):
    out = tmp_path / "captures"
    _reports(out)
    dialog, _ = make(out)
    assert dialog.table.rowCount() == 6 and "newest first" in dialog.summary.text()
    dialog.entry.setText("panel-old")
    dialog.entry.returnPressed.emit()
    assert [_cell(dialog, r, "SN") for r in range(3)] == SNS
    dialog.entry.setText("99999999")
    dialog.entry.returnPressed.emit()
    assert dialog.table.rowCount() == 0 and "Nothing found" in dialog.summary.text()
    assert not dialog.image_btn.isEnabled() and not dialog.folder_btn.isEnabled()


def test_before_the_first_report_it_says_so(make, tmp_path):
    dialog, _ = make(tmp_path / "captures", "1234")
    assert "No capture reports yet" in dialog.summary.text()


def test_open_bottom_opens_the_boards_bottom_and_is_off_without_one(make, tmp_path):
    import math

    from board_geometry import BoardBox
    from board_tracker import Scene, SceneBoard
    from capture_session import save_scene_capture
    from demo_source import BOTTOM_SIZE, bottom_mapping
    from synthetic_boards import cut_scene

    out = tmp_path / "captures"
    _reports(out)                                         # older captures: no bottom
    image, truth = cut_scene(["12349540"], size=(1500, 700), cols=1, angles=[0])
    box = BoardBox(truth[0]["center"], truth[0]["size"], math.radians(0))
    scene = Scene((SceneBoard(1, 1, "12349540", "read", box, truth[0]["center"]),), None, "off", (), True,
                  ("", ("12349540",)))
    saved = save_scene_capture(str(out), scene, image, panel_mode=False, when=DAY2,
                               bottom_bgr=image[::2, ::2].copy(), bottom_mapping=bottom_mapping((1500, 700), BOTTOM_SIZE))
    CaptureReport().add(report_path(out, DAY2), rows_for(saved, scene, out, "Board C", "automatic", DAY2))

    dialog, opened = make(out, "12349540")
    dialog.table.selectRow(0)
    assert dialog.bottom_btn.isEnabled()
    dialog.bottom_btn.click()
    assert opened == [out / "12349540" / "12349540_attempt_1_bottom.jpg"] and opened[0].exists()

    dialog.entry.setText("9520")
    dialog.run_search()
    dialog.table.selectRow(0)
    assert not dialog.bottom_btn.isEnabled()
