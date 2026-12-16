"""The live view area with two cameras: the top camera's view, and - for the
products that capture the bottom too - the bottom camera's view as a small
inset in the bottom-right corner. A click on the inset swaps which camera is
big.

Each camera keeps its own VideoView (zoom, pan, outlines), so swapping only
moves the two widgets: nothing is redrawn from another camera's frames. The
small one cannot be zoomed, panned or clicked into: a press on it swaps.
"""
from PySide6.QtCore import QEvent, QRect, Qt, Signal
from PySide6.QtWidgets import QWidget

INSET_WIDTH = 0.28      # of the live view's width
INSET_MARGIN = 12       # px from the right and bottom edges
INSET_MIN_WIDTH = 160


class LiveStage(QWidget):
    swapped = Signal(bool)          # True = the bottom camera is big now

    def __init__(self, top_view, bottom_view, parent=None):
        super().__init__(parent)
        self.top, self.bottom = top_view, bottom_view
        self.setMinimumSize(top_view.minimumSize())
        for view in (top_view, bottom_view):
            view.setParent(self)
            view.setMinimumSize(0, 0)       # either can be the small one
            view.installEventFilter(self)
        self._dual = False
        self._bottom_big = False
        bottom_view.hide()
        self._layout()

    @property
    def dual(self) -> bool:
        """The bottom camera's view is shown (big or small)."""
        return self._dual

    @property
    def bottom_big(self) -> bool:
        return self._dual and self._bottom_big

    @property
    def big(self):
        return self.bottom if self.bottom_big else self.top

    @property
    def small(self):
        return (self.top if self._bottom_big else self.bottom) if self._dual else None

    def set_dual(self, dual: bool):
        """Show the bottom camera's view (a product that captures the bottom) or not."""
        if dual == self._dual:
            return
        self._dual = dual
        self.bottom.setVisible(dual)
        if not dual and self._bottom_big:
            self.set_bottom_big(False)
        self._layout()

    def set_bottom_big(self, big: bool):
        big = bool(big) and self._dual
        if big == self._bottom_big:
            return
        self._bottom_big = big
        self.small_view_fit()
        self._layout()
        self.swapped.emit(big)

    def swap(self):
        self.set_bottom_big(not self._bottom_big)

    def small_view_fit(self):
        """The view going small shows its whole frame (no zoom in a thumbnail)."""
        small = self.small
        if small is not None:
            small.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout()

    def _inset_rect(self, view) -> QRect:
        width = max(INSET_MIN_WIDTH, int(self.width() * INSET_WIDTH))
        fw, fh = view.frame_size
        height = int(width * fh / fw) if fw > 0 and fh > 0 else int(width * 3 / 4)
        height = min(height, max(self.height() // 2, 90))
        return QRect(self.width() - width - INSET_MARGIN, self.height() - height - INSET_MARGIN, width, height)

    def _layout(self):
        big, small = self.big, self.small
        big.setGeometry(self.rect())
        big.set_inset(False)
        big.lower()
        if small is not None:
            small.setGeometry(self._inset_rect(small))
            small.set_inset(True)
            small.raise_()
        else:
            self.bottom.set_inset(False)

    def relayout(self):
        """A camera's frame size changed: the inset follows its shape."""
        self._layout()

    def eventFilter(self, watched, event):
        if watched is self.small:
            kind = event.type()
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.swap()
                return True
            if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
                        QEvent.MouseMove, QEvent.Wheel, QEvent.KeyPress):
                return True              # a thumbnail: nothing to zoom, pan or click into
        return False
