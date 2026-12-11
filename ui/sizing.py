"""Open a window at the size its content needs, never below a chosen floor.

A window's explicit setMinimumSize() replaces the minimum its layout would
set. With wider text than on the machine the size was picked on (Segoe UI on
Windows, a bigger font) the window then stayed too small: controls were
squashed and checkbox labels cut off. fit_to_content() keeps the given size as
a floor but never goes below what the layout needs.
"""
from PySide6.QtCore import QSize


def fit_to_content(widget, width: int = 0, height: int = 0) -> None:
    widget.ensurePolished()            # stylesheet fonts change every size hint
    layout = widget.layout()
    layout.activate()
    widget.setMinimumSize(layout.totalMinimumSize().expandedTo(QSize(width, height)))
    w = max(width, layout.totalSizeHint().width(), widget.width() if widget.isVisible() else 0)
    h = max(height, layout.totalSizeHint().height(), widget.height() if widget.isVisible() else 0)
    if layout.hasHeightForWidth():     # word-wrapped notes need more height at this width
        h = max(h, layout.totalHeightForWidth(w))
    widget.resize(w, h)
