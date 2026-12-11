"""The SNs of the product's SN list that have not been captured yet."""
from pathlib import Path

from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from ui.sizing import fit_to_content
from ui.theme import C, mono


def ask_save_path(parent, suggested):
    path, _ = QFileDialog.getSaveFileName(parent, "Save the missing SNs", suggested,
                                          "Text file (*.txt);;CSV file (*.csv)")
    return path


class MissingDialog(QDialog):
    def __init__(self, parent, sn_list, ask_path=ask_save_path):
        super().__init__(parent)
        self.setWindowTitle(f"Not captured yet - {sn_list.name}")
        self._ask_path = ask_path
        self.missing = sn_list.missing()
        self._name = sn_list.name

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)
        heading = QLabel(f"{len(self.missing)} of {sn_list.total} SNs not captured yet")
        heading.setStyleSheet("font-size: 12pt; font-weight: 700;")
        root.addWidget(heading)
        hint = QLabel(f"From {sn_list.name}, imported {sn_list.imported_at or '-'}.")
        hint.setObjectName("hint")
        root.addWidget(hint)

        self.text = QPlainTextEdit("\n".join(self.missing))
        self.text.setReadOnly(True)
        self.text.setFont(mono(11))
        self.text.setStyleSheet(f"QPlainTextEdit {{ background: {C['panel_alt']}; border: 1px solid {C['border']};"
                                f" border-radius: 8px; padding: 6px; }}")
        root.addWidget(self.text, 1)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        root.addWidget(self.message)

        buttons = QHBoxLayout()
        self.save_btn = QPushButton("Save as…")
        self.save_btn.setEnabled(bool(self.missing))
        self.save_btn.clicked.connect(self.save)
        buttons.addWidget(self.save_btn)
        buttons.addStretch()
        close = QPushButton("Close")
        close.setProperty("variant", "primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)
        fit_to_content(self, 420, 520)

    def save(self):
        suggested = f"{Path(self._name).stem}_missing.txt"
        path = self._ask_path(self, suggested)
        if not path:
            return
        try:
            body = ("SN\n" if path.lower().endswith(".csv") else "") + "\n".join(self.missing) + "\n"
            Path(path).write_text(body, encoding="utf-8-sig" if path.lower().endswith(".csv") else "utf-8")
        except OSError as exc:
            self.message.setText(f"Could not save: {exc}")
            self.message.setStyleSheet(f"color: {C['err']};")
            return
        self.message.setText(f"Saved {len(self.missing)} SNs to {path}")
        self.message.setStyleSheet(f"color: {C['ok']};")
