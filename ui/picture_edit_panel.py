"""The Picture edit panel: the settings that make the saved pictures sharper
and clearer (picture.py), shown in the sidebar while Picture edit is on (F4).

Every change is sent at once (lookChanged), so the live view, which shows
the picture the way it will be saved, follows the sliders. Holding "Hold:
original" shows the camera's picture for comparison (originalHeld).

For a product that captures the bottom too, TOP / BOTTOM choose which
camera's pictures the sliders are for (sideChosen): each has its own.

"Beauty (faces)" opens a section of its own, just for fun: smoother, brighter
skin, blush, lip colour, eyes and face shape (beauty.py), on the faces found
in the picture only. "Quick look" (Natural / Soft / Glam) sets them all at once.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

import beauty
from picture import LIMITS, PictureLook
from ui.theme import mono

# field -> (label, slider steps per unit, value text, tooltip), per section
SHARPNESS = {
    "sharpen": ("Sharpen", 10, lambda v: "off" if v == 0 else f"{v:.1f}",
                "Crisper edges, print and solder joints. Start at 0.5-1.0; too much gives bright halos "
                "along edges and makes grain look like detail."),
    "sharpen_radius": ("Sharpen radius", 10, lambda v: f"{v:.1f} px",
                       "The size of the detail sharpened. 1 px suits a picture in focus; 1.5-2 px helps a "
                       "slightly soft one. Larger gives wider halos."),
}
LIGHT = {
    "even_light": ("Local contrast", 10, lambda v: "off" if v == 0 else f"{v:.1f}",
                   "Brings out faint print and markings, in shadow and in light alike. 1-2 is usually enough; "
                   "more looks harsh. It makes grain stronger too: use it with noise reduction."),
    "brightness": ("Brightness", 1, lambda v: f"{v:+.0f}",
                   "Lighter (+) or darker (-) everywhere. Better: a longer exposure or more light."),
    "contrast": ("Contrast", 100, lambda v: f"×{v:.2f}",
                 "Pulls dark and light apart (above 1) around mid-grey."),
    "gamma": ("Gamma (mid-tones)", 100, lambda v: f"{v:.2f}",
              "Above 1 lifts the dark tones, below 1 darkens the light ones, without clipping black or white."),
    "saturation": ("Colour", 100, lambda v: f"×{v:.2f}",
                   "Colour strength: above 1 more vivid, below 1 paler, 0 grey."),
}

def _tone(v):
    return "natural" if v == 0 else f"{'warm' if v > 0 else 'cool'} {abs(v):.0f}"


def _amount(v):
    return "off" if v == 0 else f"{v:.0f}"


SKIN = {
    "beauty_smooth": ("Smooth skin", 1, _amount,
                      "Softens pores, spots and fine lines on the skin. Eyes, brows and lips stay sharp. "
                      "30-60 looks natural; more looks airbrushed."),
    "beauty_bright": ("Brighter skin", 1, _amount,
                      "Lighter, more even skin; the darker parts are lifted more than the light ones."),
    "beauty_tone": ("Skin tone", 1, _tone,
                    "Cooler (left) or warmer, rosier (right) skin. The rest of the picture keeps its colour."),
    "beauty_blush": ("Blush", 1, _amount, "Soft pink on the cheeks."),
}
FEATURES = {
    "beauty_lips": ("Lip colour", 1, _amount, "Redder, fuller lips (only where the lips already are reddish)."),
    "beauty_eyes": ("Bright eyes", 1, _amount, "Brighter, crisper eyes and lashes."),
    "beauty_big_eyes": ("Bigger eyes", 1, _amount, "Makes the eyes a little bigger. Above 60 starts to look like a cartoon."),
    "beauty_slim": ("Slim face", 1, _amount, "Pulls the cheeks and jaw gently inwards."),
}
BEAUTY = {**SKIN, **FEATURES}
# preset -> beauty settings (the ones not named are off)
PRESETS = {
    "Natural": {"beauty_smooth": 35, "beauty_bright": 15, "beauty_tone": 5, "beauty_eyes": 20},
    "Soft": {"beauty_smooth": 55, "beauty_bright": 30, "beauty_tone": 10, "beauty_blush": 25, "beauty_lips": 25,
             "beauty_eyes": 30, "beauty_big_eyes": 15, "beauty_slim": 20},
    "Glam": {"beauty_smooth": 75, "beauty_bright": 40, "beauty_tone": 15, "beauty_blush": 45, "beauty_lips": 60,
             "beauty_eyes": 55, "beauty_big_eyes": 35, "beauty_slim": 40},
}
SLIDERS = {**SHARPNESS, **LIGHT, **BEAUTY}
DENOISE = (("Off", 0), ("Light", 1), ("Strong", 2))


def _caption(text):
    label = QLabel(text)
    label.setObjectName("caption")
    return label


def _hint(text):
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


class PictureEditPanel(QFrame):
    lookChanged = Signal(object)      # picture.PictureLook
    originalHeld = Signal(bool)       # True while "Hold: original" is held down
    done = Signal()
    cancelled = Signal()
    sideChosen = Signal(str)          # "top" or "bottom": the camera whose pictures the sliders are for

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(8)

        layout.addWidget(_caption("PICTURE EDIT"))
        self.sides = QWidget()          # TOP / BOTTOM: only for a product that captures the bottom too
        row = QHBoxLayout(self.sides)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self._side_group = QButtonGroup(self)
        self.side_btns = {}
        for side, text, tip in (("top", "TOP", "The top camera's pictures"),
                                ("bottom", "BOTTOM", "The bottom camera's pictures: their own settings")):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            self._side_group.addButton(button)
            button.clicked.connect(lambda _on, s=side: self._side_clicked(s))
            row.addWidget(button, 1)
            self.side_btns[side] = button
        self.sides.setVisible(False)
        layout.addWidget(self.sides)
        # every text here either wraps or is short: the sidebar is narrow, and Windows' font is large
        layout.addWidget(_hint("The live view shows the picture as it will be saved. Zoom in on a label "
                               "(mouse wheel) to judge it at the real pixels."))

        self.sliders, self._values = {}, {}
        layout.addSpacing(6)
        layout.addWidget(_caption("SHARPNESS"))
        layout.addLayout(self._slider_grid(SHARPNESS))
        name = QLabel("Noise reduction")
        name.setToolTip("Quiets grain (sensor noise) and keeps edges and print. Light first; Strong for a grainy "
                        "picture (high gain): it also smooths very faint print. Sharpening and local contrast "
                        "make grain stronger, so use it with them.")
        layout.addWidget(name)
        self.denoise = QComboBox()
        self.denoise.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.denoise.setMinimumContentsLength(8)
        for text, value in DENOISE:
            self.denoise.addItem(text, value)
        self.denoise.setToolTip(name.toolTip())
        self.denoise.currentIndexChanged.connect(self._changed)
        layout.addWidget(self.denoise)

        layout.addSpacing(6)
        layout.addWidget(_caption("LIGHT AND COLOUR"))
        layout.addLayout(self._slider_grid(LIGHT))

        layout.addSpacing(6)
        self.beauty_btn = QPushButton("")
        self.beauty_btn.setCheckable(True)
        self.beauty_btn.setProperty("variant", "beauty")
        self.beauty_btn.setToolTip("Beauty (faces), just for fun: smoother skin, blush, lips, eyes and face shape, "
                                   "on the faces in the picture only")
        self.beauty_btn.toggled.connect(self._beauty_toggled)
        layout.addWidget(self.beauty_btn)
        self.beauty_box = self._beauty_box()
        layout.addWidget(self.beauty_box)
        self._beauty_toggled(False)

        self.reset_btn = QPushButton("Reset all")
        self.reset_btn.setToolTip("Every setting off: the pictures are saved as the camera takes them")
        self.reset_btn.setProperty("variant", "ghost")
        self.reset_btn.clicked.connect(lambda: self.set_look(PictureLook(), emit=True))
        layout.addWidget(self.reset_btn)

        self.original_btn = QPushButton("Hold: original")
        self.original_btn.setToolTip("While held down, the live view shows the camera's own picture, without these settings "
                                    "(as the ..._original file keeps it)")
        self.original_btn.pressed.connect(lambda: self.originalHeld.emit(True))
        self.original_btn.released.connect(lambda: self.originalHeld.emit(False))
        layout.addWidget(self.original_btn)

        layout.addSpacing(4)
        buttons = QHBoxLayout()
        self.done_btn = QPushButton("✓ Done")
        self.done_btn.setProperty("variant", "primary")
        self.done_btn.setToolTip("Save these settings for every capture from now on (F4)")
        self.done_btn.clicked.connect(self.done.emit)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setProperty("variant", "ghost")
        self.cancel_btn.setToolTip("Keep the settings as they were (Esc)")
        self.cancel_btn.clicked.connect(self.cancelled.emit)
        buttons.addWidget(self.done_btn, 1)
        buttons.addWidget(self.cancel_btn)
        layout.addLayout(buttons)

        layout.addSpacing(4)
        self.about = _hint("")
        layout.addWidget(self.about)
        layout.addStretch()
        self.set_sides(False)
        self.set_look(PictureLook())

    # ---- TOP / BOTTOM ----

    def set_sides(self, both: bool, side: str = "top"):
        """Show TOP / BOTTOM (a product that captures the bottom too), with `side` chosen."""
        self.sides.setVisible(both)
        self.show_side(side if both else "top")

    def show_side(self, side: str):
        """Mark `side` as the one being edited (without sending sideChosen)."""
        self.side = side
        for name, button in self.side_btns.items():
            button.setChecked(name == side)
            button.setProperty("variant", "primary" if name == side else "ghost")
            button.style().unpolish(button)
            button.style().polish(button)
        kept = "…_bottom_original" if side == "bottom" else "…_original"
        self.about.setText(("Each camera has its own settings, for every product. " if not self.sides.isHidden() else
                            "One setting for every product. ")
                           + f"With any setting on, the camera's own full picture is saved too, as {kept}. "
                           "Sharpening cannot add detail the lens missed: focus, light and exposure come first. "
                           "The blur check still judges the camera's picture.")

    # ---- Beauty ----

    def _beauty_box(self):
        box = QFrame()
        box.setObjectName("beautybox")
        inner = QVBoxLayout(box)
        inner.setContentsMargins(10, 10, 10, 10)
        inner.setSpacing(6)
        title = QLabel("✿ SKIN")
        title.setObjectName("beautycaption")
        inner.addWidget(title)
        self.preset = QComboBox()             # a combo, not three buttons: narrow enough for the sidebar
        self.preset.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset.setMinimumContentsLength(8)
        self.preset.addItem("Quick look…", None)
        for name, values in PRESETS.items():
            self.preset.addItem(name, values)
        self.preset.setToolTip("Sets every Beauty setting at once; then fine-tune with the sliders")
        self.preset.activated.connect(self._preset_chosen)
        inner.addWidget(self.preset)
        inner.addLayout(self._slider_grid(SKIN))
        title = QLabel("✿ FACE")
        title.setObjectName("beautycaption")
        inner.addSpacing(4)
        inner.addWidget(title)
        inner.addLayout(self._slider_grid(FEATURES))
        self.beauty_reset_btn = QPushButton("Reset beauty")
        self.beauty_reset_btn.setProperty("variant", "ghost")
        self.beauty_reset_btn.setToolTip("Every Beauty setting off; the other settings stay")
        self.beauty_reset_btn.clicked.connect(lambda: self.set_preset({}))
        inner.addWidget(self.beauty_reset_btn)
        ok = beauty.available()
        self.beauty_hint = _hint(
            "Only faces change: they are found by themselves, boards are left alone. Hold: original to compare."
            if ok else "The face finder could not be loaded, so these settings do nothing (see the log).")
        inner.addWidget(self.beauty_hint)
        for key in BEAUTY:
            self.sliders[key].setEnabled(ok)
        self.preset.setEnabled(ok)
        return box

    def _beauty_toggled(self, on):
        self.beauty_box.setVisible(on)
        # short: Windows' CI draws each letter as a square, and the sidebar is narrow
        self.beauty_btn.setText("✨ Beauty" + (": ON" if self._beauty_on() else "") + (" ▾" if on else " ▸"))

    def _beauty_on(self) -> bool:
        return bool(getattr(self, "sliders", None)) and all(k in self.sliders for k in BEAUTY) \
            and any(self.sliders[k].value() for k in BEAUTY)

    def _preset_chosen(self, index):
        values = self.preset.itemData(index)
        self.preset.setCurrentIndex(0)
        if values is not None:
            self.set_preset(values)

    def set_preset(self, values: dict):
        """Every Beauty setting from `values` (unnamed ones off), the others kept."""
        look = self.look()
        self.set_look(PictureLook.from_dict({**look.to_dict(), **{k: 0 for k in BEAUTY}, **values}), emit=True)

    def _side_clicked(self, side):
        if side != self.side:
            self.show_side(side)
            self.sideChosen.emit(side)

    def _slider_grid(self, table):
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        for row, (key, (label, steps, _text, tip)) in enumerate(table.items()):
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
            value.setMinimumWidth(52)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(name, 2 * row, 0, 1, 2)
            grid.addWidget(slider, 2 * row + 1, 0)
            grid.addWidget(value, 2 * row + 1, 1)
            self.sliders[key], self._values[key] = slider, value
        return grid

    # ---- state ----

    def set_look(self, look: PictureLook, emit: bool = False):
        self._loading = True
        for key, slider in self.sliders.items():
            slider.setValue(int(round(getattr(look, key) * SLIDERS[key][1])))
        self.denoise.setCurrentIndex(max(self.denoise.findData(look.denoise), 0))
        self._loading = False
        if look.beauty and not self.beauty_btn.isChecked():
            self.beauty_btn.setChecked(True)          # settings that are on are never hidden
        self._show_values()
        if emit:
            self.lookChanged.emit(self.look())

    def look(self) -> PictureLook:
        values = {key: slider.value() / SLIDERS[key][1] for key, slider in self.sliders.items()}
        return PictureLook.from_dict({**values, "denoise": self.denoise.currentData()})

    def _show_values(self):
        look = self.look()
        for key, label in self._values.items():
            label.setText(SLIDERS[key][2](getattr(look, key)))
        self.reset_btn.setEnabled(look != PictureLook())
        self.sliders["sharpen_radius"].setEnabled(look.sharpen > 0)
        self.beauty_reset_btn.setEnabled(look.beauty)
        self._beauty_toggled(self.beauty_btn.isChecked())

    def _changed(self, *_):
        if self._loading:
            return
        self._show_values()
        self.lookChanged.emit(self.look())
