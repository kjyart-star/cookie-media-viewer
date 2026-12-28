"""윈도우 탐색기의 파일 메뉴(설치된 프로그램의 확장 메뉴 포함)·연결 프로그램. ctypes 만 쓴다(새 의존성 없음).

GUID 와 vtable 순서는 Wine include/shobjidl.idl(Microsoft shobjidl_core.h 와 같은 선언)에서 확인:
  IShellFolder    {000214E6-…} 3 ParseDisplayName … 10 GetUIObjectOf
  IContextMenu    {000214E4-…} 3 QueryContextMenu · 4 InvokeCommand · 5 GetCommandString
  IContextMenu2   {000214F4-…} 6 HandleMenuMsg
  IContextMenu3   {BCFCE0A0-…} 7 HandleMenuMsg2
  IEnumAssocHandlers {973810AE-…} 3 Next
  IAssocHandler   {F04061AC-…} 3 GetName · 4 GetUIName · 5 GetIconLocation · 6 IsRecommended · 7 MakeDefault · 8 Invoke · 9 CreateInvoker
CMINVOKECOMMANDINFOEX 의 필드 순서와 CMF_* 값도 같은 파일. 함수 인자는 Microsoft Learn 의 선언.

모든 함수는 GUI 스레드(STA)에서 부른다. 실패하면 ShellError(OSError)."""
from __future__ import annotations

import ctypes
import logging
import os
import uuid
from contextlib import contextmanager
from ctypes import POINTER, byref, c_int, c_int32, c_size_t, c_ssize_t, c_ubyte, c_uint, c_uint16, c_uint32, c_void_p, c_wchar_p
from dataclasses import dataclass
from functools import lru_cache
from types import SimpleNamespace

log = logging.getLogger(__name__)


class ShellError(OSError):
    def __init__(self, hr: int, what: str):
        super().__init__(f"{what} 실패 (0x{hr & 0xFFFFFFFF:08X})")
        self.hr = hr


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_uint32), ("Data2", c_uint16), ("Data3", c_uint16), ("Data4", c_ubyte * 8)]

    @classmethod
    def of(cls, s: str) -> "GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


IID_IShellFolder = GUID.of("000214E6-0000-0000-C000-000000000046")
IID_IContextMenu = GUID.of("000214E4-0000-0000-C000-000000000046")
IID_IContextMenu2 = GUID.of("000214F4-0000-0000-C000-000000000046")
IID_IContextMenu3 = GUID.of("BCFCE0A0-EC17-11D0-8D10-00A0C90F2719")
IID_IDataObject = GUID.of("0000010E-0000-0000-C000-000000000046")


class POINT(ctypes.Structure):
    _fields_ = [("x", c_int32), ("y", c_int32)]


class CMINVOKECOMMANDINFOEX(ctypes.Structure):
    _fields_ = [("cbSize", c_uint32), ("fMask", c_uint32), ("hwnd", c_void_p), ("lpVerb", c_void_p), ("lpParameters", c_void_p),
                ("lpDirectory", c_void_p), ("nShow", c_int32), ("dwHotKey", c_uint32), ("hIcon", c_void_p), ("lpTitle", c_void_p),
                ("lpVerbW", c_void_p), ("lpParametersW", c_void_p), ("lpDirectoryW", c_void_p), ("lpTitleW", c_void_p),
                ("ptInvoke", POINT)]


class OPENASINFO(ctypes.Structure):
    _fields_ = [("pcszFile", c_wchar_p), ("pcszClass", c_wchar_p), ("oaifInFlags", c_uint32)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", c_uint), ("lpfnWndProc", c_void_p), ("cbClsExtra", c_int), ("cbWndExtra", c_int), ("hInstance", c_void_p),
                ("hIcon", c_void_p), ("hCursor", c_void_p), ("hbrBackground", c_void_p), ("lpszMenuName", c_wchar_p),
                ("lpszClassName", c_wchar_p)]


HRESULT = c_int32                      # ctypes.HRESULT 는 저절로 예외를 던지므로 직접 검사한다
CANCELLED = -2147023673                # HRESULT_FROM_WIN32(ERROR_CANCELLED) 0x800704C7
CMF_NORMAL, CMF_EXPLORE = 0x0, 0x4
CMIC_MASK_UNICODE, CMIC_MASK_PTINVOKE = 0x4000, 0x20000000
ASSOC_FILTER_NONE, ASSOC_FILTER_RECOMMENDED = 0, 1
OAIF_EXEC = 0x4
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
WM_NULL, WM_DRAWITEM, WM_MEASUREITEM, WM_INITMENUPOPUP, WM_MENUCHAR = 0x0, 0x2B, 0x2C, 0x117, 0x120
MENU_MESSAGES = (WM_DRAWITEM, WM_MEASUREITEM, WM_INITMENUPOPUP, WM_MENUCHAR)
WS_POPUP = 0x80000000
ID_FIRST, ID_LAST = 1, 0x7FFF


