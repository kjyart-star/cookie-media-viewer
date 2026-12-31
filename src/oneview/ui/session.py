"""끝낸 상태 그대로 다시 열기: 창마다 폴더 탭·화면·뷰어의 파일·보드·펼친 폴더를 설정의 JSON 한 덩이(`session`)에 둔다.

- 저장: 1.5초마다 모아서(바뀐 때만), 창을 닫을 때, 종료(⌘Q·업데이트) 직전. 갑자기 꺼져도 직전 상태가 남는다.
- 되살리기: 지금 탭만 바로 읽고, 경로 확인은 작업 스레드에서. 「없다」가 분명할 때만 뺀다(gone).
- 앱이 start() 를 부른 뒤에만 저장한다(점검 스크립트가 만든 창은 건드리지 않는다)."""
from __future__ import annotations

import json
import os
import stat
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import shiboken6
from PySide6.QtCore import QByteArray, QObject, Qt, QTimer, Signal

from ..canvas import LAYOUTS, MAX_SLOTS
from ..media import Sequence, detect_sequence
from . import board, windows

KEY = "session"
VERSION = 1
SAVE_MS = 1500
# 윈도우 네트워크 오류(서버·공유가 지금 응답하지 않음): 「없다」로 치지 않는다
_NET_ERRORS = {53, 59, 64, 67, 121, 1231, 1232}
TRY = "session_try"        # 되살리기를 시작했고 아직 STABLE_MS 를 넘기거나 정상으로 끝나지 못했다는 표시
STABLE_MS = 15000
_marked = False

_timer: QTimer | None = None
_bridge = None
_held = 0
_last = ""


# ---------- 「없어졌는가」 (작업 스레드에서) ----------
def gone(path, want_dir: bool = False) -> bool:
    """분명히 없을 때만 True: 그 드라이브 자체가 없거나, 상위는 읽히는데 그것이 없다. 권한·입출력 오류는 False."""
    p = Path(path)
    try:
        st = os.stat(p)
    except FileNotFoundError as e:
        return _surely_missing(p, e)
    except NotADirectoryError:
        return True
    except (OSError, ValueError):
        return False
    return want_dir and not stat.S_ISDIR(st.st_mode)


def _surely_missing(p: Path, err: OSError) -> bool:
    if getattr(err, "winerror", None) in _NET_ERRORS:
        return False
    parent = p.parent
    if parent == p:                 # 드라이브 뿌리가 없다
        return True
    try:
        with os.scandir(parent) as it:
            next(it, None)
    except FileNotFoundError as e:
        return _surely_missing(parent, e)
    except NotADirectoryError:
        return True
    except OSError:
        return False
    return True


class _Bridge(QObject):
    done = Signal(object, object)       # (GUI 스레드에서 부를 함수, 결과)

    def __init__(self):
        super().__init__()
        self.done.connect(self._call, Qt.QueuedConnection)

    def _call(self, fn, result):
        fn(result)


def _in_thread(work, then):
    """work() 를 데몬 스레드에서(응답 없는 드라이브여도 종료를 막지 않는다), 결과는 GUI 스레드의 then 으로"""
    global _bridge
    if _bridge is None:
        _bridge = _Bridge()
    bridge = _bridge

    def run():
        try:
            r = work()
        except Exception:       # noqa: BLE001 — 확인 실패는 「모름」
            r = None
        try:
            bridge.done.emit(then, r)
        except RuntimeError:    # 앱이 끝나는 중
            pass

    threading.Thread(target=run, name="oneview-session", daemon=True).start()


# ---------- 저장 ----------
def start():
    """이때부터 저장한다(되살리기를 마친 뒤에 부른다)"""
    global _timer, _last
    if _timer is None:
        _timer = QTimer()
        _timer.setInterval(SAVE_MS)
        _timer.timeout.connect(save_now)
    _last = ""
    _timer.start()


def settle(cfg):
    """되살린 뒤 무사히 돌았거나 정상으로 끝났다: 표시를 지운다(이 프로세스가 남긴 것만)"""
    global _marked
    if _marked:
        _marked = False
        cfg.remove(TRY)
        cfg.sync()


