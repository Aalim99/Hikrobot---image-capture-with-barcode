"""The Barcode edit panel: the product's barcode image settings, shown in
the sidebar while Barcode edit is on (F3).

Every change is sent at once (lookChanged), so the live view, which shows
the picture the way the barcode reader sees it, follows the sliders, and the
panel says how many codes are read with the settings and without them.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from barcode_image import LIMITS, Look
from ui.theme import C, mono

# field -> (label, slider steps per unit, value text, tooltip)
SLIDERS = {
    "brightness": ("Brightness", 1, lambda v: f"{v:+.0f}",
                   "Lighter (+) or darker (-) everywhere. For a picture that is too dark or too light."),
    "contrast": ("Contrast", 100, lambda v: f"×{v:.2f}",
                 "Pulls dark and light apart (above 1) around mid-grey. For a pale, washed-out print."),
    "gamma": ("Gamma (mid-tones)", 100, lambda v: f"{v:.2f}",
              "Above 1 lifts the dark tones, below 1 darkens the light ones, without clipping black or white."),
    "sharpen": ("Sharpen", 10, lambda v: f"{v:.1f}",
                "Crisper edges for a slightly blurred code. Too much makes noise look like code."),
    "even_light": ("Even out lighting", 10, lambda v: "off" if v == 0 else f"{v:.1f}",
                   "Evens out glare and shadow across the label (local contrast). For glossy labels and uneven light."),
}
DENOISE = (("Off", 0), ("Light", 1), ("Strong (2D codes)", 2))


def _caption(text):
    label = QLabel(text)
    label.setObjectName("caption")
    return label


class BarcodeEditPanel(QFrame):
    lookChanged = Signal(object)      # barcode_image.Look

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(8)

        layout.addWidget(_caption("BARCODE EDIT"))
        self.product = QLabel("")
        self.product.setFont(mono(11, 700))
        self.product.setWordWrap(True)
        layout.addWidget(self.product)
        area = QLabel("Scan area: drag a box on the picture. Clear box = the whole picture.")
        area.setObjectName("hint")
        area.setWordWrap(True)
        layout.addWidget(area)

        layout.addSpacing(6)
        layout.addWidget(_caption("BARCODE IMAGE"))
        # every text here either wraps or is short: the sidebar is narrow, and Windows' font is large
        self.invert = QCheckBox("Invert")
        self.invert.setToolTip("Dark becomes light and light dark: for white or laser-etched codes on a dark "
                               "surface. Needed for 1D barcodes with light bars; it stops ordinary dark-on-light "
                               "1D barcodes being read. QR and DataMatrix are read either way.")
        self.invert.toggled.connect(self._changed)
        layout.addWidget(self.invert)
        invert_hint = QLabel("For a light code on a dark surface.")
        invert_hint.setObjectName("hint")
        invert_hint.setWordWrap(True)
        layout.addWidget(invert_hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        self.sliders, self._values = {}, {}
        for row, (key, (label, steps, _text, tip)) in enumerate(SLIDERS.items()):
            name = QLabel(label)
            name.setToolTip(tip)
            slider = QSlider(Qt.Horizontal)
            low, high = LIMITS[key]
            slider.setRange(int(round(low * steps)), int(round(high * steps)))
            slider.setPageStep(max(1, steps // 2) if steps > 1 else 10)
            slider.setToolTip(tip)
            slider.valueChanged.connect(self._changed)
            value = QLabel("")
            value.setFont(mono(9, 700))
            value.setMinimumWidth(44)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(name, 2 * row, 0, 1, 2)
            grid.addWidget(slider, 2 * row + 1, 0)
            grid.addWidget(value, 2 * row + 1, 1)
            self.sliders[key], self._values[key] = slider, value
        layout.addLayout(grid)

        name = QLabel("Noise reduction")
        name.setToolTip("Removes specks. Strong suits 2D codes; it can smear the thin bars of a 1D barcode.")
        layout.addWidget(name)
        self.denoise = QComboBox()
        self.denoise.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.denoise.setMinimumContentsLength(8)
        for text, value in DENOISE:
            self.denoise.addItem(text, value)
        self.denoise.setToolTip(name.toolTip())
        self.denoise.currentIndexChanged.connect(self._changed)
        layout.addWidget(self.denoise)

        self.reset_btn = QPushButton("Reset all")
        self.reset_btn.setToolTip("Every setting off: the reader gets the camera picture as it is")
        self.reset_btn.setProperty("variant", "ghost")
        self.reset_btn.clicked.connect(lambda: self.set_look(Look(), emit=True))
        layout.addWidget(self.reset_btn)

        layout.addSpacing(6)
        layout.addWidget(_caption("CODES READ"))
        self.count = QLabel("…")
        self.count.setFont(mono(20, 800))
        layout.addWidget(self.count)
        self.compare = QLabel("")
        self.compare.setObjectName("hint")
        self.compare.setWordWrap(True)
        layout.addWidget(self.compare)

        note = QLabel("Only what the barcode reader sees changes. The live view and the saved pictures stay the "
                      "camera's picture. Done saves the scan area and these settings for this product; "
                      "Cancel (Esc) keeps the old ones.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addSpacing(4)
        layout.addWidget(note)
        layout.addStretch()
        self.set_look(Look())

    # ---- state ----

    def set_product(self, name: str):
        self.product.setText(name)

    def set_look(self, look: Look, emit: bool = False):
        self._loading = True
        self.invert.setChecked(look.invert)
        for key, slider in self.sliders.items():
            slider.setValue(int(round(getattr(look, key) * SLIDERS[key][1])))
        self.denoise.setCurrentIndex(max(self.denoise.findData(look.denoise), 0))
        self._loading = False
        self._show_values()
        if emit:
            self.lookChanged.emit(self.look())

    def look(self) -> Look:
        values = {key: slider.value() / SLIDERS[key][1] for key, slider in self.sliders.items()}
        return Look.from_dict({**values, "invert": self.invert.isChecked(), "denoise": self.denoise.currentData()})

    def show_counts(self, with_look: int | None, without: int | None):
        """The codes read in the scan area with these settings, and without any (None = not known yet)."""
        if with_look is None:
            self.count.setText("…")
            self.compare.setText("")
            return
        self.count.setText(f"{with_look} code{'s' if with_look != 1 else ''}")
        if without is None or not self.look().active:
            self.compare.setText("with the camera picture as it is")
            colour = C["text"]
        else:
            self.compare.setText(f"with these settings · {without} without them")
            colour = C["ok"] if with_look > without else C["warn"] if with_look < without else C["text"]
        self.count.setStyleSheet(f"color: {colour};")

    def _show_values(self):
        look = self.look()
        for key, label in self._values.items():
            label.setText(SLIDERS[key][2](getattr(look, key)))
        self.reset_btn.setEnabled(look.active)

    def _changed(self, *_):
        if self._loading:
            return
        self._show_values()
        self.lookChanged.emit(self.look())
