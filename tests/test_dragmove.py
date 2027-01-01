"""썸네일 화면의 끌어 옮기기(ui/movectl.py): 창에 실제 드래그·드롭 이벤트를 보내 격자·목록·탭·왼쪽 트리에 놓는다.
전부 임시 폴더의 가짜 파일. 휴지통은 가짜(임시 폴더로 옮김), 묻는 창은 바꿔 끼우거나 그 창의 단추를 누른다."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import hashlib
import shutil
import sys
import time
import unicodedata
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QTimer, QUrl, Qt
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox, QPushButton

from oneview import filemove as FM
from oneview.media import Sequence
from oneview.ui import fileops, i18n, movectl, places, thumbs, windows
from oneview.ui.actions import KM
from oneview.ui.main_window import MainWindow

MAC = sys.platform == "darwin"
COPY_MOD = Qt.AltModifier if MAC else Qt.ControlModifier
MOVE_MOD = Qt.ControlModifier if MAC else Qt.ShiftModifier


def _wait(cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def _png(path: Path, hue: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(96, 64, QImage.Format_RGB32)
    img.fill(QColor.fromHsv(hue % 360, 200, 200))
    img.save(str(path), "PNG")
    return path


def hashes(*roots) -> list[str]:
    return sorted(hashlib.sha256(Path(d, n).read_bytes()).hexdigest()
                  for r in roots for d, _dirs, names in os.walk(r) for n in names if n != ".DS_Store")


class Env:
    def __init__(self, w, media, trash, warned):
        self.w, self.media, self.trash, self.warned = w, media, trash, warned
        self.b = w.browser

    def settle(self):
        assert _wait(lambda: self.w.mover.job is None and not self.b._loading and not self.b._rt.isActive())
        QApplication.processEvents()

    def names(self):
        return [i.name for i in self.b.model.items]

    def row(self, name):
        return self.names().index(unicodedata.normalize("NFC", name))

    def rect(self, name):
        return self.b.view.visualRect(self.b.model.index(self.row(name)))

    def mime(self, *names):
        """앱이 실제로 끌 때 만드는 것 그대로"""
        return self.b.model.mimeData([self.b.model.index(self.row(n)) for n in names])

    def drag(self, widget, pos: QPoint, md, mods=Qt.NoModifier, actions=Qt.CopyAction, drop=True):
        """창(QWindow)에 들어와서·움직이고·놓는 이벤트를 보낸다. 끄는 중의 모습과 놓기 결과를 돌려준다"""
        h = self.w.windowHandle()
        p = widget.mapTo(self.w, pos)
        QApplication.sendEvent(h, QDragEnterEvent(p, actions, md, Qt.LeftButton, mods))
        mv = QDragMoveEvent(p, actions, md, Qt.LeftButton, mods)
        QApplication.sendEvent(h, mv)
        seen = dict(marked=self.w.mover.marked, badge=self.w.mover.badge.text() if self.w.mover.badge.isVisibleTo(self.w) else "",
                    accepted=mv.isAccepted(), action=mv.dropAction())
        if drop:
            d = QDropEvent(QPointF(p), actions, md, Qt.LeftButton, mods)
            QApplication.sendEvent(h, d)
            seen.update(dropped=d.isAccepted(), drop_action=d.dropAction())
        else:
            QApplication.sendEvent(h, QDragLeaveEvent())
        self.settle()
        return seen

    def onto(self, folder, *names, **kw):
        return self.drag(self.b.view.viewport(), self.rect(folder).center(), self.mime(*names), **kw)

    def go(self, folder):
        self.b.navigate(folder)
        self.settle()


@pytest.fixture
def env(tmp_path, monkeypatch, capfd):
    QApplication.instance() or QApplication([])
    for k in ("ONEVIEW_SETTINGS_DIR", "ONEVIEW_THUMB_DIR", "ONEVIEW_CACHE_DIR"):
        monkeypatch.setenv(k, str(tmp_path / k))
        (tmp_path / k).mkdir()
    media, trash = tmp_path / "media", tmp_path / "trash"
    (media / "ai").mkdir(parents=True)
    (media / "other").mkdir()
    trash.mkdir()
    for n, hue in (("a", 0), ("b", 60), ("c", 120)):
        _png(media / f"{n}.png", hue)
    for i in range(1, 4):
        _png(media / f"shot_{i:04d}.png", 180 + i * 20)
    warned = []

    def fake_trash(p):
        shutil.move(str(p), trash / f"{len(list(trash.iterdir()))}-{Path(p).name}")
        return True

    monkeypatch.setattr(fileops, "trash", fake_trash)
    monkeypatch.setattr(fileops, "warn", lambda _p, text: warned.append(text))
    monkeypatch.setattr(movectl, "ask_conflict", lambda *_a: pytest.fail("겹침이 없는데 물었다"))
    w = MainWindow()
    w.set_language("ko")
    w.resize(1300, 800)
    w.show()
    w.browser.prefs.set_group(media, True)
    w.show_browser(media)
    e = Env(w, media, trash, warned)
    e.settle()
    yield e
    for x in windows.all_windows():
        x.mover.job = None
    windows.close_all()
    i18n.set_language("ko")
    QApplication.processEvents()
    err = capfd.readouterr().err
    assert "Traceback" not in err, err


# ---------------- 격자·목록 ----------------
@pytest.mark.parametrize("view", ["grid", "table"])
def test_drop_on_folder_item_moves_and_highlights(env, view):
    env.b.set_view_kind(view, save=False)
    QApplication.processEvents()
    before = hashes(env.media)
    rect = env.rect("ai")
    seen = env.onto("ai", "a.png", "b.png")
    assert seen["marked"] == rect and "이동" in seen["badge"] and "ai" in seen["badge"] and seen["accepted"]
    assert seen["drop_action"] == Qt.CopyAction            # 보낸 쪽이 원본을 지우지 않게 항상 「복사」로 답한다
    assert sorted(os.listdir(env.media / "ai")) == ["a.png", "b.png"]
    assert "a.png" not in env.names() and hashes(env.media) == before
    assert env.w.st_msg.text().startswith("2개를 'ai' 로 옮김") and KM.key_text("file_undo") in env.w.st_msg.text()
    assert env.w.mover.marked is None and not env.w.mover.badge.isVisible()


def test_sequence_and_folder_move_together(env):
    before = hashes(env.media)
    seq = next(i.name for i in env.b.model.items if i.kind == "seq")
    env.onto("ai", seq, "other", "c.png")
    assert sorted(os.listdir(env.media / "ai")) == ["c.png", "other", "shot_0001.png", "shot_0002.png", "shot_0003.png"]
    assert hashes(env.media) == before and "3개를" in env.w.st_msg.text()


def test_no_mark_where_nothing_can_be_dropped(env):
    before = sorted(os.listdir(env.media))
    vp = env.b.view.viewport()
    for seen in (env.onto("ai", "ai"), env.onto("ai", "ai", "a.png"),            # 자기 자신
                 env.drag(vp, env.rect("b.png").center(), env.mime("a.png")),     # 파일 위
                 env.drag(vp, QPoint(vp.width() - 5, vp.height() - 5), env.mime("a.png")),   # 빈 곳
                 env.drag(vp, QPoint(vp.width() - 5, vp.height() - 5), env.mime("ai")),
                 env.drag(env.b.tabbar, env.b.tabbar.tabRect(0).center(), env.mime("a.png"))):     # 이미 있는 폴더
        assert seen["marked"] is None and not seen["badge"]
    assert sorted(os.listdir(env.media)) == before and env.w.mode == "browser" and not env.warned


@pytest.mark.parametrize("what", ["a.png", "other"])     # 파일 / 폴더(주소 없이 앱 안 형식만 담긴다)
def test_drag_that_starts_elsewhere_and_travels_to_a_folder(env, what):
    """빈 곳에서 들어와 폴더 위로 움직인 뒤 놓기: 표시는 폴더 위에서만"""
    h, vp = env.w.windowHandle(), env.b.view.viewport()
    md = env.mime(what)
    blank = vp.mapTo(env.w, QPoint(vp.width() - 5, vp.height() - 5))
    over = vp.mapTo(env.w, env.rect("ai").center())
    args = (Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(h, QDragEnterEvent(blank, *args))
    QApplication.sendEvent(h, QDragMoveEvent(blank, *args))
    assert env.w.mover.marked is None
    QApplication.sendEvent(h, QDragMoveEvent(over, *args))
    assert env.w.mover.marked == env.rect("ai")
    QApplication.sendEvent(h, QDragMoveEvent(blank, *args))
    assert env.w.mover.marked is None
    QApplication.sendEvent(h, QDragMoveEvent(over, *args))
    QApplication.sendEvent(h, QDropEvent(QPointF(over), *args))
    env.settle()
    assert (env.media / "ai" / what).exists() and not (env.media / what).exists()


@pytest.mark.parametrize("view", ["grid", "table"])
def test_a_small_wobble_does_not_start_a_drag(env, view, monkeypatch):
    env.b.set_view_kind(view, save=False)
    QApplication.processEvents()
    started = []
    monkeypatch.setattr(env.b.view, "startDrag", lambda _a: started.append(1))
    vp, at = env.b.view.viewport(), env.rect("a.png").center()

    def mouse(kind, pos, buttons):
        QApplication.sendEvent(vp, QMouseEvent(kind, QPointF(pos), QPointF(vp.mapToGlobal(pos)), Qt.LeftButton, buttons, Qt.NoModifier))

    mouse(QEvent.MouseButtonPress, at, Qt.LeftButton)
    mouse(QEvent.MouseMove, at + QPoint(QApplication.startDragDistance() - 3, 0), Qt.LeftButton)
    assert not started
    mouse(QEvent.MouseMove, at + QPoint(QApplication.startDragDistance() + 30, 30), Qt.LeftButton)
    assert started
    mouse(QEvent.MouseButtonRelease, at, Qt.NoButton)


def test_leave_removes_mark_and_moves_nothing(env):
    seen = env.onto("ai", "a.png", drop=False)
    assert seen["marked"] is not None and env.w.mover.marked is None and (env.media / "a.png").exists()


def test_modifiers_and_cursor_action(env):
    both = Qt.CopyAction | Qt.MoveAction
    seen = env.onto("ai", "a.png", mods=COPY_MOD, actions=both, drop=False)
    assert seen["action"] == Qt.CopyAction and "복사" in seen["badge"]
    seen = env.onto("ai", "a.png", mods=MOVE_MOD, actions=both, drop=False)
    assert seen["action"] == Qt.MoveAction and "이동" in seen["badge"]
    env.onto("ai", "a.png", mods=COPY_MOD)
    assert (env.media / "a.png").exists() and (env.media / "ai" / "a.png").exists()
    assert "복사함" in env.w.st_msg.text()


def test_drop_mode_rules():
    both, only = Qt.CopyAction | Qt.MoveAction, Qt.CopyAction
    for mac, copy, mv in ((True, Qt.AltModifier, Qt.ControlModifier), (False, Qt.ControlModifier, Qt.ShiftModifier)):
        assert movectl.drop_mode(Qt.NoModifier, both, False, mac) == FM.AUTO
        assert movectl.drop_mode(copy, both, False, mac) == FM.COPY
        assert movectl.drop_mode(mv, only, False, mac) == FM.MOVE
        assert movectl.drop_mode(Qt.NoModifier, only, True, mac) == FM.COPY     # 옮기기를 허락하지 않는 앱에서 온 파일
        assert movectl.drop_mode(mv, only, True, mac) == (FM.MOVE if mac else FM.COPY)


# ---------------- 탭·왼쪽 트리 ----------------
def test_drop_on_folder_tab(env):
    env.b.new_tab(env.media / "other")
    env.settle()
    env.b.prev_tab()
    env.settle()
    assert env.b.folder == env.media
    r = env.b.tabbar.tabRect(1)
    seen = env.drag(env.b.tabbar, r.center(), env.mime("a.png"))
    assert seen["marked"] == r and (env.media / "other" / "a.png").exists() and "a.png" not in env.names()
    env.b.next_tab()
    env.settle()
    assert "a.png" in env.names()            # 다른 탭이 들고 있던 옛 목록은 버린다


def _tree_row(env, folder: Path):
    side = env.b.sidebar
    places.add_favorite(env.w.cfg, folder)
    assert _wait(lambda: side.find_item(folder, "fav") is not None)
    ix = side.find_item(folder, "fav").index()
    side.tree.scrollTo(ix)
    QApplication.processEvents()
    return side.tree.viewport(), side.tree.visualRect(ix)


def test_drop_on_tree_folder(env):
    vp, r = _tree_row(env, env.media / "other")
    seen = env.drag(vp, r.center(), env.mime("a.png", "ai"))
    assert seen["marked"] is not None and "other" in seen["badge"]
    assert sorted(os.listdir(env.media / "other")) == ["a.png", "ai"]


def test_tree_between_favorites_still_adds_a_favorite(env):
    vp, r = _tree_row(env, env.media / "other")
    edge = QPoint(r.center().x(), r.top() + 1)
    seen = env.drag(vp, edge, env.mime("ai"), actions=Qt.CopyAction)
    assert seen["marked"] is None and (env.media / "ai").is_dir()                  # 옮기지 않고
    assert str(env.media / "ai") in places.favorites(env.w.cfg)                    # 즐겨찾기에 추가
    seen = env.drag(vp, edge, env.mime("a.png"))                                  # 파일은 「사이」가 없다: 폴더에 놓기
    assert (env.media / "other" / "a.png").exists()


def test_files_on_blank_sidebar_keep_the_old_behaviour(env, monkeypatch):
    opened = []
    monkeypatch.setattr(env.w, "open_paths", lambda paths, *a: opened.append(paths))
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(env.media / "a.png"))])
    vp = env.b.sidebar.tree.viewport()
    seen = env.drag(vp, QPoint(vp.width() // 2, vp.height() - 3), md)
    assert seen["marked"] is None and opened == [[str(env.media / "a.png")]]


# ---------------- 파인더·탐색기에서 ----------------
def _urls(*paths):
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    return md


def test_files_from_outside_onto_folder_and_blank(env, tmp_path, monkeypatch):
    out = tmp_path / "outside"
    f, d = _png(out / "x.png", 30), _png(out / "dir" / "y.png", 40).parent
    before = hashes(out)
    opened = []
    monkeypatch.setattr(env.w, "open_paths", lambda paths, *a: opened.append(paths))
    vp = env.b.view.viewport()
    seen = env.drag(vp, env.rect("ai").center(), _urls(f, d), actions=Qt.CopyAction | Qt.MoveAction)
    assert seen["marked"] is not None and seen["drop_action"] == Qt.CopyAction and not opened
    assert hashes(env.media / "ai") == before and not f.exists()
    g = _png(out / "z.png", 50)
    env.drag(vp, QPoint(vp.width() - 5, vp.height() - 5), _urls(g), actions=Qt.CopyAction | Qt.MoveAction)
    assert opened == [[str(g)]] and g.exists()           # 빈 곳은 전처럼 연다


# ---------------- 같은 이름 ----------------
def _press(label, apply_all=False, log=None):
    def go():
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            return QTimer.singleShot(20, go)
        if log is not None:
            log.append(box.text())
        if apply_all:
            box.findChild(QCheckBox).setChecked(True)
        next(b for b in box.buttons() if b.text().replace("&", "") == label).click()
    QTimer.singleShot(20, go)


@pytest.mark.parametrize("label", ["둘 다 유지", "건너뛰기", "취소"])
def test_same_name_dialog(env, monkeypatch, label):
    monkeypatch.undo()
    warned = env.warned
    monkeypatch.setattr(fileops, "warn", lambda _p, t: warned.append(t))
    for n, hue in (("a", 200), ("b", 220)):
        _png(env.media / "ai" / f"{n}.png", hue)
    before = hashes(env.media)
    asked = []
    _press(label, apply_all=label != "취소", log=asked)
    env.onto("ai", "a.png", "b.png", "c.png")
    assert _wait(lambda: asked) and len(asked) == 1
    env.settle()          # 묻는 창이 뜬 순간은 옮기기 도중이다(클릭 뒤에야 작업 스레드가 돈다): mover.job 이 끝날 때까지 기다린다
    assert hashes(env.media) == before
    got = sorted(os.listdir(env.media / "ai"))
    if label == "둘 다 유지":
        assert got == ["a 2.png", "a.png", "b 2.png", "b.png", "c.png"]
    elif label == "건너뛰기":
        assert got == ["a.png", "b.png", "c.png"] and (env.media / "a.png").exists()
    else:
        assert got == ["a.png", "b.png"] and (env.media / "c.png").exists()


# ---------------- 되돌리기 ----------------
def _undo_key(env):
    env.b.view.setFocus()
    QTest.keyClick(env.b.view, Qt.Key_Z, Qt.ControlModifier)
    env.settle()


def test_undo_key_takes_the_most_recent_first(env):
    before = sorted(os.listdir(env.media))
    env.onto("ai", "a.png")
    env.onto("other", "b.png")
    _undo_key(env)
    assert (env.media / "b.png").exists() and (env.media / "ai" / "a.png").exists()
    _undo_key(env)
    assert sorted(os.listdir(env.media)) == before and "되돌림" in env.w.st_msg.text()
    _undo_key(env)
    assert "없습니다" in env.w.st_msg.text()


def test_undo_orders_with_batch_rename(env):
    from oneview.ui import batchrename

    env.onto("ai", "a.png")
    assert batchrename.apply(env.w, [(env.media / "b.png", env.media / "renamed.png")])
    env.settle()
    env.w._rename_box.close()
    _undo_key(env)                                                   # 뒤에 한 이름 바꾸기부터
    assert (env.media / "b.png").exists() and (env.media / "ai" / "a.png").exists()
    _undo_key(env)
    assert (env.media / "a.png").exists()


def test_undo_of_a_copy_goes_to_trash(env):
    before = hashes(env.media)
    env.onto("ai", "a.png", mods=COPY_MOD)
    _undo_key(env)
    assert not list((env.media / "ai").iterdir()) and len(list(env.trash.iterdir())) == 1
    assert hashes(env.media) == before and hashes(env.trash)[0] in before


def test_undo_does_not_overwrite(env):
    env.onto("ai", "a.png")
    _png(env.media / "a.png", 300)
    before = hashes(env.media)
    _undo_key(env)
    assert hashes(env.media) == before and env.warned and "같은 이름" in env.warned[0]


# ---------------- 옮긴 뒤 따라가기 ----------------
def test_favorites_recent_and_thumbnails_follow(env):
    places.add_favorite(env.w.cfg, env.media / "other")
    env.w.cfg.setValue("recent", [str(env.media / "a.png")])
    a = env.media / "a.png"
    assert _wait(lambda: movectl._thumb_base(a).with_suffix(".jpg").is_file())
    env.onto("ai", "a.png", "other")
    assert str(env.media / "ai" / "other") in places.favorites(env.w.cfg)
    assert str(env.media / "other") not in places.recent_dirs(env.w.cfg)
    assert env.w.cfg.value("recent") in ([str(env.media / "ai" / "a.png")], str(env.media / "ai" / "a.png"))
    assert movectl._thumb_base(env.media / "ai" / "a.png").with_suffix(".jpg").is_file()     # 다시 만들지 않고 이어 쓴다


def test_current_folder_moved_from_outside_is_followed(env):
    env.go(env.media / "other")
    env.w.mover.start([[env.media / "other"]], env.media / "ai")
    env.settle()
    assert env.b.folder == env.media / "ai" / "other"


def test_board_items_follow(env):
    env.w.board.add_paths([env.media / "a.png"])
    assert _wait(lambda: len(env.w.board.items()) == 1)
    env.w.board.undo.setClean()
    env.onto("ai", "a.png")
    assert env.w.board.items()[0].src.path == env.media / "ai" / "a.png" and env.w.board.dirty


class _FakePlayer:
    def __init__(self, source):
        self.source, self.time_pos, self.fps, self.frame = source, 1.5, 24.0, 36


def test_open_viewer_slot_is_closed_moved_and_reopened(env, monkeypatch):
    """열어 둔 칸: 옮기기 전에 닫고(윈도우의 파일 잠김) 새 경로로 다시 연다. offscreen 에는 GL 이 없어 캔버스는 가짜"""
    c = env.w.canvas
    slots = {0: _FakePlayer(env.media / "a.png")}
    log = []
    monkeypatch.setattr(c, "player", lambda i: slots.get(i))
    monkeypatch.setattr(c, "players", lambda: [slots.get(i) for i in range(4)])
    monkeypatch.setattr(env.w, "clear_slot", lambda i: (log.append(("clear", (env.media / "a.png").exists())), slots.pop(i)))
    monkeypatch.setattr(c, "load", lambda i, src, fps: log.append(("load", i, src, fps)))
    monkeypatch.setattr(env.w, "_slots_changed", lambda: None)
    env.onto("ai", "a.png")
    assert log == [("clear", True), ("load", 0, env.media / "ai" / "a.png", 24.0)]


def test_file_held_open_still_moves_or_reports(env):
    before = hashes(env.media)
    with open(env.media / "a.png", "rb") as fh:
        env.onto("ai", "a.png")
        assert hashes(env.media) == before
        if os.name != "nt":
            assert (env.media / "ai" / "a.png").exists() and fh.read()
        else:
            assert (env.media / "ai" / "a.png").exists() or env.warned


# ---------------- 메뉴·진행·끄기 ----------------
def test_context_menu_move_to(env, monkeypatch):
    env.b.view.selectionModel().select(env.b.model.index(env.row("a.png")), env.b.view.selectionModel().SelectionFlag.ClearAndSelect)
    monkeypatch.setattr(movectl, "pick_folder", lambda *_a: env.media / "other")
    env.b.moveRequested.emit()
    env.settle()
    assert (env.media / "other" / "a.png").exists()


def test_failures_are_reported(env, monkeypatch):
    def no(_a, _b):
        raise PermissionError(13, "no")

    monkeypatch.setattr(FM, "exclusive_rename", no)
    before = hashes(env.media)
    env.onto("ai", "a.png")
    assert hashes(env.media) == before and env.warned and "a.png" in env.warned[0] and "권한" in env.warned[0]
    assert not env.w.mover.history


def _slow_copy(env, monkeypatch):
    big = env.media / "big.mp4"
    big.write_bytes(os.urandom(400_000))
    env.b.reload()
    env.settle()
    real = FM.Progress.check

    def slow(self):
        time.sleep(0.02)
        real(self)

    monkeypatch.setattr(FM, "CHUNK", 4000)
    monkeypatch.setattr(FM.Progress, "check", slow)
    env.w.mover.start([[big]], env.media / "ai", FM.COPY)
    return big


def test_progress_and_cancel(env, monkeypatch):
    big = _slow_copy(env, monkeypatch)
    m = env.w.mover
    assert _wait(lambda: m.job is not None and m.job.dialog is not None)
    assert "0 / 1" in m.job.dialog.labelText() and m.busy()
    assert not m.start([[env.media / "a.png"]], env.media / "ai")         # 옮기는 중에는 새로 시작하지 않는다
    m.job.dialog.findChild(QPushButton).click()           # 진행 창의 「취소」 단추
    env.settle()
    assert big.stat().st_size == 400_000 and not list((env.media / "ai").iterdir())
    assert "취소" in env.w.st_msg.text()


@pytest.mark.parametrize("choice", ["stay", "wait", "stop"])
def test_close_while_moving_asks(env, monkeypatch, choice):
    monkeypatch.setattr(movectl, "ask_quit", lambda _p: choice)
    big = _slow_copy(env, monkeypatch)
    w = env.w
    closed = w.close()
    if choice == "stay":
        assert not closed and w.mover.job is not None
        w.mover.job.prog.cancel.set()
        env.settle()
    elif choice == "wait":
        assert not closed
        assert _wait(lambda: w._closed, 20) and (env.media / "ai" / "big.mp4").stat().st_size == 400_000
    else:
        assert closed and w.mover.job is None and not list((env.media / "ai").iterdir())
    assert big.stat().st_size == 400_000
