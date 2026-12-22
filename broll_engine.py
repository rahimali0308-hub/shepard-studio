"""
B-Roll engine
-------------
Turns   script + Master Edit Timeline + numbered image / video folders   into one b-roll video track.

  1. parse_timeline()   reads the pasted timeline (Est. start | Layer | ID | Anchor line | Transition)
  2. plan               places every IMAGE / VIDEO on the screen (timeline times, or re-timed from the script)
  3. render             every piece (clip body, transition, gap) is encoded in parallel (GPU encode, CPU filters)
  4. mux                pieces are joined losslessly, optional voiceover is added

HOST rows are ignored: they become gaps (black / green / removed) so you can drop your host footage on top.
"""
from __future__ import annotations

import csv
import random
import re
import shutil
import tempfile
from dataclasses import dataclass, field, fields, asdict
from pathlib import Path

from shepard_engine import (CUSTOM_XFADE, RGB_TRANSITIONS, TRANSITIONS, VIDEO_EXT, Engine, Settings, fmt_time)

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".jfif"}

EFFECTS = ["None (static)", "Slow Zoom In", "Slow Zoom Out", "Pan Left", "Pan Right", "Pan Up", "Pan Down",
           "Alternate Zoom In / Out", "Random Mix",
           "Gentle Zoom In (constant speed)", "Gentle Zoom Out (constant speed)"]     # last two: measured from the reference video
CONCRETE_EFFECTS = [EFFECTS[9], EFFECTS[10], EFFECTS[1], EFFECTS[2], EFFECTS[3], EFFECTS[4], EFFECTS[5], EFFECTS[6],
                    EFFECTS[0]]                                                          # list order = rotation order
EFFECT_MODES = ["One effect for all images", "Rotate several effects"]
FIT_MODES = ["One fit for all images", "Rotate several fits", "Random fit for each image"]
ROTATE_ORDERS = ["In list order", "Random (no immediate repeat)"]
FITS = ["Fill frame (crop)", "Fit + blurred background", "Fit + black bars", "Photo on dotted white paper"]
TIMING = ["Master timeline (Est. start)", "Re-time from script + voiceover", "Fixed hold (ignore times)"]
TRANS_MODES = ["From master timeline", "One transition for all cuts", "None (hard cuts)"]
GAPS = ["Black", "Green screen", "Remove gaps (shift up)"]
SHORT_VIDEO = ["Freeze last frame", "Loop", "Slow down to fit"]
RESOLUTIONS = {"1080p (1920x1080)": (1920, 1080), "720p (1280x720)": (1280, 720), "1440p (2560x1440)": (2560, 1440),
               "4K (3840x2160)": (3840, 2160), "Vertical 1080x1920 (Shorts)": (1080, 1920)}
FPS_OPTIONS = ["30", "24", "25", "60"]
GPU_CHOICES = ["Auto (Recommended)", "NVIDIA (NVENC)", "Intel (QuickSync)", "AMD (AMF)", "CPU only"]
QUALITY_CHOICES = ["Fast", "Balanced", "High"]
FALLBACK_TRANSITIONS = [k for k in TRANSITIONS if k != "Hard Cut"]


@dataclass
class BrollSettings:
    script: str = ""
    timeline: str = ""
    images: list = field(default_factory=list)      # folders and / or files
    videos: list = field(default_factory=list)      # folders and / or files
    audio: str = ""
    output: str = ""
    # timing
    timing: str = TIMING[0]
    wpm: int = 150
    fixed_hold: float = 4.0
    end_hold: float = 5.0
    total_len: float = 0.0
    lead_in: float = 0.0                # show every image / video this many seconds BEFORE its anchor line / Est. start
    gap_fill: str = GAPS[0]
    short_video: str = SHORT_VIDEO[0]
    # transitions
    trans_mode: str = TRANS_MODES[0]
    trans_name: str = "Dissolve"
    trans_dur: float = 0.5
    # image effects
    image_effect: str = EFFECTS[9]
    effect_strength: float = 12.0
    gentle_rate: float = 0.92           # Gentle Zoom speed in % per second (the reference video: ~0.9 %/s)
    effect_mode: str = EFFECT_MODES[0]
    effect_pool: list = field(default_factory=lambda: [EFFECTS[9], EFFECTS[10], EFFECTS[3], EFFECTS[4]])
    rotate_min: int = 2                 # the effect changes after this many images ...
    rotate_max: int = 3                 # ... up to this many (random in between)
    rotate_order: str = ROTATE_ORDERS[0]
    image_fit: str = FITS[0]
    paper_photo_size: float = 76.0       # 'Photo on dotted white paper': picture size as % of the frame
    fit_mode: str = FIT_MODES[0]
    fit_pool: list = field(default_factory=lambda: [FITS[0], FITS[1], FITS[3]])
    fit_rot_min: int = 2
    fit_rot_max: int = 3
    fit_order: str = ROTATE_ORDERS[0]
    video_fit: str = FITS[0]            # videos never use the picture fit: they just fill the frame (or sit in black bars)
    # output
    resolution: str = "1080p (1920x1080)"
    fps: str = "30"
    quality: str = "Balanced"
    gpu: str = GPU_CHOICES[0]
    workers: int = 6
    gpu_sessions: int = 3
    keep_temp: bool = False
    open_when_done: bool = True

    @staticmethod
    def from_dict(d: dict) -> "BrollSettings":
        d = dict(d)
        for old, new in (("images_dir", "images"), ("videos_dir", "videos")):      # settings saved by an older version
            if d.get(old) and not d.get(new):
                d[new] = [d[old]]
        names = {f.name for f in fields(BrollSettings)}
        return BrollSettings(**{k: v for k, v in d.items() if k in names})

    def to_dict(self) -> dict:
        return asdict(self)


