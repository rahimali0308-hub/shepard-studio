"""
Shepard Automation - processing engine
--------------------------------------
Pipeline:
  1. Scan   : probe every source video (+ optional scene-cut detection)
  2. Plan   : build a clip list (min/max length, shifts, passes, shuffle) until the audio length is covered
  3. Render : every clip / transition is encoded as its own small piece, in parallel
              (CPU threads do decode/scale/filters, the GPU does the H.264 encode)
  4. Mux    : pieces are joined losslessly (concat copy) and the audio track is added

Transitions are "baked" into tiny separate pieces (tail of clip A + head of clip B -> xfade),
so there is never one giant filter graph and the work parallelises perfectly.
"""
from __future__ import annotations

import bisect
import csv
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, fields, asdict
from pathlib import Path

NOWIN = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".flv", ".wmv", ".ts", ".mpg", ".mpeg"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}

TRANSITIONS = {
    "Fade": "fade", "Fade to Black": "fadeblack", "Fade to White": "fadewhite", "Dissolve": "dissolve",
    "Wipe Left": "wipeleft", "Wipe Right": "wiperight", "Wipe Up": "wipeup", "Wipe Down": "wipedown",
    "Slide Left": "slideleft", "Slide Right": "slideright", "Slide Up": "slideup", "Slide Down": "slidedown",
    "Circle Open": "circleopen", "Circle Close": "circleclose", "Radial": "radial", "Pixelize": "pixelize",
    "Hot Flash": "hotflash", "Hard Cut": "hardcut",
}
# ---- custom xfade transitions (need FFmpeg 4.4+) -------------------------------------------------------
# In xfade expressions  A = outgoing pixel, B = incoming pixel,  P = REMAINING progress (1 at the start -> 0 at the end).
def _pw(var: str, pts) -> str:
    """Piece-wise linear curve through (x, y) points, as an FFmpeg expression of `var`."""
    out = f"{pts[-1][1]}"
    for (x0, y0), (x1, y1) in reversed(list(zip(pts, pts[1:]))):
        out = f"if(lt({var},{x1}),{y0}+({y1 - y0})*({var}-{x0})/{x1 - x0},{out})"
    return out


# Hot Flash, measured frame-by-frame from the reference video (0.57 s long, cut at 32 % of the way):
# RED blows out first, then GREEN, then BLUE (orange -> yellow -> cream-white), the cut happens at the peak, and the new
# clip "cools down" in the same order (blue leaves first, red last).  Times are fractions of the transition length.
_HF_T = 0.567
_HF_CUT = round(0.183 / _HF_T, 4)
_HF = {   # (time in seconds, amount of the hot colour mixed in 0..1)
    "R": [(0, 0), (.017, .23), (.05, .83), (.09, .99), (.15, 1.0), (.183, 1.0), (.20, .97), (.267, .93), (.30, .84),
          (.333, .77), (.38, .75), (.433, .63), (.467, .50), (.50, .38), (.533, .22), (.567, 0)],
    "G": [(0, 0), (.017, .03), (.05, .28), (.09, .46), (.15, .55), (.17, .80), (.183, .88), (.233, .62), (.267, .45),
          (.30, .33), (.333, .28), (.38, .26), (.433, .18), (.467, .13), (.50, .09), (.533, .06), (.567, 0)],
    "B": [(0, 0), (.05, .09), (.09, .13), (.15, .20), (.17, .45), (.183, .58), (.233, .47), (.267, .25), (.30, .16),
          (.333, .14), (.38, .13), (.433, .08), (.467, .07), (.50, .05), (.533, .04), (.567, 0)],
}
_HF = {k: [(round(t / _HF_T, 4), v) for t, v in pts] for k, pts in _HF.items()}
# planar RGB (gbrp): PLANE 0 = G, 1 = B, 2 = R.   The incoming shot is slightly cooler towards the upper right (light-leak feel).
_HOTFLASH = (
    "st(0,1-P);"                                                        # q: 0 -> 1 over the transition
    "st(2,clip(1-0.9*(((X/W)+1-(Y/H))/2-0.5),0.6,1));"                 # tint fall-off towards the upper right
    f"st(1,if(eq(PLANE,2),{_pw('ld(0)', _HF['R'])},"
    f"if(eq(PLANE,0),{_pw('ld(0)', _HF['G'])},{_pw('ld(0)', _HF['B'])})));"
    f"st(1,if(gte(ld(0),{_HF_CUT}),if(eq(PLANE,2),ld(1),ld(1)*ld(2)),ld(1)));"   # incoming: G and B fade a bit earlier top-right
    f"if(lt(ld(0),{_HF_CUT}),A,B)*(1-ld(1))+if(eq(PLANE,2),252,if(eq(PLANE,0),242,220))*ld(1)"
)
HOTFLASH_RGB = "hotflash"                         # needs planar RGB + matching colour conversion (see _make_jobs)
CUSTOM_XFADE = {
    "hardcut": "if(gt(P,0.5),A,B)",
    "hotflash": _HOTFLASH,
}
RGB_TRANSITIONS = {"hotflash"}

