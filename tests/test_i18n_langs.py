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
