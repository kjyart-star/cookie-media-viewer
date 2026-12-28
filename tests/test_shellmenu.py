"""우클릭의 운영체제 항목: 메뉴 구성(가짜 호출, 모든 OS) + 윈도우의 실제 COM 호출(윈도우에서만) + 맥의 앱 목록(맥에서만).
어느 시험도 다른 앱을 실행하지 않는다."""
import ctypes
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from oneview import macshell, winshell
from oneview.media import Sequence
from oneview.ui import shellmenu as SM
from oneview.ui.i18n import tr

WIN = sys.platform.startswith("win")


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def fake(monkeypatch, app):
    calls = []
    monkeypatch.setattr(winshell, "handlers", lambda ext: calls.append(("list", ext)) or [winshell.Handler("c:\\a.exe", "A & B")])
    for name in ("open_with", "choose_app", "show_menu", "properties"):
        monkeypatch.setattr(winshell, name, lambda *a, _n=name: calls.append((_n, *a)) or True)
    monkeypatch.setattr(macshell, "apps_for", lambda p: calls.append(("list", p)) or [
        macshell.App("/x/P.app", "P", True), macshell.App("/x/Q.app", "Q")])
    monkeypatch.setattr(macshell, "open_with", lambda *a: calls.append(("open_with", *a)))
    return calls


_keep = []      # 창이 먼저 사라지면 메뉴도 사라진다


def build(monkeypatch, platform, paths, **kw):
    monkeypatch.setattr(SM, "PLATFORM", platform)
    w = QWidget()
    _keep.append(w)
    m = QMenu(w)
    SM.add_to(m, paths, w, **kw)
    return w, m


def texts(m):
    return [a.text() for a in m.actions() if not a.isSeparator()]


def test_windows_menu_items(fake, monkeypatch, tmp_path):
    w, m = build(monkeypatch, "win32", [tmp_path / "a.png"])
    assert texts(m) == [tr("shell.openwith"), tr("shell.more"), tr("shell.props")]
    assert all(a.toolTip() and a.toolTip() != a.text() for a in m.actions() if not a.isSeparator())
    assert not fake                                            # 펼치기 전에는 목록을 읽지 않는다
    sub = m.actions()[1].menu()
    sub.aboutToShow.emit()
    sub.aboutToShow.emit()
    assert [c[0] for c in fake] == ["list"]                    # 한 번만
    assert texts(sub) == ["A && B", tr("shell.choose")]


def test_windows_click_runs_after_menu_and_refreshes(fake, monkeypatch, tmp_path, app):
    done = []
    w, m = build(monkeypatch, "win32", [tmp_path / "a.png", tmp_path / "b.png"], after=lambda: done.append(1))
    next(a for a in m.actions() if a.text() == tr("shell.more")).trigger()
    assert not fake
    app.processEvents()
    assert fake[0][0] == "show_menu" and [p.name for p in fake[0][1]] == ["a.png", "b.png"] and done == [1]


def test_failure_gives_notice(fake, monkeypatch, tmp_path, app):
    notes = []

    def boom(*a):
        raise winshell.ShellError(-2147467259, "x")

    monkeypatch.setattr(winshell, "properties", boom)
    w, m = build(monkeypatch, "win32", [tmp_path / "a.png"], notice=notes.append)
    next(a for a in m.actions() if a.text() == tr("shell.props")).trigger()
    app.processEvents()
    assert notes == [tr("shell.fail")]


def test_long_sequence_only_open_with(fake, monkeypatch, tmp_path):
    w, m = build(monkeypatch, "win32", [tmp_path / f"s_{i:04d}.png" for i in range(SM.MENU_LIMIT + 1)])
    assert texts(m) == [tr("shell.openwith")]


def test_folder_and_other_os(fake, monkeypatch, tmp_path):
    assert texts(build(monkeypatch, "win32", [tmp_path], folder=True)[1]) == [tr("shell.more")]
    assert texts(build(monkeypatch, "darwin", [tmp_path], folder=True)[1]) == []
    assert texts(build(monkeypatch, "linux", [tmp_path / "a.png"])[1]) == []
    assert texts(build(monkeypatch, "darwin", [])[1]) == []


