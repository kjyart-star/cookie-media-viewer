"""자막 번역 화면: 실제 창(숨김 모드) + 흉내 낸 llama-server. 끝난 줄 반영, 번역과 원문 함께 보기(다음 영상에도), 패널 체크.
모델 자리에는 크기만 같은 빈(sparse) 파일을 둔다."""
import os
import shutil
import stat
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
    if sys.platform != "darwin":
        pytest.skip("실제 GL 화면과 실행 가능한 가짜 서버(shebang)가 필요")
    from test_subtrans import FAKE

    (tmp_path / "fake.py").write_text(FAKE, encoding="utf-8")
    fake = tmp_path / "llama-server"          # 파이썬 경로에 빈칸이 있으면 shebang 이 안 된다 -> sh 로 감싼다
    fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path / "fake.py"}" "$@"\n', encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PYTHONPATH=SRC, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1", ONEVIEW_LLAMA_SERVER=str(fake))
    env.pop("QT_QPA_PLATFORM", None)
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        env[k] = tempfile.mkdtemp(dir=tmp_path)
    r = subprocess.run([sys.executable, __file__, str(tmp_path)], env=env, capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-3000:] + r.stderr[-3000:]


def main(tmp: Path):
    from oneview.__main__ import make_app
    app = make_app()
    from oneview import subtitles, subtrans
    from oneview.ui import submenu, subtransui
    from oneview.ui.main_window import MainWindow

    model = subtrans.model_path()
    model.parent.mkdir(parents=True, exist_ok=True)
    with open(model, "wb") as f:
        f.truncate(subtrans.MODEL_SIZE)
    for name in ("a", "b"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x404040:size=640x360:rate=24:duration=60",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tmp / f"{name}.mp4")], check=True)
        (tmp / f"{name}.en.srt").write_text("".join(
            f"{i + 1}\n00:00:{i:02d},000 --> 00:00:{i:02d},900\nwhat is this line {name} {i}\n\n" for i in range(50)), encoding="utf-8")

    def pump(sec):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def wait(cond, sec=20):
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
    player = lambda: w.canvas.player(w.canvas.active_slot)

    def open_(name):
        w.open_paths([str(tmp / f"{name}.mp4")])
        assert wait(lambda: player() is not None and player().has_media and not player().subs.busy and player().tracks("sub"))
        pump(0.8)
        return player()

    def state(p):
        """(기본 자막 언어, 보조 자막 언어)"""
        t = p.tracks("sub")
        return tuple(next((x["lang"] for x in t if x[k]), None) for k in ("selected", "secondary"))

    def texts(p):
        return (p._mpv.sub_text or "", p._mpv._get_property("secondary-sub-text") or "")

    def menu_action(key):
        m = submenu.build_menu(w)
        from oneview.ui.i18n import tr

        return next(a for a in m.actions() if a.text() == tr(key)), m

    p = open_("a")
    assert not subtransui.both_on(w), "기본은 한국어만"
    act, _m = menu_action("trans.to_ko")
    assert act.isEnabled()
    act.trigger()
    assert wait(lambda: p in subtransui._runs and subtransui._runs[p].job.state == "done" and state(p) == ("ko", None)), state(p)
    w.sync.seek_time(3.5)
    assert wait(lambda: texts(p)[0].startswith("번역 ") and texts(p)[1] == ""), texts(p)
    assert not menu_action("trans.to_ko")[0].isEnabled()                  # 한국어를 보는 중

    act, _m = menu_action("trans.both")
    act.trigger()
    assert wait(lambda: state(p) == ("ko", "en")), state(p)
    assert wait(lambda: texts(p)[0].startswith("번역 ") and texts(p)[1].startswith("what is")), texts(p)

    p = open_("b")                                                         # 다음 영상에도 유지
    assert state(p)[1] is None
    menu_action("trans.to_ko")[0].trigger()
    assert wait(lambda: state(p) == ("ko", "en") and texts(p)[0].startswith("번역 ")), (state(p), texts(p))

    w.qact["sub_settings"].trigger()
    pump(0.3)
    panel = w._sub_panel
    assert panel.both.isVisible() and panel.both.isChecked()
    panel.both.click()
    assert wait(lambda: state(p) == ("ko", None)), state(p)
    panel.both.click()
    assert wait(lambda: state(p) == ("ko", "en")), state(p)

    p = open_("a")                                                         # 다시 열면: 저장해 둔 번역 + 원문
    assert wait(lambda: state(p) == ("ko", "en") and texts(p)[0].startswith("번역 ")), (state(p), texts(p))

    # 번역을 보조 자리에 둔 채 다시 읽어도 두 자리가 그대로
    ids = {t["lang"]: t["id"] for t in p.tracks("sub")}
    assert submenu.set_tracks(w, ids["en"], ids["ko"])
    assert wait(lambda: state(p) == ("en", "ko")), state(p)
    r = subtransui._runs[p]
    r.job.version += 1
    assert wait(lambda: r.shown == r.job.version)
    pump(0.5)
    assert state(p) == ("en", "ko"), state(p)

    w.close()
    subtransui.shutdown()
    assert not subtrans.SERVER.running
    print("ALL OK")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