@lru_cache(maxsize=None)
def _api():
    """쓰는 Win32 함수에 인자·반환 형을 모두 적는다(64비트에서 핸들·포인터가 잘리지 않게)."""
    libs = {n: ctypes.WinDLL(n, use_last_error=True) for n in ("shell32", "ole32", "user32", "shlwapi", "kernel32")}
    a = SimpleNamespace()

    def f(lib, name, res, *args):
        fn = getattr(libs[lib], name)
        fn.restype, fn.argtypes = res, list(args)
        setattr(a, name, fn)

    f("ole32", "OleInitialize", HRESULT, c_void_p)
    f("ole32", "OleUninitialize", None)
    f("ole32", "CoTaskMemFree", None, c_void_p)
    f("shell32", "SHParseDisplayName", HRESULT, c_wchar_p, c_void_p, POINTER(c_void_p), c_uint32, c_void_p)
    f("shell32", "SHBindToParent", HRESULT, c_void_p, POINTER(GUID), POINTER(c_void_p), POINTER(c_void_p))
    f("shell32", "ILFindLastID", c_void_p, c_void_p)
    f("shell32", "ILFree", None, c_void_p)
    f("shell32", "SHAssocEnumHandlers", HRESULT, c_wchar_p, c_int, POINTER(c_void_p))
    f("shell32", "SHOpenWithDialog", HRESULT, c_void_p, POINTER(OPENASINFO))
    f("shlwapi", "SHLoadIndirectString", HRESULT, c_wchar_p, c_wchar_p, c_uint, c_void_p)
    f("kernel32", "GetModuleHandleW", c_void_p, c_wchar_p)
    f("kernel32", "GetDllDirectoryW", c_uint32, c_uint32, c_wchar_p)
    f("kernel32", "SetDllDirectoryW", c_int, c_wchar_p)
    f("user32", "CreatePopupMenu", c_void_p)
    f("user32", "DestroyMenu", c_int, c_void_p)
    f("user32", "GetMenuItemCount", c_int, c_void_p)
    f("user32", "GetSubMenu", c_void_p, c_void_p, c_int)
    f("user32", "TrackPopupMenuEx", c_int, c_void_p, c_uint, c_int, c_int, c_void_p, c_void_p)
    f("user32", "GetCursorPos", c_int, POINTER(POINT))
    f("user32", "SetForegroundWindow", c_int, c_void_p)
    f("user32", "PostMessageW", c_int, c_void_p, c_uint, c_size_t, c_ssize_t)
    f("user32", "SendMessageW", c_ssize_t, c_void_p, c_uint, c_size_t, c_ssize_t)
    f("user32", "DefWindowProcW", c_ssize_t, c_void_p, c_uint, c_size_t, c_ssize_t)
    f("user32", "RegisterClassW", c_uint16, POINTER(WNDCLASSW))
    f("user32", "CreateWindowExW", c_void_p, c_uint32, c_wchar_p, c_wchar_p, c_uint32, c_int, c_int, c_int, c_int,
      c_void_p, c_void_p, c_void_p, c_void_p)
    f("user32", "DestroyWindow", c_int, c_void_p)
    return a


def _check(hr: int, what: str):
    if hr < 0:
        raise ShellError(hr, what)


class Com:
    """COM 인터페이스 포인터 하나. vtable 번호로 부르고 release() 로 놓는다."""

    def __init__(self, ptr):
        self.ptr = ptr.value if isinstance(ptr, c_void_p) else ptr

    def call(self, index: int, restype, argtypes: tuple, *args):
        if not self.ptr:
            raise ShellError(-2147467261, "COM 포인터")  # E_POINTER
        vtbl = ctypes.cast(self.ptr, POINTER(POINTER(c_void_p)))[0]
        return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])(self.ptr, *args)

    def query(self, iid: GUID) -> "Com | None":
        out = c_void_p()
        hr = self.call(0, HRESULT, (POINTER(GUID), POINTER(c_void_p)), byref(iid), byref(out))
        return Com(out) if hr >= 0 and out.value else None

    def release(self):
        if self.ptr:
            self.call(2, c_uint32, ())
            self.ptr = None


