import hashlib
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from oneview import updater as U


# ---------------------------------------------------------------- 버전 비교
@pytest.mark.parametrize("cand,cur,expect", [
    ("0.2.0", "0.1.9", True), ("0.2.0", "0.2.0", False), ("0.1.9", "0.2.0", False),
    ("0.10.0", "0.9.0", True), ("1.0.0", "0.99.99", True), ("v0.2.1", "0.2.0", True),
    ("0.3.0-rc1", "0.2.0", True), ("0.3.0", "0.3.0-rc1", True), ("0.3.0-rc1", "0.3.0", False),
    ("0.3.0-rc.2", "0.3.0-rc.1", True), ("1.0.0-beta", "1.0.0-alpha.1", True), ("1.0.0-alpha.1", "1.0.0-alpha", True),
    ("1.0.0-alpha.beta", "1.0.0-alpha.1", True), ("0.3.0+build5", "0.3.0", False),
    ("abc", "0.2.0", False), ("0.2.0", "", False), ("0.2", "0.1.0", False),
])
def test_is_newer(cand, cur, expect):
    assert U.is_newer(cand, cur) is expect


def test_parse_version():
    assert U.parse_version("v1.2.3") == (1, 2, 3, None)
    assert U.parse_version("1.2.3-rc.1") == (1, 2, 3, "rc.1")
    assert U.parse_version("x") is None


# ---------------------------------------------------------------- 자산 고르기
def rel(*names):
    return U.Release("0.2.0", "v0.2.0", "", [U.Asset(n, f"http://x/{n}", 1) for n in names])


NAMES = ["CookieMediaViewer-0.2.0-arm64.dmg", "CookieMediaViewer-Setup-0.2.0.exe", "SHA256SUMS.txt", "source.zip"]


def test_pick_asset_by_platform():
    r = rel(*NAMES)
    assert U.pick_asset(r, "mac-arm64").name == "CookieMediaViewer-0.2.0-arm64.dmg"
    assert U.pick_asset(r, "win-x64").name == "CookieMediaViewer-Setup-0.2.0.exe"
    assert U.pick_asset(r, "linux") is None
    assert U.pick_asset(rel("source.zip"), "mac-arm64") is None
    assert U.pick_asset(rel("OneView-0.1.0-arm64.dmg"), "mac-arm64") is None     # 옛 이름은 고르지 않는다


def test_pick_sums():
    assert U.pick_sums(rel(*NAMES)).name == "SHA256SUMS.txt"
    assert U.pick_sums(rel("a.dmg", "SHA256SUMS-mac.txt")).name == "SHA256SUMS-mac.txt"
    assert U.pick_sums(rel("a.dmg")) is None


def test_parse_release():
    r = U.parse_release({"tag_name": "v0.2.0", "body": "노트", "assets": [{"name": "a", "browser_download_url": "http://h/a", "size": 5}]})
    assert (r.version, r.tag, r.notes, r.assets[0].url, r.assets[0].size) == ("0.2.0", "v0.2.0", "노트", "http://h/a", 5)
    with pytest.raises(U.UpdateError) as e:
        U.parse_release({"message": "Not Found"})
    assert e.value.kind == "bad"


# ---------------------------------------------------------------- 해시
H = "a" * 64


def test_parse_sums_formats():
    text = f"{H}  CookieMediaViewer-0.2.0-arm64.dmg\n{H.upper()} *CookieMediaViewer-Setup-0.2.0.exe\n\n나쁜 줄\n"
    t = U.parse_sums(text)
    assert t == {"CookieMediaViewer-0.2.0-arm64.dmg": H, "CookieMediaViewer-Setup-0.2.0.exe": H}


def test_verify_file(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"hello")
    good = hashlib.sha256(b"hello").hexdigest()
    U.verify_file(f, good.upper())
    assert f.exists()
    with pytest.raises(U.UpdateError) as e:
        U.verify_file(f, H)
    assert e.value.kind == "hash" and not f.exists()          # 불일치면 지운다


