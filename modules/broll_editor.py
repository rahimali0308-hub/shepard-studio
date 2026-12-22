"""
Module: B-Roll Editor  -  places numbered images / videos on a timeline from a pasted Master Edit Timeline + script,
with image effects (slow zoom, pans), transitions, gap handling for the host layer, GPU + CPU rendering.
The processing engine lives in broll_engine.py.
"""
import json
import os
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QListWidgetItem, QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QAbstractItemView,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from broll_engine import (FIT_MODES, CONCRETE_EFFECTS, EFFECT_MODES, ROTATE_ORDERS, IMAGE_EXT, VIDEO_EXT, scan_media, EFFECTS, FITS, FPS_OPTIONS, FALLBACK_TRANSITIONS, GAPS, GPU_CHOICES, QUALITY_CHOICES,
                          RESOLUTIONS, SHORT_VIDEO, TIMING, TRANS_MODES, BrollEngine, BrollSettings)
from studio.core import BaseModule
from studio.ui_kit import CFG_DIR, ISpin, Qt, card, combo, dspin, open_folder, row

CFG_BROLL = CFG_DIR / "broll_settings.json"


class _DropList(QListWidget):
    dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.dropped.emit([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])
        e.acceptProposedAction()


class SourceList(QWidget):
    """Several folders and / or single files. Add them with the buttons or drag & drop them onto the list."""
    changed = Signal()

    def __init__(self, kind: str, exts: set):
        super().__init__()
        self.kind, self.exts = kind, exts
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.list = _DropList()
        self.list.setFixedHeight(96)
        self.list.dropped.connect(self.add_paths)
        lay.addWidget(self.list)
        b = QHBoxLayout()
        for text, fn in (("Add Folder...", self._add_folder), ("Add Files...", self._add_files),
                         ("Remove Selected", self._remove), ("Clear", self.clear)):
            btn = QPushButton(text)
            btn.clicked.connect(fn)
            b.addWidget(btn)
        self.info = QLabel("")
        self.info.setObjectName("sub")
        b.addWidget(self.info, 1)
        lay.addLayout(b)
        self._refresh()

    def paths(self) -> list:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]

    def set_paths(self, paths):
        self.list.clear()
        for p in paths or []:
            self._append(p)
        self._refresh()

    def _append(self, p):
        if p and p not in self.paths():
            it = QListWidgetItem(("📁  " if os.path.isdir(p) else "🖼  " if os.path.splitext(p)[1].lower() in IMAGE_EXT
                                  else "🎞  ") + p)
            it.setData(Qt.UserRole, p)
            self.list.addItem(it)

    def add_paths(self, paths):
        for p in paths:
            self._append(p)
        self._refresh()
        self.changed.emit()

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, f"Add a folder with {self.kind}")
        if d:
            self.add_paths([d])

    def _add_files(self):
        pat = "*" + " *".join(sorted(self.exts))
        ps, _ = QFileDialog.getOpenFileNames(self, f"Add {self.kind} files", "", f"{self.kind.title()} ({pat})")
        if ps:
            self.add_paths(ps)

    def _remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))
        self._refresh()
        self.changed.emit()

    def clear(self):
        self.list.clear()
        self._refresh()
        self.changed.emit()

    def _refresh(self):
        ps = self.paths()
        if not ps:
            self.info.setText("drag folders / files here, or use the buttons  (numbered like 1.png, I-03.jpg, 54_2026...)")
            return
        imgs, vids, dup = scan_media(ps)
        found = len(imgs) if self.kind == "images" else len(vids)
        other = len(vids) if self.kind == "images" else len(imgs)
        self.info.setText(f"{len(ps)} source(s) - {found} {self.kind} found"
                          + (f", {other} of the other type" if other else "") + (f", {len(dup)} duplicate number(s)" if dup else ""))


