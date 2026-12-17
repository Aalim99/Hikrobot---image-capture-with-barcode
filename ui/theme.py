"""Dark theme: colour tokens, fonts and the application stylesheet."""
from PySide6.QtGui import QColor, QFont

C = {
    "bg": "#0b0e13",
    "panel": "#131822",
    "panel_alt": "#1a2130",
    "panel_hi": "#222b3d",
    "border": "#273145",
    "video_bg": "#05070a",
    "text": "#e8ecf3",
    "muted": "#8b96a9",
    "dim": "#5b6578",
    "accent": "#4f8cff",
    "accent_dim": "#2a4a85",
    "ok": "#22c55e",
    "warn": "#f5a524",
    "err": "#ef4444",
    "beauty": "#ff6fae",         # Picture edit -> Beauty
    "beauty_dim": "#7a2f55",
}

SANS = ["Segoe UI", "Inter", "Helvetica Neue", "Arial", "sans-serif"]
MONO = ["Consolas", "DejaVu Sans Mono", "Menlo", "monospace"]

_SANS_CSS = ", ".join(f'"{f}"' if " " in f else f for f in SANS)


def qcolor(name: str, alpha: int = 255) -> QColor:
    color = QColor(C[name])
    color.setAlpha(alpha)
    return color


_WEIGHTS = {400: QFont.Normal, 500: QFont.Medium, 600: QFont.DemiBold, 700: QFont.Bold,
            800: QFont.ExtraBold, 900: QFont.Black}


def sans(size: float = 10, weight: int = 400) -> QFont:
    """weight is CSS-style (400 normal, 700 bold, 800 extra bold)."""
    font = QFont()
    font.setFamilies(SANS)
    font.setPointSizeF(size)
    font.setWeight(_WEIGHTS[weight])
    return font


def mono(size: float = 10, weight: int = 400) -> QFont:
    font = QFont()
    font.setFamilies(MONO)
    font.setStyleHint(QFont.Monospace)
    font.setPointSizeF(size)
    font.setWeight(_WEIGHTS[weight])
    return font


def pill_style(color_key: str) -> str:
    """Stylesheet for a rounded status chip in one of the palette colours."""
    color = C[color_key]
    return (
        f"QLabel {{ color: {color}; background: {C['panel']}; border: 1px solid {C['border']};"
        f" border-radius: 17px; padding: 7px 16px; font-weight: 700; letter-spacing: 1px; }}"
    )


