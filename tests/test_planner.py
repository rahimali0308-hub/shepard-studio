import pytest
from conftest import SCRIPT, TIMELINE

from broll_engine import (EFFECT_MODES, EFFECTS, FIT_MODES, FITS, GAPS, ROTATE_ORDERS, TIMING, TRANS_MODES, BrollEngine,
                          BrollSettings)


def plan(media, **kw):
    img, vid = media
    b = BrollSettings(timeline=kw.pop("timeline", TIMELINE), script=kw.pop("script", SCRIPT), images=[str(img)], videos=[str(vid)],
                      end_hold=kw.pop("end_hold", 5), **kw)
    e = BrollEngine(b, log=lambda m: None)
    slots, total = e.build_plan(probe_videos=False)
    return e, slots, total


def media_only(slots):
    return [s for s in slots if s.kind != "gap"]


def test_clips_are_placed_on_the_timeline_times(media):
    _, slots, total = plan(media)
    assert total == 38
    assert [(s.id, s.start, s.end) for s in media_only(slots)] == [
        ("I-01", 6, 10), ("I-02", 12, 17), ("I-03", 17, 22), ("V-01", 22, 25), ("I-04", 25, 29), ("I-05", 29, 33), ("V-02", 33, 38)]
    assert [s.kind for s in slots if s.kind == "gap"] == ["gap", "gap"]          # the HOST rows


def test_lead_in_moves_clips_earlier_but_not_host_gaps(media):
    _, slots, _ = plan(media, lead_in=1.0)
    assert [s.start for s in media_only(slots)] == [5, 11, 16, 21, 24, 28, 32]


def test_remove_gaps_shifts_everything_up(media):
    _, slots, total = plan(media, gap_fill=GAPS[2])
    assert all(s.kind != "gap" for s in slots) and slots[0].start == 0 and total == slots[-1].end


def test_transitions_come_from_the_timeline_and_never_touch_gaps(media):
    _, slots, _ = plan(media)
    names = {s.id: s.trans_in for s in media_only(slots)}
    assert names["I-02"] == ""                     # follows a HOST gap
    assert names["I-03"] == "Dissolve" and names["V-01"] == "Dissolve" and names["I-04"] == "Hard Cut"
    _, slots, _ = plan(media, trans_mode=TRANS_MODES[2])
    assert {s.trans_in for s in media_only(slots)} <= {"", "Hard Cut"}


def test_number_mismatch_falls_back_to_file_order(tmp_path):
    img, vid = tmp_path / "i", tmp_path / "v"
    img.mkdir()
    vid.mkdir()
    for n in (1, 2, 3, 4, 5):
        (img / f"I-{n:02d}.png").write_bytes(b"x")
    (vid / "54_20261009183852.mp4").write_bytes(b"x")          # global numbers instead of V-01 / V-02
    (vid / "57_20261009183901.mp4").write_bytes(b"x")
    e, slots, _ = plan((img, vid))
    v = [s for s in slots if s.kind == "video"]
    assert [s.path.split("/")[-1][:2] for s in v] == ["54", "57"]
    assert any("by ORDER" in w for w in e.warnings)


def test_missing_files_become_gaps_with_a_warning(tmp_path):
    img = tmp_path / "i"
    img.mkdir()
    (img / "I-01.png").write_bytes(b"x")
    e, slots, _ = plan((img, tmp_path / "nowhere"))
    assert any("not found" in w for w in e.warnings)
    assert [s.kind for s in slots].count("video") == 0


def test_fixed_hold_ignores_times_and_host_rows(media):
    _, slots, total = plan(media, timing=TIMING[2], fixed_hold=3)
    assert all(s.kind != "gap" for s in slots)
    assert [s.dur for s in slots if s.kind == "image"] == [3] * 5 and total == slots[-1].end


def test_retime_places_unmatched_anchors_between_neighbours(media):
    tl = TIMELINE.replace("along a coastal road past Linden Bay", "this line is not in the script")
    _, slots, _ = plan(media, timeline=tl, timing=TIMING[1], wpm=150)
    starts = [s.start for s in media_only(slots)]
    assert starts == sorted(starts) and all(b - a > 0.5 for a, b in zip(starts, starts[1:]))


def test_effects_rotate_every_two_to_three_images(media):
    _, slots, _ = plan(media, effect_mode=EFFECT_MODES[1], effect_pool=[EFFECTS[9], EFFECTS[10]], rotate_min=2, rotate_max=3,
                       rotate_order=ROTATE_ORDERS[0])
    fx = [s.effect for s in slots if s.kind == "image"]
    runs = [len(list(g)) for _, g in __import__("itertools").groupby(fx)]
    assert set(fx) <= {EFFECTS[9], EFFECTS[10]} and all(1 <= r <= 3 for r in runs[:-1])
    assert fx[0] == EFFECTS[9]


def test_picture_fit_applies_to_images_only(media):
    e, slots, _ = plan(media, image_fit=FITS[3], fit_mode=FIT_MODES[2], fit_pool=[FITS[0], FITS[1]])
    assert all(s.fit in (FITS[0], FITS[1]) for s in slots if s.kind == "image")
    assert all(s.fit == "" for s in slots if s.kind == "video")
    assert {row[7] for row in e.plan_rows(slots) if row[3] == "VIDEO"} == {FITS[0]}          # videos just fill the frame


def test_garbage_timeline_is_reported(media):
    with pytest.raises(RuntimeError):
        plan(media, timeline="no timeline rows here")


def test_empty_timeline_uses_the_numbered_files_in_order(media):
    _, slots, _ = plan(media, timeline="", script="")
    assert [s.id for s in slots if s.kind != "gap"][:3] == ["I-01", "I-02", "I-03"]
