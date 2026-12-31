"""진입점: uv run python -m oneview [파일...]"""
import locale
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QTimer, Signal
from PySide6.QtGui import QIcon, QSurfaceFormat
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_ID, __version__, app_version


class CookieApp(QApplication):
    fileOpened = Signal(str)  # macOS 파일 연결·Dock 으로 넘어온 경로

    def event(self, e):
        if e.type() == QEvent.FileOpen:
            path = e.file()
            if path:
                self.fileOpened.emit(path)
            return True
        if e.type() == QEvent.Quit:     # 종료(⌘Q·Dock): 모든 창의 보드를 먼저 묻고, 취소면 아무 창도 닫지 않는다
            from .ui import windows

            if not windows.confirm_all():
                e.ignore()
                return True
            from .ui import session

            with session.hold(), windows.no_ask():
                return super().event(e)
        return super().event(e)

    def eventFilter(self, obj, e):
        # 알림 창(QMessageBox)의 기본 「!」·「?」 그림 대신 앱(쿠키) 아이콘을 보여준다
        if e.type() == QEvent.Polish and isinstance(obj, QMessageBox) and not self.windowIcon().isNull():
            obj.setIconPixmap(self.windowIcon().pixmap(64, 64))
        return False


def make_app(argv=None) -> CookieApp:
    fmt = QSurfaceFormat()
    fmt.setVersion(4, 1)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    if sys.platform == "darwin":
        # 맥: 캔버스(QOpenGLWidget) 때문에 창 전체를 GL 로 합성하는데, 스왑 간격 1 이면 [NSOpenGLContext flushBuffer] 가
        # 화면 주기를 기다리며(NSWaitUntilHostTime) GUI 스레드를 막는다 — 재생 중 창 크기 조절 때 합성이 겹쳐 프레임이 밀린다.
        # 레이어 기반 GL 은 Core Animation 이 화면에 올리므로 0 이어도 찢어지지 않는다(scripts/resizeperf.py 로 잼).
        fmt.setSwapInterval(0)
    elif "--no-vsync" in sys.argv:   # 숨은 옵션: 윈도우 창 크기 조절 깜박임이 스왑 대기 때문인지 실제 GPU 에서 비교하는 용도
        fmt.setSwapInterval(0)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = CookieApp(argv if argv is not None else sys.argv)
    from . import testmode
    testmode.install(app)  # CMV_TEST_HIDE=1|screen 일 때만 동작(점검이 화면에 창을 띄우지 않게)
    app.setApplicationName(APP_ID)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(__version__)
    icon = Path(__file__).parent / "assets" / "app_icon.png"   # 창·작업 표시줄 아이콘(번들에서는 spec datas 로 같은 위치에 들어간다)
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    app.installEventFilter(app)
    locale.setlocale(locale.LC_NUMERIC, "C")
    return app


def _create_mutex():
    """(손잡이, 이미 다른 프로세스가 쥐고 있었는가). 윈도우가 아니면 (None, False)"""
    if sys.platform != "win32":
        return None, False
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    handle = k.CreateMutexW(None, False, "CookieMediaViewerMutex")
    return handle, ctypes.get_last_error() == 183       # ERROR_ALREADY_EXISTS


def _close_mutex(handle):
    import ctypes
    from ctypes import wintypes

    ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))


def _claim_instance(wait: float):
    """Inno Setup(AppMutex=CookieMediaViewerMutex)이 실행 중인 앱을 알아보게 이름 있는 뮤텍스를 쥔다.
    (손잡이, 첫 프로세스인가). 이미 있으면 wait 초까지 다시 본다: 업데이트 재시작 때 옛 프로세스가 막 끝나는 중일 수 있다."""
    end = time.monotonic() + wait
    while True:
        handle, exists = _create_mutex()
        if not exists or time.monotonic() >= end:
            return handle, not exists
        _close_mutex(handle)          # 쥐고 있으면 옛 프로세스가 끝나도 뮤텍스가 남는다
        time.sleep(0.1)


