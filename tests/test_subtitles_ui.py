"""자막 화면: 실제 창(숨김 모드)에서 픽셀로 그려지는지, CC 단추, 끌어다 놓기, 비교 화면, 자막 없는 영상.
GL 이 필요해 창을 따로 띄우는 프로세스 하나에서 돌린다(offscreen 플랫폼에는 GL 이 없다)."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parent.parent / "src")


def test_window(tmp_path):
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


def main(tmp: Path):
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    from oneview.__main__ import make_app
    app = make_app()
    from oneview import subtitles
    from oneview.ui import submenu
    from oneview.ui.main_window import MainWindow

    for name, size in (("a", "640x360"), ("b", "640x360"), ("bare", "320x180")):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=0x404040:size={size}:rate=24:duration=6",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tmp / f"{name}.mp4")], check=True)
    for name, text in (("a.ko", "■■■■■■■■"), ("b", "■■■")):
        (tmp / f"{name}.srt").write_text(f"1\n00:00:00,000 --> 00:00:06,000\n{text}\n\n", encoding="utf-8")
    drop = tmp / "drop" / "끌어온 자막.srt"
    drop.parent.mkdir()
    drop.write_bytes("1\n00:00:00,000 --> 00:00:06,000\n■■■■■ 안녕하세요\n\n".encode("cp949"))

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
    w.resize(1200, 760)
    w.show()
    w.open_autoplay = False
    c, ct = w.canvas, w.controls

    def white(slot=None):
        """영상 영역의 흰 글자 픽셀 수(slot: 좌우 비교의 왼쪽 0 / 오른쪽 1)"""
        pump(0.5)
        img = c.grabFramebuffer()
        x0, x1 = 0, img.width()
        if slot is not None:
            x0, x1 = (0, img.width() // 2) if slot == 0 else (img.width() // 2, img.width())
        n = 0
        for y in range(0, img.height(), 2):
            for x in range(x0, x1, 2):
                col = img.pixelColor(x, y)
                n += col.red() > 220 and col.green() > 220 and col.blue() > 220
        return n

    def lowest_white_y():
        img = c.grabFramebuffer()
        for y in range(img.height() - 1, -1, -2):
            if any(img.pixelColor(x, y).red() > 220 for x in range(0, img.width(), 2)):
                return y
        return 0

    w.open_paths([str(tmp / "a.mp4")])
    assert wait(lambda: ct.b_cc.isChecked()), "자동으로 붙어 켜짐"
    base = white()
    assert base > 100, ("자막이 그려짐", base)
    ct.b_cc.click()
    assert white() == 0 and not ct.b_cc.isChecked() and subtitles.PREFS["on"] is False, "끄기"
    assert w.cfg.value("sub_on") in (False, "false"), "끔 기억"
    ct.b_cc.click()
    assert white() > 100 and ct.b_cc.isChecked(), "켜기"

    y0 = lowest_white_y()
    for _ in range(3):
        submenu.scale(w, 1)
    bigger = white()
    assert bigger > base * 1.3, ("크게", base, bigger)
    for _ in range(6):
        submenu.move(w, 1)
    pump(0.5)
    assert lowest_white_y() < y0 - 50, ("위로", y0, lowest_white_y())
    assert w.overlay.osd_event["kind"] == "cc"
    submenu.delay(w, 1)
    submenu.delay(w, 1)
    submenu.delay(w, 1)
    assert "+0.3" in w.overlay.osd_event["text"] and subtitles.delay_for(tmp / "a.mp4") == 0.3
    w.sync.seek_time(0.1)
    assert white() == 0, "0.3초 늦췄으니 0.1초에는 글이 없다"
    submenu.reset(w)
    assert white() > 100
    menu = submenu.build_menu(w)
    texts = [a.text() for a in menu.actions()]
    assert any("a.ko.srt" in t for t in texts) and w.qact["sub_delay_plus"] in menu.actions()

    # 작은 영상을 키워 볼 때 자막용 그림을 키운다(직접 확대하면 원본 크기)
    assert c.display_size(0)[0] > 640, c.display_size(0)
    c.zoom_by(1.5)
    pump(0.5)
    assert c.display_size(0) == (640, 360)
    c.fit()

    # 자막 없는 영상: 흐림
    w.open_paths([str(tmp / "bare.mp4")])
    assert wait(lambda: c.player(0).duration > 0 and ct.b_cc_menu.isEnabled())
    pump(0.5)
    assert not ct.b_cc.isEnabled() and white() == 0

    # 자막만 끌어다 놓기
    def do_drop(paths):
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        pos = QPointF(c.mapTo(w, QPoint(c.width() // 2, c.height() // 2)))
        w.dropEvent(QDropEvent(pos, Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier))

    do_drop([drop])
    assert wait(lambda: ct.b_cc.isChecked()), "끌어다 놓은 자막"
    assert white() > 100
    # 영상 + 자막을 함께
    do_drop([tmp / "bare.mp4", drop])
    assert wait(lambda: ct.b_cc.isChecked() and c.player(0).subs.video == tmp / "bare.mp4")
    assert white() > 100

    # 비교 화면: 칸마다 자기 자막
    w.open_paths([str(tmp / "a.mp4"), str(tmp / "b.mp4")])
    assert wait(lambda: all(c.player(i) is not None and c.player(i).sub_shown for i in (0, 1)))
    assert [c.player(i).tracks("sub")[0]["title"] for i in (0, 1)] == ["a.ko.srt", "b.srt"]
    left, right = white(0), white(1)
    assert left > right * 1.5 > 0, ("칸마다 다른 글", left, right)

    w.close()
    print("ALL OK")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
