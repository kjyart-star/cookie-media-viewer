"""단축키 목록 창."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QDialog, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout

from . import theme

# (묶음, 키, 설명)
SHORTCUTS = [
    ("재생", "Space", "재생 / 정지"),
    ("재생", "← →", "한 프레임 이동"),
    ("재생", "Shift + ← →", "5초 이동"),
    ("재생", "↑ ↓", "1분 이동"),
    ("재생", "Home / End", "처음 / 끝"),
    ("재생", "J  K  L", "역재생 / 정지 / 재생 (J·L 반복 누르면 배속)"),
    ("재생", "[  ]", "배속 낮춤 / 높임"),
    ("재생", "Backspace", "배속 1x"),
    ("재생", "I  O  P", "A-B 구간 시작 / 끝 / 해제"),
    ("재생", "M", "음소거"),
    ("보기", "F", "화면 맞춤"),
    ("보기", "1", "100%"),
    ("보기", "+  -", "확대 / 축소"),
    ("보기", "R / Shift + R", "시계 / 반시계 90도 회전"),
    ("보기", "H  V", "좌우 / 상하 뒤집기"),
    ("보기", "C", "채널 순환 (RGB R G B A 휘도)"),
    ("보기", "Enter / 더블클릭", "전체 화면 (Esc 로 나감)"),
    ("보기", "Ctrl + B", "파일 목록 접기 / 펴기"),
    ("비교", "S", "좌우"),
    ("비교", "G", "2x2"),
    ("비교", "W", "와이프 (이미 와이프면 가로 / 세로 전환)"),
    ("비교", "D", "차이"),
    ("비교", "Tab", "겹치기에서 1 / 2 전환"),
    ("비교", "클릭", "슬롯 선택 (소리·오프셋 대상)"),
    ("비교", ",  .", "선택 슬롯 프레임 오프셋 -1 / +1"),
    ("파일", "Ctrl + O", "열기"),
    ("파일", "Ctrl + S", "스크린샷 저장 (현재 합성 화면 PNG)"),
    ("파일", "PageUp / PageDown", "이전 / 다음 파일 (선택 슬롯)"),
    ("파일", "끌어다 놓기", "슬롯 위에 놓으면 그 슬롯, 여러 개면 순서대로"),
]


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("단축키")
        self.resize(560, 780)
        t = QTableWidget(len(SHORTCUTS), 3)
        t.setHorizontalHeaderLabels(["", "키", "동작"])
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setFocusPolicy(Qt.NoFocus)
        t.setShowGrid(False)
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        t.setColumnWidth(0, 44)
        last = None
        for r, (g, k, d) in enumerate(SHORTCUTS):
            for c, txt in enumerate((g if g != last else "", k, d)):
                it = QTableWidgetItem(txt)
                if c == 0:
                    it.setForeground(QColor(theme.FG_DIM))
                if c == 1:
                    it.setForeground(QColor(theme.ACCENT))
                t.setItem(r, c, it)
            last = g
            t.setRowHeight(r, 24)
        v = QVBoxLayout(self)
        v.addWidget(t)
