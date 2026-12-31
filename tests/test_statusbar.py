"""상태줄: 프레임 번호는 배율·해상도 바로 옆, 어떤 파일을 보든 같은 자리. 번호·fps·안내 글이 바뀌어도 밀리지 않는다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtWidgets import QApplication

from oneview.ui.i18n import set_language, tr
from oneview.ui.main_window import MainWindow


@pytest.fixture
def win(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    w = MainWindow()
    w.resize(1400, 700)
    w.show()
    w._ui_timer_stop = [t.stop() for t in w.findChildren(type(w.sync._timer))]   # 주기 갱신이 넣은 글을 덮지 않게
    app.processEvents()
    yield app, w
    w.close()


def _show(app, w, **texts):
    for name in ("zoom", "res", "frame", "fps", "seq", "cache"):
        getattr(w, f"st_{name}").setText(texts.get(name, ""))
    w.statusbar.layout().activate()
    app.processEvents()


def test_frame_number_stays_next_to_zoom_and_resolution(win):
    app, w = win
    states = [
        dict(zoom="100%", res="1920×1080", frame="1 / 145", fps="24 fps"),                       # 영상
        dict(zoom="67%", res="1920×1080", frame="145 / 145", fps="목표 24 / 실제 23.9fps",          # 시퀀스 재생
             seq="시퀀스 · [0001-0145] · 145장 · 24fps", cache="캐시 37/145"),
        dict(zoom="33%", res="6000×4000"),                                                        # 이미지
        dict(zoom="100%", frame="7 / 2000"),                                                      # 오디오
        dict(zoom="100%", res="640×480", frame="88 / 90", fps="30 fps"),
    ]
    xs = set()
    for s in states:
        _show(app, w, **s)
        xs.add((w.st_res.x(), w.st_frame.x(), w.st_fps.x()))
        assert 0 <= w.st_frame.x() - w.st_res.geometry().right() <= 20, "해상도 바로 옆"
        assert w.st_frame.x() < w.st_fps.x() < w.st_seq.x(), "시퀀스 정보·캐시 글은 그 뒤"
        assert w.st_seq.x() < w.st_cache.x()
    assert len(xs) == 1, xs


@pytest.mark.parametrize("lang", ["ko", "en", "ja", "zh"])
def test_wide_font_keeps_columns_in_place(tmp_path, monkeypatch, lang):
    """넓은 글꼴·큰 글자(윈도우 글꼴처럼)에서도 흔한 글로는 앞 칸 자리가 안 움직인다"""
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    set_language(lang)
    try:
        w = MainWindow()
        w.resize(3000, 700)
        w.show()
        for t in w.findChildren(type(w.sync._timer)):
            t.stop()
        w.statusbar.setStyleSheet("QLabel { font-size: 22px; font-weight: bold; }")
        getattr(w, "_size_status", lambda: None)()
        app.processEvents()
        xs = set()
        for res, frame, fps in (("640×480", "1 / 9", "30 fps"), ("16384×16384", "10000 / 10000", tr("st.fps_target", t="23.976")),
                                ("1920×1080", "145 / 145", tr("st.fps_live", t="23.976", m="119.9")), ("6000×4000", "", "24 fps")):
            _show(app, w, zoom="100%", res=res, frame=frame, fps=fps)
            xs.add((w.st_res.x(), w.st_frame.x(), w.st_fps.x()))
            assert w.st_res.width() >= w.st_res.fontMetrics().horizontalAdvance(res)
        w.close()
        assert len(xs) == 1, xs
    finally:
        set_language("ko")