def save_now(force: bool = False):
    """바뀐 때만 쓴다. force(끌 때): 그대로여도 쓰고 디스크까지. 주기 저장은 sync 하지 않는다(화면이 멈칫한다)."""
    global _last
    if _timer is None or _held:
        return
    ws = [w for w in windows.all_windows() if not w._closed]
    if not ws:
        return
    text = json.dumps({"v": VERSION, "windows": [capture(w) for w in ws]}, separators=(",", ":"))
    if force or text != _last:
        _last = text
        ws[-1].cfg.setValue(KEY, text)
        if force:
            ws[-1].cfg.sync()


@contextmanager
def hold():
    """한꺼번에 끝내는 동안: 지금 상태를 남기고, 창이 하나씩 닫히며 덮어쓰지 않게 한다"""
    global _held
    save_now(force=True)
    for w in windows.all_windows()[-1:]:
        settle(w.cfg)
    _held += 1
    try:
        yield
    finally:
        _held -= 1


def capture(w) -> dict:
    b = w.browser
    cur = w.boards.current
    pend = w.session_boards or {}
    files = [str(x.path) for x in w.boards.boards() if x.path is not None]
    files += [f for f in pend.get("files", []) if f not in files]
    return {
        "geo": bytes(w.geometry_state().toBase64()).decode(),
        "sb": [b.sidebar_on, b.sidebar_w],
        "mode": w.mode,
        "seq": w.seq_mode,
        "tab": b.tab_i,
        "tabs": b.tab_states(),
        "tree": b.sidebar.open_state(),
        "viewer": _capture_viewer(w),
        "boards": {"files": files, "cur": str(cur.path) if cur.path is not None else pend.get("cur")},
    }


def _capture_viewer(w) -> dict | None:
    if w.mode != "viewer":
        return None
    if w.session_viewer is not None:        # 아직 확인 중: 받은 그대로 남긴다
        return w.session_viewer["data"]
    c = w.canvas
    out = {"layout": c.layout, "active": c.active_slot, "from_board": w._from_board, "slots": {}}
    if w.model_path is not None:
        out["model"] = str(w.model_path)
        return out
    for i, p in enumerate(c.players()):
        if p is None or p.source is None:
            continue
        src = p.source
        seq = isinstance(src, Sequence)
        d = {"p": str(src.path_for(src.first) if seq else src), "seq": seq, "off": w.sync.offsets[i],
             "f": p.frame, "t": p.time_pos, "fps": p.fps}
        rp = w.session_pos.get(i)
        if rp is not None:
            source, saved, done_at = rp
            if source == src and (done_at is None or time.monotonic() < done_at + 1.0):
                d["f"], d["t"] = saved["f"], saved["t"]      # 아직 그 위치로 가는 중
            else:
                del w.session_pos[i]
        out["slots"][str(i)] = d
    return out


# ---------- 읽기 ----------
def _paths(v) -> list[str]:
    return [x for x in v if isinstance(x, str) and x] if isinstance(v, list) else []


def _num(v, default=0):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and -1e12 < v < 1e12 else default


def _tab(d) -> dict | None:
    if not isinstance(d, dict) or not isinstance(d.get("f"), str) or not d["f"]:
        return None
    cur = d.get("cur")
    return {"f": d["f"], "back": _paths(d.get("back")), "fwd": _paths(d.get("fwd")), "sel": _paths(d.get("sel")),
            "cur": cur if isinstance(cur, str) else None, "scroll": int(_num(d.get("scroll"))), "sm": bool(d.get("sm"))}


def _viewer(d) -> dict | None:
    if not isinstance(d, dict):
        return None
    out = {"layout": d.get("layout") if d.get("layout") in LAYOUTS else "single",
           "active": max(0, min(MAX_SLOTS - 1, int(_num(d.get("active"))))),
           "from_board": bool(d.get("from_board")), "slots": {}}
    if isinstance(d.get("model"), str):
        out["model"] = d["model"]
    slots = d.get("slots")
    for k, s in (slots.items() if isinstance(slots, dict) else ()):
        if k.isdigit() and int(k) < MAX_SLOTS and isinstance(s, dict) and isinstance(s.get("p"), str):
            out["slots"][k] = {"p": s["p"], "seq": bool(s.get("seq")), "off": int(_num(s.get("off"))),
                               "f": int(_num(s.get("f"))), "t": float(_num(s.get("t"))),
                               "fps": float(_num(s.get("fps"), 24.0))}
    return out


