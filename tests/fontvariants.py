"""글꼴 변형: 윈도우처럼 글자 폭이 다른 환경을 맥에서도 흉내 낸다(크기 11~16pt, 넓은 글꼴, 앱 QSS 의 글자 크기)."""
from contextlib import contextmanager

from PySide6.QtGui import QFont

from oneview.ui import theme

VARIANTS = ["default", "11pt", "12pt", "13pt", "14pt", "15pt", "16pt", "wide12", "wide15", "qss", "qss14", "qss16",
            "fusion-11pt", "fusion-14pt", "windows-11pt", "windows-13pt", "windows-qss", "windows-wide14"]


@contextmanager
def font(app, name: str):
    """「스타일-글꼴」. 스타일(fusion·windows)은 맥 스타일과 단추 여백·칸 폭이 달라 윈도우 쪽에 가깝다."""
    old_font, old_qss, old_style = app.font(), app.styleSheet(), app.style().objectName()
    style, _, name = name.rpartition("-")
    f, qss = QFont(old_font), ""
    if name.endswith("pt"):
        f.setPointSize(int(name[:-2]))
    elif name.startswith("wide"):
        f = QFont("Verdana", int(name[4:]))
    elif name.startswith("qss"):
        qss = theme.QSS.replace("font-size: 12px", f"font-size: {name[3:] or 12}px")
    app.setStyleSheet("")
    if style:
        app.setStyle(style)
    app.setFont(f)
    app.setStyleSheet(qss)
    try:
        yield
    finally:
        app.setStyleSheet("")
        if style and old_style:
            app.setStyle(old_style)
        app.setFont(old_font)
        app.setStyleSheet(old_qss)