# ====================================================================================== timeline parsing
@dataclass
class Row:
    start: float
    layer: str          # HOST | IMAGE | VIDEO
    id: str             # I-01 / V-01 / n/a
    anchor: str
    trans: str          # raw text of the Transition column


_ROW_START = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?(?![\d:])\s+(HOST|IMAGE|IMG|PHOTO|VIDEO|CLIP|B-?ROLL)\b",
                        re.I)
_OPEN, _CLOSE = "“\"‘'„«", "”\"’'»"


def clean_timeline(text: str) -> str:
    t = text.replace("\u00a0", " ").replace("\u200b", "")
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\b([IiVv]) ?- ?(\d+)\b", lambda m: f"{m.group(1).upper()}-{m.group(2)}", t)   # "V- 01" -> "V-01"
    return t


def parse_timeline(text: str) -> list[Row]:
    t = clean_timeline(text)
    ms = list(_ROW_START.finditer(t))
    rows: list[Row] = []
    for i, m in enumerate(ms):
        h, mi, sec = int(m.group(1)), int(m.group(2)), m.group(3)
        start = h * 3600 + mi * 60 + int(sec) if sec is not None else h * 60 + mi
        layer_raw = m.group(4).upper()
        layer = "HOST" if layer_raw == "HOST" else ("VIDEO" if layer_raw in ("VIDEO", "CLIP") else "IMAGE")
        if layer_raw.replace("-", "") == "BROLL":
            layer = "IMAGE"
        seg = t[m.end(): ms[i + 1].start() if i + 1 < len(ms) else len(t)].strip()
        idm = re.match(r"(n/?a|[IV]-\d+|\d+)\b", seg, re.I)
        rid = "n/a"
        if idm:
            rid, seg = idm.group(1), seg[idm.end():].strip()
        if layer != "HOST":
            n = re.search(r"\d+", rid)
            rid = f"{'V' if layer == 'VIDEO' else 'I'}-{int(n.group()):02d}" if n else "n/a"
        else:
            rid = "n/a"
        anchor, trans = seg, ""
        if seg and seg[0] in _OPEN:
            last = max((seg.rfind(c) for c in _CLOSE), default=-1)
            if last > 0:
                anchor, trans = seg[1:last], seg[last + 1:].strip()
        else:
            tm = re.search(r"\b(start|hard ?cut|cut|dissolve|cross ?dissolve|fade[\w ]*|dip to \w+|flash[\w ]*|"
                           r"hot ?flash|wipe[\w ]*|slide[\w ]*|circle[\w ]*|radial|pixel\w*|none)\s*$", seg, re.I)
            if tm:
                anchor, trans = seg[:tm.start()].strip(" \"“”'"), tm.group(1)
        rows.append(Row(float(start), layer, rid, anchor.strip(), trans.strip()))
    return rows


def map_transition(raw: str) -> str | None:
    """Text of the Transition column -> name of one of our transitions, 'Hard Cut', or None (= unknown)."""
    r = raw.lower().strip()
    if not r or "start" in r or "hard" in r or r in ("cut", "none", "-", "—"):
        return "Hard Cut"
    if "flash" in r:
        return "Hot Flash"
    if "dissolve" in r or "cross" in r:
        return "Dissolve"
    if "fade" in r or "dip" in r:
        return "Fade to White" if "white" in r else ("Fade to Black" if ("black" in r or "dip" in r) else "Fade")
    for word, names in (("wipe", ("Wipe Left", "Wipe Right", "Wipe Up", "Wipe Down")),
                        ("slide", ("Slide Left", "Slide Right", "Slide Up", "Slide Down"))):
        if word in r:
            for n in names:
                if n.split()[1].lower() in r:
                    return n
            return names[0]
    if "circle" in r:
        return "Circle Close" if "close" in r else "Circle Open"
    if "radial" in r:
        return "Radial"
    if "pixel" in r:
        return "Pixelize"
    return None


