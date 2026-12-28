"""원격 배너: 저장소 banner/ 의 logo.png·banner.json 을 받아 캐시에 두고 promo.py 가 읽는다(앱을 새로 내지 않고 배너 교체).
받은 것은 믿지 않고 저장 전과 읽을 때 모두 검사한다. 두 파일은 서로 독립이며, 실패하면 조용히 지금 배너를 그대로 둔다.
환경 변수 CMV_BANNER_URL: 바탕 주소(시험용)."""
from __future__ import annotations

import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QBuffer, QByteArray, QObject, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtWidgets import QApplication

from .. import seqcache, updater
from . import windows

BASE_URL = f"https://raw.githubusercontent.com/{updater.UPDATE_REPO}/main/banner/"
TIMEOUT = 5                     # 초: 앱을 끝낼 때 받는 중이면 이만큼까지 기다릴 수 있어 짧게
LOGO_MAX = 1024 * 1024
JSON_MAX = 16 * 1024
TEXT_MAX = 80
START_DELAY = 5000
INTERVAL = 3600 * 1000


def cache_dir() -> Path:
    d = os.environ.get("ONEVIEW_SETTINGS_DIR")
    return (Path(d) if d else seqcache.cache_root()) / "banner"


def read_logo(data: bytes) -> QImage | None:
    """1MB 이하이고 가로세로 8~4096px 인 PNG 만. 크기를 먼저 보고 디코드한다."""
    if len(data) > LOGO_MAX or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    buf = QBuffer()
    buf.setData(QByteArray(data))
    buf.open(QBuffer.ReadOnly)
    reader = QImageReader(buf, b"png")
    size = reader.size()
    if not (8 <= size.width() <= 4096 and 8 <= size.height() <= 4096):
        return None
    img = reader.read()
    return None if img.isNull() else img


def _web_url(v) -> str | None:
    if not isinstance(v, str) or not v.isprintable() or " " in v:
        return None
    try:
        u = urlsplit(v)
        return v if u.scheme == "https" and u.hostname else None
    except ValueError:
        return None


def read_info(data: bytes) -> tuple[str | None, dict[str, str]] | None:
    """banner.json -> (https 주소 또는 None, {언어: 한 줄 문구}). 파일 자체가 잘못됐으면 None."""
    if len(data) > JSON_MAX:
        return None
    try:
        d = json.loads(data.decode("utf-8-sig"))     # 윈도우 메모장의 BOM 허용
    except (ValueError, RecursionError):
        return None
    if not isinstance(d, dict):
        return None
    texts = {}
    raw = d.get("text")
    for lang, s in (raw.items() if isinstance(raw, dict) else ()):
        if isinstance(s, str):
            s = " ".join(s.encode("utf-8", "ignore").decode().split())[:TEXT_MAX]
            if s:
                texts[lang] = s
    return _web_url(d.get("url")), texts


FILES = {"logo.png": (read_logo, LOGO_MAX), "banner.json": (read_info, JSON_MAX)}


def load(name: str):
    """캐시의 파일을 검사해 돌려준다. 없거나 깨졌으면 None."""
    check, limit = FILES[name]
    try:
        with open(cache_dir() / name, "rb") as f:
            return check(f.read(limit + 1))
    except OSError:
        return None


def _write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def fetch(name: str, base: str) -> bool:
    """바뀐 것만 받아 캐시에 저장. 새로 저장했으면 True, 304·같은 내용·실패·검사 탈락이면 False."""
    check, limit = FILES[name]
    path = cache_dir() / name
    tag = path.with_name(name + ".etag")
    try:
        req = updater._request(base.rstrip("/") + "/" + name)
        if load(name) is not None and tag.is_file():
            req.add_header("If-None-Match", tag.read_text("ascii"))
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=updater.ssl_context()) as r:
                data, etag = r.read(limit + 1), r.headers.get("ETag")
        except urllib.error.HTTPError as e:
            e.close()
            return False                        # 304 포함
        if check(data) is None:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        changed = not path.is_file() or path.read_bytes() != data
        tag.unlink(missing_ok=True)             # 중간에 끊겨도 옛 ETag 가 새 파일에 붙지 않게
        if changed:
            _write(path, data)
        if etag:
            _write(tag, etag.encode("ascii"))
        return changed
    except Exception:  # noqa: BLE001  (네트워크·디스크 실패는 다음 시간에 다시)
        return False


class FetchThread(QThread):
    changed = Signal()

    def run(self):
        base = os.environ.get("CMV_BANNER_URL") or BASE_URL
        if any([fetch(name, base) for name in FILES]):     # 목록으로: 하나가 바뀌어도 나머지도 받는다
            self.changed.emit()


class BannerUpdater(QObject):
    """시작 몇 초 뒤 한 번, 그 뒤 1시간마다. 설정 「업데이트 자동 확인」이 꺼져 있으면 요청하지 않는다."""

    def __init__(self, win):
        super().__init__(QApplication.instance())    # 첫 창이 닫혀도 계속 돈다
        self.win = win
        self.thread = FetchThread(self)
        self.thread.changed.connect(self._reload)
        QApplication.instance().aboutToQuit.connect(self.thread.wait)   # 도는 QThread 를 없애면 Qt 가 죽는다

    def start(self):
        QTimer.singleShot(START_DELAY, self, self.check)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        self.timer.start(INTERVAL)

    def _reload(self):
        for w in windows.all_windows() or [self.win]:
            w.browser.sidebar.promo.reload()

    def check(self):
        if windows.current(self.win).updater.auto_enabled() and not self.thread.isRunning():
            self.thread.start()
