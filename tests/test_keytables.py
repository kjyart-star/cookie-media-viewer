"""OS 별 기본 단축키 표: 표 항목이 실제 동작이고, 같은 문맥에서 키가 겹치지 않고, 시스템 예약 조합을 안 쓴다."""
import itertools

import pytest

from oneview.ui import actions as AC
from oneview.ui import keytables

RESERVED_MAC = {"Ctrl+Q", "Ctrl+H", "Ctrl+M", "Ctrl+Tab", "Ctrl+Space", "Ctrl+Shift+3", "Ctrl+Shift+4", "Ctrl+Shift+5",
                "Ctrl+Alt+H"}
COMMON = {"Space", "Up", "Down", "Left", "Right", "Esc", "Return", "Enter", "Tab", "PgUp", "PgDown", "End", "Home",
          "Backspace", "Delete"}


# 영상·오디오에서는 ↑/↓ 가 음량(영상 키가 먼저), 이미지·시퀀스에서는 이전/다음 파일 — 의도된 겹침
VIDEO_OVERRIDES = {"Up": {"vol_up", "file_prev"}, "Down": {"vol_down", "file_next"}}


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
           and not (preset == "potplayer" and k in VIDEO_OVERRIDES and {a.id, y.id} <= VIDEO_OVERRIDES[k])]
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
    assert "Ctrl+E" in t("screenshot") and not any("Meta" in k for k in sum((AC.table_keys("win", a) for a in keytables.WIN), ()))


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
BROWSER_OVERRIDES = {("win", "F2"): {"open_folder", "browser_rename"}}   # 썸네일 화면의 F2 = 이름 바꾸기(폴더 열기는 이 화면에서 메뉴·버튼으로)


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


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_up_down_volume_on_video_files_on_image(os_name, monkeypatch):
    """영상·오디오(활성 칸)에서 ↑/↓ = 음량, 이미지·시퀀스에서는 ↑/↓ = 이전/다음 파일, PageUp/PageDown 은 언제나 파일"""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    km = AC.KeyMap()
    look = lambda key, sound, still=False: (km.lookup([key], still, sound=sound) or AC.Action("none", None)).id  # noqa: E731
    assert look("Up", True) == "vol_up" and look("Down", True) == "vol_down"            # 영상
    assert look("Up", False) == "file_prev" and look("Down", False) == "file_next"      # 시퀀스(움직이지만 소리 없음)
    assert look("Up", False, still=True) == "file_prev" and look("Down", False, still=True) == "file_next"   # 이미지
    assert look("PgUp", True) == "file_prev" and look("PgDown", True) == "file_next"    # 영상에서도 파일 이동 키가 남는다
    assert look("Shift+Up", True) == "vol_up" and look("Shift+Down", True) == "vol_down"
    assert look("Left", True) == "seek_b5"                                              # 영상 키가 다른 동작을 가리지 않는다


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_up_down_user_override_wins(os_name, monkeypatch):
    """사용자가 ↑/↓ 를 다른 동작에 주면 영상에서도 그 설정이 먼저, 음량 키에서는 빠진다. 음량 키를 바꾸면 ↑/↓ 는 파일 이동."""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    km = AC.KeyMap()
    km.take("mute", "Up")
    assert "Up" not in km.keys("vol_up") and "Up" not in km.keys("file_prev")
    assert km.lookup(["Up"], False, sound=True).id == "mute"
    km2 = AC.KeyMap()
    km2.set_keys("vol_up", ["Ctrl+Up"])
    assert km2.lookup(["Up"], False, sound=True).id == "file_prev"
    assert km2.lookup(["Ctrl+Up"], False, sound=True).id == "vol_up"


@pytest.mark.parametrize("os_name", ["win", "mac"])
def test_frame_preset_keeps_up_down_files(os_name, monkeypatch):
    """프레임 검토 프리셋은 영상에서도 ↑/↓ = 이전/다음 파일(음량은 Shift+↑/↓)"""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    km = AC.KeyMap()
    km.set_preset("frame")
    assert km.lookup(["Up"], False, sound=True).id == "file_prev" and km.lookup(["Down"], False, sound=True).id == "file_next"
    assert km.lookup(["Shift+Up"], False, sound=True).id == "vol_up"
