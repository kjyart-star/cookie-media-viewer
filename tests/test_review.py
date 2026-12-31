"""독립 검토에서 나온 결함들(옮기기·되살리기·번역)을 다시 내지 않게."""
import io
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
from PySide6.QtWidgets import QApplication

from oneview import filemove as FM
from oneview import subtrans
from oneview.ui import fileops, movectl, session, subtransui, windows
from oneview.ui.i18n import tr
from test_dragmove import _FakePlayer, _slow_copy, _wait, env  # noqa: F401  (env 는 fixture)
from test_session import _video, clips, png, run  # noqa: F401  (clips 는 fixture)


# ---------- 2. 옮긴 결과 알림 ----------
def test_partly_removed_original_does_not_invite_deleting_the_copy(env):     # noqa: F811
    env.w.mover._tell(0, [], [("a.png", "leftover")], False, "mv.moved", env.media / "ai")
    assert tr("mv.err.leftover") in env.warned[0] and tr("mv.kept") not in env.warned[0]


def test_failure_notice_comes_before_close_when_done(env, monkeypatch):     # noqa: F811
    order = []

    def warn(_parent, _text):                 # 진짜 알림 창처럼 그 동안 이벤트가 돈다
        QApplication.processEvents()
        order.append("warn")

    monkeypatch.setattr(fileops, "warn", warn)
    monkeypatch.setattr(windows, "quit_all", lambda: order.append("quit"))
    monkeypatch.setattr(FM, "_copy_file", lambda *a: (_ for _ in ()).throw(PermissionError(13, "x")))
    assert env.w.mover.start([[env.media / "a.png"]], env.media / "ai", FM.COPY)
    env.w.mover._pending = "quit"
    assert _wait(lambda: "quit" in order)
    assert order == ["warn", "quit"]


def test_windows_readonly_folder_is_removed_after_the_copy(tmp_path, monkeypatch):
    """윈도우는 읽기 전용 표시가 붙은 폴더를 rmdir 하지 못한다"""
    (tmp_path / "d" / "sub").mkdir(parents=True)
    items = FM.scan(tmp_path / "d")
    os.chmod(tmp_path / "d" / "sub", 0o500)
    real = os.rmdir

    def rmdir(p, *a, **k):
        if not os.stat(p).st_mode & stat.S_IWUSR:
            raise PermissionError(13, "read-only", str(p))
        real(p, *a, **k)

    monkeypatch.setattr(FM.sys, "platform", "win32")
    monkeypatch.setattr(FM.os, "rmdir", rmdir)
    try:
        assert FM._remove_source(tmp_path / "d", items) and not (tmp_path / "d").exists()
    finally:
        monkeypatch.undo()
        if (tmp_path / "d" / "sub").exists():
            os.chmod(tmp_path / "d" / "sub", 0o700)


# ---------- 4. 맥의 「삭제 금지」 ACL ----------
@pytest.mark.skipif(sys.platform != "darwin", reason="맥 ACL")
def test_folder_with_deny_delete_acl_can_be_copied(tmp_path):
    src, dest = tmp_path / "Pictures", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("a")
    subprocess.run(["chmod", "+a", "everyone deny delete", str(src)], check=True)
    try:
        rep = FM.run(FM.build([[src]], dest, FM.COPY))
        assert not rep.failed and (dest / "Pictures" / "a.txt").read_text() == "a", rep.failed
    finally:
        subprocess.run(["chmod", "-R", "-N", str(tmp_path)], check=False)


