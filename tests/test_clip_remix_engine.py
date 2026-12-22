import random

from shepard_engine import Engine, Settings


def effects(**kw):
    e = Engine(Settings(**kw), log=lambda m: None)
    return e._effect_plan(12, random.Random(1))


def test_default_is_plain_hard_cuts():
    assert effects() == [None] * 11


def test_transition_after_every_n_clips():
    out = effects(transitions=["Hot Flash"], trans_every=5)
    assert [i + 1 for i, e in enumerate(out) if e] == [5, 10] and set(filter(None, out)) == {"hotflash"}


def test_nothing_selected_means_no_effect_at_all():
    assert effects(transitions=[]) == [None] * 11


def test_every_cut_when_n_is_one():
    assert all(effects(transitions=["Fade"], trans_every=1))


def test_encoder_settings_ladder_args():
    e = Engine(Settings(quality="Balanced"), log=lambda m: None)
    assert "-preset" in e.enc_args("nvenc", 30) and "-preset" not in e.enc_args("nvenc_safe", 30)
    assert e.enc_args("nvenc_safe", 30)[:2] == ["-c:v", "h264_nvenc"]
    assert e.enc_args("cpu", 30)[:2] == ["-c:v", "libx264"]
    big = e.enc_args("nvenc_safe", 60, (3840, 2160))
    assert big[big.index("-b:v") + 1] == "50000k"                    # capped


def test_render_falls_back_gpu_then_simple_gpu_then_cpu():
    tried = []

    class Fake(Engine):
        def _render(self, kind, files, cmds):
            tried.append(kind)
            return None if kind == "cpu" else "Generic error in an external library"

    out = Fake(Settings(), log=lambda m: None).render_ladder("nvenc", lambda k: ([], []))
    assert out == [] and tried == ["nvenc", "nvenc_safe", "cpu"]


def test_gpu_out_of_memory_reduces_the_sessions_before_giving_up(tmp_path):
    import sys

    code = ("import os,sys,time,uuid\nd=sys.argv[1]\nf=os.path.join(d,uuid.uuid4().hex); open(f,'w').close()\n"
            "n=len(os.listdir(d)); time.sleep(0.2)\nn=max(n,len(os.listdir(d))); os.remove(f)\n"
            "if n>2:\n    sys.stderr.write('Could not open encoder  Cannot allocate memory'); sys.exit(1)\n")
    cmds = [[sys.executable, "-c", code, str(tmp_path)] for _ in range(16)]
    e = Engine(Settings(workers=8, gpu_sessions=6), log=lambda m: None)
    assert e._render("nvenc", [], cmds) is None
