"""썸네일 화면의 파인더식 기능(도구 줄·경로 칸·목록 보기·탭·상태 줄) 점검. uicheck.py 가 `run(ctx)` 로 부른다.
실제 마우스·키 이벤트로 누르고, 목록 보기·아이콘 보기(탭 2개) 캡처를 OUT 에 list.png / grid.png 로 저장한다."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path


def run(ctx: dict):
    from PySide6.QtCore import QItemSelectionModel as SM
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from oneview.ui import theme
    from oneview.ui.i18n import tr

    win, check, pump, wait, OUT, MEDIA = ctx["win"], ctx["check"], ctx["pump"], ctx["wait"], ctx["OUT"], ctx["MEDIA"]
    plain = ctx.get("plain", lambda t: t)
    b = win.browser
    view, vp = b.view, b.view.viewport()
    keep = b.view_kind
    win.resize(1280, 780)
    win.show_browser(MEDIA)
    check("파인더: 폴더가 열림", wait(lambda: b.folder == MEDIA and not b._loading and bool(b.model.items)))
    b.set_view_kind("grid")
    pump(150)

    # ---------- 도구 줄·상태 줄 ----------
    tips = (b.b_refresh, b.b_computer, b.b_hidden, b.b_vlist, b.b_vgrid, b.path_edit, b.b_newtab)
    check("파인더: 새 단추·경로 칸 풍선", all(len(plain(w.toolTip())) > 3 for w in tips))
    check("파인더: 경로 칸에 전체 경로 글자", b.path_edit.text() == str(MEDIA), b.path_edit.text())
    check("파인더: 이름 필터는 아래 상태 줄 오른쪽 하나뿐", b.search.parent() is b.statusw and b.lbl_count.parent() is b.statusw
          and b.search.placeholderText() == tr("br.filter"), b.search.placeholderText())
    check("파인더: 상태 줄 「항목 N개 · 여유 공간」", wait(lambda: b._free >= 0)
          and b.lbl_count.text().startswith(tr("br.items", n=len(b.model.items))) and tr("br.free", x="")[:3] in b.lbl_count.text(), b.lbl_count.text())

    # ---------- 목록 보기 ----------
    QTest.mouseClick(b.b_vlist, Qt.LeftButton)
    pump(300)
    check("목록: 단추로 전환 + 열 머리 보임", b.delegate.mode == "table" and b.hdr_wrap.isVisible() and b.b_vlist.isChecked() and not b.b_vgrid.isChecked())
    cols = b.delegate.cols
    check("목록: 열 폭 합 = 보기 폭, 모든 열이 최소 폭 이상", sum(cols) == vp.width() and all(c >= m for c, m in zip(cols, (120, 90, 60, 64))), f"{cols} {vp.width()}")
    check("목록: 격자 칸 하나가 한 줄(행 높이)", b.view.gridSize().height() == 28 and b.view.gridSize().width() == vp.width(), str(b.view.gridSize()))
    calls, orig = [], b.mgr.want
    b.mgr.want = lambda o, r, priority=0: calls.append(len(r))
    b._want_visible()
    b.mgr.want = orig
    check("목록: 썸네일을 미리 만들지 않음(요청 0)", calls == [0], str(calls))

    # 열 머리 클릭 = 정렬(콤보·내림차순 동기)
    hx = lambda c: b.header.sectionPosition(c) + b.header.sectionSize(c) // 2  # noqa: E731
    hp = b.header.viewport()
    QTest.mouseClick(hp, Qt.LeftButton, Qt.NoModifier, QPoint(hx(3), 10))
    pump(150)
    files = [i for i in b.model.items if i.kind != "folder"]
    check("목록: 크기 머리 클릭 = 크기 오름차순 + 콤보 동기", b.sort_key == "size" and not b.sort_desc and b.combo_sort.currentData() == "size"
          and [i.size for i in files] == sorted(i.size for i in files))
    QTest.mouseClick(hp, Qt.LeftButton, Qt.NoModifier, QPoint(hx(3), 10))
    pump(150)
    check("목록: 같은 머리 다시 = 내림차순 + 머리에 화살표", b.sort_desc and "↓" in b.hdr_model.headerData(3, Qt.Horizontal))
    b.combo_sort.setCurrentIndex(0)
    b.combo_sort.activated.emit(0)
    pump(100)
    check("목록: 콤보로 이름 고르면 이름 오름차순 → 열 머리가 따라감", b.sort_key == "name" and not b.sort_desc
          and "↑" in b.hdr_model.headerData(0, Qt.Horizontal) and "↓" not in b.hdr_model.headerData(3, Qt.Horizontal))
    b.set_sort("name", False)
    pump(100)

    # 열 너비 조절
    before = [b.header.sectionSize(i) for i in range(4)]
    b._set_sec(1, before[1] + 30)
    b.header.sectionResized.emit(1, before[1], before[1] + 30)
    pump(80)
    check("목록: 열 너비 조절이 델리게이트에 반영", b.delegate.cols[1] == before[1] + 30 and sum(b.delegate.cols) == vp.width(), str(b.delegate.cols))
    b._set_sec(1, before[1])
    b._push_cols(vp.width())

    # 행 동작: 클릭 = 선택, 더블클릭 = 열기, 더블클릭 폴더, 선택, 키 이동
    opened = []
    b.openRequested.connect(opened.append)
    rows = {it.name: n for n, it in enumerate(b.model.items)}
    fn = next(it for it in b.model.items if it.kind == "video")
    n = b.model.items.index(fn)
    ctr = view.visualRect(b.model.index(n)).center()
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, ctr)
    pump(150)
    check("목록: 파일 한 번 클릭 = 선택만(열지 않음)", not opened and [i.path for i in b.selected_items()] == [fn.path])
    QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, ctr)
    pump(150)
    check("목록: 파일 더블클릭 = 열기(보기)", len(opened) == 1 and opened[0].path == fn.path)
    win.show_browser(MEDIA)
    pump(300)
    # 다중 선택: Cmd/Ctrl 클릭 + Shift 클릭
    a, c = view.visualRect(b.model.index(1)).center(), view.visualRect(b.model.index(3)).center()
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, a)
    pump(80)
    win.show_browser(MEDIA)
    pump(300)
    ctl = Qt.ControlModifier
    b.clear_selection()
    QTest.mouseClick(vp, Qt.LeftButton, ctl, view.visualRect(b.model.index(1)).center())
    QTest.mouseClick(vp, Qt.LeftButton, ctl, c)
    pump(120)
    check("목록: Ctrl 클릭으로 여러 개 선택", sorted(i.row() for i in view.selectionModel().selectedIndexes()) == [1, 3])
    QTest.mouseClick(vp, Qt.LeftButton, ctl, c)
    pump(80)
    check("목록: Ctrl 클릭으로 해제", sorted(i.row() for i in view.selectionModel().selectedIndexes()) == [1])
    sel_paths = [i.path for i in b.selected_items()]
    b.set_view_kind("grid")
    pump(200)
    check("목록→아이콘 전환 후에도 선택 유지", [i.path for i in b.selected_items()] == sel_paths)
    b.set_view_kind("table")
    pump(200)
    check("아이콘→목록 전환 후에도 선택 유지", [i.path for i in b.selected_items()] == sel_paths)
    b.clear_selection()
    folder = next((i for i in b.model.items if i.kind == "folder"), None)
    if folder is not None:
        QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, view.visualRect(b.model.index(b.model.items.index(folder))).center())
        check("목록: 폴더 더블클릭 = 들어감", wait(lambda: b.folder == folder.path and not b._loading), str(b.folder))
        b.go_up()
        check("목록: 위로 → 원래 폴더", wait(lambda: b.folder == MEDIA and not b._loading))
    # 키 이동
    b.clear_selection()
    view.setCurrentIndex(b.model.index(0))
    view.setFocus()
    QTest.keyClick(view, Qt.Key_Down)
    pump(80)
    check("목록: ↓ 키로 다음 줄로 이동", view.currentIndex().row() == 1, str(view.currentIndex().row()))
    # 컨텍스트 메뉴·드래그 데이터는 격자와 같은 모델이 만든다
    md = b.model.mimeData([b.model.index(n)])
    check("목록: 끌기 데이터(ITEMS_MIME) 격자와 동일", md.hasFormat("application/x-oneview-items") or fn.kind == "folder")
    b.view.select_mode = False

    # ---------- 탭 ----------
    t0 = b.tab_i
    QTest.mouseClick(b.b_newtab, Qt.LeftButton)
    pump(200)
    check("탭: + 로 새 탭(지금 폴더)", len(b.tabs) == 2 and b.tab_i == 1 and b.folder == MEDIA and b.tabbar.count() == 2)
    check("탭: 탭 이름 = 폴더 이름 + 닫기 단추", b.tabbar.tabText(1) == MEDIA.name and b.tabbar.tabButton(1, b.tabbar.ButtonPosition.RightSide) is not None)
    sub = next((i.path for i in b.model.items if i.kind == "folder"), None)
    if sub is not None:
        b.navigate(sub)
        wait(lambda: b.folder == sub and not b._loading)
        QTest.mouseClick(b.tabbar, Qt.LeftButton, Qt.NoModifier, b.tabbar.tabRect(0).center())
        pump(250)
        check("탭: 눌러서 전환 + 각 탭의 폴더·기록 유지", b.tab_i == 0 and b.folder == MEDIA and b.tabs[1].back == [MEDIA] and b._back is b.tabs[0].back)
        b.next_tab()
        pump(200)
        check("탭: 다음 탭 = 2번 탭 폴더, 뒤로 기록 유지", b.folder == sub and b._back == [MEDIA])
        b.go_back()
        wait(lambda: b.folder == MEDIA and not b._loading)
    b.prev_tab()
    pump(150)
    b.b_vgrid.click()
    pump(250)
    win.grab().save(str(OUT / "grid.png"))
    b.b_vlist.click()
    pump(300)
    win.grab().save(str(OUT / "list.png"))
    QTest.mouseClick(b.tabbar.tabButton(1, b.tabbar.ButtonPosition.RightSide), Qt.LeftButton)
    pump(200)
    check("탭: × 로 닫기 + 1개 남으면 닫기 단추 없음", len(b.tabs) == 1 and b.tabbar.tabButton(0, b.tabbar.ButtonPosition.RightSide) is None and not b.close_tab())

    # ---------- 경로 칸 ----------
    b.edit_path()
    check("경로: 단축 동작으로 칸에 포커스 + 전체 선택", win.focusWidget() is b.path_edit and b.path_edit.selectedText() == str(MEDIA))
    tmp = Path(tempfile.mkdtemp(prefix="oneview-finder-")) / "한글 공백 폴더"
    tmp.mkdir()
    (tmp / "x.png").write_bytes(b"x")
    try:
        b.path_edit.setText(str(tmp))
        QTest.keyClick(b.path_edit, Qt.Key_Return)
        check("경로: 한글·공백 경로 입력 + Enter = 이동", wait(lambda: b.folder == tmp and not b._loading), str(b.folder))
        b.edit_path()
        b.path_edit.setText(str(tmp / "없는 폴더"))
        QTest.keyClick(b.path_edit, Qt.Key_Return)
        pump(150)
        check("경로: 없는 경로는 이동하지 않고 표시", b.folder == tmp and b.path_edit.property("bad") is True)
        QTest.keyClick(b.path_edit, Qt.Key_Escape)
        pump(80)
        check("경로: Esc = 취소(현재 경로로 되돌림)", b.path_edit.text() == str(tmp) and b.path_edit.property("bad") is False)
        b.edit_path()
        b.path_edit.setText("~")
        QTest.keyClick(b.path_edit, Qt.Key_Return)
        check("경로: ~ = 홈 폴더", wait(lambda: b.folder == Path.home() and not b._loading), str(b.folder))
        # 숨김 토글
        (tmp / ".hidden_dir").mkdir()
        b.navigate(tmp)
        wait(lambda: b.folder == tmp and not b._loading)
        check("숨김: 기본은 숨김 파일 안 보임", all(not i.name.startswith(".") for i in b.model.items))
        QTest.mouseClick(b.b_hidden, Qt.LeftButton)
        check("숨김: 토글하면 보임", wait(lambda: not b._loading and any(i.name == ".hidden_dir" for i in b.model.items)) and b.b_hidden.isChecked())
        QTest.mouseClick(b.b_hidden, Qt.LeftButton)
        check("숨김: 다시 토글하면 숨김", wait(lambda: not b._loading and all(not i.name.startswith(".") for i in b.model.items)))
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)
    QTest.mouseClick(b.b_refresh, Qt.LeftButton)
    check("파인더: 새로 고침 단추", wait(lambda: not b._loading and bool(b.model.items) or b.folder is not None))
    # 설정 저장
    b.set_view_kind("table")
    b.save(win.cfg)
    check("파인더: 보기·숨김 설정 저장", str(win.cfg.value("br_view")) == "table" and str(win.cfg.value("br_hidden")).lower() in ("false", "0"))
    # 복원
    b.set_view_kind(keep if keep in ("grid", "table") else "grid")
    win.show_browser(MEDIA)
    pump(200)