def load(cfg) -> list[dict]:
    """저장해 둔 창 목록. 없거나 깨졌거나 모르는 버전이면 빈 목록"""
    try:
        data = json.loads(str(cfg.value(KEY, "") or ""))
        if data["v"] != VERSION:
            return []
        out = []
        for d in data["windows"]:
            tabs = [t for t in map(_tab, d.get("tabs") or []) if t]
            boards = d.get("boards") if isinstance(d.get("boards"), dict) else {}
            sb = d.get("sb")
            tree = d.get("tree")
            out.append({
                "geo": d.get("geo") if isinstance(d.get("geo"), str) else "",
                "sb": (bool(sb[0]), max(140, min(480, int(_num(sb[1], 220))))) if isinstance(sb, list) and len(sb) == 2 else None,
                "mode": d.get("mode") if d.get("mode") in ("viewer", "browser", "board") else "browser",
                "seq": bool(d.get("seq")),
                "tab": int(_num(d.get("tab"))),
                "tabs": tabs,
                "tree": [(x[0], x[1]) for x in tree if isinstance(x, list) and len(x) == 2
                         and all(isinstance(y, str) for y in x)] if isinstance(tree, list) else [],
                "viewer": _viewer(d.get("viewer")),
                "boards": {"files": _paths(boards.get("files")),
                           "cur": boards.get("cur") if isinstance(boards.get("cur"), str) else None},
            })
        return out
    except Exception:       # noqa: BLE001 — 깨진 값은 무시하고 보통처럼 켠다
        return []


# ---------- 되살리기 ----------
def restore(first, make_window, opening: bool = False) -> bool:
    """저장해 둔 창들을 되살린다(first 가 첫 창, 나머지는 make_window). opening 이면 파일·폴더를 열며 켠 것:
    마지막 창의 화면은 그것이 차지하므로 탭·보드만. 되살릴 것이 없으면 False."""
    global _marked
    states = load(first.cfg)
    if states:
        again = first.cfg.contains(TRY)
        first.cfg.setValue(TRY, 1)
        first.cfg.sync()                     # 곧바로 죽어도 남게
        _marked = True
        QTimer.singleShot(STABLE_MS, lambda: settle(first.cfg))
        if again:                            # 지난번에는 되살린 직후 죽거나 멈췄다: 파일·보드는 열지 않고 탭만
            for st in states:
                st["viewer"], st["boards"], st["mode"] = None, {"files": [], "cur": None}, "browser"
    for n, st in enumerate(states):
        w = first if n == 0 else make_window()
        if st["geo"]:
            w.restore_geometry_state(QByteArray.fromBase64(st["geo"].encode()))
        if n:
            w.show()
        _restore_window(w, st, screen=not (opening and n == len(states) - 1))
    if len(states) > 1:
        w.raise_()
        w.activateWindow()
    return bool(states)


def _restore_window(w, st: dict, screen: bool):
    b = w.browser
    if st["sb"]:
        on, b.sidebar_w = st["sb"]
        b.set_sidebar(on, save=False)
        w._layout_split()
    b.sidebar.restore_open(st["tree"])
    mode = st["mode"] if screen else "viewer"
    if screen and st["seq"]:
        w.set_seq_mode(True)
    if st["tabs"]:
        i = max(0, min(st["tab"], len(st["tabs"]) - 1))
        tabs = list(b.restore_tabs(st["tabs"], i, hidden=mode != "browser"))
        for t in tabs:
            _check_tab(w, t)
    elif screen and mode == "browser":
        w.show_start()
    if st["boards"]["files"]:
        _restore_boards(w, st["boards"])
    if not screen:
        return
    if mode == "browser" and st["tabs"]:
        w.show_browser_screen()
    elif mode == "board":
        w.show_board()
    elif mode == "viewer":
        _restore_viewer(w, st["viewer"])


def _check_tab(w, t):
    folder = t.folder

    def then(missing):
        if missing and shiboken6.isValid(w) and not w._closed:
            w.browser.drop_tab(t, folder)

    _in_thread(lambda: gone(folder, want_dir=True), then)


