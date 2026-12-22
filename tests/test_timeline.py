import pytest
from conftest import TIMELINE

from broll_engine import locate_anchors, map_transition, media_number, parse_timeline, scan_media, words


def test_parses_the_master_edit_timeline_table():
    rows = parse_timeline(TIMELINE)
    assert [(r.start, r.layer, r.id) for r in rows] == [
        (0, "HOST", "n/a"), (6, "IMAGE", "I-01"), (10, "HOST", "n/a"), (12, "IMAGE", "I-02"), (17, "IMAGE", "I-03"),
        (22, "VIDEO", "V-01"), (25, "IMAGE", "I-04"), (29, "IMAGE", "I-05"), (33, "VIDEO", "V-02")]
    assert rows[3].anchor == "Nora Quill waited by the harbour wall"
    assert rows[3].trans == "dissolve"


def test_parses_a_single_paragraph_without_quotes():
    rows = parse_timeline("00:00 HOST n/a If the lights go out start 00:06 IMAGE I-01 And the first step hard cut 1:02:03 VIDEO V-03 x dissolve")
    assert [(r.start, r.layer, r.id, r.trans) for r in rows] == [
        (0, "HOST", "n/a", "start"), (6, "IMAGE", "I-01", "hard cut"), (3723, "VIDEO", "V-03", "dissolve")]


@pytest.mark.parametrize("raw,expected", [
    ("start", "Hard Cut"), ("hard cut", "Hard Cut"), ("", "Hard Cut"), ("dissolve", "Dissolve"), ("cross dissolve", "Dissolve"),
    ("dip to black", "Fade to Black"), ("fade to white", "Fade to White"), ("fade", "Fade"), ("flash", "Hot Flash"),
    ("wipe left", "Wipe Left"), ("slide down", "Slide Down"), ("circle close", "Circle Close"), ("sparkle", None)])
def test_transition_names(raw, expected):
    assert map_transition(raw) == expected


@pytest.mark.parametrize("stem,expected", [
    ("1", 1), ("01", 1), ("I-03", 3), ("V_02", 2), ("v5", 5), ("scene 3", 3), ("IMG_0042", 42),
    ("54_20261009183852", 54), ("54-20261009183852", 54), ("20261009183852_54", 54), ("Scene 12 v2", 12),
    ("54_20261009183852 (1)", 54), ("abc", None), ("20261009183852", None)])
def test_media_numbers(stem, expected):
    assert media_number(stem) == expected


def test_scan_media_accepts_several_folders_and_single_files(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "54_20261009183852.png").write_bytes(b"x")
    (b / "7_20261009190001.JPG").write_bytes(b"x")
    (b / "12_20261009183900.mp4").write_bytes(b"x")
    single = tmp_path / "3.png"
    single.write_bytes(b"x")
    ignored = []
    images, videos, dup = scan_media([str(a), str(b), str(single)], ignored)
    (b / "notes.txt").write_text("not media")
    assert sorted(images) == [3, 7, 54] and sorted(videos) == [12] and not dup and not ignored


def test_scan_media_reports_duplicates_and_unnumbered_files(tmp_path):
    (tmp_path / "1.png").write_bytes(b"x")
    (tmp_path / "1_copy.png").write_bytes(b"x")
    (tmp_path / "clip_final.mp4").write_bytes(b"x")
    ignored = []
    images, videos, dup = scan_media([str(tmp_path)], ignored)
    assert len(images) == 1 and len(dup) == 1 and ignored == ["clip_final.mp4"] and not videos


def test_anchor_lines_are_located_in_order():
    from conftest import SCRIPT
    rows = parse_timeline(TIMELINE)
    hits = locate_anchors(words(SCRIPT), rows)
    assert all(h is not None for h in hits) and hits == sorted(hits)
