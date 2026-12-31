"""윈도우: 켜진 채 다시 켜면(파일 더블클릭) 두 번째 프로세스가 저장된 창들을 또 열지 않는지, 실제 두 프로세스로 점검한다.
사용: python scripts/wintwocheck.py   (임시 설정 폴더, 화면에 창을 띄우지 않는다. 실패하면 종료 코드 1)
맥에서도 돌릴 수 있다(이름 있는 뮤텍스 대신 파일 잠금으로 흉내 - 점검 코드 자체를 확인하는 용도)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def child(work: Path, name: str, extra: int, args: list[str]):
    """main() 을 그대로 켠다. 창 수를 적고 stop-이름 파일이 생기면 정상 종료"""
    sys.path.insert(0, str(HERE.parent / "src"))
    from PySide6.QtCore import QTimer

    from oneview import __main__ as M

    if sys.platform != "win32":
        import fcntl

        def create():
            f = open(work / "mutex", "a")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return f, True
            return f, False

        M._create_mutex, M._close_mutex = create, lambda f: f.close()
    claim = M._claim_instance

    def claiming(wait):
        (work / f"claim-{name}").touch()
        t0 = time.perf_counter()
        got = claim(wait)
        (work / f"waited-{name}").write_text(f"{time.perf_counter() - t0:.4f}")
        return got

    M._claim_instance = claiming
    run = M.CookieApp.exec

    def exec_(app):
        from oneview.ui import windows

        started = time.monotonic()
        state = {"opened": False}

        def tick():
            age = time.monotonic() - started
            if not state["opened"]:
                state["opened"] = True
                for _ in range(extra):
                    windows.open_new(windows.current())
            if age > 3 and not (work / f"report-{name}").exists():
                (work / f"report-{name}.tmp").write_text(json.dumps(len(windows.all_windows())))
                os.replace(work / f"report-{name}.tmp", work / f"report-{name}")
            if (work / f"stop-{name}").exists() or age > 90:
                timer.stop()
                app.quit()

        timer = QTimer()
        timer.timeout.connect(tick)
        timer.start(100)
        return run()

    M.CookieApp.exec = exec_
    sys.argv = [sys.argv[0], *args]
    sys.exit(M.main())


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="cmv-two-"))
    for d in ("cfg", "thumbs", "cache"):
        (work / d).mkdir()
    (work / "cfg" / "oneview.ini").write_text("[General]\nupdate_auto=false\n", encoding="utf-8")
    env = dict(os.environ, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1", PYTHONIOENCODING="utf-8",
               ONEVIEW_SETTINGS_DIR=str(work / "cfg"), ONEVIEW_THUMB_DIR=str(work / "thumbs"),
               ONEVIEW_CACHE_DIR=str(work / "cache"))
    media = work / "a file.txt"
    media.write_text("x")
    running = []

    def start(name, *args, extra=0):
        p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--child", str(work), name, str(extra), *args],
                             env=env, stdout=open(work / f"{name}.log", "w"), stderr=subprocess.STDOUT)
        running.append(p)
        return p

    def wait_for(path, p, sec=60):
        end = time.monotonic() + sec
        while not path.exists():
            if p.poll() is not None or time.monotonic() > end:
                raise SystemExit(f"FAIL: {path.name} 를 기다리다 끝남\n" + (work / f"{path.name.split('-')[-1]}.log").read_text(errors="replace")[-3000:])
            time.sleep(0.05)

    def windows_of(name, p):
        wait_for(work / f"report-{name}", p)
        return json.loads((work / f"report-{name}").read_text())

    def stop(name, p):
        (work / f"stop-{name}").touch()
        p.wait(30)

    failed = []

    def check(label, got, want):
        print(f"{'PASS' if got == want else 'FAIL'} {label}: 창 {got}개 (기대 {want})", flush=True)
        if got != want:
            failed.append(label)

    try:
        p = start("seed", extra=1)
        check("처음 켜서 새 창 하나 더", windows_of("seed", p), 2)
        stop("seed", p)
        a = start("first")
        check("다시 켜면 두 창이 되살아남", windows_of("first", a), 2)
        b = start("second", str(media))
        check("켜진 채 파일을 열며 또 켬: 창 하나만", windows_of("second", b), 1)
        waited = float((work / "waited-second").read_text())
        print(f"{'PASS' if waited < 0.1 else 'FAIL'} 파일 더블클릭: 뮤텍스에서 기다린 시간 {waited:.3f}초 (0.1초 아래)", flush=True)
        if waited >= 0.1:
            failed.append("wait")
        stop("second", b)
        stop("first", a)
        c = start("after")
        check("둘 다 끈 뒤: 처음 것의 상태 그대로", windows_of("after", c), 2)
        # 업데이트 재시작: 설치를 시작하며 표시를 남기고, 옛 것이 막 끝나는 중에 다시 켜진다
        from PySide6.QtCore import QSettings

        sys.path.insert(0, str(HERE.parent / "src"))
        from oneview.updater import UPDATE_MARK

        ini = QSettings(str(work / "cfg" / "oneview.ini"), QSettings.IniFormat)
        ini.setValue(UPDATE_MARK, time.time())
        ini.sync()
        d = start("restart")
        wait_for(work / "claim-restart", d)
        stop("after", c)
        check("끝나는 중인 옛 프로세스를 기다렸다가 되살림", windows_of("restart", d), 2)
        stop("restart", d)
    finally:
        for p in running:
            if p.poll() is None:
                p.kill()                           # 이 점검이 띄운 것만
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        child(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), sys.argv[5:])
    sys.exit(main())
