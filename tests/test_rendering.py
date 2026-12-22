"""End-to-end renders on the CPU with tiny generated media (skipped when ffmpeg is not installed)."""
import subprocess

import pytest
from conftest import needs_ffmpeg

from broll_engine import EFFECTS, FITS, BrollEngine, BrollSettings
from shepard_engine import Engine, Settings

pytestmark = [needs_ffmpeg, pytest.mark.ffmpeg]


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def frames(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries", "stream=nb_read_frames",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    return int(r.stdout.strip())


def test_clip_remix_renders_a_video_as_long_as_the_audio(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=40", "-pix_fmt", "yuv420p", str(tmp_path / "a.mp4"))
    ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=8", str(tmp_path / "voice.mp3"))
    s = Settings(videos=[str(tmp_path / "a.mp4")], audio=str(tmp_path / "voice.mp3"), output=str(tmp_path / "out.mp4"), gpu="CPU only",
                 workers=2, min_clip=2, max_clip=3, min_shift=0.01, max_shift=0.03, transitions=["Fade"], trans_dur=0.4,
                 quality="Fast", open_when_done=False)
    out = Engine(s, log=lambda m: None).execute()
    assert abs(duration(out) - 8) < 0.5


def test_broll_places_every_clip_and_the_length_is_frame_exact(tmp_path):
    from PIL import Image  # only needed for this test
    img, vid = tmp_path / "img", tmp_path / "vid"
    img.mkdir()
    vid.mkdir()
    for n, col in ((1, (220, 40, 40)), (2, (40, 180, 60))):
        Image.new("RGB", (640, 360), col).save(img / f"{n}_20261009183852.png")
    ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=640x360:r=30:d=3", "-pix_fmt", "yuv420p", str(vid / "V-01.mp4"))
    tl = ('00:00 IMAGE I-01 “a” hard cut 00:03 IMAGE I-02 “b” dissolve 00:06 VIDEO V-01 “c” dissolve')
    b = BrollSettings(timeline=tl, images=[str(img)], videos=[str(vid)], output=str(tmp_path / "broll.mp4"), resolution="720p (1280x720)",
                      gpu="CPU only", workers=2, quality="Fast", end_hold=3, image_effect=EFFECTS[9], image_fit=FITS[3],
                      trans_dur=0.4, open_when_done=False)
    out = BrollEngine(b, log=lambda m: None).execute()
    assert frames(out) == 9 * 30
