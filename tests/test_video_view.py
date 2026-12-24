"""VideoView edit interaction, driven with real (synthetic) mouse events."""
import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from roi import Roi
from ui.theme import mono
from ui.video_view import VideoView


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def view(app):
    widget = VideoView()
    widget.resize(800, 600)
    # a 1600x1200 frame (4:3) fills the 800x600 widget exactly: 1 screen px = 2 frame px
    widget.show_frame(np.zeros((300, 400, 3), np.uint8), 1600, 1200)
    widget.show()
    yield widget
    widget.close()


def at(x, y):
    """Screen point for normalised image coordinates (the image fills the widget)."""
    return QPoint(int(x * 800), int(y * 600))


def drag(view, start, end, steps=6):
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, start)
    for i in range(1, steps + 1):
        point = QPoint(start.x() + (end.x() - start.x()) * i // steps,
                       start.y() + (end.y() - start.y()) * i // steps)
        QTest.mouseMove(view, point)
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, end)


def test_draw_a_new_box(view):
    view.begin_edit()
    drag(view, at(0.2, 0.3), at(0.6, 0.5))

    box = view.working_roi
    assert (box.x, box.y, box.w, box.h) == pytest.approx((0.2, 0.3, 0.4, 0.2), abs=0.01)


def test_draw_in_any_direction(view):
    view.begin_edit()
    drag(view, at(0.7, 0.8), at(0.3, 0.4))
    box = view.working_roi
    assert (box.x, box.y, box.right, box.bottom) == pytest.approx((0.3, 0.4, 0.7, 0.8), abs=0.01)


def test_drag_inside_moves_the_box(view):
    view.set_roi(Roi(0.2, 0.2, 0.3, 0.3))
    view.begin_edit()
    drag(view, at(0.35, 0.35), at(0.55, 0.50))   # inside the box, away from edges

    box = view.working_roi
    assert (box.x, box.y) == pytest.approx((0.4, 0.35), abs=0.01)
    assert (box.w, box.h) == pytest.approx((0.3, 0.3), abs=0.01)


def test_drag_a_corner_handle_resizes(view):
    view.set_roi(Roi(0.2, 0.2, 0.3, 0.3))
    view.begin_edit()
    drag(view, at(0.5, 0.5), at(0.7, 0.8))        # the south-east corner

    box = view.working_roi
    assert (box.x, box.y) == pytest.approx((0.2, 0.2), abs=0.01)
    assert (box.right, box.bottom) == pytest.approx((0.7, 0.8), abs=0.01)


def test_drag_an_edge_handle_only_moves_that_edge(view):
    view.set_roi(Roi(0.2, 0.2, 0.3, 0.3))
    view.begin_edit()
    drag(view, at(0.35, 0.2), at(0.35, 0.05))     # the north edge, mid-way along it

    box = view.working_roi
    assert box.y == pytest.approx(0.05, abs=0.01)
    assert (box.x, box.right, box.bottom) == pytest.approx((0.2, 0.5, 0.5), abs=0.01)


def test_dragging_outside_the_image_is_clamped(view):
    view.begin_edit()
    drag(view, at(0.5, 0.5), QPoint(2000, 2000))
    box = view.working_roi
    assert box.right == pytest.approx(1.0) and box.bottom == pytest.approx(1.0)


def test_a_plain_click_does_not_replace_the_box(view):
    view.set_roi(Roi(0.2, 0.2, 0.3, 0.3))
    view.begin_edit()
    drag(view, at(0.8, 0.8), at(0.8, 0.8), steps=1)
    assert view.working_roi == Roi(0.2, 0.2, 0.3, 0.3)


def test_cancel_restores_the_previous_box(view):
    original = Roi(0.2, 0.2, 0.3, 0.3)
    view.set_roi(original)
    view.begin_edit()
    drag(view, at(0.7, 0.7), at(0.9, 0.9))
    assert view.working_roi != original

    assert view.end_edit(commit=False) == original
    assert not view.editing and view.working_roi is None


