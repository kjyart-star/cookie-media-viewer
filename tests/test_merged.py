"""함께 들어온 기능이 맞물리는 곳: 끌어 옮기기 × 되살리기(ui/session) × 간략히 보기 × 번역 × 업데이트."""
import os
import stat
import sys
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.ui import actions as AC
from oneview.ui import movectl, windows
from oneview.ui.actions import KM
from test_dragmove import _slow_copy, _wait, env  # noqa: F401  (env 는 fixture)
from test_session import _video, clips, png, run  # noqa: F401  (clips 는 fixture)

SHOW = "pump(1.5); emit([state(w) for w in windows.all_windows()])"


def test_moved_folder_and_viewer_file_come_back_at_the_new_place(tmp_path, clips):
    """탭(지금·안 보는 것)·다른 창의 뷰어 파일이 든 폴더를 옮기자마자 끄고 다시 켠다"""
    m = tmp_path / "m"
    (m / "dest").mkdir(parents=True)
    for n in ("a", "b"):
        png(m / "vid" / "in" / f"{n}.png")
    _video(m / "vid" / "v.mp4")
    before = run(tmp_path, f"""
m = Path({str(m)!r})
b = win.browser
win.show_browser(m / "vid" / "in"); assert wait(settled)
b.view.setCurrentIndex(b.model.index(1)); pump(0.2)
b.new_tab(m / "vid"); assert wait(settled); pump(0.2)
other = windows.open_new(win)
other.open_paths([str(m / "vid" / "v.mp4")])
assert wait(lambda: other.canvas.player(0) is not None and other.canvas.player(0).has_media)
other.sync.pause(); other.sync.seek_frame(30); pump(1.0)
emit(state(other)["slots"])
assert win.mover.start([[m / "vid"]], m / "dest")
win.mover.job.thread.join(20); win.mover._finish()      # 되감기(seek)가 끝나기 전에 곧바로 끈다
""")[0]
    moved = m / "dest" / "vid"
    assert (moved / "v.mp4").exists() and before["0"]["frame"] == 30
    first, second = run(tmp_path, SHOW)[0]
    assert first["tabs"] == [str(moved / "in"), str(moved)] and first["folder"] == str(moved)
    assert second["mode"] == "viewer" and second["slots"] == before
    third = run(tmp_path, "b = win.browser; b._switch_tab(0); assert wait(settled); pump(0.3); emit(state(win))")[0]
    assert third["sel"] == ["b.png"] and third["cur"] == "b.png"


@pytest.mark.parametrize("fullscreen", [False, True])
def test_quit_in_compact_view_comes_back_normal(tmp_path, clips, fullscreen):
    before = run(tmp_path, f"""
win.resize(1100, 720); pump(0.2)
win.open_paths([str(Path({str(clips)!r}) / "a.mp4")])
assert wait(lambda: win.canvas.player(0) is not None and win.canvas.player(0).has_media)
win.sync.pause(); pump(0.5)
emit(state(win))
win.compact.enter(); pump(0.5); assert win.compact.on
if {fullscreen}:
    win.toggle_fullscreen(); pump(1.0)
""")[0]
    after = run(tmp_path, "pump(1.0); emit(state(win)); emit([win.menuBar().isVisibleTo(win), win.statusbar.isVisibleTo(win)])")
    assert after[0]["mode"] == "viewer" and not after[0]["compact"] and not after[0]["full"]
    assert after[0]["geo"] == before["geo"] and after[0]["sb"] == before["sb"] and after[1][1]


def test_quit_while_translating(tmp_path, clips, monkeypatch):
    if sys.platform != "darwin":
        pytest.skip("실행 가능한 가짜 서버(shebang)가 필요")
    from oneview import subtrans
    from test_subtrans import FAKE

    slow = FAKE.replace("    def do_POST(self):\n", "    def do_POST(self):\n        time.sleep(120)\n")
    (tmp_path / "fake.py").write_text(slow, encoding="utf-8")
    fake = tmp_path / "llama-server"
    fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path / "fake.py"}" "$@"\n', encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("ONEVIEW_LLAMA_SERVER", str(fake))
    (clips / "a.en.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nwhat is this\n\n", encoding="utf-8")
    pid = run(tmp_path, f"""
from oneview import subtrans
from oneview.ui import subtransui
model = subtrans.model_path()
model.parent.mkdir(parents=True, exist_ok=True)
with open(model, "wb") as f:
    f.truncate(subtrans.MODEL_SIZE)
win.open_autoplay = False
win.open_paths([str(Path({str(clips)!r}) / "a.mp4")])
p = lambda: win.canvas.player(0)
assert wait(lambda: p() is not None and p().has_media and not p().subs.busy and p().tracks("sub"))
pump(0.8)
subtransui.translate(win)
assert wait(lambda: subtrans.SERVER.proc is not None and subtransui._runs[p()].job.state == "run")
emit(subtrans.SERVER.proc.pid)
""")[0]
    with pytest.raises(ProcessLookupError):
        for _ in range(100):
            os.kill(pid, 0)
            time.sleep(0.05)
    st = run(tmp_path, "pump(1.5); from oneview.ui import subtransui; emit(state(win)); "
             "emit([r.job.state for r in subtransui._runs.values()])")
    assert st[0]["mode"] == "viewer" and list(st[0]["slots"]) == ["0"] and st[1] == []


