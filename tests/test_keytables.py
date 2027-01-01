"""OS 별 기본 단축키 표: 표 항목이 실제 동작이고, 같은 문맥에서 키가 겹치지 않고, 시스템 예약 조합을 안 쓴다."""
import itertools
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace as NS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oneview.media import classify
from oneview.ui import actions as AC
from oneview.ui import i18n, keytables
from oneview.ui.actions import KM
from oneview.ui.entries import Entry
from oneview.ui.main_window import MainWindow

RESERVED_MAC = {"Ctrl+Q", "Ctrl+H", "Ctrl+M", "Ctrl+Tab", "Ctrl+Space", "Ctrl+Shift+3", "Ctrl+Shift+4", "Ctrl+Shift+5",
                "Ctrl+Alt+H"}
COMMON = {"Space", "Up", "Down", "Left", "Right", "Esc", "Return", "Enter", "Tab", "PgUp", "PgDown", "End", "Home",
          "Backspace", "Delete"}


# 영상·오디오에서는 ↑/↓ -/= 가 음량(영상 키가 먼저), 이미지·시퀀스에서는 파일 이동·축소/확대 — 의도된 겹침
VIDEO_OVERRIDES = {"=": {"vol_up", "zoom_in"}, "-": {"vol_down", "zoom_out"},
                   "Up": {"vol_up", "file_prev"}, "Down": {"vol_down", "file_next"}}


@pytest.mark.parametrize("os_name", ["win", "mac"])
@pytest.mark.parametrize("preset", AC.PRESETS)
def test_no_conflicts(os_name, preset):
    by_key: dict[str, list[AC.Action]] = {}
    for aid, a in AC.BY_ID.items():
        if a.cb is None or a.fixed:
            continue
        keys = [AC.canon(k) for k in AC.table_keys(os_name, aid, preset)]
        assert all(keys), (aid, keys)                       # 못 읽는 키 문자열이 없다
        assert len(keys) == len(set(keys)) and len([k for k in keys if k != "Enter"]) <= AC.MAX_KEYS, (aid, keys)   # Enter(숫자패드)는 Return 의 짝
        for k in keys:
            by_key.setdefault(k, []).append(a)
    bad = [(k, [a.id, y.id]) for k, lst in by_key.items()
           for a, y in itertools.combinations(lst, 2) if AC.conflicts_ctx(a.ctx, y.ctx)
           and not (k in VIDEO_OVERRIDES and {a.id, y.id} <= VIDEO_OVERRIDES[k])]
    assert not bad, bad


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_table_ids_exist(os_name):
    for table in keytables.TABLES[os_name]:
        for aid in table:
            assert aid in AC.BY_ID and AC.BY_ID[aid].cb is not None, aid


def test_mac_has_no_function_keys_and_no_reserved():
    keys = [AC.canon(k) for aid in keytables.MAC for k in AC.table_keys("mac", aid)]
    keys += [AC.canon(k) for aid in keytables.MAC_FRAME for k in AC.table_keys("mac", aid, "frame")]
    assert not [k for k in keys if k.split("+")[-1].startswith("F") and k.split("+")[-1][1:].isdigit()]
    assert not [k for k in keys if k in RESERVED_MAC]


def test_windows_potplayer_basics():
    t = lambda a: AC.table_keys("win", a)  # noqa: E731
    assert "F3" in t("open") and "Ctrl+O" in t("open")
    assert "F11" in t("fullscreen") and "Return" in t("fullscreen")
    assert t("screenshot") == ("Ctrl+S",) and t("frame_capture") == ("Ctrl+E",) and t("frame_copy") == ("Ctrl+C",)
    assert not any("Meta" in k for k in sum((AC.table_keys("win", a) for a in keytables.WIN), ()))


def test_mac_basics():
    t = lambda a: [AC.canon(k) for k in AC.table_keys("mac", a)]  # noqa: E731
    assert t("open") == ["Ctrl+O"] and t("settings") == ["Ctrl+,"] and t("screenshot") == ["Ctrl+Shift+S"]
    assert "Meta+Ctrl+F" in t("fullscreen") and "Return" in t("fullscreen")
    assert "Tab" in t("sidebar_toggle") and "Ctrl+Alt+S" in t("sidebar_toggle")


def test_plain_keys_same_on_both():
    """수식 키 없는 키(Space ↑↓←→ Esc Enter Tab)는 두 OS 에서 같은 동작에 붙는다"""
    for aid in ("play_pause", "file_prev", "file_next", "seek_f5", "seek_b5", "exit_fullscreen", "img_next", "mute"):
        w = {k for k in AC.table_keys("win", aid) if k in COMMON or len(k) == 1}
        m = {k for k in AC.table_keys("mac", aid) if k in COMMON or len(k) == 1}
        assert w == m, (aid, w, m)


