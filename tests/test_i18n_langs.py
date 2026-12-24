"""ja/zh 번역 표가 STR 과 맞는지: 키 전부 있음, format 자리표시자 같음, 남는 키 없음, 시스템 언어 매핑."""
import string

import pytest

from oneview.ui import i18n
from oneview.ui.i18n_ja import STR as JA
from oneview.ui.i18n_zh import STR as ZH

TABLES = {"ja": JA, "zh": ZH}


def _fields(s: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(s) if f is not None}


@pytest.mark.parametrize("code", TABLES)
def test_all_keys_translated(code):
    missing = [k for k in i18n.STR if k not in TABLES[code]]
    assert not missing, missing[:10]


@pytest.mark.parametrize("code", TABLES)
def test_placeholders_match_ko(code):
    bad = [k for k, ko_en in i18n.STR.items() if k in TABLES[code] and _fields(TABLES[code][k]) != _fields(ko_en[0])]
    assert not bad, bad[:10]


@pytest.mark.parametrize("code", TABLES)
def test_no_stray_keys(code):
    assert not [k for k in TABLES[code] if k not in i18n.STR]


def test_lang_for_locale():
    f = i18n.lang_for_locale
    assert [f("ko_KR"), f("ja_JP"), f("zh_CN"), f("zh_TW"), f("zh_HK"), f("en_US"), f("fr_FR")] == ["ko", "ja", "zh", "zh", "zh", "en", "en"]


def test_set_language_and_names():
    try:
        assert i18n.set_language("ja") == "ja" and i18n.setting() == "ja"
        assert i18n.tr("menu.file") == JA["menu.file"]
        assert i18n.set_language("zh") == "zh" and i18n.tr("menu.file") == ZH["menu.file"]
        assert i18n.set_language("xx") in ("ko", "ja", "zh", "en") and i18n.setting() == "auto"
        for lang in ("ko", "en", "ja", "zh"):
            i18n.set_language(lang)
            assert [i18n.lang_name(c) for c in ("ko", "en", "ja", "zh")] == ["한국어", "English", "日本語", "简体中文"]
    finally:
        i18n.set_language("ko")


def _dup_keys(path):
    """파이썬 dict 리터럴 안의 중복 키(뒤쪽이 앞쪽을 조용히 덮어씀)를 찾는다."""
    import ast
    import collections
    from pathlib import Path
    out = []
    for n in ast.walk(ast.parse(Path(path).read_text(encoding="utf-8"))):
        if isinstance(n, ast.Dict):
            c = collections.Counter(ast.literal_eval(k) for k in n.keys if isinstance(k, ast.Constant))
            out += [k for k, v in c.items() if v > 1]
    return out


@pytest.mark.parametrize("mod", [i18n, __import__("oneview.ui.i18n_ja", fromlist=["x"]), __import__("oneview.ui.i18n_zh", fromlist=["x"])])
def test_no_duplicate_keys_in_literals(mod):
    assert not _dup_keys(mod.__file__), _dup_keys(mod.__file__)


def test_lang_for_ui_languages():
    f = i18n.lang_for_ui_languages
    assert f(["ko-KR", "en-US"]) == "ko"
    assert f(["en-KR", "ko-KR"]) == "en"
    assert f(["ja-JP"]) == "ja"
    assert f(["zh-Hans-CN"]) == "zh" and f(["zh_TW"]) == "zh"
    assert f(["fr-FR", "ko"]) == "ko"
    assert f([]) == "en" and f(["de"]) == "en"


def test_system_lang_uses_preferred_order(monkeypatch):
    monkeypatch.setattr(i18n, "ui_languages", lambda: ["ja-JP", "ko-KR"])
    assert i18n.system_lang() == "ja"


def test_lang_option(tmp_path):
    """LANG 이 없는 환경(Finder 로 연 앱과 같음)에서도 맥은 시스템 선호 언어를 읽는다."""
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != "LANG" and not k.startswith("LC_")}
    env.update(ONEVIEW_SETTINGS_DIR=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    r = subprocess.run([sys.executable, "-m", "oneview", "--lang"], env=env, capture_output=True, text=True, timeout=60)
    assert r.stdout.startswith("setting=auto lang="), r.stdout + r.stderr
    if sys.platform == "darwin":
        ui = i18n._mac_preferred_languages()
        assert ui and f"lang={i18n.lang_for_ui_languages(ui)} " in r.stdout, r.stdout
