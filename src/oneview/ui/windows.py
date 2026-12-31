"""한 프로세스의 뷰어 창 목록(「새 창」). 마지막에 활성화한 창이 목록 끝이다.
공유 자원(썸네일·보드 읽기 스레드)은 마지막 창이 닫힐 때만 끄고, 업데이트 확인은 창이 몇 개든 하나다."""
from __future__ import annotations

from contextlib import contextmanager

import shiboken6
from PySide6.QtCore import QPoint, Qt

OFFSET = 28             # 새 창을 어긋나게 놓는 간격(px)

_open: list = []
confirmed = False       # True 인 동안의 closeEvent 는 보드 저장을 다시 묻지 않는다


def all_windows() -> list:
    _open[:] = [w for w in _open if shiboken6.isValid(w)]
    return list(_open)


def add(w):
    _open.append(w)


def touch(w):
    if w in _open and _open[-1] is not w:
        _open.remove(w)
        _open.append(w)


def remove(w) -> bool:
    """닫히는 창을 뺀다. 남은 창이 없으면 True"""
    if w in _open:
        _open.remove(w)
    return not all_windows()


def current(fallback=None):
    """지금(마지막으로) 쓰던 창"""
    ws = all_windows()
    return ws[-1] if ws else fallback


@contextmanager
def no_ask():
    global confirmed
    old, confirmed = confirmed, True
    try:
        yield
    finally:
        confirmed = old


def confirm_all(then="quit") -> bool:
    """모든 창의 저장 안 된 보드를 차례로 묻는다. 하나라도 취소면 False.
    then: 파일 옮기기가 「끝난 뒤」를 고르면 이어서 할 일(MoveController.may_close)"""
    return (all(w.mover.may_close(then) for w in all_windows())      # 파일을 옮기는 중이면 먼저 묻는다
            and all(w.boards.confirm_all() for w in all_windows()))


def close_all():
    """(confirm_all 뒤에) 모든 창을 닫는다. 쓰던 창을 마지막에 닫아 그 창의 설정이 남는다"""
    from . import session

    with session.hold(), no_ask():      # 지금 열린 창 모두가 다음에 되살아난다
        for w in all_windows():
            w.close()


def quit_all():
    if confirm_all():
        close_all()


def open_new(src):
    """src 옆에 살짝 어긋난 새 창(첫 화면 = 썸네일)"""
    src._save_settings()        # 새 창이 지금 설정을 그대로 이어받는다
    w = type(src)()
    if src.compact.on:           # 작은 창이 아니라 켜기 전의 보통 창 크기(간략히 보기 위의 전체 화면도)
        g = src.compact.saved["geo"]
    elif src._fs_manual:
        g = src._fs_saved["geo"]
    else:
        g = src.normalGeometry() if src.isFullScreen() or src.isMaximized() else src.geometry()
    avail = src.screen().availableGeometry()
    p = g.topLeft() + QPoint(OFFSET, OFFSET)
    if p.x() + g.width() > avail.right() or p.y() + g.height() > avail.bottom():
        p = avail.topLeft() + QPoint(OFFSET, OFFSET)
    w.setWindowState(Qt.WindowNoState)
    w.resize(g.size())
    w.move(p)
    w.show()
    w.show_start()
    return w