def _restore_boards(w, data: dict):
    pend = w.session_boards = dict(data)
    files = data["files"]

    def then(missing):
        if not shiboken6.isValid(w) or w._closed or w.session_boards is not pend:
            return
        w.session_boards = None
        bt = w.boards
        mine = bt.current if bt.current.items() or bt.current.path else None   # 그사이 사용자가 만지던 보드
        keep = w.cfg.value("board_recent", [])
        for f, lost in zip(files, missing or [False] * len(files)):
            if not lost:
                bt.open_file(f)
        w.cfg.setValue("board_recent", keep)      # 되살리기는 「최근 보드」 순서를 바꾸지 않는다
        if mine is not None:
            bt.select(bt.boards().index(mine))
        elif data["cur"] is None:
            if bt.current.path is not None:
                bt.new_tab()                      # 끌 때 보던 것은 빈 보드
        else:
            for i, x in enumerate(bt.boards()):
                if x.path is not None and str(x.path) == data["cur"]:
                    bt.select(i)

    def check():
        lost = [gone(f) for f in files]
        for f, x in zip(files, lost):
            if not x:
                board.probe(f)          # 보드 안의 그림까지 여기서 확인: 응답 없는 드라이브가 화면을 멈추지 않게
        return lost

    _in_thread(check, then)


def _restore_viewer(w, v: dict | None):
    w.show_viewer()
    if not v or not (v["slots"] or v.get("model")):
        return
    items = {"m": {"p": v["model"]}} if v.get("model") else dict(v["slots"])
    pend = w.session_viewer = {"data": v, "left": len(items), "loaded": 0}
    if not v.get("model"):
        w.canvas.set_layout(v["layout"])
    w._from_board = v["from_board"]
    for key, s in items.items():
        _in_thread(lambda s=s: _find(s), lambda src, key=key, s=s: _open_slot(w, pend, key, s, src))


def _find(s: dict):
    """(작업 스레드) 열 대상: 없어졌으면 False"""
    p = Path(s["p"])
    if gone(p):
        return False
    if s.get("seq"):
        try:
            return detect_sequence(p) or p
        except OSError:
            return p
    return p


def _open_slot(w, pend: dict, key: str, s: dict, src):
    if not shiboken6.isValid(w) or w._closed or w.session_viewer is not pend:
        return                          # 그사이 사용자가 다른 것을 열었거나 화면을 옮겼다
    pend["left"] -= 1
    if src:
        pend["loaded"] += 1
        if key == "m":
            w.session_viewer = None
            w._show_model(src)
        else:
            i = int(key)
            w.canvas.load(i, src, s["fps"])
            w.sync.offsets[i] = s["off"]
            w.session_pos[i] = [src, s, None]
            w._later(i, lambda i=i, src=src, s=s: _seek(w, i, src, s), wait=60.0)
            if isinstance(src, Sequence):
                w.controls.set_fps(s["fps"])
            if i == pend["data"]["active"]:
                w.follow_restored(src)
    if pend["left"]:
        return
    w.session_viewer = None
    if not pend["loaded"]:
        if w.browser.folder is not None:
            w.show_browser_screen()      # 열었던 파일이 모두 없어졌다
        else:
            w.show_start()
        return
    if key != "m":
        if w.canvas.player(pend["data"]["active"]) is not None:
            w.canvas.set_active_slot(pend["data"]["active"])
        w.canvas.fit()
        w.sync.pause()


def _seek(w, i: int, src, s: dict):
    p = w.canvas.player(i)
    if p is None or p.source != src:
        return
    if not p.is_still:
        # 프레임 사이 시각이면 mpv 는 다음 프레임을 보인다(sync.seek_frame 과 같음). 소리는 시각 그대로
        p.seek(s["t"] if p.audio_only else max(0.0, s["f"] - 0.25) / p.fps)
    w.session_pos[i] = [src, s, time.monotonic()]


def open_external(w, paths: list, new_tab: bool):
    """밖에서 온 파일·폴더 열기. 켜면서 폴더를 열 때(new_tab)는 되살린 탭을 덮지 않고 그 폴더의 탭(없으면 새 탭)에"""
    if new_tab and len(paths) == 1 and w.folder_open == "thumbs" and w.browser.folder is not None and Path(paths[0]).is_dir():
        w.browser.show_in_tab(Path(paths[0]))
    elif new_tab and not any(Path(p).is_dir() for p in paths):
        # 파일을 열며 켰다(맥은 되살린 뒤에 신호가 온다): 되살린 비교 화면에 섞지 않고 한 장 보기로
        w.stop_and_clear()
        w.canvas.set_layout("single")
    w.open_paths(paths)
