"""윈도우: 업데이트 설치 뒤 앱이 정확히 한 번 다시 켜지는지 실제 설치 파일·프로세스로 본다(CI 전용).

  uv run --no-project python scripts/winrelaunchcheck.py <설치돼 있을 옛 Setup> <새 Setup>

옛 Setup 을 임시 폴더에 설치하고, 새 Setup 을 옛 앱의 업데이트 인자로 돌린다. 이 컴퓨터의 CookieMediaViewer
프로세스를 끄고 설치·제거하므로 버리는 CI 러너에서만 돌린다(CI 환경변수가 없으면 거절).
"""
import csv
import ctypes
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from functools import partial
from pathlib import Path

EXE = "CookieMediaViewer.exe"
OLD_ARGS = ["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"]   # 0.2.20·0.2.21 의 updater 가 쓰는 인자
FAKE = "CookieMediaViewer-Setup-99.0.0.exe"
SETTLE = 20          # 초: 설치가 끝난 뒤 늦게 켜지는 두 번째 프로세스까지 기다린다

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)


def processes() -> dict[int, str]:
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace").stdout
    return {int(r[1]): r[0] for r in csv.reader(io.StringIO(out)) if len(r) > 1 and r[1].isdigit()}


def app_pids() -> set[int]:
    return {p for p, n in processes().items() if n.lower() == EXE.lower()}


def setup_pids() -> set[int]:
    return {p for p, n in processes().items() if n.startswith("CookieMediaViewer-Setup")}


def windows(pids) -> list[str]:
    """pids 의 보이는 최상위 창: 「제목 [클래스] 안의 글」"""
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def text(h):
        b = ctypes.create_unicode_buffer(512)
        u32.GetWindowTextW(h, b, 512)
        return b.value

    def cls(h):
        b = ctypes.create_unicode_buffer(128)
        u32.GetClassNameW(h, b, 128)
        return b.value

    def top(h, _):
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value in pids and u32.IsWindowVisible(h) and text(h):
            kids = []
            if cls(h) in ("#32770", "TMessageBox"):
                u32.EnumChildWindows(h, proc(lambda c, _l: kids.append(text(c)) or True), 0)
            found.append(f"{text(h)} [{cls(h)}] {' / '.join(k for k in kids if k)}".strip())
        return True

    u32.EnumWindows(proc(top), 0)
    return found


def wait(cond, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.5)
    return False


def kill_all():
    for pid in app_pids() | setup_pids():
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    wait(lambda: not (app_pids() | setup_pids()), 30)


class Env:
    def __init__(self, old: Path, new: Path, work: Path):
        self.old, self.new, self.work = old, new, work
        self.dir = work / "install"
        self.exe = self.dir / EXE
        self.n = 0
        for k in ("SETTINGS", "THUMB", "CACHE"):
            (work / k).mkdir()
            os.environ[f"ONEVIEW_{k}_DIR"] = str(work / k)
        os.environ.update(ONEVIEW_NOAUDIO="1", QT_OPENGL="software")

    def setup(self, setup: Path, args, timeout=240) -> int:
        self.n += 1
        log = self.work / f"setup-{self.n}.log"
        p = subprocess.Popen([str(setup), *args, f"/LOG={log}"])
        try:
            return p.wait(timeout)
        except subprocess.TimeoutExpired:
            return -999

    def log_tail(self):
        log = self.work / f"setup-{self.n}.log"
        if log.exists():
            print("\n".join(log.read_text(encoding="utf-8-sig", errors="replace").splitlines()[-25:]), flush=True)

    def fresh(self):
        kill_all()
        (self.work / "SETTINGS" / "oneview.ini").write_text("[General]\nupdate_auto=false\n", encoding="utf-8")
        code = self.setup(self.old, ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/DIR={self.dir}"])
        if code or not self.exe.exists():
            self.log_tail()
            raise SystemExit(f"옛 설치 실패 {code}")

    def start_app(self, *args) -> subprocess.Popen:
        p = subprocess.Popen([str(self.exe), *args])
        if not wait(lambda: windows({p.pid}), 60):
            raise SystemExit("앱 창이 뜨지 않음")
        time.sleep(3)
        return p


FAILED = []


def result(name: str, old_pids: set, want_new: int, note: str = ""):
    """SETTLE 뒤 새 프로세스 수(와 새 앱의 창 수)가 기대와 같은가"""
    time.sleep(SETTLE)
    new = app_pids() - old_pids
    wins = windows(new) if new else []
    stuck = windows(setup_pids())
    ok = len(new) == want_new and not stuck and len(wins) == want_new
    print(f"{'PASS' if ok else 'FAIL'} {name}: 새 앱 프로세스 {len(new)}개(기대 {want_new}), 창 {wins}"
          f"{f', 멈춘 설치 창 {stuck}' if stuck else ''}{f' / {note}' if note else ''}", flush=True)
    if not ok:
        FAILED.append(name)
    return ok


def real_path(env: Env):
    """설치된 옛 앱이 스스로 확인·내려받기·설치 실행·종료(--update-now)"""
    env.fresh()
    web = env.work / "web"
    web.mkdir(exist_ok=True)
    shutil.copyfile(env.new, web / FAKE)
    digest = hashlib.sha256((web / FAKE).read_bytes()).hexdigest()
    (web / "SHA256SUMS.txt").write_text(f"{digest}  {FAKE}\n", encoding="utf-8")
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(web))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    (web / "release.json").write_text(json.dumps({"tag_name": "v99.0.0", "body": "", "assets": [
        {"name": n, "browser_download_url": f"{base}/{n}"} for n in (FAKE, "SHA256SUMS.txt")]}), encoding="utf-8")
    applog = Path(tempfile.gettempdir()) / "CookieMediaViewer-update.log"
    applog.unlink(missing_ok=True)
    os.environ["CMV_UPDATE_URL"] = f"{base}/release.json"
    try:
        p = env.start_app("--update-now")
        quit_ok = wait(lambda: p.poll() is not None, 120)
        seen = wait(lambda: setup_pids(), 5)
        wait(lambda: not setup_pids() or windows(setup_pids()) and any("[#32770]" in w or "TMessageBox" in w for w in windows(setup_pids())), 180)
        result("실제 업데이트 경로", {p.pid}, 1, f"옛 앱 종료 {quit_ok}, Setup 관찰 {seen}")
    finally:
        os.environ.pop("CMV_UPDATE_URL")
        srv.shutdown()
        if applog.exists():
            print(applog.read_text(encoding="utf-8", errors="replace"), flush=True)


