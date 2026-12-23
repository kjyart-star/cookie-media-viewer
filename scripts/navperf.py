"""속도 측정(실제 MainWindow + QTest, 읽기 전용): 폴더 열기·파일 열기·자동 재생·화살표 넘기기·꾹 누르기.

사용(전/후 같은 스크립트):
  uv run python scripts/navperf.py run --label before --src <src경로> --json before.json --md before.md
  uv run python scripts/navperf.py run --label after  --json after.json  --md after.md      (src 생략 = 작업 트리 src)
  uv run python scripts/navperf.py --compare before.json after.json      (전/후 비교 표)
  uv run python scripts/navperf.py run --only click,play ...             (일부 시나리오만)

구조가 바뀌어도 돌도록 열기는 win.open_from_browser(entry)(없으면 open_paths), 폴더 열기는 win.show_browser(없으면 browser.navigate)를 쓴다.
각 시나리오는 별도 프로세스로 돌고, 설정·썸네일 캐시 폴더는 임시 폴더로 격리한다(시험 폴더에는 아무것도 쓰지 않는다).
측정 정의: t_draw = 새 파일의 playback-restart 이후 첫 render 를 포함한 paintGL 이 끝난 시각.
이벤트 루프 정지 = 5ms 타이머 사이 간격의 최대값.
"""
import argparse, json, os, resource, statistics, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRATCH = Path(os.environ.get("NAVPERF_SCRATCH") or Path(tempfile.gettempdir()) / "cmv-check")
DREAM = os.environ.get("CMV_DREAM_DIR", "")   # 환경변수가 없으면 이 항목은 건너뜀
DOWNLOADS = str(Path.home() / "Downloads")
TESTDIR = os.environ.get("CMV_REAL_DIR", "")   # 읽기만. 환경변수가 없으면 건너뜀
MANY500 = str(SCRATCH / "navperf/data/many500")
BIG30 = str(SCRATCH / "navperf/data/big30")
SCENARIOS = ["folder", "click", "play", "arrows", "hold"]
now = time.perf_counter