def test_commit_keeps_the_new_box(view):
    view.begin_edit()
    drag(view, at(0.1, 0.1), at(0.4, 0.3))
    committed = view.end_edit(commit=True)
    assert committed.x == pytest.approx(0.1, abs=0.01)
    assert not view.editing


def test_clear_removes_the_box(view):
    view.set_roi(Roi(0.2, 0.2, 0.3, 0.3))
    view.begin_edit()
    view.clear_working_roi()
    assert view.end_edit(commit=True) is None


def test_mouse_is_ignored_when_not_editing(view):
    drag(view, at(0.2, 0.2), at(0.6, 0.6))
    assert view.working_roi is None and view._roi is None


def test_enter_and_escape_emit_edit_finished(view):
    seen = []
    view.editFinished.connect(seen.append)
    view.begin_edit()
    QTest.keyClick(view, Qt.Key_Return)
    QTest.keyClick(view, Qt.Key_Escape)
    assert seen == [True, False]


def test_edit_changed_fires_after_a_drag(view):
    count = []
    view.editChanged.connect(lambda: count.append(1))
    view.begin_edit()
    drag(view, at(0.1, 0.1), at(0.5, 0.5))
    assert count == [1]


def test_mapping_respects_letterboxing(app):
    widget = VideoView()
    widget.resize(1000, 400)                       # wide widget, 4:3 image -> bars left and right
    widget.show_frame(np.zeros((30, 40, 3), np.uint8), 400, 300)
    rect = widget._image_rect()
    assert rect.width() == pytest.approx(400 * 4 / 3, abs=2) and rect.height() == pytest.approx(400, abs=1)
    assert widget._to_norm(rect.center()) == pytest.approx((0.5, 0.5), abs=0.01)
    assert widget._to_norm(QPoint(0, 200)) == pytest.approx((0.0, 0.5), abs=0.01)   # in the bar: clamped
    widget.close()
    widget.deleteLater()


def test_paints_every_state_without_error(view, tmp_path):
    from barcode_scanner import Detection

    view.set_overlays([Detection("SN-1", (100, 100, 300, 200), "QRCode")], None)
    view.set_roi(Roi(0.1, 0.1, 0.5, 0.5))
    assert not view.grab().isNull()
    view.begin_edit()
    assert not view.grab().isNull()
    view.end_edit(False)
    view.set_overlays([], (200, 200, 400, 100))
    view.set_roi(None)
    assert not view.grab().isNull()
    view.show_offline("NO SIGNAL", "camera not connected")
    assert not view.grab().isNull()


# ---------- zoom ----------

def wheel(view, point, notches=1):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent

    pos = QPointF(point)
    event = QWheelEvent(pos, QPointF(view.mapToGlobal(point)), QPoint(0, 0), QPoint(0, 120 * notches),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(view, event)


def zoom_2x_about_the_middle(view):
    """At 2x about the middle the widget shows frame (400, 300)..(1200, 900):
    widget (x, y) is frame (400 + x, 300 + y)."""
    view.zoom_by(2.0, (400, 300))
    assert view.zoom == pytest.approx(2.0)


def test_wheel_zooms_in_about_the_cursor_and_out_again(view):
    zooms = []
    view.zoomChanged.connect(zooms.append)
    before = view._frame_point(QPoint(600, 150))
    wheel(view, QPoint(600, 150), 3)
    assert view.zoom == pytest.approx(1.25 ** 3)
    assert view._frame_point(QPoint(600, 150)) == pytest.approx(before, abs=2)
    wheel(view, QPoint(600, 150), -10)
    assert view.zoom == 1.0 and zooms[-1] == 1.0


def test_a_click_while_zoomed_reports_the_right_frame_point(view):
    clicks = []
    view.frameClicked.connect(lambda x, y: clicks.append((x, y)))
    zoom_2x_about_the_middle(view)
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, QPoint(200, 150))
    assert clicks == [pytest.approx((600, 450), abs=2)]


