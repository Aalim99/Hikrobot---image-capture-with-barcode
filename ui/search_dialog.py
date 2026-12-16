"""Find past captures by SN (or panel code) in the capture reports.

Searches every report in {output}/_reports, newest first, and opens a found
board's image, the full picture, or its folder.
"""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QBrush, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

import capture_report
from ui.sizing import fit_to_content
from ui.theme import C, mono, qcolor

# table column -> report column
SHOWN = (("Date", "Date"), ("Time", "Time"), ("SN", "SN"), ("Board", "Board No"), ("Panel", "Panel"),
         ("Product", "Product"), ("SN source", "SN source"), ("In list", "In SN list"),
         ("Quality", "Quality"), ("Trigger", "Trigger"), ("Attempt", "Attempt"))


def open_path(path) -> bool:
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class SearchDialog(QDialog):
    def __init__(self, parent, output_dir, text="", opener=open_path):
        super().__init__(parent)
        self.setWindowTitle("Find a capture")
        self._output_dir = output_dir
        self._open = opener
        self.hits = []

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)

        top = QHBoxLayout()
        self.entry = QLineEdit(text)
        self.entry.setPlaceholderText("SN or panel code (part of it is enough)")
        self.entry.setFont(mono(13, 700))
        self.entry.setMinimumHeight(40)
        self.entry.returnPressed.connect(self.run_search)
        top.addWidget(self.entry, 1)
        find = QPushButton("Search")
        find.setProperty("variant", "primary")
        find.clicked.connect(self.run_search)
        top.addWidget(find)
        root.addLayout(top)

        self.summary = QLabel("")
        self.summary.setObjectName("hint")
        root.addWidget(self.summary)

        self.table = QTableWidget(0, len(SHOWN))
        self.table.setHorizontalHeaderLabels([name for name, _ in SHOWN])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._refresh_buttons)
        self.table.cellDoubleClicked.connect(lambda *_: self.open_image())
        root.addWidget(self.table, 1)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {C['warn']};")
        root.addWidget(self.message)

        buttons = QHBoxLayout()
        self.image_btn = QPushButton("Open image")
        self.image_btn.clicked.connect(self.open_image)
        self.full_btn = QPushButton("Open full picture")
        self.full_btn.clicked.connect(self.open_full)
        self.bottom_btn = QPushButton("Open bottom")
        self.bottom_btn.setToolTip("The board's bottom (bottom camera), else the whole bottom picture")
        self.bottom_btn.clicked.connect(self.open_bottom)
        self.folder_btn = QPushButton("Open folder")
        self.folder_btn.clicked.connect(self.open_folder)
        for button in (self.image_btn, self.full_btn, self.bottom_btn, self.folder_btn):
            buttons.addWidget(button)
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)

        self.entry.setFocus(Qt.OtherFocusReason)
        self.run_search()
        fit_to_content(self, 980, 560)

    # ---------- searching ----------

    def run_search(self):
        text = self.entry.text().strip()
        result = capture_report.search(self._output_dir, text)
        self.hits = result.hits
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.hits))
        for row, hit in enumerate(self.hits):
            for column, (_, key) in enumerate(SHOWN):
                item = QTableWidgetItem(hit.value(key))
                if key == "SN":
                    item.setFont(mono(10, 700))
                if key == "In SN list" and hit.value(key) == "no":
                    item.setForeground(QBrush(qcolor("err")))
                self.table.setItem(row, column, item)
        if not capture_report.report_files(self._output_dir):
            summary = "No capture reports yet - they start with the next capture."
        elif not self.hits:
            summary = f"Nothing found for '{text}'." if text else "The reports are empty."
        else:
            what = f"for '{text}'" if text else "(newest first)"
            more = f" - showing the newest {len(self.hits)}, type more of the SN to narrow it" \
                if result.truncated else ""
            summary = f"{len(self.hits)} board{'s' if len(self.hits) != 1 else ''} {what}{more}."
        if result.unreadable:
            summary += f"  {len(result.unreadable)} report file(s) could not be read."
        self.summary.setText(summary)
        self.message.setText("")
        if self.hits:
            self.table.selectRow(0)
        self._refresh_buttons()

    # ---------- opening ----------

    def selected(self):
        row = self.table.currentRow()
        return self.hits[row] if 0 <= row < len(self.hits) else None

    def _refresh_buttons(self):
        hit = self.selected()
        self.image_btn.setEnabled(hit is not None and hit.image is not None)
        self.full_btn.setEnabled(hit is not None and hit.full_image is not None)
        self.bottom_btn.setEnabled(hit is not None and hit.bottom_image is not None)
        self.folder_btn.setEnabled(hit is not None and hit.folder is not None)

    def _open_path(self, path):
        if path is None:
            return
        if not path.exists():
            self.message.setText(f"Not found: {path} - moved or deleted?")
            return
        self.message.setText("")
        self._open(path)

    def open_image(self):
        hit = self.selected()
        if hit is not None:
            self._open_path(hit.image or hit.full_image)

    def open_full(self):
        hit = self.selected()
        if hit is not None:
            self._open_path(hit.full_image)

    def open_bottom(self):
        hit = self.selected()
        if hit is not None:
            self._open_path(hit.bottom_image)

    def open_folder(self):
        hit = self.selected()
        if hit is not None:
            self._open_path(hit.folder)
