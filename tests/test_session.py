"""끝낸 상태 그대로 다시 열기(ui/session): 별도 프로세스로 실제로 켰다 끄고 다시 켠다."""
import configparser
import json
import os
import shutil
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

from oneview.ui import session

HERE = Path(__file__).resolve().parent


def env_for(tmp: Path) -> dict:
    env = dict(os.environ, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1", PYTHONPATH=str(HERE.parent / "src"),
               ONEVIEW_SETTINGS_DIR=str(tmp / "cfg"), ONEVIEW_THUMB_DIR=str(tmp / "thumbs"),
               ONEVIEW_CACHE_DIR=str(tmp / "cache"), PYTHONIOENCODING="utf-8")
    env.pop("QT_QPA_PLATFORM", None)          # 다른 시험이 남긴 offscreen 대신 숨김 모드의 실제 창
    if sys.platform == "win32":
        env.setdefault("QT_OPENGL", "software")    # GPU 없는 CI: 뷰어를 되살리는 시험이 GL 문맥을 얻게
    return env


def run(tmp: Path, code: str = "emit(state(win))", end: str = "quit", args=(), slow=(), second=False, shown=False) -> list:
    """앱을 한 번 켰다 끈다. emit 한 값들을 돌려준다. second: 이미 켜져 있을 때의 두 번째 프로세스처럼"""
    opts = json.dumps({"code": code, "end": end, "args": [str(a) for a in args], "slow": [str(s) for s in slow],
                       "second": second})
    cmd = [sys.executable, str(HERE / "session_probe.py"), opts]
    if end == "kill":
        p = subprocess.Popen(cmd, env=env_for(tmp), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             encoding="utf-8")
        lines = []
        for line in p.stdout:
            lines.append(line)
            if line.startswith("READY"):
                break
        p.kill()                       # 강제 종료: closeEvent 없이
        p.wait(10)
        assert lines and lines[-1].startswith("READY"), lines
        out = "".join(lines)
    else:
        env = env_for(tmp)
        if shown:
            env["CMV_TEST_HIDE"] = "0"          # CI 러너에서만(test_open_argument_keeps_tabs)
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        assert r.returncode == 0 and "END" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
        assert "Traceback" not in r.stderr, r.stderr[-3000:]
        out = r.stdout
    assert "GUI-STAT" not in out, out
    return [json.loads(x[4:]) for x in out.splitlines() if x.startswith("OUT ")]


