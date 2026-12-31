"""자동 업데이트: GitHub 릴리스를 읽어 새 버전을 알아보고, 설치 파일을 내려받아 해시를 확인한 뒤 교체한다.

- 확인 대상: `https://api.github.com/repos/<UPDATE_REPO>/releases/latest`. 환경변수 CMV_UPDATE_URL(릴리스 JSON 의 주소, 시험용)이 있으면 그것을 쓴다.
- 네트워크는 표준 라이브러리 urllib + QThread. 타임아웃이 있고, 실패는 호출한 쪽이 조용히 넘길지(자동) 알릴지(수동) 정한다.
- 맥: dmg -> `hdiutil attach -nobrowse` -> 안의 .app 을 현재 앱 옆 임시 이름으로 `ditto` -> `codesign --verify --deep` -> 분리 실행한
  셸 스크립트가 앱이 끝나길 기다려 교체·재실행(실패하면 원래 앱 복구). 쓰기 불가 위치면 dmg 를 열어 주고 안내한다.
- 윈도우: Setup exe 를 `/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS` 로 실행하고 앱을 끝낸다(Inno 스크립트가 같은 AppId 로 덮어 설치).
이 파일의 함수(버전 비교·자산 고르기·해시·다운로드·교체 준비)는 창 없이 시험할 수 있다(tests/test_updater.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import certifi
from PySide6.QtCore import QThread, Signal

from . import APP_ID, app_version

UPDATE_REPO = "kjyart-star/cookie-media-viewer"
TIMEOUT = 15            # 초: 연결·읽기 한 번 기다리는 한도
SUMS_NAME = "SHA256SUMS.txt"
UPDATE_MARK = "update_restart"     # 설정 키: 업데이트 설치를 시작한 시각(다음 시작이 옛 프로세스를 더 기다린다)


class UpdateError(Exception):
    """kind: unavailable(저장소가 비공개/없음/한도) | network | bad(응답이 이상함) | hash | apply | cancelled"""

    def __init__(self, kind: str, msg: str = ""):
        super().__init__(msg or kind)
        self.kind = kind


# ---------------------------------------------------------------- 버전
_SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def parse_version(s: str) -> tuple | None:
    """'v1.2.3-rc.1' -> (1, 2, 3, pre) 비교용 튜플. 형식이 아니면 None."""
    m = _SEMVER.match((s or "").strip())
    if not m:
        return None
    pre = m.group(4)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre)


def _pre_key(pre: str | None):
    if pre is None:
        return (1,)     # 정식 판이 같은 번호의 시험판보다 높다
    return (0, [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".")])


def is_newer(candidate: str, current: str) -> bool:
    """candidate 가 current 보다 높은 semver 인가(둘 중 하나라도 형식이 아니면 False)"""
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    if a[:3] != b[:3]:
        return a[:3] > b[:3]
    return _pre_key(a[3]) > _pre_key(b[3])


# ---------------------------------------------------------------- 릴리스 정보
@dataclass
class Asset:
    name: str
    url: str
    size: int = 0


@dataclass
class Release:
    version: str
    tag: str
    notes: str
    assets: list[Asset] = field(default_factory=list)


def api_url() -> str:
    return os.environ.get("CMV_UPDATE_URL") or f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"


def _request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": f"{APP_ID}/{app_version()}", "Accept": "application/vnd.github+json, */*"})


def ssl_context() -> ssl.SSLContext:
    """uv 파이썬·PyInstaller 묶음에는 시스템 CA 가 없어 certifi 의 CA 묶음을 쓴다(검증은 켠 채로)."""
    return ssl.create_default_context(cafile=certifi.where())


def _open(url: str, timeout: float):
    try:
        return urllib.request.urlopen(_request(url), timeout=timeout, context=ssl_context())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404, 410):       # 비공개 저장소·릴리스 없음·호출 한도
            raise UpdateError("unavailable", f"HTTP {e.code}") from e
        raise UpdateError("network", f"HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise UpdateError("network", str(e)) from e


def parse_release(data: dict) -> Release:
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise UpdateError("bad", "릴리스 정보에 tag_name 이 없음")
    assets = [Asset(str(a.get("name", "")), str(a.get("browser_download_url", "")), int(a.get("size") or 0))
              for a in data.get("assets") or [] if isinstance(a, dict)]
    tag = str(data["tag_name"])
    return Release(tag.lstrip("vV"), tag, str(data.get("body") or ""), assets)


def fetch_release(url: str | None = None, timeout: float = TIMEOUT) -> Release:
    with _open(url or api_url(), timeout) as r:
        try:
            return parse_release(json.loads(r.read(2_000_000).decode("utf-8")))
        except (ValueError, UnicodeDecodeError) as e:
            raise UpdateError("bad", "릴리스 정보를 읽을 수 없음") from e


def platform_key() -> str | None:
    if sys.platform == "darwin":
        return "mac-arm64" if _machine() == "arm64" else None
    if sys.platform == "win32":
        return "win-x64"
    return None


def _machine() -> str:
    import platform

    return platform.machine().lower()


def pick_asset(rel: Release, key: str | None = None) -> Asset | None:
    """이 컴퓨터에 맞는 설치 파일: 맥 = CookieMediaViewer-<버전>-arm64.dmg, 윈도우 = CookieMediaViewer-Setup-<버전>.exe"""
    key = key or platform_key()
    for a in rel.assets:
        n = a.name
        if key == "mac-arm64" and n.startswith("CookieMediaViewer-") and n.endswith("-arm64.dmg"):
            return a
        if key == "win-x64" and n.startswith("CookieMediaViewer-Setup-") and n.endswith(".exe"):
            return a
    return None


def pick_sums(rel: Release) -> Asset | None:
    for a in rel.assets:
        if a.name == SUMS_NAME:
            return a
    for a in rel.assets:                         # SHA256SUMS-mac.txt 처럼 나뉜 파일도 받아 준다
        if a.name.startswith("SHA256SUMS") and a.name.endswith(".txt"):
            return a
    return None


# ---------------------------------------------------------------- 해시
def parse_sums(text: str) -> dict[str, str]:
    """`<sha256>  <파일 이름>` (sha256sum·shasum·Get-FileHash 변환 모두) -> {파일 이름: 소문자 해시}"""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[m.group(2).strip()] = m.group(1).lower()
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_file(path: Path, expected: str) -> None:
    """해시가 다르면 파일을 지우고 UpdateError("hash")"""
    got = sha256_file(path)
    if got != expected.lower():
        path.unlink(missing_ok=True)
        raise UpdateError("hash", f"해시 불일치: 기대 {expected[:12]}… 실제 {got[:12]}…")


# ---------------------------------------------------------------- 내려받기
def download(url: str, dest: Path, progress=None, timeout: float = TIMEOUT, cancelled=None) -> Path:
    """dest 에 저장(진행 중에는 .part). progress(받은 바이트, 전체). 취소·실패하면 지운다."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        with _open(url, timeout) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                if cancelled and cancelled():
                    raise UpdateError("cancelled")
                try:
                    chunk = r.read(1 << 18)
                except (TimeoutError, OSError) as e:
                    raise UpdateError("network", str(e)) from e
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
        os.replace(part, dest)
        return dest
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def work_dir() -> Path:
    return Path(tempfile.gettempdir()) / f"{APP_ID}-update"


