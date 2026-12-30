"""「기본 앱으로 등록…」 창(맥). 형식 전체의 기본 앱을 macOS 공개 API 로 바꾼다.

파일 하나에 「항상 이 앱으로 열기」를 정하면 그 파일에 com.apple.LaunchServices.OpenWith 가 붙고, 내려받은 파일의
격리 표시와 겹치면 열 때마다 경고가 뜬다. 형식 전체를 등록하면 파일마다 정할 필요가 없다. 파일의 표시나 보안 설정은 건드리지 않는다."""
from __future__ import annotations

import plistlib
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog,QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from . import actions as AC
from . import theme
from .. import macshell
from ..media import AUDIO_EXT, IMAGE_EXT, MODEL_EXT, VIDEO_EXT
from .i18n import tr

APP_ID = "com.appleseed.cookiemediaviewer"     # packaging/oneview.spec 의 bundle_identifier
CATEGORIES = (("video", VIDEO_EXT), ("image", IMAGE_EXT), ("audio", AUDIO_EXT), ("model", MODEL_EXT))
DEFAULT_OFF = frozenset(("ts", "mts", "blend"))     # TypeScript 문서·Blender 작업 파일: 직접 고를 때만
DECLINED = (("NSCocoaErrorDomain", 3072), ("NSOSStatusErrorDomain", -128))   # 사용자가 취소


@dataclass
class Format:
    category: str
    uti: str | None          # None = 시스템이 모르는 확장자
    exts: list[str]

    @property
    def preselected(self) -> bool:
        return self.category == "video" and self.uti is not None and not DEFAULT_OFF.intersection(self.exts)


def formats(api) -> list[Format]:
    """종류별 형식 목록. 같은 UTType 을 쓰는 확장자(jpg·jpeg)는 한 줄(확인 창도 한 번)."""
    out: list[Format] = []
    by_uti: dict[str, Format] = {}
    for category, exts in CATEGORIES:
        for ext in sorted(exts):
            uti = api.content_type(ext)
            if uti in by_uti:
                by_uti[uti].exts.append(ext)
                continue
            out.append(Format(category, uti, [ext]))
            if uti:
                by_uti[uti] = out[-1]
    return out


def bundle_state(executable: str | None = None, frozen: bool | None = None) -> tuple[str, str]:
    """(실행 중인 .app 경로, 등록할 수 없는 이유의 문구 키). 이유가 비어 있어야 등록할 수 있다."""
    executable = sys.executable if executable is None else executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    p = Path(executable)
    if not frozen or len(p.parents) < 3 or p.parents[2].suffix != ".app":
        return "", "defapp.why.dev"
    app = p.parents[2].as_posix()
    return app, "" if app.startswith("/Applications/") else "defapp.why.place"


def is_ours(app_path: str) -> bool:
    if not app_path:
        return False
    try:
        with open(Path(app_path) / "Contents" / "Info.plist", "rb") as f:
            return plistlib.load(f).get("CFBundleIdentifier") == APP_ID
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


class Registration:
    """고른 형식을 하나씩 차례로 등록한다. step() 을 주기적으로 불러 진행시키고, 끝나면 False 를 돌려준다.
    report(uti, 상태, 설명): 상태 = done | ours | declined | error | cancelled"""

    def __init__(self, api, app: str, utis, report):
        self.api, self.app, self.report = api, app, report
        self.todo = list(utis)
        self.current: str | None = None
        self._box: list = []

    @property
    def left(self) -> int:
        return len(self.todo) + (self.current is not None)

    def step(self) -> bool:
        if self.current is not None:
            if not self._box:
                return True             # 시스템 확인 창의 답을 기다리는 중
            err = self._box[0]
            uti, self.current = self.current, None
            if err is None:
                self.report(uti, "done", "")
            elif (err[0], err[1]) in DECLINED:
                self.report(uti, "declined", "")
            else:
                self.report(uti, "error", f"{err[2]} ({err[0]} {err[1]})")
        while self.todo:
            uti = self.todo.pop(0)
            try:
                if is_ours(self.api.default_app(uti)):
                    self.report(uti, "ours", "")
                    continue
                box = self._box = []    # 요청마다 새 상자: 늦게 온 답이 다음 형식의 답이 되지 않는다
                self.api.set_default_app(self.app, uti, box.append)
            except Exception as e:  # noqa: BLE001
                self.report(uti, "error", str(e))
                continue
            self.current = uti
            return True
        return False

    def cancel(self):
        """아직 요청하지 않은 것을 그만둔다(이미 뜬 확인 창은 거둘 수 없다)."""
        todo, self.todo = self.todo, []
        for uti in todo:
            self.report(uti, "cancelled", "")


