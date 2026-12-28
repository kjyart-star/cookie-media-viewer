"""보드 탭(ui/boardtabs.py)과 「새 창」(ui/windows.py). offscreen 에는 GL 이 없어 뷰어 캔버스는 보지 않는다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabBar

from oneview.ui import board as BD
from oneview.ui import i18n, thumbs, windows
from oneview.ui.actions import BY_ID, KM
from oneview.ui.main_window import MainWindow

SRC = Path(__file__).resolve().parent.parent / "src"


def _wait(cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def _png(path: Path, hue: int) -> Path:
    img = QImage(320, 200, QImage.Format_RGB32)
    img.fill(QColor.fromHsv(hue, 200, 200))
    img.save(str(path), "PNG")
    return path


@pytest.fixture
def env(tmp_path, monkeypatch, capfd):
    QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
        (tmp_path / k).mkdir()
    media = tmp_path / "media"
    media.mkdir()
    files = [_png(media / f"{n}.png", i * 90) for i, n in enumerate("abc")]
    w = MainWindow()
    w.set_language("ko")
    w.show()
    w.show_board()
    yield w, files, tmp_path
    for x in windows.all_windows():
        for b in x.boards.boards():
            b.ask_save = lambda: "discard"
    windows.close_all()
    for x in windows.all_windows():
        x.close()
    i18n.set_language("ko")
    QApplication.processEvents()
    err = capfd.readouterr().err
    assert "Traceback" not in err, err


def _ask(board, answer, log):
    board.ask_save = lambda: (log.append(board), answer)[1]


def _titles(w):
    t = w.boards.tabbar
    return [t.tabText(i) for i in range(t.count())]


def test_new_tab_keeps_state_apart_and_shares_cache(env):
    w, files, _ = env
    a = w.board
    a.add_paths(files[:2])
    a.view.set_zoom(0.5)
    a.clear_selection()
    a.set_bg("black")
    asked = []
    _ask(a, "cancel", asked)
    w.boards.b_new.click()
    b = w.board
    assert b is not a and not asked and len(w.boards.boards()) == 2
    assert b.cache is a.cache and b.loader is a.loader
    assert not b.items() and not b.dirty and b.undo.count() == 0 and b.path is None
    assert len(a.items()) == 2 and a.dirty and a.view.zoom == pytest.approx(0.5) and a.bg == "black"
    assert _titles(w) == [i18n.tr("board.untitled") + " *", i18n.tr("board.untitled")]
    b.add_paths(files[2:])
    b.select_all()
    b.set_bg("gray")
    assert len(a.items()) == 2 and not a.selected() and a.bg == "black" and b.undo.count() == 1
    w.boards.select(0)
    assert w.board is a and w.qact["board_bg_black"].isChecked()
    assert w.boards.tabbar.tabButton(1, QTabBar.RightSide).toolTip() and w.boards.b_new.toolTip()


def test_new_entry_points_and_shortcuts(env):
    w, _files, _ = env
    w.board.b_new_board.click()
    w.qact["board_new"].trigger()
    assert len(w.boards.boards()) == 3
    a = [x for x in w.board.build_menu(None).actions() if x.text() == BY_ID["board_new"].name]
    a[0].trigger()
    assert len(w.boards.boards()) == 4

    def press(aid):
        from PySide6.QtGui import QKeySequence
        QTest.keySequence(w.board.view, QKeySequence(KM.keys(aid)[0]))
        QApplication.processEvents()

    w.boards.select(0)
    press("board_next_tab")
    assert w.boards.tabbar.currentIndex() == 1
    press("board_prev_tab")
    press("board_prev_tab")
    assert w.boards.tabbar.currentIndex() == 3
    press("board_new")
    assert len(w.boards.boards()) == 5
    press("board_close_tab")
    assert len(w.boards.boards()) == 4


@pytest.mark.parametrize("answer,closed", [("cancel", False), ("discard", True), ("save", True)])
def test_close_tab_asks(env, answer, closed):
    w, files, tmp = env
    a = w.board
    a.path = tmp / "저장.cmvboard"
    a.add_paths(files[:1])
    w.boards.new_tab()
    asked = []
    _ask(a, answer, asked)
    assert w.boards.close_tab(0) is closed
    assert asked == [a] and len(w.boards.boards()) == (1 if closed else 2)
    assert a.path.exists() is (answer == "save")
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()


def test_close_last_tab_and_middle_click(env):
    w, files, _ = env
    a = w.board
    a.add_paths(files)
    _ask(a, "discard", [])
    w.boards.tabbar.tabButton(0, QTabBar.RightSide).click()
    assert len(w.boards.boards()) == 1 and w.board is not a and not w.board.items() and not w.board.dirty
    w.boards.new_tab()
    keep = w.board
    bar = w.boards.tabbar
    QTest.mouseClick(bar, Qt.MiddleButton, Qt.NoModifier, bar.tabRect(0).center())
    assert w.boards.boards() == [keep]


def test_closed_tab_ignores_late_loader_results(env):
    w, files, _ = env
    a = w.board
    a.add_paths(files)
    _ask(a, "discard", [])
    w.boards.close_tab(0)                      # 읽기가 끝나기 전에 닫는다
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert _wait(lambda: a_done(w.board))
    for _ in range(20):
        QApplication.processEvents()


def a_done(board):
    return board.loader.pending() == 0


def test_open_rules(env):
    w, files, tmp = env
    a = w.board
    a.add_paths(files[:1])
    a.view.set_zoom(0.7)
    a.view.centerOn(200, 100)
    centre = a.view.center_scene()
    one, two = tmp / "one.cmvboard", tmp / "two.cmvboard"
    assert a.save_to(one) and a.save_to(two)
    a.path = None
    w.boards.new_tab()
    empty = w.board
    w.open_board_file(one)                     # 빈 탭에 그대로
    assert w.board is empty and empty.path == one and len(w.boards.boards()) == 2
    empty.openFileRequested.emit(two)          # 차 있으면 새 탭, 보기 위치까지 복원
    assert len(w.boards.boards()) == 3 and w.board.path == two
    assert w.board.view.zoom == pytest.approx(0.7)
    assert (w.board.view.center_scene() - centre).manhattanLength() < 5
    w.open_board_file(one)                     # 열려 있으면 그 탭으로
    assert w.board is empty and len(w.boards.boards()) == 3
    bad = tmp / "bad.cmvboard"
    bad.write_text("{", encoding="utf-8")
    assert not w.boards.open_file(bad) and len(w.boards.boards()) == 3 and w.board is empty


def test_send_and_drop_go_to_current_tab(env):
    w, files, _ = env
    w.boards.new_tab()
    w.boards.select(0)
    w.show_browser(files[0].parent)
    w.send_to_board([BD.Entry(files[0], "image")])
    assert w.mode == "board" and [len(b.items()) for b in w.boards.boards()] == [1, 0]


def test_window_close_asks_every_dirty_board(env):
    w, files, _ = env
    a = w.board
    a.add_paths(files[:1])
    b = w.boards.new_tab()
    w.boards.new_tab()
    c = w.board
    c.add_paths(files[1:2])
    asked = []
    _ask(a, "discard", asked)
    _ask(c, "cancel", asked)
    w.close()
    assert w.isVisible() and asked == [a, c] and w.board is c and not b.dirty
    assert not windows.confirm_all()
    asked.clear()
    _ask(c, "discard", asked)
    w.close()
    assert not w.isVisible() and asked == [a, c]


def test_language_and_ontop_reach_every_board(env):
    w, _files, _ = env
    w.boards.new_tab()
    other = windows.open_new(w)
    w.set_language("en")
    for x in (w, other):
        for b in x.boards.boards():
            assert b.b_save.text() == i18n.tr("board.save")
        assert x.boards.tabbar.tabText(0) == "Untitled Board"
        assert x.menus["file"].actions()[0].text().startswith("New Window")
    assert "Close Board Tab" in w.boards.tabbar.tabButton(0, QTabBar.RightSide).toolTip()
    w.boards.set_top(True)
    assert all(b._top for b in w.boards.boards()) and w.boards.new_tab()._top


def test_new_window_is_independent(env):
    w, files, _ = env
    w.board.add_paths(files[:1])
    other = windows.open_new(w)
    assert other is not w and other.isVisible() and other.mode == "browser"
    assert other.pos() != w.pos() and other.updater is w.updater
    assert windows.current() is other and w.updater.win is other
    assert len(other.boards.boards()) == 1 and not other.board.items() and len(w.board.items()) == 1
    assert KM.keys("new_window") == ["Ctrl+Shift+N"]

    other.close()                              # 새 창을 닫아도 첫 창은 그대로
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert windows.all_windows() == [w] and w.updater.win is w
    w.show_browser(files[0].parent)
    mgr = thumbs.shared()
    assert not mgr._stop and w.browser.mgr is mgr
    assert _wait(lambda: len(mgr.mem) >= 3), "썸네일이 만들어지지 않음"
    w.send_to_board([BD.Entry(files[1], "image")])
    assert _wait(lambda: w.board.loading() == 0)


def test_closing_first_window_keeps_second(env):
    w, files, _ = env
    other = windows.open_new(w)
    w.close()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()
    other.show_browser(files[0].parent)
    assert not thumbs.shared()._stop and _wait(lambda: len(thumbs.shared().mem) >= 3)
    other.show_board()
    other.board.add_paths(files)
    assert _wait(lambda: other.board.loading() == 0)
    other.set_language("ja")
    KM.changed.emit()


def test_quit_asks_all_windows_before_closing_any(env):
    w, files, _ = env
    w.board.add_paths(files[:1])
    other = windows.open_new(w)
    other.show_board()
    other.board.add_paths(files[:1])
    asked = []
    _ask(w.board, "discard", asked)
    _ask(other.board, "cancel", asked)
    other.qact["quit"].trigger()
    assert w.isVisible() and other.isVisible() and len(asked) == 2
    asked.clear()
    _ask(other.board, "discard", asked)
    other.qact["quit"].trigger()
    assert not windows.all_windows() and len(asked) == 2


def test_no_traceback_on_close_and_exit(tmp_path):
    """변경이 남은 보드를 탭·창·프로세스 종료로 파괴해도 stderr 에 Traceback 이 없다"""
    img = _png(tmp_path / "x.png", 30)
    code = f"""
from oneview.__main__ import make_app
app = make_app([])
from oneview.ui.main_window import MainWindow
w = MainWindow(); w.show(); w.show_board()
w.board.add_paths([{str(img)!r}]); w.board.ask_save = lambda: "discard"; w.boards.close_tab(0)
app.processEvents()
w.board.add_paths([{str(img)!r}]); w.board.ask_save = lambda: "discard"
w.close(); app.processEvents()
x = MainWindow(); x.show_board(); x.board.add_paths([{str(img)!r}])   # 닫지 않고 종료
"""
    env = dict(os.environ, PYTHONPATH=str(SRC), CMV_TEST_HIDE="1", QT_QPA_PLATFORM="offscreen")
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        env[k] = str(tmp_path)
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "Traceback" not in r.stderr, r.stderr