def fetch_verified(rel: Release, asset: Asset, progress=None, cancelled=None, stage=None, dest_dir: Path | None = None) -> Path:
    """SHA256SUMS.txt 와 설치 파일을 받아 해시를 확인한다. 불일치·누락이면 UpdateError(hash)."""
    d = dest_dir or work_dir()
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    sums = pick_sums(rel)
    if sums is None:
        raise UpdateError("hash", "릴리스에 SHA256SUMS.txt 가 없음")
    if stage:
        stage("sums")
    with _open(sums.url, TIMEOUT) as r:
        table = parse_sums(r.read(1_000_000).decode("utf-8", "replace"))
    want = table.get(asset.name)
    if not want:
        raise UpdateError("hash", f"SHA256SUMS.txt 에 {asset.name} 가 없음")
    if stage:
        stage("download")
    path = download(asset.url, d / asset.name, progress, cancelled=cancelled)
    if stage:
        stage("verify")
    verify_file(path, want)
    return path


# ---------------------------------------------------------------- 확인 결과
@dataclass
class CheckResult:
    status: str                     # newer | current | error
    current: str = ""
    release: Release | None = None
    asset: Asset | None = None
    error_kind: str = ""
    error: str = ""


def check_for_update(current: str | None = None, url: str | None = None) -> CheckResult:
    current = current or app_version()
    try:
        rel = fetch_release(url)
    except UpdateError as e:
        return CheckResult("error", current, error_kind=e.kind, error=str(e))
    if not is_newer(rel.version, current):
        return CheckResult("current", current, rel)
    return CheckResult("newer", current, rel, pick_asset(rel))


