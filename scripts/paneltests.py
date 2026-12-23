"""뷰어 왼쪽 파일 패널(파인더식 탐색·흐름 배치·보기 방식 3종) 점검. uicheck.py 가 `run(ctx)` 로 부른다."""
from __future__ import annotations

import tempfile
from pathlib import Path


def run(ctx: dict):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtCore import QItemSelectionModel as SM
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtTest import QTest

    from oneview.ui.browser import Browser
    from oneview.ui.i18n import tr
    from oneview.ui.settings import make_settings

    win, check, pump, wait, OUT, MEDIA = ctx["win"], ctx["check"], ctx["pump"], ctx["wait"], ctx["OUT"], ctx["MEDIA"]
    plain = ctx.get("plain", lambda t: t)
    P = win.panel
    br = P.br
    view = br.view
    vp = view.viewport()
    cv = win.canvas

    # ---------- 시험 폴더: 파일 48개 + 하위 폴더 2개(하나는 안에 파일) ----------
    root = Path(tempfile.mkdtemp(prefix="oneview-panel-")) / "패널 시험 폴더"
    root.mkdir()
    (root / "하위 A").mkdir()
    (root / "하위 B").mkdir()
    for i in range(48):
        img = QImage(120, 90, QImage.Format_RGB32)
        img.fill(QColor.fromHsv((i * 29) % 360, 160, 210))
        img.save(str(root / f"사진 {i:02d} 컷.png" if i % 2 else root / f"photo_{i:02d}_long_name_for_wrapping.png"))
    for i in range(3):
        img = QImage(80, 60, QImage.Format_RGB32)
        img.fill(QColor("#336699"))
        img.save(str(root / "하위 A" / f"안 {i} 컷.png"))

    def ready():
        return wait(lambda: P.ready and not br._loading and len(br.model.items) > 0, 15)

    def cols():
        """첫 줄 항목 수 = 맨 위 항목과 y 가 같은 항목의 수(항목 좌표로 확인)"""
        n = len(br.model.items)
        ys = [view.visualRect(br.model.index(i)) for i in range(min(n, 200))]
        y0 = ys[0].y()
        return sum(1 for r in ys if r.y() == y0)

    def set_panel_width(w):
        total = win.splitter.width()
        sw = win.browser.sidebar.width() if win.browser.sidebar.isVisible() else 0
        win.splitter.setSizes([sw, w, max(100, total - sw - w)])
        pump(300)

    old = win.size()
    win.resize(1500, 800)
    win.show_viewer()
    win.set_panel(True)
    pump(300)
    P.set_folder(root)
    check("패널: 폴더로 이동하면 하위 폴더가 맨 위에 보임", ready() and [i.kind for i in br.model.items[:2]] == ["folder", "folder"]
          and len(br.model.items) == 50, f"{len(br.model.items)} {[i.name for i in br.model.items[:3]]}")
    check("패널: 경로 조각(클릭 가능한 이동 단추)이 머리에 있음", br.crumbs.h.count() >= 2 and len(br.crumbs.parts) >= 2)
    check("패널: 경로 마지막 조각 = 현재 폴더 이름", br.crumbs.parts[-1] == root)

    # ---------- 흐름 배치: 폭을 넓히면 열이 늘어남 ----------
    res = {}
    for mode in ("list", "small", "large"):
        br.set_view_mode(mode)
        pump(250)
        res[mode] = []
        for w in (240, 480, int(win.width() * 0.66)):
            set_panel_width(w)
            res[mode].append((view.viewport().width(), cols()))
    for mode in ("list", "small", "large"):
        c = [x[1] for x in res[mode]]
        check(f"패널({mode}): 폭 240 → 480 → 900 에서 열 수가 늘어남", c[0] < c[1] < c[2], str(res[mode]))
    check("패널: 목록은 좁을 때 1열", res["list"][0][1] == 1, str(res["list"]))
    check("패널: 항목이 폭 밖으로 넘치지 않음(가로 스크롤 없음)", not view.horizontalScrollBar().isVisible())
    # 패널 폭 70% 제한
    win.splitter.setSizes([win.browser.sidebar.width() if win.browser.sidebar.isVisible() else 0, 4000, 100])
    pump(300)
    check("패널: 끌어서 넓혀도 창의 70% 까지", P.width() <= int(win.width() * 0.7) + 2, f"{P.width()} / {win.width()}")
    set_panel_width(300)

    # ---------- 보기 방식 3종 ----------
    for mode in ("list", "small", "large"):
        win.qact[f"panel_view_{mode}"].trigger()
        pump(300)
        check(f"패널: 보기 방식 {mode} 메뉴·단추·상태 일치", br.mode == mode and br.vm_btns[mode].isChecked()
              and win.qact[f"panel_view_{mode}"].isChecked() and win.act_panel_thumbs.isChecked() == (mode != "list"), br.mode)
    br.set_view_mode("small")
    set_panel_width(480)
    thumbs_ok = wait(lambda: sum(1 for it in br.model.items[2:12] if br.mgr.pixmap(it.req.key) is not None) >= 6, 20)
    check("패널: 격자 보기에서 보이는 항목 썸네일이 생성됨", thumbs_ok)
    win.set_language("ko")
    for mode in ("list", "small", "large"):
        br.set_view_mode(mode)
        set_panel_width(480)
        wait(lambda: mode == "list" or sum(1 for it in br.model.items[2:8] if br.mgr.pixmap(it.req.key) is not None) >= 3, 15)
        pump(300)
        win.grab().save(str(OUT / f"80_panel_{mode}_{win.width()}.png"))
    br.set_view_mode("list")
    set_panel_width(240)
    pump(200)
    win.grab().save(str(OUT / f"80_panel_list_narrow_{win.width()}.png"))

    # ---------- 하위 폴더 진입 · 상위 이동 · 뒤로/앞으로 ----------
    br.set_view_mode("list")
    set_panel_width(300)
    sub = next(i for i, it in enumerate(br.model.items) if it.name == "하위 A")
    QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, view.visualRect(br.model.index(sub)).center())
    if not wait(lambda: P.folder == root / "하위 A", 1.0):      # QTest 가 더블클릭 이벤트를 안 만들면 같은 신호를 직접 보낸다
        view.activatedItem.emit(br.model.index(sub))
    check("패널: 하위 폴더 더블클릭으로 진입", wait(lambda: P.folder == root / "하위 A" and len(br.model.items) == 3 and not br._loading),
          str(P.folder))
    QTest.mouseClick(br.b_up, Qt.LeftButton)
    check("패널: 상위 폴더 버튼", wait(lambda: P.folder == root and len(br.model.items) == 50), str(P.folder))
    check("패널: 올라가면 방금 있던 폴더가 선택됨", wait(lambda: br.current_item() is not None and br.current_item().name == "하위 A"))
    QTest.mouseClick(br.b_back, Qt.LeftButton)
    check("패널: 뒤로 버튼", wait(lambda: P.folder == root / "하위 A"))
    QTest.mouseClick(br.b_fwd, Qt.LeftButton)
    check("패널: 앞으로 버튼", wait(lambda: P.folder == root and len(br.model.items) == 50 and not br._loading))
    idx = br.model.index(sub)
    view.setCurrentIndex(idx)
    QTest.keyClick(view, Qt.Key_Return)
    check("패널: Enter 로 하위 폴더 진입", wait(lambda: P.folder == root / "하위 A"))
    br.crumbs.navigate.emit(root)
    check("패널: 경로 조각을 눌러 이동", wait(lambda: P.folder == root and len(br.model.items) == 50))
    br.go_up()
    wait(lambda: P.folder == root.parent)
    br.crumbs.navigate.emit(root)
    wait(lambda: P.folder == root and len(br.model.items) == 50)

    # ---------- 한 번 클릭 열기 ----------
    win.clear_slot(0)
    cv.set_layout("single")
    cv.set_active_slot(0)
    first_file = next(i for i, it in enumerate(br.model.items) if it.kind == "image")
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, view.visualRect(br.model.index(first_file)).center())
    name = br.model.items[first_file].name
    check("패널: 파일 한 번 클릭 → 선택 슬롯에 열림", wait(lambda: cv.player(0) and cv.player(0).has_media and cv.player(0).title == name), name)
    check("패널: 열린 항목이 강조(is_open)", br.model.items[first_file].is_open)
    nxt = first_file + 1
    QTest.mouseClick(vp, Qt.LeftButton, Qt.ControlModifier, view.visualRect(br.model.index(nxt)).center())
    pump(300)
    check("패널: Ctrl+클릭은 열지 않고 다중 선택만", cv.player(0).title == name and len(br.selected_items()) == 2)
    QTest.keyClick(cv, Qt.Key_PageDown)
    check("패널: PageDown 이 패널의 정렬 순서로 다음 파일", wait(lambda: cv.player(0).title == br.model.items[first_file + 1].name))

    # ---------- 우클릭 메뉴 동작(슬롯 N·비교·보드) ----------
    es = [it.entry for it in br.model.items[first_file:first_file + 2]]
    P.slotOpenRequested.emit(1, es[:1])
    check("패널: 「슬롯 2 에 열기」", wait(lambda: cv.player(1) is not None and cv.player(1).has_media) and cv.active_slot == 1)
    view.clearSelection()
    for r in (first_file, first_file + 1):
        view.selectionModel().select(br.model.index(r), SM.Select)
    br.send_compare()
    check("패널: 우클릭 「비교로 보내기」(2장 좌우, 패널은 그 폴더 그대로)", wait(lambda: cv.layout == "side") and P.folder == root)
    view.clearSelection()
    view.selectionModel().select(br.model.index(first_file), SM.Select)
    nb = len(win.board.items())
    br.send_board()
    check("패널: 우클릭 「보드로 보내기」", wait(lambda: win.mode == "board" and len(win.board.items()) == nb + 1))
    win.board.ask_save = lambda: "discard"
    win.board.new_board()
    win.show_viewer()
    pump(200)

    # ---------- 검색 필터 · 정렬 ----------
    n_all = len(br.model.items)
    br.search.setText("long_name")
    pump(300)
    check("패널: 이름 검색 필터", 0 < len(br.model.items) < n_all and all("long_name" in it.name for it in br.model.items), str(len(br.model.items)))
    br.search.setText("")
    pump(300)
    check("패널: 검색을 지우면 전체", len(br.model.items) == n_all)
    br.set_sort("name", True)
    pump(200)
    names = [it.name for it in br.model.items if it.kind != "folder"]
    check("패널: 정렬 내림차순", names[0] > names[-1])
    check("패널: 폴더는 정렬과 상관없이 맨 앞", br.model.items[0].kind == "folder")
    br.set_sort("name", False)
    br.set_sort("size", True)
    pump(200)
    sizes = [it.size for it in br.model.items if it.kind != "folder"]
    check("패널: 크기순 정렬", sizes == sorted(sizes, reverse=True))
    br.set_sort("name", False)

    # ---------- 즐겨찾기·바로가기 ----------
    fav_dir = root / "하위 A"
    br.navigate(fav_dir)
    wait(lambda: P.folder == fav_dir)
    br.add_favorite()
    check("패널: 현재 폴더를 즐겨찾기에 추가", str(fav_dir) in br.favorites())
    m = br.build_fav_menu()
    texts = [a.text() for a in m.actions()]
    check("패널: 바로가기 메뉴에 홈·문서·다운로드·즐겨찾기 항목", tr("fav.home") in texts and any(t.startswith("★ ") for t in texts), str(texts))
    place_names = [n for n, _p in br.places()]
    check("패널: 바로가기 이름 목록(홈·데스크탑·문서·다운로드·동영상·사진 중 있는 것)", tr("fav.home") in place_names and len(place_names) >= 3, str(place_names))
    check("패널: 연결된 볼륨 목록", isinstance(br.volumes(), list) and (not __import__("sys").platform == "darwin" or len(br.volumes()) >= 1), str(br.volumes()))
    check("패널: 최근 폴더가 기록됨", str(root) in br.recent_dirs() and str(fav_dir) in br.recent_dirs())
    check("패널: 즐겨찾기 메뉴 항목에 풍선", all(len(plain(a.toolTip())) > 3 for a in m.actions() if not a.isSeparator() and a.menu() is None))
    win.cfg.sync()
    fresh = make_settings()
    b2 = Browser(compact=True)
    b2.load(fresh)
    check("패널: 즐겨찾기는 재시작 뒤에도 유지(QSettings)", str(fav_dir) in b2.favorites() and fresh is not win.cfg, str(b2.favorites()))
    # 메뉴에서 즐겨찾기로 이동
    br.navigate(root)
    wait(lambda: P.folder == root)
    star = next(a for a in m.actions() if a.text().startswith("★ "))
    star.trigger()
    check("패널: 즐겨찾기 항목으로 이동", wait(lambda: P.folder == fav_dir))
    br.remove_favorite(fav_dir)
    check("패널: 즐겨찾기 삭제", str(fav_dir) not in br.favorites())
    fresh2 = make_settings()
    b3 = Browser(compact=True)
    b3.load(fresh2)
    check("패널: 삭제도 재시작 뒤 유지", str(fav_dir) not in b3.favorites())
    b2.deleteLater()
    b3.deleteLater()
    br.add_favorite(root)
    br.add_favorite(root)
    check("패널: 같은 폴더를 두 번 추가해도 한 번만", br.favorites().count(str(root)) == 1)
    br.remove_favorite(root)

    # ---------- 보기 방식 저장 ----------
    br.set_view_mode("large")
    win.panel.save(win.cfg)
    win.cfg.sync()
    b4 = Browser(compact=True)
    b4.load(make_settings())
    check("패널: 보기 방식이 저장·복원됨", b4.mode == "large", b4.mode)
    b4.deleteLater()
    br.set_view_mode("list")

    # ---------- 풍선 ----------
    for w, k in ((br.b_fav, "panel_fav"), (br.vm_btns["list"], "panel_view_list"), (br.vm_btns["small"], "panel_view_small"),
                 (br.vm_btns["large"], "panel_view_large"), (br.b_back, "browser_back"), (br.crumbs, "panel_head")):
        check(f"패널: 풍선 {k}", len(plain(w.toolTip())) > 10, plain(w.toolTip())[:40])

    win.cfg.setValue("recent", [])        # 시험 폴더 경로(한글)가 최근 파일 메뉴에 남지 않게
    P.set_folder(MEDIA)
    wait(lambda: P.folder == MEDIA and len(br.model.items) > 3)
    win.resize(old)
    set_panel_width(230)
    pump(200)


