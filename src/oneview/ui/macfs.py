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


def _call(widget, sel: bytes, argtypes=(), *args, obj=None, res=None):
    """widget 의 NSWindow(또는 obj)에 메시지 하나. 맥이 아니거나 실패하면 None"""
    if sys.platform != "darwin":
        return None
    try:
        objc, send, w = _nswindow(widget)
        fn = ctypes.cast(send, ctypes.CFUNCTYPE(res, ctypes.c_void_p, ctypes.c_void_p, *argtypes))
        return fn(w if obj is None else obj, objc.sel_registerName(sel), *args)
    except Exception:  # noqa: BLE001
        return None


class _NSSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


FULL_SIZE_CONTENT = 1 << 15      # NSWindowStyleMaskFullSizeContentView


def style_mask(widget) -> int:
    return int(_call(widget, b"styleMask", res=ctypes.c_ulong) or 0)


def set_compact_chrome(widget, on: bool) -> None:
    """제목 줄을 투명·글 없음으로 하고 내용을 창 전체로(「간략히 보기」). 끄면 원래대로, 비율 고정도 푼다."""
    mask = style_mask(widget)
    if not mask:
        return
    _call(widget, b"setStyleMask:", (ctypes.c_ulong,), mask | FULL_SIZE_CONTENT if on else mask & ~FULL_SIZE_CONTENT)
    _call(widget, b"setTitlebarAppearsTransparent:", (ctypes.c_bool,), on)
    _call(widget, b"setTitleVisibility:", (ctypes.c_long,), 1 if on else 0)
    if not on:
        _call(widget, b"setContentResizeIncrements:", (_NSSize,), _NSSize(1.0, 1.0))
        set_traffic_lights(widget, True)
    focus_view(widget)


def focus_view(widget) -> None:
    """창 틀을 바꾸면 맥이 키 입력 대상을 뷰에서 떼어 낸다 -> 다시 붙인다"""
    _call(widget, b"makeFirstResponder:", (ctypes.c_void_p,), int(widget.winId()), res=ctypes.c_bool)


def set_content_aspect(widget, w: int, h: int) -> None:
    """가장자리를 끌 때 지킬 내용 비율"""
    _call(widget, b"setContentAspectRatio:", (_NSSize,), _NSSize(float(w), float(h)))


def set_traffic_lights(widget, visible: bool) -> None:
    for i in range(3):     # 닫기·최소화·확대
        b = _call(widget, b"standardWindowButton:", (ctypes.c_ulong,), i, res=ctypes.c_void_p)
        if b:
            _call(widget, b"setHidden:", (ctypes.c_bool,), not visible, obj=b)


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