class EffectPreview(QDialog):
    """Plays the chosen image effect on one of your images (same code as the real render), looping."""

    def __init__(self, page, start_effect: str, start_fit: str = ""):
        super().__init__(page)
        self.page, self.frames, self.idx, self.req, self.image = page, [], 0, 0, ""
        self.setWindowTitle("Image effect preview")
        self.resize(760, 600)
        lay = QVBoxLayout(self)
        self.effect = combo(CONCRETE_EFFECTS, 260)
        i = self.effect.findText(start_effect)
        self.effect.setCurrentIndex(max(0, i))
        self.fitbox = combo(FITS, 240)
        self.fitbox.setCurrentIndex(max(0, self.fitbox.findText(start_fit)))
        self.secs = dspin(4.0, 1.0, 12.0, 0.5, 1, 90)
        prev, nxt, again = QPushButton("◀"), QPushButton("▶"), QPushButton("Replay")
        prev.setFixedWidth(40)
        nxt.setFixedWidth(40)
        prev.clicked.connect(lambda: self._step(-1))
        nxt.clicked.connect(lambda: self._step(1))
        again.clicked.connect(self.render)
        lay.addLayout(row("Effect", prev, self.effect, nxt, "Length (sec)", self.secs, again))
        lay.addLayout(row("Picture fit", self.fitbox))
        self.pick = QPushButton("Choose another image...")
        self.pick.clicked.connect(self._choose)
        self.img_lbl = QLabel("")
        self.img_lbl.setObjectName("sub")
        lay.addLayout(row(self.pick, self.img_lbl))
        self.view = QLabel("Rendering preview...")
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumSize(640, 360)
        self.view.setStyleSheet("background:#000; border:1px solid #2a2a30; border-radius:6px;")
        lay.addWidget(self.view, 1)
        self.info = QLabel("")
        self.info.setObjectName("sub")
        lay.addWidget(self.info)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.effect.currentIndexChanged.connect(self.render)
        self.fitbox.currentIndexChanged.connect(self.render)
        self.secs.valueChanged.connect(lambda _: self.render())
        self.image = self._default_image()
        self.render()

    def _default_image(self) -> str:
        imgs, _, _ = scan_media(self.page.images.paths() + self.page.videos.paths())
        return imgs[min(imgs)] if imgs else ""

    def _choose(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose an image", "", "Images (*" + " *".join(sorted(IMAGE_EXT)) + ")")
        if p:
            self.image = p
            self.render()

    def _step(self, d):
        self.effect.setCurrentIndex((self.effect.currentIndex() + d) % self.effect.count())

    def render(self):
        self.timer.stop()
        self.req += 1
        token, eff, secs, path, fit = self.req, self.effect.currentText(), self.secs.value(), self.image, self.fitbox.currentText()
        self.view.setText("Rendering preview...")
        self.img_lbl.setText(Path(path).name if path else "no image added yet - using a test picture")
        eng = BrollEngine(self.page.collect(), log=lambda m: None)
        self.page.svc.run_async(lambda: eng.preview_frames(eff, path, secs, 20, fit=fit),
                                lambda ok, payload, t=token: self._loaded(t, ok, payload))

    def _loaded(self, token, ok, payload):
        if token != self.req:
            return                                              # an older request, ignore
        if not ok:
            self.view.setText("Preview failed: " + str(payload))
            return
        self.frames = []
        for b in payload:
            pm = QPixmap()
            if pm.loadFromData(b):
                self.frames.append(pm)
        self.idx = 0
        self.info.setText(f"{self.effect.currentText()}  -  {len(self.frames)} frames, loops")
        if self.frames:
            self._tick()
            self.timer.start(50)

    def _tick(self):
        if self.frames:
            self.view.setPixmap(self.frames[self.idx])
            self.idx = (self.idx + 1) % len(self.frames)

    def done(self, r):
        self.timer.stop()
        self.req += 1
        super().done(r)


class BrollPage(QWidget):
    def __init__(self, svc):
        super().__init__()
        self.setObjectName("root")
        self.svc = svc
        self._build()
        self.apply(BrollSettings())                # real defaults first (combos start at their first entry)
        self._load()
        svc.busy_changed.connect(self._on_busy)

    # ------------------------------------------------------------ UI
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll, 1)
        body = QWidget()
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(18, 16, 18, 10)
        col.setSpacing(12)

        t = QLabel("B-Roll Editor")
        t.setObjectName("brand")
        s = QLabel("Script + Master Edit Timeline + numbered images / videos  ->  one b-roll track, placed on time")
        s.setObjectName("sub")
        col.addWidget(t)
        col.addWidget(s)

        # ---- inputs
        f, l = card("Inputs")
        l.addWidget(QLabel("Whole script (one paragraph)"))
        self.script = QPlainTextEdit()
        self.script.setPlaceholderText("Paste the complete narration script here...")
        self.script.setFixedHeight(90)
        l.addWidget(self.script)
        l.addWidget(QLabel("Master Edit Timeline  (Est. start | Layer | ID | Anchor line | Transition)"))
        self.timeline = QPlainTextEdit()
        self.timeline.setPlaceholderText("Paste the Master Edit Timeline here, e.g.\n"
                                         "00:06  IMAGE  I-01  \"And the first step costs almost nothing\"  hard cut\n"
                                         "00:12  IMAGE  I-02  \"Nora Quill waited by the harbour wall\"  dissolve\n"
                                         "00:22  VIDEO  V-01  \"the lamp was lit...\"  dissolve   (HOST rows become gaps)")
        self.timeline.setFixedHeight(170)
        l.addWidget(self.timeline)
        self.images = SourceList("images", IMAGE_EXT)
        self.videos = SourceList("videos", VIDEO_EXT)
        self.audio = QLineEdit()
        self.audio.setReadOnly(True)
        self.audio.setPlaceholderText("Voiceover audio (optional - sets the total length)")
        self.out = QLineEdit()
        self.out.setPlaceholderText("Choose where to save the b-roll video")
        l.addWidget(QLabel("Images - folders and / or files  (number in the name = ID: 3.png, I-03.jpg, 54_20261009183852.png)"))
        l.addWidget(self.images)
        l.addWidget(QLabel("Videos - folders and / or files  (V-02.mp4, 2.mov, 54_20261009183852.mp4 ...)"))
        l.addWidget(self.videos)
        ba, bc = QPushButton("Browse Audio..."), QPushButton("Clear")
        ba.clicked.connect(self._pick_audio)
        bc.clicked.connect(self.audio.clear)
        l.addWidget(QLabel("Voiceover audio"))
        l.addLayout(row(self.audio, ba, bc, stretch=False))
        bs = QPushButton("Save As...")
        bs.clicked.connect(self._pick_out)
        l.addWidget(QLabel("Output video file"))
        l.addLayout(row(self.out, bs, stretch=False))
        col.addWidget(f)

        # ---- timing
        f, l = card("Timing & Placement", self.reset_timing)
        self.timing = combo(TIMING, 270)
        self.timing.setToolTip("Master timeline: every clip starts at its Est. start.\n"
                               "Re-time: finds each anchor line in the script and spreads the times by word position "
                               "(uses the voiceover length, or the words-per-minute below).\n"
                               "Fixed hold: ignores the times, shows every image for the same number of seconds.")
        l.addLayout(row("Timing source", self.timing))
        self.wpm = ISpin()
        self.wpm.setRange(60, 300)
        self.wpm.setValue(150)
        self.wpm.setFixedWidth(96)
        self.fixed_hold = dspin(4.0, 0.5, 60)
        self.end_hold = dspin(5.0, 0.5, 120)
        l.addLayout(row("Speaking speed (words/min, re-time without audio)", self.wpm))
        l.addLayout(row("Fixed hold per image (sec)", self.fixed_hold, "Last clip stays (sec, no audio)", self.end_hold))
        self.total_len = dspin(0.0, 0.0, 7200, 5, 0)
        self.total_len.setToolTip("0 = automatic (voiceover length, or last row + last-clip hold)")
        self.lead_in = dspin(0.0, 0.0, 10.0, 0.1, 1, 96)
        self.lead_in.setToolTip("Every image / video appears this many seconds BEFORE its anchor line.\n"
                                "Example: 1.0 -> a clip written at 00:12 appears at 00:11. HOST parts are not moved.")
        l.addLayout(row("Show clips earlier than the anchor line (sec)", self.lead_in))
        self.gap_fill = combo(GAPS, 190)
        self.gap_fill.setToolTip("What shows during HOST rows (you add your host footage on top yourself).")
        l.addLayout(row("Total length (sec, 0 = auto)", self.total_len, "Host / empty parts", self.gap_fill))
        self.short_video = combo(SHORT_VIDEO, 170)
        l.addLayout(row("If a video is shorter than its slot", self.short_video))
        col.addWidget(f)

        # ---- transitions
        f, l = card("Transitions", self.reset_trans)
        self.trans_mode = combo(TRANS_MODES, 230)
        self.trans_mode.setToolTip("From master timeline: dissolve / hard cut / ... as written in the Transition column.\n"
                                   "Transitions only happen between two neighbouring clips (not next to a host gap).")
        self.trans_name = combo(FALLBACK_TRANSITIONS, 150)
        self.trans_dur = dspin(0.5, 0.1, 3.0, 0.1, 2)
        l.addLayout(row("Mode", self.trans_mode, "Transition (for 'one for all' / unknown names)", self.trans_name))
        l.addLayout(row("Transition duration (sec)", self.trans_dur))
        col.addWidget(f)

        # ---- image effects
        f, l = card("Image Effects", self.reset_effects)
        self.effect_mode = combo(EFFECT_MODES, 230)
        self.effect_mode.currentIndexChanged.connect(self._effect_mode_changed)
        l.addLayout(row("Mode", self.effect_mode))
        self.effect = combo(EFFECTS, 280)
        l.addLayout(row("Effect for all images", self.effect))
        l.addWidget(QLabel("Effects to rotate  (tick the ones you want - the picture changes effect every few images)"))
        self.pool = QListWidget()
        self.pool.setFixedHeight(150)
        for e in CONCRETE_EFFECTS:
            it = QListWidgetItem(e)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.pool.addItem(it)
        l.addWidget(self.pool)
        self.rot_min, self.rot_max = ISpin(), ISpin()
        for sp, v in ((self.rot_min, 2), (self.rot_max, 3)):
            sp.setRange(1, 30)
            sp.setValue(v)
            sp.setFixedWidth(80)
        self.rot_order = combo(ROTATE_ORDERS, 240)
        self.rot_min.setToolTip("The effect changes after this many images (a random number between the two values).")
        l.addLayout(row("Change the effect after", self.rot_min, "to", self.rot_max, "images", self.rot_order))
        self.strength = dspin(12, 2, 60, 1, 0, 96)
        self.strength.setSuffix(" %")
        self.strength.setToolTip("How much the picture moves during its time on screen (Slow Zoom / Pan effects).")
        self.gentle = dspin(0.92, 0.1, 5.0, 0.1, 2, 100)
        self.gentle.setSuffix(" %/s")
        self.gentle.setToolTip("Speed of the Gentle Zoom effects, measured from the reference video: about 0.9 % per second,\n"
                               "always the same speed - a longer clip simply zooms a little more.")
        l.addLayout(row("Slow Zoom / Pan amount", self.strength, "Gentle Zoom speed", self.gentle))
        self.fx_prev = QPushButton("Preview Effect...")
        self.fx_prev.setToolTip("Plays the effect on one of your images, exactly as it will look in the video.")
        self.fx_prev.clicked.connect(self.preview_effect)
        l.addLayout(row(self.fx_prev))
        col.addWidget(f)

        # ---- picture fit
        f, l = card("Picture Fit", self.reset_fit)
        self.fit_mode = combo(FIT_MODES, 260)
        self.fit_mode.currentIndexChanged.connect(self._fit_changed)
        self.fit_mode.setToolTip("One fit: every image the same.\nRotate: the fit changes after every few images.\n"
                                 "Random: every image gets a random fit from the ticked ones (never the same twice in a row).")
        self.fit = combo(FITS, 260)
        self.fit.currentIndexChanged.connect(self._fit_changed)
        l.addLayout(row("Mode", self.fit_mode))
        l.addLayout(row("Fit for all images", self.fit))
        l.addWidget(QLabel("Fits to use for Rotate / Random  (tick the ones you want)"))
        self.fit_pool = QListWidget()
        self.fit_pool.setFixedHeight(104)
        for e in FITS:
            it = QListWidgetItem(e)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.fit_pool.addItem(it)
        self.fit_pool.itemChanged.connect(lambda _it: self._fit_changed())
        l.addWidget(self.fit_pool)
        self.fit_min, self.fit_max = ISpin(), ISpin()
        for sp, v in ((self.fit_min, 2), (self.fit_max, 3)):
            sp.setRange(1, 30)
            sp.setValue(v)
            sp.setFixedWidth(80)
        self.fit_order = combo(ROTATE_ORDERS, 240)
        l.addLayout(row("Rotate: change the fit after", self.fit_min, "to", self.fit_max, "images", self.fit_order))
        self.paper = dspin(76, 30, 100, 1, 0, 96)
        self.paper.setSuffix(" %")
        self.paper.setToolTip("Only for 'Photo on dotted white paper': how big the picture is on the page (the reference video: ~76 %).")
        l.addLayout(row("Photo size on paper", self.paper))
        self.video_fit = combo([FITS[0], FITS[2]], 200)
        self.video_fit.setToolTip("Videos never get the picture fits above (blur / paper). They just fill the frame (cropped if the shape differs) "
                                  "or sit in black bars.")
        l.addLayout(row("Videos (picture fit does not apply)", self.video_fit))
        col.addWidget(f)

        # ---- output
        f, l = card("Output", self.reset_output)
        self.res, self.fps, self.quality = combo(list(RESOLUTIONS), 220), combo(FPS_OPTIONS, 80), combo(QUALITY_CHOICES, 100)
        l.addLayout(row("Resolution", self.res, "Frame rate", self.fps, "Quality", self.quality))
        self.gpu = combo(GPU_CHOICES, 170)
        self.workers = ISpin()
        self.workers.setRange(1, 64)
        self.workers.setValue(6)
        self.workers.setFixedWidth(96)
        self.gpu_sessions = ISpin()
        self.gpu_sessions.setRange(1, 16)
        self.gpu_sessions.setValue(3)
        self.gpu_sessions.setFixedWidth(96)
        l.addLayout(row("GPU Acceleration", self.gpu, "Parallel workers", self.workers, "GPU sessions", self.gpu_sessions))
        self.keep = QCheckBox("Keep temp files")
        self.open_done = QCheckBox("Open output folder when done")
        self.open_done.setChecked(True)
        l.addLayout(row(self.keep, self.open_done))
        col.addWidget(f)

        # ---- footer
        foot = QHBoxLayout()
        foot.setContentsMargins(18, 8, 18, 14)
        self.go = QPushButton("Build B-Roll Video")
        self.go.setObjectName("go")
        self.go.clicked.connect(self.build)
        self.check_btn = QPushButton("Check Plan")
        self.check_btn.setToolTip("Shows what goes where and warns about missing files / anchor lines not found in the script.")
        self.check_btn.clicked.connect(self.check_plan)
        self.csv_btn = QPushButton("Export Plan CSV")
        self.csv_btn.clicked.connect(lambda: self.build(plan_only=True))
        foot.addWidget(self.go)
        foot.addWidget(self.check_btn)
        foot.addWidget(self.csv_btn)
        foot.addStretch()
        outer.addLayout(foot)

    # ------------------------------------------------------------ helpers
    def _effect_mode_changed(self):
        rotate = self.effect_mode.currentIndex() == 1
        self.effect.setEnabled(not rotate)
        for w in (self.pool, self.rot_min, self.rot_max, self.rot_order):
            w.setEnabled(rotate)

    def _fit_pool_checked(self) -> list:
        return [self.fit_pool.item(i).text() for i in range(self.fit_pool.count())
                if self.fit_pool.item(i).checkState() == Qt.Checked]

    def _fit_changed(self):
        mode = self.fit_mode.currentIndex()
        self.fit_pool.setEnabled(mode != 0)
        for w in (self.fit_min, self.fit_max, self.fit_order):
            w.setEnabled(mode == 1)
        uses_paper = self.fit.currentText() == FITS[3] or (mode != 0 and FITS[3] in self._fit_pool_checked())
        self.paper.setEnabled(uses_paper)

    def preview_effect(self):
        pool = self._pool_checked()
        start = pool[0] if (self.effect_mode.currentIndex() == 1 and pool) else self.effect.currentText()
        if start not in CONCRETE_EFFECTS:
            start = EFFECTS[9]
        fpool = self._fit_pool_checked()
        fit = fpool[0] if (self.fit_mode.currentIndex() != 0 and fpool) else self.fit.currentText()
        EffectPreview(self, start, fit).exec()

    def _pool_checked(self) -> list:
        return [self.pool.item(i).text() for i in range(self.pool.count()) if self.pool.item(i).checkState() == Qt.Checked]

    def _first_dir(self) -> str:
        for p in self.images.paths() + self.videos.paths():
            return p if os.path.isdir(p) else os.path.dirname(p)
        return "."

    def _pick_audio(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select voiceover", "", "Audio (*.mp3 *.wav *.m4a *.aac *.flac *.ogg)")
        if p:
            self.audio.setText(p)

    def _pick_out(self):
        start = self.out.text() or str(Path(self._first_dir()) / "broll.mp4")
        p, _ = QFileDialog.getSaveFileName(self, "Save video as", start, "MP4 video (*.mp4)")
        if p:
            self.out.setText(p if p.lower().endswith(".mp4") else p + ".mp4")

    @staticmethod
    def _pick(cb, text):
        i = cb.findText(text)
        if i >= 0:
            cb.setCurrentIndex(i)

    def _on_busy(self, busy):
        for b in (self.go, self.check_btn, self.csv_btn):
            b.setEnabled(not busy)

    # ------------------------------------------------------------ settings
    def collect(self) -> BrollSettings:
        return BrollSettings(
            script=self.script.toPlainText(), timeline=self.timeline.toPlainText(), images=self.images.paths(),
            videos=self.videos.paths(), audio=self.audio.text(), output=self.out.text().strip(),
            timing=self.timing.currentText(), wpm=self.wpm.value(), fixed_hold=self.fixed_hold.value(),
            end_hold=self.end_hold.value(), lead_in=self.lead_in.value(), total_len=self.total_len.value(), gap_fill=self.gap_fill.currentText(),
            short_video=self.short_video.currentText(), trans_mode=self.trans_mode.currentText(),
            trans_name=self.trans_name.currentText(), trans_dur=self.trans_dur.value(),
            image_effect=self.effect.currentText(), effect_strength=self.strength.value(), image_fit=self.fit.currentText(),
            fit_mode=self.fit_mode.currentText(), fit_pool=self._fit_pool_checked(), fit_rot_min=self.fit_min.value(),
            fit_rot_max=self.fit_max.value(), fit_order=self.fit_order.currentText(), video_fit=self.video_fit.currentText(),
            gentle_rate=self.gentle.value(), paper_photo_size=self.paper.value(), effect_mode=self.effect_mode.currentText(), effect_pool=self._pool_checked(),
            rotate_min=self.rot_min.value(), rotate_max=self.rot_max.value(), rotate_order=self.rot_order.currentText(),
            resolution=self.res.currentText(), fps=self.fps.currentText(), quality=self.quality.currentText(),
            gpu=self.gpu.currentText(), workers=self.workers.value(), gpu_sessions=self.gpu_sessions.value(),
            keep_temp=self.keep.isChecked(), open_when_done=self.open_done.isChecked())

    def apply(self, b: BrollSettings):
        self.script.setPlainText(b.script)
        self.timeline.setPlainText(b.timeline)
        self.images.set_paths(b.images)
        self.videos.set_paths(b.videos)
        self.audio.setText(b.audio)
        self.out.setText(b.output)
        self.keep.setChecked(b.keep_temp)
        self.open_done.setChecked(b.open_when_done)
        self.reset_timing(b)
        self.reset_trans(b)
        self.reset_effects(b)
        self.reset_fit(b)
        self.reset_output(b)

    def reset_timing(self, d=None):
        d = d if isinstance(d, BrollSettings) else BrollSettings()
        self._pick(self.timing, d.timing)
        self.wpm.setValue(d.wpm)
        self.fixed_hold.setValue(d.fixed_hold)
        self.end_hold.setValue(d.end_hold)
        self.total_len.setValue(d.total_len)
        self.lead_in.setValue(d.lead_in)
        self._pick(self.gap_fill, d.gap_fill)
        self._pick(self.short_video, d.short_video)

    def reset_trans(self, d=None):
        d = d if isinstance(d, BrollSettings) else BrollSettings()
        self._pick(self.trans_mode, d.trans_mode)
        self._pick(self.trans_name, d.trans_name)
        self.trans_dur.setValue(d.trans_dur)

    def reset_effects(self, d=None):
        d = d if isinstance(d, BrollSettings) else BrollSettings()
        self._pick(self.effect, d.image_effect)
        self.strength.setValue(d.effect_strength)
        self.gentle.setValue(d.gentle_rate)
        self._pick(self.effect_mode, d.effect_mode)
        for i in range(self.pool.count()):
            it = self.pool.item(i)
            it.setCheckState(Qt.Checked if it.text() in d.effect_pool else Qt.Unchecked)
        self.rot_min.setValue(d.rotate_min)
        self.rot_max.setValue(d.rotate_max)
        self._pick(self.rot_order, d.rotate_order)
        self._effect_mode_changed()

    def reset_fit(self, d=None):
        d = d if isinstance(d, BrollSettings) else BrollSettings()
        self._pick(self.fit_mode, d.fit_mode)
        self._pick(self.fit, d.image_fit)
        for i in range(self.fit_pool.count()):
            it = self.fit_pool.item(i)
            it.setCheckState(Qt.Checked if it.text() in d.fit_pool else Qt.Unchecked)
        self.fit_min.setValue(d.fit_rot_min)
        self.fit_max.setValue(d.fit_rot_max)
        self._pick(self.fit_order, d.fit_order)
        self._pick(self.video_fit, d.video_fit)
        self.paper.setValue(d.paper_photo_size)
        self._fit_changed()

    def reset_output(self, d=None):
        d = d if isinstance(d, BrollSettings) else BrollSettings()
        self._pick(self.res, d.resolution)
        self._pick(self.fps, d.fps)
        self._pick(self.quality, d.quality)
        self._pick(self.gpu, d.gpu)
        self.workers.setValue(d.workers)
        self.gpu_sessions.setValue(d.gpu_sessions)

    def _save(self):
        CFG_BROLL.parent.mkdir(parents=True, exist_ok=True)
        CFG_BROLL.write_text(json.dumps(self.collect().to_dict(), indent=2), encoding="utf-8")

    def _load(self):
        try:
            self.apply(BrollSettings.from_dict(json.loads(CFG_BROLL.read_text(encoding="utf-8"))))
        except Exception:
            pass

    def shutdown(self):
        try:
            self._save()
        except Exception:
            pass

    # ------------------------------------------------------------ actions
    def check_plan(self):
        b = self.collect()
        eng = BrollEngine(b, log=lambda m: None)

        def work():
            slots, total = eng.build_plan(probe_videos=True)
            return eng.plan_rows(slots), list(eng.warnings), total

        self.svc.run_async(work, self._show_plan)

    def _show_plan(self, ok, payload):
        if not ok:
            QMessageBox.warning(self, "B-Roll Editor", str(payload))
            return
        rows, warns, total = payload
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Plan - {len(rows)} entries, total {rows[-1][1] if rows else '-'}")
        dlg.resize(1000, 560)
        lay = QVBoxLayout(dlg)
        tbl = QTableWidget(len(rows), 9)
        tbl.setHorizontalHeaderLabels(["Start", "End", "Length", "Layer", "ID", "File", "Effect", "Fit", "Transition in"])
        for r, vals in enumerate(rows):
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if str(vals[5]).startswith("MISSING"):
                    it.setForeground(Qt.red)
                tbl.setItem(r, c, it)
        tbl.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(tbl, 1)
        if warns:
            lay.addWidget(QLabel(f"{len(warns)} warning(s):"))
            box = QPlainTextEdit("\n".join(warns))
            box.setReadOnly(True)
            box.setFixedHeight(110)
            lay.addWidget(box)
        else:
            lay.addWidget(QLabel("No warnings - every ID has a file and every anchor line was found in the script."))
        dlg.exec()

    def build(self, plan_only=False):
        b = self.collect()
        if not (b.images or b.videos):
            QMessageBox.warning(self, "B-Roll Editor", "Add the folders / files with your images and / or videos first.")
            return
        if not b.output:
            b.output = str(Path(self._first_dir()) / "broll.mp4")
            self.out.setText(b.output)
        self.shutdown()
        eng = BrollEngine(b, log=self.svc.log, progress=self.svc.progress)
        self.svc.log("=" * 50)
        self.svc.run_job("Plan export" if plan_only else "B-Roll", work=lambda: eng.execute(plan_only), stop=eng.stop,
                         done=lambda ok, msg: (open_folder(str(Path(msg).parent)) if ok and b.open_when_done and msg else None))


class BrollModule(BaseModule):
    id = "broll_editor"
    title = "B-Roll Editor"
    icon = "▣"
    order = 15
    description = ("Paste the script and the Master Edit Timeline, point to the numbered image / video folders - "
                   "every clip is placed on time, with slow zoom / pan effects and transitions.")

    def create_page(self):
        self.page = BrollPage(self.svc)
        return self.page

    def shutdown(self):
        self.page.shutdown()
