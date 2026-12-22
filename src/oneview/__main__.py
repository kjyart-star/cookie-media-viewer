"""진입점: uv run python -m oneview [파일...]"""
import locale
import sys

from PySide6.QtCore import QEvent, QTimer, Signal
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from . import APP_ID, __version__


class CookieApp(QApplication):
    fileOpened = Signal(str)  # macOS 파일 연결·Dock 으로 넘어온 경로

    def event(self, e):
        if e.type() == QEvent.FileOpen:
            path = e.file()
            if path:
                self.fileOpened.emit(path)
            return True
        return super().event(e)


def make_app(argv=None) -> CookieApp:
    fmt = QSurfaceFormat()
    fmt.setVersion(4, 1)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = CookieApp(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_ID)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(__version__)
    locale.setlocale(locale.LC_NUMERIC, "C")
    return app


def _hold_windows_mutex():
    """Inno Setup(AppMutex=CookieMediaViewerMutex)이 실행 중인 앱을 알아보게 이름 있는 뮤텍스를 쥔다."""
    if sys.platform == "win32":
        import ctypes

        return ctypes.windll.kernel32.CreateMutexW(None, False, "CookieMediaViewerMutex")


def main() -> int:
    _mutex = _hold_windows_mutex()  # noqa: F841  (프로세스가 끝날 때까지 유지)
    app = make_app()
    from . import migrate

    migrate.run()
    from .ui.main_window import MainWindow

    win = MainWindow()
    win.show()
    app.fileOpened.connect(lambda p: win.open_paths([p]))
    paths = sys.argv[1:]
    if paths:
        QTimer.singleShot(0, lambda: win.open_paths(paths))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
