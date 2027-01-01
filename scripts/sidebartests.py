"""썸네일 화면 폴더 사이드바(최근·즐겨찾기·위치·폴더 트리) 점검. uicheck.py 가 `run(ctx)` 로 부른다."""
from __future__ import annotations

import os
import shutil
import sys
import unicodedata
from pathlib import Path


def run(ctx: dict):
    from PySide6.QtCore import QMimeData, QPointF, QUrl, Qt
    from PySide6.QtGui import QDropEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QListView, QTreeView

    from oneview.ui import places
    from oneview.ui.browser import FOLDERS_MIME, Browser
    from oneview.ui.i18n import tr
    from oneview.ui.settings import make_settings

    win, check, pump, wait, plain = ctx["win"], ctx["check"], ctx["pump"], ctx["wait"], ctx["plain"]
    b = win.browser
    sb = b.sidebar
    prev = b.folder
    old_size = win.size()
    # 트리는 숨김 폴더(/var, /private)를 보이지 않으므로 시험 폴더는 홈 아래에 만들고 끝나면 지운다
    base = Path.home() / f"oneview-sbtest-{os.getpid()}"
    nfd = unicodedata.normalize("NFD", "한글 폴더")
    top, sub = base / "시험 폴더", base / "시험 폴더" / "하위 가"
    other, korean = base / "다른 폴더", base / "시험 폴더" / nfd
    try:
        for d in (sub, other, korean):
            d.mkdir(parents=True)
        (korean / "x.txt").write_text("x")

        def rows(kind=None):
            """보이는(펼쳐진) 트리의 항목들(구역 머리 제외)"""
            out = []

            def walk(parent):
                for r in range(parent.rowCount()):
                    c = parent.child(r)
                    if c.data(0x100):
                        out.append(c)
                    if sb.tree.isExpanded(c.index()):
                        walk(c)
            for h in sb.heads.values():
                if sb.tree.isExpanded(h.index()):
                    walk(h)
            return [c for c in out if kind is None or c.data(0x101) == kind]

        def row_for(path, kind=None):
            return sb.find_item(path, kind=kind)

        def click_item(it):
            sb.tree.scrollTo(it.index())
            pump(30)
            QTest.mouseClick(sb.tree.viewport(), Qt.LeftButton, Qt.NoModifier, sb.tree.visualRect(it.index()).center())

        def sel_path():
            ix = sb.tree.currentIndex()
            return sb.model.itemFromIndex(ix).data(0x100) if ix.isValid() else None

        def nsel():
            return len(sb.tree.selectionModel().selectedIndexes())

        win.resize(1280, 800)
        win.show_browser(top)
        pump(800)
        heads = [sb.heads[k].data(0x102) for k in ("recent", "fav", "loc")]
        check("사이드바: 구역 3개(최근·즐겨찾기·위치)가 한 트리의 최상위", sb.isVisible() and heads == ["recent", "fav", "loc"]
              and [sb.model.item(i).data(0x101) for i in range(sb.model.rowCount())] == ["header"] * 3, str(heads))
        check("사이드바: 스크롤 영역은 트리 하나뿐(위쪽 목록·아래쪽 트리 창 없음)",
              len(sb.findChildren(QTreeView)) + len(sb.findChildren(QListView)) == 1 and sb.tree.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff
              and not sb.tree.horizontalScrollBar().isVisible(), str(sb.findChildren(QTreeView)))
        check("사이드바: 들여쓰기 단계당 12~14px", 12 <= sb.tree.indentation() <= 14, str(sb.tree.indentation()))
        check("사이드바: 즐겨찾기에 기본 폴더(홈·문서·다운로드)", all(row_for(p, "fav_default") for p in
              (Path.home(), Path.home() / "Documents", Path.home() / "Downloads") if p.is_dir()))
        check("사이드바: 위치에 볼륨이 하나 이상(맥은 Macintosh HD 등)", len(rows("loc")) >= 1 or sys.platform != "darwin",
              str([it.text() for it in rows("loc")]))
        check("사이드바: 최근 폴더에 방금 연 폴더", row_for(top, "recent") is not None)
        check("사이드바: 현재 폴더가 즐겨찾기(홈) 아래로 펼쳐져 한 곳만 선택됨",
              wait(lambda: sel_path() == str(top) and nsel() == 1, 8) and sb.model.itemFromIndex(sb.tree.currentIndex()).data(0x102) == "fav",
              f"{sel_path()} n={nsel()}")

        # ---- 하위 폴더: 이름순·숨김 제외·한글 NFC ----
        (top / ".숨김").mkdir(exist_ok=True)
        wait(lambda: sb.find_item(top, sec="fav", kind="sub") is not None, 6)
        t_it = sb.find_item(top, sec="fav", kind="sub")
        sb.tree.expand(t_it.index())
        check("사이드바: 하위 폴더가 즐겨찾기 항목 아래로 내려옴(지연 로딩)", wait(lambda: t_it.data(0x103) == 2 and t_it.rowCount() == 2, 6),
              str(t_it.rowCount()))
        names = [unicodedata.normalize("NFC", t_it.child(i).text()) for i in range(t_it.rowCount())]
        check("사이드바: 하위 폴더는 이름순·숨김 폴더 제외", ".숨김" not in names and names == sorted(names, key=str.casefold), str(names))
        check("사이드바: 한글(NFD) 폴더 이름이 NFC 로 표시", "한글 폴더" in names and all(unicodedata.is_normalized("NFC", n) for n in names), str(names))
        check("사이드바: 항목 풍선은 전체 경로", sb.find_item(sub, sec="fav").toolTip().endswith("하위 가") if sb.find_item(sub, sec="fav") else True)
        (top / ".숨김").rmdir()

        # ---- 최근: 5개만 + 더 보기 ----
        made = []
        for i in range(8):
            d = base / f"최근{i}"
            d.mkdir(exist_ok=True)
            made.append(d)
            places.note_dir(win.cfg, d)
        pump(300)
        check("사이드바: 최근은 5개만 보임", len(rows("recent")) == 5 and sb.find_item(base / "최근7", kind="recent") is not None, str(len(rows("recent"))))
        more = next(sb.heads["recent"].child(i) for i in range(sb.heads["recent"].rowCount()) if sb.heads["recent"].child(i).data(0x101) == "more")
        click_item(more)
        pump(300)
        check("사이드바: 「더 보기」를 누르면 나머지가 펼쳐짐", len(rows("recent")) > 5, str(len(rows("recent"))))
        more = next(sb.heads["recent"].child(i) for i in range(sb.heads["recent"].rowCount()) if sb.heads["recent"].child(i).data(0x101) == "more")
        click_item(more)
        pump(300)
        check("사이드바: 「접기」를 누르면 다시 5개", len(rows("recent")) == 5)
        for d in made[:4]:
            shutil.rmtree(d)
        win.cfg.setValue(places.RECENT_KEY, [str(made[0]), str(top)] + [str(x) for x in places.recent_dirs(win.cfg)])
        n_pruned = places.prune_recent(win.cfg)
        check("최근 폴더 저장소: 없는 경로를 정리", str(made[0]) not in places.recent_dirs(win.cfg) and n_pruned >= 1
              and all(Path(x).is_dir() for x in places.recent_dirs(win.cfg)))
        pump(200)

        # ---- 클릭 -> 격자 이동 ----
        add = row_for(Path.home() / "Documents", "fav_default") or row_for(Path.home(), "fav_default")
        target = Path(add.data(0x100))
        click_item(add)
        check("사이드바: 항목을 누르면 격자가 그 폴더로 이동", wait(lambda: b.folder == target and not b._loading, 8), str(b.folder))
        check("사이드바: 누른 항목이 강조됨(한 곳만)", wait(lambda: sel_path() == str(target) and nsel() == 1, 4), f"{sel_path()} {nsel()}")

        # ---- 격자에서 이동 -> 사이드바 따라옴(경로 구성요소를 한 단계씩 비동기로 펼침) ----
        b.navigate(sub)
        check("사이드바: 격자에서 이동하면 트리 선택이 따라옴(한 곳만)", wait(lambda: b.folder == sub and sel_path() == str(sub) and nsel() == 1, 8),
              f"{sel_path()} {nsel()}")
        sit = sb.find_item(sub, sec="fav", kind="sub")
        check("사이드바: 선택된 항목이 화면 안에 보임", sit is not None and sb.tree.viewport().rect().intersects(sb.tree.visualRect(sit.index())))
        b.navigate(korean)
        check("사이드바: 한글(NFD) 폴더로 이동해도 선택이 따라옴", wait(lambda: b.folder == korean and sel_path() is not None
              and unicodedata.normalize("NFC", sel_path()) == unicodedata.normalize("NFC", str(korean)) and nsel() == 1, 8), str(sel_path()))
        check("사이드바: 한글 폴더로 이동하면 최근 목록에 NFC 이름",
              wait(lambda: any(it.text() == "한글 폴더" for it in rows("recent")), 4), str([it.text() for it in rows("recent")]))
        b.navigate(top)
        wait(lambda: b.folder == top and not b._loading)
        check("사이드바: 상위로 가면 선택이 상위로", wait(lambda: sel_path() == str(top) and nsel() == 1, 6), str(sel_path()))
        cit = sb.find_item(sub, sec="fav", kind="sub")
        if cit is None:
            sb.tree.expand(sb.find_item(top, sec="fav", kind="sub").index())
            wait(lambda: sb.find_item(sub, sec="fav", kind="sub") is not None, 6)
            cit = sb.find_item(sub, sec="fav", kind="sub")
        click_item(cit)
        check("사이드바: 하위 폴더 항목을 누르면 격자가 그 폴더로 이동", wait(lambda: b.folder == sub and not b._loading, 8), str(b.folder))
        check("사이드바: 최근 폴더 저장은 최대 10개", len(places.recent_dirs(win.cfg)) <= 10)

        # ---- 즐겨찾기 추가: 사이드바로 폴더 끌어놓기(격자 형식·파인더 주소) ----
        b.navigate(top)
        wait(lambda: b.folder == top and not b._loading)
        pump(400)
        fi = next(i for i in b.model.items if i.kind == "folder")
        md = b.model.mimeData([b.model.index(b.model.items.index(fi))])
        check("격자: 폴더도 끌 수 있고 폴더 형식으로 실림", md.hasFormat(FOLDERS_MIME) and not md.hasFormat("application/x-oneview-items"))
        sb.dropEvent(QDropEvent(QPointF(20, 20), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier))
        pump(200)
        check("즐겨찾기: 격자의 폴더를 사이드바에 놓으면 추가", str(fi.path) in places.favorites(win.cfg) and row_for(fi.path, "fav_user") is not None)
        md2 = QMimeData()
        md2.setUrls([QUrl.fromLocalFile(str(other))])
        sb.dropEvent(QDropEvent(QPointF(20, 20), Qt.CopyAction, md2, Qt.LeftButton, Qt.NoModifier))
        pump(200)
        check("즐겨찾기: 파인더 폴더(주소)를 놓아도 추가", str(other) in places.favorites(win.cfg) and row_for(other, "fav_user") is not None)
        md3 = QMimeData()
        md3.setUrls([QUrl.fromLocalFile(str(korean / "x.txt"))])
        n0 = len(places.favorites(win.cfg))
        sb.dropEvent(QDropEvent(QPointF(20, 20), Qt.CopyAction, md3, Qt.LeftButton, Qt.NoModifier))
        check("즐겨찾기: 파일을 놓으면 무시", len(places.favorites(win.cfg)) == n0)
        check("즐겨찾기: 뷰어 파일 패널과 같은 저장소(pn_favs)", str(other) in win.panel.br.favorites())

        # ---- 우클릭 메뉴로 추가 / 제거 ----
        places.remove_favorite(win.cfg, other)
        pump(200)
        check("즐겨찾기: 제거하면 목록에서 사라짐(패널과 공유)", row_for(other, "fav_user") is None and str(other) not in win.panel.br.favorites())
        m = sb._fav_menu(str(other))
        act = next(a for a in m.actions() if a.text() == tr("fav.add_item"))
        check("즐겨찾기: 우클릭 메뉴 「즐겨찾기에 추가」(풍선 있음)", act.isEnabled() and len(plain(act.toolTip())) > 10)
        act.trigger()
        pump(200)
        check("즐겨찾기: 우클릭 추가가 목록에 나타남", row_for(other, "fav_user") is not None)
        m = sb._fav_menu(str(other))
        check("즐겨찾기: 추가한 폴더의 메뉴는 「제거」", [a.text() for a in m.actions()][0] == tr("sb.remove"))
        m.actions()[0].trigger()
        pump(200)
        check("즐겨찾기: 「제거」를 누르면 사라짐", row_for(other, "fav_user") is None)
        places.add_favorite(win.cfg, other)

        # ---- 재시작 뒤 유지 ----
        win.cfg.sync()
        fresh = make_settings()
        b2 = Browser()
        b2.load(fresh)
        pump(200)
        check("즐겨찾기: 재시작 뒤에도 유지(새 QSettings·새 사이드바)",
              fresh is not win.cfg and str(other) in places.favorites(fresh)
              and b2.sidebar.find_item(other, sec="fav", kind="fav_user") is not None)
        b2.shutdown()
        b2.deleteLater()

        # ---- 없는 경로 ----
        ghost = base / "없어진 폴더"
        places.add_favorite(win.cfg, ghost)
        places.note_dir(win.cfg, ghost)
        pump(200)
        gi = row_for(ghost, "fav_user")
        check("사이드바: 없어진 즐겨찾기는 회색(눌러도 반응 없음)", gi is not None and not (gi.flags() & Qt.ItemIsEnabled))
        check("사이드바: 없어진 최근 폴더는 목록에서 빠짐", row_for(ghost, "recent") is None)
        f0 = b.folder
        click_item(gi)
        pump(200)
        check("사이드바: 회색 항목을 눌러도 이동 안 함", b.folder == f0)
        for p in (ghost, other, fi.path):
            places.remove_favorite(win.cfg, p)
        pump(200)
        check("즐겨찾기: 정리 후 사용자 즐겨찾기 없음", not rows("fav_user"))

        # ---- 접기·보이기·폭 ----
        sp = win.splitter
        check("사이드바: 메인 창 가로 스플리터의 맨 왼쪽(Browser 밖)", sp.widget(0) is sb and b.split is None and sb.parent() is sp)
        QTest.keyClick(b.view, Qt.Key_Tab)
        pump(200)
        # 단추의 켜짐 = 왼쪽 두 칸 중 하나라도 있음: 사이드바를 숨겨도 파일 목록이 켜져 있으면 켜짐, 둘 다 꺼지면 꺼짐
        check("사이드바: Tab 으로 숨김(메뉴·단추 체크 동기)",
              not sb.isVisible() and not win.act_sidebar.isChecked() and b.b_sidebar.isChecked() == win.panel_want,
              f"사이드바={sb.isVisible()} 단추={b.b_sidebar.isChecked()} 목록={win.panel_want}")
        panel0, lit = win.panel_want, []
        for on in (True, False):
            win.set_panel(on)
            pump(100)
            lit.append(b.b_sidebar.isChecked())
        win.set_panel(panel0)
        pump(100)
        check("사이드바: 숨긴 채 목록이 켜지면 단추 켜짐, 둘 다 꺼지면 꺼짐", lit == [True, False], str(lit))
        QTest.keyClick(b.view, Qt.Key_F7)
        pump(200)
        check("사이드바: F7 도 접기/펴기(Tab 과 같음)", sb.isVisible() and win.act_sidebar.isChecked() and b.b_sidebar.isChecked())
        win.set_sidebar(False)
        pump(100)
        win.set_sidebar(True)
        pump(300)
        check("사이드바: 다시 보이면 이전 폭", sb.isVisible() and abs(sp.sizes()[0] - b.sidebar_w) < 6 and win.act_sidebar.isChecked(),
              f"{sp.sizes()} {b.sidebar_w}")
        sp.setSizes([300, 0, 900])
        win._split_moved(0, 1)
        win.cfg.sync()
        fresh = make_settings()
        b3 = Browser()
        b3.load(fresh)
        check("사이드바: 폭이 저장·복원됨", int(fresh.value("sb_width")) == 300 and b3.sidebar_w == 300, str(fresh.value("sb_width")))
        b3.shutdown()
        b3.deleteLater()
        win._layout_split()
        hr = sb.heads["recent"].index()
        QTest.mouseClick(sb.tree.viewport(), Qt.LeftButton, Qt.NoModifier, sb.tree.visualRect(hr).center())
        pump(250)
        check("사이드바: 구역 이름을 누르면 접힘(저장됨)", "recent" in sb._folded and not rows("recent")
              and "recent" in [str(x) for x in win.cfg.value("sb_fold", [])])
        QTest.mouseClick(sb.tree.viewport(), Qt.LeftButton, Qt.NoModifier, sb.tree.visualRect(hr).center())
        pump(250)
        check("사이드바: 다시 누르면 펼침", "recent" not in sb._folded and rows("recent"))
        sb.tree.verticalScrollBar().setValue(0)
        ctx["shot"]("45_sidebar_top")
        for w, k in ((b.b_sidebar, "sidebar_toggle"), (sb.tree, "sidebar_list")):
            check(f"사이드바: 풍선 {k}", len(plain(w.toolTip())) > 10, plain(w.toolTip())[:40])
        # ---- 긴 이름·깊은 단계: 가로 스크롤바 없음 ----
        deep = top
        for i in range(5):
            deep = deep / ("아주아주 긴 폴더 이름 " * 3 + str(i))
        deep.mkdir(parents=True)
        b.sidebar_w = 220
        win._layout_split()
        b.navigate(deep)
        wait(lambda: b.folder == deep and not b._loading)
        check("사이드바: 깊고 긴 이름도 가로 스크롤바 없음·한 곳만 선택", wait(lambda: sel_path() == str(deep) and nsel() == 1, 10)
              and not sb.tree.horizontalScrollBar().isVisible(), str(sel_path()))
        ctx["shot"]("45_sidebar_deep")
        shutil.rmtree(top / ("아주아주 긴 폴더 이름 " * 3 + "0"), ignore_errors=True)
        b.sidebar_w = 260
        win._layout_split()
        b.navigate(sub)
        wait(lambda: b.folder == sub and not b._loading)
        pump(2500)
        ctx["shot"]("45_sidebar")
    finally:
        win.show_viewer()
        win.resize(old_size)
        shutil.rmtree(base, ignore_errors=True)
        if prev is not None and prev.is_dir():
            b.navigate(prev)
            pump(300)
        elif prev is None:
            b.clear_view()
            pump(100)