def words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", s.lower().replace("’", "'").replace("‘", "'"))


def locate_anchors(script_words: list[str], rows: list[Row]) -> list[int | None]:
    """Word index in the script where each anchor line starts (searched in order)."""
    out, cur = [], 0
    for r in rows:
        a = words(r.anchor)
        pos = None
        for k in (min(6, len(a)), min(4, len(a)), min(3, len(a))):
            if k < 2 and len(a) >= 2:
                continue
            if not a:
                break
            for i in range(cur, len(script_words) - k + 1):
                if script_words[i:i + k] == a[:k]:
                    pos = i
                    break
            if pos is not None:
                break
        out.append(pos)
        if pos is not None:
            cur = pos + 1
    return out


def media_number(stem: str) -> int | None:
    """Number of a media file from its name.
        1.png  01.jpg  I-03.webp  V_02.mp4  scene 3.jpg  IMG_0042.jpg      -> 1, 1, 3, 2, 3, 42
        54_20261009183852.png  (number first, then a timestamp)             -> 54   (the part after _ is ignored)
        20261009183852_54.png  (timestamp first)                            -> 54   (long numbers are never the ID)"""
    m = re.match(r"\s*[iv]\s*[-_ ]?\s*0*(\d+)(?!\d)", stem, re.I)          # I-01 / V_02 written at the start
    if m:
        return int(m.group(1))
    short = [g for g in re.findall(r"\d+", stem) if len(g) <= 6]
    return int(short[0]) if short else None


def scan_media(sources: list[str], ignored: list | None = None):
    """number -> file, for images and for videos. `sources` may mix folders (searched inside, sub-folders too) and files."""
    images: dict[int, str] = {}
    videos: dict[int, str] = {}
    dup: list[str] = []
    seen: set[str] = set()
    for src in sources:
        if not src:
            continue
        p = Path(src)
        files = sorted(p.rglob("*")) if p.is_dir() else ([p] if p.is_file() else [])
        for f in files:
            ext = f.suffix.lower()
            if ext not in IMAGE_EXT and ext not in VIDEO_EXT or str(f) in seen:
                continue
            seen.add(str(f))
            num = media_number(f.stem)
            if num is None:
                if ignored is not None:
                    ignored.append(f.name)
                continue
            target = images if ext in IMAGE_EXT else videos
            if num in target:
                dup.append(f"{f.name} (number {num} already used by {Path(target[num]).name})")
            else:
                target[num] = str(f)
    return images, videos, dup


# ====================================================================================== plan objects
@dataclass
class Slot:
    kind: str                 # image | video | gap
    id: str
    path: str
    start: float
    end: float
    row: int = -1
    anchor: str = ""
    trans_in: str = ""        # transition from the previous slot ("" / "Hard Cut" / name)
    effect: str = ""
    note: str = ""
    vdur: float = 0.0         # real duration of a video file
    fit: str = ""             # picture fit of this image (empty = the single fit from the settings)

    @property
    def dur(self) -> float:
        return self.end - self.start