# =====================================================================
# 시나리오 프로세스
# =====================================================================
def child(scenario: str, out: str, src: str):
    os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
    os.environ["ONEVIEW_SETTINGS_DIR"] = tempfile.mkdtemp(prefix="np-cfg-")
    os.environ["ONEVIEW_THUMB_DIR"] = tempfile.mkdtemp(prefix="np-thumb-")
    sys.path.insert(0, src)
    from PySide6.QtCore import QEvent, Qt, QTimer
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from oneview.__main__ import make_app

    if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):  # 점검은 화면에 창을 띄우지 않는다(숨김 모드)
        os.environ["CMV_TEST_HIDE"] = "1"
    app = make_app()
    import importlib.util as _iu  # 비교용 옛 src 에는 testmode 가 없으므로 작업 트리의 것으로 설치한다
    _sp = _iu.spec_from_file_location("cmv_testmode", ROOT / "src/oneview/testmode.py")
    _tm = _iu.module_from_spec(_sp)
    _sp.loader.exec_module(_tm)
    _tm.install(app)
    from oneview import canvas as CV
    from oneview import player as PL
    from oneview.ui import actions as AC
    from oneview.ui import browser as BR
    from oneview.ui import thumbs as TH
    from oneview.ui.main_window import MainWindow

    RESTARTS, RENDERS, PAINTS, LOADS = [], [], [], []
    THUMB_FIRST = []  # 썸네일 그림이 실제로 칠해진 첫 시각

    _oi = PL.Player.__init__

    def _init(self, *a, **k):
        _oi(self, *a, **k)
        m = self.m

        @m.event_callback("playback-restart")
        def _r(ev, m=m):
            try:
                RESTARTS.append((now(), str(m.path)))
            except Exception:
                RESTARTS.append((now(), ""))
    PL.Player.__init__ = _init

    _or = PL.Player.render

    def _render(self, fbo, w, h, fmt):
        t = now()
        try:
            return _or(self, fbo, w, h, fmt)
        finally:
            try:
                p = str(self.m.path)
            except Exception:
                p = ""
            RENDERS.append((t, now(), p))
    PL.Player.render = _render

    _op = CV.Canvas.paintGL

    def _paint(self):
        t = now()
        _op(self)
        PAINTS.append((t, now()))
    CV.Canvas.paintGL = _paint

    _dp = BR.ThumbDelegate.paint

    def _dpaint(self, p, option, index):
        _dp(self, p, option, index)
        if not THUMB_FIRST:
            try:
                it = index.data(Qt.UserRole)
                if it.kind not in ("folder", "audio") and self.mgr.pixmap(it.req.key) is not None:
                    THUMB_FIRST.append(now())
            except Exception:
                pass
    BR.ThumbDelegate.paint = _dpaint

    if hasattr(MainWindow, "_load_entries"):
        _ole = MainWindow._load_entries

        def _cle(self, *a, **k):
            LOADS.append(now())
            return _ole(self, *a, **k)
        MainWindow._load_entries = _cle

    # ---- 이벤트 루프 정지 측정 ----
    class Jitter:
        def __init__(self):
            self.t = QTimer()
            self.t.setInterval(5)
            self.t.setTimerType(Qt.PreciseTimer)
            self.t.timeout.connect(self.tick)
            self.last = None
            self.gaps = []

        def tick(self):
            n = now()
            if self.last is not None:
                self.gaps.append((n, (n - self.last) * 1000 - 5))
            self.last = n

        def start(self):
            self.gaps, self.last = [], now()
            self.t.start()

        def stop(self):
            self.t.stop()

        def max_since(self, t0=0.0):
            g = [x for tt, x in self.gaps if tt >= t0]
            return max(g) if g else 0.0
    jit = Jitter()

    def pump(ms):
        end = now() + ms / 1000
        while now() < end:
            app.processEvents()
            time.sleep(0.001)

    def wait(cond, timeout=15.0):
        end = now() + timeout
        while now() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.0005)
        return False

    AC.KM.set_preset("potplayer")
    win = MainWindow()
    win.resize(1280, 780)
    win.show()
    win.raise_()
    win.activateWindow()
    pump(600)
    if hasattr(win, "set_policy"):
        win.set_policy("always")
    jit.start()

    # ---- 구조 공통 어댑터 ----
    def show_folder(folder: str):
        if hasattr(win, "show_browser"):
            win.show_browser(Path(folder))
        else:
            win.browser.navigate(Path(folder))

    def scan_done() -> bool:
        return not getattr(win.browser, "_loading", False) and bool(win.browser.model.items)

    def visible_media():
        """지금 화면(뷰포트)에 보이는 썸네일 대상 항목들"""
        v, m = win.browser.view, win.browser.model
        vp = v.viewport().rect()
        return [it for r, it in enumerate(m.items) if it.kind not in ("folder", "audio") and v.visualRect(m.index(r)).intersects(vp)]

    def folder_entries():
        """브라우저에 나열된 순서의 항목들(Entry)"""
        es = [it.entry for it in win.browser.model.items if getattr(it, "entry", None) is not None]
        return es

    def open_entry(e):
        if hasattr(win, "open_from_browser"):
            win.open_from_browser(e)
        else:
            win.open_paths([str(e.path)])

    cv = win.canvas

    def cur_src():
        p = cv.player(cv.active_slot)
        return p.source if p else None

    def cur_player():
        return cv.player(cv.active_slot)

    def drawn_after(t0, exp_path):
        tr = next((t for t, p in RESTARTS if t >= t0 and p == exp_path), None)
        if tr is None:
            return None
        rr = next((r for r in RENDERS if r[0] >= tr - 0.0005 and r[2] == exp_path), None)
        if rr is None:
            return None
        return next((pe for ps, pe in PAINTS if ps <= rr[1] <= pe), None) or next((pe for ps, pe in PAINTS if ps >= rr[0]), None)

    def timed_open(e, timeout=15.0):
        """e 를 open_from_browser 로 열고 첫 프레임이 그려지기까지(ms), 핸들러 블록(ms) 반환"""
        t0 = now()
        open_entry(e)
        sync = (now() - t0) * 1000
        end = now() + timeout
        td = None
        while now() < end:
            app.processEvents()
            td = drawn_after(t0, str(e.path))
            if td is not None:
                break
            time.sleep(0.0005)
        return dict(file=e.path.name, kind=e.kind, draw_ms=(td - t0) * 1000 if td else None, sync_ms=sync,
                    stall_ms=jit.max_since(t0))

    def prep_folder(folder, settle=600):
        show_folder(folder)
        wait(scan_done, 30)
        pump(settle)

    def media_rss_mb():
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / (1024 * 1024) if sys.platform == "darwin" else r / 1024

    res: dict = {}

    # ---------------- ① 폴더 열기 ----------------
    def sc_folder():
        win_ms = 10000
        warm_dir = tempfile.mkdtemp(prefix="np-warmup-")
        show_folder(warm_dir)  # 첫 화면·스레드 풀 초기화 비용을 측정에서 뺀다
        pump(800)
        for label, folder in [("DREAM", DREAM), ("테스트", TESTDIR), ("Downloads", DOWNLOADS), ("many500", MANY500)]:
            if not folder or not Path(folder).is_dir():
                continue
            other = tempfile.mkdtemp(prefix="np-empty-")
            for phase in ("cold", "warm"):
                if phase == "warm":
                    show_folder(other)
                    pump(500)
                THUMB_FIRST.clear()
                n_media = None
                tt = {}
                jit.gaps.clear()
                t0 = now()
                show_folder(folder)
                call_ms = (now() - t0) * 1000
                t_scan = t_first_item = t_all = None
                while (now() - t0) * 1000 < win_ms + {"DREAM": 12000, "Downloads": 10000}.get(label, 0):
                    app.processEvents()
                    time.sleep(0.0005)
                    if t_first_item is None and win.browser.model.items:
                        t_first_item = (now() - t0) * 1000
                    if t_scan is None and scan_done():
                        t_scan = (now() - t0) * 1000
                        mgr = TH.shared()
                        t_vis = now()
                        want = visible_media()
                        n_media = len(want)
                    if t_scan is not None and now() - t_vis > 0.3 and (not want or n_media < 3):
                        want = visible_media(); n_media = len(want); t_vis = now()
                    if t_scan is not None and n_media is not None:
                        mgr = TH.shared()
                        for it in want:
                            if it.name not in tt and mgr.pixmap(it.req.key) is not None:
                                tt[it.name] = (now() - t0) * 1000
                    if t_scan is not None and t_all is None and n_media is not None:
                        if all(mgr.pixmap(it.req.key) is not None for it in want):
                            t_all = (now() - t0) * 1000
                            if (now() - t0) * 1000 >= win_ms:
                                break
                items = win.browser.model.items
                got = sum(1 for it in items if it.kind not in ("folder", "audio") and TH.shared().pixmap(it.req.key) is not None)
                got_top = sum(1 for it in want if TH.shared().pixmap(it.req.key) is not None) if n_media else 0
                res.setdefault("folder", []).append(dict(
                    folder=label, phase=phase, items=len(items), call_ms=call_ms, first_item_ms=t_first_item,
                    scan_done_ms=t_scan, first_thumb_ms=min(tt.values()) if tt else ((THUMB_FIRST[0] - t0) * 1000 if THUMB_FIRST else None),
                    all_thumbs_ms=t_all, top12=[(it.name[:24], it.kind, it.size, round(tt[it.name]) if it.name in tt else None) for it in want] if n_media else [], thumbs_ready=f"보이는 것 {got_top}/{n_media}, 전체 {got}",
                    stall_max_ms=jit.max_since(t0), stall_8s_ms=max([g for tt, g in jit.gaps if tt - t0 <= 8.0] or [0])))
                print("[folder]", res["folder"][-1], flush=True)

    # ---------------- ② 파일 열기 → 첫 프레임 ----------------
    def sc_click():
        for label, folder in [("DREAM", DREAM), ("many500", MANY500)]:
            if not folder or not Path(folder).is_dir():
                continue
            prep_folder(folder)
            es = folder_entries()
            if label == "many500":
                es = es[:6]
            for rnd, seq in enumerate((es, list(reversed(es)))):
                for i, e in enumerate(seq):
                    r = timed_open(e)
                    r.update(folder=label, round=rnd + 1, order=i + 1, first_ever=(rnd == 0 and i == 0))
                    res.setdefault("click", []).append(r)
                    print("[click]", r["folder"], r["round"], i + 1, r["file"][:30], r["kind"],
                          None if r["draw_ms"] is None else round(r["draw_ms"]), "stall", round(r["stall_ms"]), flush=True)
                    pump(500)

    # ---------------- ③ 자동 재생·fps·드롭 ----------------
    def sc_play():
        if not DREAM:
            print("건너뜀: CMV_DREAM_DIR 없음", flush=True)
            return
        prep_folder(DREAM)
        vids = [e for e in folder_entries() if e.kind == "video"]
        for e in vids:
            r = timed_open(e, 20)
            p = cur_player()
            row = dict(file=e.path.name, first_draw_ms=r["draw_ms"])
            if p is None or r["draw_ms"] is None:
                row["error"] = "열리지 않음"
                res.setdefault("play", []).append(row)
                continue
            pump(300)
            t1 = float(p.time_pos or 0)
            d0 = int(p.m.frame_drop_count or 0), int(p.m.decoder_frame_drop_count or 0)
            pump(2000)
            t2 = float(p.time_pos or 0)
            d1 = int(p.m.frame_drop_count or 0), int(p.m.decoder_frame_drop_count or 0)
            fps_list = []
            for _ in range(5):
                pump(200)
                v = p.m.estimated_vf_fps
                fps_list.append(float(v) if v else 0.0)
            row.update(paused=bool(p.paused), time_pos_start=t1, time_pos_after2s=t2, advanced=t2 - t1 > 0.5,
                       advance_s=t2 - t1, est_vf_fps=statistics.median(fps_list), container_fps=float(p.m.container_fps or 0),
                       vo_drop=d1[0] - d0[0], decoder_drop=d1[1] - d0[1], vo_drop_total=d1[0], decoder_drop_total=d1[1],
                       maxrss_mb=media_rss_mb())
            if row["paused"]:  # 자동 재생이 안 되는 빌드(전): 억지로 재생해 디코드·드롭 능력을 따로 잰다
                p.play()
                pump(500)
                f0_, g0 = float(p.time_pos or 0), (int(p.m.frame_drop_count or 0), int(p.m.decoder_frame_drop_count or 0))
                pump(2000)
                f1_, g1 = float(p.time_pos or 0), (int(p.m.frame_drop_count or 0), int(p.m.decoder_frame_drop_count or 0))
                fl = []
                for _ in range(5):
                    pump(200)
                    v = p.m.estimated_vf_fps
                    fl.append(float(v) if v else 0.0)
                row.update(forced=dict(advance_s=f1_ - f0_, est_vf_fps=statistics.median(fl), vo_drop=g1[0] - g0[0], decoder_drop=g1[1] - g0[1]))
                p.pause()
            res.setdefault("play", []).append(row)
            print("[play]", row, flush=True)

    # ---------------- ④ 화살표 9개 연속 ----------------
    KEYS = {"Down": Qt.Key_Down, "PgDown": Qt.Key_PageDown, "Right": Qt.Key_Right}

    def press(kind, key_name):
        k = key_name
        if k == "auto":
            k = "Down" if kind in ("image", "seq") else "PgDown"
        w = QApplication.focusWidget() or cv
        QTest.keyClick(w, KEYS[k])
        return k

    def sc_arrows(key_name):
        if not DREAM:
            print("건너뜀: CMV_DREAM_DIR 없음", flush=True)
            return
        prep_folder(DREAM)
        es = folder_entries()
        timed_open(es[0], 20)
        pump(800)
        cv.setFocus()
        pump(100)
        idx = 0
        total0 = now()
        rows = []
        for step in range(len(es)):
            exp = es[(idx + 1) % len(es)]
            t0 = now()
            used = press(es[idx].kind, key_name)
            sync = (now() - t0) * 1000
            end = now() + 20
            td = None
            while now() < end:
                app.processEvents()
                td = drawn_after(t0, str(exp.path))
                if td is not None:
                    break
                time.sleep(0.0005)
            ok = cur_src() is not None and (Path(cur_src()).name == exp.path.name if not hasattr(cur_src(), "folder") else True)
            rows.append(dict(step=step + 1, key=used, to=exp.path.name, kind=exp.kind, moved=ok,
                             draw_ms=(td - t0) * 1000 if td else None, sync_ms=sync, stall_ms=jit.max_since(t0)))
            print("[arrows]", rows[-1], flush=True)
            if td is not None or ok:
                idx = (idx + 1) % len(es)
            pump(300)
        res["arrows"] = dict(total_ms=sum(r["draw_ms"] or 0 for r in rows), wall_ms=(now() - total0) * 1000, rows=rows,
                             maxrss_mb=media_rss_mb())

    # ---------------- ⑤ 꾹 누르기 ----------------
    def sc_hold(folder, label, interval=33.0, hold_sec=3.0):
        prep_folder(folder)
        es = folder_entries()
        timed_open(es[0], 15)
        pump(800)
        cv.setFocus()
        pump(100)
        target = QApplication.focusWidget() or cv
        total = int(hold_sec * 1000 / interval)
        t_start = now()
        sched = [t_start + k * interval / 1000 for k in range(total)]
        sync, delays, sent = [], [], 0
        PAINTS.clear(); RENDERS.clear(); LOADS.clear()
        start_src = cur_src()
        # 이동 순서는 앱이 쓰는 목록(win._neighbors)을 기준으로 한다(브라우저 모델 순서와 다를 수 있다).
        if hasattr(win, "_neighbors"):
            nb_es, start_idx = win._neighbors(start_src)
        else:
            nb_es = es
            start_idx = next((i for i, e in enumerate(es) if Path(str(e.path)).name == Path(str(start_src)).name), 0)
        n_files = len(nb_es)
        while sent < total:
            n = now()
            if n >= sched[sent]:
                ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Down, Qt.NoModifier, "", sent > 0)
                t = now()
                QApplication.sendEvent(target, ev)
                sync.append((now() - t) * 1000)
                delays.append((now() - sched[sent]) * 1000)
                sent += 1
                continue
            app.processEvents()
            time.sleep(0.0005)
        t_sent = now()
        exp_entry = nb_es[(start_idx + total) % n_files]   # 마지막 목적지 = 시작 위치 + 보낸 키 수(끝은 순환)
        exp_path = str(exp_entry.path)
        pend = getattr(win, "_step_pending", None)
        # 마지막 키를 뗀다(키 뗌 시각이 「꾹 누르기 끝」). 이 시각부터 목적지가 그려지기까지를 잰다.
        t_rel = now()
        QApplication.sendEvent(target, QKeyEvent(QEvent.KeyRelease, Qt.Key_Down, Qt.NoModifier, "", False))
        # 목적지가 실제로 그려질 때까지 기다린다(cur_src 는 로드 시작 시점에 이미 바뀌므로 완료 판정에 쓰지 않는다)
        wait(lambda: drawn_after(sched[-1] - 0.005, exp_path) is not None, 20)
        td = drawn_after(sched[-1] - 0.005, exp_path)
        fs = cur_src()
        final_name = Path(str(fs)).name if fs is not None else ""
        end_idx = next((i for i, e in enumerate(nb_es) if e.path.name == final_name), -1)
        row = dict(folder=label, keys=total, interval_ms=interval, hold_s=hold_sec,
                   wall_s=t_sent - t_start, handler_median_ms=statistics.median(sync), handler_max_ms=max(sync),
                   event_delay_median_ms=statistics.median(delays), event_delay_max_ms=max(delays),
                   loads=len(LOADS), drawn_files=len({r[2] for r in RENDERS}),
                   moved=(end_idx - start_idx) % n_files, expect_moved=total % n_files,
                   final_ok=(end_idx == (start_idx + total) % n_files),
                   pending_at_release=pend is not None,
                   tail_ms=max(0.0, (td - t_rel) * 1000) if td else None,
                   stall_max_ms=jit.max_since(t_start))
        res.setdefault("hold", []).append(row)
        print("[hold]", row, flush=True)

    try:
        if scenario == "folder":
            sc_folder()
        elif scenario == "click":
            sc_click()
        elif scenario == "play":
            sc_play()
        elif scenario == "arrows":
            sc_arrows(os.environ.get("NAVPERF_KEY", "auto"))
        elif scenario == "hold":
            for lab, f in [("many500", MANY500), ("big30", BIG30)]:
                if Path(f).is_dir():
                    sc_hold(f, lab)
        res["maxrss_mb"] = media_rss_mb()
    except Exception as ex:  # 한 시나리오 실패가 전체를 막지 않게
        import traceback
        res["error"] = traceback.format_exc()
        print(res["error"], flush=True)
    Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=1))
    sys.stdout.flush()
    os._exit(0)


