"""우클릭 메뉴의 운영체제 항목: 윈도우 「연결 프로그램」·「윈도우 메뉴 더 보기」·「속성」, 맥 「다음으로 열기」.
윈도우 호출은 ..winshell, 맥은 ..macshell. 프로그램 목록은 하위 메뉴를 펼칠 때 읽는다(우클릭이 느려지지 않게)."""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import QFileInfo, QTimer
from PySide6.QtGui import QAction, QIcon, QImage, QPixmap
from PySide6.QtWidgets import QFileDialog, QFileIconProvider, QMenu

from .. import macshell, winshell
from ..media import Sequence
from . import fileops
from .i18n import tr

log = logging.getLogger(__name__)
PLATFORM = sys.platform
MENU_LIMIT = 200          # 이보다 많으면(긴 시퀀스) 탐색기 메뉴·속성은 빼고 연결 프로그램만
RESCAN_MS = 2000          # 탐색기 메뉴의 압축처럼 뒤에서 끝나는 일을 위해 한 번 더 새로 읽는다


def add_to(menu: QMenu, paths: list, widget, *, folder: bool = False, after=None, notice=None):
    """menu 끝에 항목을 더한다. paths[0] 이 누른 항목, folder = 고른 것에 폴더가 있다.
    after(): 탐색기 메뉴에서 명령을 실행한 뒤(목록 새로 고침). notice(글): 실패 안내."""
    paths = [Path(p) for p in paths]
    paths = [p for p in paths if p.parent == paths[0].parent]
    win = PLATFORM.startswith("win")
    if not paths or not (win or PLATFORM == "darwin") or (folder and not win):
        return

    def run(fn, then=None):
        def go():
            try:
                done = fn()
            except Exception:  # noqa: BLE001 - 셸 확장·COM 실패로 앱이 조용히 멈추지 않게
                log.exception("shell menu")
                if notice is not None:
                    notice(tr("shell.fail"))
                else:
                    fileops.warn(widget, tr("shell.fail"))
                return
            if done and then is not None:
                then()
                QTimer.singleShot(RESCAN_MS, widget, then)
        QTimer.singleShot(0, widget, go)          # Qt 메뉴가 닫힌 뒤에

    def item(target: QMenu, key: str, fn) -> QAction:
        a = target.addAction(tr(key))
        a.setToolTip(tr(key + ".d"))
        a.triggered.connect(lambda _c=False: fn())
        return a

    def hwnd():
        return int(widget.window().winId())

    menu.addSeparator()
    if not folder:
        key = "shell.openwith" if win else "shell.openin"
        sub = menu.addMenu(tr(key))
        sub.setToolTipsVisible(True)
        sub.menuAction().setToolTip(tr(key + ".d"))
        if win:
            other = item(sub, "shell.choose", lambda: run(lambda: winshell.choose_app(paths[0], hwnd())))
        else:
            other = item(sub, "shell.other", lambda: run(lambda: _pick_mac(widget, paths)))
        sub.aboutToShow.connect(lambda: _fill(sub, other, paths, run, hwnd, win))
    if win and len(paths) <= MENU_LIMIT:
        item(menu, "shell.more", lambda: run(lambda: winshell.show_menu(paths, hwnd()), after))
        if not folder:
            item(menu, "shell.props", lambda: run(lambda: winshell.properties(paths, hwnd())))


def _fill(sub: QMenu, other: QAction, paths: list, run, hwnd, win: bool):
    if sub.property("filled"):
        return
    sub.setProperty("filled", True)
    try:
        if win:
            apps = [(h.title, _win_icon(h), False, lambda n=h.name: winshell.open_with(paths, n, hwnd()))
                    for h in winshell.handlers(paths[0].suffix)]
        else:
            apps = [(a.title, _file_icon(a.path), a.default, lambda p=a.path: macshell.open_with(p, paths))
                    for a in macshell.apps_for(paths[0])]
    except Exception:  # noqa: BLE001 - 목록을 못 읽어도 「다른 프로그램」은 남는다
        log.exception("open-with list")
        return
    for title, icon, default, fn in apps:
        text = tr("shell.default", name=title) if default else title
        a = QAction(icon, text.replace("&", "&&"), sub)
        a.setToolTip(tr("shell.app.d", name=title))
        a.triggered.connect(lambda _c=False, fn=fn: run(fn))
        sub.insertAction(other, a)
    if apps:
        sub.insertSeparator(other)


def _file_icon(path: str) -> QIcon:
    return QFileIconProvider().icon(QFileInfo(path))


def _win_icon(h) -> QIcon:
    if not h.icon:
        return _file_icon(h.name) if os.path.isfile(h.name) else QIcon()
    if h.icon.lower().endswith((".png", ".jpg", ".ico")):
        return QIcon(h.icon)
    from_hicon = getattr(QImage, "fromHICON", None)
    if from_hicon is not None and h.index:          # exe·dll 안의 n 번째 아이콘
        import ctypes

        ex = ctypes.WinDLL("shell32").ExtractIconExW
        ex.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        destroy = ctypes.WinDLL("user32").DestroyIcon
        destroy.argtypes = [ctypes.c_void_p]
        small = ctypes.c_void_p()
        ex(h.icon, h.index, None, ctypes.byref(small), 1)
        if small.value:
            img = from_hicon(small.value)
            destroy(small)
            return QIcon(QPixmap.fromImage(img))
    return _file_icon(h.icon)


def _pick_mac(widget, paths: list):
    app, _ = QFileDialog.getOpenFileName(widget.window(), tr("shell.pick"), "/Applications", "*.app")
    if app:
        macshell.open_with(app, paths)


# ---------- 메뉴가 붙는 자리별 ----------
def _files(source) -> list[Path]:
    """파일 경로 또는 시퀀스 -> 파일 목록(시퀀스는 전체 프레임)"""
    return [source.path_for(n) for n in source.numbers] if isinstance(source, Sequence) else [Path(source)]


def add_browser(menu: QMenu, br, sel: list, clicked):
    """썸네일(아이콘·목록)·왼쪽 파일 패널"""
    sel = sorted(sel, key=lambda i: i is not clicked)
    paths = [p for i in sel for p in _files(i.seq if i.kind == "seq" and i.seq is not None else i.path)]

    def after():
        gone = [str(p) for p in paths if not p.exists()]
        if gone:
            br.pathsGone.emit(gone)
        br.reload()
        if not br.compact and br.folder is not None:
            br.sidebar.rescan(br.folder)

    add_to(menu, paths, br, folder=any(i.kind == "folder" for i in sel), after=after, notice=br.notice.emit)


def add_viewer(menu: QMenu, win, source):
    """뷰어 화면(영상·이미지·소리·3D)"""
    if source is None:
        return
    paths = _files(source)

    def after():
        win._paths_gone([str(p) for p in paths if not p.exists()])
        win.browser.reload()

    add_to(menu, paths, win, after=after, notice=win.say)


def add_folder(menu: QMenu, sidebar, path):
    """폴더 사이드바"""
    path = Path(path)
    if not path.is_dir():
        return

    def after():
        sidebar.rescan(path.parent)
        if not path.exists():
            sidebar.fsChanged.emit("trash", path, None)

    add_to(menu, [path], sidebar, folder=True, after=after)
