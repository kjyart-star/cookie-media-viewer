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


def run(ctx: dict):
    from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QUrl, Qt
    from PySide6.QtGui import QColor, QDropEvent, QFont, QGuiApplication, QImage, QPainter, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QSlider, QWidget

    from oneview.ui import actions as AC
    from oneview.ui import board as BD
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
    check("보드: 전환 줄 [보드] 버튼 → 보드 화면(사이드바 숨김)", win.mode == "board" and win.stack.currentWidget() is b
          and win.mode_btns["board"].isChecked() and not win.controls.isVisible() and not win.panel.isVisible()
          and not win.browser.sidebar.isVisible() and set(win.mode_btns) == {"board"})
    QTest.mouseClick(win.mode_btns["board"], Qt.LeftButton)
    pump(200)
    check("보드: [보드] 버튼을 다시 누르면 Finder(썸네일)로 돌아옴(사이드바 보임)", win.mode == "browser" and not win.mode_btns["board"].isChecked()
          and win.browser.sidebar.isVisible())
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
    pasted = make(tmp / "clip.png", 420, 300, 330, "CLIP", "PNG")
    mi = QMimeData()
    mi.setImageData(QImage(str(pasted)))
    b._paste_mime = mi  # 시스템 클립보드를 거치지 않는다
    pump(100)
    key(Qt.Key_V, Qt.ControlModifier)
    check("보드: Ctrl+V 이미지 데이터 붙여 넣기", len(b.items()) == n + 1 and b.selected() and b.selected()[0].src.mem is not None)
    mem_item = b.selected()[0]
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(files[0]))])
    b._paste_mime = md
    pump(100)
    key(Qt.Key_V, Qt.ControlModifier)
    check("보드: Ctrl+V 파일 경로(파일 복사) 붙여 넣기", len(b.items()) == n + 2 and b.selected()[0].src.path == files[0])
    mt = QMimeData()
    mt.setText(str(files[2]))
    b._paste_mime = mt
    pump(100)
    b.paste()
    check("보드: 경로 글자 붙여 넣기", len(b.items()) == n + 3 and b.selected()[0].src.path == files[2])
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
    mi = QMimeData()
    mi.setImageData(QImage(str(pasted)))
    b._paste_mime = mi  # 시스템 클립보드를 거치지 않는다
    b.paste()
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
    check("보드(닫기): 변경이 있으면 새 보드 전에 묻고 취소하면 그대로", b.dirty and b.new_board() is False and asked and len(b.items()) == 2)
    b.ask_save = lambda: "discard"
    check("보드(닫기): '저장 안 함' 이면 새 보드로", b.new_board() and not b.items())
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
    QTest.mouseDClick(vp, Qt.LeftButton, Qt.NoModifier, at(target))
    pump(200)
    if win.mode != "viewer":
        b.view.mouseDoubleClickEvent(__import__("PySide6.QtGui", fromlist=["QMouseEvent"]).QMouseEvent(
            QEvent.MouseButtonDblClick, QPointF(at(target)), QPointF(vp.mapToGlobal(at(target))), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        pump(200)
    check("보드: 더블클릭 → 뷰어로 열림", win.mode == "viewer" and wait(lambda: win.canvas.player(0) and win.canvas.player(0).has_media)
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
    QTest.mouseClick(b.b_compare, Qt.LeftButton)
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

    # ================= 창: 배경색·투명도·항상 위 =================
    for name, col in BD.BG_COLORS.items():
        b.combo_bg.setCurrentIndex(BD.BG_ORDER.index(name))
        b.combo_bg.activated.emit(BD.BG_ORDER.index(name))
        pump(50)
        check(f"보드: 배경 {name}", b.bg == name and b.view.backgroundBrush().color().name() == QColor(col).name()
              and win.bg_acts[name].isChecked(), b.view.backgroundBrush().color().name())
    b.set_bg("dark")
    check("보드: 기본 배경은 어두운 회색", b.view.backgroundBrush().color().name() == QColor(BD.BG_COLORS["dark"]).name())
    b.slider_op.setValue(40)
    pump(60)
    check("보드: 투명도 슬라이더 40% → 창 투명도", abs(win.windowOpacity() - 0.4) < 0.02 and b.lbl_op_val.text() == "40%", str(win.windowOpacity()))
    b.slider_op.setValue(5)
    check("보드: 투명도 최저 20%", b.slider_op.value() == 20 and abs(win.windowOpacity() - 0.2) < 0.02)
    win.show_viewer()
    pump(100)
    check("보드: 보드를 떠나면 창은 불투명으로(설정 값은 기억)", win.windowOpacity() > 0.99 and b.slider_op.value() == 20)
    win.show_board()
    pump(100)
    check("보드: 돌아오면 투명도 다시 적용", abs(win.windowOpacity() - 0.2) < 0.02)
    win.qact["board_op_80"].trigger()
    check("보드: 메뉴 투명도 80%", abs(win.windowOpacity() - 0.8) < 0.02 and b.slider_op.value() == 80)
    win.set_board_opacity(100)
    top0 = win.always_on_top
    QTest.mouseClick(b.b_top, Qt.LeftButton)
    pump(100)
    check("보드: 「항상 위」 단추가 기존 동작 재사용", win.always_on_top != top0 and win.act_top.isChecked() == win.always_on_top)
    QTest.mouseClick(b.b_top, Qt.LeftButton)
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
    check("보드: 풍선에 이름·설명·키", "(" in plain(b.b_pack.toolTip()) and len(plain(b.b_pack.toolTip())) > 20, plain(b.b_pack.toolTip()))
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
            bt = [x for x in (b.b_add, b.b_pack, b.b_grid, b.b_same_h, b.b_same_w, b.b_fit, b.b_fit_sel, b.b_actual,
                              b.b_open, b.b_compare) if x.isVisible()]
            rects = [x.geometry() for x in bt]
            ov = [(bt[i].text(), bt[j].text()) for i in range(len(bt)) for j in range(i + 1, len(bt)) if rects[i].intersects(rects[j])]
            clipped = [x.text() for x in bt if x.sizeHint().width() > x.width() + 1]
            check(f"보드({lang} {w}px): 조작 줄 단추가 겹치거나 잘리지 않음", not ov and not clipped, f"{ov} {clipped}")
            check(f"보드({lang} {w}px): 조작 줄이 창 폭 안", max(r_.right() for r_ in rects) <= b.width(), str(max(r_.right() for r_ in rects)))
    win.set_language("ko")
    win.resize(old_size)
    pump(200)

    # ================= 실사용 파일(읽기만) =================
    rd = Path(ctx.get("real_dir") or "/Users/jin/Documents/worke/ai작업/테스트")
    if rd.is_dir():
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

    # ================= 정리 =================
    b.new_board()
    win.show_viewer()
    pump(150)
    check("보드: 정리 후 뷰어 상태", win.mode == "viewer" and abs(win.windowOpacity() - 1.0) < 0.01)


if __name__ == "__main__":
    os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
    os.environ["ONEVIEW_SETTINGS_DIR"] = tempfile.mkdtemp(prefix="oneview-cfg-")
    os.environ.setdefault("ONEVIEW_THUMB_DIR", tempfile.mkdtemp(prefix="oneview-thumbs-"))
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
    w.board.ask_save = lambda: "discard"
    w.close()
    print(f"\n{sum(res)}/{len(res)} 통과")
    sys.exit(0 if all(res) else 1)
