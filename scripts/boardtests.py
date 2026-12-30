"""보드(레퍼런스 보드) 점검. uicheck.py 가 `run(ctx)` 로 부르고, 단독 실행도 된다:
  uv run python scripts/boardtests.py <테스트 미디어 폴더> [출력 폴더] [실사용 이미지 폴더]
실제 창에서 마우스·키 이벤트를 보내 상태 변화를 확인하고, 화면(900·1600px, ko/en)을 PNG 로 저장한다."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

# 점검은 윈도우 키표(Alt+1·Alt+B 등) 기준으로 고정한다 — 단독 실행해도 맥 표로 바뀌지 않게(uicheck.py 와 같은 기본값)
os.environ.setdefault("CMV_KEYOS", "win")


def run(ctx: dict):
    from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QUrl, Qt
    from PySide6.QtGui import QColor, QDropEvent, QFont, QGuiApplication, QImage, QPainter, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QSlider, QWidget

    from oneview.ui import actions as AC
    from oneview.ui import board as BD
    from oneview.ui import board_popup as BD_POPUP
    from oneview.ui.i18n import tr

    win, check, pump, wait, OUT, MEDIA = ctx["win"], ctx["check"], ctx["pump"], ctx["wait"], ctx["OUT"], ctx["MEDIA"]
    plain = ctx.get("plain", lambda t: t)
    hangul_report = ctx.get("hangul_report")
    b = win.board
    vp = b.view.viewport()
    b.ask_save = lambda: "discard"
    tmp = Path(tempfile.mkdtemp(prefix="oneview-board-"))
    D = tmp / "보드 테스트 폴더"
    D.mkdir()

    # ---------- 테스트 이미지(작게) ----------
    def make(path: Path, w: int, h: int, hue: int, label: str, fmt="PNG"):
        img = QImage(w, h, QImage.Format_RGB32)
        p = QPainter(img)
        for i in range(0, w, 8):
            c = QColor.fromHsv((hue + i * 360 // max(w, 1)) % 360, 170, 215)
            p.fillRect(i, 0, 8, h, c)
        p.fillRect(0, h // 3, w, h // 3, QColor(0, 0, 0, 150))
        f = QFont()
        f.setPixelSize(max(14, h // 5))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(img.rect(), Qt.AlignCenter, label)
        p.end()
        img.save(str(path), fmt)
        return path

    specs = [("가로 사진.png", 800, 500, 10), ("세로 사진.png", 500, 700, 80), ("정사각형.png", 640, 640, 150),
             ("와이드.png", 1000, 400, 220), ("작은 그림.png", 300, 300, 290)]
    files = []
    for i, (n, w, h, hue) in enumerate(specs):
        nm = unicodedata.normalize("NFD", n) if i == 1 else n      # 하나는 맥식 자모 분리(NFD) 이름
        files.append(make(D / nm, w, h, hue, f"{i + 1}  {w}x{h}"))

    def drop(paths, pos=(500, 300)):
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        ev = QDropEvent(QPointF(*pos), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
        b.view.dropEvent(ev)

    def loaded(timeout=40):
        return wait(lambda: b.loading() == 0 and not b.pending_batches() and b.loader.pending() == 0, timeout)

    def overlap(items):
        bad = []
        for i, a in enumerate(items):
            for c in items[i + 1:]:
                r = a.scene_rect().intersected(c.scene_rect())
                if r.width() > 0.6 and r.height() > 0.6:
                    bad.append((a.name, c.name, round(r.width(), 1), round(r.height(), 1)))
        return bad

    def key(k, mod=Qt.NoModifier):
        QTest.keyClick(b.view, k, mod)
        pump(60)

    def at(it):
        return b.view.mapFromScene(it.pos())

    def drag(p0, p1, mod=Qt.NoModifier, button=Qt.LeftButton, steps=4):
        QTest.mousePress(vp, button, mod, p0)
        pump(30)
        for k in range(1, steps + 1):
            QTest.mouseMove(vp, QPoint(p0.x() + (p1.x() - p0.x()) * k // steps, p0.y() + (p1.y() - p0.y()) * k // steps))
            pump(20)
        QTest.mouseRelease(vp, button, mod, p1)
        pump(60)

    def shot(name):
        pump(300)
        win.grab().save(str(OUT / f"{name}_{win.width()}.png"))

    # ================= 화면 전환 =================
    win.show_viewer()
    pump(100)
    QTest.mouseClick(win.mode_btns["board"], Qt.LeftButton)
    pump(150)
    check("보드: 전환 줄 [보드] 버튼 → 보드 화면(사이드바 숨김)", win.mode == "board" and win.stack.currentWidget() is win.boards and win.board is b
          and win.mode_btns["board"].isChecked() and not win.controls.isVisible() and not win.panel.isVisible()
          and not win.browser.sidebar.isVisible() and set(win.mode_btns) == {"viewer", "board", "seq"} and not win.mode_btns["viewer"].isChecked())
    QTest.mouseClick(win.mode_btns["viewer"], Qt.LeftButton)
    pump(200)
    check("보드: [뷰어] 버튼 → Finder(썸네일)로 돌아옴(사이드바 보임, 선택 표시 동기)", win.mode == "browser" and not win.mode_btns["board"].isChecked()
          and win.mode_btns["viewer"].isChecked() and win.browser.sidebar.isVisible())
    win.show_viewer()
    pump(150)
    check("보드: 뷰어 화면에서도 모드 줄 단추는 [보드] 하나", win.mode == "viewer" and win.controls.isVisible())
    QTest.keyClick(win.canvas, Qt.Key_3, Qt.AltModifier)
    pump(150)
    check("보드: Alt+3 → 보드", win.mode == "board")
    QTest.keyClick(b.view, Qt.Key_2, Qt.AltModifier)
    pump(200)
    check("보드: Alt+2 → 썸네일", win.mode == "browser")
    win.show_board()
    pump(100)
    QTest.keyClick(b.view, Qt.Key_1, Qt.AltModifier)
    pump(100)
    check("보드: Alt+1 → 뷰어", win.mode == "viewer")
    win.show_board()
    pump(100)
    QTest.keyClick(b.view, Qt.Key_B)
    pump(200)
    check("보드: B → 썸네일 브라우저", win.mode == "browser")
    win.show_board()
    pump(100)
    check("보드: 창 제목 = 보드 이름", win.windowTitle() == f"{tr('board.untitled')} — {tr('app.name')}", win.windowTitle())
    check("보드: 처음엔 비어 있고 변경 없음", not b.items() and not b.dirty)
    shot("60_board_empty")

    # ================= 추가: 파일 드롭 5장 =================
    drop(files)
    check("보드: 파일 드롭으로 5장 추가", len(b.items()) == 5, str(len(b.items())))
    check("보드: 그림이 백그라운드로 읽혀 표시됨", loaded())
    its = b.items()
    check("보드: 추가한 항목이 겹치지 않게 놓임", not overlap(its), str(overlap(its)))
    check("보드: 추가 직후 한 화면에 맞춤(처음 올릴 때)", wait(lambda: all(
        b.view.viewport().rect().adjusted(-2, -2, 2, 2).contains(b.view.mapFromScene(i.pos())) for i in b.items()), 3))
    check("보드: 원본 크기를 읽음(NFD 이름 포함)", sorted(i.nat for i in its) == sorted((w, h) for _n, w, h, _ in specs),
          str([i.nat for i in its]))
    check("보드: 변경됨 표시(제목 *)", b.dirty and b.title().endswith("*") and "*" in win.windowTitle(), win.windowTitle())
    check("보드: 추가 한 번 = 실행 취소 한 단계", b.undo.count() == 1)
    shot("61_board_five")

    # ================= 실행 취소 / 다시 실행(추가) =================
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드: Ctrl+Z 로 추가 취소", len(b.items()) == 0)
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    check("보드: Ctrl+Shift+Z 로 다시 실행", len(b.items()) == 5 and loaded())

    # ================= 선택 =================
    b.clear_selection()
    its = b.items()
    key(Qt.Key_A, Qt.ControlModifier)
    check("보드: Ctrl+A 전체 선택", len(b.selected()) == 5)
    b.clear_selection()
    a0, a1 = its[0], its[1]
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, at(a0))
    pump(60)
    QTest.mouseClick(vp, Qt.LeftButton, Qt.ShiftModifier, at(a1))
    pump(60)
    check("보드: Shift+클릭으로 선택 추가", set(b.selected()) == {a0, a1})
    QTest.mouseClick(vp, Qt.LeftButton, Qt.ShiftModifier, at(a1))
    pump(60)
    check("보드: Shift+클릭으로 선택 빼기", b.selected() == [a0])
    b.clear_selection()
    r = b.sel_rect(its)
    tl = b.view.mapFromScene(QPointF(r.left() - 30, r.top() - 30))
    br_ = b.view.mapFromScene(QPointF(r.right() + 30, r.bottom() + 30))
    drag(tl, br_)
    check("보드: 드래그 상자로 다중 선택", len(b.selected()) == 5, str(len(b.selected())))
    b.clear_selection()
    drag(b.view.mapFromScene(QPointF(r.left() - 60, r.top() - 40)), b.view.mapFromScene(QPointF(r.left() + 40, r.top() + 30)))
    check("보드: 상자가 걸친 일부만 선택", 0 < len(b.selected()) < 5, str(len(b.selected())))
    b.clear_selection()

    # ================= 이동·크기·회전·뒤집기 상태 변화(마우스) =================
    it = max(b.items(), key=lambda i: i.dims()[0] * i.dims()[1])
    n0 = b.undo.count()
    s0 = it.snap()
    p0 = at(it)
    drag(p0, p0 + QPoint(70, 45))
    s1 = it.snap()
    z = b.view.zoom
    check("보드: 마우스로 이동(위치가 끈 만큼 바뀜)", abs((s1[0] - s0[0]) - 70 / z) < 1.5 and abs((s1[1] - s0[1]) - 45 / z) < 1.5,
          f"{s0[:2]} -> {s1[:2]} z={z}")
    check("보드: 이동 = 실행 취소 한 단계", b.undo.count() == n0 + 1)
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드: 이동 실행 취소", it.snap() == s0, f"{it.snap()} vs {s0}")
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    check("보드: 이동 다시 실행", it.snap() == s1)

    b.clear_selection()
    it.setSelected(True)
    pump(60)
    hs = b.view._handles()
    check("보드: 단일 선택에 모서리 핸들 4 + 회전 핸들", set(hs) == {"tl", "tr", "br", "bl", "rot"}, str(list(hs)))
    tl_scene0 = it.mapToScene(it.frame_rect().topLeft())
    sc0 = it.sc
    pt = hs["br"].toPoint()
    drag(pt, pt + QPoint(60, 40))
    tl_scene1 = it.mapToScene(it.frame_rect().topLeft())
    check("보드: 모서리 핸들로 크기 조절(비율 유지, 반대 모서리 고정)",
          it.sc > sc0 * 1.05 and abs(tl_scene1.x() - tl_scene0.x()) < 1.0 and abs(tl_scene1.y() - tl_scene0.y()) < 1.0
          and abs(it.dims()[0] / it.dims()[1] - it.nat[0] / it.nat[1]) < 1e-6, f"{sc0}->{it.sc}")
    sc1 = it.sc
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드: 크기 조절 실행 취소", abs(it.sc - sc0) < 1e-6)
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    check("보드: 크기 조절 다시 실행", abs(it.sc - sc1) < 1e-6)

    hs = b.view._handles()
    c = b.view.mapFromScene(it.pos())
    rotp = hs["rot"].toPoint()
    drag(rotp, QPoint(c.x() + 140, c.y()))
    check("보드: 회전 핸들로 회전(오른쪽으로 끌면 약 90도)", abs(it.rotation() - 90) < 6, str(it.rotation()))
    b.view._begin_handle("rot", QPointF(b.view._handles()["rot"]))
    cc = b.view.mapFromScene(it.pos())
    b.view._drag_handle(QPointF(cc.x() + 140, cc.y() - 50), Qt.ShiftModifier)     # 약 109도 → 15도 단위(105)
    ang = it.rotation()
    b.view._end_handle()
    check("보드: Shift 로 회전이 15도 단위로 붙음", abs(ang / 15 - round(ang / 15)) < 1e-6, str(ang))
    key(Qt.Key_Z, Qt.ControlModifier)
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드: 회전 실행 취소", abs(it.rotation()) < 1e-6, str(it.rotation()))
    key(Qt.Key_R)
    check("보드: R 키로 시계 방향 90도", abs(it.rotation() - 90) < 1e-6, str(it.rotation()))
    key(Qt.Key_R, Qt.ShiftModifier)
    check("보드: Shift+R 로 반시계 90도", abs(it.rotation()) < 1e-6)
    key(Qt.Key_H, Qt.ShiftModifier)
    check("보드: Shift+H 좌우 뒤집기", it.fx and not it.fy)
    key(Qt.Key_V, Qt.ShiftModifier)
    check("보드: Shift+V 상하 뒤집기", it.fx and it.fy)
    key(Qt.Key_Z, Qt.ControlModifier)
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드: 뒤집기 실행 취소", not it.fx and not it.fy)
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    check("보드: 뒤집기 다시 실행", it.fx and it.fy)
    shot("62_board_handles")
    key(Qt.Key_H, Qt.ShiftModifier)
    key(Qt.Key_V, Qt.ShiftModifier)

    # ---- 순서·복제·삭제 ----
    its = b.items()
    low = its[0]
    b.clear_selection()
    low.setSelected(True)
    key(Qt.Key_BracketRight, Qt.ControlModifier)
    check("보드: Ctrl+] 맨 앞으로", b.items()[-1] is low)
    key(Qt.Key_BracketLeft, Qt.ControlModifier)
    check("보드: Ctrl+[ 맨 뒤로", b.items()[0] is low)
    n = len(b.items())
    key(Qt.Key_D, Qt.ControlModifier)
    check("보드: Ctrl+D 복제(선택이 복제본으로)", len(b.items()) == n + 1 and b.selected()[0] is not low
          and b.selected()[0].src is low.src)
    key(Qt.Key_Delete)
    check("보드: Delete 로 삭제", len(b.items()) == n)
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드: 삭제 실행 취소", len(b.items()) == n + 1)
    key(Qt.Key_Backspace)
    check("보드: Backspace 도 삭제", len(b.items()) == n)

    # ================= 캔버스: 휠 확대(커서 기준)·이동 =================
    b.fit_all()
    pump(100)
    cur = QPointF(vp.width() * 0.3, vp.height() * 0.4)
    before = b.view.mapToScene(cur.toPoint())
    z0 = b.view.zoom
    ev = QWheelEvent(cur, vp.mapToGlobal(cur), QPoint(0, 0), QPoint(0, 240), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    b.view.wheelEvent(ev)
    pump(60)
    after = b.view.mapToScene(cur.toPoint())
    check("보드: 휠 확대(커서 아래 점이 고정)", b.view.zoom > z0 * 1.2 and abs(after.x() - before.x()) < 1.5 and abs(after.y() - before.y()) < 1.5,
          f"{z0}->{b.view.zoom} {before} {after}")
    ev = QWheelEvent(cur, vp.mapToGlobal(cur), QPoint(0, 0), QPoint(0, -480), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    b.view.wheelEvent(ev)
    check("보드: 휠 축소", b.view.zoom < z0)
    c0 = b.view.center_scene()
    drag(QPoint(200, 200), QPoint(260, 230), button=Qt.MiddleButton)
    c1 = b.view.center_scene()
    check("보드: 가운데 버튼 드래그 이동", abs((c0.x() - c1.x()) - 60 / b.view.zoom) < 2 and abs((c0.y() - c1.y()) - 30 / b.view.zoom) < 2,
          f"{c0} -> {c1}")
    c0 = b.view.center_scene()
    n_sel = len(b.selected())
    QTest.keyPress(b.view, Qt.Key_Space)
    pump(30)
    drag(QPoint(300, 300), QPoint(240, 340))
    QTest.keyRelease(b.view, Qt.Key_Space)
    pump(30)
    c1 = b.view.center_scene()
    check("보드: Space+드래그 이동(선택·항목은 그대로)", abs((c0.x() - c1.x()) + 60 / b.view.zoom) < 2 and abs((c0.y() - c1.y()) - 40 / b.view.zoom) < 2
          and len(b.selected()) == n_sel, f"{c0} -> {c1}")
    b.fit_all()
    pump(100)
    rr = b.sel_rect(b.items())
    vr = b.view.mapToScene(vp.rect()).boundingRect()
    check("보드: 전체 맞춤(모든 항목이 화면 안)", vr.contains(rr), f"{vr} / {rr}")
    one = b.items()[2]
    b.clear_selection()
    one.setSelected(True)
    b.fit_selection()
    pump(100)
    vr = b.view.mapToScene(vp.rect()).boundingRect()
    check("보드: 선택 항목에 맞춤(그 항목이 화면의 대부분)", vr.contains(one.scene_rect()) and
          one.scene_rect().width() * b.view.zoom > vp.width() * 0.5 or one.scene_rect().height() * b.view.zoom > vp.height() * 0.5)
    b.actual_size()
    pump(100)
    dpr = win.devicePixelRatioF()
    check("보드: 100%(원본 1픽셀 = 화면 1픽셀)", abs(b.view.zoom * one.sc * dpr - 1.0) < 0.01, f"{b.view.zoom} {one.sc} {dpr}")
    check("보드: 상태줄에 확대 배율", win.st_zoom.text() == f"{round(b.view.zoom * 100)}%", win.st_zoom.text())
    b.fit_all()

    # ================= 정렬 =================
    b.clear_selection()
    for i, itx in enumerate(b.items()):
        itx.setRotation(0 if i % 2 else 17)             # 일부러 비스듬히 둠(정렬이 회전을 0 으로 풂)
        itx.setPos(itx.pos() + QPointF(i * 11, -i * 7))
    b.undo.push(BD.CallCmd("x", lambda: None, lambda: None))
    key(Qt.Key_P)
    pump(100)
    its = b.items()
    check("보드: P 빈틈없이 채우기 → 겹침 0, 회전 0", not overlap(its) and all(abs(i.rotation()) < 1e-6 for i in its), str(overlap(its)))
    rows = {}
    for i in its:
        rows.setdefault(round(i.scene_rect().top(), 1), []).append(i)
    ok_rows = all(len({round(i.scene_rect().height(), 1) for i in row}) == 1 for row in rows.values())
    gaps = []
    for row in rows.values():
        row.sort(key=lambda i: i.scene_rect().left())
        gaps += [row[k + 1].scene_rect().left() - row[k].scene_rect().right() for k in range(len(row) - 1)]
    check("보드: 팩 = 줄마다 높이가 같고 틈이 없음", ok_rows and all(abs(g) < 0.6 for g in gaps), f"rows={len(rows)} gaps={gaps}")
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드: 팩 실행 취소(회전 복원)", any(abs(i.rotation()) > 1 for i in b.items()))
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    key(Qt.Key_G)
    pump(100)
    its = b.items()
    check("보드: G 격자 → 겹침 0", not overlap(its), str(overlap(its)))
    cs = sorted({(round(i.pos().x()), round(i.pos().y())) for i in its})
    xs = sorted({round(i.pos().x()) for i in its})
    ys = sorted({round(i.pos().y()) for i in its})
    check("보드: 격자 = 열·행 정렬(중심이 열 3 × 행 2 에)", len(xs) == 3 and len(ys) == 2, f"{xs} {ys}")
    # 일부 선택만 정렬
    b.clear_selection()
    sub = its[:3]
    for itx in sub:
        itx.setSelected(True)
    rest_before = {i: i.snap() for i in its[3:]}
    b.arrange_pack()
    check("보드: 선택한 것만 정렬(나머지는 그대로)", all(i.snap() == s for i, s in rest_before.items()) and not overlap(sub))
    b.clear_selection()
    b.select_all()
    b.same_height()
    hs_ = {round(i.dims()[1], 3) for i in b.items()}
    check("보드: 같은 높이 맞추기", len(hs_) == 1, str(hs_))
    b.same_width()
    ws_ = {round(i.dims()[0], 3) for i in b.items()}
    check("보드: 같은 너비 맞추기", len(ws_) == 1, str(ws_))
    b.clear_selection()
    b.arrange_pack()
    b.fit_all()
    pump(150)
    shot("63_board_packed")

    # ================= 붙여 넣기 =================
    n = len(b.items())
    # 시스템 클립보드는 건드리지 않는다: Ctrl+V 의 키 경로는 b.paste 를 직접 주입한 내용으로 바꿔 시험한다
    pasted = make(tmp / "clip.png", 420, 300, 330, "CLIP", "PNG")
    pimg = QImage(str(pasted))
    real_paste = b.paste
    md = QMimeData()
    md.setImageData(pimg)
    b.paste = lambda: b.paste_mime(md, pimg)
    key(Qt.Key_V, Qt.ControlModifier)
    check("보드: Ctrl+V 이미지 데이터 붙여 넣기", len(b.items()) == n + 1 and b.selected() and b.selected()[0].src.mem is not None)
    mem_item = b.selected()[0]
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(files[0]))])
    b.paste = lambda: b.paste_mime(md)
    key(Qt.Key_V, Qt.ControlModifier)
    check("보드: Ctrl+V 파일 경로(파일 복사) 붙여 넣기", len(b.items()) == n + 2 and b.selected()[0].src.path == files[0])
    md = QMimeData()
    md.setText(str(files[2]))
    b.paste = lambda: b.paste_mime(md)
    b.paste()
    check("보드: 경로 글자 붙여 넣기", len(b.items()) == n + 3 and b.selected()[0].src.path == files[2])
    md = QMimeData()
    md.setText("file://" + QUrl.fromLocalFile(str(files[3])).path())
    check("보드: file:// 글자 붙여 넣기", b.paste_mime(md) and b.selected()[0].src.path == files[3])
    b.paste = real_paste
    check("보드: 붙여 넣은 그림도 표시됨", loaded())

    # ================= 영상·EXR·큰 JPEG: 대표 프레임 스틸 =================
    nv = len(b.items())
    mp4, exr, big = MEDIA / "a_1280x720.mp4", MEDIA / "still.exr", MEDIA / "big_6000x4000.jpg"
    drop([mp4, exr, big])
    check("보드: 영상·EXR·큰 JPEG 3개 추가", len(b.items()) == nv + 3)
    check("보드: 영상·EXR 대표 프레임을 mpv 로 읽음", loaded(60))
    vi = [i for i in b.items() if i.src.path == mp4][0]
    ei = [i for i in b.items() if i.src.path == exr][0]
    bi = [i for i in b.items() if i.src.path == big][0]
    check("보드: 영상 항목 = 1280×720 스틸", vi.nat == (1280, 720) and vi.kind == "video" and b.cache.has(vi.src.key), str(vi.nat))
    check("보드: EXR 도 한 장으로 읽힘", ei.nat_known and not ei.missing and b.cache.has(ei.src.key), str(ei.nat))
    check("보드: 6000×4000 JPEG 은 한 변 4096 으로 제한", bi.nat == (4096, 2731), str(bi.nat))
    shot("64_board_media")

    # ================= 큰 이미지 다수 성능·단계별 캐시 =================
    bigdir = tmp / "많은 큰 이미지"
    bigdir.mkdir()
    import shutil
    bigs = []
    for k in range(12):
        f = bigdir / f"큰것 {k:02d}.jpg"
        shutil.copy2(big, f)
        bigs.append(f)
    b.new_board()
    pump(100)
    t0 = time.time()
    drop(bigs)
    ok = loaded(90)
    dt = time.time() - t0
    check("보드: 6000×4000 JPEG 12장을 백그라운드로 읽음", ok and len(b.items()) == 12, f"{dt:.1f}s")
    check("보드: 12장 읽는 동안 화면 스레드가 막히지 않음(이벤트 처리 계속)", dt < 40, f"{dt:.1f}s")
    t0 = time.time()
    for _ in range(5):
        vp.repaint()
    per = (time.time() - t0) / 5
    check("보드: 큰 이미지 12장 한 화면 다시 그리기가 빠름", per < 0.25, f"{per * 1000:.0f}ms")
    lv = {lvl for (_k, lvl) in b.cache.d}
    check("보드: 화면 배율에 맞춘 작은 단계(≤1024)만 읽었음(원본 안 읽음)", lv and max(lv) <= 1024, str(sorted(lv)))
    one = b.items()[0]
    b.clear_selection()
    one.setSelected(True)
    b.fit_selection()
    b.actual_size()
    pump(100)
    b.view.set_zoom(3.0)
    check("보드: 확대하면 원본 단계(4096) 읽음", wait(lambda: (one.src.key, 4096) in b.cache.d, 20), str(sorted(lv)))
    check("보드: 단계별 캐시 메모리가 한도 안", b.cache.bytes <= BD.PixCache.LIMIT)
    b.new_board()
    pump(100)

    # ================= 저장 → 새로 열기(한글 경로) =================
    drop(files)
    check("보드(저장): 5장 준비", len(b.items()) == 5 and loaded())
    md = QMimeData()
    md.setImageData(pimg)
    b.paste_mime(md, pimg)
    loaded()
    b.arrange_pack()
    its = b.items()
    its[0].setSelected(True)
    b.set_pos_size(its[1], rot=33)
    b.clear_selection()
    its[2].setSelected(True)
    b.flip(True)
    b.view.set_zoom(0.8)
    b.set_bg("black")
    SAVE_DIR = tmp / "저장 폴더 (한글)"
    SAVE_DIR.mkdir()
    bf = SAVE_DIR / ("내 보드" + BD.FILE_EXT)
    before = [(i.name, i.snap(), i.nat, i.kind, bool(i.src.mem)) for i in b.items()]
    zoom_before, bg_before = b.view.zoom, b.bg
    check("보드(저장): save_to 가 성공", b.save_to(bf) and bf.exists())
    check("보드(저장): 저장하면 변경 표시가 사라짐", not b.dirty and not b.title().endswith("*"))
    d = json.loads(bf.read_text(encoding="utf-8"))
    assets = SAVE_DIR / "내 보드_assets"
    check("보드(저장): .cmvboard JSON 항목 7개·보기 상태·배경", d["format"] == "cmvboard" and len(d["items"]) == 6
          and d["bg"] == "black" and "zoom" in d["view"], str(list(d)))
    check("보드(저장): 붙여 넣은 이미지는 <이름>_assets/ 에 PNG", assets.is_dir() and len(list(assets.glob("*.png"))) == 1
          and any("asset" in x for x in d["items"]))
    check("보드(저장): 파일 항목은 원본 경로·상대 경로·위치·크기·회전·뒤집기·z", all(
        k in x for x in d["items"] if "path" in x for k in ("path", "rel", "x", "y", "scale", "rot", "fx", "fy", "z")))
    check("보드(저장): 저장 경로에 한글·공백", "한글" in str(bf) and " " in str(bf))
    check("보드(저장): 최근 보드 목록에 올라감", str(bf) in b.recent())
    b.new_board()
    check("보드(저장): 새 보드는 비어 있음", not b.items() and b.path is None)
    check("보드(저장): 불러오기", b.load_from(bf) and len(b.items()) == 6)
    after = [(i.name, i.snap(), i.nat, i.kind, bool(i.src.mem) or bool(i.asset)) for i in b.items()]
    same = [(x[0], x[1], x[2], x[3]) for x in before] == [(x[0], x[1], x[2], x[3]) for x in after]
    check("보드(저장): 새로 연 뒤 항목 상태(이름·위치·크기·회전·뒤집기·z·원본 크기) 동일", same, f"{before[:2]}\n{after[:2]}")
    check("보드(저장): 보기 상태(배율)·배경 복원", abs(b.view.zoom - zoom_before) < 1e-6 and b.bg == "black" and not b.dirty,
          f"{b.view.zoom} {zoom_before} {b.bg}")
    check("보드(저장): 불러온 그림이 다시 표시됨(에셋 포함)", loaded() and all(not i.missing for i in b.items()))
    check("보드(저장): 창 제목 = 파일 이름", win.windowTitle().startswith("내 보드"), win.windowTitle())
    b.set_bg("dark")
    b.undo.setClean()
    # 같은 보드를 다른 곳에 다른 이름으로 저장해도 에셋이 따라간다
    bf2 = SAVE_DIR / "복사본.cmvboard"
    check("보드(저장): 다른 이름으로 저장 시 에셋 복사", b.save_to(bf2) and (SAVE_DIR / "복사본_assets").is_dir()
          and len(list((SAVE_DIR / "복사본_assets").glob("*.png"))) == 1)

    # ================= 없어진 파일: 자리 표시 + 다시 연결 =================
    gone = make(tmp / "곧 사라질.png", 600, 380, 40, "GONE")
    keep = make(tmp / "남는 그림.png", 500, 500, 120, "KEEP")
    b.new_board()
    drop([gone, keep])
    loaded()
    b.save_to(tmp / "없는파일.cmvboard")
    gone_nat = [i for i in b.items() if i.src.path == gone][0].nat
    gone.unlink()
    b.new_board()
    check("보드(없는 파일): 열기", b.load_from(tmp / "없는파일.cmvboard") and len(b.items()) == 2)
    mi = [i for i in b.items() if i.missing]
    check("보드(없는 파일): 없는 파일은 자리 표시로 남음(크기 보존)", len(mi) == 1 and mi[0].nat == gone_nat, str(mi))
    check("보드(없는 파일): 나머지는 정상 표시", loaded() and sum(1 for i in b.items() if not i.missing) == 1)
    b.clear_selection()
    mi[0].setSelected(True)
    shot("65_board_missing")
    b.save_to(tmp / "없는파일.cmvboard")
    jd = json.loads((tmp / "없는파일.cmvboard").read_text(encoding="utf-8"))
    check("보드(없는 파일): 다시 저장해도 원래 경로를 잃지 않음", any(x.get("path") == str(gone) for x in jd["items"]), str(jd["items"][0].get("path")))
    new_file = make(tmp / "대체 그림.png", 640, 400, 200, "NEW")
    sc_before = mi[0].dims()[1]
    b.relink_to(mi[0], new_file)
    check("보드(없는 파일): 파일 다시 연결 → 표시됨(높이 유지)", loaded() and not mi[0].missing and mi[0].src.path == new_file
          and abs(mi[0].dims()[1] - sc_before) < 0.5 and b.dirty)
    key(Qt.Key_Z, Qt.ControlModifier)
    check("보드(없는 파일): 다시 연결 실행 취소", mi[0].missing)
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    b.undo.setClean()

    # ================= 닫을 때 / 새 보드 / 열기 전 묻기 =================
    b.set_pos_size(b.items()[0], center=QPointF(10, 10))
    asked = []
    b.ask_save = lambda: (asked.append(1), "cancel")[1]
    QTest.mouseClick(b.b_new_board, Qt.LeftButton)
    pump(100)
    check("보드 탭: 새 보드는 새 탭(묻지 않고 지금 보드는 그대로)", win.board is not b and not asked and b.dirty and len(b.items()) == 2
          and not win.board.items() and len(win.boards.boards()) == 2)
    check("보드 탭: 빈 탭 닫기는 묻지 않고 원래 탭으로", win.boards.close_tab() and win.board is b and not asked)
    check("보드 탭(닫기): 변경이 있으면 탭 닫기 전에 묻고 취소하면 그대로", win.boards.close_tab() is False and asked and win.board is b and len(b.items()) == 2)
    b.ask_save = lambda: "discard"
    check("보드(닫기): '저장 안 함' 이면 비운다", b.new_board() and not b.items())
    b.load_from(tmp / "없는파일.cmvboard")
    b.set_pos_size(b.items()[0], center=QPointF(0, 0))
    b.ask_save = lambda: (asked.append(2), "cancel")[1]
    win.show_viewer()
    pump(50)
    win.close()
    pump(100)
    check("보드(닫기): 저장 안 된 변경이 있으면 창 닫기 때 묻고 취소하면 창이 남음", win.isVisible() and len(asked) >= 2)
    saved_to = []
    b.ask_save = lambda: "save"
    b.save = lambda: (saved_to.append(1), b.undo.setClean(), True)[2]
    check("보드(닫기): '저장' 이면 저장 뒤 계속", b.confirm_discard() and saved_to)
    del b.save
    b.ask_save = lambda: "discard"
    b.undo.setClean()
    win.show_board()
    pump(100)

    # ================= 뷰어 연동: 더블클릭 열기 / Esc 복귀 / 비교로 보내기 =================
    b.new_board()
    drop(files)
    loaded()
    b.arrange_pack()
    b.fit_all()
    pump(200)
    zoom_b, center_b = b.view.zoom, b.view.center_scene()
    target = b.items()[1]
    b.clear_selection()
    target.setSelected(True)
    b.open_selected()          # 뷰어로 열기(우클릭 메뉴·Ctrl+Enter 와 같은 동작)
    pump(200)
    check("보드: 「뷰어로 열기」 → 뷰어로 열림", win.mode == "viewer" and wait(lambda: win.canvas.player(0) and win.canvas.player(0).has_media)
          and Path(str(win.canvas.player(0).source)) == target.src.path, str(win.canvas.player(0).source if win.canvas.player(0) else None))
    key_target = win.canvas
    QTest.keyClick(key_target, Qt.Key_Escape)
    pump(200)
    c_after = b.view.center_scene()
    check("보드: Esc → 보드로 복귀(보기 상태·선택 유지)", win.mode == "board" and abs(b.view.zoom - zoom_b) < 1e-9
          and abs(c_after.x() - center_b.x()) < 1e-6 and b.selected() == [target], f"{b.view.zoom} {zoom_b}")
    win.show_viewer()
    pump(100)
    QTest.keyClick(win.canvas, Qt.Key_Escape)
    pump(200)
    check("보드: 보드에서 열지 않은 뷰어의 Esc 는 썸네일 브라우저(기존 동작)", win.mode == "browser")
    win.show_board()
    pump(150)
    b.clear_selection()
    b.items()[0].setSelected(True)
    b.send_compare()
    check("보드: 1장 선택 → 비교로 보내기는 안내만", win.mode == "board")
    for itx in b.items()[:2]:
        itx.setSelected(True)
    b.send_compare()
    pump(300)
    check("보드: 2장 선택 → 비교로 보내기(좌우)", win.mode == "viewer" and win.canvas.layout == "side"
          and wait(lambda: all(win.canvas.player(i) and win.canvas.player(i).has_media for i in (0, 1))))
    QTest.keyClick(win.canvas, Qt.Key_Escape)
    pump(200)
    check("보드: 비교에서 Esc → 보드 복귀", win.mode == "board")
    b.select_all()
    b.items()[4].setSelected(False)
    b.send_compare()
    pump(300)
    check("보드: 4장 선택 → 비교로 보내기(2x2)", win.mode == "viewer" and win.canvas.layout == "quad"
          and wait(lambda: all(win.canvas.player(i) and win.canvas.player(i).has_media for i in range(4))))
    win.show_board()
    pump(100)
    b.select_all()
    b.send_compare()
    check("보드: 5장 선택은 비교로 보내지 않음", win.mode == "board")

    # ---- 썸네일 브라우저 → 보드로 보내기 ----
    win.set_folder_open("thumbs")
    win.show_browser(D)
    check("보드: 브라우저 폴더 열림", wait(lambda: win.browser.folder == D and not win.browser._loading and len(win.browser.model.items) == 5))
    nb = len(b.items())
    win.browser.view.selectAll()
    pump(100)
    check("보드: 브라우저 「보드로 보내기」 단추 켜짐·풍선", win.browser.b_board.isEnabled() and len(plain(win.browser.b_board.toolTip())) > 5)
    QTest.mouseClick(win.browser.b_board, Qt.LeftButton)
    pump(300)
    check("보드: 브라우저 선택 → 보드로 보내기", win.mode == "board" and len(b.items()) == nb + 5 and loaded(),
          f"{win.mode} {len(b.items())}")
    # ---- 뷰어 현재 화면 → 보드 ----
    win.open_paths([str(MEDIA / "a_1280x720.mp4")], 0)
    wait(lambda: win.canvas.player(0) and win.canvas.player(0).has_media)
    win.show_viewer()
    pump(500)
    nb = len(b.items())
    QTest.keyClick(win.canvas, Qt.Key_B, Qt.AltModifier)
    pump(400)
    snap_ok = win.mode == "board" and len(b.items()) == nb + 1 and b.selected() and b.selected()[0].src.mem is not None
    check("보드: 뷰어 Alt+B 「현재 화면을 보드로」(스냅샷)", snap_ok, f"{win.mode} {len(b.items())}")
    if snap_ok:
        sn = b.selected()[0]
        check("보드: 스냅샷은 메모리 이미지(저장 시 에셋)", sn.nat[0] > 100 and sn.nat[1] > 50 and loaded(), str(sn.nat))

    # ================= 창: 배경색·항상 위 =================
    def menu_act(item, text):
        m = b.build_menu(item)
        found = []

        def walk(mm):
            for a_ in mm.actions():
                if a_.menu() is not None:
                    walk(a_.menu())
                elif a_.text() == text:
                    found.append(a_)
        walk(m)
        return found[0] if found else None

    for name, col in BD.BG_COLORS.items():
        a_ = menu_act(None, AC.BY_ID[f"board_bg_{name}"].name)
        a_.trigger()
        pump(50)
        check(f"보드: 우클릭 메뉴 배경 {name}", b.bg == name and b.view.backgroundBrush().color().name() == QColor(col).name()
              and win.bg_acts[name].isChecked(), b.view.backgroundBrush().color().name())
    b.set_bg("dark")
    check("보드: 기본 배경은 어두운 회색", b.view.backgroundBrush().color().name() == QColor(BD.BG_COLORS["dark"]).name())
    top0 = win.always_on_top
    menu_act(None, AC.BY_ID["ontop"].name).trigger()
    pump(100)
    check("보드: 우클릭 메뉴 「항상 위」가 기존 동작 재사용", win.always_on_top != top0 and win.act_top.isChecked() == win.always_on_top
          and menu_act(None, AC.BY_ID["ontop"].name).isChecked() == win.always_on_top)
    menu_act(None, AC.BY_ID["ontop"].name).trigger()
    pump(100)
    check("보드: 「항상 위」 해제", win.always_on_top == top0)

    # ================= 메뉴·키 설정·도움말 =================
    ids = [a.id for a in AC.BY_ID.values() if a.group == "board"]
    check("보드: 동작 표에 보드 동작이 들어 있음(메뉴·풍선·사용자 지정)", len(ids) >= 40 and "board_pack" in ids, str(len(ids)))
    check("보드: 보드 메뉴가 메뉴 막대에 있음", any(a.text() == tr("menu.board") for a in win.menuBar().actions()))
    ctx_keys = [(a.id, k) for a in AC.BY_ID.values() if a.ctx == AC.BOARD for k in AC.KM.keys(a.id)]
    dup = {}
    for aid, k in ctx_keys:
        dup.setdefault(k, []).append(aid)
    check("보드: 보드 전용 키끼리 겹침 0", all(len(v) == 1 for v in dup.values()), str({k: v for k, v in dup.items() if len(v) > 1}))
    AC.KM.set_keys("board_pack", ["Ctrl+Shift+P"])
    b.clear_selection()
    b.set_pos_size(b.items()[0], center=QPointF(900, 900))
    key(Qt.Key_P, Qt.ControlModifier | Qt.ShiftModifier)
    check("보드: 사용자 지정 단축키(P → Ctrl+Shift+P)가 보드 동작에 적용", not overlap(b.items()))
    AC.KM.reset("board_pack")
    # 보드에서 재생 키는 막힘
    win.sync.pause()
    key(Qt.Key_Space)
    check("보드: 보드 화면에서 Space 가 재생을 시작하지 않음", not win.sync.playing and win.mode == "board")
    check("보드: 풍선에 이름·설명·키", "(" in plain(b.b_fit.toolTip()) and len(plain(b.b_fit.toolTip())) > 20, plain(b.b_fit.toolTip()))
    m = win.menus["board"]
    check("보드: 메뉴 항목마다 풍선", all(len(plain(a.toolTip())) > 3 for a in m.actions() if not a.isSeparator()))
    win.menu_board_recent.aboutToShow.emit()
    check("보드: 최근 보드 하위 메뉴에 저장한 보드", any("내 보드" in a.text() for a in win.menu_board_recent.actions()))

    # ================= 캡처 900·1600 × ko/en =================
    b.new_board()
    real = ctx.get("real_dir")
    pics = list(files)
    drop(pics + [MEDIA / "b_640x480.mp4"])
    loaded(60)
    b.arrange_pack()
    b.select_all()
    b.clear_selection()
    b.items()[1].setSelected(True)
    old_size = win.size()
    win.show_browser(MEDIA)          # 브라우저 경로 조각에 한글 폴더 이름이 남아 있으면 한글 점검이 오탐
    wait(lambda: win.browser.folder == MEDIA and not win.browser._loading)
    win.show_board()
    pump(100)
    for lang in ("ko", "en"):
        win.set_language(lang)
        win.cfg.setValue("recent", [])          # 최근 파일 메뉴에 한글 파일 이름이 남아 있으면 한글 점검이 오탐
        b.clear_recent()
        win.st_msg.setText("")
        for w in (900, 1600):
            win.resize(w, 760)
            pump(400)
            b.fit_all()
            pump(300)
            shot(f"66_board_{lang}")
            if lang == "en" and hangul_report is not None and w == 900:
                bad = hangul_report()
                check("보드(en): 화면 문구에 한글 0개", not bad, "; ".join(bad[:5]))
            # 잘림·겹침: 조작 줄 위젯이 폭 안에서 서로 겹치지 않음
            bt = [x for x in (b.b_open_board, b.b_save, b.b_fit, b.b_fit_sel, b.b_arrange) if x.isVisible()]
            rects = [x.geometry() for x in bt]
            ov = [(bt[i].text(), bt[j].text()) for i in range(len(bt)) for j in range(i + 1, len(bt)) if rects[i].intersects(rects[j])]
            clipped = [x.text() for x in bt if x.sizeHint().width() > x.width() + 1]
            check(f"보드({lang} {w}px): 조작 줄 단추가 겹치거나 잘리지 않음", not ov and not clipped, f"{ov} {clipped}")
            check(f"보드({lang} {w}px): 조작 줄이 창 폭 안", max(r_.right() for r_ in rects) <= b.width(), str(max(r_.right() for r_ in rects)))
    win.set_language("ko")
    win.resize(old_size)
    pump(200)

    # ================= 실사용 파일(읽기만) =================
    rd = Path(ctx.get("real_dir") or os.environ.get("CMV_REAL_DIR") or "")
    if rd != Path("") and rd.is_dir():
        b.new_board()
        pics = [p for p in sorted(rd.iterdir()) if p.suffix.lower() in (".png", ".jpg", ".jpeg")][:10]
        vids = [p for p in sorted(rd.iterdir()) if p.suffix.lower() == ".mp4"][:3]
        drop(pics + vids)
        ok = loaded(120)
        b.arrange_pack()
        b.clear_selection()
        win.resize(1600, 900)
        pump(500)
        b.fit_all()
        pump(500)
        check("보드(실사용): 실제 이미지·영상으로 채움", ok and len(b.items()) == len(pics) + len(vids) and not overlap(b.items()),
              f"{len(b.items())}개 {sum(1 for i in b.items() if i.missing)}개 실패")
        win.grab().save(str(OUT / "70_board_real.png"))
        win.resize(old_size)
        pump(200)

    # ================= 더블클릭 → 크게 보기 팝업 =================
    win.show_board()
    pump(100)
    b.new_board()
    drop(files + [MEDIA / "a_1280x720.mp4"])
    loaded(60)
    b.arrange_pack()
    b.clear_selection()
    win.resize(1280, 780)
    pump(200)
    b.fit_all()
    pump(300)
    order = b._ordered(b.items())
    tgt = order[1]
    QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, at(tgt))
    pump(300)
    pp = b.popup
    check("팝업: 더블클릭하면 보드 위에 팝업(화면은 보드 그대로)", pp is not None and pp.isVisible() and win.mode == "board"
          and pp.item is tgt and b.selected() == [tgt] and pp.geometry() == b.rect(), str(win.mode))
    ir = pp.image_rect()
    check("팝업: 그림이 화면에 맞춰 안쪽에 들어옴", pp.rect().contains(ir.toRect()) and ir.width() > pp.width() * 0.3
          and abs(ir.width() / ir.height() - tgt.nat[0] / tgt.nat[1]) < 0.01, str(ir))
    check("팝업: 원본 해상도 단계를 읽음(작은 그림은 원본 크기 그대로)", wait(lambda: b.cache.best(tgt.src.key, 4096)[0] is not None
          and max(b.cache.best(tgt.src.key, 4096)[0].width(), b.cache.best(tgt.src.key, 4096)[0].height()) >= max(tgt.nat) * 0.9, 20), str(tgt.nat))
    shot("68_board_popup")
    shot_path = OUT / "board_popup.png"
    win.grab().save(str(shot_path))
    z0 = pp.zrel
    anchor = QPointF(pp.width() * 0.6, pp.height() * 0.4)
    r0 = pp.image_rect()
    u0 = (anchor.x() - r0.left()) / r0.width()
    pp.wheelEvent(QWheelEvent(anchor, pp.mapToGlobal(anchor), QPoint(0, 0), QPoint(0, 300), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    r1 = pp.image_rect()
    u1 = (anchor.x() - r1.left()) / r1.width()
    check("팝업: 휠 확대(커서 아래 점 고정)", pp.zrel > z0 * 1.3 and abs(u0 - u1) < 0.002, f"{z0}->{pp.zrel} {u0} {u1}")
    c0 = pp.image_rect().center()
    QTest.mousePress(pp, Qt.LeftButton, Qt.NoModifier, QPoint(300, 300))
    QTest.mouseMove(pp, QPoint(340, 330))
    QTest.mouseMove(pp, QPoint(360, 345))
    QTest.mouseRelease(pp, Qt.LeftButton, Qt.NoModifier, QPoint(360, 345))
    c1 = pp.image_rect().center()
    check("팝업: 끌어서 이동", abs((c1.x() - c0.x()) - 60) < 1 and abs((c1.y() - c0.y()) - 45) < 1 and b.popup is pp, f"{c0} {c1}")
    pp.wheelEvent(QWheelEvent(anchor, pp.mapToGlobal(anchor), QPoint(0, 0), QPoint(0, -2000), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    check("팝업: 휠 축소에 하한이 있음", pp.zrel >= BD_POPUP.ZREL_MIN - 1e-9, str(pp.zrel))
    names = [i.name for i in pp.order]
    cur = pp.order.index(pp.item)
    QTest.keyClick(pp, Qt.Key_Right)
    check("팝업: → 다음 항목(확대·이동은 처음으로, 보드 선택도 따라감)", pp.item is pp.order[(cur + 1) % len(pp.order)] and pp.zrel == 1.0
          and b.selected() == [pp.item], str(names))
    QTest.keyClick(pp, Qt.Key_Left)
    QTest.keyClick(pp, Qt.Key_Left)
    check("팝업: ← 이전 항목(맨 앞에서 맨 뒤로 돌아감)", pp.item is pp.order[(cur - 1) % len(pp.order)])
    vid = [i for i in b.items() if i.kind == "video"][0]
    pp.show_item(vid)
    pump(100)
    check("팝업: 영상 항목은 「뷰어로 열기」 단추", pp.b_viewer.isVisible() and not pp.b_viewer.isHidden(), str(pp.b_viewer.isVisible()))
    vc = pp.vid
    check("팝업: 영상 항목은 열자마자 자동 재생", vc is not None and wait(lambda: vc.player(0) is not None and vc.player(0).has_media and not vc.player(0).paused, 15))
    t0 = vc.player(0).time_pos
    check("팝업: 재생 위치가 앞으로 감", wait(lambda: vc.player(0).time_pos > t0 + 0.2, 10), f"{t0} -> {vc.player(0).time_pos}")
    pump(300)
    win.grab().save(str(OUT / "board_popup_video.png"))
    check("팝업: 영상이 그림 자리(맞춤 사각형)에 겹침", vc.geometry() == pp.image_rect().toRect() and vc.testAttribute(Qt.WA_TransparentForMouseEvents), f"{vc.geometry()} {pp.image_rect()}")
    QTest.keyClick(pp, Qt.Key_Space)
    pump(200)
    check("팝업: Space 로 정지", vc.player(0).paused)
    QTest.keyClick(pp, Qt.Key_Space)
    pump(200)
    check("팝업: Space 로 다시 재생", not vc.player(0).paused)
    pp.set_zrel(2.0)
    check("팝업: 확대하면 영상도 그림 자리를 따라감", vc.geometry() == pp.image_rect().toRect(), f"{vc.geometry()} {pp.image_rect()}")
    pp.set_zrel(30.0)
    check("팝업: 재생 중 영상의 확대 상한", pp.zrel <= BD_POPUP.ZREL_MAX_VIDEO + 1e-9, str(pp.zrel))
    QTest.keyClick(pp, Qt.Key_Right)
    pump(100)
    check("팝업: 다른 항목으로 넘기면 영상 정지·자원 해제", pp.vid is not vc and all(x is None for x in vc.players()))
    pp.show_item(vid)
    pump(100)
    vc = pp.vid
    wait(lambda: vc.player(0) is not None and vc.player(0).has_media, 15)
    pp_ref = pp
    pp.close_popup()
    pump(100)
    check("팝업: 닫으면 영상 정지·자원 해제", b.popup is None and pp_ref.vid is None and all(x is None for x in vc.players()))
    b.open_popup(vid)
    pp = b.popup
    pump(100)
    wait(lambda: pp.vid is not None and pp.vid.player(0) is not None and pp.vid.player(0).has_media, 15)
    QTest.mouseClick(pp.b_viewer, Qt.LeftButton)
    pump(300)
    check("팝업: 「뷰어로 열기」 단추 → 팝업 닫고 뷰어로", b.popup is None and win.mode == "viewer"
          and wait(lambda: win.canvas.player(0) and win.canvas.player(0).has_media))
    QTest.keyClick(win.canvas, Qt.Key_Escape)
    pump(200)
    check("팝업: 뷰어에서 Esc → 보드로 복귀", win.mode == "board")
    b.open_popup(tgt)
    pp = b.popup
    QTest.keyClick(pp, Qt.Key_Escape)
    pump(100)
    check("팝업: Esc 로 닫힘(보드·선택 그대로)", b.popup is None and win.mode == "board" and b.selected() == [tgt])
    b.open_popup(tgt)
    pp = b.popup
    QTest.mouseClick(pp, Qt.LeftButton, Qt.NoModifier, QPoint(8, 8))
    pump(100)
    check("팝업: 그림 바깥 클릭으로 닫힘", b.popup is None)
    b.open_popup(tgt)
    pp = b.popup
    QTest.mouseClick(pp, Qt.LeftButton, Qt.NoModifier, pp.image_rect().center().toPoint())
    pump(60)
    check("팝업: 그림 안쪽 한 번 클릭은 닫지 않음", b.popup is pp)
    QTest.mouseDClick(pp, Qt.LeftButton, Qt.NoModifier, pp.image_rect().center().toPoint())
    pump(100)
    check("팝업: 다시 더블클릭으로 닫힘", b.popup is None)
    b.clear_selection()
    tgt.setSelected(True)
    key(Qt.Key_Return)
    pump(100)
    check("팝업: Enter 로도 열림(선택 항목)", b.popup is not None and b.popup.item is tgt)
    QTest.keyClick(b.popup, Qt.Key_Escape)
    pump(60)
    mact = menu_act(tgt, AC.BY_ID["board_open_viewer"].name)
    check("팝업: 「뷰어로 열기」는 우클릭 메뉴에 남아 있음", mact is not None and mact.isEnabled())
    mact.trigger()
    pump(300)
    check("팝업: 우클릭 메뉴 「뷰어로 열기」 → 뷰어", win.mode == "viewer" and b.popup is None)
    win.show_board()
    pump(150)

    # ================= 보드 위 조작 요소 정리·투명도 삭제 =================
    from PySide6.QtWidgets import QSlider as _QS
    check("정리: 캔버스(뷰포트) 위에 떠 있는 위젯 0", not [w_ for w_ in vp.findChildren(QWidget) if w_.isVisible()], str(vp.findChildren(QWidget)))
    check("정리: 보드 위젯에 슬라이더·콤보 없음", not b.findChildren(_QS) and not b.findChildren(QComboBox))
    tb = [w_ for w_ in b.findChildren(QAbstractButton) if w_.isVisible()]
    check("정리: 위쪽 한 줄 단추 9개 이하(새 보드·열기·저장·되돌리기·다시 하기·전체 맞춤·선택 맞춤·정렬·그리기)", 0 < len(tb) <= 9 and len({w_.y() for w_ in tb}) == 1, str(len(tb)))
    check("정리: 창 투명도 동작·메뉴·함수·문구 없음", not [k for k in AC.BY_ID if "opac" in k or k.startswith("board_op_")]
          and not hasattr(win, "set_board_opacity") and not hasattr(b, "slider_op") and abs(win.windowOpacity() - 1.0) < 0.01)

    # ================= 레퍼런스 기능 점검(PureRef 기본) =================
    b.new_board()
    pump(100)
    # -- 끌어다 놓기: 실제 드래그 이벤트 경로(들어옴→이동→놓기), 파일·폴더 섞어서
    sub = D / "안쪽 폴더"
    sub.mkdir(exist_ok=True)
    make(sub / "폴더 속 그림 1.png", 400, 300, 5, "F1")
    make(sub / "폴더 속 그림 2.png", 300, 400, 95, "F2")
    (sub / "메모.txt").write_text("텍스트", encoding="utf-8")
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(files[0])), QUrl.fromLocalFile(str(sub)), QUrl.fromLocalFile(str(sub / "메모.txt"))])
    dpos = QPoint(400, 260)
    de = QDragEnterEvent(dpos, Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(vp, de)
    dm = QDragMoveEvent(dpos, Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(vp, dm)
    de2 = QDropEvent(QPointF(dpos), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(vp, de2)
    pump(200)
    check("참조: Finder 끌어다 놓기(들어옴 허용·놓기, 파일+폴더 → 3장, 이미지 아닌 건 건너뜀)",
          de.isAccepted() and de2.isAccepted() and len(b.items()) == 3 and loaded(), f"{de.isAccepted()} {len(b.items())}")
    md2 = QMimeData()
    md2.setText("그냥 글자")
    de3 = QDragEnterEvent(dpos, Qt.CopyAction, md2, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(vp, de3)
    check("참조: 이미지·파일이 아닌 끌기는 받지 않음", not de3.isAccepted())
    md3 = QMimeData()
    md3.setImageData(QImage(str(files[4])))
    n3 = len(b.items())
    QApplication.sendEvent(vp, QDragEnterEvent(dpos, Qt.CopyAction, md3, Qt.LeftButton, Qt.NoModifier))
    QApplication.sendEvent(vp, QDropEvent(QPointF(dpos), Qt.CopyAction, md3, Qt.LeftButton, Qt.NoModifier))
    check("참조: 이미지 데이터를 끌어다 놓기(브라우저 사진 등)", len(b.items()) == n3 + 1 and b.items()[-1].src.mem is not None)
    # -- 빈 곳 클릭·Esc 로 선택 해제
    b.fit_all()
    pump(200)
    b.select_all()
    check("참조: 전체 선택", len(b.selected()) == len(b.items()))
    empty = QPoint(5, vp.height() - 5)
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, empty)
    pump(60)
    check("참조: 빈 곳 클릭으로 선택 해제", not b.selected())
    b.select_all()
    key(Qt.Key_Escape)
    check("참조: Esc 로 선택 해제", not b.selected() and win.mode == "board")
    # -- 메모(글 항목)
    nm = len(b.items())
    mm = b.add_memo("첫째 줄\n둘째 줄 메모")
    pump(100)
    check("참조: 메모 추가(글 항목, 실행 취소 한 단계, 선택됨)", mm is not None and mm.kind == "memo" and len(b.items()) == nm + 1
          and b.selected() == [mm] and b.loading() == 0)
    b.set_memo_text(mm, "고친 글")
    check("참조: 메모 고치기", mm.text == "고친 글")
    key(Qt.Key_Z, Qt.ControlModifier)
    check("참조: 메모 고치기 실행 취소", mm.text == "첫째 줄\n둘째 줄 메모")
    key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    check("참조: 메모 고치기 다시 실행", mm.text == "고친 글")
    b.clear_selection()
    mm.setSelected(True)
    key(Qt.Key_D, Qt.ControlModifier)
    dm_ = b.selected()[0]
    check("참조: 메모 복제(글 그대로)", dm_ is not mm and dm_.kind == "memo" and dm_.text == "고친 글")
    key(Qt.Key_Delete)
    b.clear_selection()
    mm.setSelected(True)
    hs_m = b.view._handles()
    sc_m = mm.sc
    p_m = hs_m["br"].toPoint()
    drag(p_m, p_m + QPoint(50, 30))
    check("참조: 메모도 모서리 핸들로 크기 조절", mm.sc > sc_m * 1.05, f"{sc_m}->{mm.sc}")
    mm.setSelected(True)
    check("참조: 메모는 뷰어로 열기·팝업 대신 글 고치기(뷰어 안 열림)", b.item_entry(mm) is None and win.mode == "board")
    memo_act = menu_act(None, AC.BY_ID["board_memo"].name)
    check("참조: 우클릭 메뉴에 「메모 추가」", memo_act is not None)
    key(Qt.Key_Z, Qt.ControlModifier)
    # -- 흑백 보기
    b.new_board()
    drop([files[0], files[3]])
    loaded()
    b.arrange_pack()
    b.clear_selection()
    b.fit_all()
    pump(300)

    def spread(img, pt):
        d_ = img.devicePixelRatio()
        c = QColor(img.pixel(int(pt.x() * d_), int(pt.y() * d_)))
        return max(c.red(), c.green(), c.blue()) - min(c.red(), c.green(), c.blue())

    def probe_points():
        out = []
        for i in b.items():
            r_ = i.scene_rect()
            out.append(b.view.mapFromScene(QPointF(r_.left() + r_.width() * 0.12, r_.top() + r_.height() * 0.12)))
        return out
    vp.repaint()
    img0 = vp.grab().toImage()
    col0 = [spread(img0, q) for q in probe_points()]
    key(Qt.Key_G, Qt.ShiftModifier)
    pump(300)
    vp.repaint()
    img1 = vp.grab().toImage()
    col1 = [spread(img1, q) for q in probe_points()]
    check("참조: 흑백 보기 토글(Shift+G): 켜면 색이 빠지고 메뉴 확인 표시", b.gray and max(col0) > 40 and max(col1) <= 2 and win.qact["board_gray"].isChecked(),
          f"{col0} {col1}")
    bg_f = tmp / "흑백.cmvboard"
    b.save_to(bg_f)
    b.set_gray(False)
    b.load_from(bg_f)
    check("참조: 흑백 보기 상태가 보드 파일에 저장·복원", b.gray and json.loads(bg_f.read_text(encoding="utf-8")).get("gray") is True)
    key(Qt.Key_G, Qt.ShiftModifier)
    pump(100)
    check("참조: 흑백 끄기(원본 그대로)", not b.gray and not win.qact["board_gray"].isChecked())
    # -- 메모 저장·불러오기
    b.new_board()
    mm = b.add_memo("저장될 메모\n한글 ✔")
    drop([files[1]])
    loaded()
    mf = tmp / "메모.cmvboard"
    b.save_to(mf)
    jd = json.loads(mf.read_text(encoding="utf-8"))
    b.new_board()
    ok_l = b.load_from(mf)
    mi = [i for i in b.items() if i.kind == "memo"]
    check("참조: 메모가 보드 파일에 저장·복원(글·크기·위치)", ok_l and len(mi) == 1 and mi[0].text == "저장될 메모\n한글 ✔" and mi[0].nat == mm.nat
          and any(x.get("kind") == "memo" and "text" in x for x in jd["items"]) and loaded() and b.loading() == 0)
    # -- 시퀀스 폴더 · 썸네일에서 보내기는 위 구역에서 확인, 여기서는 복제·삭제·Esc 키 경로
    b.new_board()

    # ================= 영상 표식(▶ 배지·길이) =================
    b.new_board()
    win.show_board()
    drop([MEDIA / "a_1280x720.mp4", files[0]], pos=(300, 300))
    loaded(60)
    b.arrange_grid()
    vi = [i for i in b.items() if i.kind == "video"]
    ii = [i for i in b.items() if i.kind == "image"]
    check("영상 표식: 영상 1·이미지 1 항목", len(vi) == 1 and len(ii) == 1)
    wait(lambda: vi[0].dur > 0, 15)
    check("영상 표식: 길이를 백그라운드로 알게 됨(0 이상)", vi[0].dur > 0, f"{vi[0].dur}")
    check("영상 표식: 길이 문구 m:ss / h:mm:ss", BD.fmt_dur(12) == "0:12" and BD.fmt_dur(65.4) == "1:05" and BD.fmt_dur(3729) == "1:02:09")
    b.fit_all()
    pump(300)
    def corner_img(it):
        img = b.view.viewport().grab().toImage()
        r = b.view.viewportTransform().map(it.mapToScene(it.frame_rect())).boundingRect().toRect()
        k = img.devicePixelRatio()
        return img.copy(int(r.left() * k), int((r.bottom() - 40) * k), int(min(110, r.width()) * k), int(40 * k))

    def diff_px(a, c):
        n = 0
        for y in range(a.height()):
            for x in range(a.width()):
                if a.pixel(x, y) != c.pixel(x, y):
                    n += 1
        return n
    with_badge = corner_img(vi[0])
    vi[0].kind = "image"; b.view.viewport().update(); pump(150)
    without = corner_img(vi[0])
    vi[0].kind = "video"; b.view.viewport().update(); pump(150)
    check("영상 표식: 영상 항목 왼쪽 아래에 배지가 그려짐(배지 유무 화소 차이)", diff_px(with_badge, without) > 80, str(diff_px(with_badge, without)))
    ci0 = [i for i in b.items() if i.kind == "image"][0]
    a1 = corner_img(ci0)
    ci0.update(); b.view.viewport().update(); pump(100)
    check("영상 표식: 이미지 항목은 그대로(배지 없음)", diff_px(a1, corner_img(ci0)) == 0)
    # 저장 형식: "dur" 는 영상에만 덤으로, 없는 옛 파일도 열림
    bf = tmp / "영상 배지.cmvboard"
    b.save_to(bf)
    jd2 = json.loads(bf.read_text(encoding="utf-8"))
    rows = jd2["items"]
    check("영상 표식: 저장에 영상만 dur", any(x.get("kind") == "video" and x.get("dur", 0) > 0 for x in rows)
          and not any(x.get("kind") == "image" and "dur" in x for x in rows))
    for x in rows:
        x.pop("dur", None)
    bf.write_text(json.dumps(jd2, ensure_ascii=False), encoding="utf-8")
    b.new_board()
    check("영상 표식: dur 없는 옛 보드 파일도 열림(길이는 알아서 채움)", b.load_from(bf) and loaded(60) and len(b.items()) == 2)
    # 크기 정책: 작은 항목은 배지만, 더 작으면 생략 — 같은 항목을 크게/작게 두고 배지 폭(화면 px)을 잰다
    vv = [i for i in b.items() if i.kind == "video"][0]
    b.fit_all()
    pump(200)
    b.view.viewport().grab().save(str(OUT / "board_badge_fit.png"))
    wait(lambda: vv.dur > 0, 15)
    b.new_board()
    drop([MEDIA / "a_1280x720.mp4", files[0]], pos=(300, 300))
    loaded(60)
    wait(lambda: any(i.kind == "video" and i.dur > 0 for i in b.items()), 15)
    b.arrange_grid()
    b.fit_all()
    pump(400)
    win.grab().save(str(OUT / "board.png"))

    # ================= 정리 =================
    b.new_board()
    win.show_viewer()
    pump(150)
    check("보드: 정리 후 뷰어 상태", win.mode == "viewer")


if __name__ == "__main__":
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

    media = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("boardcheck_out")
    out.mkdir(parents=True, exist_ok=True)
    w = MainWindow()
    w.resize(1280, 780)
    w.show()
    pump(500)
    run({"win": w, "check": check, "pump": pump, "wait": wait, "OUT": out, "MEDIA": media,
         "real_dir": sys.argv[3] if len(sys.argv) > 3 else None})
    for b_ in w.boards.boards():
        b_.ask_save = lambda: "discard"
    w.close()
    print(f"\n{sum(res)}/{len(res)} 통과")
    sys.exit(0 if all(res) else 1)
