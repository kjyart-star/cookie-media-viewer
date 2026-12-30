"""「자막 설정」 패널: 각 옵션이 실제 그림에 반영되는지(픽셀), 기억·되돌리기, 두 자막 동시, 비교, 여닫기·단축키.
GL 이 필요해 창을 따로 띄우는 프로세스 하나에서 돌린다(숨김 모드)."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parent.parent / "src")


def test_panel(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    if sys.platform != "darwin" and os.name != "nt":
        pytest.skip("실제 GL 화면이 필요")
    env = dict(os.environ, PYTHONPATH=SRC, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1")
    env.pop("QT_QPA_PLATFORM", None)
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        env[k] = tempfile.mkdtemp(dir=tmp_path)
    r = subprocess.run([sys.executable, __file__, str(tmp_path)], env=env, capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-3000:] + r.stderr[-3000:]


ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 640
PlayResY: 360

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,32,&H0000FFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:06.00,Default,,0,0,0,,MMMMMMMM
"""


def main(tmp: Path):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QColor, QKeyEvent
    from PySide6.QtWidgets import QApplication, QColorDialog

    from oneview.__main__ import make_app
    app = make_app()
    from oneview import subtitles as S
    from oneview.ui import submenu
    from oneview.ui.main_window import MainWindow

    for name in ("a", "b", "bare", "styled"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x404040:size=640x360:rate=24:duration=6",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tmp / f"{name}.mp4")], check=True)
    srt = "1\n00:00:00,000 --> 00:00:06,000\n{}\n\n"
    for name, text in (("a.ko", "■■■■■■■■\n■■■■"), ("a.en", "■■■■■\n■■■"), ("b.ko", "■■■")):
        (tmp / f"{name}.srt").write_text(srt.format(text), encoding="utf-8")
    (tmp / "styled.ass").write_text(ASS, encoding="utf-8")

    def pump(sec):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def wait(cond, sec=15):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            pump(0.05)
            if cond():
                return True
        return False

    w = MainWindow()
    w.resize(1200, 800)
    w.show()
    w.open_autoplay = False
    w.set_sidebar(False)
    c = w.canvas

    def grab():
        pump(0.5)
        return c.grabFramebuffer()

    def pixels(match, top=None, img=None):
        """조건에 맞는 픽셀의 y 목록. top: True = 위쪽 절반, False = 아래쪽 절반"""
        img = img or grab()
        y0, y1 = (0, img.height()) if top is None else (0, img.height() // 2) if top else (img.height() // 2, img.height())
        return [y for y in range(y0, y1, 3) for x in range(0, img.width(), 3) if match(img.pixelColor(x, y))]

    def white(col):
        return col.red() > 220 and col.green() > 220 and col.blue() > 220

    def red(col):
        return col.red() > 180 and col.green() < 70 and col.blue() < 70

    def green(col):
        return col.green() > 180 and col.red() < 70 and col.blue() < 70

    def blue(col):
        return col.blue() > 180 and col.red() < 70 and col.green() < 70

    def yellow(col):
        return col.red() > 180 and col.green() > 180 and col.blue() < 130     # #FFE45C 와 ASS 의 순 노랑

    def key(k, mods=Qt.NoModifier):
        target = QApplication.focusWidget() or w
        QApplication.sendEvent(target, QKeyEvent(QEvent.KeyPress, k, mods))
        QApplication.sendEvent(target, QKeyEvent(QEvent.KeyRelease, k, mods))
        pump(0.1)

    w.open_paths([str(tmp / "a.mp4")])
    assert wait(lambda: c.player(0) is not None and len(c.player(0).tracks("sub")) == 2 and c.player(0).sub_shown)
    full = c.size()
    w.qact["sub_settings"].trigger()
    panel = w._sub_panel
    pump(0.3)
    assert panel.isVisible() and c.size() == full, "영상은 안 줄고 위에 겹침"
    assert 280 <= panel.width() <= 320 and panel.geometry().right() == c.width() - 1
    assert panel.scroll.horizontalScrollBar().maximum() == 0 and panel.scroll.widget().width() <= panel.scroll.viewport().width()

    # 두 자막: 보조는 위, 주는 아래, 겹치지 않음
    assert not pixels(white, top=True)
    panel.chk[1].click()
    assert wait(lambda: any(t["secondary"] for t in c.player(0).tracks("sub")))
    assert panel.chk[1].isChecked()
    up, down = pixels(white, top=True), pixels(white, top=False)
    assert up and down and max(up) < min(down), "위·아래 두 자막"
    assert w.controls.b_cc.isChecked()
    # 주 자막을 맨 위로 올려도 보조 자막 아래에 머문다
    panel.pos.setValue(90)
    img = grab()
    rows = sorted(set(pixels(white, img=img)))
    gaps = [b - a for a, b in zip(rows, rows[1:]) if b - a > 6]
    assert S.PREFS["pos"] == 10 and c.player(0).m["sub-pos"] > 20 and gaps, ("겹침 없음", c.player(0).m["sub-pos"], rows[:5])
    panel._reset("pos")

    # 보조의 위치·지연은 따로
    panel.seg.button(1).click()
    before = min(pixels(white, top=True))
    panel.pos.setValue(30)
    assert S.PREFS["sec_pos"] == 30 and S.PREFS["pos"] == 100 and min(pixels(white)) > before + 40, "보조 위치"
    panel.delay_spin.setValue(2.0)
    assert S.delay_for(tmp / "a.mp4", True) == 2.0 and S.delay_for(tmp / "a.mp4") == 0.0
    assert not pixels(white, top=True) and pixels(white, top=False), "보조만 늦춤"
    panel._set_delay(0.0)
    panel._reset("sec_pos")
    panel.seg.button(0).click()
    panel.delay.setValue(20)
    assert S.delay_for(tmp / "a.mp4") == 2.0 and not pixels(white, top=False) and pixels(white, top=True), "주만 늦춤"
    panel.delay_spin.setValue(12.5)
    assert S.delay_for(tmp / "a.mp4") == 12.5 and panel.delay.value() == 50 and panel.delay_spin.value() == 12.5
    panel._set_delay(0.0)

    # 모양: 색·외곽선·그림자·크기·글자 크기·글꼴
    dict(panel.swatches["color"])["#FFFFE45C"].click()
    assert pixels(yellow) and not pixels(white), "글자색"
    panel.outline.setValue(60)
    dict(panel.swatches["outline_color"])["#FF8CF07A"].click()
    assert pixels(lambda p: p.green() > 200 and p.red() < 180), "외곽선 색"
    panel._reset("outline", "outline_color", "color")
    QColorDialog.getColor = staticmethod(lambda *a, **k: QColor(0, 0, 255))
    panel.shadow.click()
    panel.pick_color("shadow_color")
    assert S.PREFS["shadow_color"] == "#FF0000FF" and pixels(blue), "그림자"
    panel.shadow.click()
    assert not pixels(blue)
    n = len(pixels(white))
    panel.scale.setValue(160)
    assert len(pixels(white)) > n * 1.5, "크기"
    panel._reset("scale")
    panel.size_spin.setValue(70)
    assert len(pixels(white)) > n * 1.5, "글자 크기"
    panel._reset("size")
    assert abs(len(pixels(white)) - n) < n * 0.1, "되돌리기"
    i = panel.font_box.findData("Courier New")
    if i > 0:
        panel.font_box.activated.emit(i)
        assert S.PREFS["font"] == "Courier New" and c.player(0).m["sub-font"] == "Courier New"

    # 기억
    panel._set("color", "#FFFFE45C")
    assert str(w.cfg.value("sub_color")) == "#FFFFE45C"
    S.PREFS.update(S.DEFAULTS)
    S.load_prefs(w.cfg)
    assert S.PREFS["color"] == "#FFFFE45C"
    panel.btn_reset.click()
    assert all(S.PREFS[k] == S.DEFAULTS[k] for k in S.STYLE_KEYS), "모두 기본값"

    # 켜기/끄기와 CC
    panel.chk[0].click()                 # 주만 끔: 보조는 남는다
    assert wait(lambda: not any(t["selected"] for t in c.player(0).tracks("sub")))
    assert pixels(white, top=True) and not pixels(white, top=False)
    panel.chk[0].click()
    assert wait(lambda: any(t["selected"] for t in c.player(0).tracks("sub")) and pixels(white, top=False))
    w.controls.b_cc.click()
    assert not pixels(white) and not panel.chk[0].isChecked() and not panel.chk[1].isChecked(), "CC 끄면 둘 다"
    w.controls.b_cc.click()
    assert pixels(white, top=True) and pixels(white, top=False)

    # 열려 있어도 단축키·재생, 패널 위 휠은 영상으로 안 감
    w.canvas.setFocus()
    key(Qt.Key_Space)
    assert wait(lambda: w.sync.playing, 3), "재생"
    key(Qt.Key_Space)
    key(Qt.Key_H, Qt.AltModifier)
    assert S.PREFS["on"] is False
    key(Qt.Key_H, Qt.AltModifier)
    assert S.PREFS["on"] is True and panel.isVisible()

    # 창 최소 폭·낮은 높이: 안에서 스크롤, 가로로 안 깨짐
    w.resize(760, 480)
    pump(0.5)
    assert panel.width() <= c.width() and panel.height() == c.height()
    assert panel.scroll.verticalScrollBar().maximum() > 0 and panel.scroll.horizontalScrollBar().maximum() == 0
    assert panel.scroll.widget().width() <= panel.scroll.viewport().width()
    w.resize(1200, 800)

    # Esc·닫기 단추(뷰어는 그대로)
    key(Qt.Key_Escape)
    assert not panel.isVisible() and w.mode == "viewer" and w.overlay.right_inset == 0
    w.qact["sub_settings"].trigger()
    panel.btn_close.click()
    assert not panel.isVisible()

    # 전체 화면
    w.toggle_fullscreen()
    pump(1.0)
    w.qact["sub_settings"].trigger()
    pump(0.3)
    assert panel.isVisible() and panel.height() <= c.height() - w.controls.sizeHint().height() + 1
    key(Qt.Key_Escape)
    assert not panel.isVisible() and w._fs_on, "Esc 는 패널부터"
    w.toggle_fullscreen()
    pump(1.0)

    # 비교 화면: 선택 칸 기준, 공개 함수로 주·보조 정하기
    w.open_paths([str(tmp / "a.mp4"), str(tmp / "b.mp4")])
    assert wait(lambda: all(c.player(i) is not None and c.player(i).sub_shown for i in (0, 1)))
    w.qact["sub_settings"].trigger()
    c.set_active_slot(1)
    pump(0.5)
    assert [panel.combo[0].itemText(k).split()[-1] for k in range(1, panel.combo[0].count())] == ["b.ko.srt"]
    assert not panel.chk[1].isEnabled()
    c.set_active_slot(0)
    assert submenu.set_tracks(w, str(tmp / "a.en.srt"), str(tmp / "a.ko.srt"), 0)
    assert wait(lambda: [t["title"] for t in c.player(0).tracks("sub") if t["selected"]] == ["a.en.srt"]
                and [t["title"] for t in c.player(0).tracks("sub") if t["secondary"]] == ["a.ko.srt"])
    assert not any(t["secondary"] for t in c.player(1).tracks("sub"))
    extra = tmp / "번역.ko.srt"          # 아직 안 붙은 파일도 바로 주 자막으로, 원문은 트랙 번호로
    extra.write_text(srt.format("번역 ■■"), encoding="utf-8")
    origin = next(t["id"] for t in c.player(0).tracks("sub") if t["title"] == "a.en.srt")
    assert submenu.set_tracks(w, extra, origin, 0)
    assert wait(lambda: [t["title"] for t in c.player(0).tracks("sub") if t["selected"]] == ["번역.ko.srt"]
                and [t["id"] for t in c.player(0).tracks("sub") if t["secondary"]] == [origin])

    # ASS: 기본은 원래 색, 「원래 꾸밈 무시」 일 때만 바뀜
    w.open_paths([str(tmp / "styled.mp4")])
    c.set_layout("single")
    assert wait(lambda: c.player(0).sub_shown and c.player(0).subs.video == tmp / "styled.mp4")
    w.sync.seek_time(1.0)
    img = grab()
    img.save(str(tmp / "ass.png"))
    assert pixels(yellow, img=img), (c.player(0).tracks("sub"), c.player(0)._mpv.sub_text, c.active_slot, c.layout, c.player(0).m["sub-pos"], S.PREFS)
    panel._set("color", "#FF8CF07A")
    assert pixels(yellow), "ASS 는 그대로"
    panel.ass.click()
    assert not pixels(yellow) and pixels(lambda p: p.green() > 200 and p.red() < 180), "무시하면 바뀜"
    panel.ass.click()
    assert pixels(yellow)

    # 자막 없는 영상
    w.open_paths([str(tmp / "bare.mp4")])
    assert wait(lambda: c.player(0).duration > 0 and panel.lbl_none.isVisible())
    assert not panel.chk[0].isEnabled() and not panel.combo[1].isEnabled() and not pixels(white)
    assert not submenu.set_tracks(w, None, None, 3)

    # 언어를 바꾸면 패널 글도
    w.set_language("en")
    pump(0.5)
    assert panel.chk[0].text() == "Primary subtitles"
    w.close()
    print("ALL OK")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
