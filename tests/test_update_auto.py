"""자동 업데이트 확인 주기: 10분 타이머, 새 버전을 알린 뒤에만 하루 쉼, 감상·모달 창 중에는 미루기(네트워크 없음)"""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QWidget

from oneview import app_version, updater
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


def test_start_auto_runs_ten_minute_timer(ctl):
    ctl.start_auto()
    assert ctl._timer.isActive()
    assert ctl._timer.interval() == 600 * 1000


def test_checks_again_until_newer_then_rests_a_day(ctl):
    ctl._periodic()
    assert ctl.calls == [False]
    _finish(ctl, "error", error_kind="network")
    ctl._periodic()
    assert ctl.calls == [False, False]
    _finish(ctl, "current")      # 「최신」 이었으면 다음 번에도 확인
    ctl._periodic()
    assert len(ctl.calls) == 3
    ctl.cfg.setValue("update_skip", "9.9.9")   # 창을 띄우지 않고 「알림」 처리만 지난다
    _finish(ctl, "newer", release=type("R", (), {"version": "9.9.9"})())
    ctl._periodic()
    assert len(ctl.calls) == 3
    ctl.cfg.setValue("update_last", time.time() - update_ui.DAY)
    ctl._periodic()
    assert len(ctl.calls) == 4


def test_skips_while_fullscreen(ctl):
    ctl.win._fs_on = True
    ctl._periodic()
    assert ctl.calls == []


def test_skips_while_modal_window_open(ctl, monkeypatch):
    modal = QWidget()
    monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: modal))
    ctl._periodic()
    assert ctl.calls == []


@pytest.mark.parametrize("told, checks", [
    (app_version(), True),      # 업데이트를 마친 뒤
    ("999.0.0", False),         # 더 새 버전을 알려 둔 상태 → 하루 쉼
    (None, True),
    ("깨진 값", True),
])
def test_rests_only_while_told_version_is_newer(ctl, told, checks):
    ctl.cfg.setValue("update_last", time.time())
    if told is not None:
        ctl.cfg.setValue("update_told", told)
    ctl.auto_check()
    assert ctl.calls == ([False] if checks else [])