# ---------- 6. 옮기는 동안 새로 연 것 ----------
def test_reopen_does_not_replace_what_was_opened_meanwhile(env, monkeypatch):     # noqa: F811
    c = env.w.canvas
    slots = {0: _FakePlayer(env.media / "a.png")}
    loaded = []
    monkeypatch.setattr(c, "player", lambda i: slots.get(i))
    monkeypatch.setattr(c, "players", lambda: [slots.get(i) for i in range(4)])
    monkeypatch.setattr(env.w, "clear_slot", lambda i: slots.pop(i))
    monkeypatch.setattr(c, "load", lambda i, src, fps: loaded.append((i, src)))
    monkeypatch.setattr(env.w, "_slots_changed", lambda: None)
    rows = env.w.mover._release([env.media / "a.png"])
    slots[0] = _FakePlayer(env.media / "b.png")          # 그사이 같은 칸에 다른 것
    env.w.mover._reopen(rows, lambda _p: None)
    assert loaded == []
    slots.clear()
    slots[0] = _FakePlayer(env.media / "a.png")
    rows = env.w.mover._release([env.media / "a.png"])
    env.w.stop_and_clear()                               # 그사이 비웠거나 새로 열었다(칸이 비어 있어도)
    slots.clear()
    env.w.mover._reopen(rows, lambda _p: None)
    assert loaded == []


