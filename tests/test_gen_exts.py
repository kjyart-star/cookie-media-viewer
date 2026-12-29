"""윈도우 설치 파일의 연결 항목(packaging/gen_exts.py)과, 그 항목이 넘기는 폴더 인자를 앱이 여는지. 모든 OS 에서 돈다."""
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from oneview.__main__ import wire_open
from oneview.media import AUDIO_EXT, IMAGE_EXT, MODEL_EXT, VIDEO_EXT
from oneview.ui import macfs
from oneview.ui.main_window import MainWindow

ROOT = Path(__file__).resolve().parent.parent
EXTS = sorted(VIDEO_EXT | IMAGE_EXT | AUDIO_EXT | MODEL_EXT)
CLASSES = "Software\\Classes"
# Inno 의 따옴표 문자열: 안의 따옴표는 "" 로 겹쳐 쓴다
Q = r'"((?:[^"]|"")*)"'
LINE = re.compile(rf"Root: HKA; Subkey: {Q}; ValueType: string; ValueName: {Q}; ValueData: {Q}(?:; Flags: (\w+))?")


@pytest.fixture(scope="module")
def reg(tmp_path_factory):
    """생성한 .iss -> {(키, 값 이름): (값, 플래그)}"""
    out = tmp_path_factory.mktemp("iss") / "exts.iss"
    subprocess.run([sys.executable, str(ROOT / "packaging" / "gen_exts.py"), str(out)], check=True, timeout=60)
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")          # BOM 이 없으면 한글이 깨진다
    rows = {}
    for line in out.read_text(encoding="utf-8-sig").splitlines():
        assert "Tasks:" not in line                             # 선택 항목이 아니라 항상 등록
        m = LINE.fullmatch(line)
        assert m, f"Inno 형식·따옴표가 어긋남: {line}"
        key, name, data, flags = (g.replace('""', '"') if g else "" for g in m.groups())
        assert (key, name) not in rows, f"두 번 씀: {key} {name}"
        rows[key, name] = data, flags
    return rows


def test_commands_are_quoted(reg):
    commands = [data for (key, _), (data, _f) in reg.items() if key.endswith("\\command")]
    assert commands and set(commands) == {'"{app}\\CookieMediaViewer.exe" "%1"'}     # 공백 있는 경로도 인자 하나


@pytest.mark.parametrize("ext", EXTS)
def test_every_extension_is_registered(reg, ext):
    assert (f"{CLASSES}\\.{ext}\\OpenWithProgids", "CookieMediaViewer.File") in reg
    assert (f"{CLASSES}\\Applications\\CookieMediaViewer.exe\\SupportedTypes", f".{ext}") in reg
    assert reg["Software\\CookieMediaViewer\\Capabilities\\FileAssociations", f".{ext}"][0] == "CookieMediaViewer.File"
    verb = f"{CLASSES}\\SystemFileAssociations\\.{ext}\\shell\\CookieMediaViewer"
    assert reg[verb, ""] == ("쿠키미디어 뷰어로 열기", "uninsdeletekey")
    assert (f"{verb}\\command", "") in reg


def test_folder_verb_and_default_apps_entry(reg):
    assert (f"{CLASSES}\\Directory\\shell\\CookieMediaViewer\\command", "") in reg
    assert reg["Software\\RegisteredApplications", "CookieMediaViewer"] == (
        "Software\\CookieMediaViewer\\Capabilities", "uninsdeletevalue")


def test_default_program_is_not_taken(reg):
    """확장자 키 자체에는 아무 값도 쓰지 않는다(OpenWithProgids 아래에만)"""
    for key, _name in reg:
        assert not re.fullmatch(r"Software\\Classes\\\.[^\\]+", key), key
        assert "UserChoice" not in key


@pytest.mark.parametrize("mode", ["thumbs", "first"])
def test_folder_argument_opens_the_folder(tmp_path, monkeypatch, mode):
    """폴더의 「…로 열기」는 폴더 경로를 인자로 넘긴다"""
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("ONEVIEW_SETTINGS_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "thumbs"))
    monkeypatch.setattr(macfs, "window_level", lambda w: None)
    monkeypatch.setattr(macfs, "set_window_level", lambda w, lv: True)
    folder = tmp_path / "한글 폴더 (1)"
    folder.mkdir()
    img = QImage(64, 48, QImage.Format_RGB32)
    img.fill(0)
    assert img.save(str(folder / "a.png"))
    win = MainWindow()
    try:
        win.set_folder_open(mode)
        win.show()
        loaded = []
        if mode == "first":        # offscreen 에는 GL 이 없다: 캔버스에 올리기 직전의 목록을 본다
            monkeypatch.setattr(win, "_load_entries", lambda entries, *a, **k: loaded.extend(entries))
        wire_open(SimpleNamespace(fileOpened=SimpleNamespace(connect=lambda f: None)), win, [str(folder)])
        ok = lambda: loaded if mode == "first" else win.mode == "browser" and win.browser.folder == folder
        end = time.time() + 10
        while time.time() < end and not ok():
            app.processEvents()
            time.sleep(0.005)
        assert ok()
    finally:
        win.browser.shutdown()
        win.close()