class CheckThread(QThread):
    done = Signal(object)           # CheckResult

    def __init__(self, parent=None, current: str | None = None):
        super().__init__(parent)
        self._current = current

    def run(self):
        try:
            res = check_for_update(self._current)
        except Exception as e:  # noqa: BLE001  (어떤 실패도 앱을 죽이지 않는다)
            res = CheckResult("error", error_kind="bad", error=str(e))
        self.done.emit(res)


# ---------------------------------------------------------------- 교체 (맥)
@dataclass
class Prepared:
    kind: str                       # mac_swap | mac_open | win_installer | file
    path: Path                      # 내려받은 파일
    new_app: Path | None = None     # mac_swap: 준비된 새 앱(현재 앱 옆 임시 이름)
    app: Path | None = None         # mac_swap: 현재 앱
    note: str = ""


def current_app_bundle() -> Path | None:
    """묶인 맥 앱이면 그 .app 경로(개발 실행이면 None)"""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    for p in Path(sys.executable).resolve().parents:
        if p.suffix == ".app":
            return p
    return None


def _run(cmd: list[str], what: str, timeout: float = 600) -> subprocess.CompletedProcess:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise UpdateError("apply", f"{what}: {e}") from e
    if r.returncode != 0:
        raise UpdateError("apply", f"{what} 실패: {(r.stderr or r.stdout).strip()[:300]}")
    return r


def mac_prepare(dmg: Path, app: Path, current: str | None = None, stage=None) -> Path:
    """dmg 를 붙여 안의 .app 을 app 옆의 임시 이름으로 ditto 복사하고 서명·식별자·버전을 확인한다. 준비된 임시 앱 경로."""
    current = current or app_version()
    mnt = Path(tempfile.mkdtemp(prefix="cmv-mnt-"))
    tmp = app.parent / f".{APP_ID}-update.app"
    attached = False
    try:
        if stage:
            stage("prepare")
        _run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mnt), str(dmg)], "dmg 열기")
        attached = True
        apps = [p for p in mnt.iterdir() if p.suffix == ".app" and p.is_dir() and not p.is_symlink()]
        if len(apps) != 1:
            raise UpdateError("apply", f"dmg 안에서 앱 하나를 찾지 못함({len(apps)}개)")
        shutil.rmtree(tmp, ignore_errors=True)
        _run(["ditto", str(apps[0]), str(tmp)], "앱 복사")
        if stage:
            stage("verify_sign")
        _run(["codesign", "--verify", "--deep", "--strict", str(tmp)], "코드서명 검증")
        new = plistlib.loads((tmp / "Contents" / "Info.plist").read_bytes())
        old = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        if new.get("CFBundleIdentifier") != old.get("CFBundleIdentifier"):
            raise UpdateError("apply", f"앱 식별자가 다름: {new.get('CFBundleIdentifier')}")
        if not is_newer(str(new.get("CFBundleShortVersionString", "")), current):
            raise UpdateError("apply", f"새 앱 버전({new.get('CFBundleShortVersionString')})이 현재({current})보다 높지 않음")
        return tmp
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    finally:
        if attached:
            subprocess.run(["hdiutil", "detach", str(mnt), "-force"], capture_output=True)
        shutil.rmtree(mnt, ignore_errors=True)


