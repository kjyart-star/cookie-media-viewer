"""폴더 바로가기의 공용 저장소와 시스템 위치 목록.

뷰어 왼쪽 파일 패널(`Browser(compact=True)`)과 썸네일 화면 사이드바(`ui/sidebar.py`)가 같은 QSettings 키를 쓴다:
  pn_favs         사용자가 추가한 즐겨찾기(경로 문자열 목록, 추가 순서)
  pn_recent_dirs  최근에 연 폴더(최신이 앞, 최대 RECENT_MAX 개)
바뀌면 `hub.changed` 가 울려 열려 있는 쪽이 목록을 다시 그린다.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import unicodedata
from pathlib import Path

from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QDir, QObject, QStandardPaths, QStorageInfo, Signal

from ..media import disp
from .i18n import tr

FAV_KEY = "pn_favs"
RECENT_KEY = "pn_recent_dirs"
RECENT_MAX = 10
FOLDERS_MIME = "application/x-oneview-folders"   # 격자에서 끈 폴더(경로 목록 JSON)


class _Hub(QObject):
    changed = Signal()


hub = _Hub()


def _list(cfg, key: str) -> list[str]:
    if cfg is None:
        return []
    v = cfg.value(key, [])
    return [v] if isinstance(v, str) else [str(x) for x in (v or [])]


def favorites(cfg) -> list[str]:
    return _list(cfg, FAV_KEY)


def add_favorite(cfg, path) -> bool:
    p = str(path or "")
    if not p or cfg is None:
        return False
    cfg.setValue(FAV_KEY, [x for x in favorites(cfg) if x != p] + [p])
    hub.changed.emit()
    return True


def remove_favorite(cfg, path):
    if cfg is not None:
        cfg.setValue(FAV_KEY, [x for x in favorites(cfg) if x != str(path)])
        hub.changed.emit()


def recent_dirs(cfg) -> list[str]:
    return _list(cfg, RECENT_KEY)


def note_dir(cfg, folder):
    if cfg is None:
        return
    r = [x for x in recent_dirs(cfg) if x != str(folder) and is_dir(x)]
    cfg.setValue(RECENT_KEY, ([str(folder)] + r)[:RECENT_MAX])
    hub.changed.emit()


def prune_recent(cfg) -> int:
    """최근 폴더 저장 목록에서 없어진 경로를 지운다(시작할 때 한 번). 지운 개수를 돌려준다."""
    if cfg is None:
        return 0
    old = recent_dirs(cfg)
    keep = [x for x in old if is_dir(x)]
    if len(keep) != len(old):
        cfg.setValue(RECENT_KEY, keep)
    return len(old) - len(keep)


def is_dir(p) -> bool:
    try:
        return Path(p).is_dir()
    except OSError:
        return False


def readable(p) -> bool:
    return is_dir(p) and os.access(str(p), os.R_OK | os.X_OK)


def parse_finder_favorites(raw, skip=()) -> list[tuple[str, Path]]:
    """[(표시 이름, file:// 주소)] -> [(이름, 폴더)]. 특수 항목(AirDrop·최근 항목)·폴더가 아닌 것·중복·skip 에 든 경로는 뺀다."""
    def key(p):
        return unicodedata.normalize("NFC", str(Path(p)))

    seen = {key(p) for p in skip}
    out = []
    for name, url in raw:
        u = urlsplit(url or "")
        if u.scheme != "file" or not u.path:
            continue
        p = Path(unquote(u.path))
        if p.suffix.lower() in (".cannedsearch", ".savedsearch", ".app") or key(p) in seen or not readable(p):
            continue
        seen.add(key(p))
        out.append((disp(name or p.name or str(p)), p))
    return out


def _read_finder_raw() -> list[tuple[str, str]]:
    """맥 Finder 사이드바 즐겨찾기(LSSharedFileList) 읽기 전용. 볼륨을 마운트하거나 사용자에게 묻지 않는다."""
    import ctypes as C

    cs_ = C.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    P, U32, UTF8 = C.c_void_p, C.c_uint32, 0x08000100

    def fn(lib, name, res, *args):
        f = getattr(lib, name)
        f.restype, f.argtypes = res, args
        return f

    mkstr = fn(cf, "CFStringCreateWithCString", P, P, C.c_char_p, U32)
    cstr = fn(cf, "CFStringGetCString", C.c_bool, P, C.c_char_p, C.c_long, U32)
    release = fn(cf, "CFRelease", None, P)
    count = fn(cf, "CFArrayGetCount", C.c_long, P)
    at = fn(cf, "CFArrayGetValueAtIndex", P, P, C.c_long)
    urlstr = fn(cf, "CFURLGetString", P, P)
    create = fn(cs_, "LSSharedFileListCreate", P, P, P, P)
    snap = fn(cs_, "LSSharedFileListCopySnapshot", P, P, C.POINTER(U32))
    iname = fn(cs_, "LSSharedFileListItemCopyDisplayName", P, P)
    iurl = fn(cs_, "LSSharedFileListItemCopyResolvedURL", P, P, U32, P)

    def text(ref) -> str:
        buf = C.create_string_buffer(4096)
        return buf.value.decode("utf-8", "replace") if ref and cstr(ref, buf, len(buf), UTF8) else ""

    out: list[tuple[str, str]] = []
    kind = mkstr(None, b"com.apple.LSSharedFileList.FavoriteItems", UTF8)
    lst = create(None, kind, None)
    release(kind)
    if not lst:
        return out
    seed = U32()
    arr = snap(lst, C.byref(seed))
    if arr:
        for i in range(count(arr)):
            item = at(arr, i)
            url = iurl(item, 3, None)     # 3 = 사용자에게 묻지 않음 + 볼륨 마운트 안 함
            if not url:
                continue
            name = iname(item)
            out.append((text(name), text(urlstr(url))))
            release(url)
            if name:
                release(name)
        release(arr)
    release(lst)
    return out


FINDER_TTL = 30.0
_finder: list[tuple[str, Path]] = []
_finder_at = 0.0
_finder_thread: threading.Thread | None = None


def _load_finder():
    global _finder
    try:
        got = parse_finder_favorites(_read_finder_raw())
    except Exception:      # 읽기 실패·API 없음: 조용히 지금 목록 그대로
        return
    if got != _finder:
        _finder = got
        try:
            hub.changed.emit()
        except RuntimeError:     # 앱이 끝나는 중
            pass


def finder_favorites() -> list[tuple[str, Path]]:
    """마지막으로 읽은 Finder 즐겨찾기. 읽기는 작업 스레드에서(사이드바를 늦추지 않게), 달라졌으면 hub.changed 로 다시 그린다."""
    global _finder_at, _finder_thread
    if sys.platform != "darwin":
        return []
    busy = _finder_thread is not None and _finder_thread.is_alive()
    if not busy and time.monotonic() - _finder_at > FINDER_TTL:
        _finder_at = time.monotonic()
        _finder_thread = threading.Thread(target=_load_finder, daemon=True)
        _finder_thread.start()
    return list(_finder)


def standard_places() -> list[tuple[str, str, Path]]:
    """기본 폴더: (키, 표시 이름, 경로) — 홈·문서·데스크탑·응용 프로그램(맥)·다운로드·동영상·사진 중 있는 것"""
    out: list[tuple[str, str, Path]] = []
    SP = QStandardPaths
    spec = [("home", SP.writableLocation(SP.HomeLocation)),
            ("documents", SP.writableLocation(SP.DocumentsLocation)),
            ("desktop", SP.writableLocation(SP.DesktopLocation))]
    if sys.platform == "darwin":
        spec.append(("applications", "/Applications"))
    spec += [("downloads", SP.writableLocation(SP.DownloadLocation)),
             ("movies", SP.writableLocation(SP.MoviesLocation)),
             ("pictures", SP.writableLocation(SP.PicturesLocation))]
    for key, d in spec:
        if d and is_dir(d) and all(Path(d) != q for _k, _n, q in out):
            out.append((key, tr(f"fav.{key}"), Path(d)))
    return out


def volumes() -> list[tuple[str, Path]]:
    """연결된 볼륨(옛 패널 메뉴용): 맥은 /Volumes/*, 윈도우는 드라이브"""
    out = []
    if sys.platform == "darwin":
        try:
            for d in sorted(Path("/Volumes").iterdir()):
                if d.is_dir():
                    out.append((disp(d.name), d))
        except OSError:
            pass
    elif sys.platform.startswith("win"):
        for fi in QDir.drives():
            out.append((fi.absoluteFilePath(), Path(fi.absoluteFilePath())))
    return out


def locations() -> list[tuple[str, str, Path]]:
    """사이드바 「위치」: (종류, 표시 이름, 경로). 종류 = disk | external | network | cloud.
    QStorageInfo 로 마운트된 볼륨(내장·외장·네트워크), 맥은 iCloud Drive 와 ~/Library/CloudStorage 의 클라우드 폴더.
    준비 안 된 볼륨·가상 볼륨(/System/Volumes/* 등)은 뺀다."""
    out: list[tuple[str, str, Path]] = []
    seen: set[str] = set()

    def add(kind, name, path):
        try:
            key = str(Path(path).resolve())
        except OSError:
            key = str(path)
        if key in seen or not is_dir(path):
            return
        seen.add(key)
        out.append((kind, disp(name), Path(path)))

    mac = sys.platform == "darwin"
    for v in QStorageInfo.mountedVolumes():
        try:
            if not (v.isValid() and v.isReady()):
                continue
            root = v.rootPath()
            if mac and not (root == "/" or root.startswith("/Volumes/")):
                continue
            fs = bytes(v.fileSystemType()).decode(errors="ignore").lower()
            net = "nfs" in fs or fs in ("smbfs", "afpfs", "webdav", "cifs")
            name = v.displayName() or v.name() or root
            if mac and root == "/":
                name = v.name() or "Macintosh HD"
            internal = root == "/" or (not mac and root[:2].upper() == "C:")
            kind = "network" if net else ("disk" if internal else "external")
            add(kind, name, root)
        except (OSError, UnicodeError):
            continue
    if mac:
        # /Volumes 안의 마운트(위에서 빠진 것 포함)
        for n, p in volumes():
            add("external", n, p)
        home = Path.home()
        add("cloud", "iCloud Drive", home / "Library" / "Mobile Documents" / "com~apple~CloudDocs")
        try:
            for d in sorted((home / "Library" / "CloudStorage").iterdir()):
                head = d.name.split("-", 1)[0]     # GoogleDrive-계정 -> Google Drive (계정 이름은 풍선에만)
                add("cloud", {"GoogleDrive": "Google Drive", "OneDrive": "OneDrive"}.get(head, head), d)
        except OSError:
            pass
        trash = home / ".Trash"
        try:
            with os.scandir(trash):        # 권한(전체 디스크 접근)이 없으면 보이지 않는다
                pass
            add("trash", tr("sb.trash"), trash)
        except OSError:
            pass
    elif sys.platform.startswith("win"):
        for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            d = os.environ.get(k)
            if d:
                add("cloud", Path(d).name or "OneDrive", d)
    return out
