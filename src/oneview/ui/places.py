"""폴더 바로가기의 공용 저장소와 시스템 위치 목록.

뷰어 왼쪽 파일 패널(`Browser(compact=True)`)과 썸네일 화면 사이드바(`ui/sidebar.py`)가 같은 QSettings 키를 쓴다:
  pn_favs         사용자가 추가한 즐겨찾기(경로 문자열 목록, 추가 순서)
  pn_recent_dirs  최근에 연 폴더(최신이 앞, 최대 RECENT_MAX 개)
바뀌면 `hub.changed` 가 울려 열려 있는 쪽이 목록을 다시 그린다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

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
    elif sys.platform.startswith("win"):
        for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            d = os.environ.get(k)
            if d:
                add("cloud", Path(d).name or "OneDrive", d)
    return out