def png(path: Path, hue=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(64, 48, QImage.Format_RGB32)
    img.fill(QColor.fromHsv(hue % 360, 200, 200))
    assert img.save(str(path))


@pytest.fixture
def media(tmp_path):
    m = tmp_path / "m"
    for n in range(3):
        for i in range(60 if n == 1 else 3):
            png(m / f"d{n}" / f"f{i:03d}.png", i * 20)
    (m / "d1" / "sub" / "leaf").mkdir(parents=True)
    return m


# 탭 3개: d0, d1(선택·스크롤), d2(뒤로 기록). 지금 탭 = d1
SETUP = """
b = win.browser
m = Path({m!r})
def go(p, tab=False):
    b.new_tab(p) if tab else win.show_browser(p)
    assert wait(lambda: b.folder == p and not b._loading)
go(m / "d0")
go(m / "d1", True)
go(m, True)
go(m / "d2")
b._switch_tab(1); assert wait(settled); pump(0.3)
from PySide6.QtCore import QItemSelectionModel as SM
sm = b.view.selectionModel()
b.view.setCurrentIndex(b.model.index(41))
sm.select(b.model.index(41), SM.ClearAndSelect)
sm.select(b.model.index(42), SM.Select)
b.view.verticalScrollBar().setValue(b.view.verticalScrollBar().maximum() // 2)
win.resize(900, 600)      # CI 화면(1024x768) 안에 드는 크기: 더 크면 되살릴 때 Qt 가 화면에 맞춰 줄인다
b.sidebar_w = 260; win._layout_split()
pump(0.3)
emit(state(win))
"""
KEEP = ("mode", "tab", "tabs", "bar", "folder", "sel", "cur", "scroll", "geo", "sb")


@pytest.mark.parametrize("end", ["quit", "close", "kill"])
def test_tabs_come_back(tmp_path, media, end):
    before = run(tmp_path, SETUP.format(m=str(media)), end=end)[0]
    assert before["tabs"] == [str(media / "d0"), str(media / "d1"), str(media / "d2")] and before["tab"] == 1
    assert before["scroll"] > 0 and len(before["sel"]) == 2
    after = run(tmp_path, "pump(0.3); emit(state(win))")[0]
    assert {k: after[k] for k in KEEP} == {k: before[k] for k in KEEP}
    # 나머지 탭은 누를 때 읽고, 뒤로 기록도 그대로. 두 번째 재시작에도 같다
    third = run(tmp_path, """
b = win.browser
assert b.tabs[0].items is None and b.tabs[2].items is None
b._switch_tab(2); assert wait(settled)
emit(state(win))
b._switch_tab(1); assert wait(settled); pump(0.3)
emit(state(win))
""")
    assert third[0]["back"] == [str(media)] and third[0]["folder"] == str(media / "d2")
    assert third[1]["sel"] == before["sel"] and third[1]["scroll"] == before["scroll"]


def test_missing_folder_and_drive_are_dropped(tmp_path, media):
    run(tmp_path, SETUP.format(m=str(media)))
    cfg = tmp_path / "cfg"
    run(tmp_path, f"""
b = win.browser
for p in ({str(media / "d1" / "sub")!r},):
    b.new_tab(Path(p)); assert wait(settled)
t = b.tabs[0]
from PySide6.QtCore import QTimer
for fake in ("/Volumes/no-such-drive-cmv/x", "Z:\\\\no\\\\x"):
    b.new_tab(Path({str(media / "d0")!r})); assert wait(settled)
    b.tabs[b.tab_i].folder = Path(fake); b.folder = Path(fake)
b._switch_tab(1); assert wait(settled)
""")
    assert cfg.exists()
    shutil.rmtree(media / "d1")        # 지금 탭(d1)과 그 하위 탭이 함께 없어졌다
    st = run(tmp_path, "assert wait(lambda: len(win.browser.tabs) == 2); assert wait(settled); emit(state(win))")[0]
    assert st["tabs"] == [str(media / "d0"), str(media / "d2")] and st["folder"] in st["tabs"]
    shutil.rmtree(media)               # 모두 없어지면 기본 폴더(홈) 하나
    st = run(tmp_path, f"assert wait(lambda: win.browser.folder == Path.home()); emit(state(win))")[0]
    assert st["tabs"] == [str(Path.home())] and st["mode"] == "browser"


def test_unresponsive_folder_is_kept_and_does_not_block(tmp_path, media):
    run(tmp_path, SETUP.format(m=str(media)))
    slow = [media / "d1", media / "d2"]          # 지금 탭과 다른 탭
    out = run(tmp_path, "pump(1.0); emit(t_shown); emit(state(win))\n"
                        "b = win.browser\nb._switch_tab(0); assert wait(settled); emit(state(win))\n"
                        "b._switch_tab(1); pump(0.3); b._switch_tab(2); pump(0.3); b._switch_tab(1); b._switch_tab(0)",
              slow=slow)       # 답 없는 탭을 다시 눌러도 화면 스레드는 그 경로를 읽지 않는다(GUI-STAT)
    assert out[0] < 10
    assert out[1]["tabs"] == [str(media / f"d{n}") for n in range(3)] and out[1]["tab"] == 1
    assert out[2]["folder"] == str(media / "d0") and len(out[2]["tabs"]) == 3
    st = run(tmp_path, "win.browser._switch_tab(1); assert wait(settled); pump(0.3); emit(state(win))")[0]
    assert st["folder"] == str(media / "d1") and len(st["sel"]) == 2 and st["scroll"] > 0   # 못 읽었던 탭의 선택도 남는다


def test_gone_is_only_for_clear_answers(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    (tmp_path / "f").write_text("x")
    assert not session.gone(tmp_path / "a", want_dir=True)
    assert session.gone(tmp_path / "f", want_dir=True) and not session.gone(tmp_path / "f")
    assert session.gone(tmp_path / "b") and session.gone(tmp_path / "b" / "c") and session.gone(tmp_path / "f" / "c")
    assert session.gone("/Volumes/no-such-drive-cmv/x") and session.gone("Z:\\no\\x")

    def refuse(*_a, **_k):
        raise PermissionError()

    monkeypatch.setattr(os, "scandir", refuse)        # 상위를 못 읽으면 남긴다
    assert not session.gone(tmp_path / "b")
    monkeypatch.setattr(os, "stat", refuse)
    assert not session.gone(tmp_path / "a")


@pytest.mark.parametrize("end", ["quit", "close"])
def test_several_windows(tmp_path, media, end):
    code = f"""
m = Path({str(media)!r})
win.show_browser(m / "d0"); assert wait(settled)
for n in (1, 2):
    w = win.new_window(); w.show_browser(m / f"d{{n}}"); assert wait(settled)
emit([str(w.browser.folder) for w in windows.all_windows()])
"""
    three = run(tmp_path, code, end="quit")[0]
    assert len(three) == 3
    report = "emit([str(w.browser.folder) for w in windows.all_windows()])"
    assert run(tmp_path, report)[0] == three                  # ⌘Q: 모두
    if end == "quit":
        assert run(tmp_path, "windows.all_windows()[1].quit_app()\n" + report.replace("emit", "len"))[0:] == []
        assert run(tmp_path, report)[0] == three              # 「종료」 메뉴도
    else:
        run(tmp_path, "windows.all_windows()[1].close(); pump(0.3)")   # 하나를 닫고 ⌘Q
        assert run(tmp_path, report, end="close")[0] == [three[0], three[2]]
        assert run(tmp_path, report)[0] == [three[2]]         # 하나씩 모두 닫으면 마지막 창


def _video(path: Path):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=24:duration=3",
                    "-pix_fmt", "yuv420p", "-g", "12", str(path)], check=True)


