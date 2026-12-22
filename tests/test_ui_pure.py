"""Qt 앱 없이 되는 UI 순수 함수: 위치 입력 해석, 키 표기"""
from oneview.ui import timefmt
from oneview.ui.actions import pretty


def test_parse_position():
    p = timefmt.parse_position
    assert p("1:23.5", 24) == ("time", 83.5)
    assert p("83,5", 24) == ("time", 83.5)
    assert p("01:02:03", 24) == ("time", 3723.0)
    assert p("f120", 24) == ("frame", 119)
    assert p("120f", 24) == ("frame", 119)
    assert p("f1010", 24, 1001) == ("frame", 9)
    assert p("00:00:01:12", 24) == ("frame", 36)
    assert p("abc", 24) is None and p("", 24) is None


def test_pretty_keys():
    assert pretty("Shift+Right", mac=False) == "Shift+→"
    assert pretty("Ctrl+Shift+C", mac=True) == "⇧⌘C"
    assert pretty("Alt+Left", mac=True) == "⌥←"
    assert pretty("Return", mac=False) == "Enter"
    assert pretty("Ctrl++", mac=False) == "Ctrl++"
