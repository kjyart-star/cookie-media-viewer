"""진입점: uv run python -m oneview [파일...]"""
import locale
import sys

from PySide6.QtCore import QEvent, QTimer, Signal
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication


class OneViewApp(QApplication):
    fileOpened = Signal(str)  # macOS 파일 연결·Dock 으로 넘어온 경로

    def event(self, e):
        if e.type() == QEvent.FileOpen:
            path = e.file()
            if path:
                self.fileOpened.emit(path)
            return True
        return super().event(e)


def make_app(argv=None) -> OneViewApp:
    fmt = QSurfaceFormat()
    fmt.setVersion(4, 1)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = OneViewApp(argv if argv is not None else sys.argv)
    app.setApplicationName("OneView")
    app.setOrganizationName("OneView")
    locale.setlocale(locale.LC_NUMERIC, "C")
    return app


def main() -> int:
    app = make_app()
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
