"""폴더 바로가기의 공용 저장소와 시스템 위치 목록.

뷰어 왼쪽 파일 패널(`Browser(compact=True)`)과 썸네일 화면 사이드바(`ui/sidebar.py`)가 같은 QSettings 키를 쓴다:
  pn_favs         사용자가 추가한 즐겨찾기(경로 문자열 목록, 추가 순서)
  pn_recent_dirs  최근에 연 폴더(최신이 앞, 최대 RECENT_MAX 개)
바뀌면 `hub.changed` 가 울려 열려 있는 쪽이 목록을 다시 그린다.

사이드바의 디스크 확인은 작업 스레드(`_lookup`)에서 한다: 화면은 마지막 결과를 바로 그리고, 달라지면 `hub.changed` 로 다시 그린다.
다시 확인하는 것은 `recheck()` 를 부를 때뿐이다(폴더 이동만으로는 드라이브를 다시 조회하지 않는다).
"""
from __future__ import annotations

import os
import sys
import threading
import time
import unicodedata
from functools import partial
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
    key = ("dir", str(folder))
    _fresh.discard(key)                    # 지금 연 폴더만 다시 확인한다
    if not known_dir(folder):
        _cache.pop(key, None)
    r = [x for x in recent_dirs(cfg) if x != str(folder) and known_dir(x)]
    cfg.setValue(RECENT_KEY, ([str(folder)] + r)[:RECENT_MAX])
    hub.changed.emit()


def prune_recent(cfg) -> int:
    """최근 폴더 저장 목록에서 없어진 경로를 지운다(점검용, 부른 스레드에서 확인). 지운 개수를 돌려준다."""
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


# ---------- 작업 스레드 확인 ----------
_cache: dict = {}                  # 키 -> 마지막 결과
_fresh: set = set()                # 마지막 recheck() 뒤에 이미 요청한 키(GUI 스레드에서만)
_running: dict = {}                # 도는 중인 키 -> 끝나고 한 번 더 할지
_lock = threading.Lock()


def _lookup(key, fn, default):
    """마지막 결과(없으면 default)를 바로 돌려주고, 아직 요청하지 않았으면 작업 스레드에서 fn 을 부른다.
    키마다 스레드는 하나뿐이라 응답 없는 드라이브가 있어도 쌓이지 않고, 데몬이라 종료를 막지 않는다."""
    if key not in _fresh:
        _fresh.add(key)
        with _lock:
            busy = key in _running
            _running[key] = busy
        if not busy:
            threading.Thread(target=_work, args=(key, fn, default), name="oneview-places", daemon=True).start()
    return _cache.get(key, default)


def _work(key, fn, default):
    while True:
        old = _cache.get(key, default)
        try:
            got = fn()
        except Exception:      # 확인 실패: 지금 값 그대로
            got = old
        _cache[key] = got
        if got != old:
            try:
                hub.changed.emit()
            except RuntimeError:     # 앱이 끝나는 중
                pass
        with _lock:
            if not _running[key]:
                del _running[key]
                return
            _running[key] = False


def recheck():
    """드라이브를 꽂고 뺐거나 창이 다시 활성화됐을 때: 보이는 쪽이 다시 그리면서 새로 확인한다."""
    _fresh.clear()
    hub.changed.emit()


def _stat(p) -> tuple[bool, bool]:
    there = is_dir(p)
    return there, there and os.access(str(p), os.R_OK | os.X_OK)


def dir_state(p) -> tuple[bool, bool]:
    """(폴더인가, 읽을 수 있는가). 확인 전에는 둘 다 참으로 본다."""
    return _lookup(("dir", str(p)), partial(_stat, p), (True, True))


def known_dir(p) -> bool:
    """확인해 둔 결과만 본다(디스크를 읽지 않는다)."""
    return _cache.get(("dir", str(p)), (True, True))[0]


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
    return [x for x in _standard_candidates() if is_dir(x[2])]


def cached_standard_places() -> list[tuple[str, str, Path, bool]]:
    """사이드바용: 디스크를 기다리지 않는 (키, 표시 이름, 경로, 읽기 가능)."""
    out = []
    for key, name, path in _standard_candidates():
        there, ok = dir_state(path)
        if there:
            out.append((key, name, path, ok))
    return out


def _standard_candidates() -> list[tuple[str, str, Path]]:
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
        if d and all(Path(d) != q for _k, _n, q in out):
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
    """사이드바 「위치」: (종류, 표시 이름, 경로). 종류 = disk | external | network | cloud | trash.
    마운트된 볼륨(내장·외장·네트워크), 맥은 iCloud Drive 와 ~/Library/CloudStorage 의 클라우드 폴더.
    준비 안 된 볼륨·가상 볼륨(/System/Volumes/* 등)은 뺀다. 부른 스레드에서 모두 확인한다(사이드바는 cached_locations)."""
    return [(k, n, p) for k, n, p, _ok in _merge([_volume(r) for r in _roots()] + _extras())]


