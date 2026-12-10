"""Ask the operator for a code the camera could not read.

The field takes typing or a handheld barcode scanner (a scanner types the
code and presses Enter, like a keyboard). The entry is checked against the
profile's rule; a mismatch is shown but allowed, since the operator may know
better than the rule.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from ui.theme import C, mono


class ManualSnDialog(QDialog):
    CLEARED = ""   # value() after "Clear entry"

    def __init__(self, parent, title, prompt, current="", pattern=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        self._pattern = pattern
        self._result = None

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(10)
        heading = QLabel(prompt)
        heading.setWordWrap(True)
        heading.setStyleSheet("font-size: 12pt; font-weight: 700;")
        root.addWidget(heading)
        hint = QLabel("Type it, or scan the label with a handheld scanner.")
        hint.setObjectName("hint")
        root.addWidget(hint)

        self.entry = QLineEdit(current)
        self.entry.setFont(mono(15, 700))
        self.entry.setMinimumHeight(44)
        self.entry.textChanged.connect(self._check)
        self.entry.returnPressed.connect(self._ok)
        root.addWidget(self.entry)
        self.check_label = QLabel("")
        self.check_label.setWordWrap(True)
        root.addWidget(self.check_label)

        buttons = QHBoxLayout()
        if current:
            clear = QPushButton("Clear entry")
            clear.setProperty("variant", "ghost")
            clear.clicked.connect(self._clear)
            buttons.addWidget(clear)
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = QPushButton("OK")
        self.ok_btn.setProperty("variant", "primary")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._ok)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok_btn)
        root.addLayout(buttons)

        self.entry.setFocus(Qt.OtherFocusReason)
        self.entry.selectAll()
        self._check(current)

    def _check(self, text):
        text = text.strip()
        self.ok_btn.setEnabled(bool(text))
        if not text or self._pattern is None:
            self.check_label.setText("")
            return
        if self._pattern.search(text):
            self.check_label.setText("✓ matches this product's rule")
            self.check_label.setStyleSheet(f"color: {C['ok']};")
        else:
            self.check_label.setText("⚠ does not match this product's rule - it will still be used if you press OK")
            self.check_label.setStyleSheet(f"color: {C['warn']};")

    def _ok(self):
        text = self.entry.text().strip()
        if text:
            self._result = text
            self.accept()

    def _clear(self):
        self._result = self.CLEARED
        self.accept()

    def value(self):
        """The entered text, CLEARED to remove an earlier entry, or None when cancelled."""
        return self._result
