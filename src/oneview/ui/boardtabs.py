"""보드 탭: 한 창에 보드 여러 개. 탭마다 Board 하나(장면·실행 취소·파일·배율·선택·배경이 따로),
축소본 캐시·읽기 스레드·mpv 는 board.py 의 모듈 전역이라 모두 함께 쓴다."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget

from ..media import disp
from . import actions as AC
from .board import Board
from .browser import tab_close_button, tab_row


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return a == b


class BoardTabs(QWidget):
    openRequested = Signal(object)          # 아래 신호는 Board 의 것을 그대로 전달
    compareRequested = Signal(list)
    changed = Signal()                      # 지금 탭·제목·변경 표시가 바뀜
    message = Signal(str)
    topToggled = Signal(bool)

    def __init__(self, cfg=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._boards: list[Board] = []
        self._top = False
        row, self.tabbar, self.b_new = tab_row(self.new_tab)
        self.tabbar.currentChanged.connect(self._current_changed)
        self.tabbar.installEventFilter(self)        # 가운데 버튼 = 닫기
        self.stack = QStackedWidget()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(row)
        v.addWidget(self.stack, 1)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)    # Board 와 같은 이유(창 최소 폭을 키우지 않게)
        self.new_tab()
        self.retranslate()

    # ---- 조회 ----
    @property
    def current(self) -> Board:
        return self.stack.currentWidget()

    def boards(self) -> list[Board]:
        return list(self._boards)

    # ---- 탭 ----
    def new_tab(self) -> Board:
        """빈 보드를 새 탭으로. 지금 보드는 그대로라 묻지 않는다."""
        bg = str(self.cfg.value("board_bg", "dark")) if self.cfg is not None else "dark"   # Board() 가 설정을 dark 로 덮기 전에
        b = Board(self.cfg)
        b.set_bg(bg)
        b.set_top(self._top)
        b.openRequested.connect(self.openRequested)
        b.compareRequested.connect(self.compareRequested)
        b.message.connect(self.message)
        b.topToggled.connect(self.topToggled)
        b.newRequested.connect(self.new_tab)
        b.openFileRequested.connect(self.open_file)
        b.changed.connect(self._board_changed)
        self._boards.append(b)
        self.stack.addWidget(b)
        self.tabbar.blockSignals(True)
        i = self.tabbar.addTab("")
        close = tab_close_button(AC.tip("board_close_tab"), lambda b=b: self.close_tab(self._boards.index(b)))
        self.tabbar.setTabButton(i, QTabBar.RightSide, close)
        self.tabbar.blockSignals(False)
        self._tab_text(i)
        self.select(i)
        b.resize(self.stack.size())
        b.layout().activate()           # 화면에 나오기 전에 불러와도 저장된 보기 위치가 맞게
        return b

    def select(self, i: int):
        if not 0 <= i < len(self._boards):
            return
        self.tabbar.blockSignals(True)
        self.tabbar.setCurrentIndex(i)
        self.tabbar.blockSignals(False)
        self._current_changed(i)

    def _current_changed(self, i: int):
        if not 0 <= i < len(self._boards):
            return
        old = self.current
        b = self._boards[i]
        if old is not None and old is not b:
            old.close_popup()
        self.stack.setCurrentWidget(b)
        if self.isVisible():
            b.view.setFocus()
        self.changed.emit()

    def next_tab(self):
        self.select((self.tabbar.currentIndex() + 1) % len(self._boards))

    def prev_tab(self):
        self.select((self.tabbar.currentIndex() - 1) % len(self._boards))

    def close_tab(self, i: int | None = None) -> bool:
        """저장 안 된 변경이 있으면 묻는다. 마지막 탭을 닫으면 빈 보드 하나가 남는다."""
        i = self.tabbar.currentIndex() if i is None else i
        if not 0 <= i < len(self._boards):
            return False
        b = self._boards[i]
        if b.dirty:
            self.select(i)
            if not b.confirm_discard():
                return False
        if len(self._boards) == 1:
            self.new_tab()
        i = self._boards.index(b)
        was_current = b is self.current
        keys = {it.src.key for it in b.items()}
        b.release()
        self._boards.pop(i)
        self.tabbar.blockSignals(True)
        self.tabbar.removeTab(i)
        self.tabbar.blockSignals(False)
        self.stack.removeWidget(b)
        b.setParent(None)
        b.deleteLater()
        keys -= {it.src.key for o in self._boards for it in o.items()}
        self.current.cache.drop(keys)
        self.select(min(i, len(self._boards) - 1) if was_current else self._boards.index(self.current))
        return True

    # ---- 열기·닫기 ----
    def open_file(self, path) -> bool:
        """보드 파일 열기: 이미 열린 파일이면 그 탭, 지금 탭이 비어 있고 변경이 없으면 거기, 아니면 새 탭"""
        path = Path(path)
        for i, b in enumerate(self._boards):
            if b.path is not None and _same_file(b.path, path):
                self.select(i)
                return True
        prev = self.current
        if not prev.items() and not prev.dirty:
            return prev.load_from(path)
        b = self.new_tab()
        if b.load_from(path):
            return True
        self.close_tab(self._boards.index(b))
        self.select(self._boards.index(prev))
        return False

    def confirm_all(self) -> bool:
        """창을 닫기 전: 변경 있는 보드마다 차례로 묻는다. 하나라도 취소면 False"""
        for i, b in enumerate(self._boards):
            if b.dirty:
                self.select(i)
                if not b.confirm_discard():
                    return False
        return True

    def release(self):
        for b in self._boards:
            b.release()

    # ---- 표시 ----
    def _tab_text(self, i: int):
        b = self._boards[i]
        self.tabbar.setTabText(i, b.title().replace("&", "&&"))
        self.tabbar.setTabToolTip(i, disp(str(b.path)) if b.path else b.title())

    def _board_changed(self):
        b = self.sender()
        if b in self._boards:
            self._tab_text(self._boards.index(b))
        self.changed.emit()

    def set_top(self, on: bool):
        self._top = bool(on)
        for b in self._boards:
            b.set_top(on)

    def retranslate(self):
        self.b_new.setToolTip(AC.tip("board_new"))
        for btn in self.tabbar.findChildren(QToolButton, options=Qt.FindDirectChildrenOnly):   # 탭이 많을 때 나타나는 좌우 이동 단추
            if btn.objectName() != "tabclose":
                btn.setToolTip(AC.tip("board_prev_tab" if btn.objectName() == "ScrollLeftButton" else "board_next_tab"))
        for i, b in enumerate(self._boards):
            b.retranslate()
            self._tab_text(i)
            self.tabbar.tabButton(i, QTabBar.RightSide).setToolTip(AC.tip("board_close_tab"))

    def eventFilter(self, obj, ev):
        if obj is self.tabbar and ev.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease) and ev.button() == Qt.MiddleButton:
            if ev.type() == QEvent.MouseButtonRelease:
                self.close_tab(self.tabbar.tabAt(ev.position().toPoint()))
            return True
        return False