# ---------- 8. 끄는 동안 디스크를 거듭 읽지 않는다 ----------
def test_drag_over_one_folder_looks_at_the_disk_once(env, monkeypatch, tmp_path):     # noqa: F811
    out = [png_(tmp_path / "out" / f"{i}.png") for i in range(5)]
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(p)) for p in out])
    builds, isdirs = [], []
    real_build, real_isdir = FM.build, os.path.isdir
    monkeypatch.setattr(FM, "build", lambda *a: (builds.append(1), real_build(*a))[1])
    monkeypatch.setattr(os.path, "isdir", lambda p: (str(p).startswith(str(tmp_path / "out")) and isdirs.append(1), real_isdir(p))[1])
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent

    vp = env.b.view.viewport()
    p = vp.mapTo(env.w, env.rect("ai").center())
    args = (Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    h = env.w.windowHandle()
    QApplication.sendEvent(h, QDragEnterEvent(p, *args))
    for i in range(10):
        QApplication.sendEvent(h, QDragMoveEvent(p + QPoint(i % 3, 0), *args))
    assert env.w.mover.marked is not None
    assert len(builds) == 1 and len(isdirs) <= 3 * len(out), (len(builds), len(isdirs))    # 옛 코드는 움직일 때마다


def png_(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


# ---------- 9. 다른 디스크를 가리키는 링크 폴더 ----------
def test_link_to_another_disk_copies(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    (base / "usb").mkdir()
    (base / "a.txt").write_text("a")
    os.symlink(base / "usb", base / "link", target_is_directory=True)
    monkeypatch.setattr(FM, "_device", lambda p: 2 if str(p).startswith(str(base / "usb")) else 1)
    assert FM.wants_copy(base / "a.txt", base / "link", FM.AUTO)


# ---------- 10. 주기 저장은 sync 하지 않는다 ----------
def test_periodic_save_does_not_force_the_disk(monkeypatch):
    calls = []

    class Cfg:
        def setValue(self, *a):
            calls.append("set")

        def sync(self):
            calls.append("sync")

    class W:
        _closed, cfg = False, Cfg()

    monkeypatch.setattr(session, "_timer", object())
    monkeypatch.setattr(session, "_last", "")
    monkeypatch.setattr(session.windows, "all_windows", lambda: [W()])
    monkeypatch.setattr(session, "capture", lambda w: {})
    session.save_now()
    assert calls == ["set"]


# ---------- 11. 준비 단계의 취소 ----------
def test_cancel_stops_the_preparation(tmp_path, monkeypatch):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    for i in range(200):
        (src / f"{i}.txt").write_text("a")
    prog = FM.Progress()
    seen = []
    real = os.lstat

    def lstat(p, *a, **k):
        if str(p).startswith(str(src) + os.sep):
            seen.append(p)
            prog.cancel.set()
        return real(p, *a, **k)

    units = FM.build([[src]], dest, FM.COPY)
    monkeypatch.setattr(FM.os, "lstat", lstat)
    rep = FM.run(units, prog)
    assert rep.cancelled and len(seen) < 10 and not list(dest.iterdir()), len(seen)


def test_cancel_stops_looking_for_thumbnails(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    for i in range(50):
        (tmp_path / "src" / f"{i}.png").write_text("a")
    looked = []
    monkeypatch.setattr(movectl, "_thumb_base", lambda p: looked.append(p))
    cancel = threading.Event()
    cancel.set()
    movectl.thumb_keys([FM.Unit([tmp_path / "src"], tmp_path, True)], cancel)
    assert not looked


# ---------- 5·12·13. 번역 ----------
def test_model_download_does_not_start_translation_on_another_video(monkeypatch):
    asked = []
    monkeypatch.setattr(subtransui.subtrans, "model_ready", lambda: False)
    monkeypatch.setattr(subtransui, "ask_model", lambda _w, then: asked.append(then))

    class Subs:
        video = Path("a.mp4")

    class P:
        load_id, subs = 1, Subs()

    p = P()
    subtransui.translate(None, p, {"codec": "subrip"})
    p.load_id = 2                                        # 받는 동안 다른 영상을 열었다
    asked[0]()
    assert len(asked) == 1


def test_cancelled_download_writes_nothing_more(tmp_path, monkeypatch):
    cancel = threading.Event()

    class Resp(io.BytesIO):
        status, reads = 200, 0

        def read(self, n=-1):
            Resp.reads += 1
            if Resp.reads == 2:
                cancel.set()                             # 받는 동안 취소(곧 새 받기가 같은 파일을 잇는다)
            return b"x" * 100 if Resp.reads < 4 else b""

    monkeypatch.setattr(subtrans.urllib.request, "urlopen", lambda *a, **k: Resp())
    with pytest.raises(subtrans.Cancelled):
        subtrans.download(tmp_path / "m", "http://x/m", "0" * 64, 1000, cancel=cancel)
    assert (tmp_path / "m.part").stat().st_size == 100


def test_stop_during_start_leaves_no_server(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEVIEW_CACHE_DIR", str(tmp_path / "cache"))
    real = subprocess.Popen
    made, spawning = [], threading.Event()

    def popen(cmd, *a, **k):
        p = real(cmd, *a, **k)
        if cmd[0] == sys.executable:
            made.append(p)
            spawning.set()
            time.sleep(0.5)                               # 띄웠지만 아직 손에 쥐기 전
        return p

    monkeypatch.setattr(subtrans.subprocess, "Popen", popen)
    s = subtrans.Server([sys.executable, "-c", "import time; time.sleep(60)"], model=tmp_path / "m.gguf")
    cancel = threading.Event()
    result = []

    def go():
        try:
            s.ensure(cancel)
        except BaseException as e:  # noqa: BLE001
            result.append(type(e).__name__)

    t = threading.Thread(target=go, daemon=True)
    t.start()
    assert spawning.wait(10)
    s.stop()                                              # 종료하는 중: 돌아온 뒤에는 남는 것이 없어야 한다
    try:
        assert made[0].poll() is not None
    finally:
        made[0].kill()
        t.join(10)
    assert result == ["Cancelled"]


# ---------- 3. 되살리다 죽는 반복 ----------
def test_crash_after_restore_brings_only_tabs_next_time(tmp_path, clips):     # noqa: F811
    run(tmp_path, f"""
m = Path({str(clips)!r})
win.show_browser(m); assert wait(settled)
win.open_paths([str(m / "a.mp4")])
assert wait(lambda: win.canvas.player(0) is not None and win.canvas.player(0).has_media)
""")
    st = run(tmp_path, "pump(1.0); emit(state(win))", end="kill")[0]     # 되살린 직후 죽었다
    assert st["mode"] == "viewer"
    st = run(tmp_path, "pump(1.0); emit(state(win))")[0]
    assert st["mode"] == "browser" and st["folder"] == str(clips) and not st["slots"]
    # 정상으로 끝냈으면 표시가 지워진다 / 15초를 넘겨 살아 있어도
    run(tmp_path, f"""
win.open_paths([str(Path({str(clips)!r}) / "a.mp4")])
assert wait(lambda: win.canvas.player(0) is not None and win.canvas.player(0).has_media)
""")
    assert run(tmp_path, "pump(1.0); emit(state(win))")[0]["mode"] == "viewer"
    run(tmp_path, "session.settle(win.cfg)", end="kill")
    assert run(tmp_path, "pump(1.0); emit(state(win))")[0]["mode"] == "viewer"


def test_slow_drive_picture_does_not_freeze_board_restore(tmp_path):
    m = tmp_path / "m"
    png(m / "a.png")
    png(m / "slow" / "s.png")
    board = tmp_path / "b.cmvboard"
    run(tmp_path, f"""
win.show_board()
win.board.add_paths([Path({str(m / "a.png")!r}), Path({str(m / "slow" / "s.png")!r})])
pump(1.0)
assert win.board.save_to(Path({str(board)!r}))
""")
    slow = m / "slow" / "s.png"
    t0 = time.monotonic()
    st = run(tmp_path, """
import time
assert wait(lambda: len(win.board.items()) == 2, 20), len(win.board.items())
emit(sorted((i.name, i.missing) for i in win.board.items()))
""", slow=[slow])
    assert st[0] == [["a.png", False], ["s.png", True]] and time.monotonic() - t0 < 40


# ---------- 7. 맥: 비교 화면에서 끝낸 뒤 더블클릭으로 켜기 ----------
def test_file_opened_at_start_shows_alone(tmp_path, clips):     # noqa: F811
    run(tmp_path, f"""
m = Path({str(clips)!r})
win.open_paths([str(m / "a.mp4"), str(m / "b.mp4")])
win.canvas.set_layout("side")
assert wait(lambda: all(p.has_media for p in win.canvas.players()[:2]))
""")
    st = run(tmp_path, f"""
session.open_external(win, [{str(clips / "a.mp4")!r}], True)
assert wait(lambda: win.canvas.player(0) is not None and win.canvas.player(0).has_media)
pump(1.5); emit(state(win))
""")[0]
    assert st["mode"] == "viewer" and st["layout"] == "single" and list(st["slots"]) == ["0"], st


# ---------- 1. 두 번째 프로세스(윈도우) ----------
def test_second_instance_does_not_restore_or_save(tmp_path, clips):     # noqa: F811
    run(tmp_path, f"w2 = windows.open_new(win); pump(0.3); win.show_browser(Path({str(clips)!r})); assert wait(settled)")
    st = run(tmp_path, "emit(len(windows.all_windows())); pump(2.0)", second=True)
    assert st == [1]
    assert run(tmp_path, "emit(len(windows.all_windows()))") == [2]       # 처음 것의 상태는 그대로


def test_instance_waits_for_an_exiting_one(monkeypatch):
    from oneview import __main__ as M

    answers = [True, True, False]
    closed = []
    monkeypatch.setattr(M, "_create_mutex", lambda: (len(closed) + 1, answers.pop(0)))
    monkeypatch.setattr(M, "_close_mutex", closed.append)
    handle, first = M._claim_instance(wait=2.0)
    assert first and handle == 3 and closed == [1, 2]
    monkeypatch.setattr(M, "_create_mutex", lambda: (9, True))
    assert M._claim_instance(wait=0.2)[1] is False


def test_opening_a_file_never_waits_and_only_an_update_waits_long(tmp_path, monkeypatch):
    from oneview import __main__ as M
    from oneview.ui.settings import make_settings
    from oneview.updater import UPDATE_MARK

    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path))
    assert M._instance_wait(["a.mp4"]) == 0.0 and M._instance_wait([]) == 1.0
    cfg = make_settings()
    cfg.setValue(UPDATE_MARK, time.time())
    cfg.sync()
    assert M._instance_wait(["a.mp4"]) == 0.0
    assert M._instance_wait([]) == 3.0 and M._instance_wait([]) == 1.0          # 표시는 한 번만
    monkeypatch.setattr(M, "_create_mutex", lambda: (1, True))
    monkeypatch.setattr(M.time, "sleep", lambda _s: pytest.fail("파일을 열 때는 기다리지 않는다"))
    assert M._claim_instance(M._instance_wait(["a.mp4"]))[1] is False


def test_quit_saves_even_without_changes(tmp_path, clips):     # noqa: F811
    run(tmp_path, f"""
win.show_browser(Path({str(clips)!r})); assert wait(settled)
pump(session.SAVE_MS / 1000 * 2 + 0.2)
win.cfg.setValue("session", "overwritten by someone else"); win.cfg.sync()
""")
    assert run(tmp_path, "emit(state(win))")[0]["folder"] == str(clips)