def test_pretty_mac_symbols():
    assert AC.pretty("Meta+Ctrl+F", mac=True) == "⌃⌘F"
    assert AC.pretty("Ctrl+Alt+S", mac=True) == "⌥⌘S"
    assert AC.pretty("Ctrl+Shift+S", mac=False) == "Ctrl+Shift+S"


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_channel_and_seq_keys(os_name):
    """채널 한 글자 키(R G A, 파랑은 B 가 썸네일 전환이라 Shift+B)와 시퀀스 fps 키가 두 OS 표에 있고, 팟플레이어 키와 안 겹친다"""
    t = lambda a: [AC.canon(k) for k in AC.table_keys(os_name, a)]  # noqa: E731
    assert t("ch_r") == ["R"] and t("ch_g") == ["G"] and t("ch_a") == ["A"] and t("ch_b") == ["Shift+B"]
    assert t("browser_toggle") == ["B"]
    assert t("seq_fps_up") == ["Alt+Up"] and t("seq_fps_down") == ["Alt+Down"]
    pot = {"F", "D", "X", "C", "Z", "M", "J", "K", "L", "[", "]", "\\"}
    for a in ("ch_r", "ch_g", "ch_b", "ch_a"):
        assert not set(t(a)) & pot, a


# 썸네일 화면 키가 다른 문맥의 키와 겹치는 곳: 그 화면에서는 썸네일 키가 먼저라 의도된 것만 허용한다.
BROWSER_OVERRIDES = {("win", "F2"): {"open_folder", "browser_rename"},   # 썸네일 화면의 F2 = 이름 바꾸기(폴더 열기는 이 화면에서 메뉴·버튼으로)
                     ("win", "Ctrl+Z"): {"flip_h", "file_undo"}}        # 썸네일 화면의 Ctrl+Z = 옮기기 되돌리기(뒤집기는 뷰어에서만)


@pytest.mark.parametrize("os_name", ["win", "mac"])
@pytest.mark.parametrize("preset", AC.PRESETS)
def test_browser_keys_do_not_shadow_other_keys(os_name, preset):
    by_key: dict[str, list[AC.Action]] = {}
    for aid, a in AC.BY_ID.items():
        if a.cb is None or a.fixed:
            continue
        for k in AC.table_keys(os_name, aid, preset):
            by_key.setdefault(AC.canon(k), []).append(a)
    seen = {}
    for k, lst in by_key.items():
        if any(a.ctx == AC.BROWSER for a in lst):
            # 같은 키를 쓰는 보드 동작은 다른 화면이라 겹치지 않는다. 그 밖의 겹침은 허용 목록에 있어야 한다.
            others = {a.id for a in lst if a.ctx not in (AC.BOARD,)}
            if len(others) > 1:
                seen[(os_name, k)] = others
    assert all(BROWSER_OVERRIDES.get(key) == ids for key, ids in seen.items()), seen

def _look(km):
    def f(key, mods, kind):
        a = km.lookup(AC.event_strings(key, mods), kind == "image", sound=kind in ("video", "audio"))
        return a.id if a else None
    return f


