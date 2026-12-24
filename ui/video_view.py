"""The live view, with the scan-area box drawn on top and editable in place.

Normal mode shows the committed scan area (the rest of the picture is dimmed
so it is obvious where the camera is looking for barcodes) plus any barcode
that was read.

Edit mode (Barcode edit) lets the operator drag the box: drag on empty space
to draw a new one, drag inside it to move, drag a handle to resize. The
window shows the picture the way the barcode reader sees it meanwhile, with
every code read marked. All the geometry lives
in roi.py in normalised image coordinates; this widget only maps the mouse
between screen space and that.

Outside edit mode the boards of the current scene are drawn with their
number (green read, amber typed, red not read) and, when something is wrong,
a word saying what. The full SN shows only while the mouse is over the board:
long SNs on every board cover the picture. The same goes for the text of
the codes drawn by Show every barcode. Clicking a board
emits frameClicked with the point in frame pixels, and clicking the "panel
code not read" chip emits panelClicked, so the window can ask the operator
to type what the camera could not read.

Zoom (viewport.py): mouse wheel zooms about the cursor, dragging moves the
picture (left button when not editing, right/middle button always), double
click or 0 goes back to the whole frame, + / - step. All mapping goes
through _image_rect(), so outlines, the scan area and clicks follow the
zoom. The preview is only ~1600 px, so while zoomed in the window asks the
vision worker for a sharp cut of the visible part (viewChanged) and draws it
on top (show_detail): zooming shows real sensor pixels, not a blur.
"""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

import roi as roi_mod
from alerts import kind_of
from board_checks import issue_text
from ui.theme import C, mono, qcolor, sans
from viewport import STEP, Viewport

HANDLE_PX = 11          # drawn size of a resize handle
GRAB_PX = 12            # how close the mouse must be to grab an edge/corner
RING_PX = 16            # radius of the ring drawn for a board without an outline
MIN_DRAG_PX = 4         # a click that barely moves does not start a new box

CURSORS = {
    "nw": Qt.SizeFDiagCursor, "se": Qt.SizeFDiagCursor,
    "ne": Qt.SizeBDiagCursor, "sw": Qt.SizeBDiagCursor,
    "n": Qt.SizeVerCursor, "s": Qt.SizeVerCursor,
    "e": Qt.SizeHorCursor, "w": Qt.SizeHorCursor,
    "move": Qt.SizeAllCursor, "draw": Qt.CrossCursor,
}


BOARD_COLOURS = {"read": "ok", "manual": "warn", "none": "err", "conflict": "err"}
BOARD_INK = {"ok": "#04210f", "warn": "#2a1c00", "err": "#ffffff", "accent": "#06121f"}


def board_colour(board) -> str:
    """Red while the board holds the capture; amber when it has no SN but
    that is set to Ignore (Settings -> Alerts); else by where its SN came from."""
    if board.needs_operator:
        return "err"
    if board.source in ("none", "conflict"):
        return "warn"
    return BOARD_COLOURS.get(board.source, "err")


def board_tag(board) -> str:
    """What is wrong with the board, in a word or two, always shown ("" = nothing)."""
    if board.issues:
        return issue_text(board.issues)
    if board.sn:
        return ""
    if board.source == "conflict":
        return "TWO SNs"
    return "NOT AN SN" if board.rejected else "NOT READ"


def board_text(board) -> str:
    """The board's full label while the mouse is over it: its SN, and what is wrong."""
    if board.sn:
        text = board.sn
    elif board.source == "conflict":
        text = "TWO SNs - click"
    elif board.rejected:
        text = f"{board.rejected[0][0]} · NOT AN SN - click"   # read, but the profile does not take it as SN
    else:
        text = "NOT READ - click"
    if board.issues:
        text += f" · {issue_text(board.issues)}"
    return text