@contextmanager
def _ole():
    """Qt 의 GUI 스레드는 이미 OleInitialize 되어 있어 참조 수만 오르내린다(시험처럼 Qt 가 없어도 동작)."""
    hr = _api().OleInitialize(None)
    try:
        yield
    finally:
        if hr >= 0:
            _api().OleUninitialize()


@contextmanager
def _clean_dll_dir():
    """묶인 앱은 자기 DLL 폴더를 검색 경로에 넣어 두는데 띄운 프로그램이 이를 물려받는다 -> 다른 앱을 실행하는 동안만 뺀다"""
    a = _api()
    buf = ctypes.create_unicode_buffer(32768)
    old = buf.value if a.GetDllDirectoryW(len(buf), buf) else None
    if old:
        a.SetDllDirectoryW(None)
    try:
        yield
    finally:
        if old:
            a.SetDllDirectoryW(old)


class Items:
    """같은 폴더의 파일·폴더들 -> 부모 IShellFolder + 자식 PIDL 배열"""

    def __init__(self, paths):
        a = _api()
        self.folder: Com | None = None
        self._pidls: list[int] = []
        children = []
        try:
            for p in paths:
                pidl = c_void_p()
                _check(a.SHParseDisplayName(os.path.abspath(str(p)), None, byref(pidl), 0, None), "SHParseDisplayName")
                self._pidls.append(pidl.value)
                if self.folder is None:
                    folder, child = c_void_p(), c_void_p()
                    _check(a.SHBindToParent(pidl, byref(IID_IShellFolder), byref(folder), byref(child)), "SHBindToParent")
                    self.folder = Com(folder)
                    children.append(child.value)          # pidl 안을 가리킨다(따로 풀지 않는다)
                else:
                    children.append(a.ILFindLastID(pidl))
            if not children:
                raise ShellError(-2147024809, "빈 목록")  # E_INVALIDARG
        except BaseException:
            self.close()
            raise
        self.count = len(children)
        self.array = (c_void_p * self.count)(*children)

    def ui_object(self, hwnd, iid: GUID) -> Com:
        out = c_void_p()
        hr = self.folder.call(10, HRESULT, (c_void_p, c_uint, c_void_p, POINTER(GUID), c_void_p, POINTER(c_void_p)),
                              hwnd, self.count, ctypes.cast(self.array, c_void_p), byref(iid), None, byref(out))
        _check(hr, "GetUIObjectOf")
        return Com(out)

    def close(self):
        if self.folder is not None:
            self.folder.release()
            self.folder = None
        for p in self._pidls:
            _api().ILFree(p)
        self._pidls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class ShellMenu:
    """with ShellMenu(paths, hwnd) as m: 탐색기의 오른쪽 클릭 메뉴(m.hmenu)를 채운 상태. 나올 때 전부 놓는다."""

    def __init__(self, paths, hwnd=None):
        self.paths, self.hwnd = [str(p) for p in paths], hwnd
        self.hmenu = None
        self.cm = self.cm2 = self.cm3 = None
        self.items = self._ole = None
        self.handled = 0                      # 확장 메뉴에 넘긴 메시지 수(점검용)

    def __enter__(self):
        try:
            a = _api()
            self._ole = _ole()
            self._ole.__enter__()
            self.items = Items(self.paths)
            self.cm = self.items.ui_object(self.hwnd, IID_IContextMenu)
            self.hmenu = a.CreatePopupMenu()
            hr = self.cm.call(3, HRESULT, (c_void_p, c_uint, c_uint, c_uint, c_uint),
                              self.hmenu, 0, ID_FIRST, ID_LAST, CMF_NORMAL | CMF_EXPLORE)
            _check(hr, "QueryContextMenu")
            self.cm3 = self.cm.query(IID_IContextMenu3)
            self.cm2 = self.cm.query(IID_IContextMenu2)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        if self.hmenu:
            _api().DestroyMenu(self.hmenu)
            self.hmenu = None
        for name in ("cm3", "cm2", "cm"):
            c = getattr(self, name)
            if c is not None:
                c.release()
                setattr(self, name, None)
        if self.items is not None:
            self.items.close()
            self.items = None
        if self._ole is not None:
            self._ole.__exit__(None, None, None)
            self._ole = None

    @property
    def count(self) -> int:
        return _api().GetMenuItemCount(self.hmenu)

    def submenus(self) -> list[tuple[int, int]]:
        """(위치, 하위 메뉴 핸들)"""
        a = _api()
        return [(i, h) for i in range(self.count) if (h := a.GetSubMenu(self.hmenu, i))]

    def handle(self, msg: int, wparam: int, lparam: int) -> int | None:
        """하위 메뉴 채우기·직접 그리기 메시지를 확장 메뉴에 넘긴다. 처리했으면 창 프로시저의 반환값."""
        if msg not in MENU_MESSAGES or (msg in (WM_DRAWITEM, WM_MEASUREITEM) and wparam):   # wparam != 0 은 컨트롤 것
            return None
        done = 1 if msg in (WM_DRAWITEM, WM_MEASUREITEM) else 0
        if self.cm3 is not None:
            result = c_ssize_t(0)
            hr = self.cm3.call(7, HRESULT, (c_uint, c_size_t, c_ssize_t, POINTER(c_ssize_t)), msg, wparam, lparam, byref(result))
            if hr == 0:
                self.handled += 1
                return result.value if msg == WM_MENUCHAR else done
        elif self.cm2 is not None and msg != WM_MENUCHAR:
            if self.cm2.call(6, HRESULT, (c_uint, c_size_t, c_ssize_t), msg, wparam, lparam) == 0:
                self.handled += 1
                return done
        return None

    def invoke(self, verb, point: POINT | None = None):
        """verb: 메뉴에서 고른 번호(ID_FIRST 를 뺀 값) 또는 "properties" 같은 이름. 사용자가 취소한 것은 오류가 아니다."""
        info = CMINVOKECOMMANDINFOEX()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = CMIC_MASK_UNICODE
        info.hwnd = self.hwnd
        keep = []                             # 호출이 끝날 때까지 글자 버퍼를 붙든다

        def buf(b):
            keep.append(b)
            return ctypes.addressof(b)

        if isinstance(verb, str):
            info.lpVerb = buf(ctypes.create_string_buffer(verb.encode("ascii")))
            info.lpVerbW = buf(ctypes.create_unicode_buffer(verb))
        else:
            info.lpVerb = info.lpVerbW = verb or None      # MAKEINTRESOURCE(번호)
        parent = os.path.dirname(os.path.abspath(self.paths[0]))
        info.lpDirectoryW = buf(ctypes.create_unicode_buffer(parent))
        try:
            info.lpDirectory = buf(ctypes.create_string_buffer(parent.encode("mbcs")))
        except (UnicodeError, LookupError):
            pass
        info.nShow = 1                        # SW_SHOWNORMAL
        if point is not None:
            info.fMask |= CMIC_MASK_PTINVOKE
            info.ptInvoke = point
        with _clean_dll_dir():
            hr = self.cm.call(4, HRESULT, (POINTER(CMINVOKECOMMANDINFOEX),), byref(info))
        if hr < 0 and hr != CANCELLED:
            raise ShellError(hr, "InvokeCommand")


