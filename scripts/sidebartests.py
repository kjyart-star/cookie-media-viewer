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
            return [sb.list.item(i) for i in range(sb.list.count())
                    if sb.list.item(i).data(0x100) is not None and (kind is None or sb.list.item(i).data(0x101) == kind)]

        def row_for(path, kind=None):
            return next((it for it in rows(kind) if it.data(0x100) == str(path)), None)

        def click_item(it):
            sb.list.scrollToItem(it)
            pump(30)
            QTest.mouseClick(sb.list.viewport(), Qt.LeftButton, Qt.NoModifier, sb.list.visualItemRect(it).center())

        def tree_path():
            return sb.model.filePath(sb.tree.currentIndex())

        win.resize(1280, 800)
        win.show_browser(top)
        pump(800)
        heads = [sb.list.item(i).data(0x102) for i in range(sb.list.count()) if sb.list.item(i).data(0x101) == "header"]
        check("사이드바: 구역 3개(최근·즐겨찾기·위치)가 보임", sb.isVisible() and heads == ["recent", "fav", "loc"], str(heads))
        check("사이드바: 즐겨찾기에 기본 폴더(홈·문서·다운로드)", all(row_for(p, "fav_default") for p in
              (Path.home(), Path.home() / "Documents", Path.home() / "Downloads") if p.is_dir()))
        check("사이드바: 위치에 볼륨이 하나 이상(맥은 Macintosh HD 등)", len(rows("loc")) >= 1 or sys.platform != "darwin",
              str([it.text() for it in rows("loc")]))
        check("사이드바: 최근 폴더에 방금 연 폴더", row_for(top, "recent") is not None)
        check("사이드바: 폴더 트리가 현재 폴더까지 펼쳐져 선택됨", wait(lambda: tree_path() == str(top), 6), tree_path())

        # ---- 클릭 -> 격자 이동 ----
        add = row_for(Path.home() / "Documents") or row_for(Path.home())
        target = Path(add.data(0x100))
        click_item(add)
        check("사이드바: 항목을 누르면 격자가 그 폴더로 이동", wait(lambda: b.folder == target and not b._loading, 8), str(b.folder))
        check("사이드바: 누른 항목이 강조됨", sb.list.currentItem() is not None and sb.list.currentItem().data(0x100) == str(target))

        # ---- 격자에서 이동 -> 사이드바 따라옴 ----
        b.navigate(sub)
        check("사이드바: 격자에서 이동하면 트리 선택이 따라옴", wait(lambda: b.folder == sub and tree_path() == str(sub), 8), tree_path())
        check("사이드바: 목록에 없는 폴더면 목록 강조는 풀림", sb.list.currentItem() is None or sb.list.currentItem().data(0x100) != str(target))
        b.navigate(top)
        wait(lambda: b.folder == top and not b._loading)
        pump(600)
        check("사이드바: 트리에 하위 폴더가 보임", wait(lambda: sb.model.index(str(sub)).isValid(), 6))
        sb.tree.scrollTo(sb.model.index(str(sub)))
        pump(150)
        QTest.mouseClick(sb.tree.viewport(), Qt.LeftButton, Qt.NoModifier, sb.tree.visualRect(sb.model.index(str(sub))).center())
        check("사이드바: 트리 항목을 누르면 격자가 그 폴더로 이동", wait(lambda: b.folder == sub and not b._loading, 8), str(b.folder))

        # ---- 한글(NFD) 폴더 ----
        b.navigate(top)
        wait(lambda: b.folder == top and not b._loading)
        pump(500)
        kix = sb.model.index(str(korean))
        check("사이드바: 한글(NFD) 폴더 이름이 트리에 NFC 로 표시",
              kix.isValid() and sb.model.data(kix) == "한글 폴더" and unicodedata.is_normalized("NFC", sb.model.data(kix)), str(sb.model.data(kix)))
        b.navigate(korean)
        check("사이드바: 한글 폴더로 이동하면 최근 목록에 NFC 이름",
              wait(lambda: b.folder == korean and not b._loading) and wait(lambda: any(it.text() == "한글 폴더" for it in rows("recent")), 4),
              str([it.text() for it in rows("recent")]))
        check("사이드바: 최근 폴더는 최대 10개", len(rows("recent")) <= 10 and len(places.recent_dirs(win.cfg)) <= 10)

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
        check("즐겨찾기: 제거하면 목록에서 사라짐(패널과 공유)", row_for(other) is None and str(other) not in win.panel.br.favorites())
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
        check("즐겨찾기: 「제거」를 누르면 사라짐", row_for(other) is None)
        places.add_favorite(win.cfg, other)

        # ---- 재시작 뒤 유지 ----
        win.cfg.sync()
        fresh = make_settings()
        b2 = Browser()
        b2.load(fresh)
        pump(200)
        check("즐겨찾기: 재시작 뒤에도 유지(새 QSettings·새 사이드바)",
              fresh is not win.cfg and str(other) in places.favorites(fresh)
              and any(b2.sidebar.list.item(i).data(0x100) == str(other) for i in range(b2.sidebar.list.count())))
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
        check("사이드바: Tab 으로 숨김(메뉴·단추 체크 동기)", not sb.isVisible() and not win.act_sidebar.isChecked() and not b.b_sidebar.isChecked())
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
        QTest.mouseClick(sb.list.viewport(), Qt.LeftButton, Qt.NoModifier, sb.list.visualItemRect(sb.list.item(0)).center())
        pump(250)
        check("사이드바: 구역 이름을 누르면 접힘", "recent" in sb._folded and not rows("recent"))
        QTest.mouseClick(sb.list.viewport(), Qt.LeftButton, Qt.NoModifier, sb.list.visualItemRect(sb.list.item(0)).center())
        pump(250)
        check("사이드바: 다시 누르면 펼침", "recent" not in sb._folded)
        for w, k in ((b.b_sidebar, "sidebar_toggle"), (sb.list, "sidebar_list"), (sb.tree, "sidebar_tree")):
            check(f"사이드바: 풍선 {k}", len(plain(w.toolTip())) > 10, plain(w.toolTip())[:40])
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