# ---------------------------------------------------------------- 가짜 서버
class Handler(BaseHTTPRequestHandler):
    routes: dict = {}

    def do_GET(self):  # noqa: N802
        status, body = self.routes.get(self.path, (404, b"{}"))
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    Handler.routes = {}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, Handler.routes
    srv.shutdown()


def release_json(base, version="0.2.0", assets=("CookieMediaViewer-0.2.0-arm64.dmg", "SHA256SUMS.txt")):
    return json.dumps({"tag_name": f"v{version}", "body": "- 새 기능",
                       "assets": [{"name": n, "browser_download_url": f"{base}/dl/{n}", "size": 10} for n in assets]}).encode()


def test_check_newer_current(server):
    base, routes = server
    routes["/latest"] = (200, release_json(base))
    r = U.check_for_update("0.1.9", base + "/latest")
    assert r.status == "newer" and r.release.version == "0.2.0" and r.release.notes == "- 새 기능"
    assert U.check_for_update("0.2.0", base + "/latest").status == "current"
    assert U.check_for_update("0.3.0", base + "/latest").status == "current"


def test_check_uses_env_url(server, monkeypatch):
    base, routes = server
    routes["/x"] = (200, release_json(base))
    monkeypatch.setenv("CMV_UPDATE_URL", base + "/x")
    assert U.api_url() == base + "/x"
    assert U.check_for_update("0.1.0").status == "newer"
    monkeypatch.delenv("CMV_UPDATE_URL")
    assert U.api_url() == f"https://api.github.com/repos/{U.UPDATE_REPO}/releases/latest"
    assert U.UPDATE_REPO == "kjyart-star/cookie-media-viewer"


@pytest.mark.parametrize("code,kind", [(404, "unavailable"), (403, "unavailable"), (500, "network"), (503, "network")])
def test_check_http_errors(server, code, kind):
    base, routes = server
    routes["/latest"] = (code, b"{}")
    r = U.check_for_update("0.1.0", base + "/latest")
    assert r.status == "error" and r.error_kind == kind


def test_check_network_error():
    r = U.check_for_update("0.1.0", "http://127.0.0.1:1/latest")        # 아무도 듣지 않는 포트
    assert r.status == "error" and r.error_kind == "network"


def test_check_bad_json(server):
    base, routes = server
    routes["/latest"] = (200, b"<html>not json")
    r = U.check_for_update("0.1.0", base + "/latest")
    assert r.status == "error" and r.error_kind == "bad"


def test_download_progress_and_cancel(server, tmp_path):
    base, routes = server
    routes["/dl/a.bin"] = (200, b"x" * 700_000)
    seen = []
    p = U.download(base + "/dl/a.bin", tmp_path / "a.bin", lambda a, b: seen.append((a, b)))
    assert p.read_bytes() == b"x" * 700_000 and seen[-1] == (700_000, 700_000)
    assert not (tmp_path / "a.bin.part").exists()
    with pytest.raises(U.UpdateError) as e:
        U.download(base + "/dl/a.bin", tmp_path / "b.bin", cancelled=lambda: True)
    assert e.value.kind == "cancelled" and not (tmp_path / "b.bin").exists() and not (tmp_path / "b.bin.part").exists()
    with pytest.raises(U.UpdateError) as e:
        U.download(base + "/dl/none", tmp_path / "c.bin")
    assert e.value.kind == "unavailable"


def _setup_release(base, routes, payload=b"DMG-BYTES" * 1000, sums_hash=None, with_sums=True):
    name = "CookieMediaViewer-0.2.0-arm64.dmg"
    routes[f"/dl/{name}"] = (200, payload)
    if with_sums:
        h = sums_hash or hashlib.sha256(payload).hexdigest()
        routes["/dl/SHA256SUMS.txt"] = (200, f"{h}  {name}\n".encode())
    names = (name, "SHA256SUMS.txt") if with_sums else (name,)
    return U.parse_release(json.loads(release_json(base, assets=names))), name


