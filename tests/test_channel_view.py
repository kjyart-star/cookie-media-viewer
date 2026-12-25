"""채널 보기: 같은 채널 다시 = RGB, 화면 표시 on/off, 색 버튼 강조"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtWidgets import QApplication

from oneview.ui.main_window import MainWindow


@pytest.fixture
def win(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    w = MainWindow()
    w.overlay.resize(600, 400)
    yield w
    w.close()


def _badge_painted(w):
    w.overlay.grab()
    return bool(w.overlay.pills)


def test_same_channel_again_returns_to_rgb(win):
    for ch in ("r", "g", "b", "a", "luma"):
        win.set_channel(ch)
        assert win.canvas.channel == ch and win.ch_acts[ch].isChecked()
        win.set_channel(ch)
        assert win.canvas.channel == "rgb" and win.ch_acts["rgb"].isChecked()
        assert win.controls.color_popup.ch_btn["rgb"].isChecked()


def test_badge_stays_even_when_labels_hidden_and_fullscreen(win):
    assert win.overlay.channel_text() == "" and not _badge_painted(win)
    win.toggle_labels(False)
    win.overlay.fullscreen = True
    win.set_channel("r")
    assert "R" in win.overlay.channel_text() and _badge_painted(win)
    win.set_channel("r")
    assert win.overlay.channel_text() == "" and not _badge_painted(win)


def test_color_button_highlight(win):
    b = win.controls.b_color
    assert not b.isChecked()
    win.controls.color_popup.ch_btn["g"].click()          # 팝업에서 바꿔도 메뉴·버튼이 따라온다
    assert b.isChecked() and win.ch_acts["g"].isChecked()
    win.reset_color()
    assert not b.isChecked()
    for setter, value in ((win.canvas.set_exposure, 1.0), (win.canvas.set_gamma, 1.5)):
        setter(value)
        assert b.isChecked()
        win.reset_color()
        assert not b.isChecked()
    win.controls.show_color()                              # 버튼을 눌러 팝업을 열어도 강조 상태는 그대로
    win.controls.color_popup.hide()
    b.click()
    assert not b.isChecked()
    win.controls.color_popup.hide()
