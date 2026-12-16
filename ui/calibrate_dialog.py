"""Calibrate the bottom camera (Settings -> Bottom camera -> Calibrate...).

The operator puts ONE board on the glass and presses Add place: the board's
middle is found in the top picture and in the bottom picture (board_finder:
a board on a plain background). Then the board is moved - the corners of the
glass, the middle - and Add place again, at least 4 times (6 is better: from
5 a place found wrongly is left out by itself). When the bottom camera cannot
find the board by itself (a busy background under the glass) the operator
clicks the board's middle in the bottom picture instead.

From 4 places the fit is shown: its error, and each place's outline where the
calibration puts it in the bottom picture - it should sit on the board.
Save keeps the calibration (stored with the Settings' OK), Cancel the old one.
"""
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import bottom_calibration as bc
from board_finder import find_separate_boards
from ui.sizing import fit_to_content
from ui.theme import C, mono, qcolor, sans

FIND_MAX_SIDE = 1600      # boards are found on a copy this big (fast; boxes come back in full pixels)
SHOW_MAX_SIDE = 900       # the pictures shown are scaled to at most this
REFRESH_MS = 400


def find_boards(frame, tolerance):
    """The boards lying separately in `frame` (BoardBoxes in its pixels)."""
    small, scale = frame.preview(FIND_MAX_SIDE)
    return find_separate_boards(small, scale, tolerance=tolerance)


class PicturePane(QWidget):
    """One camera's picture, scaled to fit, with the places drawn on it.
    With `clickable`, a click gives the point in the picture's own pixels."""

    clicked = Signal(float, float)

    def __init__(self, title):
        super().__init__()
        self.title = title
        self.setMinimumSize(360, 270)
        self._image = None           # QImage of the shown (scaled) picture
        self._size = (0, 0)          # the camera picture's own size
        self.points = []             # (x, y, label) in picture pixels
        self.quads = []              # 4 x 2 arrays in picture pixels
        self.clickable = False

    def show_frame(self, frame):
        rgb, _ = frame.fast_preview(SHOW_MAX_SIDE)
        self._image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888).copy()
        self._size = (frame.width, frame.height)
        self.update()

    def set_clickable(self, clickable):
        self.clickable = clickable
        self.setCursor(Qt.CrossCursor if clickable else Qt.ArrowCursor)
        self.update()

    def _rect(self):
        w, h = self._size
        if not w or not h:
            return QRectF()
        top = 26.0
        scale = min(self.width() / w, (self.height() - top) / h)
        return QRectF((self.width() - w * scale) / 2, top + (self.height() - top - h * scale) / 2,
                      w * scale, h * scale)

    def _to_screen(self, x, y, rect):
        return QPointF(rect.left() + x / self._size[0] * rect.width(), rect.top() + y / self._size[1] * rect.height())

    def mousePressEvent(self, event):
        rect = self._rect()
        pos = event.position()
        if self.clickable and event.button() == Qt.LeftButton and rect.contains(pos):
            self.clicked.emit((pos.x() - rect.left()) / rect.width() * self._size[0],
                              (pos.y() - rect.top()) / rect.height() * self._size[1])

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(qcolor("accent" if self.clickable else "muted"))
        painter.setFont(sans(10, 800))
        caption = self.title + ("   - click the middle of the board" if self.clickable else "")
        painter.drawText(QRectF(0, 0, self.width(), 22), Qt.AlignLeft | Qt.AlignVCenter, caption)
        rect = self._rect()
        if self._image is None or rect.isEmpty():
            painter.fillRect(QRectF(0, 26, self.width(), self.height() - 26), qcolor("panel_alt"))
            painter.drawText(self.rect(), Qt.AlignCenter, "no picture")
            return
        painter.drawImage(rect, self._image)
        if self.clickable:
            painter.setPen(QPen(qcolor("accent"), 3))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)
        for quad in self.quads:
            painter.setPen(QPen(qcolor("ok"), 2))
            painter.drawPolygon(QPolygonF([self._to_screen(x, y, rect) for x, y in quad]))
        painter.setFont(mono(9, 800))
        for x, y, label in self.points:
            centre = self._to_screen(x, y, rect)
            painter.setPen(QPen(qcolor("warn"), 2))
            painter.setBrush(qcolor("warn"))
            painter.drawEllipse(centre, 5, 5)
            painter.drawText(QRectF(centre.x() + 7, centre.y() - 18, 40, 16), Qt.AlignLeft, label)