if __name__ == "__main__":
    import os
    import sys
    import time

    os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
    os.environ["ONEVIEW_SETTINGS_DIR"] = tempfile.mkdtemp(prefix="oneview-cfg-")
    os.environ.setdefault("ONEVIEW_THUMB_DIR", tempfile.mkdtemp(prefix="oneview-thumbs-"))
    os.environ.setdefault("ONEVIEW_CACHE_DIR", tempfile.mkdtemp(prefix="oneview-seqcache-"))
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from oneview.__main__ import make_app

    if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):  # 점검은 화면에 창을 띄우지 않는다(숨김 모드)
        os.environ["CMV_TEST_HIDE"] = "1"
    app = make_app()
    from oneview.ui.main_window import MainWindow

    res = []

    def check(name, ok, detail=""):
        res.append(bool(ok))
        print(("PASS" if ok else "FAIL"), name, detail, flush=True)

    def pump(ms):
        end = time.time() + ms / 1000
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def wait(cond, timeout=8.0):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False

    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("panelcheck_out")
    out.mkdir(parents=True, exist_ok=True)
    w = MainWindow()
    w.resize(1280, 780)
    w.show()
    pump(500)
    run({"win": w, "check": check, "pump": pump, "wait": wait, "OUT": out, "MEDIA": Path(sys.argv[1])})
    w.board.ask_save = lambda: "discard"
    w.close()
    print(f"\n{sum(res)}/{len(res)} 통과")
    sys.exit(0 if all(res) else 1)
