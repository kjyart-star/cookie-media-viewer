"""화면 전체를 자홍색으로 덮는 바닥 창(진단용)"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

a = QApplication([])
w = QWidget(None, Qt.FramelessWindowHint)
w.setStyleSheet("background:#ff00ff")
w.setGeometry(a.primaryScreen().geometry())
w.show()
a.exec()