def cached_locations() -> list[tuple[str, str, Path, bool]]:
    """locations() 의 마지막 결과 + 읽기 가능 여부. 드라이브마다 따로 확인해 하나가 멈춰도 나머지는 나온다."""
    got = [_lookup(("vol", r), partial(_volume, r), None) for r in _lookup("roots", _roots, [])]
    return _merge(got + _lookup("extra", _extras, []))


def _merge(entries) -> list[tuple[str, str, Path, bool]]:
    seen: set[str] = set()
    out = []
    for e in entries:
        if e is None or e[2] in seen:
            continue
        kind, name, key, path, ok = e
        seen.add(key)
        out.append((kind, tr("sb.trash") if kind == "trash" else name, path, ok))
    return out


def _entry(kind, name, path):
    """(종류, 이름, 중복 판정 키, 경로, 읽기 가능) 또는 폴더가 아니면 None"""
    if not is_dir(path):
        return None
    try:
        key = str(Path(path).resolve())
    except OSError:
        key = str(path)
    return kind, disp(name), key, Path(path), os.access(str(path), os.R_OK | os.X_OK)


def _roots() -> list[str]:
    """볼륨 뿌리 목록. 볼륨 안은 건드리지 않는다(멈춘 드라이브가 있어도 바로 돌아온다)."""
    if sys.platform.startswith("win"):
        return [fi.absoluteFilePath() for fi in QDir.drives()]
    if sys.platform == "darwin":
        try:
            names = sorted(os.listdir("/Volumes"))
        except OSError:
            names = []
        return ["/"] + [f"/Volumes/{n}" for n in names]
    return [v.rootPath() for v in QStorageInfo.mountedVolumes()]


def _volume_info(root: str) -> tuple[str, str] | None:
    """(표시 이름, 파일 시스템) 또는 준비 안 됨이면 None.
    PySide 의 QStorageInfo 생성자는 GIL 을 놓지 않아 작업 스레드에서 불러도 화면이 멈춘다 -> 느릴 수 있는 곳은 ctypes 로 직접."""
    if sys.platform.startswith("win"):
        import ctypes as C

        k32 = C.windll.kernel32
        label, fs = C.create_unicode_buffer(261), C.create_unicode_buffer(261)
        k32.SetThreadErrorMode(1, None)     # SEM_FAILCRITICALERRORS: 빈 카드 리더에 「디스크를 넣으세요」 창을 띄우지 않는다
        if not k32.GetVolumeInformationW(C.c_wchar_p(root.replace("/", "\\")), label, 261, None, None, None, fs, 261):
            return None
        return label.value or root, fs.value.lower()
    if sys.platform == "darwin":
        import ctypes as C

        libc = C.CDLL(None)
        statfs = getattr(libc, "statfs$INODE64", None) or libc.statfs
        buf = C.create_string_buffer(4096)     # struct statfs: f_fstypename[16] 는 72번째 바이트부터
        if statfs(os.fsencode(root), buf) != 0:
            return None
        fs = buf.raw[72:88].split(b"\0")[0].decode(errors="ignore").lower()
        if root == "/":                        # 시작 디스크만 QStorageInfo 로 이름을 읽는다(로컬이라 멈추지 않는다)
            return QStorageInfo(root).name() or "Macintosh HD", fs
        return Path(root).name, fs
    v = QStorageInfo(root)
    if not (v.isValid() and v.isReady()):
        return None
    return v.displayName() or root, bytes(v.fileSystemType()).decode(errors="ignore").lower()


def _volume(root: str):
    mac = sys.platform == "darwin"
    info = _volume_info(root)
    if info is None:
        return _entry("external", Path(root).name, root) if mac and root != "/" else None
    name, fs = info
    net = "nfs" in fs or fs in ("smbfs", "afpfs", "webdav", "cifs")
    internal = root == "/" or (not mac and root[:2].upper() == "C:")
    return _entry("network" if net else ("disk" if internal else "external"), name, root)


def _extras() -> list:
    """볼륨이 아닌 위치: 클라우드 폴더·휴지통"""
    out: list = []

    def add(kind, name, path):
        out.append(_entry(kind, name, path))

    if sys.platform == "darwin":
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
            add("trash", "", trash)      # 이름은 _merge 에서(언어가 바뀌면 따라가게)
        except OSError:
            pass
    elif sys.platform.startswith("win"):
        for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            d = os.environ.get(k)
            if d:
                add("cloud", Path(d).name or "OneDrive", d)
    return [e for e in out if e is not None]
