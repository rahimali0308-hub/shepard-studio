"""
Module: Clip Remix  -  random clip sampling, shuffle, transitions (GPU + CPU) from long source videos.
The processing engine lives in shepard_engine.py; this file is only the page + module wrapper.
"""
import json
from pathlib import Path

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QListWidget, QListWidgetItem, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from shepard_engine import (path_key, AUDIO_EXT, BARS_CHOICES, CAPTION_METHODS, CAPTION_POS, FPS_CHOICES, GPU_CHOICES, QUALITY_CHOICES, RES_CHOICES,
                            SHUFFLE_MODES, TRANSITIONS, VIDEO_EXT, Engine, Settings, scan_folder)
from studio.core import BaseModule
from studio.ui_kit import (CFG, CFG_DIR, ISpin, Qt, card, combo, dspin, open_folder, reset_button, row)

import os


class ClipRemixPage(QWidget):
    def __init__(self, svc):
        super().__init__()
        self.svc = svc
        self.setObjectName("root")
        self.setAcceptDrops(True)
        self.videos: list[str] = []
        self.cap_skip: set[str] = set()          # input videos WITHOUT captions (path keys)
        self._build()
        self._pick(self.quality, Settings().quality)      # sensible default when no saved settings exist yet
        self._load(CFG)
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

        # header
        hd = QHBoxLayout()
        b = QLabel("Clip Remix")
        b.setObjectName("brand")
        sub = QLabel("Random clips, shuffle, transitions - from your long videos")
        sub.setObjectName("sub")
        hd.addWidget(b)
        hd.addWidget(sub, 0, Qt.AlignBottom)
        hd.addStretch()
        for text, fn in (("Save Preset", self.save_preset), ("Load Preset", self.load_preset)):
            btn = QPushButton(text)
            btn.clicked.connect(fn)
            hd.addWidget(btn)
        col.addLayout(hd)

        # INPUTS
        f, l = card("Inputs")
        self.audio = QLineEdit()
        self.audio.setReadOnly(True)
        self.audio.setPlaceholderText("No audio selected  (optional - leave empty for a silent video)")
        bb = QPushButton("Browse Audio...")
        bb.clicked.connect(self.pick_audio)
        bc = QPushButton("Clear")
        bc.clicked.connect(lambda: self.audio.clear())
        l.addWidget(QLabel("Input Audio File"))
        l.addLayout(row(self.audio, bb, bc, stretch=False))
        self.vids = QLineEdit()
        self.vids.setReadOnly(True)
        self.vids.setPlaceholderText("No videos selected  (drag & drop files / folders anywhere)")
        b1, b2, b3 = QPushButton("Files..."), QPushButton("Folder..."), QPushButton("Clear")
        b1.clicked.connect(self.pick_videos)
        b2.clicked.connect(self.pick_folder)
        b3.clicked.connect(self.clear_videos)
        l.addWidget(QLabel("Videos (one or more)"))
        l.addLayout(row(self.vids, b1, b2, b3, stretch=False))
        self.out = QLineEdit()
        self.out.setPlaceholderText("Choose where to save the result")
        bs = QPushButton("Save As...")
        bs.clicked.connect(self.pick_output)
        l.addWidget(QLabel("Output Video File"))
        l.addLayout(row(self.out, bs, stretch=False))
        col.addWidget(f)

        # CLIP SETTINGS
        f, l = card("Clip Settings", self.reset_clip)
        self.trim_on = QCheckBox("Initial Trim (min)")
        self.trim_on.setToolTip("Skip the first N minutes of every source video (intros, ads, sponsor reads).")
        self.trim_min = dspin(3.0)
        self.min_clip, self.max_clip = dspin(3.0, 0.5, 600), dspin(5.0, 0.5, 600)
        l.addLayout(row(self.trim_on, self.trim_min, "Min Clip (sec)", self.min_clip, "Max Clip (sec)", self.max_clip))
        self.min_shift, self.max_shift = dspin(2.0, 0, 600), dspin(4.0, 0, 600)
        sh = QLabel("Min Shift (min)")
        sh.setToolTip("After each clip the cut point jumps forward by a random amount in this range,\n"
                      "so clips are sampled across the whole video instead of one place.")
        l.addLayout(row(sh, self.min_shift, "Max Shift (min)", self.max_shift))
        col.addWidget(f)

        # PERFORMANCE
        f, l = card("Performance & Export", self.reset_perf)
        self.workers = ISpin()
        self.workers.setRange(1, 64)
        self.workers.setValue(self._default_workers())
        self.workers.setFixedWidth(96)
        self.workers.setToolTip("Parallel ffmpeg jobs (CPU threads for decode/scale/filters).")
        self.gpu = combo(GPU_CHOICES, 170)
        self.gpu_sessions = ISpin()
        self.gpu_sessions.setRange(1, 16)
        self.gpu_sessions.setValue(3)
        self.gpu_sessions.setFixedWidth(96)
        self.gpu_sessions.setToolTip("Simultaneous GPU encode sessions. Older GeForce drivers allow 3, newer 8+.")
        l.addLayout(row("Max Parallel Workers", self.workers, "GPU Acceleration", self.gpu,
                        "GPU Sessions", self.gpu_sessions))
        self.delete_text = QCheckBox("Auto-Delete Clips With Editor Text")
        self.delete_text.setToolTip("OCR-checks every clip and drops ones with on-screen text/captions.\n"
                                    "Needs:  pip install rapidocr-onnxruntime")
        l.addWidget(self.delete_text)
        self.res, self.fps, self.quality = combo(RES_CHOICES, 150), combo(FPS_CHOICES, 90), combo(QUALITY_CHOICES, 90)
        l.addLayout(row("Output Resolution", self.res, "Frame Rate", self.fps, "Quality", self.quality))
        col.addWidget(f)

        # ADVANCED
        f, l = card("")
        self.adv_btn = QPushButton("▾  ADVANCED OPTIONS")
        self.adv_btn.setFlat(True)
        self.adv_btn.setStyleSheet("text-align:left; font-weight:700; color:#8d8d98; border:none; letter-spacing:1px;")
        ah = QHBoxLayout()
        ah.addWidget(self.adv_btn, 1)
        ah.addWidget(reset_button(self.reset_adv))
        l.addLayout(ah)
        self.adv = QWidget()
        al = QVBoxLayout(self.adv)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(10)
        self.bars = combo(BARS_CHOICES, 150)
        al.addLayout(row("Cinematic Black Bars", self.bars))
        al.addWidget(QLabel("Transitions"))
        grid = QGridLayout()
        grid.setSpacing(6)
        self.chips = {}
        for i, name in enumerate(TRANSITIONS):
            c = QPushButton(name)
            c.setObjectName("chip")
            c.setCheckable(True)
            c.setChecked(name in Settings().transitions)          # default: Hard Cut only
            c.clicked.connect(self._chip_count)
            self.chips[name] = c
            grid.addWidget(c, i // 5, i % 5)
        al.addLayout(grid)
        ba, bn = QPushButton("All"), QPushButton("None")
        ba.clicked.connect(lambda: self._set_chips(True))
        bn.clicked.connect(lambda: self._set_chips(False))
        self.trans_dur = dspin(0.5, 0.1, 3.0, 0.1, 2)
        self.chip_lbl = QLabel("")
        self.chip_lbl.setObjectName("sub")
        al.addLayout(row("Transition Duration (sec)", self.trans_dur, self.chip_lbl, ba, bn))
        self.every = ISpin()
        self.every.setRange(1, 99)
        self.every.setValue(Settings().trans_every)
        self.every.setFixedWidth(80)
        self.every.setToolTip("How often a transition appears.\n1 = on every cut.\n5 = only after clip 5, 10, 15 ... "
                              "(the cuts in between are plain joins).")
        al.addLayout(row("Show a transition after every", self.every, "clip(s)   (1 = every cut, 5 = after clip 5, 10, 15 ...)"))
        self.shuffle = QCheckBox("Enable Shuffle")
        self.shuffle.setChecked(True)
        self.shuffle_mode = combo(SHUFFLE_MODES, 190)
        al.addLayout(row(self.shuffle, "Shuffle Mode", self.shuffle_mode))
        self.sh_first = QCheckBox("Shuffle 1st Pass")
        self.sh_rep = QCheckBox("Shuffle Repeat Passes")
        self.scene = QCheckBox("Scene-Based Clip Mode")
        self.scene.setToolTip("Detects the cuts of your source videos. Every clip then stays inside ONE shot,\nso no source cut ever appears inside a clip (shots shorter than Min Clip are skipped).")
        for c in (self.sh_first, self.sh_rep):
            c.setChecked(True)
        al.addLayout(row(self.sh_first, self.sh_rep, self.scene))
        self.strip = QCheckBox("Remove Existing Transitions From Source Videos")
        self.strip.setToolTip("Detects transition effects already baked into your input videos (fades to black/white,\n"
                              "flashes, dissolves, hard cuts) and never uses those spots, so only YOUR transitions\n"
                              "appear in the new video. Adds a scan step before rendering.")
        al.addLayout(row(self.strip))
        self.cap_on = QCheckBox("Remove Captions / Subtitles From Source Videos")
        self.cap_on.setToolTip("Removes captions that are BURNED INTO the picture of your input videos.\n"
                               "(Separate subtitle tracks are never copied into the output anyway.)")
        self.cap_method = combo(CAPTION_METHODS, 150)
        self.cap_method.setToolTip("Blur / Fill: smears the band from its surroundings - keeps the full picture.\n"
                                   "Crop & Zoom: cuts the band away and zooms in - cleanest, loses the edges.\n"
                                   "Black Bar: covers the band with black.")
        self.cap_pos = combo(CAPTION_POS, 90)
        self.cap_h = dspin(18, 3, 50, 1, 0, 96)
        self.cap_h.setSuffix(" %")
        self.cap_h.setToolTip("Height of the caption band as % of the picture height.")
        self.cap_prev = QPushButton("Preview")
        self.cap_prev.setToolTip("Shows the first video: red = the band, right = the result.")
        self.cap_prev.clicked.connect(self.preview_caption)
        al.addLayout(row(self.cap_on))
        al.addLayout(row("Method", self.cap_method, "Position", self.cap_pos, "Height", self.cap_h, self.cap_prev))
        self.cap_pick = QPushButton("Choose Videos...")
        self.cap_pick.setToolTip("Tick the input videos that HAVE captions. Videos you leave unticked stay untouched.")
        self.cap_pick.clicked.connect(self.choose_caption_videos)
        self.cap_info = QLabel("")
        self.cap_info.setObjectName("sub")
        al.addLayout(row("Apply to", self.cap_pick, self.cap_info))
        sep = QLabel("AUDIO & EXTRAS")
        sep.setObjectName("title")
        al.addWidget(sep)
        self.volume = ISpin()
        self.volume.setFixedWidth(110)
        self.volume.setRange(0, 300)
        self.volume.setValue(100)
        self.volume.setSuffix(" %")
        self.fade_out = dspin(2.0, 0, 30)
        self.loud = QCheckBox("Normalize loudness (-16 LUFS)")
        al.addLayout(row("Audio Volume", self.volume, "Fade-out (sec)", self.fade_out, self.loud))
        self.target_min = dspin(3.0, 0.1, 600, 0.5, 1, 96)
        al.addLayout(row("Target length if no audio (min)", self.target_min))
        self.keep_tmp = QCheckBox("Keep temp files")
        self.open_done = QCheckBox("Open output folder when done")
        self.open_done.setChecked(True)
        al.addLayout(row(self.keep_tmp, self.open_done))
        l.addWidget(self.adv)
        self.adv_btn.clicked.connect(self._toggle_adv)
        col.addWidget(f)

        # footer (progress bar, log and Abort are shared by the studio shell)
        foot = QHBoxLayout()
        foot.setContentsMargins(18, 8, 18, 14)
        self.go = QPushButton("Start Video Generation")
        self.go.setObjectName("go")
        self.go.clicked.connect(lambda: self.start(False))
        self.prev = QPushButton("Preview Plan")
        self.prev.setToolTip("Builds the clip list only (no rendering) and saves it as a CSV.")
        self.prev.clicked.connect(lambda: self.start(True))
        foot.addWidget(self.go)
        foot.addWidget(self.prev)
        foot.addStretch()
        outer.addLayout(foot)
        self._chip_count()

    # ------------------------------------------------------------ reset blocks
    @staticmethod
    def _default_workers():
        return min(16, max(2, (os.cpu_count() or 8) // 2))

    @staticmethod
    def _pick(cb, text):
        i = cb.findText(text)
        if i >= 0:
            cb.setCurrentIndex(i)

    def reset_clip(self):
        d = Settings()
        self.trim_on.setChecked(d.trim_on)
        self.trim_min.setValue(d.trim_min)
        self.min_clip.setValue(d.min_clip)
        self.max_clip.setValue(d.max_clip)
        self.min_shift.setValue(d.min_shift)
        self.max_shift.setValue(d.max_shift)

    def reset_perf(self):
        d = Settings()
        self.workers.setValue(self._default_workers())
        self._pick(self.gpu, d.gpu)
        self.gpu_sessions.setValue(d.gpu_sessions)
        self.delete_text.setChecked(d.delete_text)
        self._pick(self.res, d.resolution)
        self._pick(self.fps, d.fps)
        self._pick(self.quality, d.quality)

    def reset_adv(self):
        d = Settings()
        self._pick(self.bars, d.bars)
        for n, c in self.chips.items():
            c.setChecked(n in d.transitions)
        self._chip_count()
        self.every.setValue(d.trans_every)
        self.trans_dur.setValue(d.trans_dur)
        self.shuffle.setChecked(d.shuffle)
        self._pick(self.shuffle_mode, d.shuffle_mode)
        self.sh_first.setChecked(d.shuffle_first)
        self.sh_rep.setChecked(d.shuffle_repeat)
        self.scene.setChecked(d.scene_mode)
        self.strip.setChecked(d.strip_src_transitions)
        self.cap_on.setChecked(d.remove_captions)
        self._pick(self.cap_method, d.caption_method)
        self._pick(self.cap_pos, d.caption_pos)
        self.cap_h.setValue(d.caption_height)
        self.cap_skip = set()
        self._cap_label()
        self.volume.setValue(d.volume)
        self.loud.setChecked(d.loudnorm)
        self.fade_out.setValue(d.fade_out)
        self.target_min.setValue(d.target_min)
        self.keep_tmp.setChecked(d.keep_temp)
        self.open_done.setChecked(d.open_when_done)

    # ------------------------------------------------------------ helpers
    def _toggle_adv(self):
        v = not self.adv.isVisible()
        self.adv.setVisible(v)
        self.adv_btn.setText(("▾" if v else "▸") + "  ADVANCED OPTIONS")

    def _set_chips(self, v):
        for c in self.chips.values():
            c.setChecked(v)
        self._chip_count()

    def _chip_count(self):
        n = sum(c.isChecked() for c in self.chips.values())
        names = [k for k, c in self.chips.items() if c.isChecked()]
        if not n:
            txt = "none selected - clips join directly, no effect"
        elif names == ["Hard Cut"]:
            txt = "Hard Cut only - clips join directly"
        else:
            txt = f"{n} selected - one is picked at random for each cut"
        self.chip_lbl.setText(txt)

    def _set_videos(self, vids):
        self.videos = list(dict.fromkeys(vids))
        self.vids.setText(f"{len(self.videos)} video(s) selected" if self.videos else "")
        self.vids.setToolTip("\n".join(self.videos[:30]))
        keys = {path_key(v) for v in self.videos}
        self.cap_skip &= keys                                  # forget videos that were removed
        self._cap_label()

    def pick_audio(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select audio", "", "Audio (*" + " *".join(sorted(AUDIO_EXT)) + ")")
        if p:
            self.audio.setText(p)

    def pick_videos(self):
        ps, _ = QFileDialog.getOpenFileNames(self, "Select videos", "", "Video (*" + " *".join(sorted(VIDEO_EXT)) + ")")
        if ps:
            self._set_videos(self.videos + ps)

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select folder with videos")
        if d:
            self._set_videos(self.videos + scan_folder(d))

    def clear_videos(self):
        self._set_videos([])

    def pick_output(self):
        start = self.out.text() or (str(Path(self.videos[0]).parent / "shepard_output.mp4") if self.videos else "")
        p, _ = QFileDialog.getSaveFileName(self, "Save video as", start, "MP4 video (*.mp4)")
        if p:
            self.out.setText(p if p.lower().endswith(".mp4") else p + ".mp4")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        vids = []
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            ext = Path(p).suffix.lower()
            if os.path.isdir(p):
                vids += scan_folder(p)
            elif ext in AUDIO_EXT:
                self.audio.setText(p)
            elif ext in VIDEO_EXT:
                vids.append(p)
        if vids:
            self._set_videos(self.videos + vids)

    # ------------------------------------------------------------ settings
    def collect(self) -> Settings:
        return Settings(
            audio=self.audio.text(), videos=self.videos, output=self.out.text(),
            trim_on=self.trim_on.isChecked(), trim_min=self.trim_min.value(),
            min_clip=self.min_clip.value(), max_clip=self.max_clip.value(),
            min_shift=self.min_shift.value(), max_shift=self.max_shift.value(),
            workers=self.workers.value(), gpu=self.gpu.currentText(), gpu_sessions=self.gpu_sessions.value(),
            delete_text=self.delete_text.isChecked(), resolution=self.res.currentText(),
            fps=self.fps.currentText(), quality=self.quality.currentText(),
            bars=self.bars.currentText(), transitions=[n for n, c in self.chips.items() if c.isChecked()],
            trans_dur=self.trans_dur.value(), trans_every=self.every.value(), shuffle=self.shuffle.isChecked(),
            shuffle_mode=self.shuffle_mode.currentText(), shuffle_first=self.sh_first.isChecked(),
            shuffle_repeat=self.sh_rep.isChecked(), scene_mode=self.scene.isChecked(),
            strip_src_transitions=self.strip.isChecked(),
            remove_captions=self.cap_on.isChecked(), caption_method=self.cap_method.currentText(),
            caption_pos=self.cap_pos.currentText(), caption_height=self.cap_h.value(),
            caption_skip=[v for v in self.videos if path_key(v) in self.cap_skip],
            volume=self.volume.value(), loudnorm=self.loud.isChecked(), fade_out=self.fade_out.value(),
            target_min=self.target_min.value(),
            keep_temp=self.keep_tmp.isChecked(), open_when_done=self.open_done.isChecked())

    def apply(self, s: Settings):
        self.audio.setText(s.audio)
        self._set_videos([v for v in s.videos if os.path.exists(v)])
        self.out.setText(s.output)
        self.trim_on.setChecked(s.trim_on)
        self.trim_min.setValue(s.trim_min)
        self.min_clip.setValue(s.min_clip)
        self.max_clip.setValue(s.max_clip)
        self.min_shift.setValue(s.min_shift)
        self.max_shift.setValue(s.max_shift)
        self.workers.setValue(s.workers)
        self.gpu_sessions.setValue(s.gpu_sessions)
        for cb, val in ((self.gpu, s.gpu), (self.res, s.resolution), (self.fps, s.fps), (self.quality, s.quality),
                        (self.bars, s.bars), (self.shuffle_mode, s.shuffle_mode)):
            i = cb.findText(val)
            if i >= 0:
                cb.setCurrentIndex(i)
        self.delete_text.setChecked(s.delete_text)
        for n, c in self.chips.items():
            c.setChecked(n in s.transitions)
        self._chip_count()
        self.trans_dur.setValue(s.trans_dur)
        self.every.setValue(s.trans_every)
        self.shuffle.setChecked(s.shuffle)
        self.sh_first.setChecked(s.shuffle_first)
        self.sh_rep.setChecked(s.shuffle_repeat)
        self.scene.setChecked(s.scene_mode)
        self.strip.setChecked(s.strip_src_transitions)
        self.cap_on.setChecked(s.remove_captions)
        self._pick(self.cap_method, s.caption_method)
        self._pick(self.cap_pos, s.caption_pos)
        self.cap_h.setValue(s.caption_height)
        self.cap_skip = {path_key(v) for v in s.caption_skip}
        self._cap_label()
        self.volume.setValue(s.volume)
        self.loud.setChecked(s.loudnorm)
        self.fade_out.setValue(s.fade_out)
        self.target_min.setValue(s.target_min)
        self.keep_tmp.setChecked(s.keep_temp)
        self.open_done.setChecked(s.open_when_done)

    def _save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.collect().to_dict(), indent=2), encoding="utf-8")

    def _load(self, path: Path):
        try:
            self.apply(Settings.from_dict(json.loads(path.read_text(encoding="utf-8"))))
        except Exception:
            pass

    def save_preset(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save preset", str(CFG_DIR / "preset.json"), "Preset (*.json)")
        if p:
            self._save(Path(p))

    def load_preset(self):
        p, _ = QFileDialog.getOpenFileName(self, "Load preset", str(CFG_DIR), "Preset (*.json)")
        if p:
            self._load(Path(p))

    # ------------------------------------------------------------ run
    def current_settings(self) -> Settings:
        """Used by other modules (e.g. Batch Queue) to grab what is currently set on this page."""
        return self.collect()

    def preview_caption(self):
        if not self.videos:
            QMessageBox.information(self, "Clip Remix", "Add an input video first.")
            return
        s = self.collect()
        s.remove_captions = True                       # the preview always shows the effect
        target = [v for v in self.videos if path_key(v) not in self.cap_skip]
        if not target:
            QMessageBox.information(self, "Clip Remix", "All videos are marked as 'no captions'. Tick one in Choose Videos.")
            return
        eng, path = Engine(s), target[0]
        self.svc.run_async(lambda: eng.caption_preview(path), self._show_caption_preview)

    def _show_caption_preview(self, ok, data):
        pm = QPixmap()
        if not ok or not data or not pm.loadFromData(data):
            QMessageBox.warning(self, "Clip Remix", "Could not build the preview (is FFmpeg available?).")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Caption area preview - left: red band, right: result")
        lay = QVBoxLayout(dlg)
        lab = QLabel()
        lab.setPixmap(pm.scaledToWidth(min(1100, pm.width()), Qt.SmoothTransformation))
        lay.addWidget(lab)
        dlg.exec()

    def _cap_label(self):
        if not hasattr(self, "cap_info"):
            return
        n = len(self.videos)
        k = sum(1 for v in self.videos if path_key(v) not in self.cap_skip)
        self.cap_info.setText("no videos added yet" if n == 0 else
                              (f"all {n} video(s)" if k == n else f"{k} of {n} video(s) - the rest stay untouched"))

    def choose_caption_videos(self):
        if not self.videos:
            QMessageBox.information(self, "Clip Remix", "Add your input videos first.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Which videos have captions?")
        dlg.resize(640, 420)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("Tick the videos that HAVE captions. Unticked videos are not changed."))
        lst = QListWidget()
        for v in self.videos:
            it = QListWidgetItem(Path(v).name)
            it.setToolTip(v)
            it.setData(Qt.UserRole, v)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked if path_key(v) in self.cap_skip else Qt.Checked)
            lst.addItem(it)
        lay.addWidget(lst)
        b = QHBoxLayout()
        for text, state in (("Tick all", Qt.Checked), ("Untick all", Qt.Unchecked)):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, st=state: [lst.item(i).setCheckState(st) for i in range(lst.count())])
            b.addWidget(btn)
        b.addStretch()
        lay.addLayout(b)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        if dlg.exec():
            self.cap_skip = {path_key(lst.item(i).data(Qt.UserRole)) for i in range(lst.count())
                             if lst.item(i).checkState() != Qt.Checked}
            self._cap_label()

    def _on_busy(self, busy):
        self.go.setEnabled(not busy)
        self.prev.setEnabled(not busy)

    def start(self, plan_only):
        s = self.collect()
        if not s.output and s.videos:
            s.output = str(Path(s.videos[0]).parent / "shepard_output.mp4")
            self.out.setText(s.output)
        if not s.videos:
            QMessageBox.warning(self, "Clip Remix", "Add at least one input video first.")
            return
        try:
            self._save(CFG)
        except Exception:
            pass
        eng = Engine(s, log=self.svc.log, progress=self.svc.progress)
        self.svc.log("=" * 50)
        self.svc.run_job("Preview plan" if plan_only else "Clip Remix",
                         work=lambda: eng.execute(plan_only), stop=eng.stop,
                         done=lambda ok, msg: self._finish(ok, msg, s))

    def _finish(self, ok, msg, s):
        if ok and s.open_when_done and msg:
            open_folder(str(Path(msg).parent))

    def shutdown(self):
        try:
            self._save(CFG)
        except Exception:
            pass


class ClipRemixModule(BaseModule):
    id = "clip_remix"
    title = "Clip Remix"
    icon = "✂"
    order = 10
    description = "Turn long videos into a fresh edit: random clips, shuffle, transitions, cinematic bars, audio."

    def create_page(self):
        self.page = ClipRemixPage(self.svc)
        return self.page

    def current_settings(self):
        return self.page.current_settings()

    def shutdown(self):
        self.page.shutdown()