# 앱이 끝나길 기다렸다가 교체하는 스크립트. 인자: 앱 pid, 현재 앱, 새 앱, 백업 경로, 지울 파일(dmg)
SWAP_SCRIPT = r"""#!/bin/bash
PID="$1"; APP="$2"; NEW="$3"; BAK="$4"; DMG="$5"
OPEN="${CMV_OPEN:-open}"
log() { echo "$(date '+%F %T') $*"; }
log "교체 시작 pid=$PID app=$APP"
for _ in $(seq 1 150); do kill -0 "$PID" 2>/dev/null || break; sleep 0.2; done
if kill -0 "$PID" 2>/dev/null; then log "앱이 끝나지 않아 교체를 포기"; rm -rf "$NEW"; exit 1; fi
rm -rf "$BAK"
if ! mv "$APP" "$BAK"; then log "현재 앱을 옮기지 못함"; rm -rf "$NEW"; "$OPEN" "$APP"; exit 1; fi
if mv "$NEW" "$APP"; then
  xattr -cr "$APP" 2>/dev/null
  log "교체 완료, 다시 실행"
  rm -rf "$BAK" "$DMG"
else
  log "교체 실패, 원래 앱 복구"
  rm -rf "$APP"; mv "$BAK" "$APP"; rm -rf "$NEW"
fi
"$OPEN" "$APP"
rm -f "$0"
"""


def launch_swap(app: Path, new_app: Path, dmg: Path, pid: int | None = None) -> Path:
    """교체 스크립트를 앱과 분리해 실행한다(앱은 이 뒤에 곧 끝나야 한다). 스크립트 경로."""
    d = work_dir()
    d.mkdir(parents=True, exist_ok=True)
    script = d / "swap.sh"
    script.write_text(SWAP_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    bak = app.parent / f".{APP_ID}-old.app"
    logf = Path.home() / "Library" / "Logs" / f"{APP_ID}-update.log"
    logf.parent.mkdir(parents=True, exist_ok=True)
    out = open(logf, "a", encoding="utf-8")
    subprocess.Popen(["/bin/bash", str(script), str(pid or os.getpid()), str(app), str(new_app), str(bak), str(dmg)],
                     stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True, close_fds=True)
    return script


def launch_windows_installer(exe: Path) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(exe), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"], creationflags=flags, close_fds=True)


def prepare_install(path: Path, stage=None) -> Prepared:
    """내려받아 검증한 파일을 이 컴퓨터에서 어떻게 설치할지 정하고 준비한다(창 없이)."""
    if sys.platform == "darwin" and path.suffix == ".dmg":
        app = current_app_bundle()
        if app is None:
            return Prepared("mac_open", path, note="설치본이 아닌 곳에서 실행 중")
        if not os.access(app.parent, os.W_OK):
            return Prepared("mac_open", path, note="앱이 있는 폴더에 쓸 수 없음")
        return Prepared("mac_swap", path, mac_prepare(path, app, stage=stage), app)
    if sys.platform == "win32" and path.suffix.lower() == ".exe":
        return Prepared("win_installer", path)
    return Prepared("file", path, note="이 컴퓨터에서는 자동 교체를 지원하지 않음")


class InstallThread(QThread):
    """다운로드 -> 해시 확인 -> 교체 준비. 신호: progress(받은, 전체) / stage(이름) / ready(Prepared) / failed(kind, 메시지)"""
    progress = Signal(object, object)
    stage = Signal(str)
    ready = Signal(object)
    failed = Signal(str, str)

    def __init__(self, rel: Release, asset: Asset, parent=None):
        super().__init__(parent)
        self.rel, self.asset = rel, asset
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            path = fetch_verified(self.rel, self.asset, lambda a, b: self.progress.emit(a, b), lambda: self._cancel, self.stage.emit)
            self.ready.emit(prepare_install(path, self.stage.emit))
        except UpdateError as e:
            self.failed.emit(e.kind, str(e))
        except Exception as e:  # noqa: BLE001
            self.failed.emit("apply", str(e))
