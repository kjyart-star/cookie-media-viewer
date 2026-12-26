"""자동 업데이트 확인 주기: 1시간 타이머, 하루 1회·실패 시 재시도, 감상·모달 창 중에는 미루기(네트워크 없음)"""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QWidget

from oneview import updater
from oneview.ui import update_ui


@pytest.fixture
def ctl(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(update_ui, "log", lambda msg: None)
    win = QWidget()
    win.cfg = QSettings(str(tmp_path / "oneview.ini"), QSettings.IniFormat)
    win._fs_on = False
    c = update_ui.UpdateController(win)
    c.calls = []
    c.check = lambda manual=True, auto_install=False: c.calls.append(manual)
    yield c
    if getattr(c, "_timer", None):
        c._timer.stop()
    win.deleteLater()


def _finish(c, status, **kw):
    c._manual, c._auto_install = False, False
    c._checked(updater.CheckResult(status, "0.0.0", **kw))


def test_start_auto_runs_hourly_timer(ctl):
    ctl.start_auto()
    assert ctl._timer.isActive()
    assert ctl._timer.interval() == 3600 * 1000


def test_retries_after_error_then_once_a_day(ctl):
    ctl._periodic()
    assert ctl.calls == [False]
    _finish(ctl, "error", error_kind="network")
    ctl._periodic()
    assert ctl.calls == [False, False]
    _finish(ctl, "current")
    ctl._periodic()
    assert len(ctl.calls) == 2
    ctl.cfg.setValue("update_last", time.time() - update_ui.DAY)
    ctl._periodic()
    assert len(ctl.calls) == 3


def test_skips_while_fullscreen(ctl):
    ctl.win._fs_on = True
    ctl._periodic()
    assert ctl.calls == []


def test_skips_while_modal_window_open(ctl, monkeypatch):
    modal = QWidget()
    monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: modal))
    ctl._periodic()
    assert ctl.calls == []
