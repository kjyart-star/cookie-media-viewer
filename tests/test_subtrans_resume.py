"""번역 이어하기와 모델 받기 창: 실제 창(숨김 모드) + 흉내 낸 llama-server·내려받기 서버. 메뉴 항목과 창의 단추를 눌러 돈다."""
import functools
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parent.parent / "src")
LINES = 100


@pytest.mark.parametrize("scene", ["resume", "download"])
def test_window(tmp_path, scene):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    if sys.platform != "darwin":
        pytest.skip("실제 GL 화면과 실행 가능한 가짜 서버(shebang)가 필요")
    from test_subtrans import FAKE

    log = tmp_path / "asked.txt"
    slow = FAKE.replace('        out = "\\n".join', f'        open({str(log)!r}, "a").write("".join(n + " " for n, _t in rows))\n'
                        '        time.sleep(0.4)\n        out = "\\n".join')
    assert slow != FAKE
    (tmp_path / "fake.py").write_text(slow, encoding="utf-8")
    fake = tmp_path / "llama-server"
    fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path / "fake.py"}" "$@"\n', encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PYTHONPATH=SRC, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1", ONEVIEW_LLAMA_SERVER=str(fake))
    env.pop("QT_QPA_PLATFORM", None)
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        env[k] = tempfile.mkdtemp(dir=tmp_path)
    r = subprocess.run([sys.executable, __file__, str(tmp_path), scene], env=env, capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-3000:] + r.stderr[-3000:]