class BrollEngine(Engine):
    def __init__(self, b: BrollSettings, log=print, progress=lambda p, m="": None):
        super().__init__(Settings(gpu=b.gpu, quality=b.quality, workers=b.workers, gpu_sessions=b.gpu_sessions,
                                  keep_temp=b.keep_temp, fade_out=0.0, volume=100), log, progress)
        self.b = b
        self.warnings: list[str] = []

    def warn(self, msg):
        self.warnings.append(msg)
        self.log("! " + msg)

    # ------------------------------------------------------------------ planning
    def build_plan(self, probe_videos: bool = True) -> tuple[list[Slot], float]:
        b = self.b
        self.warnings = []
        ignored: list[str] = []
        images, videos, dup = scan_media(list(b.images) + list(b.videos), ignored)
        for d in dup:
            self.warn("Duplicate number: " + d)
        if ignored:
            self.warn(f"{len(ignored)} file(s) ignored - no number in the name: " + ", ".join(ignored[:6])
                      + (" ..." if len(ignored) > 6 else ""))
        rows = parse_timeline(b.timeline) if b.timeline.strip() else []
        if b.timeline.strip() and not rows:
            raise RuntimeError("Could not read any rows from the Master Edit Timeline. Each row needs: "
                               "time, layer (HOST/IMAGE/VIDEO), ID, anchor line, transition.")
        if not rows:                                           # no timeline: numeric order, fixed hold
            self.log("No timeline pasted -> using the numbered files in order with a fixed hold.")
            rows = [Row(0, "IMAGE", f"I-{n:02d}", "", "") for n in sorted(images)] + \
                   [Row(0, "VIDEO", f"V-{n:02d}", "", "") for n in sorted(videos)]
            mode = TIMING[2]
        else:
            mode = b.timing
        if not rows:
            raise RuntimeError("Nothing to place: add the images / videos folders and the timeline.")

        audio_dur = self.audio_duration(b.audio) if b.audio else 0.0
        starts = [r.start for r in rows]

        # ---- script understanding: where does each anchor line sit in the script?
        sw = words(b.script)
        hits = locate_anchors(sw, rows) if sw else [None] * len(rows)
        if sw and b.timeline.strip():
            lost = [r for r, h in zip(rows, hits) if h is None and r.anchor]
            for r in lost:
                self.warn(f"Anchor line not found in the script ({fmt_time(r.start)} {r.id}): \"{r.anchor[:60]}\"")
        if mode == TIMING[1]:
            if not sw:
                self.warn("Re-time needs the script - using the timeline times instead.")
            else:
                spw = audio_dur / len(sw) if audio_dur else 60.0 / max(60, b.wpm)
                self.log(f"Re-timing from the script: {len(sw)} words, {spw:.2f}s per word"
                         + (" (from the voiceover length)." if audio_dur else f" ({b.wpm} words per minute)."))
                est, matched = list(starts), [i for i, h in enumerate(hits) if h is not None]
                for i in matched:
                    starts[i] = hits[i] * spw
                for i in range(len(rows)):                      # anchors that were not found: place them between their neighbours
                    if hits[i] is not None:
                        continue
                    pv = max((m for m in matched if m < i), default=None)
                    nx = min((m for m in matched if m > i), default=None)
                    if pv is not None and nx is not None and est[nx] > est[pv]:
                        starts[i] = starts[pv] + (est[i] - est[pv]) / (est[nx] - est[pv]) * (starts[nx] - starts[pv])
                    elif pv is not None:
                        starts[i] = starts[pv] + (est[i] - est[pv])
                    elif nx is not None:
                        starts[i] = max(0.0, starts[nx] - (est[nx] - est[i]))
        # lead-in: every image / video comes a little earlier than its anchor line (HOST rows keep their time)
        if b.lead_in > 0 and mode != TIMING[2]:
            for i, r in enumerate(rows):
                if r.layer != "HOST" and starts[i] > 0.02:
                    floor = starts[i - 1] + 0.1 if i > 0 else 0.0
                    starts[i] = max(floor, starts[i] - b.lead_in)
        # keep time moving forward
        for i in range(1, len(starts)):
            if starts[i] < starts[i - 1] + 0.05:
                starts[i] = starts[i - 1] + 0.05

        slots: list[Slot] = []

        # which file belongs to which row?  1) the number in the ID = the number in the file name
        #                                   2) if the numbers do not match at all, fall back to the ORDER (1st row = lowest number)
        assigned: dict[int, str] = {}
        for layer, table, label in (("IMAGE", images, "image"), ("VIDEO", videos, "video")):
            idxs = [i for i, r in enumerate(rows) if r.layer == layer]
            used = set()
            for i in idxs:
                m = re.search(r"\d+", rows[i].id)
                if m and int(m.group()) in table:
                    assigned[i] = table[int(m.group())]
                    used.add(int(m.group()))
            missing = [i for i in idxs if i not in assigned]
            spare = [n for n in sorted(table) if n not in used]
            if missing and spare and (len(spare) == len(missing) or not used):
                take = spare[:len(missing)]
                for i, n in zip(missing, take):
                    assigned[i] = table[n]
                self.warn(f"The numbers of your {label} files do not match the {layer[0]}-xx IDs of the timeline - "
                          f"matched {len(take)} {label}(s) by ORDER instead (check the plan).")

        def lookup(r: Row):
            return assigned.get(rows.index(r))

        if mode == TIMING[2]:                                   # fixed hold, sequential, HOST ignored
            t = 0.0
            for i, r in enumerate(rows):
                if r.layer == "HOST":
                    continue
                path = lookup(r)
                if not path:
                    self.warn(f"File for {r.id} not found - skipped.")
                    continue
                vd = 0.0
                if r.layer == "VIDEO":
                    info = self.probe(path) if probe_videos else None
                    vd = info["dur"] if info else b.fixed_hold
                dur = b.fixed_hold if r.layer == "IMAGE" else vd
                slots.append(Slot("image" if r.layer == "IMAGE" else "video", r.id, path, t, t + dur, i, r.anchor,
                                  r.trans, vdur=vd))
                t += dur
            total = t
        else:
            if audio_dur > 0:
                total = audio_dur
            elif b.total_len > 0:
                total = b.total_len
            else:
                total = starts[-1] + b.end_hold
            if total <= starts[-1] + 0.2:
                total = starts[-1] + max(1.0, b.end_hold)
                self.warn("The voiceover / total length ends before the last timeline row - extended the end.")
            if starts[0] > 0.02:
                slots.append(Slot("gap", "n/a", "", 0.0, starts[0], -1, "", "", note="before first row"))
            for i, r in enumerate(rows):
                s0, s1 = starts[i], (starts[i + 1] if i + 1 < len(rows) else total)
                if r.layer == "HOST":
                    slots.append(Slot("gap", "n/a", "", s0, s1, i, r.anchor, "", note="HOST"))
                    continue
                path = lookup(r)
                if not path:
                    self.warn(f"File for {r.id} ({fmt_time(s0)}) not found - left as a gap.")
                    slots.append(Slot("gap", r.id, "", s0, s1, i, r.anchor, "", note="MISSING " + r.id))
                    continue
                vd = 0.0
                if r.layer == "VIDEO":
                    info = self.probe(path) if probe_videos else None
                    vd = info["dur"] if info else 0.0
                slots.append(Slot("image" if r.layer == "IMAGE" else "video", r.id, path, s0, s1, i, r.anchor,
                                  r.trans, vdur=vd))

        if b.gap_fill == GAPS[2] and mode != TIMING[2]:         # remove gaps: shift everything up
            t = 0.0
            kept = []
            for sl in slots:
                if sl.kind == "gap":
                    continue
                d = sl.dur
                sl.start, sl.end = t, t + d
                t += d
                kept.append(sl)
            slots, total = kept, t

        # ---- transitions between neighbouring clips
        raw = {id(sl): sl.trans_in for sl in slots}              # transition text of each row, as pasted
        for sl in slots:
            sl.trans_in = ""
        for i in range(1, len(slots)):
            a, c = slots[i - 1], slots[i]
            if a.kind == "gap" or c.kind == "gap":
                continue
            if b.trans_mode == TRANS_MODES[2]:
                name = "Hard Cut"
            elif b.trans_mode == TRANS_MODES[1]:
                name = b.trans_name
            else:
                name = map_transition(raw[id(c)])
                if name is None:
                    name = b.trans_name
                    self.warn(f"Unknown transition \"{raw[id(c)]}\" at {fmt_time(c.start)} - used {b.trans_name}.")
            c.trans_in = name

        # ---- effects for images
        rnd = random.Random()
        n_img = 0
        pool = EFFECTS[1:7]
        rot = [e for e in CONCRETE_EFFECTS if e in b.effect_pool] if b.effect_mode == EFFECT_MODES[1] else []
        if b.effect_mode == EFFECT_MODES[1] and not rot:
            self.warn("'Rotate several effects' is on but no effect is ticked - using the single effect instead.")
        cur, left, ri = None, 0, -1
        lo, hi = sorted((max(1, int(b.rotate_min)), max(1, int(b.rotate_max))))
        for sl in slots:
            if sl.kind != "image":
                continue
            if rot:                                             # a new effect after every 2-3 images (or whatever is set)
                if left <= 0:
                    if b.rotate_order == ROTATE_ORDERS[0]:
                        ri = (ri + 1) % len(rot)
                        cur = rot[ri]
                    else:
                        cur = rnd.choice([x for x in rot if x != cur] or rot)
                    left = rnd.randint(lo, hi)
                sl.effect = cur
                left -= 1
                n_img += 1
                continue
            e = b.image_effect
            if e == EFFECTS[7]:
                e = EFFECTS[1] if n_img % 2 == 0 else EFFECTS[2]
            elif e == EFFECTS[8]:
                e = rnd.choice(pool)
            sl.effect = e
            n_img += 1
        # ---- picture fit per image: one for all / rotate every N images / random for each image
        fits = [f for f in FITS if f in b.fit_pool]
        if b.fit_mode != FIT_MODES[0] and not fits:
            self.warn("Picture fit rotation is on but no fit is ticked - using the single fit instead.")
        if b.fit_mode != FIT_MODES[0] and fits:
            fcur, fleft, fi = None, 0, -1
            flo, fhi = sorted((max(1, int(b.fit_rot_min)), max(1, int(b.fit_rot_max))))
            for sl in slots:
                if sl.kind != "image":
                    continue
                if b.fit_mode == FIT_MODES[2]:
                    fcur = rnd.choice([x for x in fits if x != fcur] or fits)
                else:
                    if fleft <= 0:
                        if b.fit_order == ROTATE_ORDERS[0]:
                            fi = (fi + 1) % len(fits)
                            fcur = fits[fi]
                        else:
                            fcur = rnd.choice([x for x in fits if x != fcur] or fits)
                        fleft = rnd.randint(flo, fhi)
                    fleft -= 1
                sl.fit = fcur
        else:
            for sl in slots:
                if sl.kind == "image":
                    sl.fit = b.image_fit
        for sl in slots:
            if sl.kind != "gap" and sl.dur < 0.5:
                self.warn(f"{sl.id} at {fmt_time(sl.start)} stays only {sl.dur:.2f}s on screen - check its time / anchor line.")
        return slots, total

    def plan_rows(self, slots: list[Slot]):
        out = []
        for sl in slots:
            out.append((fmt_time(sl.start), fmt_time(sl.end), f"{sl.dur:.1f}s",
                        {"image": "IMAGE", "video": "VIDEO", "gap": "HOST/GAP"}[sl.kind], sl.id,
                        Path(sl.path).name if sl.path else (sl.note or "-"), sl.effect or "-", (sl.fit or self.b.image_fit) if sl.kind == "image" else (self.b.video_fit if sl.kind == "video" else "-"),
                        sl.trans_in if sl.trans_in else "-"))
        return out

    # ------------------------------------------------------------------ rendering
    def _fit(self, inl, outl, tag, bw, bh, pre="", mode=None) -> str:
        p = (pre + ",") if pre else ""
        mode = mode or self.b.image_fit
        if mode == FITS[0]:
            return f"{inl}{p}scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh}{outl}"
        if mode == FITS[2]:
            return (f"{inl}{p}scale={bw}:{bh}:force_original_aspect_ratio=decrease,"
                    f"pad={bw}:{bh}:(ow-iw)/2:(oh-ih)/2:black{outl}")
        if mode == FITS[3]:                                     # white page with a fine grey dot grid (measured from the reference video)
            W0, H0 = self._pat
            k = H0 / 720.0
            P, R, A = 6.6 * k, 1.55 * k, 64
            fw = max(16, int(bw * self.b.paper_photo_size / 100.0) // 2 * 2)
            fh = max(16, int(bh * self.b.paper_photo_size / 100.0) // 2 * 2)
            dots = (f"nullsrc=s={W0}x{H0}:r=1:d=1,format=gray,"
                    f"geq=lum='255-{A}*max(0,1-hypot(mod(X,{P:.3f})-{P / 2:.3f},mod(Y,{P:.3f})-{P / 2:.3f})/{R:.3f})',"
                    f"format=rgb24,loop=loop=-1:size=1,scale={bw}:{bh}")
            return (f"{inl}{p}scale={fw}:{fh}:force_original_aspect_ratio=decrease[q{tag}];{dots}[k{tag}];"
                    f"[k{tag}][q{tag}]overlay=(W-w)/2:(H-h)/2:shortest=1{outl}")
        sw, sh = max(16, bw // 8 // 2 * 2), max(16, bh // 8 // 2 * 2)
        return (f"{inl}{p}split[s{tag}a][s{tag}b];"
                f"[s{tag}a]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},boxblur=6:2,"
                f"scale={bw}:{bh}[g{tag}];"
                f"[s{tag}b]scale={bw}:{bh}:force_original_aspect_ratio=decrease[h{tag}];"
                f"[g{tag}][h{tag}]overlay=(W-w)/2:(H-h)/2{outl}")

    def _source(self, sl: Slot, u0: float, ext: float, idx: int, W, H, F):
        """Input args + filter graph (label [o<idx>]) that produce the frames of `sl` from item-time u0 on."""
        tag = str(idx)
        self._pat = (W, H)                                      # output size (the dotted paper is drawn at this size)
        need = ext + 2.0
        if sl.kind == "image":
            if sl.effect in ("", EFFECTS[0]):
                inp = ["-loop", "1", "-framerate", str(F), "-t", f"{need:.3f}", "-i", sl.path]
                g = self._fit(f"[{idx}:v]", f"[f{tag}]", tag, W, H, mode=sl.fit or None)
                g += f";[f{tag}]fps={F},setsar=1,format=yuv420p[o{tag}]"
                return inp, g
            ss = 3 if H <= 1080 and W <= 1920 else 2
            z = self.b.effect_strength / 100.0
            off, tot = round(u0 * F), max(1, round(ext * F))
            p = f"((on+{off})/{tot})"
            zx, zy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
            e = sl.effect
            if e == EFFECTS[1]:
                zz = f"1+{z}*{p}"
            elif e == EFFECTS[2]:
                zz = f"1+{z}*(1-{p})"
            elif e == EFFECTS[9]:                               # constant speed, always from the centre
                zz = f"1+{self.b.gentle_rate / 100.0}*((on+{off})/{F})"
            elif e == EFFECTS[10]:
                zz = f"max(1,1+{self.b.gentle_rate / 100.0}*({ext:.3f}-((on+{off})/{F})))"
            else:
                zz = f"1+{z}"
                if e == EFFECTS[3]:
                    zx = f"(iw-iw/zoom)*(1-{p})"
                elif e == EFFECTS[4]:
                    zx = f"(iw-iw/zoom)*{p}"
                elif e == EFFECTS[5]:
                    zy = f"(ih-ih/zoom)*(1-{p})"
                elif e == EFFECTS[6]:
                    zy = f"(ih-ih/zoom)*{p}"
            nf = int(need * F) + 3
            g = self._fit(f"[{idx}:v]", f"[f{tag}]", tag, W * ss, H * ss, mode=sl.fit or None)
            g += (f";[f{tag}]zoompan=z='{zz}':x='{zx}':y='{zy}':d={nf}:s={W}x{H}:fps={F},"
                  f"setsar=1,format=yuv420p[o{tag}]")
            return ["-i", sl.path], g
        # ---- video
        vd = sl.vdur or 0.0
        mode = self.b.short_video
        pre = f"fps={F}"
        if vd <= 0 or vd >= ext:
            inp = ["-ss", f"{u0:.3f}", "-t", f"{need:.3f}", "-i", sl.path]
        elif mode == SHORT_VIDEO[1]:
            inp = ["-stream_loop", "-1", "-ss", f"{u0 % vd:.3f}", "-t", f"{need:.3f}", "-i", sl.path]
        elif mode == SHORT_VIDEO[2]:
            factor = ext / vd
            inp = ["-ss", f"{u0 / factor:.3f}", "-t", f"{need / factor:.3f}", "-i", sl.path]
            pre = f"setpts=PTS*{factor:.5f},fps={F}"
        else:                                                   # freeze the last frame
            inp = ["-ss", f"{min(u0, max(0.0, vd - 0.25)):.3f}", "-t", f"{need:.3f}", "-i", sl.path]
            pre = f"fps={F},tpad=stop_mode=clone:stop_duration=600"
        g = self._fit(f"[{idx}:v]", f"[f{tag}]", tag, W, H, pre, mode=self.b.video_fit if self.b.video_fit in (FITS[0], FITS[2]) else FITS[0]) + f";[f{tag}]setsar=1,format=yuv420p[o{tag}]"
        return inp, g

    def preview_frames(self, effect: str, image_path: str, seconds: float = 3.0, fps: int = 20, W: int = 640, H: int = 360,
                       fit: str = ""):
        """PNG frames (bytes) of `effect` applied to `image_path` - the same code path as the real render."""
        tmp = Path(tempfile.mkdtemp(prefix="shepard_fxprev_"))
        try:
            if not image_path:                                  # no image chosen: a built-in test picture
                image_path = str(tmp / "sample.png")
                self._run([self.ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1600x900:d=1",
                           "-frames:v", "1", image_path])
            sl = Slot("image", "P", image_path, 0.0, seconds, effect=effect, fit=fit)
            inp, g = self._source(sl, 0.0, seconds, 0, W, H, fps)
            n = max(2, int(seconds * fps))
            rc, _, err = self._run([self.ff, "-y", "-hide_banner", "-loglevel", "error"] + inp +
                                   ["-filter_complex", g, "-map", "[o0]", "-frames:v", str(n), str(tmp / "f%04d.png")])
            if rc != 0:
                raise RuntimeError(err.strip()[-300:] or "preview failed")
            return [f.read_bytes() for f in sorted(tmp.glob("f*.png"))]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _make_jobs(self, kind, slots: list[Slot], W, H, F):
        enc = self.enc_args(kind, F, (W, H))
        base = [self.ff, "-y", "-hide_banner", "-loglevel", "error"]
        fr = lambda t: int(round(t * F))                        # noqa: E731  (exact frame index on the timeline)
        n = len(slots)
        dd = [0.0] * n                                          # dd[i] = transition length between slot i-1 and i
        for i in range(1, n):
            c = slots[i]
            if c.trans_in and c.trans_in != "Hard Cut" and slots[i - 1].kind != "gap" and c.kind != "gap":
                dd[i] = min(self.b.trans_dur, slots[i - 1].dur * 0.9, c.dur * 0.9)
                if dd[i] < 0.08:
                    dd[i] = 0.0
        P = [dd[i] / 2 for i in range(n)]
        Q = [(dd[i + 1] / 2 if i + 1 < n else 0.0) for i in range(n)]
        files, cmds = [], []

        def out_path():
            return str(self.tmp / f"p{len(files):05d}.ts")

        for i, sl in enumerate(slots):
            if sl.kind == "gap":
                t0, t1 = sl.start, sl.end
                N = fr(t1) - fr(t0)
                if N > 0:
                    col = "0x00ff00" if self.b.gap_fill == GAPS[1] else "black"
                    o = out_path()
                    cmds.append(base + ["-f", "lavfi", "-i", f"color=c={col}:s={W}x{H}:r={F}", "-vf", "format=yuv420p"]
                                + enc + ["-frames:v", str(N), "-f", "mpegts", o])
                    files.append(o)
            else:
                ext = sl.dur + P[i] + Q[i]
                t0, t1 = sl.start + P[i], sl.end - Q[i]
                N = fr(t1) - fr(t0)
                if N > 0:
                    inp, g = self._source(sl, 2 * P[i], ext, 0, W, H, F)
                    o = out_path()
                    cmds.append(base + inp + ["-filter_complex", g, "-map", "[o0]", "-an"] + enc +
                                ["-frames:v", str(N), "-f", "mpegts", o])
                    files.append(o)
            if i + 1 < n and dd[i + 1]:                          # transition piece centred on the cut
                d, nx = dd[i + 1], slots[i + 1]
                t0, t1 = sl.end - d / 2, sl.end + d / 2
                N = fr(t1) - fr(t0)
                if N > 0:
                    extA, extB = sl.dur + P[i] + Q[i], nx.dur + P[i + 1] + Q[i + 1]
                    inA, gA = self._source(sl, t0 - sl.start + P[i], extA, 0, W, H, F)
                    inB, gB = self._source(nx, 0.0, extB, 1, W, H, F)
                    tkey = TRANSITIONS[nx.trans_in]
                    xf = f"transition=custom:expr='{CUSTOM_XFADE[tkey]}'" if tkey in CUSTOM_XFADE else f"transition={tkey}"
                    if tkey in RGB_TRANSITIONS:
                        mid = ("[o0]scale=in_color_matrix=bt709,format=gbrp[c0];[o1]scale=in_color_matrix=bt709,format=gbrp[c1];"
                               f"[c0][c1]xfade={xf}:duration={N / F:.4f}:offset=0,"
                               "scale=out_color_matrix=bt709,format=yuv420p[v]")
                    else:
                        mid = f"[o0][o1]xfade={xf}:duration={N / F:.4f}:offset=0,format=yuv420p[v]"
                    o = out_path()
                    cmds.append(base + inA + inB + ["-filter_complex", f"{gA};{gB};{mid}", "-map", "[v]", "-an"] + enc +
                                ["-frames:v", str(N), "-f", "mpegts", o])
                    files.append(o)
        return files, cmds

    # ------------------------------------------------------------------ main entry
    def execute(self, plan_only: bool = False):
        b = self.b
        if not (b.images or b.videos):
            raise RuntimeError("Add the folders / files with your images and / or videos.")
        if not b.output:
            raise RuntimeError("Choose where to save the output video.")
        out_path = str(Path(b.output).with_suffix(".mp4"))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="shepard_broll_", dir=str(Path(out_path).parent)))
        try:
            self.progress(2, "Reading the timeline...")
            slots, total = self.build_plan(probe_videos=True)
            media = [s for s in slots if s.kind != "gap"]
            self.log(f"Plan: {len(media)} clips on screen, {len(slots) - len(media)} gap(s), length {fmt_time(total)}.")
            if plan_only:
                csv_path = str(Path(out_path).with_name(Path(out_path).stem + "_plan.csv"))
                with open(csv_path, "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["start", "end", "length", "layer", "id", "file", "effect", "fit", "transition_in"])
                    w.writerows(self.plan_rows(slots))
                self.log(f"Plan saved: {csv_path}")
                return csv_path
            W, H = RESOLUTIONS.get(b.resolution, (1920, 1080))
            F = int(b.fps)
            kind = self.pick_encoder()
            self.log(f"Output {W}x{H} @ {F} fps - encoder: " + self.encoder_label(kind))
            files = self.render_ladder(kind, lambda k: self._make_jobs(k, slots, W, H, F))
            self.progress(96, "Joining pieces...")
            self._concat_mux(files, total, b.audio, out_path)
            self.progress(100, "Done")
            self.log(f"DONE -> {out_path}")
            return out_path
        finally:
            if self.tmp and not b.keep_temp:
                shutil.rmtree(self.tmp, ignore_errors=True)
