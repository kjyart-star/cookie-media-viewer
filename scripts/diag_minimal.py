"""임시 진단: 앱 코드 없이 시그널을 가진 위젯 두 개. 인자: gl|plain"""
import faulthandler, sys
faulthandler.enable(all_threads=True)
from PySide6.QtCore import Signal
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QWidget
Base = QOpenGLWidget if sys.argv[1] == "gl" else QWidget
class W(Base):
    viewChanged = Signal(); layoutChanged = Signal(str); slotsChanged = Signal(); doubleClicked = Signal()
    pixelHovered = Signal(object); activeSlotChanged = Signal(int); slotPressed = Signal(int)
    _frame = Signal(); colorChanged = Signal()
app = QApplication([])
keep = []
for i in range(30):
    keep.append(W())
    keep[-1].viewChanged.connect(lambda: None)
print("@END", flush=True)