# =====================================================================
# 구동기·표
# =====================================================================
def med(a):
    a = [x for x in a if x is not None]
    return statistics.median(a) if a else None


def mx(a):
    a = [x for x in a if x is not None]
    return max(a) if a else None


def f0(v):
    return "-" if v is None else f"{v:.0f}"


def rows_from(data: dict) -> list[tuple[str, str, str]]:
    """(시나리오, 중앙값/값, 최대) 표 줄. 값은 문자열."""
    out = []
    for r in data.get("folder", []):
        k = f"① 폴더 열기 {r['folder']}({r['items']}개) {r['phase']}"
        out.append((k + " 첫 썸네일 ms", "해당없음(보이는 칸이 폴더뿐)" if r["first_thumb_ms"] is None and " 0/0," in r["thumbs_ready"] else f0(r["first_thumb_ms"]), f"보이는 것 모두 {f0(r['all_thumbs_ms'])} ({r['thumbs_ready']})"))
        out.append((k + " 호출 블록 / 루프 최대 정지 ms", f0(r["call_ms"]), f0(r["stall_max_ms"])))
    cl = data.get("click", [])
    for folder in ("DREAM", "many500"):
        c = [r for r in cl if r["folder"] == folder]
        if not c:
            continue
        first = [r for r in c if r["first_ever"]]
        for kind in ("image", "video"):
            a = [r for r in c if r["kind"] == kind and not r["first_ever"] and r["round"] == 1]
            b = [r for r in c if r["kind"] == kind and r["round"] == 2]
            if first and first[0]["kind"] == kind:
                out.append((f"② 클릭→첫 프레임 {folder} {kind} 첫 번째 ms", f0(first[0]["draw_ms"]), f0(first[0]["stall_ms"]) + " (정지)"))
            if a:
                out.append((f"② 클릭→첫 프레임 {folder} {kind} 두 번째 이후 ms", f0(med([r['draw_ms'] for r in a])), f0(mx([r['draw_ms'] for r in a]))))
            if b:
                out.append((f"② 클릭→첫 프레임 {folder} {kind} 재방문(2회전) ms", f0(med([r['draw_ms'] for r in b])), f0(mx([r['draw_ms'] for r in b]))))
        for r in c:
            if folder == "DREAM" and r["round"] == 1:
                out.append((f"②-개별 {r['order']}. {r['file'][:34]} ms", f0(r["draw_ms"]), f"정지 {f0(r['stall_ms'])}"))
    for r in data.get("play", []):
        if "error" in r:
            out.append((f"③ 재생 {r['file'][:30]}", r["error"], ""))
            continue
        out.append((f"③ 재생 {r['file'][:30]}", f"자동재생={'예' if not r['paused'] and r['advanced'] else '아니오'} 2초 전진 {r['advance_s']:.2f}s",
                    f"fps {r['est_vf_fps']:.1f}/{r['container_fps']:.1f} 드롭 vo{r['vo_drop']} dec{r['decoder_drop']}"
                    + (f" | 강제재생 2초 전진 {r['forced']['advance_s']:.2f}s fps {r['forced']['est_vf_fps']:.1f} 드롭 vo{r['forced']['vo_drop']} dec{r['forced']['decoder_drop']}" if r.get('forced') else "")))
    a = data.get("arrows")
    if a:
        ds = [r["draw_ms"] for r in a["rows"]]
        out.append(("④ 화살표 9개 연속 총 ms(그려질 때까지 합) / 1개 중앙", f0(a["total_ms"]), f"1개 최대 {f0(mx(ds))}, 이동 {sum(1 for r in a['rows'] if r['moved'])}/{len(a['rows'])}"))
        out.append(("④ 키 핸들러 중앙 / 최대 ms", f0(med([r['sync_ms'] for r in a['rows']])), f0(mx([r['sync_ms'] for r in a['rows']]))))
        out.append(("④ 루프 최대 정지 ms", "", f0(mx([r['stall_ms'] for r in a['rows']]))))
    for h in data.get("hold", []):
        out.append((f"⑤ 꾹 누르기 {h['folder']} 33ms×{h['keys']}키 키 뗀 뒤 마지막 파일 뜨기까지 ms", f0(h["tail_ms"]),
                    f"load {h['loads']}/{h['keys']}, 그려진 {h['drawn_files']}, 이동 {h['moved']}/{h['expect_moved']}, 목적지 {'일치' if h.get('final_ok') else '불일치'}"))
        out.append((f"⑤ 꾹 누르기 {h['folder']} 핸들러 중앙 / 최대 ms", f0(h["handler_median_ms"]), f0(h["handler_max_ms"])))
        out.append((f"⑤ 꾹 누르기 {h['folder']} 루프 최대 정지 ms", "", f0(h["stall_max_ms"])))
    return out


