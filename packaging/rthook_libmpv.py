"""PyInstaller 런타임 훅: python-mpv 가 앱에 묶인 libmpv 를 먼저 찾게 한다.
맥은 ctypes.util.find_library('mpv') 가 Homebrew 경로를 보므로 묶인 dylib 경로를 앞세우고,
윈도우는 DLL 폴더를 PATH·DLL 검색 경로에 넣는다(mpv.py 가 PATH 에서 libmpv-2.dll 을 찾는다)."""
import ctypes.util
import os
import sys

_base = getattr(sys, "_MEIPASS", None)
if _base:
    _dirs = [_base]
    if sys.platform == "darwin":
        _dirs.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "..", "Frameworks"))
        _real = ctypes.util.find_library

        def _find(name, _real=_real):
            if name == "mpv":
                for d in _dirs:
                    p = os.path.normpath(os.path.join(d, "libmpv.2.dylib"))
                    if os.path.isfile(p):
                        return p
            return _real(name)

        ctypes.util.find_library = _find
    elif sys.platform == "win32":
        os.environ["PATH"] = _base + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(_base)