def test_ctrl_z_does_one_thing_on_each_screen(env, monkeypatch):     # noqa: F811
    """윈도우 키: Ctrl+Z = 썸네일 화면은 옮기기 되돌리기, 뷰어는 좌우 뒤집기, 보드는 보드 되돌리기"""
    monkeypatch.setattr(AC, "KEY_OS", "win")     # Ctrl+Z = 좌우 뒤집기는 윈도우 키 표
    monkeypatch.setattr(KM, "_idx", None)
    monkeypatch.setattr(KM, "over", {p: {} for p in AC.PRESETS})
    preset = KM.preset
    KM.set_preset(AC.DEFAULT_PRESET)
    try:
        assert KM.keys("flip_h") == KM.keys("file_undo") == KM.keys("board_undo") == ["Ctrl+Z"]
        w, did = env.w, []
        monkeypatch.setattr(w.canvas, "flip_horizontal", lambda: did.append("flip"))
        monkeypatch.setattr(w.mover, "undo", lambda: did.append("files"))
        env.onto("ai", "a.png")

        def press(widget):
            did.clear()
            widget.setFocus()
            QTest.keyClick(widget, Qt.Key_Z, Qt.ControlModifier)
            QApplication.processEvents()
            return list(did)

        assert press(env.b.view) == ["files"]
        w.show_viewer()
        QApplication.processEvents()
        assert w.mode == "viewer"
        assert press(w.canvas) == ["flip"]
        w.show_board()
        monkeypatch.setattr(w.board, "step_undo", lambda: did.append("board"))
        assert press(w.board) == ["board"]
    finally:
        KM.set_preset(preset)
        KM._idx = None


def test_move_finishing_while_asked_leaves_nothing_pending(env, monkeypatch):     # noqa: F811
    w = env.w
    _slow_copy(env, monkeypatch)

    def answer_after_finish(_parent):
        assert _wait(lambda: w.mover.job is None, 20)
        return "wait"

    monkeypatch.setattr(movectl, "ask_quit", answer_after_finish)
    assert w.mover.may_close("quit")          # 이미 끝났으니 바로 닫아도 된다
    assert w.mover._pending is None


def test_cancel_after_wait_keeps_the_window(env, monkeypatch):     # noqa: F811
    w = env.w
    _slow_copy(env, monkeypatch)
    answers = iter(["wait", "stay"])
    monkeypatch.setattr(movectl, "ask_quit", lambda _p: next(answers))
    assert not w.close() and not w.close()
    assert _wait(lambda: w.mover.job is None, 30)
    QTest.qWait(100)
    assert not w._closed


def test_update_waits_for_the_move_then_goes_on(env, monkeypatch):     # noqa: F811
    """업데이트 직전에 「끝난 뒤 닫기」: 옮기기가 끝나면 그냥 끄지 않고 업데이트를 이어서 한다"""
    _slow_copy(env, monkeypatch)
    monkeypatch.setattr(movectl, "ask_quit", lambda _p: "wait")
    went, quit_ = [], []
    monkeypatch.setattr(windows, "quit_all", lambda: quit_.append(1))
    assert not windows.confirm_all(then=lambda: went.append(1))
    assert not went
    assert _wait(lambda: went, 20) and not quit_


def test_tree_expansion_follows_a_moved_folder(env):     # noqa: F811
    """펼쳐 둔 폴더를 옮기면 왼쪽 트리에서도 새 자리에서 펼쳐져 있고, 저장되는 펼침 목록도 새 경로다"""
    media = env.media
    (media / "other" / "deep" / "leaf").mkdir(parents=True)
    w, side = env.w, env.b.sidebar
    w.browser.add_favorite(media)

    def item(p):
        return side.find_item(p, sec="fav")

    for p in (media, media / "other", media / "other" / "deep", media / "ai"):
        assert _wait(lambda: item(p) is not None), p
        side.tree.expand(item(p).index())
    assert _wait(lambda: item(media / "other" / "deep" / "leaf") is not None)
    assert w.mover.start([[media / "other"]], media / "ai")
    env.settle()
    new = media / "ai" / "other"
    assert _wait(lambda: item(new / "deep" / "leaf") is not None), side.open_state()
    opened = {path for sec, path in side.open_state() if sec == "fav"}
    assert {str(new), str(new / "deep")} <= opened and str(media / "other") not in opened
    assert str(media / "other" / "deep") not in opened