def md_table(label, data):
    lines = [f"# navperf — {label}", "", "| 시나리오 | 중앙값/값 | 최대/비고 |", "|---|---|---|"]
    for k, a, b in rows_from(data):
        lines.append(f"| {k} | {a} | {b} |")
    errs = data.get("_errors")
    if errs:
        lines += ["", "오류:"] + [f"- {k}: {v.strip().splitlines()[-1]}" for k, v in errs.items()]
    rss = data.get("_rss")
    if rss:
        lines += ["", "최대 RSS(MB): " + ", ".join(f"{k}={v:.0f}" for k, v in rss.items())]
    return "\n".join(lines) + "\n"


def run_all(a):
    src = a.src or str(ROOT / "src")
    py = a.python or str(ROOT / ".venv/bin/python")
    only = a.only.split(",") if a.only else SCENARIOS
    tmp = Path(tempfile.mkdtemp(prefix="navperf-out-"))
    data: dict = {"_label": a.label, "_src": src, "_errors": {}, "_rss": {}}
    for sc in only:
        out = tmp / f"{sc}.json"
        print(f"=== {sc} ({a.label}) ===", flush=True)
        env = dict(os.environ, NAVPERF_KEY=a.key)
        subprocess.run([py, str(Path(__file__).resolve()), "--child", sc, "--out", str(out), "--src", src], env=env, timeout=a.timeout)
        if out.exists():
            d = json.loads(out.read_text())
            if "error" in d:
                data["_errors"][sc] = d.pop("error")
            data["_rss"][sc] = d.pop("maxrss_mb", 0)
            data.update(d)
        else:
            data["_errors"][sc] = "프로세스 비정상 종료/시간 초과"
    if a.json:
        Path(a.json).write_text(json.dumps(data, ensure_ascii=False, indent=1))
    md = md_table(a.label, data)
    if a.md:
        Path(a.md).write_text(md)
    print(md)


