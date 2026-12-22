"""진입점: uv run python -m oneview [파일...]"""
import locale
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication


def make_app(argv=None) -> QApplication:
    fmt = QSurfaceFormat()
    fmt.setVersion(4, 1)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication(argv if argv is not None else sys.argv)
    locale.setlocale(locale.LC_NUMERIC, "C")
    return app


def main() -> int:
    app = make_app()
    from .ui.main_window import MainWindow

    win = MainWindow()
    win.show()
    paths = sys.argv[1:]
    if paths:
        QTimer.singleShot(0, lambda: win.open_paths(paths))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