def _instance_wait(paths) -> float:
    """옛 프로세스를 기다릴 시간. 파일을 넘겨받아 켜진 때는 0(여는 속도가 먼저: 있으면 바로 두 번째),
    업데이트가 다시 켠 때(updater.UPDATE_MARK 표시)만 3초, 그 밖에는 1초."""
    if paths:
        return 0.0
    from .ui.settings import make_settings
    from .updater import UPDATE_MARK

    cfg = make_settings()
    if not cfg.contains(UPDATE_MARK):
        return 1.0
    try:
        fresh = time.time() - float(cfg.value(UPDATE_MARK)) < 600
    except (TypeError, ValueError):
        fresh = False
    cfg.remove(UPDATE_MARK)
    cfg.sync()
    return 3.0 if fresh else 1.0


def wire_open(app, win, paths, first: bool = True):
    """Finder「다음으로 열기」·Dock(fileOpened)·명령행 인자를 뷰어로 잇는다(모두 open_paths -> 열린 뒤 자동 재생).
    끝냈던 상태(ui/session)를 먼저 되살리고, 없고 인자도 없으면 마지막 폴더의 Finder 화면.
    first=False(윈도우: 이미 켜져 있는데 또 켰다): 되살리기도 상태 저장도 하지 않는다(첫 프로세스의 것)."""
    from .ui import session, windows

    t0 = time.monotonic()
    # 맥은 더블클릭으로 켜면 인자 대신 이 신호가 곧바로 온다
    app.fileOpened.connect(lambda p: session.open_external(windows.current(win), [p], time.monotonic() - t0 < 3.0))
    restored = first and session.restore(win, type(win), opening=bool(paths))
    if first:
        session.start()
    if paths:
        target = windows.current(win) if restored else win
        QTimer.singleShot(0, lambda: session.open_external(target, paths, restored))
    elif not restored:
        QTimer.singleShot(0, win.show_start)


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["--version"]:  # 숨은 옵션: Qt 를 띄우지 않고 버전만
        print(f"{APP_ID} {app_version()}")
        return 0
    if args[:1] == ["--lang"]:  # 숨은 옵션: 창 없이 언어 판정만(설정값·실제 언어·시스템 선호 언어 앞 3개)
        from .ui import i18n
        from .ui.settings import make_settings

        st = str(make_settings().value("lang", "auto"))
        print(f"setting={st} lang={i18n.set_language(st)} ui={','.join(i18n.ui_languages()[:3])}")
        return 0
    if args[:1] == ["--check-update"]:  # 숨은 옵션: Qt 없이 업데이트 확인 결과 한 줄만 출력(HTTPS·CA 확인용)
        from . import updater

        r = updater.check_for_update()
        print(f"{r.status} current={r.current} latest={r.release.version if r.release else None} error={r.error_kind}:{r.error}" if r.status == "error" else f"{r.status} current={r.current} latest={r.release.version if r.release else None}")
        return 0
    if args[:1] == ["--qa"]:  # 설치본 검수도 숨김 모드(사용자가 screen/0 을 명시했을 때만 예외)
        from . import testmode

        testmode.force_hide()
    paths = [a for a in args if not a.startswith("--")]
    # 손잡이는 프로세스가 끝날 때까지 유지
    _mutex, first = _claim_instance(0.0 if args[:1] == ["--qa"] else _instance_wait(paths))  # noqa: F841
    app = make_app()
    if args[:1] == ["--qa"]:  # 숨은 옵션: 설치본 검수 `--qa <미디어 폴더> <출력 폴더>` (src/oneview/qa.py). 사용자 설정·캐시는 건드리지 않는다
        from . import qa

        return qa.run_installed(app, args[1:])
    from . import migrate

    migrate.run()
    from .ui.main_window import MainWindow

    win = MainWindow()
    win.show()
    wire_open(app, win, paths, first)
    if "--update-now" in args:   # 숨은 옵션: 시험용. 새 버전이 있으면 묻지 않고 바로 내려받아 교체한다
        QTimer.singleShot(1500, lambda: win.updater.check(manual=False, auto_install=True))
    else:
        win.updater.start_auto()   # 켤 때마다·10분마다(설정에서 끔)
        from .ui.promo_remote import BannerUpdater

        BannerUpdater(win).start()  # 배너: 1시간마다(같은 설정으로 끔)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