def compare(p1, p2):
    d1, d2 = json.loads(Path(p1).read_text()), json.loads(Path(p2).read_text())
    r1 = {k: (a, b) for k, a, b in rows_from(d1)}
    r2 = {k: (a, b) for k, a, b in rows_from(d2)}
    keys = list(r1) + [k for k in r2 if k not in r1]
    print(f"| 시나리오 | 전({d1.get('_label', '')}) | 후({d2.get('_label', '')}) | 변화 |")
    print("|---|---|---|---|")
    for k in keys:
        a, b = r1.get(k, ("-", "-")), r2.get(k, ("-", "-"))
        ch = ""
        try:
            x, y = float(a[0]), float(b[0])
            ch = f"{(y - x) / x * 100:+.0f}%" if x else ""
        except ValueError:
            pass
        print(f"| {k} | {a[0]} / {a[1]} | {b[0]} / {b[1]} | {ch} |")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run")
    ap.add_argument("--label", default="run")
    ap.add_argument("--src", default="")
    ap.add_argument("--python", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--key", default="auto", help="④ 화살표 키: auto(이미지 Down·영상 PgDown)|Down|Right|PgDown")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--json")
    ap.add_argument("--md")
    ap.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    ap.add_argument("--child")
    ap.add_argument("--out")
    a = ap.parse_args()
    if a.compare:
        compare(*a.compare)
    elif a.child:
        child(a.child, a.out, a.src)
    else:
        run_all(a)