# ---------- 메뉴를 띄울 숨은 소유 창 ----------
_active: ShellMenu | None = None
_CLASS = "CookieMediaViewerShellMenu"


def _wndproc(hwnd, msg, wparam, lparam):
    try:
        if _active is not None and _active.hmenu:
            r = _active.handle(msg, wparam, lparam)
            if r is not None:
                return r
    except Exception:  # noqa: BLE001 - 창 프로시저 밖으로 예외를 내보내지 않는다
        log.exception("shell menu message %#x", msg)
    return _api().DefWindowProcW(hwnd, msg, wparam, lparam)


@lru_cache(maxsize=None)
def _window_class():
    a = _api()
    proc = ctypes.WINFUNCTYPE(c_ssize_t, c_void_p, c_uint, c_size_t, c_ssize_t)(_wndproc)
    wc = WNDCLASSW()
    wc.lpfnWndProc = ctypes.cast(proc, c_void_p)
    wc.hInstance = a.GetModuleHandleW(None)
    wc.lpszClassName = _CLASS
    if not a.RegisterClassW(byref(wc)):
        raise ShellError(ctypes.WinError(ctypes.get_last_error()).winerror or -1, "RegisterClassW")
    return proc, wc.hInstance          # proc 은 창 클래스가 사는 동안 살아 있어야 한다


def _make_owner(parent_hwnd):
    _proc, hinst = _window_class()
    w = _api().CreateWindowExW(0, _CLASS, None, WS_POPUP, 0, 0, 0, 0, parent_hwnd, None, hinst, None)
    if not w:
        raise ShellError(-1, "CreateWindowExW")
    return w


