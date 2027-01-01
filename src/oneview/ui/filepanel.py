"""뷰어 왼쪽 파일 패널 = 썸네일 브라우저의 축소판(`Browser(compact=True)`).

나열(스레드)·시퀀스 묶기(media.group_sequences)·썸네일 캐시·정렬·검색·우클릭 메뉴는 브라우저와 같은 코드를 쓰고,
패널만의 것(경로 조각·상위/뒤로/앞으로·즐겨찾기·보기 방식 3종·한 번 클릭 열기)은 Browser 의 compact 분기에 있다.
이 클래스는 메인 창이 쓰던 FilePanel 인터페이스(folder·entries·set_folder·index_of·mark_current·clear_list·thumbs_on …)를 유지하는 얇은 껍질이다."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .browser import Browser
from .entries import Entry

MIME = "application/x-oneview-entries"   # (예전 패널 끌기 형식. 지금은 브라우저의 ITEMS_MIME 을 쓴다)


class FilePanel(QWidget):
    openRequested = Signal(object)         # Entry — 파일 한 번 클릭
    compareRequested = Signal(list)        # [Entry]
    boardRequested = Signal(list)          # [Entry]
    slotOpenRequested = Signal(int, list)  # (슬롯 0~3, [Entry])
    userMoved = Signal(object)             # 패널에서 폴더를 옮겼다(set_folder 로 맞춘 것은 빼고)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setting = False
        self.setObjectName("panel")
        self.br = Browser(compact=True)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.br)
        self.setMinimumWidth(160)
        self.br.openRequested.connect(self.openRequested)
        self.br.compareRequested.connect(self.compareRequested)
        self.br.boardRequested.connect(self.boardRequested)
        self.br.slotOpenRequested.connect(self.slotOpenRequested)
        self.br.folderChanged.connect(lambda f: None if self._setting else self.userMoved.emit(f))

    # ---- 메인 창이 쓰는 인터페이스 ----
    @property
    def folder(self) -> Path | None:
        return self.br.folder

    @property
    def entries(self) -> list[Entry]:
        """지금 보이는 순서(정렬·검색 반영)의 파일·시퀀스"""
        return self.br.entries_in_order()

    @property
    def ready(self) -> bool:
        return self.br.folder is not None and not self.br._loading

    @property
    def head(self) -> QWidget:
        return self.br.crumbs

    @property
    def thumbs_on(self) -> bool:
        return self.br.mode != "list"

    def set_thumbs(self, on: bool):
        self.br.set_view_mode("small" if on else "list")

    def set_folder(self, folder, entries=None):
        """그 폴더로 이동(같은 폴더를 5초 안에 이미 나열했으면 다시 나열하지 않음). entries 는 호환용으로 무시."""
        self._setting = True
        try:
            self.br.show_folder(Path(folder))
        finally:
            self._setting = False

    def clear_list(self):
        self.br.clear_view()

    def index_of(self, source) -> int:
        return next((i for i, e in enumerate(self.entries) if e.matches(source)), -1)

    def mark_current(self, sources):
        self.br.mark_open(sources)

    def retranslate(self):
        self.br.retranslate()

    def load(self, cfg):
        self.br.load(cfg)

    def save(self, cfg):
        self.br.save(cfg)
