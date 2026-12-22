import os

import pytest

pytestmark = pytest.mark.gui
pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def window():
    from PySide6.QtWidgets import QApplication

    from studio.shell import StudioWindow
    from studio.ui_kit import build_qss
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(build_qss())
    w = StudioWindow()
    yield w
    w.close()


def test_all_modules_are_loaded(window):
    assert set(window.svc.modules) == {"clip_remix", "broll_editor", "batch_queue"}


def test_clip_remix_settings_round_trip(window):
    page = window.svc.modules["clip_remix"].page
    s = page.collect()
    assert s.transitions == ["Hard Cut"] and s.trans_every == 1
    page.every.setValue(5)
    page.apply(page.collect())
    assert page.every.value() == 5
    page.reset_adv()
    assert page.every.value() == 1


def test_broll_settings_round_trip_and_defaults(window):
    page = window.svc.modules["broll_editor"].page
    b = page.collect()
    assert b.video_fit and b.effect_mode and b.fit_mode
    page.apply(b)
    assert page.collect().to_dict() == b.to_dict()