class VideoView(QWidget):
    editChanged = Signal()        # the working box changed (a drag finished)
    editFinished = Signal(bool)   # Enter (True = keep) or Esc (False = discard)
    frameClicked = Signal(float, float)   # a click on the picture, in frame pixels (not while editing)
    panelClicked = Signal()               # the "panel code not read" chip was clicked
    zoomChanged = Signal(float)           # 1.0 = whole frame
    viewChanged = Signal(object)          # viewport.VisibleArea while zoomed in, None at fit

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(520, 340)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self._image = None
        self._buffer = None            # keeps the numpy memory behind _image alive
        self._frame_size = (0, 0)
        self._detections = []
        self._unreadable = None
        self._offline = None           # (title, detail) when there is no picture

        self._roi = None               # committed scan area
        self._editing = False
        self._work = None              # box being edited
        self._drag = None              # (mode, start_box, start_point)
        self._drag_moved = False

        self._scene = None             # board_tracker.Scene drawn over the picture
        self._panel_required = False
        self._show_codes = True        # draw every decoded code (the window turns this off)
        self._panel_chip = None        # screen rect of the clickable panel chip

        self._view = Viewport()
        self._detail = None            # sharp cut of the visible part while zoomed: (QImage, buffer, frame rect)
        self._focus_text = ""          # focus meter for the zoom chip
        self._press = None             # left press outside edit mode: becomes a click or a pan
        self._pan = None               # (last position, start position) while dragging the picture
        self._pan_moved = False
        self._mouse = None             # where the mouse is over the view (None: elsewhere)
        self._scan_area_hint = True    # say so when no scan area is set (the bottom camera has none)
        self._caption = ""             # which camera this is, top left ("" = none: one camera)
        self._inset = False            # shown small over the other view: framed, click to swap

    # ---------- feeding the view ----------

    def show_frame(self, rgb, frame_width, frame_height):
        """rgb: contiguous (h, w, 3) uint8 preview of a frame_width x frame_height frame."""
        h, w = rgb.shape[:2]
        self._buffer = rgb
        self._image = QImage(rgb.data, w, h, rgb.strides[0], QImage.Format_RGB888)
        resized = self._frame_size != (frame_width, frame_height)
        self._frame_size = (frame_width, frame_height)
        self._offline = None
        if resized and self._view.zoomed:     # another camera / resolution: start from the whole frame
            self.fit()
        self.update()

    def set_focus_text(self, text):
        """Shown in the zoom chip, e.g. 'FOCUS 98% of normal' ("" = nothing)."""
        if text != self._focus_text:
            self._focus_text = text
            self.update()

    def show_detail(self, rgb, frame_rect):
        """A full-resolution cut of `frame_rect` (frame pixels) to draw over the
        preview while zoomed in; None clears it."""
        if rgb is None or frame_rect is None:
            self._detail = None
        else:
            h, w = rgb.shape[:2]
            self._detail = (QImage(rgb.data, w, h, rgb.strides[0], QImage.Format_RGB888), rgb, tuple(frame_rect))
        self.update()

    def show_offline(self, title, detail):
        self._image = None
        self._buffer = None
        self._detail = None
        self._offline = (title, detail)
        self.update()

    def set_overlays(self, detections, unreadable_rect):
        self._detections = list(detections)
        self._unreadable = unreadable_rect
        self.update()

    def set_roi(self, box):
        self._roi = box
        self.update()

    def set_scene(self, scene, panel_required=False):
        self._scene = scene
        self._panel_required = panel_required
        self.update()

    def set_show_codes(self, show: bool):
        self._show_codes = show
        self.update()

    def set_caption(self, text: str):
        """Which camera this is (TOP / BOTTOM), shown top left; "" = none."""
        if text != self._caption:
            self._caption = text
            self.update()

    def set_scan_area_hint(self, on: bool):
        self._scan_area_hint = on
        self.update()

    def set_inset(self, inset: bool):
        """Shown small over the other camera's view (ui.live_stage): framed."""
        if inset != self._inset:
            self._inset = inset
            self.update()

    @property
    def frame_size(self):
        return self._frame_size

    # ---------- editing ----------

    @property
    def editing(self) -> bool:
        return self._editing

    @property
    def working_roi(self):
        return self._work

    def begin_edit(self):
        self._editing = True
        self._work = self._roi
        self._drag = None
        self.setFocus()
        self.update()

    def end_edit(self, commit: bool):
        """Leave edit mode; returns the scan area now in force."""
        if commit:
            self._roi = self._work
        self._editing = False
        self._work = None
        self._drag = None
        self.unsetCursor()
        self.update()
        return self._roi

    def clear_working_roi(self):
        self._work = None
        self.update()
        self.editChanged.emit()

    # ---------- zoom ----------

    @property
    def zoom(self) -> float:
        return self._view.zoom

    def _sizes(self):
        return (*self._frame_size, self.width(), self.height())

    def zoom_by(self, factor, point=None):
        """Zoom in (factor > 1) or out about `point` (widget coords; default the middle)."""
        if self._frame_size[0] <= 0:
            return
        if point is None:
            point = (self.width() / 2.0, self.height() / 2.0)
        if self._view.zoom_at(factor, point, *self._sizes()):
            self._view_changed()

    def zoom_in(self):
        self.zoom_by(STEP)

    def zoom_out(self):
        self.zoom_by(1.0 / STEP)

    def fit(self):
        """Back to the whole frame."""
        was = self._view.zoomed
        self._view.reset()
        self._detail = None
        if was:
            self._view_changed()
        self.update()

    def visible_area(self):
        return self._view.visible_area(*self._sizes()) if self._frame_size[0] > 0 else None

    def _view_changed(self):
        if not self._view.zoomed:
            self._detail = None
        self.update()
        self.zoomChanged.emit(self._view.zoom)
        self.viewChanged.emit(self.visible_area())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._view.zoomed and self._frame_size[0] > 0:
            self._view.settle(*self._sizes())
            self.viewChanged.emit(self.visible_area())

    # ---------- geometry ----------

    def _image_rect(self) -> QRectF:
        """The whole frame on screen (larger than the widget while zoomed in)."""
        fw, fh = self._frame_size
        if fw <= 0 or fh <= 0:
            return QRectF()
        return QRectF(*self._view.image_rect(fw, fh, self.width(), self.height()))

    def _visible_rect(self, rect=None) -> QRectF:
        """The part of the picture that is on screen; labels are kept inside it."""
        return (rect or self._image_rect()).intersected(QRectF(self.rect()))

    def _to_norm(self, pos):
        rect = self._image_rect()
        if rect.isEmpty():
            return None
        x = min(max((pos.x() - rect.left()) / rect.width(), 0.0), 1.0)
        y = min(max((pos.y() - rect.top()) / rect.height(), 0.0), 1.0)
        return x, y

    def _roi_to_screen(self, box, rect=None) -> QRectF:
        rect = rect or self._image_rect()
        return QRectF(rect.left() + box.x * rect.width(), rect.top() + box.y * rect.height(),
                      box.w * rect.width(), box.h * rect.height())

    def _frame_to_screen(self, frame_rect, rect) -> QRectF:
        fw, fh = self._frame_size
        left, top, w, h = frame_rect
        return QRectF(rect.left() + left / fw * rect.width(), rect.top() + top / fh * rect.height(),
                      w / fw * rect.width(), h / fh * rect.height())

    def _tolerance(self):
        rect = self._image_rect()
        return GRAB_PX / max(rect.width(), 1.0), GRAB_PX / max(rect.height(), 1.0)

    # ---------- mouse / keyboard ----------

    def _frame_point(self, pos):
        """Widget position -> frame pixels, or None outside the picture."""
        rect = self._image_rect()
        if rect.isEmpty() or not rect.contains(pos):
            return None
        fw, fh = self._frame_size
        return ((pos.x() - rect.left()) / rect.width() * fw, (pos.y() - rect.top()) / rect.height() * fh)

    def _board_under(self, frame_point):
        if self._scene is None or frame_point is None:
            return None
        for board in self._scene.boards:
            if board.box is not None and board.box.contains(frame_point):
                return board
        return None

    def _hovered_board(self):
        """The board under the mouse, whose SN is shown."""
        if self._mouse is None or self._editing:
            return None
        board = self._board_under(self._frame_point(self._mouse))
        if board is not None or self._scene is None:
            return board
        rect = self._image_rect()          # a board without an outline: its ring
        for board in self._scene.boards:
            if board.box is None:
                away = self._to_screen(*board.center, rect) - self._mouse
                if max(abs(away.x()), abs(away.y())) <= RING_PX + 4:
                    return board
        return None

    def _mouse_at(self, pos):
        if pos != self._mouse:
            self._mouse = pos
            self.update()

    def leaveEvent(self, event):
        self._mouse_at(None)
        super().leaveEvent(event)

    def _over_target(self, pos):
        """A clickable board or the panel chip is under `pos`."""
        if self._panel_chip is not None and self._panel_chip.contains(pos):
            return True
        return self._board_under(self._frame_point(pos)) is not None

    def _hover_cursor(self, pos):
        if self._editing:
            return
        if self._over_target(pos):
            self.setCursor(Qt.PointingHandCursor)
        elif self._view.zoomed:
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, event):
        pos = event.position()
        if event.button() in (Qt.RightButton, Qt.MiddleButton) and self._image is not None:
            self._pan = (pos, pos)            # the picture can be moved in any mode
            self._pan_moved = False
            return
        if not self._editing:
            if event.button() == Qt.LeftButton and self._image is not None:
                if self._panel_chip is not None and self._panel_chip.contains(pos):
                    self.panelClicked.emit()
                    return
                # a click (board) or, when zoomed in, a drag that moves the picture
                self._press = pos
                self._pan = (pos, pos) if self._view.zoomed else None
                self._pan_moved = False
            return
        if event.button() != Qt.LeftButton:
            return
        point = self._to_norm(pos)
        if point is None:
            return
        self.setFocus()
        hit = roi_mod.hit_test(self._work, point, *self._tolerance()) if self._work else None
        self._drag = (hit or "draw", self._work, point)
        self._drag_moved = False

    def mouseMoveEvent(self, event):
        pos = event.position()
        self._mouse_at(pos)
        if self._pan is not None:
            last, start = self._pan
            if not self._pan_moved and max(abs(pos.x() - start.x()), abs(pos.y() - start.y())) < MIN_DRAG_PX:
                return
            self._pan_moved = True
            self.setCursor(Qt.ClosedHandCursor)
            if self._view.pan(pos.x() - last.x(), pos.y() - last.y(), *self._sizes()):
                self._view_changed()
            self._pan = (pos, start)
            return
        if not self._editing:
            if self._press is not None:
                # not zoomed: a drag moves nothing, but it is not a click either
                if max(abs(pos.x() - self._press.x()), abs(pos.y() - self._press.y())) >= MIN_DRAG_PX:
                    self._pan_moved = True
                return
            self._hover_cursor(pos)
            return
        point = self._to_norm(pos)
        if point is None:
            return
        if self._drag is None:
            hit = roi_mod.hit_test(self._work, point, *self._tolerance()) if self._work else None
            self.setCursor(CURSORS[hit or "draw"])
            return

        mode, start_box, start_point = self._drag
        rect = self._image_rect()
        travelled = max(abs(point[0] - start_point[0]) * rect.width(),
                        abs(point[1] - start_point[1]) * rect.height())
        if not self._drag_moved and travelled < MIN_DRAG_PX:
            return
        self._drag_moved = True
        if mode == "draw":
            self._work = roi_mod.from_points(start_point, point)
        else:
            self._work = roi_mod.drag(mode, start_box, start_point, point)
        self.update()

    def mouseReleaseEvent(self, event):
        if self._pan is not None or self._press is not None:
            click = self._press if event.button() == Qt.LeftButton and not self._pan_moved else None
            self._pan = self._press = None
            self._pan_moved = False
            if self._editing:
                self.setCursor(CURSORS["draw"])
            else:
                self._hover_cursor(event.position())
            if click is not None and not self._editing:
                point = self._frame_point(click)
                if point is not None:
                    self.frameClicked.emit(*point)
            return
        if self._drag is None:
            return
        moved = self._drag_moved
        self._drag = None
        if moved:
            self._work = roi_mod.clamp(self._work)
            self.update()
            self.editChanged.emit()

    def mouseDoubleClickEvent(self, event):
        # double click on the picture (not on a board) = back to the whole frame
        if (not self._editing and event.button() == Qt.LeftButton and self._view.zoomed
                and not self._over_target(event.position())):
            self._press = self._pan = None
            self.fit()
            self._hover_cursor(event.position())
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120.0
        if self._image is None or steps == 0:
            event.ignore()
            return
        pos = event.position()
        self.zoom_by(STEP ** steps, (pos.x(), pos.y()))
        self._hover_cursor(pos)
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if self._editing and key in (Qt.Key_Return, Qt.Key_Enter):
            self.editFinished.emit(True)
        elif self._editing and key == Qt.Key_Escape:
            self.editFinished.emit(False)
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_in()
        elif key == Qt.Key_Minus:
            self.zoom_out()
        elif key == Qt.Key_0:
            self.fit()
        else:
            super().keyPressEvent(event)

    # ---------- painting ----------

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                               | QPainter.SmoothPixmapTransform)
        outer = QPainterPath()
        outer.addRoundedRect(QRectF(self.rect()), 10, 10)
        painter.setClipPath(outer)
        painter.fillPath(outer, qcolor("video_bg"))

        if self._image is None:
            self._paint_placeholder(painter)
            self._paint_caption(painter)
            return

        rect = self._image_rect()
        fw, fh = self._frame_size
        self._paint_image(painter, rect, self._image, (0, 0, fw, fh))
        if self._detail is not None and self._view.zoomed:
            image, _buffer, frame_rect = self._detail
            self._paint_image(painter, rect, image, frame_rect)

        box = self._work if self._editing else self._roi
        if box is not None:
            self._paint_scan_area(painter, rect, box)
        self._panel_chip = None
        if not self._editing and self._scene is not None:
            self._paint_boards(painter, rect)
        self._paint_detections(painter, rect)
        self._paint_banner(painter, rect)
        self._paint_zoom(painter, rect)
        self._paint_caption(painter)

    def _paint_caption(self, painter):
        if self._caption:
            font = sans(8, 700) if self._inset else sans(9, 700)
            self._chip(painter, self._caption, 8, 8, "panel_hi", C["text"], border=True, font=font)
        if self._inset:
            painter.setClipping(False)
            painter.setPen(QPen(qcolor("accent"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)

    def _paint_image(self, painter, rect, image, frame_rect):
        """Draw `image` (covering `frame_rect` of the frame) - only the part on screen."""
        target = self._frame_to_screen(frame_rect, rect)
        visible = target.intersected(QRectF(self.rect()))
        if visible.isEmpty() or target.width() <= 0 or target.height() <= 0:
            return
        sx = image.width() / target.width()
        sy = image.height() / target.height()
        source = QRectF((visible.left() - target.left()) * sx, (visible.top() - target.top()) * sy,
                        visible.width() * sx, visible.height() * sy)
        # magnified a lot: show crisp pixels (focus checking), not a smeared blur
        painter.setRenderHint(QPainter.SmoothPixmapTransform, sx > 0.5)
        painter.drawImage(visible, image, source)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

    def _paint_zoom(self, painter, rect):
        if not self._view.zoomed:
            return
        visible = self._visible_rect(rect)
        focus = f"   ·   {self._focus_text}" if self._focus_text else ""
        self._chip(painter, f"ZOOM {self._view.zoom * 100:.0f}%{focus}   ·   double-click or 0 = whole frame",
                   visible.right() - 10, visible.bottom() - 10, "panel_hi", C["text"], above=True,
                   right=True, bounds=visible, border=True)

    def _paint_placeholder(self, painter):
        title, detail = self._offline or ("STARTING…", "waiting for the first frame")
        tone = "err" if self._offline else "muted"
        painter.setPen(qcolor(tone))
        painter.setFont(sans(16, 700))
        area = QRectF(self.rect())
        painter.drawText(area.adjusted(0, -24, 0, -24), Qt.AlignCenter, title)
        painter.setPen(qcolor("dim"))
        painter.setFont(sans(10))
        painter.drawText(area.adjusted(40, 26, -40, 26), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, detail)

    def _paint_scan_area(self, painter, rect, box):
        screen = self._roi_to_screen(box, rect)

        # dim everything outside the box so the scan area stands out
        shade = QPainterPath()
        shade.addRect(rect)
        hole = QPainterPath()
        hole.addRect(screen)
        painter.fillPath(shade.subtracted(hole), qcolor("video_bg", 150 if self._editing else 105))

        colour = "warn" if self._editing else "accent"
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(qcolor(colour), 2 if self._editing else 1.5))
        painter.drawRect(screen)
        if not self._editing:
            self._paint_corners(painter, screen, colour)

        label = "SCAN AREA · EDITING" if self._editing else "SCAN AREA"
        self._chip(painter, label, screen.left(), screen.top() - 6, colour, "#06121f" if not self._editing else "#2a1c00",
                   above=True, bounds=self._visible_rect(rect))

        if self._editing:
            self._paint_handles(painter, screen)

    def _paint_corners(self, painter, screen, colour):
        length = min(22.0, screen.width() / 3, screen.height() / 3)
        painter.setPen(QPen(qcolor(colour), 4, Qt.SolidLine, Qt.FlatCap))
        for cx, cy, dx, dy in ((screen.left(), screen.top(), 1, 1), (screen.right(), screen.top(), -1, 1),
                               (screen.left(), screen.bottom(), 1, -1), (screen.right(), screen.bottom(), -1, -1)):
            painter.drawLine(QPointF(cx, cy), QPointF(cx + dx * length, cy))
            painter.drawLine(QPointF(cx, cy), QPointF(cx, cy + dy * length))

    def _paint_handles(self, painter, screen):
        xs = (screen.left(), screen.center().x(), screen.right())
        ys = (screen.top(), screen.center().y(), screen.bottom())
        painter.setPen(QPen(qcolor("warn"), 2))
        painter.setBrush(qcolor("text"))
        for ix, x in enumerate(xs):
            for iy, y in enumerate(ys):
                if ix == 1 and iy == 1:
                    continue
                painter.drawRoundedRect(QRectF(x - HANDLE_PX / 2, y - HANDLE_PX / 2, HANDLE_PX, HANDLE_PX), 3, 3)

    def _to_screen(self, x, y, rect):
        fw, fh = self._frame_size
        return QPointF(rect.left() + x / fw * rect.width(), rect.top() + y / fh * rect.height())

    def _paint_boards(self, painter, rect):
        fw, fh = self._frame_size
        if fw <= 0 or fh <= 0:
            return
        visible = self._visible_rect(rect)
        hovered = self._hovered_board()
        label = None
        for board in self._scene.boards:
            colour = board_colour(board)
            if board.box is not None:
                points = [self._to_screen(x, y, rect) for x, y in board.box.corners]
                if not QPolygonF(points).boundingRect().intersects(visible):
                    continue      # zoomed in elsewhere: no label floating over empty space
                if board.needs_operator:
                    fill = QPainterPath()
                    fill.addPolygon(QPolygonF(points))
                    painter.fillPath(fill, qcolor("err", 55))
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(qcolor(colour), 3))
                painter.drawPolygon(QPolygonF(points))
                top = min(p.y() for p in points)
                centre_x = sum(p.x() for p in points) / 4
                badge = QPointF(centre_x, top + 22)
            else:
                centre = self._to_screen(*board.center, rect)
                if not visible.adjusted(-20, -20, 20, 20).contains(centre):
                    continue
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(qcolor(colour), 3))
                painter.drawEllipse(centre, RING_PX, RING_PX)
                badge = QPointF(centre.x(), centre.y() - 36)
            radius = 14
            # a board partly off screen (zoomed in) keeps its number in view
            badge = QPointF(min(max(badge.x(), visible.left() + radius + 4), visible.right() - radius - 4),
                            min(max(badge.y(), visible.top() + radius + 4), visible.bottom() - radius - 30))
            painter.setPen(Qt.NoPen)
            painter.setBrush(qcolor(colour))
            painter.drawEllipse(badge, radius, radius)
            painter.setPen(QColor(BOARD_INK[colour]))
            painter.setFont(sans(11, 800))
            painter.drawText(QRectF(badge.x() - radius, badge.y() - radius, 2 * radius, 2 * radius),
                             Qt.AlignCenter, str(board.number))
            if board is hovered:
                label = (board_text(board), badge, colour)        # drawn last, over the other boards
            elif board_tag(board):
                self._chip(painter, board_tag(board), badge.x(), badge.y() + radius + 4, colour, BOARD_INK[colour],
                           center=True, bounds=visible, font=mono(9, 700))
        if label is not None:
            text, badge, colour = label
            self._chip(painter, text, badge.x(), badge.y() + 18, colour, BOARD_INK[colour],
                       center=True, bounds=visible, font=mono(9, 700), wrap=True)

        if self._scene.panel:
            self._chip(painter, f"PANEL  {self._scene.panel}", visible.left() + 10, visible.top() + 10,
                       "accent", BOARD_INK["accent"], bounds=visible, font=mono(11, 700))
        elif self._panel_required and not self._scene.empty:
            ignored = any(kind_of(p) == "panel_not_read" for p in self._scene.ignored)
            colour = "warn" if ignored else "err"
            self._panel_chip = self._chip(painter, "PANEL CODE NOT READ - click to enter", visible.left() + 10,
                                          visible.top() + 10, colour, BOARD_INK[colour], bounds=visible,
                                          font=sans(10, 800))

    def _paint_detections(self, painter, rect):
        fw, fh = self._frame_size
        if fw <= 0 or fh <= 0:
            return
        visible = self._visible_rect(rect)
        board = self._hovered_board()
        hovered = None
        for det in (self._detections if self._show_codes or self._editing else ()):
            screen = self._frame_to_screen(det.rect, rect)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(qcolor("ok"), 3))
            painter.drawRect(screen)
            if self._mouse is not None and screen.contains(self._mouse) and (board is None or board.sn != det.text):
                hovered = (det.text, screen)
        if hovered is not None:
            text, screen = hovered
            self._chip(painter, text, screen.left(), screen.top() - 6, "ok", "#04210f",
                       above=True, bounds=visible, font=mono(11, 700), wrap=True)

        if self._unreadable is not None and not self._detections:
            screen = self._frame_to_screen(self._unreadable, rect)
            pen = QPen(qcolor("warn"), 3, Qt.DashLine)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(pen)
            painter.drawRect(screen)
            self._chip(painter, "barcode too small or blurred", screen.left(), screen.bottom() + 6,
                       "warn", "#2a1c00", above=False, bounds=visible)

    def _paint_banner(self, painter, rect):
        visible = self._visible_rect(rect)
        if self._editing:
            self._chip(painter, "BARCODE EDIT - the picture as the barcode reader sees it  ·  drag to draw the "
                       "scan area      Enter = done    Esc = cancel",
                       visible.center().x(), visible.top() + 14, "panel_hi", C["text"], center=True, bounds=visible,
                       border=True)
        elif self._scan_area_hint and self._roi is None and (self._scene is None or self._scene.empty) and not self._view.zoomed:
            self._chip(painter, "No scan area set  -  press  ✎ Barcode edit  and drag a box around the boards",
                       visible.center().x(), visible.bottom() - 14, "panel_hi", C["text"], center=True,
                       above=True, bounds=visible, border=True)

    def _chip(self, painter, text, x, y, fill, ink, above=False, center=False,
              bounds=None, font=None, border=False, right=False, wrap=False):
        """A small rounded label anchored at (x, y); kept inside `bounds`.

        `fill` is a palette key, `ink` the text colour as a hex string.
        center / right: x is the chip's middle / right edge instead of its left. wrap: a text wider than `bounds` goes on
        in more lines (a long SN in the small view)."""
        font = font or sans(9, 700)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        lines = [text]
        if wrap and bounds is not None:
            fit = max(8, int((bounds.width() - 28) / metrics.horizontalAdvance("0")))      # monospaced
            lines = [text[i:i + fit] for i in range(0, len(text), fit)]
        w = max(metrics.horizontalAdvance(line) for line in lines) + 18
        h = metrics.height() * len(lines) + 8
        left = x - w / 2 if center else (x - w if right else x)
        top = y - h if above else y
        if bounds is not None:
            left = min(max(left, bounds.left() + 4), max(bounds.right() - w - 4, bounds.left() + 4))
            top = min(max(top, bounds.top() + 4), max(bounds.bottom() - h - 4, bounds.top() + 4))
        body = QRectF(left, top, w, h)
        painter.setPen(QPen(qcolor("border"), 1) if border else Qt.NoPen)
        painter.setBrush(qcolor(fill))
        painter.drawRoundedRect(body, 6, 6)
        painter.setPen(QColor(ink))
        painter.drawText(body, Qt.AlignCenter, "\n".join(lines))
        return body