class CalibrateDialog(QDialog):
    def __init__(self, parent, top_camera, bottom_camera, tolerance=18.0, current=None):
        super().__init__(parent)
        self.setWindowTitle("Calibrate the bottom camera")
        self._top, self._bottom = top_camera, bottom_camera
        self._tolerance = tolerance
        self.places = []             # (top point, bottom point, top box)
        self._waiting = None         # (top point, top box, sizes): the bottom point is to be clicked
        self._sizes = None           # (top size, bottom size) of the places so far
        self.calibration = None      # the result, once it fits

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)
        heading = QLabel("Calibrate the bottom camera")
        heading.setStyleSheet("font-size: 12pt; font-weight: 700;")
        root.addWidget(heading)
        steps = QLabel("1. Put ONE board on the glass, on its own.   2. Press Add place.   3. Move the board "
                       "(each corner of the glass, the middle) and Add place again: at least 4 places, "
                       "6 is better. The green outlines then show where each board is in the bottom "
                       "picture: they should sit on the board.")
        steps.setObjectName("hint")
        steps.setWordWrap(True)
        root.addWidget(steps)
        if current is not None:
            now = QLabel(f"Now: {current.summary()}. Save replaces it, Cancel keeps it.")
            now.setObjectName("hint")
            now.setWordWrap(True)
            root.addWidget(now)

        panes = QHBoxLayout()
        panes.setSpacing(12)
        self.top_pane = PicturePane("TOP CAMERA")
        self.bottom_pane = PicturePane("BOTTOM CAMERA")
        self.bottom_pane.clicked.connect(self._bottom_clicked)
        panes.addWidget(self.top_pane, 1)
        panes.addWidget(self.bottom_pane, 1)
        root.addLayout(panes, 1)

        self.by_hand = QCheckBox("Click the board in the bottom picture myself (busy background under the glass)")
        self.by_hand.toggled.connect(lambda _on: self._cancel_click())
        root.addWidget(self.by_hand)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        root.addWidget(self.message)
        self.fit_text = QLabel("")
        self.fit_text.setFont(mono(9))
        self.fit_text.setWordWrap(True)
        root.addWidget(self.fit_text)

        buttons = QHBoxLayout()
        self.add_btn = QPushButton("Add place")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.clicked.connect(self.add_place)
        buttons.addWidget(self.add_btn)
        self.undo_btn = QPushButton("Remove last")
        self.undo_btn.clicked.connect(self.remove_last)
        buttons.addWidget(self.undo_btn)
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.save_btn = QPushButton("Save")
        self.save_btn.setProperty("variant", "primary")
        self.save_btn.clicked.connect(self.accept)
        buttons.addWidget(self.save_btn)
        root.addLayout(buttons)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(REFRESH_MS)
        self._refresh()
        self._update()
        fit_to_content(self, 980, 680)

    # ---------- places ----------

    def _say(self, text, colour="text"):
        self.message.setStyleSheet(f"color: {C[colour]};")
        self.message.setText(text)

    def add_place(self):
        top, bottom = self._top.latest(), self._bottom.latest()
        if top is None or bottom is None or not self._bottom.connected:
            self._say(f"No picture from the {'top' if top is None else 'bottom'} camera.", "err")
            return
        sizes = ((top.width, top.height), (bottom.width, bottom.height))
        if self._sizes is not None and sizes != self._sizes:
            self._say("A camera's picture size changed: the places so far are cleared - start again.", "warn")
            self.places.clear()
        boxes = find_boards(top, self._tolerance)
        if len(boxes) != 1:
            self._say(f"Top camera: {len(boxes) or 'no'} board{'s' if len(boxes) != 1 else ''} found - put exactly "
                      "ONE board on the glass, on its own, on a plain background.", "err")
            return
        box = boxes[0]
        if not self.by_hand.isChecked():
            found = find_boards(bottom, self._tolerance)
            if len(found) == 1:
                self._sizes = sizes
                self._add(box.center, found[0].center, box)
                return
            self._say(f"Bottom camera: the board was not found by itself ({len(found)} found) - click the middle "
                      "of the board in the bottom picture.", "warn")
        else:
            self._say("Click the middle of the board in the bottom picture.", "accent")
        self._waiting = (box.center, box, sizes)
        self.bottom_pane.set_clickable(True)
        self.add_btn.setEnabled(False)

    def _bottom_clicked(self, x, y):
        if self._waiting is None:
            return
        centre, box, sizes = self._waiting
        self._cancel_click()
        self._sizes = sizes
        self._add(centre, (x, y), box)

    def _cancel_click(self):
        self._waiting = None
        self.bottom_pane.set_clickable(False)
        self.add_btn.setEnabled(True)

    def _add(self, top_point, bottom_point, box):
        self.places.append((tuple(top_point), tuple(bottom_point), box))
        left = bc.MIN_PLACES - len(self.places)
        self._say(f"Place {len(self.places)} added. " + (f"Move the board and add {left} more." if left > 0 else
                  "Move the board and add more places, or Save."), "ok")
        self._update()

    def remove_last(self):
        self._cancel_click()
        if self.places:
            self.places.pop()
            self._say(f"Place {len(self.places) + 1} removed.")
        if not self.places:
            self._sizes = None
        self._update()

    def _update(self):
        """Fit again after every change; show the places and how well they fit."""
        self.calibration = None
        self.bottom_pane.quads = []
        lines = []
        if len(self.places) >= bc.MIN_PLACES:
            top_size, bottom_size = self._sizes
            try:
                self.calibration = bc.fit([(t, b) for t, b, _ in self.places], top_size, bottom_size,
                                          top_serial=getattr(self._top, "serial", ""),
                                          bottom_serial=getattr(self._bottom, "serial", ""))
            except bc.CalibrationError as exc:
                lines.append(str(exc))
        if self.calibration is not None:
            mapped = bc.to_bottom(self.calibration.h, [t for t, _, _ in self.places])
            self.bottom_pane.quads = [bc.bottom_quad(self.calibration.h, box) for _, _, box in self.places]
            summary = self.calibration.summary()
            lines.append(summary[0].upper() + summary[1:])
            lines.append("   ".join(f"{i}: {np.hypot(*(np.array(b) - m)):.1f} px" + ("" if used else " (left out)")
                                   for i, ((_, b, _), m, used) in enumerate(zip(self.places, mapped,
                                                                               self.calibration.used), start=1)))
        elif len(self.places) < bc.MIN_PLACES:
            lines.append(f"{len(self.places)} of at least {bc.MIN_PLACES} places.")
        self.top_pane.points = [(t[0], t[1], str(i)) for i, (t, _, _) in enumerate(self.places, start=1)]
        self.bottom_pane.points = [(b[0], b[1], str(i)) for i, (_, b, _) in enumerate(self.places, start=1)]
        self.fit_text.setText("\n".join(lines))
        self.save_btn.setEnabled(self.calibration is not None)
        self.undo_btn.setEnabled(bool(self.places))
        self.top_pane.update()
        self.bottom_pane.update()

    def _refresh(self):
        for camera, pane in ((self._top, self.top_pane), (self._bottom, self.bottom_pane)):
            frame = camera.latest() if getattr(camera, "connected", True) else None
            if frame is not None:
                pane.show_frame(frame)

    def done(self, result):
        self._timer.stop()
        super().done(result)