@pytest.fixture
def clips(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    m = tmp_path / "clips"
    m.mkdir()
    _video(m / "a.mp4")
    _video(m / "b.mp4")
    for i in range(1, 25):
        png(m / "seq" / f"s_{i:04d}.png", i * 10)
    return m


def test_viewer_compare_comes_back_paused(tmp_path, clips):
    before = run(tmp_path, f"""
m = Path({str(clips)!r})
win.show_browser(m); assert wait(settled)
win.open_paths([str(m / "a.mp4"), str(m / "b.mp4")])
win.canvas.set_layout("stack")
assert wait(lambda: all(p.has_media for p in win.canvas.players()[:2]))
win.sync.pause(); win.sync.seek_frame(30); pump(1.0)
win.canvas.set_active_slot(1)
win.toggle_fullscreen(); pump(0.3)
win.sync.play(); pump(0.2); win.sync.pause(); pump(0.5)
emit(state(win))
""")[0]
    assert before["layout"] == "stack" and len(before["slots"]) == 2 and before["slots"]["0"]["frame"] >= 30
    after = run(tmp_path, "pump(1.5); emit(state(win))")[0]
    assert after["mode"] == "viewer" and after["layout"] == "stack" and not after["playing"]
    assert after["slots"] == before["slots"] and not after["full"]
    (clips / "a.mp4").unlink()                        # 한 칸의 파일만 없어졌다
    st = run(tmp_path, "pump(1.5); emit(state(win))")[0]
    assert st["mode"] == "viewer" and list(st["slots"]) == ["1"] and st["slots"]["1"] == before["slots"]["1"]
    (clips / "b.mp4").unlink()
    st = run(tmp_path, "pump(0.5); emit(state(win))")[0]
    assert st["mode"] == "browser" and st["folder"] == str(clips) and not st["slots"]


def test_sequence_screen_comes_back(tmp_path, clips):
    before = run(tmp_path, f"""
m = Path({str(clips / "seq")!r})
win.show_browser(m); assert wait(settled)
assert win.open_sequence(m / "s_0001.png")
win.set_seq_mode(True)
assert wait(lambda: win.canvas.player(0).has_media)
win.sync.pause(); win.sync.seek_frame(10); pump(1.0)
emit(state(win))
""")[0]
    after = run(tmp_path, "pump(1.5); emit(state(win))")[0]
    assert after["mode"] == "viewer" and after["seq"] and not after["playing"] and after["slots"] == before["slots"]
    assert after["slots"]["0"]["name"] == "s*" and after["slots"]["0"]["frame"] == 10


def test_boards_come_back(tmp_path, media):
    a, b = tmp_path / "a.cmvboard", tmp_path / "b.cmvboard"
    before = run(tmp_path, f"""
win.show_browser(Path({str(media / "d0")!r})); assert wait(settled)
win.show_board()
win.board.add_paths([Path({str(media / "d0" / "f000.png")!r})]); assert win.board.save_to(Path({str(a)!r}))
win.boards.new_tab(); win.board.add_memo("x") if hasattr(win.board, "add_memo") else None
win.board.add_paths([Path({str(media / "d0" / "f001.png")!r})]); assert win.board.save_to(Path({str(b)!r}))
win.boards.select(0)
emit(state(win))
""")[0]
    after = run(tmp_path, "pump(0.5); emit(state(win))")[0]
    assert after["mode"] == "board" and after["boards"] == before["boards"] == [str(a), str(b)]
    assert after["board_cur"] == str(a)
    b.unlink()
    st = run(tmp_path, "pump(0.5); emit(state(win))")[0]
    assert st["boards"] == [str(a)] and st["mode"] == "board"


def test_tree_expansion_comes_back(tmp_path, media):
    leaf = media / "d1" / "sub"
    code = f"""
s = win.browser.sidebar
win.browser.add_favorite(Path({str(media)!r}))
win.show_browser(Path({str(media / "d0")!r})); assert wait(settled)
def item(p): return s.find_item(Path(p), sec="fav")
for p in ({str(media)!r}, {str(media / "d1")!r}, {str(leaf)!r}):
    assert wait(lambda: item(p) is not None), p
    s.tree.expand(item(p).index())
pump(1.0)
emit(state(win))
"""
    before = run(tmp_path, code)[0]
    assert str(leaf) in before["tree"]
    after = run(tmp_path, "pump(2.0); emit(state(win))")[0]
    assert after["tree"] == before["tree"]


def test_open_argument_keeps_tabs(tmp_path, media):
    run(tmp_path, SETUP.format(m=str(media)))
    f = media / "d0" / "f001.png"
    try:        # 뷰어가 뜨려면 GL 이 필요하다. CI(윈도우)는 숨긴 창에 GL 문맥이 없어 창을 띄운다(러너의 빈 바탕 화면)
        st = run(tmp_path, "assert wait(lambda: win.canvas.player(0) is not None); pump(0.5); emit(state(win))", args=[f],
                 shown=sys.platform == "win32" and bool(os.environ.get("CI")))[0]
    except AssertionError as e:
        if "GL 초기화 실패" not in str(e):
            raise
        warnings.warn("GL 이 없어 파일 인자(뷰어) 부분은 건너뜀. 탭 유지는 아래에서 검사한다")
    else:
        assert st["mode"] == "viewer" and st["slots"]["0"]["name"] == "f001.png"
        assert st["tabs"] == [str(media / f"d{n}") for n in range(3)]
    extra = media / "d1" / "sub"                       # 폴더 인자: 있던 탭은 그대로, 새 탭
    st = run(tmp_path, "assert wait(settled); pump(0.5); emit(state(win))", args=[extra])[0]
    assert st["mode"] == "browser" and st["folder"] == str(extra)
    assert st["tabs"] == [str(media / f"d{n}") for n in range(3)] + [str(extra)]


@pytest.mark.parametrize("raw", ["{broken", "[]", '{"v":99,"windows":[]}', '{"v":1,"windows":[5]}',
                                 '{"v":1,"windows":[{"tabs":[{"f":3}],"viewer":{"slots":[1]},"sb":["a"]}]}'])
def test_broken_value_starts_normally(tmp_path, media, raw):
    ini = tmp_path / "cfg" / "oneview.ini"
    ini.parent.mkdir(parents=True)
    c = configparser.ConfigParser(interpolation=None)
    esc = raw.replace("\\", "\\\\").replace('"', '\\"')
    c["General"] = {"session": f'"{esc}"', "last_dir": str(media / "d0").replace("\\", "/")}
    with ini.open("w", encoding="utf-8") as f:
        c.write(f)
    st = run(tmp_path, "pump(0.3); assert wait(settled); emit(state(win))")[0]
    assert len(st["tabs"]) <= 1
    if raw != '{"v":1,"windows":[{"tabs":[{"f":3}],"viewer":{"slots":[1]},"sb":["a"]}]}':
        assert st["mode"] == "browser" and st["folder"] == str(media / "d0")
