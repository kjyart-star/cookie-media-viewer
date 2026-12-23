"""QSettings 래퍼. ONEVIEW_SETTINGS_DIR 가 있으면 그 폴더의 ini 를 쓴다(점검 스크립트용)."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings

from .. import APP_ID


def make_settings() -> QSettings:
    d = os.environ.get("ONEVIEW_SETTINGS_DIR")
    if d:
        return QSettings(os.path.join(d, "oneview.ini"), QSettings.IniFormat)
    return QSettings(APP_ID, APP_ID)


def as_bool(v, default=False) -> bool:
    if v is None:
        return default
    return v if isinstance(v, bool) else str(v).lower() in ("true", "1")


def as_int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def as_float(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default