@pytest.mark.parametrize("os_name", ["win", "mac"])
@pytest.mark.parametrize("preset", AC.PRESETS)
@pytest.mark.parametrize("kind", ["video", "audio", "image", "sequence"])
def test_arrows_and_minus_equal_by_kind(os_name, preset, kind, monkeypatch):
    """↑/↓ = 영상·소리는 음량, 이미지·시퀀스는 이전/다음 파일. PgUp/PgDn 은 언제나 파일. - = + 키패드 = 영상·소리는 음량, 이미지·시퀀스는 축소/확대. Ctrl(⌘)+-/= 는 언제나 축소/확대"""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    monkeypatch.setattr(AC, "IS_MAC", os_name == "mac")
    km = AC.KeyMap()
    km.set_preset(preset)
    look = _look(km)
    none, shift, pad, ctrl = Qt.NoModifier, Qt.ShiftModifier, Qt.KeypadModifier, Qt.ControlModifier
    sound = kind in ("video", "audio")
    up, down = ("vol_up", "vol_down") if sound else ("zoom_in", "zoom_out")
    arrows = ("vol_up", "vol_down") if sound else ("file_prev", "file_next")
    assert (look(Qt.Key_Up, none, kind), look(Qt.Key_Down, none, kind)) == arrows
    assert look(Qt.Key_Up, pad, kind) == arrows[0]                         # 맥 방향키에는 키패드 표시가 붙는다
    assert look(Qt.Key_PageUp, none, kind) == "file_prev" and look(Qt.Key_PageDown, none, kind) == "file_next"
    for key, mods in ((Qt.Key_Equal, none), (Qt.Key_Plus, shift), (Qt.Key_Plus, pad), (Qt.Key_Plus, none)):
        assert look(key, mods, kind) == up, (key, mods)
    assert look(Qt.Key_Minus, none, kind) == down and look(Qt.Key_Minus, pad, kind) == down
    for key, mods in ((Qt.Key_Equal, ctrl), (Qt.Key_Plus, ctrl | shift), (Qt.Key_Plus, ctrl | pad)):
        assert look(key, mods, kind) == "zoom_in", (key, mods)
    assert look(Qt.Key_Minus, ctrl, kind) == "zoom_out" and look(Qt.Key_Minus, ctrl | pad, kind) == "zoom_out"
    if sound:
        assert look(Qt.Key_Up, shift, kind) == "vol_up" and look(Qt.Key_Down, shift, kind) == "vol_down"


@pytest.mark.parametrize("os_name", ["win", "mac"])
@pytest.mark.parametrize("preset", AC.PRESETS)
def test_default_layering_is_not_a_conflict(os_name, preset, monkeypatch):
    """기본 키를 그대로 다시 넣어도 충돌 창이 뜨지 않는다. 남의 동작에 주면 알려 준다."""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    km = AC.KeyMap()
    km.set_preset(preset)
    for aid in ("vol_up", "vol_down", "zoom_in", "zoom_out", "file_prev", "file_next"):
        for k in km.keys(aid):
            assert km.conflicts(aid, k) == [], (aid, k)
    assert set(km.conflicts("mute", "=")) == {"vol_up", "zoom_in"}
    assert set(km.conflicts("mute", "Up")) == {"vol_up", "file_prev"}
    # 대표 키(풍선): 음량은 ↑/↓, 파일은 PageUp/PageDown
    assert [km.first_key(a) for a in ("vol_up", "vol_down", "file_prev", "file_next")] == ["↑", "↓", "PageUp", "PageDown"]


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_user_key_beats_new_default(os_name, monkeypatch, tmp_path):
    """저장은 바꾼 동작만. 안 바꾼 동작은 새 기본값을 따르되, 사용자가 다른 동작에 준 키는 가져가지 않는다."""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    cfg = QSettings(str(tmp_path / "k.ini"), QSettings.IniFormat)
    old = AC.KeyMap()
    old.set_keys("mute", ["-"])                                  # 업데이트 전에 - 를 음소거로 써 온 사용자
    old.set_keys("vol_up", old.keys("vol_up"))                   # 창에서 건드리기만 한 동작은 저장되지 않는다
    old.save(cfg)
    assert json.loads(cfg.value("keymap"))["over"]["potplayer"] == {"mute": ["-"]}
    km = AC.KeyMap()
    km.load(cfg)
    assert km.lookup(["-"], False, sound=True).id == "mute"
    assert km.keys("vol_down") == ["Down", "Shift+Down"] and km.keys("vol_up") == ["Up", "Shift+Up", "="]
    assert km.keys("file_prev") == ["PgUp", "Up"]
    km.reset("mute")
    assert km.keys("vol_down") == ["Down", "Shift+Down", "-"]


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_saved_volume_change_is_kept(os_name, monkeypatch, tmp_path):
    """사용자가 직접 바꾼 음량 키(예: = 와 F9)는 그대로 존중하고, 안 바꾼 쪽만 새 기본값(↓)을 따른다"""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    cfg = QSettings(str(tmp_path / "k.ini"), QSettings.IniFormat)
    cfg.setValue("keymap", json.dumps({"preset": "potplayer", "over": {"potplayer": {"vol_up": ["=", "F9"]}}}))
    km = AC.KeyMap()
    km.load(cfg)
    assert km.keys("vol_up") == ["=", "F9"]
    assert km.lookup(["Up"], False, sound=True).id == "file_prev" and km.lookup(["Down"], False, sound=True).id == "vol_down"


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_up_down_user_override_wins(os_name, monkeypatch, tmp_path):
    """사용자가 ↑ 를 다른 동작에 주면 파일 이동·음량에서 빠진다. 사용자가 정한 키 3개는 저장·읽기에서 잘리지 않는다."""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    km = AC.KeyMap()
    km.take("mute", "Up")
    assert "Up" not in km.keys("file_prev") and "Up" not in km.keys("vol_up")
    assert km.lookup(["Up"], False, sound=True).id == "mute"
    km2 = AC.KeyMap()
    km2.set_keys("vol_up", ["Ctrl+Up"])
    assert km2.lookup(["="], False, sound=True).id == "zoom_in"
    assert km2.lookup(["Up"], False, sound=True).id == "file_prev"
    assert km2.lookup(["Ctrl+Up"], False, sound=True).id == "vol_up"
    km3 = AC.KeyMap()
    km3.set_keys("vol_up", ["Up", "F9", "="])
    cfg = QSettings(str(tmp_path / "k.ini"), QSettings.IniFormat)
    km3.save(cfg)
    km4 = AC.KeyMap()
    km4.load(cfg)
    assert km4.keys("vol_up") == ["Up", "F9", "="]