STYLESHEET = f"""
* {{ font-family: {_SANS_CSS}; }}
QMainWindow, QDialog {{ background: {C['bg']}; }}
QWidget {{ color: {C['text']}; }}
QLabel {{ background: transparent; }}

#card {{ background: {C['panel']}; border: 1px solid {C['border']}; border-radius: 14px; }}
#caption {{ color: {C['muted']}; font-size: 8.5pt; font-weight: 700; letter-spacing: 1.5px; }}
#title {{ font-size: 17pt; font-weight: 800; letter-spacing: 1px; }}
#subtitle {{ color: {C['dim']}; font-size: 9pt; }}
#hint {{ color: {C['dim']}; font-size: 9pt; }}
#bigcount {{ font-size: 34pt; font-weight: 800; }}

QPushButton {{
    background: {C['panel_alt']}; color: {C['text']}; border: 1px solid {C['border']};
    border-radius: 9px; padding: 9px 18px; font-weight: 700;
}}
QPushButton:hover {{ background: {C['panel_hi']}; }}
QPushButton:pressed {{ background: {C['border']}; }}
QPushButton:disabled {{ color: {C['dim']}; background: {C['panel']}; border-color: {C['panel_alt']}; }}
QPushButton[variant="primary"] {{ background: {C['accent']}; border-color: {C['accent']}; color: white; }}
QPushButton[variant="primary"]:hover {{ background: #6a9fff; }}
QPushButton[variant="primary"]:disabled {{ background: {C['panel_alt']}; border-color: {C['panel_alt']}; color: {C['dim']}; }}
QPushButton[variant="ghost"] {{ background: transparent; color: {C['muted']}; }}
QPushButton[variant="ghost"]:hover {{ background: {C['panel_alt']}; color: {C['text']}; }}
QPushButton[variant="start"] {{ background: {C['ok']}; border-color: {C['ok']}; color: #05200d; font-size: 12pt; padding: 11px 30px; }}
QPushButton[variant="start"]:hover {{ background: #3ddc79; }}
QPushButton[variant="stop"] {{ background: {C['err']}; border-color: {C['err']}; color: white; font-size: 12pt; padding: 11px 30px; }}
QPushButton[variant="stop"]:hover {{ background: #f26a6a; }}
QPushButton[variant="stop"]:disabled, QPushButton[variant="start"]:disabled {{ background: {C['panel_alt']}; border-color: {C['panel_alt']}; color: {C['dim']}; }}
QPushButton[variant="tool"] {{ padding: 3px 11px; border-radius: 7px; font-size: 10pt; min-width: 14px; }}
QPushButton[variant="editing"] {{ background: {C['warn']}; border-color: {C['warn']}; color: #2a1c00; }}
QPushButton[variant="editing"]:hover {{ background: #ffbb4d; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {C['panel_alt']}; border: 1px solid {C['border']}; border-radius: 8px;
    padding: 7px 10px; selection-background-color: {C['accent']};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {C['accent']}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {C['dim']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox[mode="hold"] {{ color: {C['accent']}; border-color: {C['accent_dim']}; }}
QComboBox[mode="ignore"] {{ color: {C['warn']}; border-color: {C['warn']}; }}
QComboBox QAbstractItemView {{ background: {C['panel_alt']}; border: 1px solid {C['border']}; selection-background-color: {C['accent_dim']}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}

QListWidget {{ background: {C['panel_alt']}; border: 1px solid {C['border']}; border-radius: 8px; padding: 4px; outline: none; }}
QListWidget::item {{ padding: 8px 10px; border-radius: 6px; color: {C['text']}; }}
QListWidget::item:hover {{ background: {C['panel_hi']}; }}
QListWidget::item:selected {{ background: {C['accent_dim']}; color: {C['text']}; }}
QTableWidget {{ background: {C['panel_alt']}; alternate-background-color: {C['panel']}; border: 1px solid {C['border']};
    border-radius: 8px; gridline-color: {C['border']}; selection-background-color: {C['accent_dim']}; selection-color: {C['text']}; outline: none; }}
QHeaderView::section {{ background: {C['panel']}; color: {C['muted']}; border: none; border-bottom: 1px solid {C['border']};
    padding: 6px 8px; font-weight: 700; }}
#sidelist, #sidelist_body {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {C['border']}; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {C['panel_hi']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QTabWidget::pane {{ border: none; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {C['muted']}; border: none; border-bottom: 2px solid transparent;
    padding: 8px 18px; margin-right: 4px; font-weight: 700; }}
QTabBar::tab:hover {{ color: {C['text']}; }}
QTabBar::tab:selected {{ color: {C['text']}; border-bottom-color: {C['accent']}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {C['border']}; background: {C['panel_alt']}; }}
QCheckBox::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; }}

QSlider::groove:horizontal {{ background: {C['panel_alt']}; border: 1px solid {C['border']}; height: 6px; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {C['accent_dim']}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {C['accent']}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QSlider::handle:horizontal:hover {{ background: #6a9fff; }}

/* Picture edit -> Beauty: its own pink look */
#beautybox {{ background: {C['panel_alt']}; border: 1px solid {C['beauty_dim']}; border-radius: 10px; }}
#beautybox QLabel {{ background: transparent; }}
#beautycaption {{ color: {C['beauty']}; font-size: 8.5pt; font-weight: 700; letter-spacing: 1.5px; }}
#beautybox QSlider::sub-page:horizontal {{ background: {C['beauty_dim']}; }}
#beautybox QSlider::handle:horizontal {{ background: {C['beauty']}; }}
#beautybox QSlider::handle:horizontal:hover {{ background: #ff9cc8; }}
QPushButton[variant="beauty"] {{ border-color: {C['beauty_dim']}; color: {C['beauty']}; }}
QPushButton[variant="beauty"]:checked {{ background: {C['beauty_dim']}; border-color: {C['beauty']}; color: {C['text']}; }}

QProgressBar {{ background: {C['panel_alt']}; border: none; border-radius: 5px; max-height: 10px; min-height: 10px; }}
QProgressBar::chunk {{ background: {C['warn']}; border-radius: 5px; }}

QToolTip {{ background: {C['panel_hi']}; color: {C['text']}; border: 1px solid {C['border']}; padding: 5px 8px; }}
QMessageBox {{ background: {C['panel']}; }}
"""