def test_dragging_while_zoomed_moves_the_picture_and_is_not_a_click(view):
    clicks = []
    view.frameClicked.connect(lambda x, y: clicks.append((x, y)))
    zoom_2x_about_the_middle(view)
    before = view._frame_point(QPoint(400, 300))
    drag(view, QPoint(400, 300), QPoint(300, 200))
    # the picture followed the mouse: what was under (400, 300) is now under (300, 200)
    assert view._frame_point(QPoint(300, 200)) == pytest.approx(before, abs=2)
    assert clicks == []


def test_not_zoomed_a_drag_neither_moves_nor_clicks(view):
    clicks = []
    view.frameClicked.connect(lambda x, y: clicks.append((x, y)))
    drag(view, at(0.2, 0.2), at(0.6, 0.6))
    assert clicks == [] and view.zoom == 1.0
    assert view._image_rect().topLeft() == QPoint(0, 0)


def test_the_scan_area_can_be_drawn_while_zoomed(view):
    zoom_2x_about_the_middle(view)
    view.begin_edit()
    drag(view, QPoint(200, 150), QPoint(600, 450))          # frame (600, 450)..(1000, 750)
    box = view.working_roi
    assert (box.x, box.y, box.w, box.h) == pytest.approx((0.375, 0.375, 0.25, 0.25), abs=0.01)


def test_right_drag_moves_the_picture_even_while_editing(view):
    view.set_roi(Roi(0.2, 0.2, 0.3, 0.3))
    zoom_2x_about_the_middle(view)
    view.begin_edit()
    before = view._frame_point(QPoint(400, 300))
    QTest.mousePress(view, Qt.RightButton, Qt.NoModifier, QPoint(400, 300))
    for i in range(1, 7):
        QTest.mouseMove(view, QPoint(400 - 15 * i, 300 - 10 * i))
    QTest.mouseRelease(view, Qt.RightButton, Qt.NoModifier, QPoint(310, 240))
    assert view._frame_point(QPoint(310, 240)) == pytest.approx(before, abs=2)
    assert view.working_roi == Roi(0.2, 0.2, 0.3, 0.3)       # the box was not touched


def test_keys_and_double_click_zoom_and_fit(view):
    view.setFocus()
    QTest.keyClick(view, Qt.Key_Plus)
    QTest.keyClick(view, Qt.Key_Plus)
    assert view.zoom == pytest.approx(1.25 ** 2)
    QTest.keyClick(view, Qt.Key_Minus)
    assert view.zoom == pytest.approx(1.25)
    QTest.keyClick(view, Qt.Key_0)
    assert view.zoom == 1.0
    view.zoom_by(3.0)
    QTest.mouseDClick(view, Qt.LeftButton, Qt.NoModifier, QPoint(100, 100))
    assert view.zoom == 1.0


def test_view_changes_are_announced_for_the_sharp_cut(view):
    areas = []
    view.viewChanged.connect(areas.append)
    zoom_2x_about_the_middle(view)
    assert areas[-1].rect == pytest.approx((400, 300, 800, 600), abs=2) and areas[-1].screen == (800, 600)
    view.fit()
    assert areas[-1] is None


def test_the_sharp_cut_is_drawn_only_while_zoomed(view):
    zoom_2x_about_the_middle(view)
    view.show_detail(np.full((600, 800, 3), 255, np.uint8), (400, 300, 800, 600))
    shot = view.grab().toImage()
    assert shot.pixelColor(400, 300).red() == 255           # the white cut, not the black preview
    view.fit()
    shot = view.grab().toImage()
    assert shot.pixelColor(400, 300).red() < 50


def test_a_different_frame_size_starts_from_the_whole_frame(view):
    view.zoom_by(3.0)
    view.show_frame(np.zeros((300, 400, 3), np.uint8), 4000, 3000)
    assert view.zoom == 1.0


