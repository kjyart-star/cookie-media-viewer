"""시험마다 만든 창을 그 시험이 끝나면 없앤다.

남겨 두면 글꼴·스타일을 바꾸는 시험(fontvariants)과 창을 만드는 시험이 앞의 창까지 다시 칠해 갈수록 느려진다
(윈도우 CI 의 pytest 시간 대부분). 모듈 fixture 가 만든 창은 그보다 먼저 있었으므로 건드리지 않는다."""
import pytest
import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication


def _windows() -> list:
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return []
    from oneview.ui.browser import Browser
    from oneview.ui.main_window import MainWindow

    return [w for w in app.topLevelWidgets() if isinstance(w, (MainWindow, Browser))]


@pytest.fixture(autouse=True)
def _drop_windows_made_by_the_test():
    before = {shiboken6.getCppPointer(w)[0] for w in _windows()}
    yield
    made = [w for w in _windows() if shiboken6.getCppPointer(w)[0] not in before]
    if not made:
        return
    for w in made:
        if not shiboken6.isValid(w):
            continue
        if hasattr(w, "shutdown"):      # 따로 만든 Browser: 읽기 스레드를 끄고
            w.shutdown()
        w.close()
        w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()
