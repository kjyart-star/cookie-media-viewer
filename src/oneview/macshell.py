"""맥 「다음으로 열기」: 파일을 열 수 있는 앱 목록(NSWorkspace, objc 는 ctypes 로)과 그 앱으로 열기."""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import subprocess
from dataclasses import dataclass


@dataclass
class App:
    path: str               # ….app 폴더
    title: str
    default: bool = False


def tidy(apps: list[App]) -> list[App]:
    """같은 이름의 복사본(빌드 폴더·내려받은 것)은 하나만: 기본 앱 > 응용 프로그램 폴더 > 먼저 나온 것. 기본 앱이 맨 앞, 나머지는 이름순."""
    best: dict[str, App] = {}
    for a in sorted(apps, key=lambda a: (not a.default, not a.path.startswith(("/Applications/", "/System/")))):
        best.setdefault(a.title.casefold(), a)
    return sorted(best.values(), key=lambda a: (not a.default, a.title.casefold()))


def apps_for(path) -> list[App]:
    """path 를 열 수 있는 앱. 기본 앱이 맨 앞, 나머지는 이름순. macOS 12 미만이면 빈 목록(「기타…」만 쓴다)."""
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
    ctypes.cdll.LoadLibrary(ctypes.util.find_library("AppKit"))
    objc.objc_getClass.restype, objc.objc_getClass.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
    objc.sel_registerName.restype, objc.sel_registerName.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
    objc.objc_autoreleasePoolPush.restype = ctypes.c_void_p
    objc.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
    send_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

    def msg(obj, sel: str, *args, res=ctypes.c_void_p, types=None):
        types = types if types is not None else [ctypes.c_void_p] * len(args)
        fn = ctypes.CFUNCTYPE(res, ctypes.c_void_p, ctypes.c_void_p, *types)(send_addr)
        return fn(obj, objc.sel_registerName(sel.encode()), *args)

    def cls(name: str):
        return objc.objc_getClass(name.encode())

    def text(s) -> str:
        return msg(s, "UTF8String", res=ctypes.c_char_p).decode() if s else ""

    pool = objc.objc_autoreleasePoolPush()
    try:
        ws = msg(cls("NSWorkspace"), "sharedWorkspace")
        sel = objc.sel_registerName(b"URLsForApplicationsToOpenURL:")
        if not msg(ws, "respondsToSelector:", sel, res=ctypes.c_bool):
            return []
        ns = msg(cls("NSString"), "stringWithUTF8String:", os.fsencode(str(path)), types=[ctypes.c_char_p])
        url = msg(cls("NSURL"), "fileURLWithPath:", ns)
        d = msg(ws, "URLForApplicationToOpenURL:", url)
        default = text(msg(d, "path")) if d else ""
        arr = msg(ws, "URLsForApplicationsToOpenURL:", url)
        fm = msg(cls("NSFileManager"), "defaultManager")
        found: list[App] = []
        for i in range(msg(arr, "count", res=ctypes.c_ulong) if arr else 0):
            u = msg(arr, "objectAtIndex:", i, types=[ctypes.c_ulong])
            p = msg(u, "path")
            app = text(p)
            title = text(msg(fm, "displayNameAtPath:", p)).removesuffix(".app")
            if app and title:
                found.append(App(app, title, app == default))
        return tidy(found)
    finally:
        objc.objc_autoreleasePoolPop(pool)


def open_with(app: str, paths):
    r = subprocess.run(["/usr/bin/open", "-a", app, *[str(p) for p in paths]], capture_output=True, timeout=30)
    if r.returncode:
        raise OSError(r.stderr.decode(errors="replace").strip() or f"open: {r.returncode}")
