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


def _runtime():
    """(objc, msg, cls, text): AppKit 를 불러오고 objc_msgSend 를 쓰는 도우미."""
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

    return objc, msg, cls, text


def apps_for(path) -> list[App]:
    """path 를 열 수 있는 앱. 기본 앱이 맨 앞, 나머지는 이름순. macOS 12 미만이면 빈 목록(「기타…」만 쓴다)."""
    objc, msg, cls, text = _runtime()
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


# ---- 형식별 기본 앱(NSWorkspace 공개 API, macOS 12+) ----
SET_DEFAULT_SEL = "setDefaultApplicationAtURL:toOpenContentType:completionHandler:"
GET_DEFAULT_SEL = "URLForApplicationToOpenContentType:"


def _workspace():
    objc, msg, cls, text = _runtime()
    ctypes.cdll.LoadLibrary("/System/Library/Frameworks/UniformTypeIdentifiers.framework/UniformTypeIdentifiers")
    return objc, msg, cls, text, msg(cls("NSWorkspace"), "sharedWorkspace")


def can_set_default() -> bool:
    objc, msg, _cls, _text, ws = _workspace()
    return all(msg(ws, "respondsToSelector:", objc.sel_registerName(s.encode()), res=ctypes.c_bool)
               for s in (SET_DEFAULT_SEL, GET_DEFAULT_SEL))


def _uttype(msg, cls, name: str, value: str):
    ns = msg(cls("NSString"), "stringWithUTF8String:", value.encode(), types=[ctypes.c_char_p])
    return msg(cls("UTType"), name, ns)


def content_type(ext: str) -> str | None:
    """확장자의 UTType 식별자. 시스템이 모르는 확장자(동적 타입)는 None."""
    objc, msg, cls, text, _ws = _workspace()
    pool = objc.objc_autoreleasePoolPush()
    try:
        t = _uttype(msg, cls, "typeWithFilenameExtension:", ext)
        if not t or msg(t, "isDynamic", res=ctypes.c_bool):
            return None
        return text(msg(t, "identifier")) or None
    finally:
        objc.objc_autoreleasePoolPop(pool)


def default_app(uti: str) -> str:
    """그 형식을 지금 여는 기본 앱(….app). 없으면 빈 문자열."""
    objc, msg, cls, text, ws = _workspace()
    pool = objc.objc_autoreleasePoolPush()
    try:
        t = _uttype(msg, cls, "typeWithIdentifier:", uti)
        u = msg(ws, GET_DEFAULT_SEL, t) if t else None
        return text(msg(u, "path")) if u else ""
    finally:
        objc.objc_autoreleasePoolPop(pool)


class _BlockDescriptor(ctypes.Structure):
    _fields_ = [("reserved", ctypes.c_ulong), ("size", ctypes.c_ulong), ("signature", ctypes.c_char_p)]


class _Block(ctypes.Structure):
    _fields_ = [("isa", ctypes.c_void_p), ("flags", ctypes.c_int), ("reserved", ctypes.c_int),
                ("invoke", ctypes.c_void_p), ("descriptor", ctypes.POINTER(_BlockDescriptor))]


_INVOKE = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)   # (블록, NSError*)
_blocks: list = []   # 시스템이 언제 부를지 몰라 끝까지 붙들어 둔다


def error_block(fn) -> _Block:
    """void (^)(NSError *) 블록(전역 블록 형태). fn(NSError 포인터 또는 None) 은 시스템 스레드에서 불릴 수 있다."""
    invoke = _INVOKE(lambda _block, err: fn(err))
    desc = _BlockDescriptor(0, ctypes.sizeof(_Block), b"v16@?0@8")
    isa = ctypes.addressof(ctypes.c_void_p.in_dll(ctypes.CDLL(None), "_NSConcreteGlobalBlock"))
    block = _Block(isa, (1 << 28) | (1 << 30), 0, ctypes.cast(invoke, ctypes.c_void_p).value, ctypes.pointer(desc))
    _blocks.append((block, desc, invoke))
    return block


def set_default_app(app: str, uti: str, done):
    """app 을 uti 의 기본 앱으로 해 달라고 요청한다(시스템 확인 창이 뜰 수 있다).
    done(None | (오류 도메인, 코드, 설명)) 은 나중에 다른 스레드에서 불릴 수 있다."""
    objc, msg, cls, text, ws = _workspace()

    def handler(err):
        if not err:
            done(None)
            return
        done((text(msg(err, "domain")), msg(err, "code", res=ctypes.c_long), text(msg(err, "localizedDescription"))))

    pool = objc.objc_autoreleasePoolPush()
    try:
        t = _uttype(msg, cls, "typeWithIdentifier:", uti)
        ns = msg(cls("NSString"), "stringWithUTF8String:", os.fsencode(app), types=[ctypes.c_char_p])
        url = msg(cls("NSURL"), "fileURLWithPath:", ns)
        msg(ws, SET_DEFAULT_SEL, url, t, ctypes.addressof(error_block(handler)), res=None)
    finally:
        objc.objc_autoreleasePoolPop(pool)


def open_with(app: str, paths):
    r = subprocess.run(["/usr/bin/open", "-a", app, *[str(p) for p in paths]], capture_output=True, timeout=30)
    if r.returncode:
        raise OSError(r.stderr.decode(errors="replace").strip() or f"open: {r.returncode}")