def test_the_panel_chip_stays_on_screen_and_clickable_when_zoomed(view):
    from board_tracker import Scene, SceneBoard

    clicked = []
    view.panelClicked.connect(lambda: clicked.append(1))
    view.set_scene(Scene((SceneBoard(1, 1, "123", "read", None, (800, 600)),)), panel_required=True)
    view.zoom_by(3.0, (700, 500))
    view.grab()                                             # paint: places the chip
    chip = view._panel_chip
    assert chip is not None and QPoint(0, 0) != chip.topLeft() and view.rect().contains(chip.toRect())
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, chip.center().toPoint())
    assert clicked == [1]


def test_boards_zoomed_out_of_view_leave_no_label_behind(view):
    from board_geometry import BoardBox
    from board_tracker import Scene, SceneBoard

    def green_pixels():
        shot = view.grab().toImage()
        count = 0
        for y in range(0, shot.height() - 60, 3):          # (the zoom chip sits at the bottom)
            for x in range(0, shot.width(), 3):
                c = shot.pixelColor(x, y)
                count += c.green() > 150 and c.red() < 120
        return count

    box = BoardBox((1475.0, 175.0), (150.0, 150.0), 0.0)    # top right of the 1600x1200 frame
    view.set_scene(Scene((SceneBoard(1, 1, "12345678", "read", box, box.center),)))
    assert green_pixels() > 0                               # drawn while in view
    view.zoom_by(3.0, (20, 20))                             # now looking at the top left only
    assert view._frame_point(QPoint(799, 100))[0] < 1400
    assert green_pixels() == 0


# ---------- the full SN only under the mouse ----------

LONG_SN = "1234-0005678-001-" + "A9" * 17


def labels(widget, monkeypatch):
    """The texts of the labels drawn by one paint."""
    drawn, chip = [], VideoView._chip
    monkeypatch.setattr(VideoView, "_chip", lambda self, painter, text, *a, **k:
                        (drawn.append(text), chip(self, painter, text, *a, **k))[1])
    widget.grab()
    monkeypatch.setattr(VideoView, "_chip", chip)
    return drawn


def test_the_full_sn_shows_only_while_the_mouse_is_over_the_board(view, monkeypatch):
    from board_geometry import BoardBox
    from board_tracker import Scene, SceneBoard
    boards = (SceneBoard(1, 1, LONG_SN, "read", center=(400, 400), box=BoardBox((400, 400), (200, 200), 0)),
              SceneBoard(2, 2, "12340002", "read", center=(1000, 400), box=BoardBox((1000, 400), (200, 200), 0),
                         issues=("captured_before",)),
              SceneBoard(3, 3, None, "none", center=(400, 900)))
    view.set_scan_area_hint(False)
    view.set_scene(Scene(boards))
    assert labels(view, monkeypatch) == ["DUPLICATE", "NOT READ"]
    QTest.mouseMove(view, QPoint(200, 200))
    assert labels(view, monkeypatch) == ["DUPLICATE", "NOT READ", LONG_SN]
    QTest.mouseMove(view, QPoint(500, 200))
    assert labels(view, monkeypatch) == ["NOT READ", "12340002 · DUPLICATE"]
    QTest.mouseMove(view, QPoint(200, 450))                  # no outline: its ring
    assert labels(view, monkeypatch) == ["DUPLICATE", "NOT READ - click"]
    view.leaveEvent(QEvent(QEvent.Leave))
    assert labels(view, monkeypatch) == ["DUPLICATE", "NOT READ"]


def test_a_long_label_is_wrapped_inside_a_small_view(view):
    image = QImage(220, 160, QImage.Format_RGB32)
    painter = QPainter(image)
    bounds = QRectF(0, 0, 220, 160)
    body = view._chip(painter, LONG_SN, 110, 40, "ok", "#000000", center=True, bounds=bounds, font=mono(9, 700),
                      wrap=True)
    painter.end()
    assert bounds.contains(body)
