"""윈도우 「휴지통으로 이동」 점검: 실제 휴지통을 쓰므로 CI 러너의 임시 파일로만 돌린다(윈도우 전용).

    uv run python scripts/wintrashcheck.py [--out build/trashcheck] [--only 이름,이름]

경우마다 새 프로세스에서 앱 창을 띄워 실제 진입 경로(Delete 키·우클릭 메뉴·trash_selected·trash_folder)를 부르고
확인 창만 「예」로 바꾼다. 본 것: 원래 자리에서 없어졌는가, 휴지통($Recycle.Bin)에 원래 경로로 남았는가,
되살릴 수 있는가, 앱이 뭐라고 알렸는가, 실패면 누가 잡고 있었는가. 하나라도 기대와 다르면 1 로 끝난다."""
import argparse
import ctypes
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

if sys.platform != "win32" or not os.environ.get("GITHUB_ACTIONS"):
    sys.exit("윈도우 CI 러너에서만 돌린다(실제 휴지통을 쓴다)")

sys.stdout.reconfigure(encoding="utf-8")
ap = argparse.ArgumentParser()
ap.add_argument("--out", default="build/trashcheck")
ap.add_argument("--only", default="")
ap.add_argument("--child", help=argparse.SUPPRESS)
args = ap.parse_args()

# 이름: 기대(ok = 휴지통으로 가고 되살아남, keep = 옮기지 못하고 그대로이며 실패를 알림, cancel = 취소라 아무 일 없음)
CASES = {
    "plain_ascii": "ok", "plain_korean": "ok", "plain_space": "ok", "plain_long": "any", "plain_slash": "ok",
    "plain_readonly": "ok", "plain_drive_d": "ok",
    "open_video_thumbs": "ok", "open_video_panel": "ok", "open_video_paused": "ok", "open_image_thumbs": "ok",
    "open_image_panel": "ok", "open_seq_thumbs": "ok", "open_audio_thumbs": "ok", "open_model_thumbs": "ok",
    "switched_panel": "ok", "thumbs_busy": "ok", "thumbs_done": "ok",
    "folder_busy": "ok", "folder_sub": "ok", "folder_tree_expanded": "ok", "folder_current": "ok", "folder_with_open_file": "ok",
    "nobin_subst": "keep", "nobin_unc": "keep",
    "key_grid": "ok", "key_tree_focus": "any", "menu_thumb": "ok", "menu_panel": "ok", "menu_tree": "ok",
    "cancel_open_video": "cancel",
}


def long_(p) -> str:
    s = os.path.abspath(str(p))
    return s if s.startswith("\\\\") else "\\\\?\\" + s


def exists(p) -> bool:
    return os.path.exists(long_(p))


def in_bin(orig):
    """휴지통의 $I(원래 경로 기록)·$R(내용). 없으면 None"""
    want = os.path.normcase(os.path.abspath(str(orig)))
    root = Path(os.path.splitdrive(want)[0] + "\\") / "$Recycle.Bin"
    for sid in root.glob("*"):
        try:
            names = [n for n in os.listdir(sid) if n.startswith("$I")]
        except OSError:
            continue
        for n in names:
            try:
                b = (sid / n).read_bytes()
                if struct.unpack_from("<q", b)[0] != 2:
                    continue
                length = struct.unpack_from("<i", b, 24)[0]
                path = b[28:28 + 2 * length].decode("utf-16-le").rstrip("\0")
            except (OSError, struct.error, UnicodeError):
                continue
            if os.path.normcase(path) == want:
                return sid / n, sid / ("$R" + n[2:])
    return None


def lock_code(p) -> int:
    """지우기 권한으로 열어 본다(바꾸는 것 없음). 0 = 아무도 안 막음, 32 = 다른 손잡이가 쥐고 있음"""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    h = k.CreateFileW(long_(p), 0x00010000, 7, None, 3, 0x02000000, None)
    if h == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error()
    k.CloseHandle(ctypes.c_void_p(h))
    return 0


def rename_code(p) -> int:
    """이름을 바꿨다 되돌려 본다. 0 = 됨, 아니면 윈도우 오류 코드"""
    try:
        os.rename(long_(p), long_(p) + ".probe")
    except OSError as e:
        return e.winerror or -1
    os.rename(long_(p) + ".probe", long_(p))
    return 0


