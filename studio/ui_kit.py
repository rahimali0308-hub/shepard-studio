"""Shared look & widgets for every Shepard Studio module (dark theme, spin boxes, cards, helpers)."""
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QColor, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSpinBox,
                               QVBoxLayout)

APP = "Shepard Studio"


def resource(rel: str) -> str:
    """Finds bundled files both when running from source and inside the PyInstaller .exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return str(base / rel)

CFG_DIR = Path.home() / ".shepard_automation"
CFG = CFG_DIR / "last_settings.json"

QSS_BASE = """
* { font-family: 'Segoe UI', 'Inter', sans-serif; font-size: 12px; color: #d8d8de; }
QWidget#root, QScrollArea, QScrollArea > QWidget > QWidget { background: #0d0d0f; }
QFrame#card { background: #141417; border: 1px solid #222227; border-radius: 10px; }
QLabel#title { font-size: 11px; font-weight: 700; letter-spacing: 1px; color: #8d8d98; }
QLabel#brand { font-size: 20px; font-weight: 700; color: #ffffff; }
QLabel#sub { color: #7d7d88; }
QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox, QPlainTextEdit {
    background: #1b1b1f; border: 1px solid #2a2a30; border-radius: 6px; padding: 5px 8px; color: #e8e8ee;
    selection-background-color: #7c3aed; }
QLineEdit:read-only { color: #9a9aa5; }
QComboBox QAbstractItemView { background: #1b1b1f; selection-background-color: #7c3aed; }
QPushButton { background: #1d1d22; border: 1px solid #303038; border-radius: 6px; padding: 6px 14px; }
QPushButton:hover { background: #26262d; }
QPushButton:disabled { color: #55555e; }
QPushButton#go { background: #7c3aed; border: none; color: white; font-weight: 700; padding: 9px 20px; }
QPushButton#go:hover { background: #8b4df5; }
QPushButton#go:disabled { background: #3a2a63; color: #8c80aa; }
QPushButton#chip { background: #1d1730; border: 1px solid #5b3fb0; border-radius: 12px; padding: 4px 12px; color: #cdbdf5; }
QPushButton#chip:checked { background: #3b2378; border: 1px solid #a78bfa; color: white; }
QPushButton#chip:!checked { background: #17171b; border: 1px solid #2d2d34; color: #66666f; }
QCheckBox::indicator { width: 15px; height: 15px; border-radius: 3px; border: 1px solid #3a3a42; background: #1b1b1f; }
QCheckBox::indicator:checked { background: #7c3aed; border: 1px solid #a78bfa; }
QProgressBar { background: #1b1b1f; border: 1px solid #2a2a30; border-radius: 5px; text-align: center; height: 14px; }
QProgressBar::chunk { background: #7c3aed; border-radius: 4px; }
QScrollBar:vertical { background: #0d0d0f; width: 10px; }
QScrollBar::handle:vertical { background: #2c2c33; border-radius: 5px; min-height: 30px; }
QToolTip { background: #1b1b1f; color: #e8e8ee; border: 1px solid #3a3a42; }
QListWidget, QTableWidget { background: #1b1b1f; border: 1px solid #2a2a30; border-radius: 6px; color: #e8e8ee;
    gridline-color: #26262c; alternate-background-color: #17171b; }
QListWidget::item { padding: 3px 6px; }
QListWidget::item:selected, QTableWidget::item:selected { background: #3b2378; color: white; }
QHeaderView::section { background: #141417; color: #a9a9b5; border: none; border-bottom: 1px solid #2a2a30; padding: 5px 8px; }
QTableCornerButton::section { background: #141417; border: none; }
QDialog { background: #0d0d0f; }
QPushButton#reset { padding: 3px 10px; font-size: 11px; color: #a9a9b5; background: #17171b; }
QPushButton#reset:hover { color: white; border-color: #7c3aed; }
QSpinBox, QDoubleSpinBox { padding: 5px 26px 5px 10px; min-height: 20px; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right; width: 22px;
    border-left: 1px solid #2a2a30; border-bottom: 1px solid #2a2a30; border-top-right-radius: 6px; background: #24242b; }
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right; width: 22px;
    border-left: 1px solid #2a2a30; border-bottom-right-radius: 6px; background: #24242b; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background: #7c3aed; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url(@UP@); width: 9px; height: 6px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url(@DOWN@); width: 9px; height: 6px; }
"""


def build_qss() -> str:
    """Draws the spin-box arrow icons once and injects their paths into the stylesheet."""
    d = CFG_DIR / "icons"
    d.mkdir(parents=True, exist_ok=True)
    for name, pts in (("up", [(0, 6), (4.5, 0), (9, 6)]), ("down", [(0, 0), (4.5, 6), (9, 0)])):
        pm = QPixmap(9, 6)
        pm.fill(Qt.transparent)
        pt = QPainter(pm)
        pt.setRenderHint(QPainter.Antialiasing)
        pt.setPen(Qt.NoPen)
        pt.setBrush(QColor("#e8e8ee"))
        pt.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        pt.end()
        pm.save(str(d / f"{name}.png"))
    return (QSS_BASE.replace("@UP@", (d / "up.png").as_posix())
            .replace("@DOWN@", (d / "down.png").as_posix()))


class DSpin(QDoubleSpinBox):
    """Value changes only by typing or the arrow buttons - never by the mouse wheel."""
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.ClickFocus)

    def wheelEvent(self, e):
        e.ignore()           # let the page scroll instead


class ISpin(QSpinBox):
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.ClickFocus)

    def wheelEvent(self, e):
        e.ignore()


class Combo(QComboBox):
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.ClickFocus)

    def wheelEvent(self, e):
        e.ignore()



def reset_button(fn):
    b = QPushButton("↺ Reset")
    b.setObjectName("reset")
    b.setToolTip("Reset this block to its default values")
    b.clicked.connect(fn)
    return b


def card(title, reset=None):
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)
    if title:
        h = QHBoxLayout()
        t = QLabel(title.upper())
        t.setObjectName("title")
        h.addWidget(t)
        h.addStretch()
        if reset:
            h.addWidget(reset_button(reset))
        lay.addLayout(h)
    return f, lay


def dspin(val, lo=0.0, hi=999.0, step=0.5, dec=1, w=96):
    s = DSpin()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(dec)
    s.setValue(val)
    s.setFixedWidth(w)
    return s


def combo(items, w=None):
    c = Combo()
    c.addItems(items)
    if w:
        c.setMinimumWidth(w)
    return c


def row(*widgets, stretch=True):
    h = QHBoxLayout()
    h.setSpacing(10)
    for w in widgets:
        h.addWidget(QLabel(w) if isinstance(w, str) else w)
    if stretch:
        h.addStretch()
    return h




def open_folder(folder: str):
    try:
        if sys.platform.startswith("win"):
            os.startfile(folder)  # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])
    except Exception:
        pass