@pytest.fixture(autouse=True)
def _keep_language():
    """창을 만들면 화면 언어가 시스템 언어로 바뀐다: 다음 시험(글자 폭을 재는 것)에 남지 않게 되돌린다"""
    was = i18n.setting()
    yield
    i18n.set_language(was)


@pytest.fixture
def playing(tmp_path, monkeypatch):
    """실제 창에 키 이벤트를 보낸다. offscreen 에는 GL 이 없어 칸에 파일이 안 올라가므로 플레이어만 흉내 낸다:
    목록을 열면(_load_entries) 지금 파일이 바뀐다. step_entry·vol_step·키 찾기는 진짜."""
    QApplication.instance() or QApplication([])
    for k in ("SETTINGS", "THUMB", "CACHE"):
        monkeypatch.setenv(f"ONEVIEW_{k}_DIR", str(tmp_path / k.lower()))
    w = MainWindow()
    w.show()
    w.show_viewer()
    es = [Entry(Path(f"/m/{n}"), classify(Path(n))) for n in ("a.png", "b.mp4", "c.mp4", "d.mp3", "e.png")]
    now = [1]

    def player(_slot=0):
        e = es[now[0]]
        return NS(source=e.path, has_media=True, frame_count=1 if e.kind == "image" else 100,
                  set_volume=lambda _v: None, set_mute=lambda _on: None, audio_only=False, title=e.path.name)

    with monkeypatch.context() as mp:       # 창을 닫기 전에 흉내를 걷는다(닫으며 하는 세션 저장이 흉내 플레이어를 읽으면 창이 안 닫힌다)
        mp.setattr(w.canvas, "player", player)
        mp.setattr(w.canvas, "players", lambda: [player()])
        mp.setattr(w, "current_source", lambda: es[now[0]].path)
        mp.setattr(w, "_neighbors", lambda _src: (es, now[0]))
        mp.setattr(w, "_load_entries", lambda x, _slot: now.__setitem__(0, es.index(x[0])))
        mp.setattr(w, "_status", lambda: None)
        w.sync.set_volume(50)
        yield w, lambda: es[now[0]].path.name, now
    KM._idx = None
    w.close()


def _key(w, key, repeat=False):
    QApplication.sendEvent(w, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier, "", repeat))


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_arrow_key_events(os_name, playing, monkeypatch):
    w, name, now = playing
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    monkeypatch.setattr(AC, "IS_MAC", os_name == "mac")
    KM._idx = None
    # 영상: ↑/↓ = 음량, 꾹 눌러도 파일 그대로
    _key(w, Qt.Key_Up)
    assert (w.sync.volume, name()) == (55, "b.mp4")
    _key(w, Qt.Key_Down)
    for _ in range(3):
        _key(w, Qt.Key_Down, repeat=True)
    assert (w.sync.volume, name()) == (35, "b.mp4")
    # PgDn/PgUp = 파일
    _key(w, Qt.Key_PageDown)
    assert (w.sync.volume, name()) == (35, "c.mp4")
    _key(w, Qt.Key_PageUp)
    assert name() == "b.mp4"
    # 소리 파일도 음량
    now[0] = 3
    _key(w, Qt.Key_Up)
    assert (w.sync.volume, name()) == (40, "d.mp3")
    # 이미지: ↑/↓ = 파일, 음량 그대로. PgUp/PgDn 도 파일
    now[0] = 4
    _key(w, Qt.Key_Down)
    assert (w.sync.volume, name()) == (40, "a.png")
    _key(w, Qt.Key_Up)
    assert (w.sync.volume, name()) == (40, "e.png")
    _key(w, Qt.Key_PageDown)
    assert name() == "a.png"
    _key(w, Qt.Key_PageUp)
    assert name() == "e.png"
    # 영상에서 PgDn 으로 이미지에 오면 그 뒤 ↑/↓ 는 파일
    now[0] = 3
    _key(w, Qt.Key_PageDown)
    _key(w, Qt.Key_Up)
    assert (w.sync.volume, name()) == (40, "d.mp3")
    # 이미지에서 ↓ 꾹 누르는 중에 영상이 열려도 음량이 아니라 계속 넘긴다
    now[0] = 0
    _key(w, Qt.Key_Down)
    assert name() == "b.mp4"
    _key(w, Qt.Key_Down, repeat=True)
    w._step_flush()
    assert (w.sync.volume, name()) == (40, "c.mp4")
    # 새로 누르면 다시 음량
    _key(w, Qt.Key_Down)
    assert (w.sync.volume, name()) == (35, "c.mp4")


