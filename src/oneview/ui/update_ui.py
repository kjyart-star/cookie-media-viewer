"""업데이트 화면: 켤 때마다·10분마다 자동 확인(지금 앱보다 새 버전을 알린 뒤에는 하루 쉼)·「업데이트 확인…」·새 버전 대화상자(릴리스 노트·지금/나중에/건너뛰기)·진행률.
네트워크·교체 로직은 oneview/updater.py. 설정 키: update_auto(기본 켜짐) / update_skip(건너뛴 버전) / update_last(새 버전을 마지막으로 알린 시각, 초) / update_told(그때 알린 버전)."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout,
)

from .. import app_version, updater
from . import windows
from .i18n import tr
from .settings import as_bool

DAY = 24 * 3600


def log(msg: str) -> None:
    try:
        with open(Path(tempfile.gettempdir()) / "CookieMediaViewer-update.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} {msg}\n")
    except OSError:
        pass


def mb(n) -> str:
    return f"{(n or 0) / 1048576:.1f} MB"


class UpdateDialog(QDialog):
    """새 버전 알림. choice: now | later | skip (닫으면 later). 「지금 업데이트」를 누르면 이 창이 진행률 창으로 바뀐다."""

    def __init__(self, win, res: updater.CheckResult, on_now=None):
        super().__init__(win)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setWindowTitle(tr("upd.title"))
        self.setMinimumWidth(480)
        self.choice = "later"
        self.thread = None
        self._on_now = on_now or (lambda: None)
        rel = res.release
        self.head = QLabel(tr("upd.available", new=rel.version, cur=res.current))
        self.head.setWordWrap(True)
        f = self.head.font()
        f.setBold(True)
        self.head.setFont(f)
        self.notes_label = QLabel(tr("upd.notes"))
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setPlainText(rel.notes.strip() or "-")
        self.notes.setMinimumHeight(150)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.status.hide()
        self.bar.hide()
        self.b_now = QPushButton(tr("upd.now"))
        self.b_later = QPushButton(tr("upd.later"))
        self.b_skip = QPushButton(tr("upd.skip"))
        self.b_cancel = QPushButton(tr("upd.cancel"))
        self.b_cancel.hide()
        self.b_now.setDefault(True)
        row = QHBoxLayout()
        row.addWidget(self.b_skip)
        row.addStretch(1)
        row.addWidget(self.b_later)
        row.addWidget(self.b_now)
        row.addWidget(self.b_cancel)
        v = QVBoxLayout(self)
        v.addWidget(self.head)
        v.addWidget(self.notes_label)
        v.addWidget(self.notes, 1)
        v.addWidget(self.status)
        v.addWidget(self.bar)
        v.addLayout(row)
        self.b_now.clicked.connect(self._now)
        self.b_later.clicked.connect(lambda: self._done("later"))
        self.b_skip.clicked.connect(lambda: self._done("skip"))
        self.b_cancel.clicked.connect(self._cancel)

    def _now(self):
        self.choice = "now"
        self._on_now()            # 창은 닫지 않고 진행 창으로 바뀐다

    def reject(self):
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()    # 받는 도중에 닫으면 취소(취소가 끝나면 창이 닫힌다)
            return
        super().reject()

    def _done(self, choice: str):
        self.choice = choice
        self.accept()

    def show_progress(self, thread):
        """알림 창을 진행 창으로 바꾼다(창은 열어 둔 채)"""
        self.thread = thread
        for w in (self.b_now, self.b_later, self.b_skip, self.notes_label, self.notes):
            w.hide()
        self.status.show()
        self.bar.show()
        self.b_cancel.show()
        self.b_cancel.setEnabled(True)
        self.status.setText(tr("upd.stage.sums"))
        self.adjustSize()

    def set_stage(self, name: str):
        self.status.setText(tr(f"upd.stage.{name}") if name != "download" else tr("upd.stage.download", got="0 MB", total=""))
        if name != "download":
            self.bar.setRange(0, 0)       # 진행 정도를 모르는 단계

    def set_progress(self, got, total):
        self.bar.setRange(0, 100)
        self.bar.setValue(int(got * 100 / total) if total else 0)
        self.status.setText(tr("upd.stage.download", got=mb(got), total=f"/ {mb(total)}" if total else ""))

    def show_error(self, text: str):
        self.bar.hide()
        self.status.setText(text)
        self.b_cancel.setText(tr("btn.close"))
        self.b_cancel.clicked.disconnect()
        self.b_cancel.clicked.connect(self.reject)
        self.b_cancel.setEnabled(True)

    def _cancel(self):
        if self.thread is not None:
            self.thread.cancel()
            self.b_cancel.setEnabled(False)
        else:
            self.reject()


class UpdateController(QObject):
    def __init__(self, win, parent=None):
        super().__init__(parent if parent is not None else win)
        self._win = win
        self.shared = parent is not None    # 창이 여럿이면 하나를 함께 쓴다
        self._busy = False
        self._check_thread = None
        self._install = None
        self._dlg = None

    @property
    def win(self):
        """알림을 띄울 창: 함께 쓸 때는 지금 쓰는 창"""
        return windows.current(self._win) if self.shared else self._win

    # ---- 설정 ----
    @property
    def cfg(self):
        return self.win.cfg

    def auto_enabled(self) -> bool:
        return as_bool(self.cfg.value("update_auto"), True)

    def set_auto(self, on: bool):
        self.cfg.setValue("update_auto", bool(on))

    # ---- 확인 ----
    def start_auto(self):
        """시작 직후 한 번, 그 뒤로 10분마다 본다(앱을 며칠 켜 두거나 첫 확인이 네트워크 오류로 실패해도 알림이 오게)"""
        QTimer.singleShot(8000, self.auto_check)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._periodic)
        self._timer.start(600 * 1000)      # GitHub 는 로그인 없는 요청을 주소마다 1시간 60번까지 받는다: 앱 하나가 6번

    def _periodic(self):
        compact = getattr(self.win, "compact", None)
        if not self.win._fs_on and not (compact and compact.on) and QApplication.activeModalWidget() is None:   # 감상·다른 창 작업 중에는 다음 번으로 미룬다
            self.auto_check()

    def auto_check(self):
        """켜져 있으면 확인. 단 알린 버전이 지금 앱보다 새것이면 하루 쉰다(「나중에」 를 고른 사람에게 10분마다 묻지 않게). 업데이트를 마친 앱은 바로 확인"""
        try:
            last = float(self.cfg.value("update_last", 0) or 0)
        except (TypeError, ValueError):
            last = 0.0
        rest = time.time() - last < DAY and updater.is_newer(str(self.cfg.value("update_told", "")), app_version())
        if self.auto_enabled() and not rest:
            self.check(manual=False)

    def check(self, manual: bool = True, auto_install: bool = False):
        if self._busy:
            return
        self._busy = True
        self._manual, self._auto_install = manual, auto_install
        t = updater.CheckThread(self)
        t.done.connect(self._checked)
        self._check_thread = t
        t.start()

    def _checked(self, res: updater.CheckResult):
        self._busy = False
        manual = self._manual
        log(f"check result {res.status} cur={res.current} new={res.release.version if res.release else '-'} err={res.error_kind}:{res.error}")
        if res.status == "newer":       # 알린 뒤에만 하루 쉰다. 「최신」 이었을 때 쉬면 그 사이 나온 새 버전을 하루 늦게 안다
            self.cfg.setValue("update_last", time.time())
            self.cfg.setValue("update_told", res.release.version)
        if res.status == "error":
            if manual:
                self._info(tr("upd.network") if res.error_kind == "network" else
                           tr("upd.unavailable") if res.error_kind == "unavailable" else tr("upd.bad"))
            return
        if res.status == "current":
            if manual:
                self._info(tr("upd.current", cur=res.current))
            return
        rel = res.release
        if not manual and not self._auto_install and str(self.cfg.value("update_skip", "")) == rel.version:
            return
        if res.asset is None:
            if manual:
                self._info(tr("upd.noasset"))
            return
        if self._auto_install:
            self._start_install(res, None)
            return
        dlg = UpdateDialog(self.win, res, on_now=lambda: self._start_install(res, dlg))
        self._dlg = dlg
        dlg.exec()
        if dlg.choice == "skip":
            self.cfg.setValue("update_skip", rel.version)
        self._dlg = None

    def _info(self, text: str):
        QMessageBox.information(self.win, tr("upd.title"), text)

    # ---- 설치 ----
    def _start_install(self, res: updater.CheckResult, dlg: UpdateDialog | None):
        t = updater.InstallThread(res.release, res.asset, self)
        self._install = t
        t.stage.connect(lambda s: (log(f"stage {s}"), dlg.set_stage(s) if dlg else None))
        t.progress.connect(lambda a, b: dlg.set_progress(a, b) if dlg else None)
        t.ready.connect(lambda p: self._ready(p, dlg))
        t.failed.connect(lambda kind, msg: self._failed(kind, msg, dlg))
        if dlg:
            dlg.show_progress(t)
        t.start()

    def _failed(self, kind: str, msg: str, dlg):
        log(f"failed {kind}: {msg}")
        if kind == "cancelled":
            if dlg:
                dlg.reject()
            return
        text = tr("upd.hash") if kind == "hash" else tr("upd.fail", err=msg)
        if dlg:
            dlg.show_error(text)
        else:
            self._info(text)

    def _ready(self, p: updater.Prepared, dlg):
        log(f"prepared {p.kind} {p.path}")
        if p.kind in ("mac_open", "file"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.path)))
            if dlg:
                dlg.accept()
            self._info(tr("upd.open_dmg") if p.kind == "mac_open" else tr("upd.open_file"))
            return
        # 교체 전에 모든 창의 보드 저장 확인. 취소면 업데이트하지 않는다. 파일을 옮기는 중이면 끝난 뒤 여기서 다시
        if not windows.confirm_all(then=lambda: self._ready(p, None)):
            log("apply cancelled: unsaved board or files moving")
            if dlg:
                dlg.accept()
            return
        try:
            if p.kind == "mac_swap":
                updater.launch_swap(p.app, p.new_app, p.path)
            else:
                updater.launch_windows_installer(p.path)
                self.win.cfg.setValue(updater.UPDATE_MARK, time.time())
                self.win.cfg.sync()
        except Exception as e:  # noqa: BLE001
            self._failed("apply", str(e), dlg)
            return
        log("swap launched, quitting")
        if dlg:
            dlg.accept()
        if windows.all_windows():
            windows.close_all()
        else:
            self.win.close()
        QTimer.singleShot(0, QApplication.quit)