def show_menu(paths, hwnd=None) -> bool:
    """마우스 자리에 탐색기 메뉴를 띄운다. 명령을 골라 실행했으면 True."""
    global _active
    if _active is not None:
        return False
    a = _api()
    with ShellMenu(paths, hwnd) as m:
        owner = _make_owner(hwnd)
        try:
            _active = m
            pt = POINT()
            a.GetCursorPos(byref(pt))
            a.SetForegroundWindow(owner)               # 바깥을 누르면 닫히게
            cmd = a.TrackPopupMenuEx(m.hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, owner, None)
            a.PostMessageW(owner, WM_NULL, 0, 0)
            if cmd < ID_FIRST:
                return False
            m.invoke(cmd - ID_FIRST, pt)
            return True
        finally:
            _active = None
            a.DestroyWindow(owner)


def properties(paths, hwnd=None):
    with ShellMenu(paths, hwnd) as m:
        m.invoke("properties")


# ---------- 연결 프로그램 ----------
@dataclass
class Handler:
    name: str            # 실행 파일 경로 또는 앱 식별 이름(다시 찾는 열쇠)
    title: str
    icon: str = ""       # 아이콘이 든 파일(exe·dll·ico·png) 또는 "@{…}" 간접 문자열을 푼 그림 경로
    index: int = 0


def _string(com: Com, index: int) -> str:
    out = c_void_p()
    if com.call(index, HRESULT, (POINTER(c_void_p),), byref(out)) < 0 or not out.value:
        return ""
    try:
        return ctypes.wstring_at(out.value)
    finally:
        _api().CoTaskMemFree(out)


def _icon(com: Com) -> tuple[str, int]:
    out, index = c_void_p(), c_int(0)
    if com.call(5, HRESULT, (POINTER(c_void_p), POINTER(c_int)), byref(out), byref(index)) < 0 or not out.value:
        return "", 0
    try:
        s = ctypes.wstring_at(out.value)
    finally:
        _api().CoTaskMemFree(out)
    if s.startswith("@"):                       # 스토어 앱: "@{패키지?ms-resource://…}"
        buf = ctypes.create_unicode_buffer(1024)
        s = buf.value if _api().SHLoadIndirectString(s, buf, len(buf), None) >= 0 else ""
        return s, 0
    return os.path.expandvars(s.strip('"')), index.value


def _assoc(ext: str, flt: int):
    """그 확장자의 IAssocHandler 를 하나씩 내주고 바로 놓는다"""
    pp = c_void_p()
    _check(_api().SHAssocEnumHandlers(ext, flt, byref(pp)), "SHAssocEnumHandlers")
    enum = Com(pp)
    try:
        while True:
            h, got = c_void_p(), c_uint32(0)
            hr = enum.call(3, HRESULT, (c_uint32, POINTER(c_void_p), POINTER(c_uint32)), 1, byref(h), byref(got))
            if hr != 0 or not got.value:
                return
            com = Com(h)
            try:
                yield com
            finally:
                com.release()
    finally:
        enum.release()


def handlers(ext: str, recommended: bool = True) -> list[Handler]:
    out, seen = [], set()
    with _ole():
        for h in _assoc(ext, ASSOC_FILTER_RECOMMENDED if recommended else ASSOC_FILTER_NONE):
            name, title = _string(h, 3), _string(h, 4)
            if name and title and title.casefold() not in seen:
                seen.add(title.casefold())
                out.append(Handler(name, title, *_icon(h)))
    return out


def open_with(paths, name: str, hwnd=None):
    """handlers() 의 name 인 프로그램으로 연다(여러 파일은 한 데이터 객체로)."""
    ext = os.path.splitext(str(paths[0]))[1]
    with _ole(), Items(paths) as items:
        data = items.ui_object(hwnd, IID_IDataObject)
        try:
            for h in _assoc(ext, ASSOC_FILTER_RECOMMENDED):
                if _string(h, 3) == name:
                    with _clean_dll_dir():
                        hr = h.call(8, HRESULT, (c_void_p,), data.ptr)
                    if hr < 0 and hr != CANCELLED:
                        raise ShellError(hr, "IAssocHandler.Invoke")
                    return
            raise ShellError(-2147024894, "연결 프로그램 찾기")  # ERROR_FILE_NOT_FOUND
        finally:
            data.release()


def choose_app(path, hwnd=None):
    """윈도우의 「연결 프로그램」 창(다른 앱 선택)"""
    with _ole():
        info = OPENASINFO(os.path.abspath(str(path)), None, OAIF_EXEC)
        with _clean_dll_dir():
            hr = _api().SHOpenWithDialog(hwnd, byref(info))
        if hr < 0 and hr != CANCELLED:
            raise ShellError(hr, "SHOpenWithDialog")
