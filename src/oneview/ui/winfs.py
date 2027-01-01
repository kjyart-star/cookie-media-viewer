"""윈도우 전체 화면에서 최대화로 돌아갈 때의 창 자리(Win32). 다른 OS 에서는 부르지 않는다."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

WM_WINDOWPOSCHANGING = 0x0046
SWP_NOSIZE = 0x0001


class WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("after", wintypes.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT)]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT), ("rcNormalPosition", wintypes.RECT)]


def capture(hwnd: int):
    """(지금 창 사각형 (x, y, w, h), 창 배치)"""
    user = ctypes.windll.user32
    r, p = wintypes.RECT(), WINDOWPLACEMENT(length=ctypes.sizeof(WINDOWPLACEMENT))
    if not (user.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)) and user.GetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(p))):
        return None
    return (r.left, r.top, r.right - r.left, r.bottom - r.top), p


def restore_placement(hwnd: int, placement: WINDOWPLACEMENT):
    """최대화한 채로 두고 「최대화를 풀면 갈 자리」만 되돌린다"""
    ctypes.windll.user32.SetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(placement))


def hold(event_type, address: int, rect: tuple):
    """창을 옮기거나 키우기 직전 메시지면 자리를 rect 로 바꾼다"""
    if bytes(event_type) != b"windows_generic_MSG":
        return
    msg = wintypes.MSG.from_address(address)
    if msg.message != WM_WINDOWPOSCHANGING:
        return
    pos = WINDOWPOS.from_address(msg.lParam)
    if not pos.flags & SWP_NOSIZE:
        pos.x, pos.y, pos.cx, pos.cy = rect