GPU_CHOICES = ["Auto (Recommended)", "NVIDIA (NVENC)", "Intel (QuickSync)", "AMD (AMF)", "CPU only"]
RES_CHOICES = ["Original (no resizing)", "720p", "1080p", "1440p", "4K"]
FPS_CHOICES = ["Original", "24", "30", "60"]
BARS_CHOICES = ["None", "2.39:1 (Scope)", "2.35:1", "2:1", "1.85:1"]
SHUFFLE_MODES = ["Full Shuffle", "Round-Robin Sources", "No Back-to-Back Repeats"]
QUALITY_CHOICES = ["Fast", "Balanced", "High"]
CAPTION_METHODS = ["Blur / Fill (smart)", "Crop & Zoom", "Black Bar"]
CAPTION_POS = ["Bottom", "Top"]


@dataclass
class Settings:
    audio: str = ""
    videos: list = field(default_factory=list)
    output: str = ""
    # clip settings
    trim_on: bool = False
    trim_min: float = 3.0
    min_clip: float = 3.0
    max_clip: float = 5.0
    min_shift: float = 2.0
    max_shift: float = 4.0
    # performance / export
    workers: int = 8
    gpu: str = GPU_CHOICES[0]
    gpu_sessions: int = 3
    delete_text: bool = False
    resolution: str = RES_CHOICES[0]
    fps: str = FPS_CHOICES[0]
    quality: str = "Balanced"
    # advanced
    bars: str = "None"
    transitions: list = field(default_factory=lambda: ["Hard Cut"])     # default: plain hard cuts
    trans_dur: float = 0.5
    trans_every: int = 1                  # a transition after every N clips (1 = every cut); the cuts in between are plain joins
    shuffle: bool = True
    shuffle_mode: str = SHUFFLE_MODES[0]
    shuffle_first: bool = True
    shuffle_repeat: bool = True
    scene_mode: bool = False
    strip_src_transitions: bool = False   # cut out existing transitions/fades/flashes of the source videos
    remove_captions: bool = False         # remove burned-in captions / subtitles from the source videos
    caption_method: str = CAPTION_METHODS[0]
    caption_pos: str = CAPTION_POS[0]
    caption_height: float = 18.0          # height of the caption band, % of the frame height
    caption_skip: list = field(default_factory=list)   # input videos WITHOUT captions (left untouched)
    # audio / extras
    volume: int = 100
    loudnorm: bool = False
    fade_out: float = 2.0
    target_min: float = 3.0       # used only when no audio file is given
    keep_temp: bool = False
    open_when_done: bool = True

    @staticmethod
    def from_dict(d: dict) -> "Settings":
        names = {f.name for f in fields(Settings)}
        return Settings(**{k: v for k, v in d.items() if k in names})

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Clip:
    si: int       # source index
    ss: float     # start (s)
    L: float      # length (s)


class Abort(Exception):
    pass


def find_bin(name: str) -> str:
    exe = name + (".exe" if os.name == "nt" else "")
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for p in (Path(sys.executable).resolve().parent / exe, here / exe, here / "bin" / exe,
              Path(__file__).resolve().parent / "bin" / exe):
        if p.exists():
            return str(p)
    return shutil.which(name) or name


def scan_folder(folder: str) -> list[str]:
    out = []
    for root, _, files in os.walk(folder):
        for f in sorted(files):
            if Path(f).suffix.lower() in VIDEO_EXT:
                out.append(os.path.join(root, f))
    return out