def test_mac_menu(fake, monkeypatch, tmp_path, app):
    w, m = build(monkeypatch, "darwin", [tmp_path / "a.png"])
    assert texts(m) == [tr("shell.openin")]
    sub = m.actions()[1].menu()
    sub.aboutToShow.emit()
    assert texts(sub) == [tr("shell.default", name="P"), "Q", tr("shell.other")]
    sub.actions()[1].trigger()
    app.processEvents()
    assert fake[-1] == ("open_with", "/x/Q.app", [tmp_path / "a.png"])


def test_sequence_passes_every_frame(tmp_path):
    for i in (1, 2, 4):
        (tmp_path / f"s_{i:04d}.png").touch()
    seq = Sequence(tmp_path, "s", "_", ".png", 4, [1, 2, 4])
    assert [p.name for p in SM._files(seq)] == ["s_0001.png", "s_0002.png", "s_0004.png"]


def test_mac_same_name_once():
    A = macshell.App
    got = macshell.tidy([A("/x/build/V.app", "V"), A("/Applications/V.app", "V"), A("/x/B.app", "B"), A("/x/P.app", "P", True)])
    assert [a.path for a in got] == ["/x/P.app", "/x/B.app", "/Applications/V.app"]


def test_invoke_struct_size():
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(winshell.CMINVOKECOMMANDINFOEX) == 104 and ctypes.sizeof(winshell.GUID) == 16


@pytest.mark.skipif(sys.platform != "darwin", reason="맥 NSWorkspace")
def test_mac_lists_apps(app, tmp_path):
    f = tmp_path / "한글 그림.png"
    img = QImage(8, 8, QImage.Format_RGB32)
    img.fill(0)
    assert img.save(str(f))
    apps = macshell.apps_for(f)
    assert apps and apps[0].default and all(a.title and a.path.endswith(".app") for a in apps)
    assert not SM._file_icon(apps[0].path).isNull()


# ---------- 윈도우: 실제 셸 호출(메뉴를 띄우거나 실행하지는 않는다) ----------
on_win = pytest.mark.skipif(not WIN, reason="윈도우 셸")


@pytest.fixture
def media(tmp_path, app):
    d = tmp_path / "한글 폴더 (1)"
    d.mkdir()
    img = QImage(16, 16, QImage.Format_RGB32)
    img.fill(0)
    out = [d / "결전 컷.png", d / "a b.png", d / "영상 1.mp4"]
    for p in out[:2]:
        assert img.save(str(p))
    out[2].write_bytes(b"\0" * 64)
    return out


@on_win
@pytest.mark.parametrize("ext", [".png", ".mp4"])
def test_win_handlers(app, ext):
    # 서버 판 러너에 「권장」 프로그램이 없으면 전체 목록으로라도 열거가 되는지 본다
    hs = winshell.handlers(ext) or winshell.handlers(ext, recommended=False)
    assert hs and all(h.name and h.title for h in hs)
    for h in hs[:5]:
        SM._win_icon(h)


@on_win
@pytest.mark.parametrize("pick", [[0], [2], [0, 1, 2]])
def test_win_context_menu(media, pick):
    with winshell.ShellMenu([media[i] for i in pick]) as m:
        assert m.items.count == len(pick) and m.count >= 1
    assert m.hmenu is None and m.cm is None and m.items is None


@on_win
def test_win_folder_menu_and_data_object(media):
    with winshell.ShellMenu([media[0].parent]) as m:
        assert m.count >= 1
    with winshell._ole(), winshell.Items(media) as items:
        data = items.ui_object(None, winshell.IID_IDataObject)
        assert data.ptr
        data.release()


@on_win
def test_win_submenu_messages(media):
    """숨은 소유 창이 WM_INITMENUPOPUP 을 확장 메뉴에 넘긴다"""
    a = winshell._api()
    with winshell.ShellMenu(media[:1]) as m:
        owner = winshell._make_owner(None)
        try:
            winshell._active = m
            subs = m.submenus()
            for pos, sub in subs:
                a.SendMessageW(owner, winshell.WM_INITMENUPOPUP, sub, pos)
            if subs:
                assert any(a.GetMenuItemCount(sub) >= 1 for _pos, sub in subs)
        finally:
            winshell._active = None
            a.DestroyWindow(owner)


@on_win
def test_win_repeat_release(media):
    for _ in range(50):
        with winshell.ShellMenu(media) as m:
            assert m.count >= 1
        winshell.handlers(".png")


@on_win
def test_win_missing_file_raises(tmp_path, app):
    with pytest.raises(winshell.ShellError):
        winshell.ShellMenu([tmp_path / "없다.png"]).__enter__()