# ---------------------------------------------------------------- 자식: 한 경우
def child(name: str):
    work = Path(os.environ["CMV_TRASH_WORK"])
    tmp = Path(tempfile.mkdtemp(prefix="wintrash-"))
    os.environ.update(CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1",
                      **{f"ONEVIEW_{k}_DIR": str(tmp / k) for k in ("SETTINGS", "THUMB", "CACHE")})
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    os.environ.update(MESA_GL_VERSION_OVERRIDE="4.1", MESA_GLSL_VERSION_OVERRIDE="410")
    import PySide6
    shutil.copy(Path(PySide6.__file__).parent / "opengl32sw.dll", tmp / "opengl32.dll")     # GPU 없는 러너: llvmpipe
    ctypes.WinDLL(str(tmp / "opengl32.dll"))
    from PySide6.QtCore import QFile, QItemSelectionModel, Qt, QTimer
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMenu

    from oneview import __main__ as entry
    app = entry.make_app(sys.argv[:1])
    from oneview.ui import fileops
    from oneview.ui.i18n import tr
    from oneview.ui.main_window import MainWindow

    res = {"name": name, "calls": [], "notices": [], "notes": []}

    def pump(sec=0.3):
        end = time.time() + sec
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def wait(cond, sec=20.0):
        end = time.time() + sec
        while time.time() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.005)
        return False

    # ---- 만들 파일 ----
    def video(p: Path, frames=480):
        fr = b"FRAME\n" + bytes([120]) * (64 * 48) + bytes([128]) * (32 * 24 * 2)
        p.write_bytes(b"YUV4MPEG2 W64 H48 F24:1 Ip A1:1 C420\n" + fr * frames)      # 확장자가 mp4 여도 내용으로 읽는다
        return p

    def image(p: Path):
        img = QImage(64, 48, QImage.Format_RGB32)
        img.fill(QColor("#3366aa"))
        assert img.save(str(p))
        return p

    def audio(p: Path):
        with wave.open(str(p), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(8000)
            f.writeframes(b"\0\0" * 80000)
        return p

    def model(p: Path):
        p.write_text("solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\n"
                     "endloop\nendfacet\nendsolid t\n")
        return p

    # ---- 시스템 호출 감시 ----
    answer = [True]
    fileops.confirm = lambda *a, **k: answer[0]
    fileops.warn = lambda _p, text: res["notices"].append(text)
    real = fileops.trash

    def spy(p):
        p = Path(p)
        before = lock_code(p)
        out = real(p)
        c = {"path": str(p), "app_says": bool(out), "exists_after": exists(p), "lock_before": before}
        if c["exists_after"]:
            c["lock_after"], c["rename"] = lock_code(p), rename_code(p)
            f = QFile(str(p))
            c["retry_ok"] = bool(f.moveToTrash())
            c["error"] = "" if c["retry_ok"] else f"{f.error()} {f.errorString()}"
            if p.is_dir():
                c["locked_inside"] = [x.name for x in p.rglob("*") if x.is_file() and lock_code(x)]
        res["calls"].append(c)
        return out

    fileops.trash = spy

    w = MainWindow()
    w.resize(1200, 750)
    w.show()
    pump(0.5)
    b, pb = w.browser, w.panel.br
    b.notice.connect(res["notices"].append)
    pb.notice.connect(res["notices"].append)

    def show(folder):
        w.show_browser(folder)
        assert wait(lambda: not b._loading and b.folder == Path(folder) and b.model.items), f"목록 없음: {folder}"
        pump(0.3)

    def select(br, p: Path):
        def row():
            for n, it in enumerate(br.model.items):
                if it.path == p or (it.seq is not None and p in [it.seq.path_for(i) for i in it.seq.numbers]):
                    return n
            return None
        assert wait(lambda: row() is not None), f"목록에 없음: {p.name} {[i.name for i in br.model.items]}"
        ix = br.model.index(row())
        br.view.selectionModel().select(ix, QItemSelectionModel.ClearAndSelect)
        br.view.selectionModel().setCurrentIndex(ix, QItemSelectionModel.NoUpdate)
        br.view.scrollTo(ix)
        pump(0.1)
        return ix

    def open_(p: Path, playing=None):
        w.open_paths([p])
        if p.suffix == ".stl":
            assert wait(lambda: w.model_view is not None and w.model_view.model is not None), "3D 를 못 열었다"
        else:
            ready = (lambda x: x.source is not None) if p.suffix == ".wav" else (lambda x: x.has_media)      # 소리는 화면이 없다
            assert wait(lambda: any(x is not None and ready(x) for x in w.canvas.players())), \
                f"뷰어가 못 열었다(GL={w.canvas._ready})"
        if playing is True:
            w.sync.play()
        elif playing is False:
            w.sync.pause()
        pump(1.0)
        res["notes"].append(f"열림, 잠금={lock_code(p)}")

    def menu_trash(build):
        """우클릭 메뉴를 띄우고(exec 는 막힌다) 그 안에서 「휴지통으로 이동」을 누른다"""
        def pick():
            m = next((x for x in app.allWidgets() if isinstance(x, QMenu) and x.isVisible() and x.actions()), None)
            if m is None:
                return QTimer.singleShot(100, pick)
            a = next((x for x in m.actions() if x.text() == tr("br.menu.trash")), None)
            res["notes"].append(f"메뉴 항목={a is not None and a.isEnabled()}")
            m.close()
            if a is not None and a.isEnabled():
                a.trigger()

        QTimer.singleShot(200, pick)
        build()

    d = work / name
    d.mkdir(parents=True, exist_ok=True)
    other = image(d / "other.png")
    target = None

    if name.startswith("plain_") or name.startswith("nobin_"):
        fname = {"plain_korean": "결전 컷 (1).png", "plain_space": "a  b c.png"}.get(name, "a.png")
        if name == "plain_long":
            deep = d
            for i in range(5):
                deep = deep / (f"{i}" + "x" * 60)
            os.makedirs(long_(deep))
            image(d / "a.png")
            target = deep / "a.png"
            os.replace(d / "a.png", long_(target))
        elif name == "plain_drive_d":
            dd = Path(os.environ["RUNNER_TEMP"]) / "cmvtrash-d"
            dd.mkdir(parents=True, exist_ok=True)
            target = image(dd / "a.png")
        elif name.startswith("nobin_"):
            image(d / "a.png")
            if name == "nobin_subst":
                subprocess.run(["subst", "Q:", str(d)], check=True)
                target = Path("Q:\\a.png")
            else:
                drive, rest = os.path.splitdrive(str(d))
                target = Path(f"\\\\localhost\\{drive[0]}$" + rest) / "a.png"
        else:
            target = image(d / fname)
        if name == "plain_readonly":
            os.chmod(target, stat.S_IREAD)
        if name == "plain_long":        # 격자가 긴 경로를 못 열 수 있어 시스템 호출만
            fileops.trash(target)
        else:
            path = str(target).replace("\\", "/") if name == "plain_slash" else str(target)
            show(Path(path).parent)
            select(b, Path(path))
            b.trash_selected()
    elif name.startswith(("open_", "cancel_")):
        parts = name.split("_")
        kind = parts[2 if parts[0] == "cancel" else 1]
        if kind == "video":
            target = video(d / "영상 clip.mp4")
        elif kind == "image":
            target = image(d / "그림.png")
        elif kind == "seq":
            for i in range(1, 6):
                image(d / f"seq_{i:04d}.png")
            target = d / "seq_0001.png"
            w.set_seq_mode(True)
        elif kind == "audio":
            target = audio(d / "소리.wav")
        else:
            target = model(d / "모델.stl")
        open_(target, playing=False if parts[-1] == "paused" else True if parts[-1] == "panel" else None)
        answer[0] = not name.startswith("cancel_")
        if name.endswith(("_panel", "_paused")):
            assert wait(lambda: w.panel.ready)
            select(pb, target)
            pb.trash_selected()
        else:
            show(d)
            select(b, target)
            b.trash_selected()
        if name.startswith("cancel_"):
            res["still_open"] = any(x is not None and x.source is not None for x in w.canvas.players())
    elif name == "switched_panel":
        target = video(d / "a.mp4")
        nxt = video(d / "b.mp4")
        open_(target, playing=True)
        open_(nxt, playing=True)
        assert wait(lambda: w.panel.ready)
        select(pb, target)
        pb.trash_selected()
    elif name.startswith("thumbs_"):
        vids = [video(d / f"v{i:02d}.mp4", 48) for i in range(12)]
        show(d)
        if name == "thumbs_done":
            pump(8)
        else:
            pump(0.2)
        target = vids[0]
        select(b, target)
        b.trash_selected()
    elif name.startswith("folder_"):
        sub = d / "하위 폴더"
        sub.mkdir()
        video(sub / "v.mp4", 48)
        image(sub / "i.png")
        target = sub
        if name == "folder_busy":
            for i in range(24):
                video(sub / f"v{i:02d}.mp4", 48)
            show(sub)
            pump(0.2)
            b.sidebar.trash_folder(sub)
        elif name == "folder_sub":
            show(d)
            pump(2)
            select(b, sub)
            b.trash_selected()
        elif name == "folder_tree_expanded":
            (sub / "deeper").mkdir()
            show(sub)
            pump(2)
            show(d)
            pump(1)
            b.sidebar.trash_folder(sub)
        elif name == "folder_current":
            show(sub)
            pump(3)
            b.sidebar.trash_folder(sub)
        else:
            open_(sub / "v.mp4", playing=True)
            show(d)
            select(b, sub)
            b.trash_selected()
    else:                               # 진입 경로
        target = image(d / "entry.png")
        if name == "key_grid":
            show(d)
            select(b, target)
            b.view.setFocus()
            QTest.keyClick(b.view, Qt.Key_Delete)
        elif name == "key_tree_focus":
            show(d)
            select(b, target)
            b.sidebar.tree.setFocus()
            QTest.keyClick(b.sidebar.tree, Qt.Key_Delete)
        elif name == "menu_thumb":
            show(d)
            ix = select(b, target)
            menu_trash(lambda: b._menu(b.view.visualRect(ix).center()))
        elif name == "menu_panel":
            open_(other)
            w.set_panel(True)
            assert wait(lambda: w.panel.ready)
            ix = select(pb, target)
            menu_trash(lambda: pb._menu(pb.view.visualRect(ix).center()))
        else:
            target = d / "폴더"
            target.mkdir()
            show(d)
            menu_trash(lambda: b.sidebar._fav_menu(str(target)).exec())
    pump(1.0)

    res["target"] = str(target)
    res["exists"] = exists(target)
    found = None if res["exists"] else in_bin(target)
    res["in_bin"] = found is not None
    res["restored"] = False
    if found:
        info, data = found
        os.rename(long_(data), long_(target))
        os.remove(long_(info))
        res["restored"] = exists(target)
    if name == "nobin_subst":
        subprocess.run(["subst", "Q:", "/d"], check=False)
    print("RESULT " + json.dumps(res, ensure_ascii=False), flush=True)
    os._exit(0)


# ---------------------------------------------------------------- 부모
def judge(expect: str, r: dict) -> bool:
    said_ok = any(c["app_says"] for c in r["calls"])
    said_fail = any(not c["app_says"] for c in r["calls"])
    if expect == "ok":
        return not r["exists"] or r["restored"] and r["in_bin"] and said_ok
    if expect == "keep":
        return r["exists"] and said_fail and not said_ok
    if expect == "cancel":
        return r["exists"] and not r["calls"] and r.get("still_open", False)
    return r["restored"] or (r["exists"] and not said_ok)       # any: 옮겨지거나, 아니면 실패라고 알려야 한다


def verdict(expect, r) -> bool:
    if expect == "ok":
        return r["in_bin"] and r["restored"] and all(c["app_says"] for c in r["calls"])
    return judge(expect, r)


def main() -> int:
    from PySide6.QtCore import QFile

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path.home() / "cmvtrash"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    env = dict(os.environ, CMV_TRASH_WORK=str(work))
    raw = QFile.moveToTrash(str(work / "없는 파일"))
    print(f"QFile.moveToTrash(없는 파일) -> {type(raw).__name__} {raw!r}  bool={bool(raw)}", flush=True)
    only = [x for x in args.only.split(",") if x]
    rows, bad = [], 0
    for name, expect in CASES.items():
        if only and name not in only:
            continue
        try:
            p = subprocess.run([sys.executable, __file__, "--child", name], env=env, capture_output=True, timeout=120,
                               encoding="utf-8", errors="replace")
            line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
        except subprocess.TimeoutExpired:
            p, line = None, None
        if line is None:
            why = "시간 초과" if p is None else (p.stderr or p.stdout).strip().splitlines()[-1:]
            print(f"ERROR {name}: {why}", flush=True)
            if p is not None:
                print(p.stderr[-2000:], flush=True)
            rows.append((name, expect, "점검 오류", str(why)))
            bad += 1
            continue
        r = json.loads(line[7:])
        ok = verdict(expect, r)
        bad += not ok
        print(("PASS " if ok else "FAIL ") + json.dumps(r, ensure_ascii=False), flush=True)
        c = r["calls"]
        fails = [x for x in c if x["exists_after"]]
        detail = (f"없어짐={not r['exists']} 휴지통={r['in_bin']} 되살림={r['restored']} "
                  f"호출={len(c)} 앱이 성공이라 함={sum(x['app_says'] for x in c)} 실제 남음={len(fails)}")
        if fails:
            f = fails[0]
            detail += f" 잠금={f['lock_before']} 이름바꾸기={f.get('rename')} 재시도={f.get('retry_ok')} {f.get('error', '')}"
            if f.get("locked_inside"):
                detail += f" 안에서 잠긴 것={f['locked_inside']}"
        rows.append((name, expect, "통과" if ok else "실패", detail))
    table = "\n".join(["| 경우 | 기대 | 결과 | 상세 |", "|---|---|---|---|", *(f"| {' | '.join(r)} |" for r in rows)])
    (out / "result.md").write_text(table + "\n", encoding="utf-8")
    print(table)
    print(f"실패 {bad} / {len(rows)}")
    shutil.rmtree(work, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    if args.child:
        child(args.child)
    else:
        raise SystemExit(main())