def test_fetch_verified_ok(server, tmp_path):
    base, routes = server
    r, name = _setup_release(base, routes)
    stages = []
    p = U.fetch_verified(r, U.pick_asset(r, "mac-arm64"), stage=stages.append, dest_dir=tmp_path / "d")
    assert p.name == name and p.exists() and stages == ["sums", "download", "verify"]


def test_fetch_verified_mismatch_deletes(server, tmp_path):
    base, routes = server
    r, name = _setup_release(base, routes, sums_hash="b" * 64)
    with pytest.raises(U.UpdateError) as e:
        U.fetch_verified(r, U.pick_asset(r, "mac-arm64"), dest_dir=tmp_path / "d")
    assert e.value.kind == "hash" and not (tmp_path / "d" / name).exists()


def test_fetch_verified_needs_sums(server, tmp_path):
    base, routes = server
    r, name = _setup_release(base, routes, with_sums=False)
    with pytest.raises(U.UpdateError) as e:
        U.fetch_verified(r, U.pick_asset(r, "mac-arm64"), dest_dir=tmp_path / "d")
    assert e.value.kind == "hash"


def test_sums_without_entry(server, tmp_path):
    base, routes = server
    r, name = _setup_release(base, routes)
    routes["/dl/SHA256SUMS.txt"] = (200, f"{H}  other.dmg\n".encode())
    with pytest.raises(U.UpdateError) as e:
        U.fetch_verified(r, U.pick_asset(r, "mac-arm64"), dest_dir=tmp_path / "d")
    assert e.value.kind == "hash"


# ---------------------------------------------------------------- 맥 교체 스크립트
@pytest.mark.skipif(sys.platform != "darwin", reason="맥 셸 스크립트")
class TestSwapScript:
    def run(self, tmp_path, make_new):
        app, new, bak = tmp_path / "쿠키미디어 뷰어.app", tmp_path / ".new.app", tmp_path / ".old.app"
        (app / "Contents").mkdir(parents=True)
        (app / "Contents" / "v").write_text("old")
        if make_new:
            (new / "Contents").mkdir(parents=True)
            (new / "Contents" / "v").write_text("new")
        script = tmp_path / "swap.sh"
        script.write_text(U.SWAP_SCRIPT, encoding="utf-8")
        opened = tmp_path / "opened.txt"
        fake_open = tmp_path / "fakeopen.sh"
        fake_open.write_text(f'#!/bin/bash\necho "$1" >> "{opened}"\n')
        fake_open.chmod(0o755)
        dmg = tmp_path / "x.dmg"
        dmg.write_bytes(b"1")
        env = dict(os.environ, CMV_OPEN=str(fake_open))
        subprocess.run(["/bin/bash", str(script), "999999", str(app), str(new), str(bak), str(dmg)], env=env, check=False,
                       capture_output=True, timeout=60)
        return app, new, bak, opened, dmg

    def test_swap_ok(self, tmp_path):
        app, new, bak, opened, dmg = self.run(tmp_path, True)
        assert (app / "Contents" / "v").read_text() == "new" and not bak.exists() and not new.exists() and not dmg.exists()
        assert opened.read_text().strip() == str(app)          # 새 앱을 다시 연다

    def test_swap_failure_restores_original(self, tmp_path):
        app, new, bak, opened, dmg = self.run(tmp_path, False)  # 새 앱이 없으니 교체가 실패한다
        assert (app / "Contents" / "v").read_text() == "old" and not bak.exists()
        assert opened.read_text().strip() == str(app)          # 원래 앱이라도 다시 연다


def test_ssl_context_uses_certifi(monkeypatch):
    import certifi
    import ssl

    seen = {}
    real = ssl.create_default_context

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(U.ssl, "create_default_context", spy)
    ctx = U.ssl_context()
    assert seen.get("cafile") == certifi.where()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
