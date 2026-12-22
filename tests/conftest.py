import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg / ffprobe not installed")


@pytest.fixture
def media(tmp_path):
    """Empty placeholder files are enough for planning tests (nothing is decoded)."""
    img, vid = tmp_path / "images", tmp_path / "videos"
    img.mkdir()
    vid.mkdir()
    for n in (1, 2, 3, 4, 5):
        (img / f"I-{n:02d}.png").write_bytes(b"x")
    for n in (1, 2):
        (vid / f"V-{n:02d}.mp4").write_bytes(b"x")
    return img, vid


TIMELINE = """C. MASTER EDIT TIMELINE
Est.
start	Layer	ID	Anchor line	Transition
00:00	HOST	n/a	“If the lights go out on your street tonight”	start
00:06	IMAGE	I-01	“And the first step costs almost nothing”	hard cut
00:10	HOST	n/a	“I want you to hear this one”	hard cut
00:12	IMAGE	I-02	“Nora Quill waited by the harbour wall”	dissolve
00:17	IMAGE	I-03	“along a coastal road past Linden Bay”	dissolve
00:22	VIDEO	V-
01	“the lamp was lit, but the room stayed dark”	dissolve
00:25	IMAGE	I-04	“Salt spray dried across the glass”	hard cut
00:29	IMAGE	I-05	“sat close to the lamp with their tea”	hard cut
00:33	VIDEO	V-02	“She laid her palm flat on the glass”	hard cut"""

SCRIPT = ("If the lights go out on your street tonight, I want you to hear this. And the first step costs almost nothing. "
          "I want you to hear this one. Nora Quill waited by the harbour wall along a coastal road past Linden Bay. "
          "the lamp was lit, but the room stayed dark. Salt spray dried across the glass. "
          "sat close to the lamp with their tea. She laid her palm flat on the glass.")
