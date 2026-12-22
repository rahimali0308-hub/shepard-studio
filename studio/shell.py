"""The studio window: sidebar + pages + one shared progress bar / log / Abort."""
import os
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from shepard_engine import NOWIN, Engine, Settings
from studio.core import Services, discover
from studio.ui_kit import APP, card, resource

from studio import __version__ as VERSION  # noqa: E402

SHELL_QSS = """
QFrame#sidebar { background: #101013; border-right: 1px solid #1f1f24; }
QPushButton#nav { text-align: left; padding: 10px 14px; border: none; border-radius: 8px; background: transparent;
                  color: #a9a9b5; font-size: 13px; }
QPushButton#nav:hover { background: #1a1a20; color: white; }
QPushButton#nav:checked { background: #2a1a52; color: white; font-weight: 700; }
QLabel#brandSide { font-size: 15px; font-weight: 800; color: white; letter-spacing: 1px; }
QLabel#ver { color: #55555e; font-size: 10px; }
QFrame#footer { background: #101013; border-top: 1px solid #1f1f24; }
QPushButton#openbtn { background: #2a1a52; border: 1px solid #5b3fb0; }
QPushButton#openbtn:hover { background: #7c3aed; }
"""


class HomePage(QWidget):
    def __init__(self, svc: Services, open_module):
        super().__init__()
        self.setObjectName("root")
        self.svc = svc
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(22, 20, 22, 14)
        col.setSpacing(14)

        t = QLabel("Welcome to Shepard Studio")
        t.setObjectName("brand")
        s = QLabel("Your local GPU + CPU video workshop. Pick a module to start.")
        s.setObjectName("sub")
        col.addWidget(t)
        col.addWidget(s)

        f, l = card("Modules")
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, m in enumerate(svc.modules.values()):
            c = QFrame()
            c.setObjectName("card")
            cl = QVBoxLayout(c)
            cl.setContentsMargins(14, 12, 14, 12)
            h = QLabel(f"{m.icon}  {m.title}")
            h.setStyleSheet("font-size:14px; font-weight:700; color:white;")
            d = QLabel(m.description)
            d.setWordWrap(True)
            d.setObjectName("sub")
            b = QPushButton("Open")
            b.setObjectName("openbtn")
            b.clicked.connect(lambda _=False, mid=m.id: open_module(mid))
            cl.addWidget(h)
            cl.addWidget(d, 1)
            cl.addWidget(b, 0, Qt.AlignLeft)
            grid.addWidget(c, i // 2, i % 2)
        l.addLayout(grid)
        col.addWidget(f)

        f, l = card("Hardware check")
        self.hw = QLabel("Checking FFmpeg and GPU encoders...")
        self.hw.setWordWrap(True)
        self.hw.setTextInteractionFlags(Qt.TextSelectableByMouse)
        l.addWidget(self.hw)
        col.addWidget(f)
        col.addStretch()
        svc.run_async(self._detect, self._show)

    @staticmethod
    def _detect():
        eng = Engine(Settings())
        try:
            r = subprocess.run([eng.ff, "-version"], capture_output=True, text=True, creationflags=NOWIN)
            ver = r.stdout.splitlines()[0] if r.returncode == 0 and r.stdout else "FFmpeg not found"
        except Exception:
            ver = "FFmpeg not found - install it or put ffmpeg.exe / ffprobe.exe in a 'bin' folder"
        gpu = {}
        if not ver.startswith("FFmpeg not"):
            for k, name in (("nvenc", "NVIDIA NVENC"), ("qsv", "Intel QuickSync"), ("amf", "AMD AMF")):
                try:
                    gpu[name] = eng._test_encoder(k)
                except Exception:
                    gpu[name] = False
        return ver, gpu

    def _show(self, ok, payload):
        if not ok:
            self.hw.setText("Could not run the hardware check: " + str(payload))
            return
        ver, gpu = payload
        lines = [f"<b>{ver}</b>", f"CPU threads: {os.cpu_count()}"]
        for name, good in gpu.items():
            lines.append(f"{'✔' if good else '✖'}  {name}: {'ready' if good else 'not available'}")
        if gpu and not any(gpu.values()):
            lines.append("No GPU encoder found - Shepard will use the CPU (x264). Update your GPU driver if you expect one.")
        self.hw.setText("<br>".join(lines))


class StudioWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle(APP)
        self.resize(1180, 900)
        self.setStyleSheet(SHELL_QSS)
        self.svc = Services()
        for cls in discover():
            self.svc.modules[cls.id] = cls(self.svc)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- sidebar
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(210)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 16, 12, 12)
        sl.setSpacing(4)
        hd = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QPixmap(resource("assets/shepard.png")).scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        name = QLabel("SHEPARD\nSTUDIO")
        name.setObjectName("brandSide")
        hd.addWidget(logo)
        hd.addWidget(name)
        hd.addStretch()
        sl.addLayout(hd)
        sl.addSpacing(14)

        self.stack = QStackedWidget()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.index_of: dict[str, int] = {}

        def add_page(mid, icon, title, page):
            btn = QPushButton(f"{icon}   {title}")
            btn.setObjectName("nav")
            btn.setCheckable(True)
            self.group.addButton(btn)
            idx = self.stack.addWidget(page)
            self.index_of[mid] = idx
            btn.clicked.connect(lambda _=False, i=idx: self.stack.setCurrentIndex(i))
            sl.addWidget(btn)
            return btn

        home_btn = add_page("home", "⌂", "Home", HomePage(self.svc, self.open_module))
        home_btn.setChecked(True)
        self.buttons = {"home": home_btn}
        for mid, m in self.svc.modules.items():
            self.buttons[mid] = add_page(mid, m.icon, m.title, m.create_page())
        sl.addStretch()
        v = QLabel(f"v{VERSION}  -  GPU + CPU")
        v.setObjectName("ver")
        sl.addWidget(v)
        root.addWidget(side)

        # ---- right side: pages / log / footer
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.stack, 1)

        self.log_panel = QFrame()
        self.log_panel.setObjectName("card")
        lp = QVBoxLayout(self.log_panel)
        lp.setContentsMargins(12, 8, 12, 8)
        hh = QHBoxLayout()
        lt = QLabel("PROCESSING LOG")
        lt.setObjectName("title")
        clr = QPushButton("Clear")
        hh.addWidget(lt)
        hh.addStretch()
        hh.addWidget(clr)
        lp.addLayout(hh)
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setFixedHeight(150)
        self.logbox.setPlaceholderText("Output from the processing run will appear here.")
        clr.clicked.connect(self.logbox.clear)
        lp.addWidget(self.logbox)
        right.addWidget(self.log_panel)

        foot = QFrame()
        foot.setObjectName("footer")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(14, 8, 14, 8)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.status = QLabel("Idle")
        self.status.setMinimumWidth(260)
        self.abort = QPushButton("Abort")
        self.abort.setEnabled(False)
        self.abort.clicked.connect(self.svc.abort)
        self.log_toggle = QPushButton("Log ▾")
        self.log_toggle.clicked.connect(self._toggle_log)
        fl.addWidget(self.abort)
        fl.addWidget(self.bar, 1)
        fl.addWidget(self.status)
        fl.addWidget(self.log_toggle)
        right.addWidget(foot)
        root.addLayout(right, 1)

        self.svc.log_msg.connect(self.logbox.appendPlainText)
        self.svc.progress_changed.connect(lambda p, m: (self.bar.setValue(p), self.status.setText(m or self.status.text())))
        self.svc.busy_changed.connect(lambda busy: self.abort.setEnabled(busy))

        first = next(iter(self.svc.modules), None)
        if first:
            self.open_module(first)

    def open_module(self, mid: str):
        if mid in self.index_of:
            self.stack.setCurrentIndex(self.index_of[mid])
            self.buttons[mid].setChecked(True)

    def _toggle_log(self):
        vis = not self.log_panel.isVisible()
        self.log_panel.setVisible(vis)
        self.log_toggle.setText("Log ▾" if vis else "Log ▸")

    def closeEvent(self, e):
        self.svc.shutdown()
        for m in self.svc.modules.values():
            try:
                m.shutdown()
            except Exception:
                pass
        e.accept()
