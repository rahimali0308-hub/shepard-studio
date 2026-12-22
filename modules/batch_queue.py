"""
Module: Batch Queue  -  line up several Clip Remix projects and let them render one after another.
"""
import json
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from shepard_engine import Engine, Settings
from studio.core import BaseModule
from studio.ui_kit import card

ICONS = {"Queued": "○", "Running": "▶", "Done": "✔", "Failed": "✖", "Stopped": "■"}


class QueuePage(QWidget):
    item_status = Signal(int, str)

    def __init__(self, svc):
        super().__init__()
        self.setObjectName("root")
        self.svc = svc
        self.items: list[dict] = []          # {"name", "settings": dict, "status"}
        self.item_status.connect(self._set_status)
        svc.busy_changed.connect(lambda busy: self.run_btn.setEnabled(not busy))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(12)
        t = QLabel("Batch Queue")
        t.setObjectName("brand")
        s = QLabel("Set up a project in Clip Remix, add it here, repeat - then render everything one after another.")
        s.setObjectName("sub")
        lay.addWidget(t)
        lay.addWidget(s)

        f, l = card("Queue")
        self.list = QListWidget()
        self.list.setMinimumHeight(260)
        l.addWidget(self.list)
        b = QHBoxLayout()
        for text, fn in (("＋ Add Current Clip Remix Setup", self.add_current), ("Add Preset Files...", self.add_presets),
                         ("Remove Selected", self.remove_selected), ("Clear Finished", self.clear_finished)):
            btn = QPushButton(text)
            btn.clicked.connect(fn)
            b.addWidget(btn)
        b.addStretch()
        l.addLayout(b)
        lay.addWidget(f)

        foot = QHBoxLayout()
        self.run_btn = QPushButton("Run Queue")
        self.run_btn.setObjectName("go")
        self.run_btn.clicked.connect(self.run_queue)
        foot.addWidget(self.run_btn)
        foot.addStretch()
        lay.addLayout(foot)
        lay.addStretch()

    # ---------------------------------------------------------------- list handling
    def _refresh(self):
        row = self.list.currentRow()
        self.list.clear()
        for it in self.items:
            self.list.addItem(f"{ICONS.get(it['status'], '○')}  {it['name']}   -   {it['status']}")
        if 0 <= row < self.list.count():
            self.list.setCurrentRow(row)

    def _set_status(self, i, status):
        if 0 <= i < len(self.items):
            self.items[i]["status"] = status
            self._refresh()

    def _add(self, st: Settings, origin: str):
        if not st.videos:
            QMessageBox.warning(self, "Batch Queue", f"{origin}: no input videos.")
            return
        if not st.output:
            st.output = str(Path(st.videos[0]).parent / "shepard_output.mp4")
        used = {Path(it["settings"]["output"]).with_suffix(".mp4").as_posix() for it in self.items}
        out, n = Path(st.output).with_suffix(".mp4"), 2
        while out.as_posix() in used:                       # two queue items must never overwrite each other
            out = Path(st.output).with_name(f"{Path(st.output).stem}_{n}.mp4")
            n += 1
        st.output = str(out)
        self.items.append({"name": f"{out.name}  ({len(st.videos)} video(s))", "settings": st.to_dict(),
                           "status": "Queued"})
        self._refresh()

    def add_current(self):
        cr = self.svc.modules.get("clip_remix")
        if cr is None:
            QMessageBox.warning(self, "Batch Queue", "The Clip Remix module is not available.")
            return
        self._add(cr.current_settings(), "Current Clip Remix setup")

    def add_presets(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add preset files", "", "Preset (*.json)")
        for p in paths:
            try:
                self._add(Settings.from_dict(json.loads(Path(p).read_text(encoding="utf-8"))), Path(p).name)
            except Exception as e:
                self.svc.log(f"Could not read preset {p}: {e}")

    def remove_selected(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.items) and self.items[i]["status"] != "Running":
            self.items.pop(i)
            self._refresh()

    def clear_finished(self):
        self.items = [it for it in self.items if it["status"] not in ("Done",)]
        self._refresh()

    # ---------------------------------------------------------------- run
    def run_queue(self):
        todo = [i for i, it in enumerate(self.items) if it["status"] in ("Queued", "Failed", "Stopped")]
        if not todo:
            QMessageBox.information(self, "Batch Queue", "Nothing to run - add a project first.")
            return
        box = {"engine": None, "stop": False}

        def stop():
            box["stop"] = True
            if box["engine"]:
                box["engine"].stop()

        def work():
            ok = 0
            for n, i in enumerate(todo):
                if box["stop"]:
                    break
                it = self.items[i]
                self.item_status.emit(i, "Running")
                self.svc.log(f"=== Queue {n + 1}/{len(todo)}: {it['name']} ===")
                eng = Engine(Settings.from_dict(it["settings"]), log=self.svc.log,
                             progress=lambda p, m="", n=n: self.svc.progress(
                                 int((n + p / 100) / len(todo) * 100), f"[{n + 1}/{len(todo)}] {m}"))
                box["engine"] = eng
                try:
                    eng.execute(False)
                    self.item_status.emit(i, "Done")
                    ok += 1
                except Exception as e:
                    if type(e).__name__ == "Abort":
                        self.item_status.emit(i, "Stopped")
                        break
                    self.svc.log("ERROR: " + str(e))
                    self.item_status.emit(i, "Failed")
            return f"Queue finished: {ok}/{len(todo)} projects rendered."

        self.svc.run_job("Batch Queue", work, stop, done=lambda ok, msg: self.svc.log(msg if ok else ""))


class BatchQueueModule(BaseModule):
    id = "batch_queue"
    title = "Batch Queue"
    icon = "☰"
    order = 20
    description = "Line up several Clip Remix projects and render them one after another (great overnight)."

    def create_page(self):
        return QueuePage(self.svc)