class DefaultAppDialog(QDialog):
    def __init__(self, parent=None, api=macshell, state: tuple[str, str] | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(tr("defapp.title"))
        self.resize(640, 620)
        self.setStyleSheet(f"QPushButton:disabled {{ color: {theme.FG_OFF}; }}")
        self.api = api
        self.app, self.why = bundle_state() if state is None else state
        if not self.why and not api.can_set_default():
            self.why = "defapp.why.os"
        self.job: Registration | None = None
        self.counts: dict[str, int] = {}
        T = AC.plain_tip

        def label(key: str, name: str = "") -> QLabel:
            l = QLabel(tr(key))
            l.setWordWrap(True)
            if name:
                l.setObjectName(name)
            return l

        self.formats = formats(api)
        self.tree = t = QTreeWidget()
        t.setColumnCount(3)
        t.setHeaderLabels([tr("defapp.col.format"), tr("defapp.col.app"), tr("defapp.col.result")])
        t.header().setStretchLastSection(True)
        t.header().setSectionResizeMode(QHeaderView.Interactive)
        t.setColumnWidth(0, 250)
        t.setColumnWidth(1, 190)
        self.rows: dict[str, QTreeWidgetItem] = {}
        self.boxes: dict[str, QCheckBox] = {}       # 종류별 확인란(목록을 내리지 않아도 네 종류가 보이게 위에 둔다)
        self.groups: dict[str, list[QTreeWidgetItem]] = {}
        cats = QHBoxLayout()
        cats.setSpacing(24)     # 확인란이 옆 종류의 이름에 붙어 보이지 않게
        unknown: list[str] = []
        for category, _exts in CATEGORIES:
            name = tr(f"defapp.cat.{category}")
            box = self.boxes[category] = QCheckBox(name)
            box.setTristate(True)
            box.setToolTip(T(name, tr("defapp.cat.d")))
            box.clicked.connect(lambda _c=False, c=category: self.toggle_category(c))
            cats.addWidget(box)
            self.groups[category] = []
            top = QTreeWidgetItem([name])
            top.setFlags(Qt.ItemIsEnabled)
            t.addTopLevelItem(top)
            for f in (f for f in self.formats if f.category == category):
                names = ", ".join(f.exts)
                it = QTreeWidgetItem(top, [names])
                if f.uti is None:
                    it.setFlags(Qt.NoItemFlags)
                    it.setText(1, tr("defapp.unknown"))
                    it.setToolTip(0, T(names, tr("defapp.unknown.d")))
                    unknown.extend(f.exts)
                    continue
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if f.preselected else Qt.Unchecked)
                it.setData(0, Qt.UserRole, f.uti)
                it.setToolTip(0, T(names, f.uti))
                self.rows[f.uti] = it
                self.groups[category].append(it)
                self._show_app(f.uti)
            top.setExpanded(category == "video")
        cats.addStretch(1)

        self.status = label("defapp.note", "panelhead")
        self.b_register = QPushButton(tr("defapp.register"))
        self.b_register.setToolTip(T(tr("defapp.register"), tr("defapp.register.d")))
        self.b_stop = QPushButton(tr("defapp.stop"))
        self.b_stop.setToolTip(T(tr("defapp.stop"), tr("defapp.stop.d")))
        self.b_stop.setEnabled(False)
        self.b_close = QPushButton(tr("btn.close"))
        self.b_close.setToolTip(T(tr("btn.close"), tr("btn.close.d")))
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        for b in (self.b_register, self.b_stop, self.b_close):
            b.setAutoDefault(False)     # Enter 한 번에 등록이 시작되지 않게
            bottom.addWidget(b)
        v = QVBoxLayout(self)
        v.addWidget(label("defapp.intro"))
        v.addWidget(label("defapp.prompts"))
        if self.why:
            self.why_label = label(self.why)
            self.why_label.setStyleSheet("color: #e8a33d")
            v.addWidget(self.why_label)
        v.addLayout(cats)
        v.addWidget(t, 1)
        if unknown:
            l = QLabel(tr("defapp.skipped", exts=", ".join(unknown)))
            l.setWordWrap(True)
            l.setObjectName("panelhead")
            v.addWidget(l)
        v.addWidget(self.status)
        v.addLayout(bottom)

        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        t.itemChanged.connect(lambda *_: self._sync_buttons())
        self.b_register.clicked.connect(self.register)
        self.b_stop.clicked.connect(self.stop)
        self.b_close.clicked.connect(self.reject)
        self._sync_buttons()

    def selected(self) -> list[str]:
        return [u for u, it in self.rows.items() if it.checkState(0) == Qt.Checked]

    def _show_app(self, uti: str):
        it = self.rows[uti]
        path = self.api.default_app(uti)
        name = tr("defapp.this_app") if is_ours(path) else (Path(path).stem if path else tr("defapp.none"))
        it.setText(1, name)
        it.setToolTip(1, path or name)

    def toggle_category(self, category: str):
        """다 골라져 있으면 모두 빼고, 아니면 모두 고른다."""
        items = self.groups[category]
        state = Qt.Unchecked if all(it.checkState(0) == Qt.Checked for it in items) else Qt.Checked
        for it in items:
            it.setCheckState(0, state)
        self._sync_buttons()

    def _sync_buttons(self):
        for category, box in self.boxes.items():
            n = sum(it.checkState(0) == Qt.Checked for it in self.groups[category])
            box.setCheckState(Qt.Unchecked if not n else Qt.Checked if n == len(self.groups[category]) else Qt.PartiallyChecked)
            box.setEnabled(self.job is None)
        busy = self.job is not None
        self.b_register.setEnabled(not busy and not self.why and bool(self.selected()))
        self.b_stop.setEnabled(busy and bool(self.job.todo))

    def register(self):
        if self.job is not None or self.why or not self.selected():
            return
        for it in self.rows.values():
            it.setText(2, "")
        self.counts = dict.fromkeys(("done", "ours", "declined", "error", "cancelled"), 0)
        self.job = Registration(self.api, self.app, self.selected(), self._report)
        self.tree.setEnabled(False)
        self.timer.start()
        self.tick()

    def tick(self):
        job = self.job
        if job is None:
            return
        if job.step():
            self.status.setText(tr("defapp.running", n=job.left))
        else:
            self.job = None
            self.timer.stop()
            self.tree.setEnabled(True)
            self.status.setText(tr("defapp.summary", **self.counts))
        self._sync_buttons()

    def stop(self):
        if self.job is not None:
            self.job.cancel()
            self.tick()

    def _report(self, uti: str, state: str, detail: str):
        self.counts[state] += 1
        it = self.rows[uti]
        text = tr(f"defapp.state.{state}")
        it.setText(2, f"{text}: {detail}" if detail else text)
        it.setToolTip(2, it.text(2))
        if state in ("done", "declined", "error"):
            self._show_app(uti)
        top = it.parent()
        if state in ("declined", "error"):      # 접힌 종류에 있어도 보이게
            top.setExpanded(True)

    def done(self, result: int):
        """닫으면 남은 요청은 하지 않는다."""
        if self.job is not None:
            self.job.cancel()
            self.job = None
        self.timer.stop()
        super().done(result)
