"""이름 변경(OneView -> 쿠키미디어 뷰어) 때문에 옛 설정(QSettings)·캐시 폴더를 새 위치로 한 번 옮긴다."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QSettings

OLD_SETTINGS = ("OneView", "OneView")
MARK = "migrated_from"


def migrate_settings(new: QSettings, old: QSettings | None = None) -> int:
    """새 설정이 비어 있고 옛 설정이 있으면 키를 전부 복사한다. 복사한 키 수(없으면 0)."""
    if new.contains(MARK):
        return 0
    old = old if old is not None else QSettings(*OLD_SETTINGS)
    keys = old.allKeys()
    if new.allKeys() or not keys:
        return 0
    for k in keys:
        new.setValue(k, old.value(k))
    new.setValue(MARK, "OneView")
    new.sync()
    return len(keys)


def migrate_cache(old: Path, new: Path) -> bool:
    """옛 캐시 폴더가 있고 새 폴더가 없으면 통째로 옮긴다(실패하면 조용히 새로 시작)."""
    try:
        if old.is_dir() and not new.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old), str(new))
            return True
    except OSError:
        pass
    return False


def old_cache_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "oneview"


def run() -> None:
    """시작할 때 한 번: 캐시 폴더 이동 + (실제 설정 저장소를 쓸 때만) 설정 복사."""
    from .decoders import cache_dir

    migrate_cache(old_cache_dir(), cache_dir())
    if not os.environ.get("ONEVIEW_SETTINGS_DIR"):
        from .ui.settings import make_settings

        migrate_settings(make_settings())
