"""상태줄: 프레임 번호는 배율·해상도 바로 옆, 어떤 파일을 보든 같은 자리. 번호·fps·안내 글이 바뀌어도 밀리지 않는다."""
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtWidgets import QApplication

from fontvariants import VARIANTS, font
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


FULL = dict(zoom="100%", res="16384×16384", frame="10000 / 10000", fps="목표 23.976 / 실제 119.9fps",
            note="화면에는 8192×8192 로 줄여 표시", seq="시퀀스 · [0001-10000] · 10000장 · 23.976fps", cache="캐시 8000/10000",
            pix="1  (16000, 16000)   RGBA 255 255 255 255",
            msg="1200개를 '아주 긴 이름의 대상 폴더 이름' 로 옮김 · Ctrl+Z 되돌리기")
NAMES = ("zoom", "res", "frame", "fps", "note", "seq", "cache", "msg", "pix")


def test_narrow_window_never_overlaps(tmp_path):
    """창 최소 폭~1400: 상태줄 글 칸이 서로 겹치지 않고 밖으로 나가지 않으며, 프레임 번호는 다 보이고 안 흔들린다.
    별도 프로세스: 글꼴·스타일을 바꿀 때 앞 시험이 남긴 창까지 다시 칠해 몇십 배 느려지지 않게"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent / "src"),
               ONEVIEW_SETTINGS_DIR=str(tmp_path / "cfg"), ONEVIEW_THUMB_DIR=str(tmp_path / "thumbs"),
               PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, __file__], env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=240)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]


def check_variant(app, variant):
    with font(app, variant):
        w = MainWindow()
        for t in w.findChildren(type(w.sync._timer)):
            t.stop()
        w._size_status()
        w.show()
        low = w.minimumWidth()
        for width in [*range(low, 1400, 20), 1400]:
            w.resize(width, 700)
            app.processEvents()
            front = set()
            for texts in (FULL, dict(zoom="100%", res="640×480", frame="1 / 9"), dict(FULL, msg="", pix="")):
                for n in NAMES:
                    getattr(w, f"st_{n}").setText(texts.get(n, ""))
                w._trans_label.setText("번역 120/3000" if texts is FULL else "")
                w._trans_label.setVisible(texts is FULL)
                w.statusbar.layout().activate()
                app.processEvents()
                shown = [x for x in (*(getattr(w, f"st_{n}") for n in NAMES), w._trans_label)
                         if x.isVisible() and x.text() and x.width() > 0]
                boxes = sorted((x.x(), x.x() + x.width(), x.text()) for x in shown)
                assert all(a[1] <= b[0] for a, b in zip(boxes, boxes[1:])), (variant, width, boxes)
                assert boxes[0][0] >= 0 and boxes[-1][1] <= w.statusbar.width(), (variant, width, boxes)
                f = w.st_frame
                assert f.width() >= f.fontMetrics().horizontalAdvance(f.text()), (variant, width, f.width())
                front.add((w.st_res.x(), f.x()))
            assert len(front) == 1, (variant, width, front)
        w.close()
        w.deleteLater()
        app.processEvents()


def test_long_notice_is_elided_not_cut_off_in_thumbnail_screen(win, tmp_path):
    """썸네일 화면(앞 칸을 접은 상태)의 긴 알림: 원래 글은 그대로 두고 화면에는 창 안에 줄여 보인다"""
    app, w = win
    w.show_browser(tmp_path)
    w.resize(w.minimumWidth(), 700)
    app.processEvents()
    long = FULL["msg"] * 4
    w.say(long)
    w.statusbar.layout().activate()
    app.processEvents()
    assert w.st_msg.text() == long
    assert w.st_msg.geometry().right() < w.statusbar.width() and w.st_msg.width() > w.statusbar.width() / 2
    assert w.st_msg.shown_text().endswith("…")


if __name__ == "__main__":
    application = QApplication([])
    for name in VARIANTS:
        check_variant(application, name)
    print("ALL OK")
