"""도구 줄의 종류 거르기(모든 파일 / 이미지만 / 영상만)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import time

import pytest
from fontvariants import VARIANTS, font
from PySide6.QtWidgets import QApplication

from oneview.ui import browser as B
from oneview.ui.i18n import language, set_language, tr

SHOTS = "shot_[0001-0003].png"


def _wait(app, cond, t=5.0):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def env(tmp_path):
    app = QApplication.instance() or QApplication([])
    (tmp_path / "sub").mkdir()
    for n in ("shot_0001.png", "shot_0002.png", "shot_0003.png", "one.png", "a.mp4", "s.wav", ".hid.png"):
        (tmp_path / n).write_bytes(b"x")
    b = B.Browser()
    b.resize(1000, 600)

    def settle():
        assert _wait(app, lambda: not b._loading and not b._rt.isActive())

    b.navigate(tmp_path)
    settle()
    b.set_seq_group(True)        # 기본은 낱장: 묶음과 함께 거르는 것을 본다
    settle()
    yield b, settle, tmp_path
    b.shutdown()


def _kinds(b):
    return sorted(i.kind for i in b.model.items)


def _pick(b, kind):
    b.kind_btns[kind].click()


def _on(b):
    return [k for k, btn in b.kind_btns.items() if btn.isChecked()]


def test_kinds_and_no_rescan(env):
    b, _, _ = env
    gen, everything = b._gen, _kinds(b)
    assert everything == ["audio", "folder", "image", "seq", "video"]
    _pick(b, "image")
    assert _kinds(b) == ["folder", "image", "seq"]
    _pick(b, "video")
    assert _kinds(b) == ["folder", "seq", "video"]
    assert _on(b) == ["video"]
    _pick(b, "video")                    # 켜진 단추를 다시 눌러도 그대로
    assert _on(b) == ["video"] and b.kind_filter == "video"
    _pick(b, "all")
    assert _kinds(b) == everything and _on(b) == ["all"]
    assert b._gen == gen      # 디스크를 다시 읽지 않는다


def test_with_name_filter_sort_hidden_and_grouping(env):
    b, settle, _ = env
    _pick(b, "image")
    b.search.setText("one")
    assert [i.name for i in b.model.items] == ["one.png"]
    b.search.setText("")
    b.set_sort("name", True)
    assert [i.name for i in b.model.items] == ["sub", SHOTS, "one.png"]
    b.set_show_hidden(True, save=False)
    settle()
    assert ".hid.png" in [i.name for i in b.model.items]
    b.set_seq_group(False)
    settle()
    assert "seq" not in _kinds(b) and "video" not in _kinds(b) and "audio" not in _kinds(b)


def test_persists_over_folders_and_tabs_but_not_restart(env):
    b, settle, root = env
    _pick(b, "video")
    b.navigate(root / "sub")
    settle()
    b.go_back()
    settle()
    b.new_tab(root)
    settle()
    b.prev_tab()
    settle()
    assert b.kind_filter == "video" and _kinds(b) == ["folder", "seq", "video"]
    other = B.Browser()
    assert other.kind_filter == "all" and _on(other) == ["all"]
    other.shutdown()


def test_hidden_items_leave_selection_and_viewer_order(env):
    b, _, _ = env
    b.select_all()
    _pick(b, "image")
    assert {i.kind for i in b.selected_items()} <= {"folder", "image", "seq"}
    assert {e.kind for e in b.compare_entries()} == {"image", "seq"}
    assert {e.kind for e in b.entries_in_order()} == {"image", "seq"}
    _pick(b, "all")           # 가려졌던 파일은 다시 나타나도 선택되지 않는다
    assert not {"video", "audio"} & {i.kind for i in b.selected_items()}


def test_empty_message_names_the_reason(env):
    b, settle, root = env
    _pick(b, "video")
    b.navigate(root / "sub")
    settle()
    assert not b.empty.isHidden() and b.empty.text() == tr("br.empty_only.video")
    _pick(b, "all")
    assert b.empty.text() == tr("br.empty")


@pytest.mark.parametrize("variant", VARIANTS)
def test_seq_mode_hides_buttons_and_restores(env, variant):
    b, settle, _ = env
    app = QApplication.instance()
    with font(app, variant):
        b.retranslate()
        b.show()
        _pick(b, "video")
        for width in (494, 320):       # 좁아서 종류 단추가 따로 줄로 빠진 상태에서 켜는 경우도
            b.resize(width, 600)
            app.processEvents()
        b.set_seq_only(True)
        settle()
        assert b.kindw.isHidden() and _kinds(b) == ["folder", "seq"]
        for width in (1400, 700, 560, 494, 420, 360, 320, 500, 900):     # 어느 폭·줄 배치에서도 숨은 채로
            b.resize(width, 600)
            app.processEvents()
            assert b.kindw.isHidden() and b.chk_seq.isHidden(), width
        for kind in ("table", "grid"):
            b.set_view_kind(kind)
            app.processEvents()
            assert b.kindw.isHidden() and b.chk_seq.isHidden(), kind
        b.set_view_kind("table")
        for width in (320, 494, 1400):      # 목록 보기에서는 크기 조절·파일명 표시도 숨은 채로
            b.resize(width, 600)
            app.processEvents()
            assert b.slider.isHidden() and b.lbl_size.isHidden() and b.chk_names.isHidden(), width
        b.set_seq_only(False)
        settle()
        assert not b.kindw.isHidden() and not b.chk_seq.isHidden() and _on(b) == ["video"], \
            (language(), b.topw.width(), b.barw.sizeHint().width())
        assert _kinds(b) == ["folder", "seq", "video"]


def test_four_languages(env):
    b, _, _ = env
    _pick(b, "image")
    was, texts = language(), set()
    try:
        for lang in ("ko", "en", "ja", "zh"):
            set_language(lang)
            b.retranslate()
            btn = b.kind_btns["image"]
            assert _on(b) == ["image"] and btn.toolTip()
            assert not btn.text().startswith("br.") and btn.minimumWidth() >= btn.sizeHint().width()
            texts.add(btn.text())
    finally:
        set_language(was)
    assert len(texts) == 4


def test_panel_and_viewer_neighbors(env, tmp_path, monkeypatch):
    from oneview.ui.main_window import MainWindow

    app = QApplication.instance()
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "th"))
    w = MainWindow()
    try:
        br = w.browser
        w.prefs.set_group(tmp_path, True)
        br.navigate(tmp_path)
        assert _wait(app, lambda: not br._loading and not br._rt.isActive())
        br.set_kind_filter("image")
        assert w.panel.br.kind_filter == "image"
        # 패널이 아직 그 폴더가 아닐 때(직접 나열)에도 거른다
        es, i = w._neighbors(tmp_path / "one.png")
        assert i >= 0 and {e.kind for e in es} == {"image", "seq"}
        w._panel_follow_browser()
        assert _wait(app, lambda: w.panel.ready and not w.panel.br._rt.isActive())
        assert {e.kind for e in w.panel.entries} == {"image", "seq"}
    finally:
        w.close()


def test_view_menu_matches_buttons_per_window(env, tmp_path, monkeypatch):
    from oneview.ui import actions as AC
    from oneview.ui.main_window import MainWindow

    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "th"))
    w, other = MainWindow(), MainWindow()
    try:
        def on(win):
            return [k for k in ("all", "image", "video", "model") if win.qact[f"kind_{k}"].isChecked()]

        assert len(w.menus["view/kind"].actions()) == 4
        assert all(not AC.KM.keys(f"kind_{k}") for k in ("all", "image", "video", "model"))   # 기본 키 없음
        assert {"kind_all", "kind_image", "kind_video", "kind_model"} <= w.BROWSER_KEYS          # 지정한 키는 썸네일 화면에서 동작
        w.qact["kind_image"].trigger()
        assert w.browser.kind_filter == "image" and w.browser.kind_btns["image"].isChecked() and on(w) == ["image"]
        assert other.browser.kind_filter == "all" and on(other) == ["all"]
        w.browser.kind_btns["video"].click()
        assert on(w) == ["video"]
        w.set_seq_mode(True)
        assert not w.qact["kind_all"].isEnabled()
        w.set_kind_filter("image")
        assert w.browser.kind_filter == "video"
        w.set_seq_mode(False)
        assert w.qact["kind_all"].isEnabled() and on(w) == ["video"]
    finally:
        w.close()
        other.close()