def _wait(cond, sec=10):
    end = time.time() + sec
    while time.time() < end and not cond():
        QApplication.processEvents()
        time.sleep(0.005)
    return cond()


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_arrows_are_volume_after_click_in_file_list(os_name, monkeypatch, tmp_path, request):
    """목록에서 영상을 한 번 클릭해 열면 포커스가 목록에 남는다: 그래도 ↑/↓ 는 음량, 이미지면 목록 이동"""
    QApplication.instance() or QApplication([])
    for k in ("SETTINGS", "THUMB", "CACHE"):
        monkeypatch.setenv(f"ONEVIEW_{k}_DIR", str(tmp_path / k.lower()))
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    monkeypatch.setattr(AC, "IS_MAC", os_name == "mac")
    KM._idx = None
    w = MainWindow()
    request.addfinalizer(lambda: (setattr(KM, "_idx", None), w.close()))     # 실패해도 창이 다음 시험에 남지 않게
    w.show()
    w.show_viewer()
    sound = [True]     # offscreen 에는 GL 이 없어 칸에 파일이 안 올라간다: 「지금 보는 것이 영상인가」만 흉내
    monkeypatch.setattr(w, "_active_has_sound", lambda: sound[0] and w.mode == "viewer")
    w.sync.set_volume(50)
    media = tmp_path / "m"
    media.mkdir()
    for n in ("b.mp4", "c.mp4", "f.mp4"):
        (media / n).write_bytes(b"0")
    monkeypatch.setattr(w, "_load_entries", lambda x, _slot: None)
    w.set_panel(True)
    w.panel.set_folder(media)
    w.panel.br.set_view_mode("list", save=False)
    assert _wait(lambda: len(w.panel.br.model.items) == 3)
    w.activateWindow()
    view = w.panel.br.view
    row = lambda: view.currentIndex().row()
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, view.visualRect(w.panel.br.model.index(1)).center())
    assert w.focusWidget() is view and row() == 1
    for mods in (Qt.NoModifier, Qt.KeypadModifier):      # 맥의 화살표는 KeypadModifier 가 붙어 온다
        QTest.keyClick(view, Qt.Key_Down, mods)
        assert (w.sync.volume, row()) == (45, 1)
        QTest.keyClick(view, Qt.Key_Up, mods)
        assert (w.sync.volume, row()) == (50, 1)
    tree = w.browser.sidebar.tree
    w.set_sidebar(True)
    tree.setFocus()
    QTest.keyClick(tree, Qt.Key_Down)
    assert w.sync.volume == 45
    view.setFocus()
    # 사용자가 ↓ 를 다른 동작에 줬으면 따른다
    saved = dict(KM.over[KM.preset])
    try:
        KM.set_keys("vol_down", ["F9"])
        KM.set_keys("file_next", ["PgDown"])
        QTest.keyClick(view, Qt.Key_Down)
        assert (w.sync.volume, row()) == (45, 2)
    finally:
        KM.over[KM.preset] = saved
        KM._idx = None
    # 이미지를 보는 중: 목록 선택만 옮긴다
    sound[0] = False
    view.setCurrentIndex(w.panel.br.model.index(1))
    QTest.keyClick(view, Qt.Key_Down)
    assert (w.sync.volume, row()) == (45, 2)
    # 썸네일 화면: 영상을 열어 둔 채라도 목록 이동 그대로
    sound[0] = True
    w.show_browser_screen()
    view.setFocus()
    view.setCurrentIndex(w.panel.br.model.index(0))
    QTest.keyClick(view, Qt.Key_Down)
    assert w.sync.volume == 45
