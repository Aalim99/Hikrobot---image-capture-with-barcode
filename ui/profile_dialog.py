"""Edit the product profiles: which barcode is the board SN, panel mode,
expected board count, and the board size the app has learned.

"Codes in view" lists the codes the camera read in the last few seconds:
picking one tests it against the SN rule, and "Use as SN" sets the SN type
and pattern from it (profiles.pattern_for)."""
import copy

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

import quality
from board_rules import is_2d
from profiles import MAX_OUTLINE_BUFFER, Profile, pattern_for
from ui.sizing import fit_to_content
from ui.theme import C


def _note(text=""):
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


class ProfileDialog(QDialog):
    def __init__(self, parent, store, codes=(), bottom_camera=""):
        """`codes`: (text, symbology) of the codes read under the camera lately.
        `bottom_camera`: the bottom camera chosen in Settings ("" = none yet)."""
        super().__init__(parent)
        self.setWindowTitle("Product profiles")
        self._profiles = [copy.deepcopy(p) for p in store.profiles]
        self._codes = {text: symbology for text, symbology in codes}
        self._active = store.active
        self._current = None
        self._loading = False

        root = QHBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(16)

        # ---- list ----
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(240)
        self.list.currentRowChanged.connect(self._select)
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, slot in (("New", self._new), ("Duplicate", self._duplicate), ("Delete", self._delete)):
            button = QPushButton(text)
            button.setProperty("variant", "ghost")
            button.clicked.connect(slot)
            row.addWidget(button)
        left.addLayout(row)
        root.addLayout(left)

        # ---- form ----
        card = QFrame()
        card.setObjectName("card")
        right = QVBoxLayout(card)
        right.setContentsMargins(18, 14, 18, 16)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(14)

        self.name = QLineEdit()
        form.addRow("Product name", self.name)
        self.code_type = QComboBox()
        self.code_type.addItem("1D barcode (lines)", "1d")
        self.code_type.addItem("2D code (QR / DataMatrix)", "2d")
        form.addRow("Board SN is a", self.code_type)

        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText(r"e.g. ^\d{8}$")
        presets = QComboBox()
        presets.addItem("Presets…")
        for label, regex in (("Exactly 8 digits", r"^\d{8}$"), ("Exactly 10 digits", r"^\d{10}$"),
                             ("Digits only, any length", r"^\d+$"), ("Letters and digits (no -)", r"^[A-Z0-9]+$"),
                             ("Letters, digits and -", r"^[A-Z0-9-]+$")):
            presets.addItem(label, regex)
        presets.activated.connect(lambda i: i > 0 and self.pattern.setText(presets.itemData(i)))
        self.presets = presets
        row = QHBoxLayout()
        row.addWidget(self.pattern, 1)
        row.addWidget(presets)
        form.addRow("SN pattern", row)

        self.code_pick = QComboBox()
        self.code_pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.code_pick.setMinimumContentsLength(24)    # long codes must not widen the dialog
        self.use_code_btn = QPushButton("Use as SN")
        self.use_code_btn.setEnabled(False)
        self.use_code_btn.setProperty("variant", "ghost")
        self.use_code_btn.setToolTip("Set 'Board SN is a' and the SN pattern from the chosen code: the same "
                                     "digits, letters and other characters in the same places.")
        if self._codes:
            self.code_pick.addItem(f"Pick one of {len(self._codes)} code{'s' if len(self._codes) != 1 else ''} "
                                   "read under the camera…")
            for text, symbology in self._codes.items():
                self.code_pick.addItem(f"{text}   ({symbology})", text)
        else:
            self.code_pick.addItem("Put a board under the camera to list its codes here")
            self.code_pick.setEnabled(False)
        self.code_pick.activated.connect(self._code_picked)
        self.use_code_btn.clicked.connect(self._use_code)
        row = QHBoxLayout()
        row.addWidget(self.code_pick, 1)
        row.addWidget(self.use_code_btn)
        form.addRow("Codes in view", row)

        self.sample = QLineEdit()
        self.sample.setPlaceholderText("type a code from a label, or pick one above, to test it")
        self.sample_result = QLabel("")
        row = QHBoxLayout()
        row.addWidget(self.sample, 1)
        row.addWidget(self.sample_result)
        form.addRow("Test", row)

        self.panel = QCheckBox("Panel code required - it names the folder")
        form.addRow("Panel", self.panel)
        self.panel_pattern = QLineEdit()
        self.panel_pattern.setPlaceholderText("empty = any 2D code that is not on a board")
        form.addRow("Panel pattern", self.panel_pattern)

        self.expected = QSpinBox()
        self.expected.setRange(0, 200)
        self.expected.setSpecialValueText("any number")
        self.expected.setFixedWidth(150)
        form.addRow("Boards in view", self.expected)

        self.tolerance = QDoubleSpinBox()
        self.tolerance.setRange(4, 80)
        self.tolerance.setDecimals(0)
        self.tolerance.setFixedWidth(150)
        form.addRow("Background difference", self.tolerance)

        self.buffer = QSpinBox()
        self.buffer.setRange(0, int(MAX_OUTLINE_BUFFER * 100))
        self.buffer.setSuffix(" %")
        self.buffer.setFixedWidth(150)
        self.buffer.setToolTip("Extra space round every board outline, on each side, as a share of the "
                               "board's shorter side. The outline on screen and the saved crop include it.")
        form.addRow("Outline buffer", self.buffer)

        self.bottom = QCheckBox("Capture the bottom too (bottom camera)")
        self.bottom.setToolTip("Every capture of this product also takes the bottom camera's picture (under the "
                               "glass), saved next to the top one as ..._bottom.")
        form.addRow("Bottom", self.bottom)
        right.addLayout(form)
        self.bottom_note = _note("No bottom camera is chosen yet: choose it in Settings → Bottom camera.")
        self.bottom_note.setVisible(False)
        self._bottom_camera = bottom_camera
        right.addWidget(self.bottom_note)

        right.addWidget(_note("Panel OFF (boards already cut): every board's outline is found "
                              "automatically on the plain background. 'Background difference' is how "
                              "different a board must look from the background; raise it if shadows are "
                              "picked up as boards, lower it if a board is missed. 'Outline buffer' "
                              "adds space round every outline so the crop holds the whole board."))
        geo_row = QHBoxLayout()
        self.geometry_label = QLabel("")
        self.geometry_label.setWordWrap(True)
        forget = QPushButton("Forget")
        forget.setProperty("variant", "ghost")
        forget.clicked.connect(self._forget_geometry)
        geo_row.addWidget(self.geometry_label, 1)
        geo_row.addWidget(forget)
        right.addLayout(geo_row)
        quality_row = QHBoxLayout()
        self.quality_label = QLabel("")
        self.quality_label.setWordWrap(True)
        self.forget_quality_btn = QPushButton("Forget")
        self.forget_quality_btn.setProperty("variant", "ghost")
        self.forget_quality_btn.setToolTip("Learn this product's normal picture again from the next good captures "
                                           "(after changing the lens, light or exposure)")
        self.forget_quality_btn.clicked.connect(self._forget_quality)
        quality_row.addWidget(self.quality_label, 1)
        quality_row.addWidget(self.forget_quality_btn)
        right.addLayout(quality_row)
        self.errors = QLabel("")
        self.errors.setWordWrap(True)
        self.errors.setStyleSheet(f"color: {C['err']};")
        right.addWidget(self.errors)
        right.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.save_btn = QPushButton("Save")
        self.save_btn.setProperty("variant", "primary")
        self.save_btn.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save_btn)
        right.addLayout(buttons)
        root.addWidget(card, 1)

        for widget in (self.name, self.pattern, self.panel_pattern, self.sample):
            widget.textChanged.connect(self._changed)
        self.code_type.currentIndexChanged.connect(self._changed)
        self.panel.toggled.connect(self._changed)
        self.expected.valueChanged.connect(self._changed)
        self.tolerance.valueChanged.connect(self._changed)
        self.buffer.valueChanged.connect(self._changed)
        self.bottom.toggled.connect(self._changed)

        self._refresh_list()
        names = [p.name for p in self._profiles]
        self.list.setCurrentRow(names.index(self._active) if self._active in names else 0)
        # _refresh_list already made row 0 current while loading, so when the
        # active profile is the first one no row change fires: fill the form here
        self._select(self.list.currentRow())
        fit_to_content(self, 900, 620)

    # ---- list handling ----

    def _refresh_list(self):
        self._loading = True
        row = self.list.currentRow()
        self.list.clear()
        for profile in self._profiles:
            self.list.addItem(profile.name)
        self.list.setCurrentRow(min(max(row, 0), len(self._profiles) - 1))
        self._loading = False

    def _select(self, row):
        if self._loading or row < 0 or row >= len(self._profiles):
            return
        self._current = self._profiles[row]
        p = self._current
        self._loading = True
        self.name.setText(p.name)
        self.code_type.setCurrentIndex(max(self.code_type.findData(p.board_code), 0))
        self.pattern.setText(p.sn_pattern)
        self.panel.setChecked(p.panel_enabled)
        self.panel_pattern.setText(p.panel_pattern)
        self.expected.setValue(p.expected_boards)
        self.tolerance.setValue(p.background_tolerance)
        self.buffer.setValue(int(round(p.outline_buffer * 100)))
        self.bottom.setChecked(p.capture_bottom)
        self._loading = False
        self._changed()

    def _unique(self, base):
        names = {p.name for p in self._profiles}
        name, n = base, 2
        while name in names:
            name, n = f"{base} ({n})", n + 1
        return name

    def _new(self):
        self._profiles.append(Profile(name=self._unique("New product"), panel_enabled=False))
        self._refresh_list()
        self.list.setCurrentRow(len(self._profiles) - 1)

    def _duplicate(self):
        if self._current is None:
            return
        clone = copy.deepcopy(self._current)
        clone.name = self._unique(f"{self._current.name} copy")
        self._profiles.append(clone)
        self._refresh_list()
        self.list.setCurrentRow(len(self._profiles) - 1)

    def _delete(self):
        if len(self._profiles) <= 1 or self._current is None:
            return
        self._profiles.remove(self._current)
        self._current = None
        self._refresh_list()
        self._select(self.list.currentRow())

    def _forget_geometry(self):
        if self._current is not None:
            self._current.geometry = None
            self._changed()

    def _forget_quality(self):
        if self._current is not None:
            self._current.quality_ref = None
            self._changed()

    def _code_picked(self, index):
        text = self.code_pick.itemData(index)
        if text:
            self.sample.setText(text)    # tested against the SN rule (_changed)
        self.use_code_btn.setEnabled(bool(text) and self._current is not None)

    def _use_code(self):
        """The chosen code is this product's SN: set the code type and pattern from it."""
        text = self.code_pick.currentData()
        if not text or self._current is None:
            return
        symbology = self._codes.get(text, "")
        self._loading = True
        self.code_type.setCurrentIndex(max(self.code_type.findData("2d" if is_2d(symbology) else "1d"), 0))
        self.pattern.setText(pattern_for(text))
        self.sample.setText(text)
        self._loading = False
        self._changed()

    # ---- editing ----

    def _changed(self, *_):
        if self._loading or self._current is None:
            return
        p = self._current
        p.name = self.name.text().strip()
        p.board_code = self.code_type.currentData()
        p.sn_pattern = self.pattern.text().strip()
        p.panel_enabled = self.panel.isChecked()
        p.panel_pattern = self.panel_pattern.text().strip()
        p.expected_boards = self.expected.value()
        p.background_tolerance = float(self.tolerance.value())
        p.outline_buffer = self.buffer.value() / 100.0
        p.capture_bottom = self.bottom.isChecked()
        self.bottom_note.setVisible(p.capture_bottom and not self._bottom_camera)
        self.panel_pattern.setEnabled(p.panel_enabled)
        item = self.list.currentItem()
        if item is not None and p.name:
            item.setText(p.name)

        self.sample_result.setText(self._test_text(p))
        good = self.sample_result.text().startswith("✓")
        self.sample_result.setStyleSheet(f"color: {C['ok' if good else 'muted']}; font-weight: 700;")
        self.use_code_btn.setEnabled(bool(self.code_pick.currentData()))

        g = p.geometry
        if g:
            self.geometry_label.setText(f"Board size learned from {g.get('samples', 0)} boards: "
                                        f"{g['w']:.0f} × {g['h']:.0f} px. Panels of this product get a crop per board.")
            self.geometry_label.setStyleSheet(f"color: {C['ok']};")
        else:
            self.geometry_label.setText("Board size not learned yet. Capture this product's boards cut (panel OFF) "
                                        "once; after that, panels of it also get a crop per board.")
            self.geometry_label.setStyleSheet(f"color: {C['muted']};")

        ref = p.quality_ref
        if quality.ready(ref):
            parts = [f"sharpness {ref['sharpness']:.1f}" if ref.get("sharpness") else "",
                     f"brightness {ref['brightness']:.0f}" if ref.get("brightness") is not None else ""]
            self.quality_label.setText(f"Normal picture learned from {ref['samples']} boards: "
                                       + ", ".join(t for t in parts if t) + ".")
            self.quality_label.setStyleSheet(f"color: {C['ok']};")
        else:
            have = ref.get("samples", 0) if ref else 0
            self.quality_label.setText(f"Normal picture not learned yet ({have} of {quality.MIN_SAMPLES} boards). "
                                       "It is learned from the boards of good captures; until then only very "
                                       "dark or burnt-out pictures are held.")
            self.quality_label.setStyleSheet(f"color: {C['muted']};")
        self.forget_quality_btn.setEnabled(bool(ref))
        self._validate()

    def _test_text(self, p):
        """The Test row's verdict on the sample: the SN rule is a code type and a pattern.
        The type is known for a code read under the camera (Codes in view)."""
        sample = self.sample.text().strip()
        if not sample:
            return ""
        symbology = self._codes.get(sample)
        if symbology is not None and is_2d(symbology) != (p.board_code == "2d"):
            return f"✗ not an SN: it is a {'2D code' if is_2d(symbology) else '1D barcode'}"
        regex = p.sn_regex()
        if regex is not None and regex.search(sample):
            return "✓ board SN"
        return "✗ not an SN: pattern does not match"

    def _validate(self):
        problems = []
        names = [p.name for p in self._profiles]
        for p in self._profiles:
            problems += [f"{p.name or '(no name)'}: {e}" for e in p.errors()]
        duplicates = {n for n in names if names.count(n) > 1}
        problems += [f"Two profiles are called '{n}'." for n in sorted(duplicates)]
        self.errors.setText("\n".join(problems))
        self.save_btn.setEnabled(not problems)

    def _save(self):
        self._validate()
        if self.save_btn.isEnabled():
            if self._current is not None:
                self._active = self._current.name
            self.accept()

    def result_profiles(self):
        """(profiles, active name) after Save."""
        return self._profiles, self._active