def path_key(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def fmt_time(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


class Engine:
    def __init__(self, s: Settings, log=print, progress=lambda p, m="": None):
        self.s, self.log, self.progress = s, log, progress
        self.abort = threading.Event()
        self._procs: set = set()
        self._lock = threading.Lock()
        self.ff, self.fp = find_bin("ffmpeg"), find_bin("ffprobe")
        self._ocr = None
        self._ocr_lock = threading.Lock()
        self._ocr_failed = False
        self.tmp: Path | None = None
        self._relax = False        # set when the 'remove transitions' zones leave too little usable footage

    # ------------------------------------------------------------------ process helpers
    def stop(self):
        self.abort.set()
        with self._lock:
            for p in list(self._procs):
                try:
                    p.kill()
                except Exception:
                    pass

    def _run(self, cmd: list[str]):
        if self.abort.is_set():
            raise Abort()
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
        with self._lock:
            self._procs.add(p)
        try:
            out, err = p.communicate()
        finally:
            with self._lock:
                self._procs.discard(p)
        if self.abort.is_set():
            raise Abort()
        return p.returncode, out.decode("utf-8", "ignore"), err.decode("utf-8", "ignore")

    def probe(self, path: str) -> dict | None:
        rc, out, _ = self._run([self.fp, "-v", "error", "-select_streams", "v:0",
                                "-show_entries", "stream=width,height,r_frame_rate:format=duration",
                                "-of", "json", path])
        if rc != 0:
            return None
        try:
            j = json.loads(out)
            st = j["streams"][0]
            n, d = (st.get("r_frame_rate") or "30/1").split("/")
            fps = float(n) / float(d) if float(d) else 30.0
            return {"w": int(st["width"]), "h": int(st["height"]), "fps": fps,
                    "dur": float(j["format"]["duration"])}
        except Exception:
            return None

    def audio_duration(self, path: str) -> float:
        rc, out, _ = self._run([self.fp, "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=nw=1:nk=1", path])
        return float(out.strip()) if rc == 0 and out.strip() else 0.0

    # ------------------------------------------------------------------ encoder selection
    @staticmethod
    def encoder_label(kind: str) -> str:
        base = kind.replace("_safe", "")
        name = {"nvenc": "NVIDIA NVENC (GPU)", "qsv": "Intel QuickSync (GPU)", "amf": "AMD AMF (GPU)", "cpu": "x264 (CPU)"}[base]
        return name + (" - simple settings" if kind.endswith("_safe") else "")

    def _test_variant(self, variant: str) -> bool:
        """Test-encodes 1080p with exactly the settings a real render would use."""
        rc, _, _ = self._run([self.ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                              "-i", "color=c=black:s=1920x1080:d=0.4:r=30"] + self.enc_args(variant, 30, (1920, 1080)) +
                             ["-f", "null", "-"])
        return rc == 0

    def gpu_variant(self, base: str) -> str | None:
        """'nvenc' if the full settings work, 'nvenc_safe' if only plain settings are accepted, else None."""
        for v in (base, base + "_safe"):
            if self._test_variant(v):
                return v
        return None

    def _test_encoder(self, kind: str) -> bool:
        return self.gpu_variant(kind) is not None

    def pick_encoder(self) -> str:
        order = {GPU_CHOICES[0]: ["nvenc", "qsv", "amf"], GPU_CHOICES[1]: ["nvenc"],
                 GPU_CHOICES[2]: ["qsv"], GPU_CHOICES[3]: ["amf"], GPU_CHOICES[4]: []}[self.s.gpu]
        for k in order:
            v = self.gpu_variant(k)
            if v:
                if v.endswith("_safe"):
                    self.log(f"{self.encoder_label(k)}: the full settings are not accepted by this driver - using simple settings.")
                return v
            self.log(f"GPU encoder '{k}' not available on this machine.")
        return "cpu"

    def render_ladder(self, kind: str, build):
        """build(kind) -> (files, cmds).  Tries the GPU settings, then simple GPU settings, then the CPU."""
        ladder = [kind] if kind == "cpu" else [kind] + ([kind + "_safe"] if not kind.endswith("_safe") else []) + ["cpu"]
        err = None
        for n, k in enumerate(ladder):
            files, cmds = build(k)
            err = self._render(k, files, cmds)
            if not err:
                if k != ladder[0]:
                    self.log(f"Render finished with: {self.encoder_label(k)}")
                return files
            if n + 1 < len(ladder):
                self.log(f"{self.encoder_label(k)} failed -> trying {self.encoder_label(ladder[n + 1])}...\n  " + err[-900:])
                for f in files:
                    Path(f).unlink(missing_ok=True)
        raise RuntimeError("Render failed:\n" + str(err))

    def enc_args(self, kind: str, fps: float, size=(1920, 1080)) -> list[str]:
        q = QUALITY_CHOICES.index(self.s.quality) if self.s.quality in QUALITY_CHOICES else 1
        if kind.endswith("_safe"):                              # plain bitrate mode: works on old drivers / odd setups
            codec = {"nvenc": "h264_nvenc", "qsv": "h264_qsv", "amf": "h264_amf"}[kind[:-5]]
            kbps = min(50000, max(2500, int([8000, 12000, 18000][q] * (size[0] * size[1] * fps) / (1920 * 1080 * 30))))
            a = ["-c:v", codec, "-b:v", f"{kbps}k"]
        elif kind == "nvenc":
            a = ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", str([26, 22, 19][q]), "-b:v", "0"]
        elif kind == "qsv":
            a = ["-c:v", "h264_qsv", "-global_quality", str([26, 22, 19][q])]
        elif kind == "amf":
            qp = str([26, 22, 19][q])
            a = ["-c:v", "h264_amf", "-quality", ["speed", "balanced", "quality"][q],
                 "-rc", "cqp", "-qp_i", qp, "-qp_p", qp]
        else:
            a = ["-c:v", "libx264", "-preset", ["veryfast", "fast", "medium"][q], "-crf", str([23, 20, 17][q]),
                 "-threads", "2"]
        return a + ["-pix_fmt", "yuv420p", "-g", str(max(12, int(fps * 2)))]

    # ------------------------------------------------------------------ scan
    def scan(self) -> list[dict]:
        s = self.s
        paths = [p for p in s.videos if os.path.isfile(p)]
        self.log(f"Scanning {len(paths)} source video(s)...")
        with ThreadPoolExecutor(max(1, min(s.workers, 8))) as ex:
            infos = list(ex.map(self.probe, paths))
        srcs = []
        for p, i in zip(paths, infos):
            if i is None:
                self.log(f"  ! Skipped (unreadable): {p}")
                continue
            i.update(path=p, scenes=[])
            srcs.append(i)
        if not srcs:
            raise RuntimeError("No readable source videos.")
        if s.scene_mode:
            self.log("Scene-based mode: detecting scene cuts (this can take a while)...")
            with ThreadPoolExecutor(max(1, min(s.workers, 4))) as ex:
                for src, cuts in zip(srcs, ex.map(self._scenes, srcs)):
                    src["scenes"] = cuts
                    self.log(f"  {Path(src['path']).name}: {len(cuts)} scene cuts")
        if s.strip_src_transitions:
            self.log("Detecting existing transitions in the source videos (fades, flashes, dissolves, cuts)...")
            with ThreadPoolExecutor(max(1, min(s.workers, 4))) as ex:
                for src, zones in zip(srcs, ex.map(self._src_transitions, srcs)):
                    src["blocked"] = zones
                    cov = sum(b - a for a, b in zones)
                    self.log(f"  {Path(src['path']).name}: {len(zones)} transition zone(s) removed "
                             f"({cov:.1f}s of {src['dur']:.0f}s)")
        return srcs

    def _src_transitions(self, src: dict) -> list[tuple[float, float]]:
        """Finds the spots where the source video already has transition effects, so planning can skip them."""
        FPS = 4
        rc, out, _ = self._run([self.ff, "-hide_banner", "-loglevel", "error", "-i", src["path"], "-an",
                                "-vf", f"fps={FPS},scale=320:-2,select='gte(scene,0)',signalstats,"
                                       "metadata=mode=print:file=-", "-f", "null", "-"])
        ts, sc, ya = [], [], []
        t = None
        cur = {}
        for line in out.splitlines():
            m = re.search(r"pts_time:([\d.]+)", line)
            if m:
                if t is not None and "s" in cur and "y" in cur:
                    ts.append(t); sc.append(cur["s"]); ya.append(cur["y"])
                t, cur = float(m.group(1)), {}
                continue
            m = re.search(r"scene_score=([\d.]+)", line)
            if m:
                cur["s"] = float(m.group(1))
            m = re.search(r"signalstats\.YAVG=([\d.]+)", line)
            if m:
                cur["y"] = float(m.group(1))
        if t is not None and "s" in cur and "y" in cur:
            ts.append(t); sc.append(cur["s"]); ya.append(cur["y"])
        n = len(ts)
        if n < 8:
            return []
        zones: list[tuple[float, float]] = []
        # 1) fades / flashes: frames that are (almost) black or white for a short time
        i = 0
        while i < n:
            if ya[i] < 20 or ya[i] > 235:
                j = i
                while j + 1 < n and (ya[j + 1] < 20 or ya[j + 1] > 235):
                    j += 1
                if ts[j] - ts[i] <= 2.5:            # longer black/white = a real scene, keep it
                    zones.append((ts[i] - 0.9, ts[j] + 0.9))
                i = j + 1
            else:
                i += 1
        # 2) hard cuts / glitch cuts / fast fades: a big jump in picture or brightness between two samples
        def jump(k):
            return sc[k] >= 0.22 or (k > 0 and abs(ya[k] - ya[k - 1]) >= 12)

        def moving(k):
            return sc[k] > 0.08 or (k > 0 and abs(ya[k] - ya[k - 1]) > 6)

        for k in range(n):
            if jump(k):
                j = k
                while j + 1 < n and moving(j + 1) and ts[j + 1] - ts[k] <= 2.5:   # follow the tail of the effect
                    j += 1
                zones.append(((ts[k - 1] if k > 0 else ts[k]) - 0.1, ts[j] + 0.15))
        # 3) dissolves / wipes (best effort): a gradual change that stands out from its surroundings
        w = FPS
        sums = [sum(sc[k:k + w]) for k in range(max(0, n - w + 1))]
        base = sorted(sc)[n // 2] * w
        for k in range(w, len(sums) - w):
            seg = sc[k:k + w]
            if (sums[k] >= max(0.05, 4 * base) and max(seg) < 0.22
                    and sums[k] >= 2 * max(sums[k - w], sums[k + w]) and sums[k] >= max(sums[k - 1], sums[k + 1])):
                zones.append((ts[k] - 0.5, ts[k + w - 1] + 0.5))
        # merge overlapping zones
        zones.sort()
        merged: list[list[float]] = []
        for a, b in zones:
            a = max(0.0, a)
            if merged and a <= merged[-1][1] + 0.3:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        # safety: never throw away most of a video
        if sum(b - a for a, b in merged) > 0.6 * src["dur"]:
            self.log(f"  ! {Path(src['path']).name}: too many transition-like spots, keeping only fades/flashes.")
            merged = [[a, b] for a, b in merged if b - a <= 3.0][: max(1, int(src["dur"] / 20))]
        return [(a, b) for a, b in merged]

    def _scenes(self, src: dict) -> list[float]:
        rc, _, err = self._run([self.ff, "-hide_banner", "-nostats", "-i", src["path"], "-an",
                                "-vf", "fps=12,scale=320:-2,select='gt(scene,0.32)',showinfo",
                                "-f", "null", "-"])
        cuts = sorted({float(m) for m in re.findall(r"pts_time:([\d.]+)", err)})
        return cuts

    # ------------------------------------------------------------------ text (editor overlay) detection
    def _get_ocr(self):
        with self._ocr_lock:
            if self._ocr is None and not self._ocr_failed:
                try:
                    from rapidocr_onnxruntime import RapidOCR
                    self._ocr = RapidOCR()
                except Exception:
                    self._ocr_failed = True
                    self.log("! 'Auto-Delete Clips With Editor Text' needs: pip install rapidocr-onnxruntime "
                             "(skipping this filter).")
            return self._ocr

    def _clip_has_text(self, srcs, c: Clip) -> bool:
        ocr = self._get_ocr()
        if ocr is None:
            return False
        for k, frac in enumerate((0.15, 0.5, 0.85)):
            img = self.tmp / f"ocr_{threading.get_ident()}_{k}.jpg"
            rc, _, _ = self._run([self.ff, "-y", "-hide_banner", "-loglevel", "error", "-ss",
                                  f"{c.ss + c.L * frac:.3f}", "-i", srcs[c.si]["path"], "-frames:v", "1",
                                  "-vf", ",".join(self._caption_filters(srcs[c.si]["w"], srcs[c.si]["h"], srcs[c.si]["path"]) + ["scale=960:-2"]),
                                  str(img)])
            if rc != 0 or not img.exists():
                continue
            with self._ocr_lock:
                res, _ = ocr(str(img))
            for item in res or []:
                if float(item[2]) >= 0.75 and len(str(item[1]).strip()) >= 3:
                    return True
        return False

    def _filter_text(self, srcs, clips: list[Clip]) -> list[Clip]:
        if self._get_ocr() is None:
            return clips
        with ThreadPoolExecutor(max(1, self.s.workers)) as ex:
            flags = list(ex.map(lambda c: self._clip_has_text(srcs, c), clips))
        kept = [c for c, f in zip(clips, flags) if not f]
        if len(kept) != len(clips):
            self.log(f"  Removed {len(clips) - len(kept)} clip(s) containing on-screen text.")
        return kept

    # ------------------------------------------------------------------ planning
    def _pass(self, rnd, srcs, used, pass_no) -> list[Clip]:
        s = self.s
        out: list[Clip] = []
        trim = s.trim_min * 60 if s.trim_on else 0.0
        for si, src in enumerate(srcs):
            dur = src["dur"]
            end = dur - 0.3
            lo = trim if dur > trim + s.min_clip + 1 else 0.0
            span = max(1.0, end - lo - s.min_clip)
            t = lo if pass_no == 0 else lo + (rnd.uniform(0, max(1.0, s.max_shift * 60)) % span)
            scenes = src["scenes"]
            blocked = () if self._relax else src.get("blocked", ())
            while t + s.min_clip <= end:
                st = t
                if scenes:                               # start the clip at the beginning of a shot
                    k = bisect.bisect_left(scenes, t)
                    if k < len(scenes) and scenes[k] - t < 20:
                        st = scenes[k] + 0.1
                for za, zb in blocked:                   # ...but never inside a removed transition zone
                    if za <= st < zb:
                        st = zb
                if st + s.min_clip > end:
                    break
                shot_end = end
                if scenes:                               # a clip must stay inside ONE shot (no source cut inside)
                    k2 = bisect.bisect_right(scenes, st)
                    if k2 < len(scenes):
                        shot_end = min(end, scenes[k2] - 0.2)
                    if shot_end - st < s.min_clip:       # this shot is too short -> try the next one
                        t = max(shot_end, st) + 0.3
                        continue
                L = rnd.uniform(s.min_clip, s.max_clip)
                L = min(L, shot_end - st, end - st)
                if L < s.min_clip - 1e-6:
                    break
                skip_to = None
                for za, zb in blocked:
                    if zb <= st:
                        continue
                    if za >= st + L:
                        break
                    if za - st >= s.min_clip:
                        L = za - st                      # stop the clip right before the transition
                    else:
                        skip_to = zb                     # no room before it -> resume after it
                    break
                if skip_to is not None:
                    t = skip_to
                    continue
                if not any(st < b and st + L > a for a, b in used[si]):
                    out.append(Clip(si, round(st, 3), round(L, 3)))
                    used[si].append((st, st + L))
                t = st + L + rnd.uniform(s.min_shift, s.max_shift) * 60
        return out

    def _shuffle(self, clips: list[Clip], rnd, first: bool) -> list[Clip]:
        s = self.s
        if not s.shuffle or (first and not s.shuffle_first) or (not first and not s.shuffle_repeat):
            return clips
        if s.shuffle_mode == SHUFFLE_MODES[1]:
            groups: dict[int, list[Clip]] = {}
            for c in clips:
                groups.setdefault(c.si, []).append(c)
            for g in groups.values():
                rnd.shuffle(g)
            out, keys = [], list(groups)
            while any(groups.values()):
                rnd.shuffle(keys)
                for k in keys:
                    if groups[k]:
                        out.append(groups[k].pop())
            return out
        rnd.shuffle(clips)
        if s.shuffle_mode == SHUFFLE_MODES[2]:
            for i in range(1, len(clips)):
                if clips[i].si == clips[i - 1].si:
                    for j in range(i + 1, len(clips)):
                        if clips[j].si != clips[i - 1].si:
                            clips[i], clips[j] = clips[j], clips[i]
                            break
        return clips

    def plan(self, srcs, target: float, d: float, rnd) -> list[Clip]:
        s = self.s
        plan: list[Clip] = []
        used = [[] for _ in srcs]
        need = target + 1.0
        eff, pass_no, empty = 0.0, 0, 0
        while eff < need:
            if self.abort.is_set():
                raise Abort()
            clips = self._pass(rnd, srcs, used, pass_no)
            if not clips:
                empty += 1
                if empty > 3:
                    if not self._relax and any(sr.get("blocked") for sr in srcs):
                        self._relax = True
                        empty = 0
                        self.log("! Not enough clean footage between the removed transition zones - "
                                 "ignoring them for the rest of this run.")
                        continue
                    raise RuntimeError(
                        "Could not find enough clips. Try: lower Min Clip, lower Min/Max Shift, "
                        "turn off Initial Trim, or add more/longer source videos.")
                used = [[] for _ in srcs]          # sources exhausted -> allow re-using footage
                pass_no += 1
                continue
            empty = 0
            if s.delete_text:
                clips = self._filter_text(srcs, clips)
            clips = self._shuffle(clips, rnd, pass_no == 0)
            plan.extend(clips)
            eff = sum(c.L for c in plan) - max(0, len(plan) - 1) * d
            pass_no += 1
            self.progress(5 + min(10, int(10 * eff / need)), f"Planning clips... {fmt_time(eff)} / {fmt_time(need)}")
        while len(plan) > 1 and (eff - plan[-1].L + d) >= need:      # drop surplus tail clips
            eff -= plan[-1].L - d
            plan.pop()
        return plan

    # ------------------------------------------------------------------ rendering
    # ------------------------------------------------------------------ captions
    def _caption_band(self, w, h):
        band = max(8, int(h * self.s.caption_height / 100.0)) // 2 * 2
        top = self.s.caption_pos == "Top"
        return band, (0 if top else h - band), top

    def _caption_filters(self, w, h, path: str | None = None) -> list[str]:
        """Filters (absolute pixel numbers for THIS source) that remove the caption band.
        Empty if the option is off or this video was marked as 'has no captions'."""
        s = self.s
        if not s.remove_captions:
            return []
        if path and path_key(path) in {path_key(p) for p in s.caption_skip}:
            return []
        band, y, top = self._caption_band(w, h)
        if s.caption_method == CAPTION_METHODS[1]:                       # crop the band away (zoom happens later)
            return [f"crop={w}:{h - band}:0:{band if top else 0}"]
        if s.caption_method == CAPTION_METHODS[2]:                       # plain black bar
            return [f"drawbox=x=0:y={y}:w={w}:h={band}:color=black:t=fill"]
        # smart fill: delogo interpolates the area from its surroundings (must stay 1px inside the frame)
        dy, dh = (1, band - 1) if top else (y, band - 1)
        return [f"delogo=x=1:y={dy}:w={w - 2}:h={dh}"]

    def caption_preview(self, path: str) -> bytes | None:
        """PNG: left = frame with the caption band marked in red, right = result after removal."""
        info = self.probe(path)
        if not info:
            return None
        w, h = info["w"], info["h"]
        band, y, top = self._caption_band(w, h)
        cap = self._caption_filters(w, h, path) or ["null"]
        if self.s.caption_method == CAPTION_METHODS[1] and self.s.remove_captions:
            cap += [f"scale={w}:{h}:force_original_aspect_ratio=increase", f"crop={w}:{h}"]
        t = max(0.0, min(info["dur"] * 0.3, info["dur"] - 1.0))
        fc = (f"[0:v]split[a][b];[a]drawbox=x=0:y={y}:w=iw:h={band}:color=red@0.85:t=6[c];"
              f"[b]{','.join(cap)},format=yuv420p[d];[c][d]hstack,scale=1400:-2")
        r = subprocess.run([self.ff, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path,
                            "-filter_complex", fc, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                           capture_output=True, creationflags=NOWIN)
        return r.stdout if r.returncode == 0 and r.stdout else None

    def _vf(self, src: dict, W, H, fps, bar_h) -> str:
        cap = self._caption_filters(src["w"], src["h"], src["path"])
        if cap and self.s.caption_method == CAPTION_METHODS[1]:           # Crop & Zoom: fill the frame, no bars
            f = [f"fps={fps}"] + cap + [f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}", "setsar=1"]
        else:
            f = [f"fps={fps}"] + cap + [f"scale={W}:{H}:force_original_aspect_ratio=decrease",
                                        f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black", "setsar=1"]
        if bar_h > 0:
            f += [f"drawbox=x=0:y=0:w=iw:h={bar_h}:color=black:t=fill",
                  f"drawbox=x=0:y=ih-{bar_h}:w=iw:h={bar_h}:color=black:t=fill"]
        f.append("format=yuv420p")
        return ",".join(f)

    def _effect_plan(self, n_clips: int, rnd) -> list:
        """One entry per cut between two clips: an effect key, or None = plain hard cut (clips just join)."""
        s = self.s
        base = [TRANSITIONS[k] for k in s.transitions if k in TRANSITIONS]
        every = max(1, int(s.trans_every))
        out = []
        for i in range(max(0, n_clips - 1)):
            if base and (i + 1) % every == 0:          # e.g. every=5: transition after clip 5, 10, 15 ...
                e = rnd.choice(base)
            else:
                e = None                               # plain join (hard cut)
            out.append(None if e in (None, "hardcut") else e)
        return out

    def _make_jobs(self, kind, srcs, clips, d, effects, W, H, fps, bar_h):
        vfs = [self._vf(src, W, H, fps, bar_h) for src in srcs]            # one filter chain per source video
        enc = self.enc_args(kind, fps, (W, H))
        base = [self.ff, "-y", "-hide_banner", "-loglevel", "error"]
        hw = []          # decoding stays on the CPU: hardware decoding + many encodes used up the GPU memory
        files, cmds = [], []
        n = len(clips)
        for i, c in enumerate(clips):
            head = d if i > 0 and effects[i - 1] else 0.0
            tail = d if i < n - 1 and effects[i] else 0.0
            out = str(self.tmp / f"p{len(files):05d}.ts")
            cmds.append(base + hw + ["-ss", f"{c.ss + head:.3f}", "-i", srcs[c.si]["path"],
                                     "-t", f"{c.L - head - tail:.3f}", "-an", "-vf", vfs[c.si]] + enc +
                        ["-f", "mpegts", out])
            files.append(out)
            if tail:
                nx = clips[i + 1]
                out = str(self.tmp / f"p{len(files):05d}.ts")
                t = effects[i]
                xf = (f"transition=custom:expr='{CUSTOM_XFADE[t]}'" if t in CUSTOM_XFADE
                      else f"transition={t}")
                if t in RGB_TRANSITIONS:        # colour effects are done in RGB; same matrix in and out = lossless round trip
                    cin, cout = ",scale=in_color_matrix=bt709,format=gbrp", "scale=out_color_matrix=bt709,format=yuv420p"
                else:
                    cin, cout = "", "format=yuv420p"
                fc = (f"[0:v]{vfs[c.si]}{cin}[a];[1:v]{vfs[nx.si]}{cin}[b];"
                      f"[a][b]xfade={xf}:duration={d:.3f}:offset=0,{cout}[v]")
                cmds.append(base + hw + ["-ss", f"{c.ss + c.L - d:.3f}", "-t", f"{d + 0.1:.3f}",
                                         "-i", srcs[c.si]["path"],
                                         "-ss", f"{nx.ss:.3f}", "-t", f"{d + 0.1:.3f}", "-i", srcs[nx.si]["path"],
                                         "-filter_complex", fc, "-map", "[v]", "-an"] + enc +
                            ["-t", f"{d:.3f}", "-f", "mpegts", out])
                files.append(out)
        return files, cmds

    _GPU_MEMORY_HINTS = ("cannot allocate memory", "could not open encoder", "out of memory", "openencodesession",
                         "no capable devices", "nvenc", "error code: -12")

    def _render(self, kind, files, cmds) -> str | None:
        """Runs all pieces in parallel. Returns None on success, otherwise the first error text.
        If the GPU runs out of memory (too many parallel encode sessions) the failed pieces are retried with
        fewer GPU sessions (halved each time) before anything falls back to the CPU."""
        s = self.s
        sessions = max(1, s.gpu_sessions) if kind != "cpu" else 0
        total, done, t0 = len(cmds), [0], time.time()
        finished: set[int] = set()
        pending = list(range(total))
        while pending:
            sem = threading.Semaphore(sessions) if sessions else None
            errs: dict[int, str] = {}
            stop_pass = [False]

            def job(i):
                if stop_pass[0]:
                    return
                for attempt in range(2):
                    if sem:
                        sem.acquire()
                    try:
                        rc, _, err = self._run(cmds[i])
                    finally:
                        if sem:
                            sem.release()
                    if rc == 0:
                        break
                    if attempt == 1:
                        errs[i] = err.strip()[-2500:] or "ffmpeg failed"
                        stop_pass[0] = True                      # no point in starting more pieces in this pass
                        return
                    time.sleep(0.8)
                finished.add(i)
                done[0] += 1
                eta = (time.time() - t0) / done[0] * (total - done[0])
                self.progress(15 + int(80 * done[0] / total),
                              f"Rendering {done[0]}/{total}  |  ETA {fmt_time(eta)}  ({kind.upper()})")

            with ThreadPoolExecutor(max(1, s.workers)) as ex:
                list(ex.map(job, pending))
            if not errs:
                return None
            text = " ".join(errs.values()).lower()
            if kind != "cpu" and sessions > 1 and any(h in text for h in self._GPU_MEMORY_HINTS):
                sessions = max(1, sessions // 2)
                self.log(f"GPU is out of memory with that many parallel encodes - retrying the remaining pieces "
                         f"with {sessions} GPU session(s)...")
                pending = [i for i in pending if i not in finished]
                continue
            return errs[min(errs)]
        return None

    def _concat_mux(self, files, target, audio, out_path):
        lst = self.tmp / "list.txt"
        with open(lst, "w", encoding="utf-8") as f:
            for p in files:
                f.write("file '" + p.replace("\\", "/").replace("'", "'\\''") + "'\n")
        cmd = [self.ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst)]
        if audio:
            af = [f"volume={self.s.volume / 100:.2f}"]
            if self.s.loudnorm:
                af.append("loudnorm=I=-16:TP=-1.5:LRA=11")
            if self.s.fade_out > 0:
                af.append(f"afade=t=out:st={max(0, target - self.s.fade_out):.3f}:d={self.s.fade_out:.2f}")
            cmd += ["-i", audio, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
                    "-b:a", "256k", "-af", ",".join(af)]
        else:
            cmd += ["-map", "0:v:0", "-c:v", "copy", "-an"]
        cmd += ["-t", f"{target:.3f}", "-movflags", "+faststart", out_path]
        rc, _, err = self._run(cmd)
        if rc != 0:
            raise RuntimeError("Final mux failed:\n" + err[-600:])

    # ------------------------------------------------------------------ main entry
    def execute(self, plan_only: bool = False) -> str | None:
        s = self.s
        if not s.videos:
            raise RuntimeError("Add at least one input video.")
        if not s.output:
            raise RuntimeError("Choose where to save the output video.")
        if s.min_clip <= 0 or s.max_clip < s.min_clip:
            raise RuntimeError("Clip settings: Max Clip must be >= Min Clip (> 0).")
        if s.max_shift < s.min_shift:
            raise RuntimeError("Clip settings: Max Shift must be >= Min Shift.")
        out_path = str(Path(s.output).with_suffix(".mp4"))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        seed = random.SystemRandom().randint(1, 2**31 - 1)   # new random edit every run
        rnd, rnd_t = random.Random(seed), random.Random(seed + 1)
        self.tmp = Path(tempfile.mkdtemp(prefix="shepard_", dir=str(Path(out_path).parent)))
        try:
            self.progress(1, "Scanning...")
            srcs = self.scan()
            if s.audio:
                target = self.audio_duration(s.audio)
                if target <= 0:
                    raise RuntimeError("Could not read the audio file.")
            else:
                target = s.target_min * 60
                self.log(f"No audio selected -> silent video, target length {fmt_time(target)}.")
            self.log(f"Target length: {fmt_time(target)}")

            base_fx = [k for k in s.transitions if k in TRANSITIONS and TRANSITIONS[k] != "hardcut"]
            d = max(0.0, s.trans_dur) if base_fx else 0.0                  # no effect anywhere -> no transition pieces
            d = min(d, (s.min_clip - 0.1) / 2)
            if d < 0.05:
                d = 0.0
            if base_fx and d < s.trans_dur:
                self.log(f"Transition duration reduced to {d:.2f}s (clips are too short for longer ones).")
            if not s.transitions:
                self.log("No transitions selected -> clips are joined directly, no effect added.")
            elif not base_fx:
                self.log("Transitions: hard cuts only (clips join directly).")
            else:
                every = max(1, int(s.trans_every))
                self.log("Transitions: " + ", ".join(s.transitions) +
                         (f" - after every {every} clips, the other cuts are plain joins." if every > 1 else " - on every cut."))

            clips = self.plan(srcs, target, d, rnd)
            effects = self._effect_plan(len(clips), rnd_t)
            self.log(f"Planned {len(clips)} clips from {len(srcs)} source(s).")
            csv_path = str(Path(out_path).with_name(Path(out_path).stem + "_plan.csv"))
            if plan_only:
                with open(csv_path, "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["#", "source", "start_sec", "length_sec"])
                    for i, c in enumerate(clips, 1):
                        w.writerow([i, srcs[c.si]["path"], c.ss, c.L])
                self.log(f"Plan saved: {csv_path}")
                self.progress(100, "Plan ready")
                return csv_path

            # output geometry
            ref = srcs[0]
            if s.resolution == RES_CHOICES[0]:
                W, H = ref["w"], ref["h"]
            else:
                h = {"720p": 720, "1080p": 1080, "1440p": 1440, "4K": 2160}[s.resolution]
                big = round(h * 16 / 9)
                W, H = (big, h) if ref["w"] >= ref["h"] else (h, big)
            W, H = W - W % 2, H - H % 2
            fps = float(s.fps) if s.fps != "Original" else min(60.0, round(ref["fps"], 3) or 30.0)
            bar_h = 0
            if s.bars != "None":
                r = float(s.bars.split(":")[0])
                bar_h = int((H - W / r) / 2)
                bar_h -= bar_h % 2
                bar_h = max(0, bar_h)
            self.log(f"Output: {W}x{H} @ {fps:g} fps" + (f", cinematic bars {bar_h}px" if bar_h else ""))

            kind = self.pick_encoder()
            self.log("Encoder: " + self.encoder_label(kind))
            self.log(f"CPU workers: {s.workers}" + (f", GPU sessions: {s.gpu_sessions}" if kind != "cpu" else ""))

            files = self.render_ladder(kind, lambda k: self._make_jobs(k, srcs, clips, d, effects, W, H, fps, bar_h))

            self.progress(96, "Joining clips + audio...")
            self._concat_mux(files, target, s.audio, out_path)
            self.progress(100, "Done")
            self.log(f"DONE -> {out_path}")
            return out_path
        finally:
            if self.tmp and not s.keep_temp:
                shutil.rmtree(self.tmp, ignore_errors=True)
