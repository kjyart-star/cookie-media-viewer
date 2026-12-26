"""원격 배너: 로컬 HTTP 서버에서 받아 적용·304·실패 시 유지·검사 탈락·캐시·자동 확인 꺼짐·로고 맞춤"""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QBuffer, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from oneview.ui import i18n, promo_remote
from oneview.ui.main_window import MainWindow

ROOT = Path(__file__).resolve().parents[1]


def png(w, h, color="red") -> bytes:
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def info(url="https://example.com/x", **text) -> bytes:
    return json.dumps({"url": url, "text": text or {"ko": "새 문구", "en": "New text"}}).encode()


class Handler(BaseHTTPRequestHandler):
    files: dict = {}
    log: list = []

    def do_GET(self):  # noqa: N802
        body = self.files.get(self.path)
        etag = f'"{hash(body)}"'
        status = 404 if body is None else 304 if self.headers.get("If-None-Match") == etag else 200
        self.log.append((self.path, status))
        self.send_response(status)
        self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(body) if status == 200 else 0))
        self.end_headers()
        if status == 200:
            self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def server(monkeypatch):
    Handler.files, Handler.log = {}, []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("CMV_BANNER_URL", f"http://127.0.0.1:{srv.server_address[1]}/b/")
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def make(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    wins = []

    def _make():
        w = MainWindow()
        w.set_language("ko")
        wins.append(w)
        return w, w.browser.sidebar.promo, promo_remote.BannerUpdater(w)

    yield _make
    for w in wins:
        w.close()
    i18n.set_language("ko")


def run(up):
    up.check()
    assert up.thread.wait(10000)
    QApplication.processEvents()


def serve(logo=None, meta=None):
    Handler.files.clear()
    if logo is not None:
        Handler.files["/b/logo.png"] = logo
    if meta is not None:
        Handler.files["/b/banner.json"] = meta


def logo_size(b):
    return b._logo.width(), b._logo.height()


def test_applies_live_then_304_then_cache_on_restart(server, make):
    win, b, up = make()
    default = logo_size(b)
    serve(png(300, 100), info(ko="새 문구", en="New text"))
    run(up)
    assert logo_size(b) == (300, 100) != default
    assert b.text() == b.accessibleName() == "새 문구" and b.url == "https://example.com/x"
    assert b.toolTip() == "example.com" and b.shortcut().isEmpty()
    win.set_language("en")
    assert b.text() == "New text"
    win.set_language("ja")
    assert b.text() == "New text"                 # 빠진 언어 -> en
    Handler.log.clear()
    run(up)
    assert sorted(Handler.log) == [("/b/banner.json", 304), ("/b/logo.png", 304)]
    assert logo_size(b) == (300, 100)

    Handler.log.clear()
    _, b2, _ = make()                             # 다시 시작: 네트워크 없이 캐시부터
    assert logo_size(b2) == (300, 100) and b2.text() == "새 문구" and Handler.log == []
    assert not list(promo_remote.cache_dir().glob(".tmp-*"))


def test_network_failure_keeps_banner(server, make, monkeypatch):
    _, b, up = make()
    serve(png(300, 100), info())
    run(up)
    serve()                                       # 404
    run(up)
    assert logo_size(b) == (300, 100) and b.text() == "새 문구"
    server.shutdown()
    server.server_close()                         # 접속 거부
    run(up)
    assert logo_size(b) == (300, 100) and b.text() == "새 문구"


@pytest.mark.parametrize("bad", [
    b"not a png", b"\x89PNG\r\n\x1a\nbroken", png(7, 100), png(4097, 8), png(100, 100) + bytes(1024 * 1024),
], ids=["text", "broken", "small", "wide", "big"])
def test_bad_logo_rejected_but_json_applies(server, make, bad):
    _, b, up = make()
    serve(png(300, 100), info())
    run(up)
    serve(bad, info(ko="둘째"))
    run(up)
    assert logo_size(b) == (300, 100) and b.text() == "둘째"


@pytest.mark.parametrize("bad", [b"{", b"[1]", b"\xff\xfe", b"[" * 10000, info(ko="x" * 17000)],
                         ids=["broken", "list", "binary", "deep", "big"])
def test_bad_json_rejected_but_logo_applies(server, make, bad):
    _, b, up = make()
    serve(png(300, 100), info())
    run(up)
    serve(png(200, 50), bad)
    run(up)
    assert logo_size(b) == (200, 50) and b.text() == "새 문구" and b.url == "https://example.com/x"


@pytest.mark.parametrize("url", ["http://example.com/", "file:///etc/hosts", "https://", "https://[", 5])
def test_non_https_url_falls_back(url):
    assert promo_remote.read_info(json.dumps({"url": url}).encode()) == (None, {})


def test_text_is_one_short_line():
    _, texts = promo_remote.read_info(info(ko="가\n나\t" + "다" * 100, en=3, ja="  "))
    assert texts == {"ko": ("가 나 " + "다" * 100)[:80]}


def test_broken_cache_falls_back_to_default(make):
    d = promo_remote.cache_dir()
    d.mkdir(parents=True)
    (d / "logo.png").write_bytes(b"x")
    (d / "banner.json").write_bytes(b"{")
    _, b, _ = make()
    assert logo_size(b) == (1131, 169) and b.text() == i18n.tr("promo.text") and b.url == "https://cookieplay.app/"


def test_auto_check_off_sends_nothing(server, make):
    win, _, up = make()
    serve(png(300, 100), info())
    win.updater.set_auto(False)
    up.check()
    assert not up.thread.isRunning() and Handler.log == []
    win.updater.set_auto(True)
    run(up)
    assert len(Handler.log) == 2


@pytest.mark.parametrize("w,h", [(500, 500), (100, 800), (4096, 8), (1131, 169)])
def test_logo_fits_in_banner(server, make, w, h):
    _, b, up = make()
    serve(png(w, h))
    run(up)
    b.resize(220, b.height())
    size = b._logo_for(170).deviceIndependentSize()
    assert size.width() <= 170 and size.height() <= 36
    shot = b.grab().toImage()
    red = [y for y in range(shot.height()) if shot.pixelColor(shot.width() // 2, y) == QColor(Qt.red)]
    assert red and red[0] > 0 and red[-1] < shot.height() - 1


def test_repo_banner_files_are_valid():
    assert promo_remote.read_logo((ROOT / "banner" / "logo.png").read_bytes()) is not None
    url, texts = promo_remote.read_info((ROOT / "banner" / "banner.json").read_bytes())
    assert url and texts