def closed_first(env: Env):
    env.fresh()
    code = env.setup(env.new, OLD_ARGS)
    result("옛 인자·앱이 먼저 끝남", set(), 1, f"설치 종료 코드 {code}")


def still_running(env: Env):
    """Setup 이 켜지는 동안 앱이 아직 살아 있고 몇 초 뒤에 창을 닫는다"""
    env.fresh()
    p = env.start_app()
    threading.Timer(8, lambda: subprocess.run(["taskkill", "/PID", str(p.pid)], capture_output=True)).start()
    code = env.setup(env.new, OLD_ARGS, 120)
    result("옛 인자·앱이 아직 켜져 있음", {p.pid}, 1, f"설치 종료 코드 {code}, 옛 앱 종료 {p.poll() is not None}")


def plain_silent(env: Env):
    env.fresh()
    code = env.setup(env.new, ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
    result("일반 조용한 설치(/VERYSILENT)", set(), 0, f"설치 종료 코드 {code}")


def never_closes(env: Env):
    """취소: 앱이 끝내 안 꺼진다. /SUPPRESSMSGBOXES 는 「앱 실행 중」 알림에서 취소를 누른 것과 같다"""
    env.fresh()
    p = env.start_app()
    code = env.setup(env.new, [*OLD_ARGS, "/SUPPRESSMSGBOXES"])
    result("취소(앱이 계속 켜져 있음)", {p.pid}, 0, f"설치 종료 코드 {code}, 옛 앱 살아 있음 {p.poll() is None}")
    env.log_tail()


def install_fails(env: Env):
    """실패: exe 를 다른 손이 잡고 있어 덮어쓸 수 없다"""
    env.fresh()
    k32.CreateFileW.restype = wintypes.HANDLE
    h = k32.CreateFileW(str(env.exe), 0x80000000, 1, None, 3, 0, None)     # 읽기 공유만: 실행은 되고 덮어쓰기는 안 됨
    try:
        # /CLOSEAPPLICATIONS 는 뺀다: 있으면 Restart Manager 가 파일을 잡은 이 점검 프로세스를 닫는다
        args = [a for a in OLD_ARGS if a != "/CLOSEAPPLICATIONS"]
        code = env.setup(env.new, [*args, "/NOCLOSEAPPLICATIONS", "/SUPPRESSMSGBOXES", "/NORESTART"])
        result("설치 실패(파일 잠김)", set(), 0, f"설치 종료 코드 {code}, exe 남음 {env.exe.exists()}")
        env.log_tail()
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))
    p = env.start_app()          # 실패한 뒤에도 남은 설치본이 켜지는가
    print(f"PASS 설치 실패 뒤 남은 앱 켜짐: {windows({p.pid})}", flush=True)


def main() -> int:
    if not os.environ.get("CI"):
        raise SystemExit("CI 러너에서만 돌린다")
    work = Path(tempfile.mkdtemp(prefix="cmv-relaunch-"))
    env = Env(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), work)
    try:
        for scenario in (real_path, closed_first, still_running, plain_silent, never_closes, install_fails):
            scenario(env)
    finally:
        kill_all()
        un = next(env.dir.glob("unins*.exe"), None)
        if un:
            subprocess.run([str(un), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=120)
    print(f"실패 {len(FAILED)}건: {FAILED}" if FAILED else "모두 통과", flush=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
