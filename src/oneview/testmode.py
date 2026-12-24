"""점검 전용 숨김 모드. 자동 점검이 대표의 화면(특히 가운데 주 모니터)에 창을 띄우지 않게 한다.

CMV_TEST_HIDE=1       모든 최상위 위젯(메인 창·대화상자·팝업·메뉴·툴팁)에 show 전에 WA_DontShowOnScreen +
                      WA_ShowWithoutActivating 을 걸어 화면에 아무것도 나오지 않게 한다(Dock 에도 안 뜨게 시도).
CMV_TEST_HIDE=screen  대신 보조 화면(내장 Retina 등, 주 화면이 아닌 곳) 안으로 옮기고 포커스를 안 뺏는다. 그 화면이 없으면 종료.
CMV_TEST_HIDE=0/없음  아무 일도 안 한다(일반 실행).

점검 스크립트는 시작할 때 force_hide() 로 무조건 1 로 맞춘다(사용자가 screen/0 을 명시했으면 그대로).
make_app() 이 QApplication 생성 직후 install() 을 부르므로 __main__ 과 모든 점검 스크립트에 적용된다.
"""
from __future__ import annotations

import os
import sys

_ENV = "CMV_TEST_HIDE"


def force_hide() -> None:
    """점검 경로 진입부에서: 사용자가 screen/0 을 명시한 경우만 두고 나머지는 숨김 모드(1)로."""
    if os.environ.get(_ENV) not in ("screen", "0"):
        os.environ[_ENV] = "1"


def mode() -> str:
    return os.environ.get(_ENV, "")


def _side_screen():
    from PySide6.QtGui import QGuiApplication

    prim = QGuiApplication.primaryScreen()
    cands = [s for s in QGuiApplication.screens() if s is not prim]
    for s in cands:  # 내장 화면 우선
        n = (s.name() or "").lower()
        if "retina" in n or "내장" in n or "built-in" in n or "built in" in n:
            return s
    return None


def _accessory_policy() -> None:
    """macOS: Dock 아이콘·앱 활성화를 피한다(실패해도 무시)."""
    if sys.platform != "darwin":
        return
    try:
        import ctypes
        import ctypes.util

        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        ctypes.cdll.LoadLibrary(ctypes.util.find_library("AppKit"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.sel_registerName.restype = ctypes.c_void_p
        send = objc.objc_msgSend
        send.restype = ctypes.c_void_p
        send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        nsapp = send(objc.objc_getClass(b"NSApplication"), objc.sel_registerName(b"sharedApplication"))
        send2 = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long))
        send2(nsapp, objc.sel_registerName(b"setActivationPolicy:"), 1)  # NSApplicationActivationPolicyAccessory
    except Exception:  # noqa: BLE001
        pass


def install(app) -> str:
    """QApplication 생성 직후 호출. 적용한 모드("", "1", "screen")를 돌려준다."""
    m = mode()
    if m not in ("1", "screen") or getattr(app, "_cmv_testmode_filter", None) is not None:
        return m if m in ("1", "screen") else ""
    from PySide6.QtCore import QEvent, QObject, QPoint, Qt
    from PySide6.QtWidgets import QWidget

    target = None
    if m == "screen":
        target = _side_screen()
        if target is None:
            sys.stderr.write("CMV_TEST_HIDE=screen: 보조(내장) 화면이 없어 종료합니다.\n")
            sys.exit(3)
    else:
        _accessory_policy()

    class _Filter(QObject):
        def eventFilter(self, obj, ev):  # noqa: N802
            t = ev.type()
            if not isinstance(obj, QWidget) or not obj.isWindow():
                return False
            if t == QEvent.Polish:  # setVisible(true) 의 ensurePolished -> 창 생성 전
                obj.setAttribute(Qt.WA_ShowWithoutActivating, True)
                if m == "1":
                    obj.setAttribute(Qt.WA_DontShowOnScreen, True)
                else:
                    # winId() 로 네이티브 창을 미리 만들면 안 된다: 레이아웃에 넣기 전 sizeHint 등으로 Polish 된 부모 없는 위젯
                    # (버튼·라벨 등)이 네이티브 창이 되고, 나중에 메인 창에 들어가면 형제·조상까지 네이티브로 번져(60여 개)
                    # 그릴 때마다 네이티브 자식마다 따로 합성한다 -> 실제 실행과 다른 숫자가 나온다. 화면만 정해 둔다(창은 안 만듦).
                    obj.setScreen(target)
            elif t == QEvent.Show and m == "screen" and not obj.testAttribute(Qt.WA_DontShowOnScreen):
                g = target.geometry()
                fg = obj.frameGeometry()
                if not g.contains(fg.center()):
                    obj.move(g.topLeft() + QPoint(40, 60))
            return False

    f = _Filter(app)
    app.installEventFilter(f)
    app._cmv_testmode_filter = f  # 가비지 수집 방지
    return m
