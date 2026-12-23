"""macOS 전체 화면 보조: Qt 의 showFullScreen 은 항상 네이티브 전체 화면(별도 Space 로 옮기는 애니메이션 0.3~0.6초, 그동안
GUI 스레드가 막힘)이다. Qt::WindowFullscreenButtonHint 를 빼도 같다(Qt 6.12 에서 확인: 창 collectionBehavior 를 Primary 로 되돌림).
그래서 기본은 「테두리 없는 창을 그 화면 전체에 맞추고 창 레벨을 메뉴 막대·Dock 위로 올리는」 즉시 방식을 쓴다."""
from __future__ import annotations

import ctypes
import ctypes.util
import sys

NS_MAIN_MENU_LEVEL = 24      # NSMainMenuWindowLevel. 그 위(25)면 메뉴 막대·Dock 을 덮는다


def _objc():
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.sel_registerName.restype = ctypes.c_void_p
    send = objc.objc_msgSend
    send.restype = ctypes.c_void_p
    send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    return objc, send


def _nswindow(widget):
    objc, send = _objc()
    return objc, send, send(ctypes.c_void_p(int(widget.winId())), objc.sel_registerName(b"window"))


def window_level(widget) -> int | None:
    """NSWindow.level (맥이 아니거나 실패하면 None)"""
    if sys.platform != "darwin":
        return None
    try:
        objc, send, w = _nswindow(widget)
        get = ctypes.cast(send, ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p))
        return int(get(w, objc.sel_registerName(b"level")))
    except Exception:  # noqa: BLE001
        return None


def set_window_level(widget, level: int) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        objc, send, w = _nswindow(widget)
        put = ctypes.cast(send, ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long))
        put(w, objc.sel_registerName(b"setLevel:"), int(level))
        return True
    except Exception:  # noqa: BLE001
        return False
