"""1단계 최소 메인 창: Canvas + 임시 조작. 2단계 UI 작업에서 교체될 예정."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)

from ..canvas import LAYOUTS, MAX_SLOTS, Canvas
from ..media import classify, detect_sequence, natural_key, step_neighbor
from ..sync import SyncController

SEEK_SMALL = 5.0
SEEK_BIG = 60.0
SPEEDS = [0.1, 0.25, 0.5, 1, 2, 4, 8]


def fmt_time(t: float) -> str:
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m):02d}:{s:06.3f}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("OneView")
        self.resize(1280, 800)
        self.setAcceptDrops(True)

        self.canvas = Canvas()
        self.sync = SyncController(self.canvas, self)

        self.btn_play = QPushButton("재생")
        self.btn_play.setFixedWidth(64)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.lbl_time = QLabel("00:00.000 / 00:00.000")
        self.lbl_time.setMinimumWidth(190)
        self.combo = QComboBox()
        for key, name in LAYOUTS.items():
            self.combo.addItem(name, key)
        self.spin_fps = QDoubleSpinBox()
        self.spin_fps.setRange(1, 120)
        self.spin_fps.setValue(24)
        self.spin_fps.setPrefix("시퀀스 ")
        self.spin_fps.setSuffix(" fps")
        self.btn_open = QPushButton("열기")
        self.lbl_status = QLabel("파일을 끌어다 놓거나 [열기]를 누르세요")
        self.lbl_status.setStyleSheet("color:#aaa;padding:2px 6px")

        bar = QHBoxLayout()
        for w in (self.btn_open, self.btn_play, self.slider, self.lbl_time, self.combo, self.spin_fps):
            bar.addWidget(w)
        bar.setStretchFactor(self.slider, 1)
        root = QVBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.canvas, 1)
        root.addLayout(bar)
        root.addWidget(self.lbl_status)
        box = QWidget()
        box.setLayout(root)
        self.setCentralWidget(box)

        for w in (self.btn_open, self.btn_play, self.slider, self.combo, self.spin_fps):
            w.setFocusPolicy(Qt.NoFocus)
        self.canvas.setFocus()

        self.btn_play.clicked.connect(self.sync.toggle)
        self.btn_open.clicked.connect(self.open_dialog)
        self.combo.currentIndexChanged.connect(lambda _i: self.canvas.set_layout(self.combo.currentData()))
        self.canvas.layoutChanged.connect(self._layout_changed)
        self.canvas.doubleClicked.connect(self.toggle_fullscreen)
        self.canvas.pixelHovered.connect(self._pixel)
        self.canvas.viewChanged.connect(self._status)
        self.canvas.slotsChanged.connect(self._slots_changed)
        self.slider.sliderMoved.connect(self.sync.seek_frame)
        self.slider.sliderPressed.connect(lambda: self.sync.seek_frame(self.slider.value()))
        self.sync.changed.connect(self._tick)
        self._pix = None

    # ---- 열기 ----
    def open_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, "파일 열기")
        if files:
            self.open_paths(files)

    def open_paths(self, paths, first_slot: int = 0):
        items: list[Path] = []
        for p in map(Path, paths):
            if p.is_dir():
                items += sorted((e for e in p.iterdir() if e.is_file() and classify(e) != "unknown"),
                                key=lambda e: natural_key(e.name))
            else:
                items.append(p)
        items = items[: MAX_SLOTS - first_slot]
        for k, p in enumerate(items):
            src = detect_sequence(p) if classify(p) == "image" else None
            self.canvas.load(first_slot + k, src or p, self.spin_fps.value())
            self.sync.offsets[first_slot + k] = 0
        if items and self.canvas.layout in ("single", "overlay") and first_slot == 0 and len(items) > 1:
            self.canvas.set_layout("side" if len(items) == 2 else "quad")
        self.sync.pause()
        self.canvas.fit()

    # ---- 끌어다 놓기 ----
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not paths:
            return
        slot = 0
        if len(paths) == 1:
            pt = self.canvas.mapFrom(self, e.position().toPoint())
            hit = self.canvas._hit(QPointF(pt.x(), pt.y()) * self.canvas.devicePixelRatio())
            slot = hit[0] if hit else 0
        self.open_paths(paths, slot)
        e.acceptProposedAction()

    # ---- 표시 갱신 ----
    def _layout_changed(self, name):
        i = self.combo.findData(name)
        if i >= 0 and i != self.combo.currentIndex():
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(i)
            self.combo.blockSignals(False)
        self._status()

    def _slots_changed(self):
        for i, p in enumerate(self.canvas.players()):
            if p is not None:
                self.sync.apply_new_player(i)

    def _tick(self):
        self.btn_play.setText("정지" if self.sync.playing else "재생")
        n = self.sync.frame_count
        if self.slider.maximum() != max(0, n - 1):
            self.slider.setRange(0, max(0, n - 1))
        if not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(min(self.sync.frame, max(0, n - 1)))
            self.slider.blockSignals(False)
        self.lbl_time.setText(f"{fmt_time(self.sync.time)} / {fmt_time(self.sync.duration)}   {self.sync.frame + 1}/{n}")
        self._status()

    def _pixel(self, info):
        self._pix = info
        self._status()

    def _status(self):
        txt = f"확대 {self.canvas.zoom_percent:.0f}%  배속 {self.sync.speed:g}x  채널 {self.canvas.channel}"
        if self._pix:
            r, g, b, a = (round(c * 255) for c in self._pix["rgba"])
            txt += f"   슬롯{self._pix['slot'] + 1} ({self._pix['x']}, {self._pix['y']})  RGBA {r} {g} {b} {a}"
        self.lbl_status.setText(txt)

    # ---- 전체 화면 ----
    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    # ---- 단축키 ----
    def keyPressEvent(self, e):
        k, mod = e.key(), e.modifiers()
        shift = bool(mod & Qt.ShiftModifier)
        ctrl = bool(mod & (Qt.ControlModifier | Qt.MetaModifier))
        s, c = self.sync, self.canvas
        if ctrl and k == Qt.Key_O:
            return self.open_dialog()
        if k == Qt.Key_Space:
            s.toggle()
        elif k in (Qt.Key_Left, Qt.Key_Right):
            d = 1 if k == Qt.Key_Right else -1
            s.step(d) if not shift else s.seek_relative(d * SEEK_SMALL)
        elif k in (Qt.Key_Up, Qt.Key_Down):
            s.seek_relative((1 if k == Qt.Key_Up else -1) * SEEK_BIG)
        elif k == Qt.Key_Home:
            s.seek_time(0.0)
        elif k == Qt.Key_End:
            s.seek_time(max(0.0, s.duration - 1.0 / s.fps))
        elif k in (Qt.Key_BracketLeft, Qt.Key_BracketRight):
            i = min(range(len(SPEEDS)), key=lambda j: abs(SPEEDS[j] - s.speed))
            i = max(0, min(len(SPEEDS) - 1, i + (1 if k == Qt.Key_BracketRight else -1)))
            s.set_speed(SPEEDS[i])
        elif k == Qt.Key_Backspace:
            s.set_speed(1.0)
        elif k == Qt.Key_F:
            c.fit()
        elif k == Qt.Key_1:
            c.actual_size()
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            c.zoom_by(1.25)
        elif k == Qt.Key_Minus:
            c.zoom_by(1 / 1.25)
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            self.toggle_fullscreen()
        elif k == Qt.Key_Escape and self.isFullScreen():
            self.showNormal()
        elif k in (Qt.Key_PageUp, Qt.Key_PageDown):
            p = c.player(0)
            if p is not None and isinstance(p.source, Path):
                n = step_neighbor(p.source, 1 if k == Qt.Key_PageDown else -1)
                if n:
                    self.open_paths([n])
        elif k == Qt.Key_Tab:
            c.toggle_ab()
        elif k == Qt.Key_W:
            c.set_layout("wipe")
        elif k == Qt.Key_D:
            c.set_layout("diff")
        elif k == Qt.Key_G:
            c.set_layout("quad")
        elif k == Qt.Key_S:
            c.set_layout("side")
        elif k == Qt.Key_R:
            c.rotate(-1 if shift else 1)
        elif k == Qt.Key_H:
            c.flip_horizontal()
        elif k == Qt.Key_V:
            c.flip_vertical()
        elif k == Qt.Key_C:
            c.cycle_channel()
        elif k in (Qt.Key_Comma, Qt.Key_Period):
            s.nudge_offset(c.active_slot, -1 if k == Qt.Key_Comma else 1)
        elif k == Qt.Key_I:
            s.set_ab(s.time, s.ab[1])
        elif k == Qt.Key_O:
            s.set_ab(s.ab[0], s.time)
        elif k == Qt.Key_P:
            s.clear_ab()
        else:
            return super().keyPressEvent(e)
        self._status()

    def closeEvent(self, e):
        self.canvas.shutdown()
        super().closeEvent(e)