def main(tmp: Path, scene: str):
    from oneview.__main__ import make_app
    app = make_app()
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from oneview import subtrans
    from oneview.ui import submenu, subtransui
    from oneview.ui.i18n import set_language, tr
    from oneview.ui.main_window import MainWindow

    for name in ("a", "b"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x404040:size=320x180:rate=24:duration=200",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tmp / f"{name}.mp4")], check=True)

    def write_srt(name, word="line"):
        (tmp / f"{name}.en.srt").write_text("".join(
            f"{i + 1}\n00:{i // 60:02d}:{i % 60:02d},000 --> 00:{i // 60:02d}:{i % 60:02d},900\nwhat is this {word} {name} {i}\n\n"
            for i in range(LINES)), encoding="utf-8")

    write_srt("a")
    write_srt("b")

    def pump(sec):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def wait(cond, sec=30):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            pump(0.05)
            if cond():
                return True
        return False

    w = MainWindow()
    w.set_language("ko")
    w.resize(1000, 700)
    w.show()
    w.open_autoplay = False
    player = lambda: w.canvas.player(w.canvas.active_slot)
    run = lambda: subtransui._runs.get(player())
    selected = lambda: (subtransui._selected(player()) or {})

    def open_(name):
        w.open_paths([str(tmp / f"{name}.mp4")])
        assert wait(lambda: player() is not None and player().has_media and not player().subs.busy and player().tracks("sub"))
        pump(1.2)

    def item(prefix):
        """CC 메뉴에서 글이 prefix 로 시작하는 항목 (항목, 메뉴)"""
        m = submenu.build_menu(w)
        return next((a for a in m.actions() if a.text().startswith(prefix)), None), m

    if scene == "download":
        download_scene(tmp, w, open_, item, wait, pump, run)
    else:
        resume_scene(tmp, w, open_, item, wait, pump, run, selected, write_srt)
    w.close()
    subtransui.shutdown()
    print("ALL OK")


def resume_scene(tmp, w, open_, item, wait, pump, run, selected, write_srt):
    from oneview import subtrans
    from oneview.ui import subtransui
    from oneview.ui.i18n import tr

    model = subtrans.model_path()
    model.parent.mkdir(parents=True, exist_ok=True)
    with open(model, "wb") as f:
        f.truncate(subtrans.MODEL_SIZE)
    asked = lambda: [int(x) for x in (tmp / "asked.txt").read_text().split()]
    resume = tr("trans.resume", n=0, total=0).split("(")[0]

    def start_and_stop():
        item(tr("trans.to_ko"))[0].trigger()
        assert wait(lambda: run() is not None and len(run().job.done) >= 15 and selected().get("external-filename") == str(run().path))
        item(tr("trans.stop"))[0].trigger()
        pump(1.5)                     # 하던 요청이 끝날 때까지
        n = len(run().job.done)
        assert 0 < n < LINES, n
        return n

    # 멈춘 뒤: 메뉴가 「이어서 번역(n/100)」, 누르면 남은 줄만
    open_("a")
    n = start_and_stop()
    a, _m = item(resume)
    assert a is not None and a.isEnabled() and a.text() == tr("trans.resume", n=n, total=LINES), a and a.text()
    assert item(tr("trans.to_ko"))[0] is None
    done = set(run().job.done)
    (tmp / "asked.txt").write_text("")
    a.trigger()
    assert wait(lambda: run().job.state == "done" and len(run().job.done) == LINES), (run().job.state, len(run().job.done))
    assert len(done) == n and len(asked()) == LINES - n, (n, len(asked()))       # 끝난 줄은 다시 묻지 않는다
    pump(2.0)
    # 다 끝난 번역이 선택돼 있으면: 회색 + 까닭
    a, _m = item(tr("trans.to_ko"))
    assert a is not None and not a.isEnabled() and a.toolTip() == tr("trans.complete.d"), a.toolTip()
    assert item(resume)[0] is None

    # 멈춘 영상을 다시 열어도 이어서
    open_("b")
    n = start_and_stop()
    open_("a")
    open_("b")
    assert wait(lambda: item(resume)[0] is not None), [x.text() for x in item(resume)[1].actions()]
    a, _m = item(resume)
    assert a.isEnabled() and a.text() == tr("trans.resume", n=n, total=LINES)

    # 원문 파일이 없어졌다: 누를 수 없고 까닭이 보인다(오류 없이)
    (tmp / "b.en.srt").rename(tmp / "b.gone")
    a, _m = item(resume)
    assert not a.isEnabled() and a.toolTip() == tr("trans.nosource.d")
    open_("a")
    # 원문이 바뀌었다: 옛 번역과 섞지 않고 처음부터, 그렇다고 알린다
    write_srt("b", word="changed")
    w.open_paths([str(tmp / "b.mp4")])
    assert wait(lambda: item(resume)[0] is not None and item(resume)[0].isEnabled())
    said = []
    say = w.say
    w.say = lambda m: (said.append(m), say(m))
    (tmp / "asked.txt").write_text("")
    item(resume)[0].trigger()
    assert wait(lambda: run().job.state == "done" and len(run().job.done) == LINES)
    assert len(asked()) == LINES and tr("trans.changed") in said, (len(asked()), said)
    assert all("changed" in c[2] for c in run().job.cues)


def download_scene(tmp, w, open_, item, wait, pump, run):
    """동의 창 → 받기 실패 → 「다시 시도」 → 진행 중 「취소」 → 다시 「내려받기」(이어받기) → 번역 시작"""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from oneview import subtrans
    from oneview.ui import subtransui
    from oneview.ui.i18n import tr

    data = os.urandom(3 << 20)
    ranges, fail = [], [True]

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if fail:
                fail.clear()
                self.send_response(500)
                self.end_headers()
                return
            start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
            ranges.append(start)
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            try:
                for i in range(start, len(data), 1 << 18):
                    self.wfile.write(data[i:i + (1 << 18)])
                    time.sleep(0.25)
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # 진짜 내려받기 코드를 그대로 쓰고 주소·크기·확인값만 작은 것으로
    subtrans.download = functools.partial(subtrans.download, url=f"http://127.0.0.1:{server.server_port}/m",
                                          sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    subtrans.MODEL_SIZE = len(data)
    real_ready = subtrans.model_ready
    subtrans.model_ready = lambda path=None, size=len(data): real_ready(path, size)
    part = subtrans.model_path().with_name(subtrans.MODEL_NAME + ".part")
    click = lambda b: QTest.mouseClick(b, Qt.LeftButton)
    dialog = lambda: subtransui._dialog

    open_("a")
    item(tr("trans.to_ko"))[0].trigger()
    assert wait(lambda: dialog() is not None and dialog().isVisible()) and not part.exists() and not ranges
    d = dialog()
    assert d.b_yes.text() == tr("trans.model.yes") and not d.bar.isVisible()
    click(d.b_yes)
    assert wait(lambda: d.b_yes.isVisible() and d.b_yes.text() == tr("trans.model.retry"))
    assert d.status.text() == tr("trans.model.err.net")
    click(d.b_yes)                                        # 다시 시도
    assert wait(lambda: d.got > 0 and d.bar.isVisible() and d.bar.value() > 0) and not d.b_yes.isVisible()
    click(d.b_no)                                         # 받는 중 취소
    assert not d.isVisible() and wait(lambda: not d.thread.is_alive())
    have = part.stat().st_size
    assert 0 < have < len(data) and not subtrans.model_path().exists()

    item(tr("trans.to_ko"))[0].trigger()                  # 다시: 새 동의 창
    assert wait(lambda: dialog() is not d and dialog().isVisible())
    d = dialog()
    assert d.b_yes.isVisible() and d.b_yes.text() == tr("trans.model.yes")
    click(d.b_yes)
    assert wait(lambda: subtrans.model_path().exists() and not d.isVisible())
    assert ranges[-1] == have and subtrans.model_path().read_bytes() == data       # 받은 만큼부터 이어받았다
    assert wait(lambda: run() is not None and run().job.state == "done")            # 받자마자 번역


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
