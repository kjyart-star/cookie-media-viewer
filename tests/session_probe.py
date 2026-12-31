"""test_session.py 가 별도 프로세스로 돌린다: 앱을 main() 처럼 켜고(wire_open), 시킨 일을 한 뒤 끝낸다.

사용: session_probe.py <설정 json> — {"code": 켠 뒤 실행할 파이썬, "args": 명령행 인자, "end": quit|close|kill, "slow": [응답 없는 경로]}
code 안에서 app, win, windows, pump, wait, state, emit(값) 을 쓴다. kill 은 저장 주기를 기다린 뒤 READY 를 쓰고 죽기를 기다린다."""
import faulthandler
import json
import os
import sys
import threading
import time
from pathlib import Path

faulthandler.dump_traceback_later(60, exit=True)
opts = json.loads(sys.argv[1])

_stat, _scandir = os.stat, os.scandir
_slow = set(opts.get("slow", []))


def _hang(p):
    if str(p) in _slow:
        threading.Event().wait()       # 끝내 답이 없는 드라이브


def stat(p, *a, **k):
    if threading.current_thread() is not threading.main_thread():
        _hang(p)
    elif str(p) in _slow:
        print("GUI-STAT", p, flush=True)      # 화면 스레드가 응답 없는 경로를 읽으면 안 된다
    return _stat(p, *a, **k)


def scandir(p="."):
    _hang(p)
    return _scandir(p)


os.stat, os.scandir = stat, scandir

from PySide6.QtCore import QTimer  # noqa: E402

from oneview.__main__ import make_app, wire_open  # noqa: E402

app = make_app()
from oneview.media import Sequence  # noqa: E402
from oneview.ui import session, windows  # noqa: E402
from oneview.ui.main_window import MainWindow  # noqa: E402


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def wait(cond, sec=15.0):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def settled():
    ws = windows.all_windows()
    return all(not w.browser._loading or str(w.browser.folder) in _slow for w in ws) and \
        all(w.session_viewer is None and w.session_boards is None and not w._pending for w in ws)


def emit(v):
    print("OUT " + json.dumps(v), flush=True)


def state(w):
    b = w.browser
    if b.folder is not None:
        b._tab_capture()
    cur = b.current_item()
    slots = {}
    for i, p in enumerate(w.canvas.players()):
        if p is not None and p.source is not None:
            s = p.source
            slots[i] = {"name": (s.prefix + "*") if isinstance(s, Sequence) else s.name, "frame": p.frame, "paused": bool(p.paused)}
    tree = sorted(x[1] for x in b.sidebar.open_state())
    return {"mode": w.mode, "seq": w.seq_mode, "tab": b.tab_i,
            "tabs": [str(t.folder) for t in b.tabs if t.folder is not None],
            "bar": [b.tabbar.tabText(i) for i in range(b.tabbar.count())],
            "folder": str(b.folder) if b.folder else None,
            "sel": sorted(i.path.name for i in b.selected_items()), "cur": cur.path.name if cur else None,
            "scroll": b.view.verticalScrollBar().value(),
            "back": [str(p) for p in b._back], "fwd": [str(p) for p in b._fwd],
            "layout": w.canvas.layout, "slots": slots, "playing": w.sync.playing,
            "boards": [str(x.path) if x.path else None for x in w.boards.boards()],
            "board_cur": str(w.board.path) if w.board.path else None,
            "geo": [w.width(), w.height()], "sb": [b.sidebar_on, b.sidebar_w], "tree": tree,
            "full": w.isFullScreen(), "compact": w.compact.on}


t0 = time.perf_counter()
win = MainWindow()
win.show()
wire_open(app, win, opts.get("args", []), **({"first": False} if opts.get("second") else {}))
t_shown = time.perf_counter() - t0


def run():
    wait(settled)
    pump(0.2)
    g = {"app": app, "win": win, "windows": windows, "session": session, "pump": pump, "wait": wait,
         "state": state, "emit": emit, "settled": settled, "Path": Path, "t_shown": t_shown}
    try:
        exec(opts.get("code", ""), g)
        end = opts.get("end", "quit")
        if end == "kill":
            pump(session.SAVE_MS / 1000 * 2 + 0.3)
            print("READY", flush=True)
            time.sleep(60)
        if end == "close":          # 창을 하나씩 닫아 끝낸다
            for w in windows.all_windows():
                w.close()
                pump(0.1)
        app.quit()                  # ⌘Q 와 같은 QEvent.Quit
    except BaseException:
        import traceback

        traceback.print_exc()
        os._exit(3)


QTimer.singleShot(0, run)
app.exec()
print("END", flush=True)
os._exit(0)     # 해석기 정리 중 앱 필터가 내는 잡음(이 기능과 무관)은 건너뛴다. 저장은 종료 이벤트에서 끝났다
